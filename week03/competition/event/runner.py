"""Separate executor: live H1 rule + Polymarket H3, one instrument, NH DEMO only.

    python -m week03.competition.event.runner [--paper | --demo-orders] [--config C] [--h3-config H]
                                              [--history DIR] [--llm-env FILE] [--gamma-dir DIR]
                                              [--hypotheses H1,H3] [--duration S] [--h3-path-test MGC|MCL]

It reuses, without modifying them: completed-bar parsing, the feature builder, the live H1 engine,
the order state machine (durable ledger, REST reconciliation, exits, 17:55 flatten), the DEMO/paper
brokers with their fresh pre-order checks, the signed readiness file and the shared account lock.

Single order owner:
* with --demo-orders it refuses to start while any other process holding NH DEMO order rights
  (the original `week03.competition demo --demo-orders` runner or another instance of this one) is
  running, takes the shared account lock, and requires a flat REST account with no open ledger;
* while running it re-checks every 30 s and blocks new entries the moment another order owner appears.

H1 and H3 are recorded separately. Opposite H1/H3 signals on the same instrument and bar are a
conflict: both are logged and neither is traded. Exits and reconciliation never wait for Claude or
for the Polymarket files. H3 edge status is UNVERIFIED and is written on every record.
"""
from contextlib import ExitStack
from datetime import datetime, timedelta
from pathlib import Path
import argparse
import json
import os
import subprocess
import time
import traceback
import uuid

from ..common import KST, RUNTIME, UTC, append_jsonl, demo_only, durable_json, kst, load_config, phase, sha, stamp, window
from ..execution import runner as live
from ..execution.broker import DemoBroker, PaperBroker
from ..execution.machine import MANUAL, RecoveryRequired, TradeMachine
from ..execution.sizing import Sizer, load_sizing
from ..market import bars as bars_mod
from ..market.contracts import instruments as resolve
from ..market.features import FeatureBuilder
from ..preflight import load_signed, unfinished_runs
from ..review import llm as review
from ..strategy.hypotheses import LONG, SHORT, WAIT, HypothesisEngine, select
from .gamma import GammaReader
from .h3 import H3Engine, load_h3_config
from .transmission import TransmissionAnalyst

HEALTH = 'h3_health.json'


def order_owner_processes():
    """Other running processes that may send NH DEMO orders (command line contains --demo-orders)."""
    me = {os.getpid(), os.getppid()}
    command = ("Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object { $_.CommandLine -like '*week03.competition*' "
               "-and $_.CommandLine -like '*--demo-orders*' } | ForEach-Object { '{0}|{1}|{2}' -f $_.ProcessId, $_.ParentProcessId, "
               "$_.CreationDate.ToString('o') }")
    text = subprocess.run(['powershell', '-NoProfile', '-Command', command], capture_output=True, text=True, timeout=60).stdout
    rows = [dict(zip(('pid', 'parent', 'created'), line.split('|'))) for line in text.splitlines() if line.count('|') == 2]
    others = [r for r in rows if int(r['pid']) not in me]
    # a venv launcher and its child are one owner: drop children whose parent is also listed
    pids = {r['pid'] for r in others}
    return [r for r in others if r['parent'] not in pids]


def unfinished_runs_everywhere():
    """Open ledgers in ANY worktree's week03/competition/runtime (the original runner lives in another worktree)."""
    from week04.overseas.demo_run import worktrees
    out = []
    for root in worktrees():
        for path in sorted((root / 'week03' / 'competition' / 'runtime').glob('*/state.json')):
            try:
                doc = json.loads(path.read_text(encoding='utf-8'))
            except Exception:
                out.append({'run': str(path.parent), 'state': 'UNREADABLE'})
                continue
            if doc.get('scope') == 'NH_DEMO' and (doc.get('trade') is not None or doc.get('state') == 'RECOVERY_REQUIRED'):
                out.append({'run': str(path.parent), 'state': doc.get('state')})
    return out


def h1_overrides(live_params, root):
    """Exactly the mapping of execution/runner.py `overrides(root)`: research parameters per hypothesis and exit."""
    out = {}
    for h in ('H1', 'H2'):
        lp = (live_params or {}).get(root + ':' + h)
        if lp:
            out[h] = lp['h']
            out['exit_' + h] = lp['exit']
    return out


class Run:
    def __init__(self, args, config, h3_config, client, demo, broker, machine, insts, cells, directory, summary, *,
                 analyst, reader, owner_check, clock, sleeper=time):
        self.args, self.config, self.h3_config = args, config, h3_config
        self.client, self.demo, self.broker, self.machine = client, demo, broker, machine
        self.insts, self.cells, self.dir, self.summary = insts, cells, directory, summary
        sizing_cfg = load_sizing(getattr(args, 'sizing', None))      # absent -> FIXED: risk.max_contracts, as before
        self.sizer = Sizer(config, sizing_cfg)
        summary['sizing'] = {'mode': self.sizer.mode, 'config_hash': sha(sizing_cfg)}
        self.analyst, self.reader, self.owner_check, self.clock, self.time = analyst, reader, owner_check, clock, sleeper
        self.logged_request_states = set()
        self.quarantine_logged = 0
        self.hypotheses = tuple((getattr(args, 'hypotheses', None) or 'H1,H3').split(','))
        self.builders = {r: FeatureBuilder() for r in insts}
        # H1 must be the same H1 as the H1 runner (execution/runner.py): the research-selected live parameters from edge.json.
        # Before 2026-11-13 this executor built H1 from config defaults (MGC rsi_max 72 / stop 2.0 ATR instead of 68 / 2.5).
        self.h1 = {r: HypothesisEngine(r, insts[r], config, overrides=h1_overrides(summary.get('live_params'), r), enabled=('H1',))
                   for r in insts}
        self.h3 = {r: H3Engine(r, insts[r], config, h3_config, reader, analyst) for r in insts}
        self.bars, self.latest, self.by_end = {r: [] for r in insts}, {}, {r: {} for r in insts}
        self.counts = {'H1': {LONG: 0, SHORT: 0}, 'H3': {LONG: 0, SHORT: 0}, 'H3_WAIT': {}, 'conflicts': 0, 'blocked': {},
                       'ownership_overlap': 0, 'bar_errors': 0, 'gamma_polls_read': 0}
        self.owner_blocked = False
        self.quote_fail = None
        self.machine_guard = machine.entry_guard          # the machine's own limits (loss, streak, cooldown, cap)
        broker.entry_guard = self.entry_guard             # every order now passes the ownership check as well
        self.next = {'bars': 0.0, 'account': 0.0, 'owner': 0.0, 'health': 0.0, 'gamma': 0.0, 'llm': 0.0}
        self.w = window(config, kst(clock()).date())

    # ---- logging ------------------------------------------------------------------------------
    def block(self, code, /, **fields):
        self.counts['blocked'][code] = self.counts['blocked'].get(code, 0) + 1
        append_jsonl(self.dir / 'risk.jsonl', {'at': self.clock().isoformat(), 'blocked': code, **fields})

    def signal_row(self, s, **extra):
        row = {k: v for k, v in s.items() if k != 'features'}
        row.update(at=self.clock().isoformat(), bar_end=str(s['bar_end']), **extra)
        append_jsonl(self.dir / 'signals.jsonl', row)

    # ---- warm-up --------------------------------------------------------------------------------
    def warm_up(self):
        history = Path(self.args.history) if getattr(self.args, 'history', None) else None
        now = self.clock()
        for r, inst in self.insts.items():
            seed = []
            if history and (history / (r + '.jsonl')).is_file():
                seed, _ = bars_mod.load_history(history / (r + '.jsonl'), inst['symbol'], inst['exchange_code'])
            body = self.client.chart(inst['symbol'], kst(now) - timedelta(days=2), kst(now), 300)
            live_bars, _ = bars_mod.parse_body(body, inst['symbol'], inst['exchange_code'], self.client.last_received)
            index = {b['start']: b for b in seed}
            index.update({b['start']: b for b in live_bars})
            self.bars[r] = [index[k] for k in sorted(index)]
            for bar in self.bars[r]:
                f = self.builders[r].push(bar)
                self.latest[r] = f
                self.by_end[r][f['t']] = f
                self.h1[r].on_bar(f)                     # advances H1 state; warm-up signals are discarded
        append_jsonl(self.dir / 'events.jsonl', {'at': now.isoformat(), 'state': 'WARMUP', 'bars': {r: len(v) for r, v in self.bars.items()},
                                                 'last_bar_end': {r: str(f['t']) for r, f in self.latest.items()}})

    # ---- Polymarket + Claude ----------------------------------------------------------------------
    def refresh_gamma(self):
        try:
            self.counts['gamma_polls_read'] += self.reader.refresh()
        except Exception as exc:
            self.block('GAMMA_READ_FAILED', error=type(exc).__name__)
        quarantine = getattr(self.reader, 'quarantine', [])
        for row in quarantine[self.quarantine_logged:]:
            append_jsonl(self.dir / 'gamma_quarantine.jsonl', {'at': self.clock().isoformat(), **row})
            self.block('GAMMA_LINE_QUARANTINED', file=row['file'], offset=row['offset'], reason=row['reason'][:60])
        self.quarantine_logged = len(quarantine)

    def request_views(self):
        now = self.clock()
        for market_id, info in self.reader.markets.items():
            assets = [r for r in (info.get('roots') or []) if r in self.insts]
            if assets:
                status = self.analyst.request(market_id, info, self.reader.latest(market_id, now), assets)
                if status == 'QUEUED':
                    append_jsonl(self.dir / 'transmission.jsonl', {'kind': 'request', 'at': now.isoformat(), 'market_id': market_id,
                                                                    'assets': assets})
                elif status in ('CALL_BUDGET_EXHAUSTED', 'RETRY_LIMIT') and (status, market_id) not in self.logged_request_states:
                    self.logged_request_states.add((status, market_id))      # once per market, not every loop
                    append_jsonl(self.dir / 'transmission.jsonl', {'kind': status.lower(), 'at': now.isoformat(), 'market_id': market_id,
                                                                    'calls': self.analyst.calls, 'max_calls': self.analyst.max_calls})

    # ---- bars and signals ---------------------------------------------------------------------
    def poll_bars(self):
        fresh = []
        for r, inst in self.insts.items():
            try:
                now = self.clock()
                body = self.client.chart(inst['symbol'], kst(now) - timedelta(days=1), kst(now), 30)
                got, _ = bars_mod.parse_body(body, inst['symbol'], inst['exchange_code'], self.client.last_received)
                self.bars[r], added = bars_mod.merge(self.bars[r], got)
            except Exception as exc:
                self.counts['bar_errors'] += 1
                self.block('BAR_FEED_ERROR', root=r, error=str(exc)[:80] if isinstance(exc, ValueError) else type(exc).__name__)
                continue
            for bar in added:
                f = self.builders[r].push(bar)
                self.latest[r] = f
                self.by_end[r][f['t']] = f
                fresh += self.signals_for_bar(r, f)
        return fresh

    def signals_for_bar(self, r, f):
        now = self.clock()
        age = (now - f['t']).total_seconds()
        h1 = [s for s in self.h1[r].on_bar(f)] if 'H1' in self.hypotheses else []
        h3 = []
        if 'H3' in self.hypotheses:
            try:
                decisions, h3 = self.h3[r].evaluate(f, self.by_end[r], now)
            except Exception as exc:                       # an H3 fault must never stop H1 or the exits
                decisions, h3 = [], []
                self.counts['H3_WAIT']['H3_ERROR'] = self.counts['H3_WAIT'].get('H3_ERROR', 0) + 1
                self.block('H3_ERROR', root=r, error=type(exc).__name__ + ':' + str(exc)[:80])
            for d in decisions:
                if d['decision'] == WAIT:
                    self.counts['H3_WAIT'][d['reason'].split(':')[0]] = self.counts['H3_WAIT'].get(d['reason'].split(':')[0], 0) + 1
                append_jsonl(self.dir / 'h3_decisions.jsonl', {k: v for k, v in d.items() if k != 'signal'})
        out = []
        for s in h1 + h3:
            if s['decision'] != WAIT:
                self.counts[s['hypothesis']][s['direction']] += 1
            self.signal_row(s, bar_age_seconds=round(age, 1), edge_cell=self.cells.get(r + ':' + s['hypothesis']))
            if s['decision'] != WAIT:
                if age <= self.config['risk']['bar_ttl_seconds']:
                    out.append(s)
                else:
                    self.block('SIGNAL_BAR_STALE', signal_id=s['signal_id'], age=round(age, 1))
        directions = {(s['hypothesis'], s['direction']) for s in out}
        if {('H1', LONG), ('H3', SHORT)} <= directions or {('H1', SHORT), ('H3', LONG)} <= directions:
            self.counts['conflicts'] += 1
            append_jsonl(self.dir / 'conflicts.jsonl', {'at': now.isoformat(), 'root': r, 'bar_end': str(f['t']),
                                                         'signals': [{k: s[k] for k in ('signal_id', 'hypothesis', 'direction')} for s in out],
                                                         'resolution': 'NEITHER_TRADED (H1 and H3 disagree; not summed)'})
            for s in out:
                self.block('H1_H3_CONFLICT', signal_id=s['signal_id'])
            return []
        if len(directions) == 2 and len({d for _, d in directions}) == 1:
            append_jsonl(self.dir / 'conflicts.jsonl', {'at': now.isoformat(), 'root': r, 'bar_end': str(f['t']), 'agreement': True,
                                                         'signals': [s['signal_id'] for s in out]})
        return out

    # ---- order ownership ------------------------------------------------------------------------
    def check_owner(self):
        try:
            others = self.owner_check()
        except Exception as exc:
            others = [{'error': type(exc).__name__}]       # cannot prove sole ownership: block entries
        if others and not self.owner_blocked:
            self.counts['ownership_overlap'] += 1
            append_jsonl(self.dir / 'events.jsonl', {'at': self.clock().isoformat(), 'state': 'ORDER_OWNERSHIP_OVERLAP', 'others': others})
        self.owner_blocked = bool(others)

    def entry_guard(self):
        self.machine_guard()
        if self.owner_blocked and not self.broker.is_simulated:
            raise ValueError('ORDER_OWNERSHIP_OVERLAP')

    # ---- main loop ------------------------------------------------------------------------------
    def loop(self, until):
        stop, kill = RUNTIME / 'STOP', live.STATE_ROOT / 'KILL'
        status = 'COMPLETED'
        try:
            while True:
                now = self.clock()
                ph = phase(self.config, now)
                mono = self.time.monotonic()
                if self.machine.data['state'] not in ('READY', 'MANAGE'):
                    self.block('ORDER_SEQUENCE_INTERRUPTED', state=self.machine.data['state'])
                    self.machine.recover()
                if self.summary.get('valuation_start') is None and ph != 'PRE_WINDOW':
                    try:
                        snap = self.demo.snapshot()
                        self.summary['valuation_start'] = {'at': stamp(now), **live.valuation(snap['deposit'])}
                    except Exception as exc:
                        self.summary['valuation_start'] = {'at': stamp(now), 'error': type(exc).__name__}
                if mono >= self.next['owner']:
                    self.check_owner()
                    self.next['owner'] = mono + 30
                if mono >= self.next['gamma']:
                    self.refresh_gamma()
                    self.next['gamma'] = mono + 20
                if mono >= self.next['llm']:
                    self.request_views()
                    self.next['llm'] = mono + self.h3_config['llm']['refresh_check_seconds']
                fresh = []
                if mono >= self.next['bars']:
                    self.refresh_gamma()                    # the recorder writes at :02; bars are read at :05
                    fresh = self.poll_bars()
                    second = kst(self.clock()).second
                    self.next['bars'] = self.time.monotonic() + ((65 - second) % 60 or 60)
                if fresh and self.machine.data['state'] == 'READY':
                    chosen, rejected = select(fresh, self.cells, getattr(self.args, 'edge_mode', 'EXPERIMENTAL_DEMO'), self.config['universe'])
                    for r in rejected:
                        self.block('SIGNAL_NOT_TRADED', **r)
                    if chosen is not None:
                        if ph != 'ENTRY_ALLOWED':
                            self.block('ENTRY_WINDOW_' + ph, signal_id=chosen['signal_id'])
                        elif kill.exists():
                            self.block('KILL_SWITCH', signal_id=chosen['signal_id'])
                        else:
                            try:
                                self.entry_guard()
                                qty, sized = self.sizer.quantity(chosen, broker=self.broker, demo=self.demo, machine=self.machine,
                                                                 instrument=self.insts[chosen['root']])
                                if self.sizer.mode != 'FIXED':
                                    append_jsonl(self.dir / 'sizing.jsonl', {'at': self.clock().isoformat(), 'signal_id': chosen['signal_id'], **sized})
                                if qty <= 0:
                                    self.block('SIZING_ZERO', signal_id=chosen['signal_id'], reason=sized.get('reason'))
                                elif not self.machine.open(chosen, qty):
                                    self.block('ENTRY_NOT_FILLED', signal_id=chosen['signal_id'],
                                               detail=self.machine.data['trades'][-1].get('exit_reason'))
                            except ValueError as exc:
                                self.block(str(exc)[:80], signal_id=chosen['signal_id'])
                elif fresh:
                    for s in fresh:
                        self.block('SIGNAL_WHILE_' + self.machine.data['state'], signal_id=s['signal_id'])
                if self.machine.data['state'] == 'MANAGE':
                    t = self.machine.trade
                    try:
                        b = self.broker.book(t['symbol'], wait_seconds=2)
                        self.quote_fail = None
                        reason = self.machine.manage(b, self.clock(), self.latest.get(t['root']))
                    except ValueError as exc:
                        self.quote_fail = self.quote_fail or mono
                        reason = None
                        if mono - self.quote_fail > 45 or phase(self.config, self.clock()) in ('FLATTEN', 'CLOSED'):
                            reason = 'QUOTE_FEED_LOST'
                            self.block('QUOTE_STALE_WHILE_HOLDING', error=str(exc)[:60])
                    if reason:
                        try:
                            self.machine.close(reason)
                        except ValueError as exc:
                            self.block('CLOSE_INTERRUPTED', error=str(exc)[:60])
                elif mono >= self.next['account']:
                    try:
                        self.machine.refresh()
                    except ValueError as exc:
                        self.block('ACCOUNT_MONITOR_READ_FAILED', error=str(exc)[:60])
                    self.next['account'] = self.time.monotonic() + self.config['risk']['account_poll_seconds']
                if mono >= self.next['health']:
                    self.health(ph)
                    self.next['health'] = mono + 30
                if kst(self.clock()) >= until or ph == 'CLOSED':
                    break
                if stop.exists():
                    status = 'OPERATOR_STOP'
                    self.block('OPERATOR_STOP_FILE')
                    break
                self.time.sleep(1.0 if self.machine.data['state'] == 'MANAGE' else 3.0)
        except RecoveryRequired as exc:
            status = 'RECOVERY_REQUIRED'
            self.summary.update(reason=str(exc), manual=MANUAL)
        except KeyboardInterrupt:
            status = 'INTERRUPTED'
        except Exception as exc:
            status = 'ERROR'
            self.summary['reason'] = type(exc).__name__ + ':' + str(exc)[:200]
            (self.dir / 'error_traceback.txt').write_text(traceback.format_exc(), encoding='utf-8')
        return self.finish(status)

    def finish(self, status):
        if status != 'RECOVERY_REQUIRED' and self.machine.trade is not None:
            try:
                self.machine.close('RUN_END_FLATTEN' if status == 'COMPLETED' else status + '_FLATTEN')
            except Exception as exc:
                status = 'RECOVERY_REQUIRED'
                self.summary.update(reason='FLATTEN_FAILED:' + type(exc).__name__, manual=MANUAL)
        self.analyst.stop.set()
        result = live._final(self.machine, self.broker, self.dir, self.summary, self.config, account=self.demo, extra={
            'status': status, 'signal_counts': {k: self.counts[k] for k in ('H1', 'H3')}, 'h3_wait_reasons': self.counts['H3_WAIT'],
            'h1_h3_conflicts': self.counts['conflicts'], 'blocked': self.counts['blocked'], 'ownership_overlap_events': self.counts['ownership_overlap'],
            'gamma_polls_read': self.counts['gamma_polls_read'], 'llm_usage': self.analyst.usage(), 'h3_edge_status': 'UNVERIFIED',
            'bar_errors': self.counts['bar_errors']})
        result['by_hypothesis'] = by_hypothesis(result['trades'])
        result['observation_to_order'] = observation_to_order(self.dir)
        result['valuation_end'] = {'at': result['account_after'].get('at'), **(result['account_after'].get('valuation') or {})}
        durable_json(self.dir / 'summary.json', result)
        return result

    def health(self, ph):
        h = {'at': stamp(self.clock()), 'run_id': self.summary['run_id'], 'mode': self.summary['mode'], 'phase': ph,
             'state': self.machine.data['state'], 'owner_blocked': self.owner_blocked, 'signals': {k: self.counts[k] for k in ('H1', 'H3')},
             'h3_wait_reasons': self.counts['H3_WAIT'], 'conflicts': self.counts['conflicts'], 'trades': len(self.machine.data['trades']),
             'realized_net_usd': self.machine.data['realized_net_usd'], 'gamma_last_poll': None if self.reader.last_poll_at is None else self.reader.last_poll_at.isoformat(),
             'gamma_reader': dict(getattr(self.reader, 'counts', {})),
             'llm': self.analyst.usage(), 'last_bar_end': {r: str(f['t']) for r, f in self.latest.items()}}
        durable_json(RUNTIME / HEALTH, h)
        print(json.dumps({k: h[k] for k in ('at', 'phase', 'state', 'signals', 'trades', 'realized_net_usd')}, default=str), flush=True)


def by_hypothesis(trades):
    out = {}
    for t in trades:
        if t.get('entry_price') is None:
            continue
        key = (t.get('purpose') or 'STRATEGY') + ':' + str(t.get('hypothesis'))
        b = out.setdefault(key, {'trades': 0, 'wins': 0, 'net_usd': 0.0})
        b['trades'] += 1
        b['wins'] += (t.get('net_usd') or 0) > 0
        b['net_usd'] = round(b['net_usd'] + (t.get('net_usd') or 0), 2)
    return out


def observation_to_order(directory):
    """For each H3 order: seconds from the Polymarket observation (our receipt) to the entry order intent."""
    from ..common import read_jsonl
    events = {s['signal_id']: s.get('event') for s in read_jsonl(directory / 'signals.jsonl') if s.get('hypothesis') == 'H3' and s.get('event')}
    state = json.loads((directory / 'state.json').read_text(encoding='utf-8'))
    out = []
    for t in state['trades'] + ([state['trade']] if state.get('trade') else []):
        ev = events.get(t.get('signal_id'))
        entry = next((o for o in t['orders'] if not o['closing']), None)
        if ev and entry and ev.get('t_observed'):
            out.append({'trade_id': t['trade_id'], 'market_id': ev.get('market_id'), 'observed_at': ev['t_observed'],
                        'order_sent_at': entry['sent_at'],
                        'seconds': round((datetime.fromisoformat(entry['sent_at']) - datetime.fromisoformat(ev['t_observed'])).total_seconds(), 1)})
    return out


def path_test(run, root, direction):
    """Injected, labelled H3 candidate through the real order path: open, hold up to 90 s under the live exits, close, reconcile."""
    f = run.latest[root]
    s = run.h3[root].path_test_signal(f, direction)
    s['reference_price'] = float(run.broker.book(s['symbol'], wait_seconds=10)['ask' if direction == LONG else 'bid'])
    run.signal_row(s, purpose='DEMO_H3_PATH_TEST')
    if s['decision'] == WAIT:
        return {'status': 'PATH_TEST_BLOCKED_BY_COST_GATE', 'reason': s.get('wait_reason')}
    run.check_owner()
    try:
        run.entry_guard()
    except ValueError as exc:
        return {'status': 'PATH_TEST_BLOCKED', 'reason': str(exc)}
    if not run.machine.open(s, 1, purpose='DEMO_H3_PATH_TEST'):
        return {'status': 'PATH_TEST_ENTRY_NOT_FILLED', 'detail': run.machine.data['trades'][-1].get('exit_reason')}
    deadline = run.time.monotonic() + 90
    reason = None
    while run.time.monotonic() < deadline and reason is None:
        run.time.sleep(1.0)
        try:
            reason = run.machine.manage(run.broker.book(s['symbol'], wait_seconds=2), run.clock(), run.latest.get(root))
        except ValueError:
            reason = None
    run.machine.close(reason or 'PATH_TEST_TIME_EXIT')
    return {'status': 'PATH_TEST_COMPLETE', 'exit_reason': reason or 'PATH_TEST_TIME_EXIT'}


def start(args):
    demo_only()
    config = load_config(getattr(args, 'config', None))
    h3_config = load_h3_config(getattr(args, 'h3_config', None))
    orders = bool(getattr(args, 'demo_orders', False))
    if orders and getattr(args, 'paper', False):
        raise ValueError('PAPER_AND_DEMO_ORDERS_ARE_EXCLUSIVE')
    started = datetime.now(UTC)
    if (RUNTIME / 'STOP').exists():
        raise ValueError('STOP_FILE_PRESENT_REMOVE_BEFORE_START')
    if orders:
        others = order_owner_processes()
        if others:
            raise ValueError('ORDER_OWNERSHIP_CONFLICT:' + ','.join(o['pid'] for o in others))
        if unfinished_runs() or unfinished_runs_everywhere():
            raise ValueError('UNFINISHED_RUN_RECOVER_FIRST')
    readiness = load_signed(config, started, getattr(args, 'readiness', None))
    discovery = json.loads(Path(readiness['discovery_path']).read_text(encoding='utf-8'))
    insts, _ = resolve(discovery, config)
    insts = {r: insts[r] for r in readiness['tradable_roots']}
    edge_path = live.latest_edge()
    edge = json.loads(edge_path.read_text(encoding='utf-8')) if edge_path else {}
    cells = edge.get('cells', {})
    run_id = ('h3demo' if orders else 'h3paper' if args.paper else 'h3observe') + '-' + started.strftime('%Y%m%dT%H%M%S') + '-' + uuid.uuid4().hex[:4]
    directory = RUNTIME / run_id
    directory.mkdir(parents=True, exist_ok=False)
    from week04.overseas.api import ReadClient
    from week04.overseas.demo_run import locks_and_prior_state
    client = ReadClient()
    client.connect()
    summary = {'run_id': run_id, 'mode': 'NH_DEMO_ORDERS' if orders else ('PAPER_SIMULATED_FILLS' if args.paper else 'OBSERVE_NO_ORDERS'),
               'executor': 'week03.competition.event.runner', 'started': stamp(started), 'roots': sorted(insts),
               'hypotheses': getattr(args, 'hypotheses', 'H1,H3'), 'edge_mode': getattr(args, 'edge_mode', 'EXPERIMENTAL_DEMO'),
               'edge_cells': {k: v['status'] for k, v in cells.items()}, 'h3_edge_status': 'UNVERIFIED', 'config_hash': sha(config),
               'edge_file': str(edge_path) if edge_path else None, 'live_params': edge.get('live_params'),
               'h3_config_hash': sha(h3_config), 'readiness_run': readiness['run_id'], 'orders_enabled': orders,
               'window': {k: v.isoformat() for k, v in window(config, kst(started).date()).items()}, 'valuation_start': None}
    durable_json(directory / 'run.json', summary)
    with ExitStack() as stack:
        if orders:
            locks_and_prior_state(client, stack)        # the same account lock the original runner holds
        demo = DemoBroker(client, insts, config, live.STATE_ROOT / 'KILL', orders_enabled=orders, margins=readiness['margins'])
        broker = demo if orders else PaperBroker(lambda s, w: demo.book(s, wait_seconds=w), insts, config, clock=client.clock)
        machine = TradeMachine(broker, directory, config, insts, clock=client.clock, run_id=run_id)
        try:
            machine.start()
        except ValueError as exc:
            summary.update(status='BLOCKED', reason=str(exc))
            durable_json(directory / 'summary.json', summary)
            return summary
        transport = None
        if getattr(args, 'llm_env', None):
            try:
                transport = review.build_transport(directory / 'llm_audit', args.llm_env)
            except Exception as exc:
                summary['llm_unavailable'] = type(exc).__name__ + ':' + str(exc)[:80]
        analyst = TransmissionAnalyst(transport, clock=client.clock, timeout=h3_config['llm']['timeout_seconds'],
                                      max_calls=h3_config['llm']['max_calls'], max_validity_minutes=h3_config['llm']['max_validity_minutes'],
                                      log=lambda row: append_jsonl(directory / 'transmission.jsonl', row))
        reader = GammaReader(getattr(args, 'gamma_dir', None) or h3_config['gamma_dir'], tolerance_seconds=h3_config['past_tolerance_seconds'])
        run = Run(args, config, h3_config, client, demo, broker, machine, insts, cells, directory, summary,
                  analyst=analyst, reader=reader, owner_check=order_owner_processes if orders else (lambda: []), clock=client.clock)
        run.warm_up()
        run.refresh_gamma()
        run.request_views()
        if getattr(args, 'h3_path_test', None):
            summary['purpose'] = 'DEMO_H3_PATH_TEST (injected event; not a Polymarket signal)'
            root, direction = args.h3_path_test.split(':') if ':' in args.h3_path_test else (args.h3_path_test, LONG)
            try:
                summary['path_test'] = path_test(run, root, direction)
            except RecoveryRequired as exc:
                summary['path_test'] = {'status': 'RECOVERY_REQUIRED', 'reason': str(exc), 'manual': MANUAL}
            result = run.finish('COMPLETED' if summary['path_test']['status'] == 'PATH_TEST_COMPLETE' else 'PATH_TEST_' + summary['path_test']['status'])
            after = result.get('account_after', {})
            t = result['trades'][-1] if result['trades'] else {}
            result['H3_PATH_E2E_SUCCESS'] = bool(orders and summary['path_test']['status'] == 'PATH_TEST_COMPLETE' and after.get('flat')
                                                 and t.get('entry_price') is not None and t.get('exit_price') is not None)
            durable_json(directory / 'summary.json', result)
            return result
        until = window(config, kst(started).date())['end']
        if getattr(args, 'duration', None):
            until = min(until, kst(client.clock()) + timedelta(seconds=args.duration))
        return run.loop(until)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--config', help='strategy config (default config/default.json)')
    p.add_argument('--h3-config', help='H3 config (default config/h3.json)')
    p.add_argument('--readiness', help='signed readiness.json (default runtime/readiness.json)')
    p.add_argument('--history', help='NH minute history for warm-up')
    p.add_argument('--llm-env', help='env file with the Claude key; without it H3 can only WAIT (direction unknown)')
    p.add_argument('--gamma-dir', help='Gamma recorder folder (default from h3.json)')
    p.add_argument('--hypotheses', default='H1,H3')
    p.add_argument('--sizing', help='contract sizing JSON (e.g. config/sizing.json); default: risk.max_contracts for every entry')
    p.add_argument('--edge-mode', choices=('VERIFIED_ONLY', 'EXPERIMENTAL_DEMO'), default='EXPERIMENTAL_DEMO')
    p.add_argument('--paper', action='store_true', help='real quotes, simulated fills')
    p.add_argument('--demo-orders', action='store_true', help='NH DEMO orders (single order owner required)')
    p.add_argument('--duration', type=int)
    p.add_argument('--h3-path-test', help='ROOT[:LONG|SHORT] injected H3 candidate through the order path, then exit (needs --demo-orders or --paper)')
    args = p.parse_args(argv)
    if args.h3_path_test and not (args.demo_orders or args.paper):
        p.error('--h3-path-test needs --demo-orders or --paper')
    try:
        result = start(args)
    except ValueError as exc:
        print(json.dumps({'status': 'BLOCKED', 'reason': str(exc), 'orders_sent': 0}))
        return 2
    print(json.dumps(result, indent=1, default=str))
    return 0 if result.get('status') in ('COMPLETED', 'OPERATOR_STOP') else (3 if result.get('status') == 'RECOVERY_REQUIRED' else 2)


if __name__ == '__main__':
    raise SystemExit(main())
