"""ATR risk-budget sizing: pure calculation, live adapter, multi-contract order paths (fake broker, no NH call)."""
from dataclasses import replace
from datetime import datetime
import json

import pytest

from week03.competition.common import KST, UTC
from week03.competition.execution import sizing as sz
from week03.competition.execution.machine import RecoveryRequired, TradeMachine
from week03.competition.strategy.hypotheses import HypothesisEngine
from . import fakes
from .fakes import Clock, FakeBroker, config, instruments, signal
from . import test_runner_loop as L

P = {'risk_fraction': 0.002, 'trade_risk_cap_usd': 150, 'extra_slippage_ticks': 0, 'top_of_book_fraction': 1.0,
     'margin_buffer_usd': 100, 'hard_cap': 5, 'max_contracts_by_hypothesis': {'H1': 5, 'H3': 1}}
MCL_LIKE = dict(tick_value_usd=1.0, spread_ticks=2, price=87.0, multiplier=100.0)


def base(**over):
    v = dict(hypothesis='H1', stop_ticks=20, tick_value_usd=1.0, fee_per_side_usd=2.0, spread_ticks=3, slippage_ticks=1,
             equity_usd=100000.0, realized_net_usd=0.0, daily_loss_limit_usd=300.0, margin_per_contract_usd=1500.0,
             orderable_cash_usd=99000.0, top_of_book_qty=9, price=87.0, multiplier=100.0, usdkrw=1332.0,
             max_gross_krw=500_000_000, max_contracts_config=5)
    v.update(over)
    return sz.SizingInputs(**v)


# ---------------- pure calculation ----------------------------------------------------------------------
def test_formula_and_units():
    d = sz.risk_size(base(), P)                     # budget min(200, 300, 150) = 150; unit 20 + (4+3) + 2 = 29 -> 5
    assert d.components['unit_risk_usd'] == 29 and d.components['risk_budget_usd'] == 150 and d.contracts == 5


def test_unit_risk_equals_the_h1_plan_risk_no_cost_counted_twice():
    cfg = config()
    eng = HypothesisEngine('MGC', instruments()['MGC'], cfg, enabled=('H1',))
    f = {'close': 4000.0, 'atr': 1.0}
    plan, _ = eng._plan(f, 'LONG', 3990.0, cfg['costs']['spread_ticks']['MGC'], eng.exits['H1'])
    d = sz.risk_size(base(stop_ticks=plan['risk_ticks'], spread_ticks=cfg['costs']['spread_ticks']['MGC'],
                          slippage_ticks=cfg['costs']['slippage_ticks'], fee_per_side_usd=cfg['costs']['fee_per_side_usd']), P)
    assert d.components['unit_risk_usd'] == pytest.approx(plan['risk_usd'])


def test_wider_atr_stop_never_increases_contracts():
    ns = [sz.risk_size(base(stop_ticks=t), P).contracts for t in range(8, 41)]
    assert all(a >= b for a, b in zip(ns, ns[1:])) and ns[0] == 5 and ns[-1] == 3


@pytest.mark.parametrize('over', [{'equity_usd': e} for e in (100000, 50000, 20000, 10000, 5000)])
def test_smaller_budget_never_increases_contracts(over):
    bigger = sz.risk_size(base(), P).contracts
    assert sz.risk_size(base(**over), P).contracts <= bigger


def test_remaining_daily_loss_and_unrealized_and_open_risk_shrink_the_budget():
    assert sz.risk_size(base(realized_net_usd=-250.0), P).contracts == 1          # 300 - 250 = 50 -> floor(50/29)
    assert sz.risk_size(base(realized_net_usd=-290.0), P).contracts == 0
    assert sz.risk_size(base(realized_net_usd=-200.0, unrealized_usd=-80.0), P).contracts == 0
    assert sz.risk_size(base(open_risk_usd=280.0), P).contracts == 0
    d = sz.risk_size(base(realized_net_usd=-300.0), P)
    assert d.contracts == 0 and d.reason == 'SIZING_ZERO:RISK'


def test_every_cap_binds_and_the_result_is_an_integer_between_0_and_5():
    assert sz.risk_size(base(orderable_cash_usd=3200.0), P).binding == 'margin'      # (3200-100)/1500 = 2
    assert sz.risk_size(base(orderable_cash_usd=3200.0), P).contracts == 2
    assert sz.risk_size(base(top_of_book_qty=2), P).contracts == 2
    mgc = sz.risk_size(base(price=3950.0, multiplier=10.0, max_gross_krw=100_000_000), P)
    assert mgc.contracts == 1 and mgc.binding == 'notional'                          # 52.6M KRW per MGC contract under a 100M cap
    assert sz.risk_size(base(max_contracts_config=3), P).contracts == 3
    assert sz.risk_size(base(max_contracts_config=3, open_contracts=3), P).contracts == 0
    assert sz.risk_size(base(stop_ticks=8, equity_usd=1e7), {**P, 'trade_risk_cap_usd': 10_000}).contracts == 5      # hard cap
    for t in range(8, 41):
        n = sz.risk_size(base(stop_ticks=t), P).contracts
        assert isinstance(n, int) and 0 <= n <= 5


def test_h3_is_capped_at_one_and_unknown_hypotheses_get_zero():
    assert sz.risk_size(base(hypothesis='H3'), P).contracts == 1
    assert sz.risk_size(base(hypothesis='H2'), P).contracts == 0


def test_mcl_and_mgc_tick_values():
    assert sz.risk_size(base(stop_ticks=20, **MCL_LIKE), P).components['stop_risk_usd'] == 20.0     # 20 x 0.01 x 100 = 20 USD
    assert sz.risk_size(base(stop_ticks=20, tick_value_usd=1.0, price=3950.0, multiplier=10.0), P).components['stop_risk_usd'] == 20.0


@pytest.mark.parametrize('field,value', [('stop_ticks', 0), ('stop_ticks', -3), ('stop_ticks', float('nan')), ('equity_usd', None),
                                         ('margin_per_contract_usd', None), ('usdkrw', 'x'), ('top_of_book_qty', -1),
                                         ('price', float('inf')), ('orderable_cash_usd', None)])
def test_bad_inputs_give_zero_never_a_default(field, value):
    d = sz.risk_size(replace(base(), **{field: value}), P)
    assert d.contracts == 0 and d.reason.startswith('SIZING_INPUT_INVALID')


def test_bad_parameters_give_zero():
    assert sz.risk_size(base(), {**P, 'risk_fraction': 0}).contracts == 0
    assert sz.risk_size(base(), {**P, 'hard_cap': 6}).contracts == 0
    assert sz.risk_size(base(), {k: v for k, v in P.items() if k != 'trade_risk_cap_usd'}).contracts == 0


def test_load_sizing_rejects_unsafe_configs(tmp_path):
    assert sz.load_sizing(None) == {'mode': 'FIXED'}
    for bad in ({'mode': 'MAX'}, {'mode': 'ATR_RISK', 'atr_risk': {**P, 'hard_cap': 6}},
                {'mode': 'ATR_RISK', 'atr_risk': {**P, 'max_contracts_by_hypothesis': {'H1': 5, 'H3': 2}}}):
        p = tmp_path / 's.json'
        p.write_text(json.dumps(bad))
        with pytest.raises(ValueError):
            sz.load_sizing(p)
    shipped = sz.load_sizing(fakes.load_config.__globals__['ROOT'] / 'config' / 'sizing.json')
    assert shipped['mode'] == 'ATR_RISK' and shipped['atr_risk']['max_contracts_by_hypothesis']['H3'] == 1


# ---------------- live adapter ----------------------------------------------------------------------------
class Exploding:
    def __getattr__(self, name):
        raise AssertionError('FIXED sizing must not read ' + name)


def test_fixed_mode_is_the_old_behaviour_and_reads_nothing():
    s = sz.Sizer(config(), None)
    assert s.quantity(signal(), broker=Exploding(), demo=Exploding(), machine=Exploding(), instrument=instruments()['MGC'])[0] == 1


class SizedBroker(FakeBroker):
    margins = {'MGC': 1500.0}

    def __init__(self, clock, qty=9, cash='99000', **kw):
        super().__init__(clock, **kw)
        self.qty, self.cash = qty, cash

    def book(self, symbol, *, wait_seconds=0):
        return {**super().book(symbol), 'bid_qty': self.qty, 'ask_qty': self.qty}

    def snapshot(self):
        s = super().snapshot()
        s['deposit'] = {**s['deposit'], 'ord_psb_amt': self.cash}
        return s


def atr_cfg(max_contracts=3, **p):
    c = config()
    c['risk']['max_contracts'] = max_contracts
    c['risk']['max_gross_krw'] = 500_000_000
    return c, {'mode': 'ATR_RISK', 'atr_risk': {**P, **p}}


def test_live_adapter_uses_account_book_and_machine(tmp_path):
    c, s = atr_cfg()
    clock = Clock()
    b = SizedBroker(clock)
    m = TradeMachine(b, tmp_path, c, instruments(), clock=clock, sleep=clock.advance, run_id='s')
    m.start()
    n, rec = sz.Sizer(c, s).quantity(signal(risk_ticks=20), broker=b, demo=b, machine=m, instrument=instruments()['MGC'])
    assert n == 3 and rec['binding'] == 'position' and rec['components']['caps']['risk'] == 5
    b.qty = 1
    assert sz.Sizer(c, s).quantity(signal(risk_ticks=20), broker=b, demo=b, machine=m, instrument=instruments()['MGC'])[0] == 1


def test_live_adapter_fails_closed_when_a_read_fails(tmp_path):
    c, s = atr_cfg()
    clock = Clock()
    b = SizedBroker(clock)
    m = TradeMachine(b, tmp_path, c, instruments(), clock=clock, sleep=clock.advance, run_id='s')
    m.start()
    b.fail_snapshots = 5
    n, rec = sz.Sizer(c, s).quantity(signal(), broker=b, demo=b, machine=m, instrument=instruments()['MGC'])
    assert n == 0 and rec['reason'].startswith('SIZING_DATA_UNAVAILABLE')
    b.fail_snapshots, b.margins = 0, {}
    assert sz.Sizer(c, s).quantity(signal(), broker=b, demo=b, machine=m, instrument=instruments()['MGC'])[0] == 0


# ---------------- multi-contract order paths (TradeMachine + scripted broker) ------------------------------
def machine3(tmp_path, script=None):
    c, _ = atr_cfg()
    clock = Clock()
    b = SizedBroker(clock)
    b.script.update(script or {})
    m = TradeMachine(b, tmp_path, c, instruments(), clock=clock, sleep=clock.advance, run_id='m')
    m.start()
    return m, b, clock


@pytest.mark.parametrize('n', [1, 2, 3])
def test_n_contract_entry_target_exit_reconciles_flat(tmp_path, n):
    m, b, clock = machine3(tmp_path)
    assert m.open(signal(risk_ticks=10, target_ticks=15), n)
    assert m.trade['quantity'] == n and b.snapshot()['positions'] == {'MGCZ26': n}
    b.bid, b.ask = 4001.8, 4002.0
    assert m.manage(b.book('MGCZ26'), clock()) == 'TARGET'
    t = m.close('TARGET')
    assert b.snapshot()['positions'] == {} and t['fee_estimate_usd'] == 2 * n * 2.0
    assert t['gross_usd'] == pytest.approx((4001.8 - 4000.2) * 10 * n)


def test_partial_entry_holds_only_the_filled_contracts_and_closes_them(tmp_path):
    m, b, clock = machine3(tmp_path, {'m-T1-entry': 'partial:2'})
    assert m.open(signal(), 3)
    t = m.trade
    assert t['quantity'] == 2 and t['partial_entry'] and b.snapshot()['positions'] == {'MGCZ26': 2}
    b.bid, b.ask = 3998.9, 3999.1                        # below the 10-tick stop
    assert m.manage(b.book('MGCZ26'), clock()) == 'STOP'
    m.close('STOP')
    assert b.snapshot()['positions'] == {} and b.snapshot()['pending'] == 0


def test_partial_close_fill_is_followed_by_a_close_of_the_remainder(tmp_path):
    m, b, clock = machine3(tmp_path, {'m-T1-close-1': 'partial:1'})
    m.open(signal(), 3)
    t = m.close('STOP')
    closes = [o for o in t['orders'] if o['closing'] and o.get('filled')]
    assert [o['filled'] for o in closes] == [1, 2] and b.snapshot()['positions'] == {}


def test_close_that_never_fills_with_three_contracts_is_never_reported_flat(tmp_path):
    m, b, clock = machine3(tmp_path, {'m-T1-close-%d' % i: 'rest' for i in range(1, 6)})
    m.open(signal(), 3)
    with pytest.raises(RecoveryRequired):
        m.close('STOP')
    assert b.snapshot()['positions'] == {'MGCZ26': 3}


def test_restart_recovers_three_contracts_and_flattens_without_reentry(tmp_path):
    m, b, clock = machine3(tmp_path)
    m.open(signal(), 3)
    again = TradeMachine(b, tmp_path, m.config, instruments(), clock=clock, sleep=clock.advance, run_id='m')
    again.data = json.loads((tmp_path / 'state.json').read_text(encoding='utf-8'))
    b.expected_positions = again.expected_positions
    again.recover()
    assert b.snapshot()['positions'] == {} and again.trade is None
    assert sum(1 for s in b.sent if not s['closing'] and not s['cancel_id']) == 1


def test_foreign_position_blocks_new_entries(tmp_path):
    m, b, clock = machine3(tmp_path)
    row = b._row({'symbol': 'MGCZ26', 'side': 'BUY', 'quantity': 1, 'limit_price': '4000.0'}, 1)
    row['order_id'] = '99999'
    b.foreign.append(row)                                 # an order this run never sent
    with pytest.raises((ValueError, RecoveryRequired)):
        m.refresh()
        m.open(signal(), 2)
    assert not [s for s in b.sent if not s['closing']]


# ---------------- through the real H1 loop ---------------------------------------------------------------
def run_loop_sized(tmp_path, monkeypatch, script, price_at, sizing, *, start=(17, 30), cells=None, max_contracts=3, cash='99000'):
    c, _ = atr_cfg(max_contracts)
    monkeypatch.setattr(L, 'config', lambda: c)
    monkeypatch.setattr(fakes.FakeBroker, 'margins', {'MGC': 1500.0}, raising=False)
    original = fakes.FakeBroker.snapshot

    def snapshot(self):
        s = original(self)
        s['deposit'] = {**s['deposit'], 'ord_psb_amt': cash}
        return s
    monkeypatch.setattr(fakes.FakeBroker, 'snapshot', snapshot)
    monkeypatch.setattr(L.runner, 'load_sizing', lambda path: sizing)
    return L.run_loop(tmp_path, monkeypatch, script, price_at, start=start, cells=cells)


def test_h1_loop_sizes_three_contracts_and_logs_the_decision(tmp_path, monkeypatch):
    _, s = atr_cfg()
    result, broker, clock, machine = run_loop_sized(tmp_path, monkeypatch, {'17:36': 'H1'},
                                                    lambda t: 4001.7 if (t.hour, t.minute) >= (17, 40) else 4000.0, s)
    t = result['trades'][0]
    assert t['quantity'] == 3 and t['exit_reason'] == 'TARGET' and result['account_after']['flat']
    rows = [json.loads(x) for x in (tmp_path / 'sizing.jsonl').read_text(encoding='utf-8').splitlines()]
    assert rows[0]['contracts'] == 3 and rows[0]['mode'] == 'ATR_RISK' and result['sizing']['mode'] == 'ATR_RISK'


def test_h1_loop_flattens_three_contracts_at_17_55(tmp_path, monkeypatch):
    _, s = atr_cfg()
    result, broker, clock, machine = run_loop_sized(tmp_path, monkeypatch, {'17:45': 'H1'}, lambda t: 4000.0, s, start=(17, 40))
    t = result['trades'][0]
    assert t['quantity'] == 3 and t['exit_reason'] == 'TIME_FLATTEN' and result['account_after']['flat']


def test_h1_loop_zero_size_is_a_no_trade_not_one_contract(tmp_path, monkeypatch):
    _, s = atr_cfg(trade_risk_cap_usd=5)
    result, broker, clock, machine = run_loop_sized(tmp_path, monkeypatch, {'17:36': 'H1'}, lambda t: 4000.0, s)
    assert result['filled_trades'] == 0 and result['blocked'].get('SIZING_ZERO') == 1 and result['nh_order_requests'] == 0


def test_h2_fail_cell_stays_blocked_under_atr_sizing(tmp_path, monkeypatch):
    _, s = atr_cfg()
    result, broker, clock, machine = run_loop_sized(tmp_path, monkeypatch, {'17:33': 'H2'}, lambda t: 4000.0, s)
    assert result['filled_trades'] == 0 and result['blocked'].get('SIGNAL_NOT_TRADED') == 1 and 'SIZING_ZERO' not in result['blocked']


def test_h1_loop_without_sizing_is_unchanged(tmp_path, monkeypatch):
    result, broker, clock, machine = L.run_loop(tmp_path, monkeypatch, {'17:36': 'H1'},
                                                lambda t: 4001.7 if (t.hour, t.minute) >= (17, 40) else 4000.0)
    assert result['trades'][0]['quantity'] == 1 and not (tmp_path / 'sizing.jsonl').exists() and result['sizing']['mode'] == 'FIXED'


# ---------------- through the real H3 executor ------------------------------------------------------------
def sized_executor(monkeypatch, sizing, max_contracts=3):
    from . import test_h3_e2e as E
    c, _ = atr_cfg(max_contracts)
    monkeypatch.setattr(E, 'config', lambda: c)
    monkeypatch.setattr(fakes.FakeBroker, 'margins', {'MGC': 1500.0}, raising=False)
    original = fakes.FakeBroker.snapshot

    def snapshot(self):
        s = original(self)
        s['deposit'] = {**s['deposit'], 'ord_psb_amt': '99000'}
        return s
    monkeypatch.setattr(fakes.FakeBroker, 'snapshot', snapshot)
    monkeypatch.setattr(E.er, 'load_sizing', lambda path: sizing)
    return E


def test_h3_order_stays_at_one_contract_under_atr_sizing(tmp_path, monkeypatch):
    _, s = atr_cfg()
    E = sized_executor(monkeypatch, s)
    run = E.e2e(tmp_path, monkeypatch, prob=E.HIKE_DROPS, drift=E.GOLD_UP,
                price_at=lambda t: 4010.0 if (t.hour, t.minute) >= (15, 34) else 3995.0, transport=E.Transport([E.answer('SHORT')]))
    h3 = E.h3_trades(run)
    assert h3 and all(t['quantity'] == 1 for t in h3) and E.flat(run)


def test_h1_sized_and_h3_exception_does_not_stop_h1(tmp_path, monkeypatch):
    _, s = atr_cfg()
    E = sized_executor(monkeypatch, s)
    run = E.e2e(tmp_path, monkeypatch, prob=E.HIKE_DROPS, drift=E.GOLD_UP, price_at=lambda t: 4010.0 if (t.hour, t.minute) >= (15, 50) else 3995.0,
                h1_script={'15:45': 'LONG'}, hypotheses='H1,H3', h3_raises=True)
    h1 = [t for t in run.result['trades'] if t['hypothesis'] == 'H1' and t.get('entry_price')]
    assert run.result['blocked'].get('H3_ERROR', 0) > 0 and h1 and h1[0]['quantity'] > 1 and E.flat(run)


def test_h1_h3_conflict_still_blocks_both_under_atr_sizing(tmp_path, monkeypatch):
    _, s = atr_cfg()
    E = sized_executor(monkeypatch, s)
    run = E.e2e(tmp_path, monkeypatch, prob=E.HIKE_DROPS, drift=E.GOLD_UP, price_at=lambda t: 3995.0, h1_script={'15:30': 'SHORT'},
                hypotheses='H1,H3', transport=E.Transport([E.answer('SHORT')]))
    conflicts = [c for c in E.read_jsonl(tmp_path / 'conflicts.jsonl') if not c.get('agreement')]
    assert conflicts and conflicts[0]['resolution'].startswith('NEITHER_TRADED')
    assert run.result['blocked'].get('H1_H3_CONFLICT') == 2
    assert all(not t['opened_at'].startswith('2026-11-12T06:30') for t in run.result['trades']) and E.flat(run)
