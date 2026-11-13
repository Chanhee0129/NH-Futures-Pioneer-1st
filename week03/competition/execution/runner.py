"""Live loop: PREFLIGHT -> WARMUP -> READY -> (signal -> order -> manage -> flat) -> final report.

paper: real NH quotes and bars, simulated fills, no order endpoint.
demo : the same loop; NH DEMO orders only with --demo-orders, today's signed PASS
       readiness, and the shared account lock (week03/week04 runners use the same one).

The order/risk path (bars, quotes, exits, reconciliation) is synchronous and has no
dependency on the LLM reviewer or the event researcher, which run on daemon threads
and are consumed without waiting.
"""
from contextlib import ExitStack
from datetime import datetime, timedelta
from pathlib import Path
import json
import threading
import time
import traceback
import uuid

from week04.overseas.api import ReadClient
from week04.overseas.demo_run import STATE_ROOT, locks_and_prior_state

from ..common import KST, RESULTS, RUNTIME, UTC, append_jsonl, demo_only, durable_json as atomic_json, kst, load_config, phase, sha, stamp, window
from ..market import bars as bars_mod
from ..market.contracts import instruments as resolve
from ..market.features import FeatureBuilder, public
from ..preflight import load_signed
from ..review import llm as review
from ..strategy.hypotheses import HypothesisEngine, apply_event, select, LONG, WAIT
from .broker import DemoBroker, PaperBroker
from .machine import MANUAL, RecoveryRequired, TradeMachine
from .sizing import Sizer, load_sizing

VALUATION_FIELDS = ('tot_acc_aset_wth_amt', 'dps_aset_amt', 'dps_tot_amt', 'cls_pl_amt', 'fut_opint_pl_amt', 'fee', 'ord_psb_amt')


def latest_edge():
    paths = sorted(RESULTS.glob('research_*/edge.json'))
    return paths[-1] if paths else None


def valuation(deposit):
    return {k: deposit.get(k) for k in VALUATION_FIELDS if k in deposit}


class EventFeed:
    """Background Polymarket research. Any failure leaves H3 unverified; H1/H2 never wait on it."""

    def __init__(self, config, directory, bars_provider, *, enabled=True):
        self.config, self.dir, self.bars_provider = config, directory, bars_provider
        self.state = {r: {'status': 'EVENT_UNVERIFIED', 'modifier': None} for r in config['universe']}
        self.last = {'status': 'NOT_RUN'}
        self.stop = threading.Event()
        if enabled:
            threading.Thread(target=self._loop, name='event-research', daemon=True).start()

    def _loop(self):
        from ..research import polymarket
        while not self.stop.is_set():
            try:
                now = datetime.now(UTC)
                result = polymarket.research(now, self.bars_provider(), self.dir)
                self.state = polymarket.event_state(result, now, ttl_seconds=self.config['events']['ttl_seconds'])
                self.last = {'status': result['status'], 'as_of': result.get('as_of'), 'errors': len(result.get('errors', []))}
            except Exception as exc:
                self.last = {'status': 'EVENT_API_UNAVAILABLE', 'error_type': type(exc).__name__}
                self.state = {r: {'status': 'EVENT_UNVERIFIED', 'modifier': None} for r in self.config['universe']}
            self.stop.wait(self.config['events']['refresh_seconds'])

    def for_root(self, root):
        return self.state.get(root) or {'status': 'EVENT_UNVERIFIED', 'modifier': None}


def smoke_signal(inst, book, config):
    """Explicit 1-contract round-trip TEST order. Not a strategy signal and never reported as one."""
    now = datetime.now(UTC)
    ticks = config['strategy']['exit']['min_stop_ticks']
    return {'signal_id': 'ROUNDTRIP-TEST-' + now.strftime('%Y%m%dT%H%M%S'), 'root': inst['root'], 'symbol': inst['symbol'],
            'hypothesis': 'ROUNDTRIP_TEST', 'variant': 'roundtrip_test', 'decision': LONG, 'direction': LONG,
            'bar_end': now, 'reference_price': float(book['ask']), 'atr': None, 'reasons': ['explicit DEMO round-trip test'],
            'features': {}, 'weight': 1.0, 'event': 'NOT_APPLIED',
            'plan': {'risk_ticks': ticks, 'target_ticks': ticks, 'risk_usd': None, 'reward_usd': None, 'cost_usd': None,
                     'reward_to_cost': None, 'stop_basis': 'TEST'}}


def run(args, mode):
    demo_only()
    config = load_config(getattr(args, 'config', None))
    start_time = datetime.now(UTC)
    orders = mode == 'demo' and bool(getattr(args, 'demo_orders', False))
    readiness = load_signed(config, start_time, getattr(args, 'readiness', None))
    discovery = json.loads(Path(readiness['discovery_path']).read_text(encoding='utf-8'))
    insts, _ = resolve(discovery, config)
    roots = [r for r in readiness['tradable_roots'] if not getattr(args, 'roots', None) or r in args.roots.split(',')]
    insts = {r: insts[r] for r in roots}
    if not insts:
        raise ValueError('NO_TRADABLE_ROOT')
    edge_path = Path(args.edge) if getattr(args, 'edge', None) else latest_edge()
    edge = json.loads(edge_path.read_text(encoding='utf-8')) if edge_path and edge_path.is_file() else None
    edge_mode = getattr(args, 'edge_mode', 'VERIFIED_ONLY')
    cells = (edge or {}).get('cells', {})
    run_id = ('demo' if orders else mode if mode == 'paper' else 'observe') + '-' + start_time.strftime('%Y%m%dT%H%M%S') + '-' + uuid.uuid4().hex[:4]
    directory = RUNTIME / run_id
    directory.mkdir(parents=True, exist_ok=False)
    client = ReadClient()
    client.connect()
    clock = client.clock
    summary = {'run_id': run_id, 'mode': 'NH_DEMO_ORDERS' if orders else ('PAPER_SIMULATED_FILLS' if mode == 'paper' else 'OBSERVE_NO_ORDERS'),
               'strategy_mode': edge_mode, 'edge_status': (edge or {}).get('edge_status', 'NOT_EVALUATED'),
               'started': stamp(start_time), 'roots': roots, 'symbols': {r: insts[r]['symbol'] for r in roots},
               'readiness_run': readiness['run_id'], 'config_hash': sha(config), 'orders_enabled': orders,
               'edge_file': str(edge_path) if edge else None, 'edge_cells': {k: v['status'] for k, v in cells.items()},
               'live_params': (edge or {}).get('live_params')}
    atomic_json(directory / 'run.json', summary)
    if (RUNTIME / 'STOP').exists():
        raise ValueError('STOP_FILE_PRESENT_REMOVE_BEFORE_START')
    with ExitStack() as stack:
        if orders:
            locks_and_prior_state(client, stack)        # shared account lock; blocks a concurrent week03/week04 runner
        demo = DemoBroker(client, insts, config, STATE_ROOT / 'KILL', orders_enabled=orders, margins=readiness['margins'])
        broker = demo if orders else PaperBroker(lambda s, w: demo.book(s, wait_seconds=w), insts, config, clock=clock)
        machine = TradeMachine(broker, directory, config, insts, clock=clock, run_id=run_id)
        try:
            first = machine.start()
        except ValueError as exc:
            summary.update(status='BLOCKED', reason=str(exc))
            atomic_json(directory / 'summary.json', summary)
            print(json.dumps(summary, indent=2, default=str))
            return summary
        if getattr(args, 'roundtrip', None):
            return _roundtrip(args, machine, demo, insts, config, directory, summary, orders)
        result = _loop(args, config, client, demo, broker, machine, insts, cells, edge_mode, directory, summary, first)
    return result


def _final(machine, broker, directory, summary, config, extra=None, account=None):
    """Final REST account state: the only basis for a 'flat' claim."""
    try:
        snap = (account or broker).snapshot()
        summary['account_after'] = {'scope': (account or broker).scope, 'positions': snap['positions'], 'pending': snap['pending'],
                                    'flat': not snap['positions'] and not snap['pending'], 'at': stamp(snap['at']),
                                    'valuation': valuation(snap['deposit'])}
    except Exception as exc:
        summary['account_after'] = {'read_success': False, 'error_type': type(exc).__name__}
    d = machine.data
    trades = d['trades']
    summary.update(extra or {})
    summary.update(state=d['state'], finished=stamp(datetime.now(UTC)),
                   nh_order_requests=broker.wire_requests if not broker.is_simulated else 0,
                   nh_order_acks=broker.wire_acks if not broker.is_simulated else 0,
                   simulated_orders=broker.wire_requests if broker.is_simulated else 0,
                   trades=[{k: t.get(k) for k in ('trade_id', 'purpose', 'root', 'symbol', 'direction', 'hypothesis', 'quantity',
                                                 'entry_price', 'exit_price', 'exit_reason', 'gross_usd', 'fee_estimate_usd',
                                                 'fee_actual_usd', 'net_usd', 'opened_at', 'closed_at', 'state')} for t in trades],
                   filled_trades=sum(1 for t in trades if t.get('entry_price') is not None),
                   realized_net_usd=d['realized_net_usd'], open_trade=d['trade'] is not None)
    atomic_json(directory / 'summary.json', summary)
    return summary


def _roundtrip(args, machine, demo, insts, config, directory, summary, orders):
    root = args.roundtrip
    inst = insts[root]
    summary['purpose'] = 'DEMO_ROUNDTRIP_TEST (not a strategy signal)'
    before = machine.broker.snapshot()
    summary['account_before'] = {'positions': before['positions'], 'pending': before['pending'], 'valuation': valuation(before['deposit'])}
    try:
        b = demo.book(inst['symbol'], wait_seconds=10)
        signal = smoke_signal(inst, b, config)
        append_jsonl(directory / 'signals.jsonl', {'at': datetime.now(UTC).isoformat(), **signal, 'bar_end': str(signal['bar_end'])})
        held = machine.open(signal, 1, purpose='DEMO_ROUNDTRIP_TEST')
        if held:
            machine.close('ROUNDTRIP_TEST_CLOSE')
        summary['status'] = 'ROUNDTRIP_COMPLETE' if held else 'ENTRY_NOT_FILLED'
    except RecoveryRequired as exc:
        summary.update(status='RECOVERY_REQUIRED', reason=str(exc), manual=MANUAL)
        print(MANUAL)
    except Exception as exc:
        summary.update(status='ERROR', reason=type(exc).__name__ + ':' + str(exc)[:200])
        (directory / 'error_traceback.txt').write_text(traceback.format_exc(), encoding='utf-8')
    result = _final(machine, machine.broker, directory, summary, config)
    t = result['trades'][0] if result['trades'] else {}
    after = result.get('account_after', {})
    result['ROUNDTRIP_E2E_SUCCESS'] = bool(orders and result.get('status') == 'ROUNDTRIP_COMPLETE' and after.get('flat')
                                           and t.get('entry_price') is not None and t.get('exit_price') is not None)
    atomic_json(directory / 'summary.json', result)
    print(json.dumps(result, indent=2, default=str))
    return result


def _loop(args, config, client, demo, broker, machine, insts, cells, edge_mode, directory, summary, first):
    clock = client.clock
    sizing_cfg = load_sizing(getattr(args, 'sizing', None))        # absent -> FIXED: risk.max_contracts, as before
    sizer = Sizer(config, sizing_cfg)
    summary['sizing'] = {'mode': sizer.mode, 'config_hash': sha(sizing_cfg)}
    today = kst(clock()).date()
    w = window(config, today)
    until = w['end']
    if getattr(args, 'duration', None):
        until = min(until, kst(clock()) + timedelta(seconds=args.duration))
    builders = {r: FeatureBuilder() for r in insts}
    def overrides(root):
        # parameters selected by research on recorded days (never on today's session)
        out = {}
        for h in ('H1', 'H2'):
            lp = (summary.get('live_params') or {}).get(root + ':' + h)
            if lp:
                out[h] = lp['h']
                out['exit_' + h] = lp['exit']
        return out
    engines = {r: HypothesisEngine(r, insts[r], config, overrides=overrides(r),
                                   enabled=tuple((getattr(args, 'hypotheses', None) or 'H1,H2').split(',')))
               for r in insts}
    bars = {r: [] for r in insts}
    latest = {}
    # ---- WARMUP: recorded history (volume profile) + the live chart; no orders from warm-up bars ----
    history = Path(args.history) if getattr(args, 'history', None) else None
    for r, inst in insts.items():
        seed = []
        if history and (history / (r + '.jsonl')).is_file():
            seed, _ = bars_mod.load_history(history / (r + '.jsonl'), inst['symbol'], inst['exchange_code'])
        body = client.chart(inst['symbol'], kst(clock()) - timedelta(days=2), kst(clock()), 300)
        live, _ = bars_mod.parse_body(body, inst['symbol'], inst['exchange_code'], client.last_received)
        index = {b['start']: b for b in seed}
        index.update({b['start']: b for b in live})           # the live response is the newest truth for overlaps
        bars[r] = [index[k] for k in sorted(index)]
        for bar in bars[r]:
            latest[r] = builders[r].push(bar)
            engines[r].on_bar(latest[r])                       # advances hypothesis state; warm-up signals are discarded
    append_jsonl(directory / 'events.jsonl', {'at': clock().isoformat(), 'state': 'WARMUP', 'bars': {r: len(v) for r, v in bars.items()},
                                              'last_bar_end': {r: str(latest[r]['t']) for r in latest},
                                              'ready': {r: latest[r]['ready'] for r in latest}})
    # ---- advisory components (never awaited) ----
    try:
        transport = review.build_transport(directory / 'llm_audit', getattr(args, 'llm_env', None)) if getattr(args, 'llm_env', None) else None
        llm_error = None if transport else 'LLM_ENV_NOT_GIVEN'
    except Exception as exc:
        transport, llm_error = None, type(exc).__name__ + ':' + str(exc)[:80]
    reviewer = review.Reviewer(config, transport, clock=clock)
    events = EventFeed(config, directory / 'event_research', lambda: {r: [{'start': b['start'].isoformat(), 'close': b['close']} for b in bars[r][-1500:]]
                                                   for r in bars}, enabled=not getattr(args, 'no_events', False))
    summary.update(llm={'mode': config['llm']['mode'], 'model': reviewer.model_version, 'unavailable': llm_error},
                   valuation_start=None, window={k: v.isoformat() for k, v in w.items()})
    state = {'next_bars': 0.0, 'next_account': 0.0, 'next_health': 0.0, 'next_context': 0.0, 'quote_fail_since': None,
             'signals': 0, 'actionable': 0, 'blocked': {}, 'llm_rows': 0, 'bar_errors': 0, 'loops': 0, 'last_quote': None}

    def block(code, /, **fields):
        # positional-only: callers pass detail fields such as reason=... as keywords
        state['blocked'][code] = state['blocked'].get(code, 0) + 1
        append_jsonl(directory / 'risk.jsonl', {'at': clock().isoformat(), 'blocked': code, **fields})

    def poll_bars(now):
        fresh = []
        for r, inst in insts.items():
            try:
                body = client.chart(inst['symbol'], kst(now) - timedelta(days=1), kst(now), 30)
                got, _ = bars_mod.parse_body(body, inst['symbol'], inst['exchange_code'], client.last_received)
                bars[r], added = bars_mod.merge(bars[r], got)
            except Exception as exc:
                state['bar_errors'] += 1
                block('BAR_FEED_ERROR', root=r, error=str(exc)[:80] if isinstance(exc, ValueError) else type(exc).__name__)
                continue
            for bar in added:
                f = builders[r].push(bar)
                latest[r] = f
                produced = [apply_event(s, events.for_root(r)) for s in engines[r].on_bar(f)]
                age = (clock() - f['t']).total_seconds()
                if not produced:
                    append_jsonl(directory / 'signals.jsonl', {'at': clock().isoformat(), 'root': r, 'bar_end': str(f['t']),
                                                               'decision': WAIT, 'hypothesis': 'H0', 'reason': 'NO_H1_H2_CONDITION' if f['ready'] else 'FEATURES_NOT_READY',
                                                               'close': f['close'], 'bar_age_seconds': round(age, 1)})
                for s in produced:
                    state['signals'] += 1
                    append_jsonl(directory / 'signals.jsonl', {'at': clock().isoformat(), **s, 'bar_end': str(s['bar_end']),
                                                               'bar_age_seconds': round(age, 1),
                                                               'edge_cell': cells.get(r + ':' + s['hypothesis'])})
                    if age <= config['risk']['bar_ttl_seconds']:
                        fresh.append(s)
                    else:
                        block('SIGNAL_BAR_STALE', signal_id=s['signal_id'], age=round(age, 1))
        return fresh

    def llm_payload(kind, signal=None):
        now = clock()
        evidence = []
        for r in latest:
            evidence += review.evidence_rows(r, public(latest[r]))
        d = machine.data
        return {'review_id': kind + '-' + now.strftime('%H%M%S') + '-' + uuid.uuid4().hex[:4], 'as_of': now.isoformat(), 'kind': kind,
                'engine_decision': None if signal is None else {k: signal[k] for k in ('signal_id', 'root', 'symbol', 'hypothesis', 'variant',
                                                                                    'decision', 'direction', 'reasons', 'plan', 'weight')},
                'evidence': evidence,
                'event': {'status': events.last.get('status'), 'by_root': {r: events.for_root(r)['status'] for r in insts}},
                'costs_usd': {'fee_per_side': config['costs']['fee_per_side_usd'], 'slippage_ticks': config['costs']['slippage_ticks'],
                              'tick_value': {r: insts[r]['tick_value'] for r in insts}},
                'position_and_risk': {'state': d['state'], 'realized_net_usd': d['realized_net_usd'],
                                      'loss_limit_usd': config['risk']['strategy_loss_limit_usd'],
                                      'trades_today': len(d['trades']), 'max_contracts': config['risk']['max_contracts']},
                'seconds_to_entry_cutoff': max(0, int((w['entry_cutoff'] - kst(now)).total_seconds())),
                'edge_status': summary['edge_status'], 'strategy_mode': edge_mode}

    exit_code = 'COMPLETED'
    try:
        while True:
            now = clock()
            ph = phase(config, now)
            mono = time.monotonic()
            state['loops'] += 1
            if machine.data['state'] not in ('READY', 'MANAGE'):
                # a REST failure interrupted an order sequence: reconcile by inquiry and flatten, never re-enter
                block('ORDER_SEQUENCE_INTERRUPTED', state=machine.data['state'])
                machine.recover()
            if summary['valuation_start'] is None and ph != 'PRE_WINDOW':
                try:
                    snap = broker.snapshot() if not broker.is_simulated else demo.snapshot()
                    summary['valuation_start'] = {'at': stamp(now), 'basis': 'NH DEMO deposit inquiry (direct)', **valuation(snap['deposit'])}
                    atomic_json(directory / 'valuation_start.json', summary['valuation_start'])
                except Exception as exc:
                    block('VALUATION_READ_FAILED', error=type(exc).__name__)
                    summary['valuation_start'] = {'at': stamp(now), 'error': type(exc).__name__}
            fresh = []
            if mono >= state['next_bars']:
                fresh = poll_bars(now)
                second = kst(clock()).second
                state['next_bars'] = time.monotonic() + ((63 - second) % 60 or 60)     # next minute boundary + 3 s
            # ---- entries: quant decides and sends; the LLM is queued in parallel ----
            if fresh and machine.data['state'] == 'READY':
                chosen, rejected = select(fresh, cells, edge_mode, config['universe'])
                for r in rejected:
                    block('SIGNAL_NOT_TRADED', **r)
                if chosen is not None:
                    state['actionable'] += 1
                    status = reviewer.submit('signal:' + chosen['signal_id'], llm_payload('SIGNAL_REVIEW', chosen), priority=True)
                    append_jsonl(directory / 'llm_reviews.jsonl', {'at': clock().isoformat(), 'signal_id': chosen['signal_id'], 'submit': status})
                    if ph != 'ENTRY_ALLOWED':
                        block('ENTRY_WINDOW_' + ph, signal_id=chosen['signal_id'])
                    elif (STATE_ROOT / 'KILL').exists():
                        block('KILL_SWITCH', signal_id=chosen['signal_id'])
                    else:
                        try:
                            machine.entry_guard()
                            qty, sized = sizer.quantity(chosen, broker=broker, demo=demo, machine=machine, instrument=insts[chosen['root']])
                            if sizer.mode != 'FIXED':
                                append_jsonl(directory / 'sizing.jsonl', {'at': clock().isoformat(), 'signal_id': chosen['signal_id'], **sized})
                            if qty <= 0:
                                block('SIZING_ZERO', signal_id=chosen['signal_id'], reason=sized.get('reason'))
                            elif not machine.open(chosen, qty):
                                block('ENTRY_NOT_FILLED', signal_id=chosen['signal_id'],
                                      detail=machine.data['trades'][-1].get('exit_reason'))
                        except ValueError as exc:
                            block(str(exc)[:80], signal_id=chosen['signal_id'])
            elif fresh:
                for s in fresh:
                    block('SIGNAL_WHILE_' + machine.data['state'], signal_id=s['signal_id'])
            # ---- position management: quotes only, independent of LLM/events ----
            if machine.data['state'] == 'MANAGE':
                t = machine.trade
                try:
                    b = broker.book(t['symbol'], wait_seconds=2)
                    state['quote_fail_since'] = None
                    state['last_quote'] = clock().isoformat()
                    reason = machine.manage(b, clock(), latest.get(t['root']))
                except ValueError as exc:
                    state['quote_fail_since'] = state['quote_fail_since'] or mono
                    reason = None
                    if mono - state['quote_fail_since'] > 45 or phase(config, clock()) in ('FLATTEN', 'CLOSED'):
                        reason = 'QUOTE_FEED_LOST' if phase(config, clock()) not in ('FLATTEN', 'CLOSED') else 'TIME_FLATTEN'
                        block('QUOTE_STALE_WHILE_HOLDING', error=str(exc)[:60])
                if reason:
                    try:
                        machine.close(reason)
                    except ValueError as exc:                      # transient REST failure: retried by the next loop
                        block('CLOSE_INTERRUPTED', error=str(exc)[:60])
            elif mono >= state['next_account']:
                try:
                    machine.refresh()                              # account monitor: foreign orders / position drift
                    state['account_errors'] = 0
                except ValueError as exc:
                    state['account_errors'] = state.get('account_errors', 0) + 1
                    block('ACCOUNT_MONITOR_READ_FAILED', error=str(exc)[:60])
                    if state['account_errors'] >= 10:
                        raise
                state['next_account'] = time.monotonic() + config['risk']['account_poll_seconds']
            # ---- advisory: periodic context review and result collection ----
            if mono >= state['next_context'] and ph in ('ENTRY_ALLOWED', 'NO_NEW_ENTRY') and latest:
                reviewer.submit('context:' + kst(now).strftime('%H%M'), llm_payload('CONTEXT_REVIEW'))
                state['next_context'] = mono + config['llm']['context_review_seconds']
            for row in reviewer.drain():
                state['llm_rows'] += 1
                append_jsonl(directory / 'llm_reviews.jsonl', row)
            if mono >= state['next_health']:
                health = {'at': stamp(clock()), 'run_id': summary['run_id'], 'mode': summary['mode'], 'phase': ph, 'state': machine.data['state'],
                          'order_monitor_alive': True, 'account_monitor_alive': True, 'loops': state['loops'],
                          'last_bar_end': {r: str(latest[r]['t']) for r in latest}, 'last_quote': state['last_quote'],
                          'signals': state['signals'], 'actionable': state['actionable'], 'blocked': state['blocked'],
                          'trades': len(machine.data['trades']), 'realized_net_usd': machine.data['realized_net_usd'],
                          'llm': {**reviewer.usage(), 'rows': state['llm_rows']}, 'event': events.last,
                          'nh_order_requests': broker.wire_requests if not broker.is_simulated else 0}
                atomic_json(directory / 'health.json', health)
                atomic_json(RUNTIME / 'health.json', health)
                print(json.dumps({k: health[k] for k in ('at', 'phase', 'state', 'signals', 'actionable', 'trades', 'realized_net_usd')}, default=str), flush=True)
                state['next_health'] = mono + 30
            if kst(clock()) >= until or (ph == 'CLOSED'):
                break
            if (RUNTIME / 'STOP').exists():
                # operator stop: flatten what is held (below) and end the run; the file must be removed before the next start
                exit_code = 'OPERATOR_STOP'
                block('OPERATOR_STOP_FILE')
                break
            time.sleep(1.0 if machine.data['state'] == 'MANAGE' else 3.0)
    except RecoveryRequired as exc:
        exit_code = 'RECOVERY_REQUIRED'
        summary.update(reason=str(exc), manual=MANUAL)
        print(MANUAL, flush=True)
    except KeyboardInterrupt:
        exit_code = 'INTERRUPTED'
    except Exception as exc:
        exit_code = 'ERROR'
        summary['reason'] = type(exc).__name__ + ':' + str(exc)[:200]
        (directory / 'error_traceback.txt').write_text(traceback.format_exc(), encoding='utf-8')
    # ---- always: flatten what we hold, then report from REST ----
    if exit_code != 'RECOVERY_REQUIRED' and machine.trade is not None:
        try:
            machine.close('RUN_END_FLATTEN' if exit_code == 'COMPLETED' else exit_code + '_FLATTEN')
        except RecoveryRequired as exc:
            exit_code = 'RECOVERY_REQUIRED'
            summary.update(reason=str(exc), manual=MANUAL)
            print(MANUAL, flush=True)
        except Exception as exc:
            exit_code = 'RECOVERY_REQUIRED'
            summary.update(reason='FLATTEN_FAILED:' + type(exc).__name__, manual=MANUAL)
            print(MANUAL, flush=True)
    events.stop.set()
    reviewer.close(wait=20)
    for row in reviewer.drain():
        state['llm_rows'] += 1
        append_jsonl(directory / 'llm_reviews.jsonl', row)
    result = _final(machine, broker, directory, summary, config, account=demo, extra={
        'status': exit_code, 'signals': state['signals'], 'actionable_signals': state['actionable'], 'blocked': state['blocked'],
        'llm_usage': reviewer.usage(), 'llm_rows': state['llm_rows'], 'event_feed': events.last, 'bar_errors': state['bar_errors']})
    if broker.is_simulated:
        result['account_after']['note'] = 'real DEMO account read; paper fills never touch it'
    result['valuation_end'] = {'at': result['account_after'].get('at'), **(result['account_after'].get('valuation') or {})}
    atomic_json(directory / 'summary.json', result)
    print(json.dumps(result, indent=2, default=str), flush=True)
    return result
