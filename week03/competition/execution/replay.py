"""Offline replay of one recorded day through the REAL live loop with a research engine.

    python -m week03.competition.execution.replay --history <dir> --discovery <discovery.json> \
        --day 2026-11-11 --engine H1C [--out <dir>]

Purpose: an execution test for candidate entry rules that is completely independent of the
running DEMO runner. It opens no NH connection, takes no account lock, and writes only under
its own output folder (the live runtime/health.json is never touched). Inside this process only,
the loop's engine class, clock and time source are replaced:

* bars come from the recorded history, released minute by minute on a simulated clock;
* quotes are interpolated inside the current recorded bar (open -> close) with the observed spread;
* orders go to the PaperBroker (simulated fills), through the same TradeMachine, limits and exits.

After the run the invariants the live strategy must keep are checked from the ledger: one
contract, one position at a time, unique order keys, entries only 15:00-17:50, flat by 17:55,
loss limit, daily trade cap. Signal times are compared with the offline backtest generator.
P&L from a replay is NOT evidence of edge (interpolated quotes); it only proves the path runs.
"""
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
import argparse
import json

from ..common import KST, RESULTS, UTC, load_config, parse_hm, read_jsonl
from ..market import bars as bars_mod
from ..market.contracts import instruments as resolve
from ..market.features import build
from ..research import backtest
from ..strategy.candidates import CandidateEngine
from ..strategy.hypotheses import WAIT, round_to_tick
from . import runner
from .broker import PaperBroker
from .machine import TradeMachine


class SimClock:
    def __init__(self, at):
        self.at = at

    def __call__(self):
        return self.at

    def advance(self, seconds):
        self.at += timedelta(seconds=seconds)


class SimTime:
    def __init__(self, clock):
        self.clock, self.origin = clock, clock()

    def monotonic(self):
        return (self.clock() - self.origin).total_seconds()

    def sleep(self, seconds):
        self.clock.advance(seconds)


class ReplayFeed:
    """Recorded bars exposed like ReadClient.chart; nothing after the simulated time is visible."""

    def __init__(self, clock, series_by_symbol, warm_bars=12000):
        self.clock, self.series, self.warm_bars = clock, series_by_symbol, warm_bars
        self.last_received = clock()

    def visible(self, symbol):
        now = self.clock()
        series = self.series[symbol]
        lo, hi = 0, len(series)
        while lo < hi:                                       # first bar starting after now
            mid = (lo + hi) // 2
            if series[mid]['start'] <= now:
                lo = mid + 1
            else:
                hi = mid
        return series[:lo]

    def chart(self, symbol, start, end, count=300):
        self.last_received = self.clock()
        rows = self.visible(symbol)[-(self.warm_bars if count >= 300 else count):]
        raw = [{'occurs1_ref_dt': b['start'].astimezone(KST).strftime('%Y%m%d'), 'occurs1_exch_tm': b['start'].astimezone(KST).strftime('%H%M%S'),
                'occurs1_open_pric': repr(b['open']), 'occurs1_high_pric': repr(b['high']), 'occurs1_low_pric': repr(b['low']),
                'occurs1_close_pric': repr(b['close']), 'occurs1_cum_trd_qty': str(b['volume'])} for b in reversed(rows)]
        return {'sym': '', 'exch_cd': 'FCME', 'nrec': str(len(raw)), 'Occurs1': raw}

    def quote(self, symbol, inst, spread_ticks):
        now = self.clock()
        rows = self.visible(symbol)
        bar = rows[-1]
        if bar['end'] > now:                                 # inside the forming bar: walk from open to close
            fraction = (now - bar['start']).total_seconds() / 60
            mid = bar['open'] + (bar['close'] - bar['open']) * fraction
        else:
            mid = bar['close']
        tick = inst['tick']
        bid = round_to_tick(mid - spread_ticks / 2 * tick, tick)
        return {'bid': Decimal(str(bid)), 'ask': Decimal(str(round_to_tick(bid + spread_ticks * tick, tick))),
                'bid_qty': 5, 'ask_qty': 5, 'at': now}


def check_invariants(directory, config, day):
    """Ledger-based checks of the rules the live strategy must keep."""
    w = config['window']
    start, cutoff, flatten = (datetime.combine(day, parse_hm(w[k]), KST) for k in ('start', 'entry_cutoff', 'flatten'))
    state = json.loads((directory / 'state.json').read_text(encoding='utf-8'))
    orders = read_jsonl(directory / 'orders.jsonl')
    intents = [o for o in orders if o['note'] == 'intent']
    keys = [o['key'] for o in intents]
    position, peak = 0, 0
    for row in read_jsonl(directory / 'positions.jsonl'):
        position = row['quantity']
        peak = max(peak, abs(position))
    entries = [o for o in intents if not o['closing']]
    trades = [t for t in state['trades'] if t.get('entry_price') is not None]
    running, entered_after_limit = 0.0, False
    for t in trades:
        if running <= -config['risk']['strategy_loss_limit_usd']:
            entered_after_limit = True
        running += t['net_usd']
    checks = {
        'unique_order_keys': len(keys) == len(set(keys)),
        'max_one_contract_per_order': all(o['quantity'] <= config['risk']['max_contracts'] for o in intents),
        'never_more_than_one_contract_held': peak <= config['risk']['max_contracts'],
        'entries_inside_15_00_to_17_50': all(start <= datetime.fromisoformat(o['sent_at']).astimezone(KST) < cutoff for o in entries),
        'every_trade_closed_by_17_56': all(datetime.fromisoformat(t['closed_at']).astimezone(KST) <= flatten + timedelta(seconds=60) for t in trades),
        'flat_at_end': state['trade'] is None and position == 0 and state['state'] == 'READY',
        'no_entry_after_loss_limit': not entered_after_limit,
        'daily_trade_cap': len(trades) <= config['risk']['max_trades_per_day'],
        'every_filled_entry_has_a_filled_exit': all(t.get('exit_price') is not None for t in trades),
    }
    return checks, trades


def replay(args):
    config = load_config(getattr(args, 'config', None))
    day = datetime.strptime(args.day, '%Y-%m-%d').date()
    discovery = json.loads(Path(args.discovery).read_text(encoding='utf-8'))
    insts, _ = resolve(discovery, config)
    roots = args.roots.split(',')
    insts = {r: insts[r] for r in roots}
    series = {}
    for r, inst in insts.items():
        series[inst['symbol']], _ = bars_mod.load_history(Path(args.history) / (r + '.jsonl'), inst['symbol'], inst['exchange_code'])
    out = Path(args.out) if args.out else RESULTS / 'candidate_research_replay' / ('%s_%s' % (args.engine.replace(',', '+'), args.day))
    if out.exists() and any(out.iterdir()):
        raise ValueError('REPLAY_OUTPUT_FOLDER_NOT_EMPTY')
    out.mkdir(parents=True, exist_ok=True)
    clock = SimClock(datetime.combine(day, parse_hm('14:55'), KST).astimezone(UTC))
    feed = ReplayFeed(clock, series)
    by_symbol = {i['symbol']: i for i in insts.values()}
    spreads = config['costs']['spread_ticks']
    quotes = lambda symbol, wait: feed.quote(symbol, by_symbol[symbol], spreads[by_symbol[symbol]['root']])
    broker = PaperBroker(quotes, insts, config, clock=clock)
    machine = TradeMachine(broker, out, config, insts, clock=clock, sleep=clock.advance, run_id='replay')
    first = machine.start()
    # in-process substitutions only; the running DEMO process is a different interpreter and is unaffected
    runner.time = SimTime(clock)
    runner.HypothesisEngine = CandidateEngine
    runner.RUNTIME = out / 'runtime'
    runner.STATE_ROOT = out / 'state'
    runner.RUNTIME.mkdir()
    names = args.engine.split(',')
    cells = {r + ':' + n: {'status': 'INSUFFICIENT', 'score': None} for r in roots for n in names}
    summary = {'run_id': 'replay', 'mode': 'REPLAY_SIMULATED_FILLS', 'edge_status': 'REPLAY', 'live_params': None,
               'started': {'kst': args.day, 'utc': args.day}}
    loop_args = SimpleNamespace(history=None, llm_env=None, no_events=True, hypotheses=args.engine, duration=None)
    import contextlib
    import io
    with contextlib.redirect_stdout(io.StringIO()):
        result = runner._loop(loop_args, config, feed, broker, broker, machine, insts, cells, 'EXPERIMENTAL_DEMO', out, summary, first)
    checks, trades = check_invariants(out, config, day)
    # signal parity with the offline generator (same engine, same default parameters)
    live_signals = sorted((s['root'], str(s['bar_end'])[:16], s['hypothesis'], s['direction'])
                          for s in read_jsonl(out / 'signals.jsonl')
                          if s.get('hypothesis') in names and s.get('decision') != WAIT
                          and datetime.fromisoformat(str(s['bar_end'])).astimezone(KST).time() >= parse_hm(config['window']['start']))
    offline = []
    start = parse_hm(config['window']['start'])
    for r, inst in insts.items():
        rows = build(series[inst['symbol']])
        days = {d: v for d, v in backtest.day_windows(rows, config).items() if d == day}
        if not days:
            continue
        engine = CandidateEngine(r, inst, config, enabled=tuple(names))
        span = days[day]
        for i in range(span['first'], span['window'][-1] + 1):
            for s in engine.on_bar(rows[i]):
                if s['decision'] != WAIT and rows[i]['t'].astimezone(KST).time() >= start:
                    offline.append((r, str(s['bar_end'])[:16], s['hypothesis'], s['direction']))
    offline.sort()
    common = len(set(live_signals) & set(offline))
    report = {'day': args.day, 'engine': names, 'roots': roots, 'status': result['status'], 'reason': result.get('reason'),
              'signals': result['signals'], 'actionable_signals': result['actionable_signals'], 'blocked': result['blocked'],
              'filled_trades': len(trades), 'realized_net_usd_replay_not_evidence': result['realized_net_usd'],
              'invariants': checks, 'all_invariants_hold': all(checks.values()),
              'signal_parity': {'loop_signals': len(live_signals), 'offline_generator_signals': len(offline), 'common': common,
                                'only_in_loop': sorted(set(live_signals) - set(offline))[:10],
                                'only_offline': sorted(set(offline) - set(live_signals))[:10]},
              'trades': [{k: t.get(k) for k in ('root', 'hypothesis', 'direction', 'entry_price', 'exit_price', 'exit_reason', 'net_usd',
                                               'opened_at', 'closed_at')} for t in trades],
              'EXECUTION_TEST_PASS': bool(result['status'] == 'COMPLETED' and all(checks.values()))}
    (out / 'replay_report.json').write_text(json.dumps(report, indent=2, default=str), encoding='utf-8')
    return report


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--history', required=True)
    p.add_argument('--discovery', required=True)
    p.add_argument('--day', required=True, help='KST date present in the history, e.g. 2026-11-11')
    p.add_argument('--engine', default='H1C', help='comma-separated: H1,H2,H1S,H1C,H1SC,H2R')
    p.add_argument('--roots', default='MGC,MCL')
    p.add_argument('--out')
    p.add_argument('--config')
    report = replay(p.parse_args(argv))
    print(json.dumps({k: report[k] for k in ('day', 'engine', 'status', 'reason', 'signals', 'actionable_signals', 'blocked', 'filled_trades',
                                             'all_invariants_hold', 'invariants', 'signal_parity', 'EXECUTION_TEST_PASS')}, indent=1, default=str))


if __name__ == '__main__':
    main()
