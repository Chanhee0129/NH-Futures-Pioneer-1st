"""End-to-end run of the live loop on a fake clock: bars -> signals -> selection -> order -> manage -> flat.

The real `_loop` runs unmodified. Time, the NH chart feed, quotes, the account and the hypothesis
engine are scripted, so the test covers the paths a quiet market never reaches: a signal in a FAIL
cell, an accepted entry, a target exit, the entry cutoff, the 17:55 flatten and the final report.
"""
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
import json

import pytest

from week03.competition.common import KST, UTC, read_jsonl
from week03.competition.execution import runner
from week03.competition.execution.machine import TradeMachine
from .fakes import Clock, FakeBroker, bars, config, instruments


class FakeTime:
    """Stands in for the `time` module inside runner: sleeping advances the fake clock."""

    def __init__(self, clock):
        self.clock, self.origin = clock, clock()

    def monotonic(self):
        return (self.clock() - self.origin).total_seconds()

    def sleep(self, seconds):
        self.clock.advance(seconds)


class FakeClient:
    def __init__(self, clock, series):
        self.clock, self.series = clock, series
        self.last_received = clock()

    def chart(self, symbol, start, end, count=300):
        now = self.clock()
        self.last_received = now
        rows = [b for b in self.series if b['start'] <= now][-count:]
        raw = [{'occurs1_ref_dt': b['start'].strftime('%Y%m%d'), 'occurs1_exch_tm': b['start'].strftime('%H%M%S'),
                'occurs1_open_pric': str(b['open']), 'occurs1_high_pric': str(b['high']), 'occurs1_low_pric': str(b['low']),
                'occurs1_close_pric': str(b['close']), 'occurs1_cum_trd_qty': str(b['volume'])} for b in reversed(rows)]
        return {'sym': '', 'exch_cd': 'FCME', 'nrec': str(len(raw)), 'Occurs1': raw}


def scripted_signal(f, hypothesis, direction='LONG'):
    return {'signal_id': 'MGC-%s-%s' % (f['t'].strftime('%H%M'), hypothesis), 'root': 'MGC', 'symbol': 'MGCZ26',
            'hypothesis': hypothesis, 'variant': 'scripted', 'decision': direction, 'direction': direction, 'bar_end': f['t'],
            'reference_price': f['close'], 'atr': f['atr'], 'reasons': ['scripted'], 'features': {}, 'weight': 1.0,
            'event': 'NOT_APPLIED', 'exit': {'trail_after_r': 99, 'trail_atr': 2.0, 'max_holding_seconds': 99999},
            'plan': {'risk_ticks': 20, 'target_ticks': 10, 'risk_usd': 27, 'reward_usd': 10, 'cost_usd': 7, 'reward_to_cost': 2.5,
                     'stop_basis': 'ATR'}}


def run_loop(tmp_path, monkeypatch, script, price_at, *, start=(17, 30), cells=None, cooldown=0):
    clock = Clock(datetime(2026, 11, 12, *start, tzinfo=KST).astimezone(UTC))
    series = bars(400, start=datetime(2026, 11, 12, 12, 0, tzinfo=KST), seed=7, vol=0.1)

    class Engine:
        def __init__(self, root, inst, cfg, **kw):
            pass

        def on_bar(self, f, spread_ticks=None):
            hypothesis = script.get(f['t'].astimezone(KST).strftime('%H:%M'))
            return [scripted_signal(f, hypothesis)] if hypothesis else []

    class Broker(FakeBroker):
        def book(self, symbol, *, wait_seconds=0):
            bid = price_at(self.clock().astimezone(KST))
            self.bid, self.ask = bid, round(bid + 0.2, 1)
            return super().book(symbol)

    cfg = config()
    cfg['risk']['cooldown_seconds'] = cooldown
    broker = Broker(clock)
    machine = TradeMachine(broker, tmp_path, cfg, instruments(), clock=clock, sleep=clock.advance, run_id='loop')
    first = machine.start()
    monkeypatch.setattr(runner, 'time', FakeTime(clock))
    monkeypatch.setattr(runner, 'HypothesisEngine', Engine)
    monkeypatch.setattr(runner, 'RUNTIME', tmp_path / 'rt')
    monkeypatch.setattr(runner, 'STATE_ROOT', tmp_path / 'state')
    (tmp_path / 'rt').mkdir()
    args = SimpleNamespace(history=None, llm_env=None, no_events=True, hypotheses='H1,H2', duration=None)
    summary = {'run_id': 'loop', 'mode': 'NH_DEMO_ORDERS', 'edge_status': 'INSUFFICIENT', 'live_params': None,
               'started': {'kst': 'x', 'utc': 'x'}}
    cells = cells or {'MGC:H1': {'status': 'INSUFFICIENT', 'score': -5.0}, 'MGC:H2': {'status': 'FAIL', 'score': -14.0}}
    result = runner._loop(args, cfg, FakeClient(clock, series), broker, broker, machine, instruments(), cells,
                          'EXPERIMENTAL_DEMO', tmp_path, summary, first)
    return result, broker, clock, machine


def test_loop_trades_allowed_cell_skips_fail_cell_and_ends_flat(tmp_path, monkeypatch):
    script = {'17:33': 'H2', '17:36': 'H1', '17:51': 'H1'}
    # flat market, then the bid rallies 1.5 points at 17:40 (target is +1.0 from the fill)
    price_at = lambda t: 4001.7 if (t.hour, t.minute) >= (17, 40) else 4000.0
    result, broker, clock, machine = run_loop(tmp_path, monkeypatch, script, price_at)
    assert result['status'] == 'COMPLETED', result.get('reason')
    assert result['signals'] == 3 and result['actionable_signals'] == 2
    assert result['blocked']['SIGNAL_NOT_TRADED'] == 1                      # the H2 signal sits in a FAIL cell
    assert result['blocked']['ENTRY_WINDOW_NO_NEW_ENTRY'] == 1              # 17:51 is past the 17:50 cutoff
    assert result['filled_trades'] == 1 and result['nh_order_requests'] == 2
    trade = result['trades'][0]
    assert trade['hypothesis'] == 'H1' and trade['exit_reason'] == 'TARGET' and trade['net_usd'] > 0
    assert result['account_after']['flat'] is True and broker.snapshot()['positions'] == {}
    assert clock().astimezone(KST).strftime('%H:%M') == '18:00'             # the loop ran to the end of the window
    risk = read_jsonl(tmp_path / 'risk.jsonl')
    assert any(r['blocked'] == 'SIGNAL_NOT_TRADED' and 'EDGE_FAIL' in r['reason'] for r in risk)
    waits = [s for s in read_jsonl(tmp_path / 'signals.jsonl') if s.get('hypothesis') == 'H0']
    assert waits, 'bars without a hypothesis must be logged as H0 WAIT'
    assert json.loads((tmp_path / 'rt' / 'health.json').read_text())['order_monitor_alive'] is True
    assert result['valuation_start'] is not None and result['valuation_end'] is not None


def test_loop_flattens_an_open_position_at_17_55(tmp_path, monkeypatch):
    result, broker, clock, machine = run_loop(tmp_path, monkeypatch, {'17:45': 'H1'}, lambda t: 4000.0, start=(17, 40))
    assert result['status'] == 'COMPLETED', result.get('reason')
    trade = result['trades'][0]
    assert trade['exit_reason'] == 'TIME_FLATTEN'
    closed = datetime.fromisoformat(trade['closed_at']).astimezone(KST)
    assert (closed.hour, closed.minute) == (17, 55)
    assert result['account_after']['flat'] is True and result['open_trade'] is False


def test_loop_stops_at_stop_loss_and_respects_cooldown(tmp_path, monkeypatch):
    # stop is 2.0 points below the fill; the bid drops 3 points at 17:38; a second signal arrives inside the cooldown
    price_at = lambda t: 3997.0 if (t.hour, t.minute) >= (17, 38) else 4000.0
    result, broker, clock, machine = run_loop(tmp_path, monkeypatch, {'17:36': 'H1', '17:40': 'H1'}, price_at, cooldown=300)
    assert result['status'] == 'COMPLETED', result.get('reason')
    assert result['filled_trades'] == 1 and result['trades'][0]['exit_reason'] == 'STOP' and result['realized_net_usd'] < 0
    assert result['blocked'].get('COOLDOWN') == 1
    assert result['account_after']['flat'] is True


def test_loop_operator_stop_file_flattens_and_ends(tmp_path, monkeypatch):
    def price_at(t):
        if (t.hour, t.minute) >= (17, 44) and not (tmp_path / 'rt' / 'STOP').exists():
            (tmp_path / 'rt' / 'STOP').write_text('stop')
        return 4000.0
    result, broker, clock, machine = run_loop(tmp_path, monkeypatch, {'17:42': 'H1'}, price_at, start=(17, 40))
    assert result['status'] == 'OPERATOR_STOP'
    assert result['trades'][0]['exit_reason'] == 'OPERATOR_STOP_FLATTEN' and result['account_after']['flat'] is True
    assert clock().astimezone(KST).strftime('%H:%M') < '17:50'
