"""Real data through the real executor loop, fake broker only. Sends no order and makes no NH call.

    python -m week03.competition.scripts.h3_real_event_replay --views <views.json> --live-signals <signals.jsonl> --out <dir>

S1  H1 parity: 2026-11-12 15:42-18:00 KST, real NH minute bars, event/runner.Run with H1 only and the edge.json live parameters.
    Its H1 signals are compared with the H1 signals the live H1 runner logged that day.
S2  real H3 event: 2026-11-12 22:45-23:59 KST, the real Gamma recording (D:/PycharmProjects/nh-polymarket-gamma), Claude's real
    transmission views (views.json from event.replay), real NH bars. The trading window is moved to 22:30-23:59 for this path
    replay only (the contest config is not changed). Any H3 candidate goes through select() -> TradeMachine -> scripted broker.
The broker fills at the last completed real bar close (+ the configured spread on the buy side).
"""
from argparse import ArgumentParser
from bisect import bisect_right
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
import copy
import json

from ..common import KST, ROOT, load_config, read_jsonl, sha
from ..event import gamma as gamma_mod, runner as er
from ..event.h3 import load_h3_config
from ..event.replay import StoredViews
from ..execution.machine import TradeMachine
from ..market import bars as bars_mod
from ..market.contracts import instruments as resolve
from ..tests.fakes import Clock, FakeBroker
from ..tests.test_event_h3 import FakeClient, FakeTime

UTC = timezone.utc
DATA = ROOT.parents[1] / 'week04' / 'data' / 'overseas_validation'


class MultiClient(FakeClient):
    """Chart answers per symbol from the recorded NH minute bars, bounded by the fake clock."""

    def __init__(self, clock, series_by_symbol):
        super().__init__(clock, [])
        self.by_symbol = series_by_symbol

    def chart(self, symbol, start, end, count=300):
        self.series = self.by_symbol[symbol]
        return super().chart(symbol, start, end, count)


class BarBroker(FakeBroker):
    """Scripted broker priced from the last completed real bar of each symbol."""

    def __init__(self, clock, series_by_symbol, ticks, spreads):
        super().__init__(clock)
        self.by_symbol, self.ticks, self.spreads = series_by_symbol, ticks, spreads
        self.starts = {s: [b['start'] for b in v] for s, v in series_by_symbol.items()}

    def book(self, symbol, *, wait_seconds=0):
        k = bisect_right(self.starts[symbol], self.clock() - timedelta(minutes=1))
        close = self.by_symbol[symbol][k - 1]['close']
        tick = self.ticks[symbol]
        self.bid, self.ask = round(close, 6), round(close + self.spreads[symbol] * tick, 6)
        return super().book(symbol)

    def place(self, req, **kw):
        if not kw.get('cancel_id'):
            self.book(req['symbol'])
        return super().place(req, **kw)


def environment(name, out, config, insts, series, start):
    folder = out / name
    folder.mkdir(parents=True, exist_ok=True)
    clock = Clock(start.astimezone(UTC))
    by_symbol = {insts[r]['symbol']: series[r] for r in insts}
    broker = BarBroker(clock, by_symbol, {insts[r]['symbol']: insts[r]['tick'] for r in insts},
                       {insts[r]['symbol']: config['costs']['spread_ticks'][r] for r in insts})
    machine = TradeMachine(broker, folder, config, insts, clock=clock, sleep=clock.advance, run_id=name)
    first = machine.start()
    return folder, clock, by_symbol, broker, machine, first


def h1_runner(name, out, *, config, insts, series, start, live_params, history):
    """The H1 runner's own loop (execution/runner._loop), same fakes and data: the H1_ONLY reference."""
    from ..execution import runner as hr
    folder, clock, by_symbol, broker, machine, first = environment(name, out, config, insts, series, start)
    hr.time, hr.RUNTIME, hr.STATE_ROOT = FakeTime(clock), folder / 'rt', folder / 'state'
    (folder / 'rt').mkdir(exist_ok=True)
    args = SimpleNamespace(history=history, llm_env=None, no_events=True, hypotheses='H1,H2', duration=None)
    summary = {'run_id': name, 'mode': 'REAL_DATA_FAKE_BROKER', 'edge_status': 'INSUFFICIENT', 'live_params': live_params,
               'started': {'kst': start.isoformat(), 'utc': start.astimezone(UTC).isoformat()}}
    cells = json.loads((ROOT / 'results' / 'research_20261112' / 'edge.json').read_text(encoding='utf-8'))['cells']
    result = hr._loop(args, config, MultiClient(clock, by_symbol), broker, broker, machine, insts, cells, 'EXPERIMENTAL_DEMO', folder, summary, first)
    return result, folder


def scenario(name, out, *, config, insts, series, start, end, hypotheses, live_params, analyst, reader, h3_config, history=None):
    folder, clock, by_symbol, broker, machine, _ = environment(name, out, config, insts, series, start)
    er.RUNTIME = folder / 'rt'
    (folder / 'rt').mkdir(exist_ok=True)
    args = SimpleNamespace(history=history, hypotheses=hypotheses, edge_mode='EXPERIMENTAL_DEMO')
    summary = {'run_id': name, 'mode': 'REAL_DATA_FAKE_BROKER', 'started': {'kst': start.isoformat(), 'utc': start.astimezone(UTC).isoformat()},
               'valuation_start': None, 'live_params': live_params, 'config_hash': sha(config)}
    cells = json.loads((ROOT / 'results' / 'research_20261112' / 'edge.json').read_text(encoding='utf-8'))['cells']
    run = er.Run(args, config, h3_config, MultiClient(clock, by_symbol), broker, broker, machine, insts, cells, folder, summary,
                 analyst=analyst, reader=reader, owner_check=lambda: [], clock=clock, sleeper=FakeTime(clock))
    run.warm_up()
    result = run.loop(end)
    return result, folder, run


def main(argv=None):
    p = ArgumentParser()
    p.add_argument('--views', required=True, help='views.json written by event.replay with real Claude calls')
    p.add_argument('--live-signals', required=True, help='signals.jsonl of the 2026-11-12 live H1 run')
    p.add_argument('--gamma-dir', default='D:/PycharmProjects/nh-polymarket-gamma')
    p.add_argument('--history', default=str(DATA / 'history_20261113_holdout'))
    p.add_argument('--discovery', default=str(DATA / 'discovery_20261112_mgcmcl' / 'discovery.json'))
    p.add_argument('--out', required=True)
    args = p.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    base = load_config()
    h3_config = load_h3_config()
    discovery = json.loads(Path(args.discovery).read_text(encoding='utf-8'))
    insts, _ = resolve(discovery, base)
    series = {r: bars_mod.load_history(Path(args.history) / (r + '.jsonl'), i['symbol'], i['exchange_code'])[0] for r, i in insts.items()}
    live_params = json.loads((ROOT / 'results' / 'research_20261112' / 'edge.json').read_text(encoding='utf-8'))['live_params']
    report = {'generated_kst': datetime.now(KST).isoformat(), 'orders_sent_to_nh': 0, 'nh_calls': 0, 'config_hash_contest': sha(base)}

    # ---- S0 / S1: H1 parity on the contest window of 2026-11-12 (same data, same fakes, both executors) ----
    def h1_signals(path):
        return sorted((s['root'], str(s['bar_end'])[:16], s['direction']) for s in read_jsonl(path)
                      if s.get('hypothesis') == 'H1' and s.get('decision') not in (None, 'WAIT'))

    def trades(result):
        return [{k: t.get(k) for k in ('root', 'hypothesis', 'direction', 'opened_at', 'exit_reason', 'net_usd')} for t in result['trades']]
    t0, t1 = datetime(2026, 11, 12, 15, 42, tzinfo=KST), datetime(2026, 11, 12, 18, 0, tzinfo=KST)
    warm = str(DATA / 'history_20261112_mgcmcl')                          # the history the live run warmed up from
    r0, f0 = h1_runner('S0_h1_runner_20261112', out, config=copy.deepcopy(base), insts=insts, series=series, start=t0,
                       live_params=live_params, history=warm)
    no_views = StoredViews({}, expires=None)
    r1, f1, run1 = scenario('S1_h3_executor_h1_only_20261112', out, config=copy.deepcopy(base), insts=insts, series=series, start=t0, end=t1,
                            hypotheses='H1', live_params=live_params, analyst=no_views, reader=gamma_mod.GammaReader(Path(args.gamma_dir)),
                            h3_config=h3_config, history=warm)
    ref, mine, live = h1_signals(f0 / 'signals.jsonl'), h1_signals(f1 / 'signals.jsonl'), h1_signals(Path(args.live_signals))
    report['S0_S1'] = {'h1_runner_status': r0['status'], 'executor_status': r1['status'], 'h1_signals_h1_runner': len(ref),
                       'h1_signals_h3_executor': len(mine), 'executors_identical_signals': ref == mine,
                       'only_h1_runner': [x for x in ref if x not in mine], 'only_h3_executor': [x for x in mine if x not in ref],
                       'h1_runner_trades': trades(r0), 'h3_executor_trades': trades(r1),
                       # same minute: the H1 runner reads bars at :03, the executor at :05 (Gamma is written at :02)
                       'executors_identical_trades': [(t['root'], t['direction'], t['opened_at'][:16], t['exit_reason'], t['net_usd']) for t in r0['trades']] ==
                                                     [(t['root'], t['direction'], t['opened_at'][:16], t['exit_reason'], t['net_usd']) for t in r1['trades']],
                       'vs_live_log': {'live_h1_signals': len(live), 'only_live': [x for x in live if x not in ref], 'only_replay': [x for x in ref if x not in live],
                                       'note': 'the live run read bars as they arrived; the replay reads the later download'},
                       'flat': [r0['account_after']['flat'], r1['account_after']['flat']],
                       'engine_params_h3_executor': {r: {'h1': run1.h1[r].h1, 'exit_H1': run1.h1[r].exits['H1']} for r in insts}}

    # ---- S2: the real 23:08 H3 event through the order path ----
    views = json.loads(Path(args.views).read_text(encoding='utf-8'))['views']
    night = copy.deepcopy(base)
    night['window'] = {'warmup_from': '21:00', 'start': '22:30', 'entry_cutoff': '23:50', 'flatten': '23:55', 'end': '23:59'}
    r2, f2, run2 = scenario('S2_real_h3_event_20261112_2308', out, config=night, insts=insts, series=series,
                            start=datetime(2026, 11, 12, 22, 45, tzinfo=KST), end=datetime(2026, 11, 12, 23, 59, tzinfo=KST), hypotheses='H1,H3',
                            live_params=live_params, analyst=StoredViews(views, expires=None),
                            reader=gamma_mod.GammaReader(Path(args.gamma_dir)), h3_config=h3_config)
    decisions = read_jsonl(f2 / 'h3_decisions.jsonl')
    cands = [d for d in decisions if d['decision'] != 'WAIT']
    report['S2'] = {'status': r2['status'], 'window_override_for_replay_only': night['window'], 'h3_decisions': len(decisions),
                    'h3_candidates': [{k: d.get(k) for k in ('bar_end', 'market_id', 'question', 'decision', 'changes_pp', 'futures_return_bp', 'claude_view')}
                                      for d in cands],
                    'h3_wait_reasons': r2['h3_wait_reasons'], 'blocked': r2['blocked'],
                    'trades': [{k: t.get(k) for k in ('root', 'hypothesis', 'direction', 'opened_at', 'closed_at', 'entry_price', 'exit_price',
                                                      'exit_reason', 'net_usd', 'signal_id')} for t in r2['trades']],
                    'orders': len(read_jsonl(f2 / 'orders.jsonl')) if (f2 / 'orders.jsonl').exists() else 0,
                    'account_flat': r2['account_after']['flat'], 'gamma_reader': run2.reader.counts}
    (out / 'report.json').write_text(json.dumps(report, indent=1, default=str, ensure_ascii=False), encoding='utf-8')
    print(json.dumps(report, indent=1, default=str, ensure_ascii=False)[:6000])
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
