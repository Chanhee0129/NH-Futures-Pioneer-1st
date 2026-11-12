"""Final sizing study: baselines, the live order checks at 2-10 contracts, partial fills, stops, limits, flatten.

Everything runs offline against fakes: no NH call, no order.
"""
from datetime import datetime
from decimal import Decimal
from pathlib import Path
import csv
import json
import re

import pytest

from week03.competition.common import KST, UTC, load_config
from week03.competition.execution.broker import DemoBroker
from week03.competition.execution.machine import RecoveryRequired, TradeMachine
from week03.competition.research_sizing.engine import Account, Policy, replay_day
from week03.competition.research_sizing.final import candidates as cand
from week03.competition.research_sizing.tests.test_sizing import day, rows_with, sig
from week03.competition.strategy.hypotheses import LONG
from week03.competition.tests import test_runner_loop as loop_tests
from week03.competition.tests.fakes import Clock, FakeBroker, config, instruments, signal

FINAL = Path(__file__).resolve().parents[1]
RESULTS = FINAL / 'results'


def read(name):
    return list(csv.DictReader((RESULTS / name).open(encoding='utf-8')))


def candidate(name, **risk):
    c = config()
    c['risk'].update(cand.CANDIDATES[name]['risk'] if name in cand.CANDIDATES else {})
    c['risk'].update(risk)
    return c


# ---------------------------------------------------------------- committed results

def test_baselines_and_the_rehearsal_are_reproduced():
    v = json.loads((RESULTS / 'verification.json').read_text(encoding='utf-8'))
    assert v['MGC:H1']['engine_equals_committed'] and v['MGC:H1']['engine_trades'] == 38 and v['MGC:H1']['engine_net_usd'] == -200.0
    assert v['MCL:H1']['engine_equals_committed'] and v['MCL:H1']['engine_trades'] == 30 and v['MCL:H1']['engine_net_usd'] == -209.0
    r = v['rehearsal_20261112']
    assert r['match'] and r['net_from_fills_usd'] == 197.0
    assert r['by_root'] == {'MGC': {'trades': 4, 'net_usd': 215.0}, 'MCL': {'trades': 1, 'net_usd': -18.0}}
    # bar replay at 1 contract: the same five trades; the model charges one tick of slippage per side, live fills were at the touch
    assert r['bar_replay_1_contract']['trades'] == 5 and r['bar_replay_1_contract']['net_usd'] == 183.0
    assert [t['reason'] for t in r['bar_replay_1_contract']['detail']] == ['TARGET', 'TARGET', 'TARGET', 'STOP', 'TARGET']


def test_linear_is_exact_and_the_notional_cap_blocks_two_gold_contracts():
    rows = read('sizing_comparison.csv')
    get = lambda scope, exp, q, cap='A_1e8', b='150': next(r for r in rows if (r['scope'], r['experiment'], r['quantity'], r['notional_cap'],
                                                                            r['loss_budget_usd']) == (scope, exp, str(q), cap, b))
    one = float(get('COMBINED_ACCOUNT', 'A_linear', 1)['net_usd'])
    for q in (2, 3, 5, 8, 10):
        assert float(get('COMBINED_ACCOUNT', 'A_linear', q)['net_usd']) == pytest.approx(q * one)
        gold = get('MGC:H1', 'B_risk_rules', q)
        assert gold['trades'] == '0' and json.loads(gold['blocked']) == {'NOTIONAL_CAP': 67}
    assert get('MGC:H1', 'B_risk_rules', 1)['trades'] == '38'
    two = get('MGC:H1', 'B_risk_rules', 2, 'B_2e8', '300')
    assert two['same_path_as_1_contract'] == 'True' and float(two['net_usd']) == -400.0
    for q, cap in ((5, 'B_2e8'), (8, 'C_3e8'), (10, 'D_5e8')):
        assert json.loads(get('MGC:H1', 'B_risk_rules', q, cap, '1000')['blocked']).get('NOTIONAL_CAP') == 67


def test_feasibility_separates_now_config_only_and_code_change():
    rows = {(r['root'], r['quantity']): r for r in read('margin_feasibility.csv')}
    for root in ('MGC', 'MCL'):
        assert rows[(root, '1')]['tomorrow'] == 'EXECUTABLE_NOW'
        for q in ('2', '3'):
            assert rows[(root, q)]['tomorrow'] == 'CONFIG_CHANGE_ONLY'
        for q in ('5', '8', '10'):
            assert rows[(root, q)]['tomorrow'] == 'CODE_CHANGE_REQUIRED'
    assert rows[('MGC', '2')]['cap_A_1e8_ok'] == 'False' and rows[('MGC', '2')]['cap_B_2e8_ok'] == 'True'
    assert rows[('MGC', '10')]['cap_D_5e8_ok'] == 'False' and rows[('MCL', '8')]['cap_A_1e8_ok'] == 'True'
    for q in ('2', '3', '5', '8', '10'):                      # margin is never the binding constraint up to 10 contracts
        assert rows[('MGC', q)]['nh_orderable_ok'] == 'True' and float(rows[('MGC', q)]['margin_use_pct']) < 25


def test_risk_budgets_respect_the_live_code_bounds():
    rows = {r['loss_budget_usd']: r for r in read('risk_budget_comparison.csv')}
    assert [rows[b]['chosen_equal_quantity'] for b in ('150', '300', '500', '750', '1000')] == ['1', '2', '3', '5', '6']
    assert [rows[b]['live_code_allows'] for b in ('150', '300', '500', '750', '1000')] == ['True', 'True', 'True', 'False', 'False']
    for r in rows.values():
        assert float(r['three_stops_worst_usd']) <= float(r['loss_budget_usd'])
        assert float(r['oos_net_usd']) < 0                      # H1 has a negative OOS mean at every size


# ---------------------------------------------------------------- candidates

def test_candidates_change_only_three_risk_keys_and_pass_load_config():
    base = load_config()
    for name in ('neutral_mgc2', 'aggressive_mgc3'):
        c = load_config(cand.path_of(name))
        assert {k for k in c['risk'] if c['risk'][k] != base['risk'][k]} <= set(cand.RISK_KEYS)
        assert {k: v for k, v in c.items() if k not in ('risk', 'candidate')} == {k: v for k, v in base.items() if k != 'risk'}
        assert c['candidate']['status'].startswith('NOT_APPLIED')
    assert base['risk']['max_contracts'] == 1 and base['risk']['max_gross_krw'] == 100_000_000 and base['risk']['strategy_loss_limit_usd'] == 150
    checks = json.loads((RESULTS / 'candidate_checks.json').read_text(encoding='utf-8'))
    assert [c['status'] for c in checks] == ['PASS', 'PASS', 'PASS']


def test_live_code_rejects_five_contracts_and_budgets_above_500(tmp_path):
    for risk, code in (({'max_contracts': 5}, 'MAX_CONTRACTS_OUT_OF_RANGE'), ({'strategy_loss_limit_usd': 750}, 'LOSS_LIMIT_MUST_BE_POSITIVE')):
        c = load_config()
        c['risk'].update(risk)
        path = tmp_path / 'c.json'
        path.write_text(json.dumps(c), encoding='utf-8')
        with pytest.raises(ValueError, match=code):
            load_config(path)


def test_candidate_check_blocks_two_gold_contracts_under_the_old_cap(monkeypatch, tmp_path):
    probe = load_config()
    probe['risk'].update(max_contracts=2, strategy_loss_limit_usd=300)          # the 100M KRW cap kept
    path = tmp_path / 'probe.json'
    path.write_text(json.dumps(probe), encoding='utf-8')
    monkeypatch.setitem(cand.CANDIDATES, 'probe', {'roots': 'MGC,MCL', 'risk': {}})
    monkeypatch.setattr(cand, 'path_of', lambda name: path)
    monkeypatch.setattr(cand, 'commands', lambda name: [])
    r = cand.check('probe')
    status = {(c['root'], c['name']): c['status'] for c in r['checks']}
    assert status[('MGC', 'notional_under_cap')] == 'BLOCK' and status[('MCL', 'notional_under_cap')] == 'PASS' and r['status'] == 'BLOCK'


def test_snapshot_module_only_reads():
    text = (FINAL / 'snapshot.py').read_text(encoding='utf-8')
    assert 'place(' not in text and 'DemoOrderPort' not in text and 'demo_orders' not in text
    assert set(re.findall(r"client\.read\('([a-z-]+)'", text)) == {'bid-price', 'orderable-quantity', 'deposit'}
    snap = json.loads((RESULTS / 'nh_snapshot_20261112.json').read_text(encoding='utf-8'))
    assert snap['orders_sent'] == 0 and snap['environment'] == 'DEMO'
    flat = json.dumps(snap)
    assert 'ac_no' not in flat and 'acno' not in flat.lower() and 'token' not in flat.lower() and 'ord_no' not in flat


# ---------------------------------------------------------------- live order checks (DemoBroker._authorize) at 2-10 contracts

class Client:
    def __init__(self, orderable=45):
        self.orderable = orderable

    def clock(self):
        return datetime(2026, 11, 13, 15, 30, tzinfo=KST).astimezone(UTC)

    def read(self, endpoint, params):
        assert endpoint == 'orderable-quantity'
        return {'cur_cd': 'USD', 'new_buy_ord_psb_qty': str(self.orderable), 'new_sel_ord_psb_qty': str(self.orderable)}


def broker(cfg, *, ask_qty=5, cash='100132.25', orderable=45, tmp_path=None):
    b = DemoBroker.__new__(DemoBroker)                      # no ReadClient, no order port: _authorize only
    inst = instruments()['MGC']
    b.client, b.config, b.kill_path = Client(orderable), cfg, (tmp_path or Path('.')) / 'NO_KILL_FILE'
    b.instruments, b.margins = {'MGCZ26': inst}, {'MGC': 2209}
    b.expected_positions, b.entry_guard, b.last_permit = (lambda: {}), (lambda: None), None
    b.snapshot = lambda: {'pending': 0, 'positions': {}, 'position_rows': [], 'deposit': {'ref_exrt': '1336.7', 'ord_psb_amt': cash}}
    b.book = lambda symbol, wait_seconds=0: {'bid': Decimal('3907.6'), 'ask': Decimal('3907.9'), 'bid_qty': ask_qty, 'ask_qty': ask_qty}
    return b


def order(q):
    return {'symbol': 'MGCZ26', 'side': 'BUY', 'quantity': q, 'limit_price': '3907.9', 'anchor_price': '3907.9'}


def test_live_port_blocks_two_gold_contracts_at_the_current_limits(tmp_path):
    assert broker(config(), tmp_path=tmp_path)._authorize(order(1), False)['approved']
    with pytest.raises(ValueError, match='POSITION_LIMIT'):
        broker(config(), tmp_path=tmp_path)._authorize(order(2), False)
    with pytest.raises(ValueError, match='NOTIONAL_CAP'):                 # 2 x 3908.0 x 10 x 1336.7 = 104.5M KRW > 100M
        broker(candidate('neutral_mgc2', max_gross_krw=100_000_000), tmp_path=tmp_path)._authorize(order(2), False)


def test_live_port_accepts_two_and_three_contracts_under_the_candidates(tmp_path):
    assert broker(candidate('neutral_mgc2'), tmp_path=tmp_path)._authorize(order(2), False)['approved']
    assert broker(candidate('aggressive_mgc3'), tmp_path=tmp_path)._authorize(order(3), False)['approved']
    with pytest.raises(ValueError, match='POSITION_LIMIT'):
        broker(candidate('neutral_mgc2'), tmp_path=tmp_path)._authorize(order(3), False)


@pytest.mark.parametrize('q', [2, 3, 5, 8, 10])
def test_live_port_margin_orderable_and_quote_size_at_every_quantity(tmp_path, q):
    cfg = candidate('aggressive_mgc3', max_gross_krw=10 ** 12)
    cfg['risk']['max_contracts'] = q                         # bypasses load_config on purpose: probes the port checks alone
    with pytest.raises(ValueError, match='MARGIN_INSUFFICIENT'):
        broker(cfg, cash=str(2209 * q + 99), ask_qty=q, tmp_path=tmp_path)._authorize(order(q), False)
    assert broker(cfg, cash=str(2209 * q + 100), ask_qty=q, tmp_path=tmp_path)._authorize(order(q), False)['approved']
    with pytest.raises(ValueError, match='QUOTE_SIZE'):
        broker(cfg, ask_qty=q - 1, tmp_path=tmp_path)._authorize(order(q), False)
    with pytest.raises(ValueError, match='ORDERABLE_QUANTITY'):
        broker(cfg, ask_qty=q, orderable=q - 1, tmp_path=tmp_path)._authorize(order(q), False)


# ---------------------------------------------------------------- live state machine with 2-3 contracts (scripted broker)

def machine(tmp_path, cfg):
    clock = Clock()
    b = FakeBroker(clock)
    m = TradeMachine(b, tmp_path, cfg, instruments(), clock=clock, sleep=lambda s: None, run_id='t')
    m.start()
    return m, b, clock


def test_two_contract_round_trip_scales_pnl_and_fees_and_ends_flat(tmp_path):
    m, b, clock = machine(tmp_path, candidate('neutral_mgc2'))
    assert m.open(signal(), 2) is True and m.trade['quantity'] == 2 and m.trade['partial_entry'] is False
    b.bid, b.ask = 4001.8, 4002.0
    assert m.manage(b.book('MGCZ26'), clock()) == 'TARGET'
    t = m.close('TARGET')
    assert t['state'] == 'BROKER_RECONCILED_FLAT' and t['gross_usd'] == 32.0 and t['net_usd'] == 32.0 - 2 * 2 * 2.0
    assert b.snapshot()['positions'] == {} and [o['quantity'] for o in t['orders'] if o['closing']] == [2]


def test_partial_entry_and_partial_close_never_leave_a_position(tmp_path):
    m, b, clock = machine(tmp_path, candidate('aggressive_mgc3'))
    b.script['t-T1-entry'] = 'partial:2'
    assert m.open(signal(), 3) is True and m.trade['quantity'] == 2 and m.trade['partial_entry'] is True
    b.script['t-T1-close-1'] = 'partial:1'                  # the first close fills 1 of 2; the loop sends the remainder
    t = m.close('STOP')
    assert [o['quantity'] for o in t['orders'] if o['closing']] == [2, 1]
    assert t['state'] == 'BROKER_RECONCILED_FLAT' and b.snapshot()['positions'] == {} and b.snapshot()['pending'] == 0


def test_same_key_is_never_sent_twice_at_three_contracts(tmp_path):
    m, b, clock = machine(tmp_path, candidate('aggressive_mgc3'))
    m.open(signal(), 3)
    o = m.trade['orders'][0]
    again = m._submit({'symbol': 'MGCZ26', 'side': 'BUY', 'quantity': 3, 'limit_price': '4000'}, o['key'], closing=False)
    assert again is o and len([s for s in b.sent if s['key'] == o['key']]) == 1


def test_unrealized_loss_limit_scales_with_quantity(tmp_path):
    # 3 contracts, -100 realized, limit 300: 200 USD of room is 6.67 points per contract
    m, b, clock = machine(tmp_path, candidate('aggressive_mgc3', strategy_loss_limit_usd=300))
    m.data['realized_net_usd'] = -100.0
    m.open(signal(risk_ticks=400), 3)                       # stop far away so only the strategy limit can fire
    b.bid, b.ask = 3994.0, 3994.2                           # entry 4000.2: (3994.0 - 4000.2) x 10 x 3 = -186
    assert m.manage(b.book('MGCZ26'), clock()) is None
    b.bid, b.ask = 3993.4, 3993.6                           # -204 -> realized + unrealized = -304 <= -300
    assert m.manage(b.book('MGCZ26'), clock()) == 'STRATEGY_LOSS_LIMIT'


def test_stop_and_time_flatten_with_three_contracts(tmp_path):
    m, b, clock = machine(tmp_path, candidate('aggressive_mgc3'))
    m.open(signal(risk_ticks=10), 3)
    b.bid, b.ask = 3999.0, 3999.2
    assert m.manage(b.book('MGCZ26'), clock()) == 'STOP'
    t = m.close('STOP')
    assert t['quantity'] == 3 and t['net_usd'] < 0 and b.snapshot()['positions'] == {}
    m.open({**signal(), 'signal_id': 'MGC-TEST-H1-2'}, 3)
    late = datetime(2026, 11, 12, 17, 55, 1, tzinfo=KST).astimezone(UTC)
    assert m.manage(b.book('MGCZ26'), late) == 'TIME_FLATTEN'
    assert m.close('TIME_FLATTEN')['state'] == 'BROKER_RECONCILED_FLAT' and b.snapshot()['positions'] == {}


def test_close_that_never_fills_at_two_contracts_requires_recovery_and_restart_flattens(tmp_path):
    cfg = candidate('neutral_mgc2')
    m, b, clock = machine(tmp_path, cfg)
    m.open(signal(), 2)
    for i in range(1, 6):
        b.script[f't-T1-close-{i}'] = 'rest'
    with pytest.raises(RecoveryRequired):
        m.close('STOP')
    assert b.snapshot()['positions'] == {'MGCZ26': 2}
    for i in range(1, 6):
        b.script.pop(f't-T1-close-{i}')
    m2 = TradeMachine(b, tmp_path, cfg, instruments(), clock=clock, sleep=lambda s: None, run_id='t')
    t = m2.recover()
    assert t['exit_reason'] == 'STOP' and b.snapshot()['positions'] == {} and b.snapshot()['pending'] == 0   # first reason kept
    assert sum(1 for s in b.sent if not s['closing'] and not s['cancel_id']) == 1          # no re-entry


@pytest.mark.parametrize('name,q', [('neutral_mgc2', 2), ('aggressive_mgc3', 3)])
def test_live_loop_flattens_at_17_55_and_on_the_stop_file_with_more_contracts(tmp_path, monkeypatch, name, q):
    monkeypatch.setattr(loop_tests, 'config', lambda: candidate(name))
    (tmp_path / 'a').mkdir()
    result, b, clock, m = loop_tests.run_loop(tmp_path / 'a', monkeypatch, {'17:45': 'H1'}, lambda t: 4000.0, start=(17, 40))
    assert result['status'] == 'COMPLETED' and result['trades'][0]['exit_reason'] == 'TIME_FLATTEN'
    assert result['trades'][0]['quantity'] == q and result['account_after']['flat'] is True

    def price_at(t, folder=tmp_path / 'b'):
        if (t.hour, t.minute) >= (17, 44) and not (folder / 'rt' / 'STOP').exists():
            (folder / 'rt' / 'STOP').write_text('stop')
        return 4000.0
    (tmp_path / 'b').mkdir()
    result, b, clock, m = loop_tests.run_loop(tmp_path / 'b', monkeypatch, {'17:42': 'H1'}, price_at, start=(17, 40))
    assert result['status'] == 'OPERATOR_STOP' and result['trades'][0]['exit_reason'] == 'OPERATOR_STOP_FLATTEN'
    assert result['trades'][0]['quantity'] == q and result['account_after']['flat'] is True


# ---------------------------------------------------------------- offline engine: margin, partial fills, gaps, risk-based limit

def test_engine_margin_check_at_two_to_ten_contracts():
    cfg = config()
    rows = rows_with({72: {'high': 4003.0}})
    small = Account(10_000.0, 1336.7, {'MGC': 2209, 'MCL': 926})
    for q in (2, 3, 4, 5, 8, 10):
        trades, blocked = replay_day(day([sig(rows, 70)], rows, cfg), cfg, Policy('m', q, loss_limit_usd=1000, margin_check=True), small)
        assert (len(trades) == 1) == (2209 * q + 100 <= 10_000), q
        assert [b['reason'] for b in blocked] == ([] if trades else ['MARGIN_INSUFFICIENT'])


def test_engine_partial_fill_trades_the_filled_part_after_checking_the_ordered_size():
    cfg = config()
    rows = rows_with({72: {'high': 4003.0}})
    trades, _ = replay_day(day([sig(rows, 70)], rows, cfg), cfg, Policy('p', 4, loss_limit_usd=1000, partial=(1.0, 0.5)),
                           Account(100000.0, 1336.7, {'MGC': 2209}))
    full, _ = replay_day(day([sig(rows, 70)], rows, cfg), cfg, Policy('f', 4, loss_limit_usd=1000), Account(100000.0, 1336.7, {'MGC': 2209}))
    assert trades[0]['ordered_quantity'] == 4 and trades[0]['quantity'] == 2
    assert trades[0]['gross_usd'] == pytest.approx(full[0]['gross_usd'] / 2) and trades[0]['notional_krw'] == full[0]['notional_krw']


def test_engine_gap_through_the_stop_loses_more_than_planned_and_scales_with_size():
    cfg = config()
    rows = rows_with({73: {'open': 3990.0, 'high': 3990.0, 'low': 3989.0, 'close': 3989.5}})   # opens 10 points below a 1-point stop
    out = {}
    for q in (1, 3):
        trades, _ = replay_day(day([sig(rows, 70, risk=10)], rows, cfg), cfg, Policy('g', q, loss_limit_usd=1000), Account(100000.0, 1336.7, {'MGC': 2209}))
        out[q] = trades[0]
        assert trades[0]['reason'] == 'STOP' and -trades[0]['net_usd'] > trades[0]['planned_loss_usd']
    assert out[3]['net_usd'] == pytest.approx(3 * out[1]['net_usd'])
    delayed, _ = replay_day(day([sig(rows, 70, risk=10)], rows, cfg), cfg, Policy('d', 1, loss_limit_usd=1000, stop_extra_ticks={'MGC': 5}),
                            Account(100000.0, 1336.7, {'MGC': 2209}))
    assert delayed[0]['net_usd'] == pytest.approx(out[1]['net_usd'] - 5.0)


def test_engine_risk_based_limit_blocks_trades_whose_stop_exceeds_a_third_of_the_budget():
    cfg = config()
    rows = rows_with({72: {'high': 4003.0}})
    pairs = [sig(rows, 70, risk=40, target=60)]                                    # 40 ticks + costs = 49 USD per contract
    ok, _ = replay_day(day(pairs, rows, cfg), cfg, Policy('r', 3, loss_limit_usd=450, max_planned_loss_usd=150), Account(1e5, 1336.7, {'MGC': 2209}))
    no, blocked = replay_day(day(pairs, rows, cfg), cfg, Policy('r', 4, loss_limit_usd=450, max_planned_loss_usd=150), Account(1e5, 1336.7, {'MGC': 2209}))
    assert len(ok) == 1 and no == [] and blocked[0]['reason'] == 'PLANNED_LOSS_OVER_LIMIT'
