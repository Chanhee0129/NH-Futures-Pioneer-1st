"""Quant adaptive sizing: audit, capacities, boundary sizes, execution models, decomposition, live bounds. No orders."""
from datetime import date
from pathlib import Path
import csv
import json

import pytest

from week03.competition.common import load_config
from week03.competition.research import backtest
from week03.competition.research_sizing.engine import Account, Policy, replay_day
from week03.competition.research_sizing.final.tests.test_final import broker, order
from week03.competition.research_sizing.quant import study
from week03.competition.research_sizing.quant.sizing import Execution, Gate, Sizer, _spearman, precompute_strength, take, within
from week03.competition.research_sizing.tests.test_sizing import day, rows_with, sig
from week03.competition.tests.fakes import config, instruments

QUANT = Path(__file__).resolve().parents[1]
RESULTS = QUANT / 'results'


def read(name):
    return list(csv.DictReader((RESULTS / name).open(encoding='utf-8')))


class FakeBooks:
    """Two book states: 3 / 5 / 8 contracts at 0 / 1 / 2 ticks, or 1 / 2 / 2."""

    def __init__(self, thin=False):
        self.levels = [(0, 1), (1, 2), (2, 2)] if thin else [(0, 3), (1, 5), (2, 8)]

    def draw(self, source, symbol, side, key):
        return self.levels

    def snaps(self, source, symbol):
        return [{'BUY': self.levels, 'SELL': self.levels}]

    def quantile(self, source, symbol, side, measure, q=0.2, key=None):
        return measure(self.levels)


FACTS = {'equity': 100000.0, 'usdkrw': 1336.7, 'margins': {'MGC': 2209.0, 'MCL': 926.0}, 'maintenance': {'MGC': 2008.0, 'MCL': 842.0},
         'orderable': {'MGC': 45, 'MCL': 107}, 'symbols': {'MGC': 'MGCZ26', 'MCL': 'MCLF27'}}


def account(equity=100000.0):
    return Account(equity, 1336.7, {'MGC': 2209, 'MCL': 926})


def run(sizer, pairs, rows, cfg, *, budget=1000, mode='FULL_SAME_PRICE', books=None, equity=100000.0):
    fill_fn = None if mode == 'FULL_SAME_PRICE' else Execution(books or FakeBooks(), 'X', mode, FACTS['symbols'])
    pol = Policy('t', sizer, loss_limit_usd=budget, intratrade_limit=True, margin_check=True, fill_fn=fill_fn)
    return replay_day(day(pairs, rows, cfg), cfg, pol, account(equity))


# ---------------------------------------------------------------- audit and baselines

def test_audit_passed_and_reproduced_the_baselines():
    a = json.loads((RESULTS / 'audit.json').read_text(encoding='utf-8'))
    assert a['overall'] == 'PASS'
    assert all(a[k]['status'] == 'PASS' for k in a if k != 'overall')
    ev = a['reproduction']['evidence']
    assert ev['MGC'] == {'trades': 38, 'net_usd': -200.0} and ev['MCL'] == {'trades': 30, 'net_usd': -209.0}
    assert ev['rehearsal_fills']['net_usd'] == 197.0 and ev['combined'] == {'trades': 53, 'net_usd': -267.0}
    p = a['live_signal_parity_20261112']['evidence']
    assert p['live_h1_signals'] == p['backtest_h1_signals'] == p['matched'] == 13


def test_fixed_one_is_the_unchanged_baseline_in_every_budget_and_execution_mode():
    rows = read('policy_comparison.csv')
    for r in rows:
        if r['policy'] == 'A_FIXED_1':
            expected = {'COMBINED_OOS': -267.0, 'MGC_OOS': -200.0, 'MCL_OOS': -209.0, 'REHEARSAL_20261112': 183.0, 'REHEARSAL_MGC': 202.0}[r['scope']]
            assert float(r['net_usd']) == expected and r['max_q'] == '1'


def test_independent_cross_check_against_the_backtest_simulator():
    cfg = config()
    rows = rows_with({72: {'high': 4003.0}, 91: {'low': 3997.0}, 150: {'low': 3996.0}})
    pairs = [sig(rows, 70), sig(rows, 90), sig(rows, 149)]
    expected = backtest.simulate_day(pairs, rows, instruments()['MGC'], cfg, backtest.Fill(cfg, 'MGC'), cfg['strategy']['exit'])
    one = Sizer('A', 'FIXED', n=1, budget=150, facts=FACTS, books=FakeBooks())
    for mode in ('FULL_SAME_PRICE', 'LIMIT_1TICK_PARTIAL_CANCEL', 'MULTI_LEVEL', 'SPLIT_3_BARS'):
        trades, _ = run(one, pairs, rows, cfg, budget=150, mode=mode)
        assert [(t['entry'], t['exit'], t['net_usd']) for t in trades] == [(t['entry'], t['exit'], t['net_usd']) for t in expected]


# ---------------------------------------------------------------- capacities and boundary sizes

@pytest.mark.parametrize('n', [1, 2, 3, 5, 10, 15, 20, 45, 46])
def test_fixed_sizes_are_blocked_only_by_broker_margin_and_notional(n):
    cfg = config()
    rows = rows_with({72: {'high': 4003.0}})
    trades, blocked = run(Sizer('B', 'FIXED', n=n, budget=10 ** 6, facts=FACTS, books=FakeBooks()), [sig(rows, 70)], rows, cfg, budget=10 ** 6)
    if n <= 40:                                                    # margin capacity: (100000 - 10 %) / 2209 = 40
        assert trades[0]['quantity'] == n and trades[0]['gross_usd'] == pytest.approx(n * trades[0]['gross_usd'] / n)
    else:
        assert trades == [] and blocked[0]['reason'].startswith('SIZE_ZERO') and 'margin' in blocked[0]['reason']
    if n == 46:
        assert 'broker' in blocked[0]['reason']                    # NH orderable quantity 45


def test_margin_capacity_shrinks_with_equity_and_size_zero_sends_nothing():
    cfg = config()
    rows = rows_with({72: {'high': 4003.0}})
    small = dict(FACTS, equity=5000.0)
    trades, blocked = run(Sizer('B', 'FIXED', n=3, budget=10 ** 6, facts=small, books=FakeBooks()), [sig(rows, 70)], rows, cfg,
                          budget=10 ** 6, equity=5000.0)
    assert trades == [] and blocked[0]['reason'] == 'SIZE_ZERO:margin'           # floor(4500 / 2209) = 2 < 3
    trades, _ = run(Sizer('B', 'FIXED', n=2, budget=10 ** 6, facts=small, books=FakeBooks()), [sig(rows, 70)], rows, cfg, budget=10 ** 6, equity=5000.0)
    assert trades[0]['quantity'] == 2


def test_atr_risk_size_follows_the_formula_and_the_remaining_budget():
    cfg = config()
    rows = rows_with({72: {'high': 4003.0}})
    s = Sizer('D', 'ATR_RISK', budget=300, facts=FACTS, books=FakeBooks())
    i, signal = sig(rows, 70, risk=10, target=40)
    ctx = {'signal': signal, 'inst': instruments()['MGC'], 'fill': backtest.Fill(cfg, 'MGC'), 'account': account(), 'net_day': 0.0,
           'price': 4000.0, 'item': {'rows': rows, 'i': i, 'exit': cfg['strategy']['exit']}}
    per = s.stop_loss_per_contract(signal, ctx['inst'], ctx['fill'], 1, 'BUY')
    assert per == pytest.approx(10 + 4 + 3 + 2)                                   # 10 ticks + fees + spread + 2 x slippage
    q, decision = s(ctx)
    assert q * s.stop_loss_per_contract(signal, ctx['inst'], ctx['fill'], q, 'BUY') <= 100 < (q + 1) * per
    assert decision['capacities']['margin'] == 40 and decision['capacities']['broker'] == 45
    q_late, d_late = s({**ctx, 'net_day': -290.0})                                # only 10 USD of budget left
    assert q_late == 0 and d_late['block'].startswith('SIZE_ZERO')


def test_liquidity_and_volume_caps_bind_for_the_liquidity_policies_only():
    cfg = config()
    rows = rows_with({72: {'high': 4003.0}})
    i, signal = sig(rows, 70, risk=8, target=40)
    ctx = {'signal': signal, 'inst': instruments()['MGC'], 'fill': backtest.Fill(cfg, 'MGC'), 'account': account(), 'net_day': 0.0,
           'price': 4000.0, 'item': {'rows': rows, 'i': i, 'exit': cfg['strategy']['exit']}}
    d_q, _ = Sizer('D', 'ATR_RISK', budget=2000, facts=FACTS, books=FakeBooks(thin=True)).__call__(ctx)
    e_q, e = Sizer('E', 'LIQUIDITY', budget=2000, facts=FACTS, books=FakeBooks(thin=True)).__call__(ctx)
    assert e['capacities']['liquidity'] == 3 and e['capacities']['volume'] == 4   # 1 + 2 within one tick; 20 % of 20 contracts a minute
    assert e_q == 3 < d_q and 'liquidity' in e['binding']


# ---------------------------------------------------------------- execution models

def test_execution_models_partial_fills_and_child_orders():
    lv = [(0, 3), (1, 5), (2, 8)]
    assert take(lv, 10) == (10, pytest.approx((0 * 3 + 1 * 5 + 2 * 2) / 10)) and take(lv, 20)[0] == 16 and within(lv) == 8
    books = FakeBooks()
    ex = lambda mode: Execution(books, 'X', mode, FACTS['symbols'])('MGC', 'BUY', 10, 'sig', 0)
    assert ex('BEST_ONLY')[0] == 3
    assert ex('LIMIT_1TICK_PARTIAL_CANCEL')[0] == 8                                  # rest cancelled
    assert ex('MULTI_LEVEL')[:2] == (10, pytest.approx(0.9))
    filled, avg, children = ex('SPLIT_3_BARS')
    assert filled == 10 and [c[:2] for c in children] == [(0, 8), (1, 2)]
    assert ex('LIVE_CODE_QUOTE_GATE')[0] == 0                                        # best size 3 < 10: the live port sends nothing
    assert Execution(books, 'X', 'LIVE_CODE_QUOTE_GATE', FACTS['symbols'])('MGC', 'BUY', 3, 'sig', 0)[0] == 3


def test_partial_fill_trades_the_filled_quantity_and_risk_limit_uses_unrealized():
    cfg = config()
    rows = rows_with({72: {'low': 3990.0}})                                          # 10 points against a long
    trades, _ = run(Sizer('B', 'FIXED', n=10, budget=10 ** 6, facts=FACTS, books=FakeBooks()), [sig(rows, 70, risk=200, target=300)], rows, cfg,
                    budget=300, mode='LIMIT_1TICK_PARTIAL_CANCEL')
    t = trades[0]
    assert t['ordered_quantity'] == 10 and t['quantity'] == 8                        # 8 inside the live limit
    assert t['reason'] == 'STRATEGY_LOSS_LIMIT' and -t['gross_usd'] <= 300 + 8 * 2 + 1e-6


def test_slippage_stress_only_makes_results_worse():
    cfg = config()
    rows = rows_with({72: {'high': 4003.0}, 91: {'low': 3997.0}})
    pairs = [sig(rows, 70), sig(rows, 90)]
    s = Sizer('B', 'FIXED', n=5, budget=10 ** 6, facts=FACTS, books=FakeBooks())
    base = sum(t['net_usd'] for t in run(s, pairs, rows, cfg, budget=10 ** 6)[0])
    multi = sum(t['net_usd'] for t in run(s, pairs, rows, cfg, budget=10 ** 6, mode='MULTI_LEVEL')[0])
    adverse = sum(t['net_usd'] for t in run(s, pairs, rows, cfg, budget=10 ** 6, mode='ADVERSE')[0])
    assert adverse < multi < base


# ---------------------------------------------------------------- walk-forward pieces and the decomposition

def test_gate_and_strength_only_use_earlier_days():
    g = Gate({'a': (date(2026, 11, 2), 0.9, 10.0), 'b': (date(2026, 11, 3), 0.1, -5.0), 'c': (date(2026, 11, 4), 0.5, 99.0)}, min_trades=2)
    assert g.open(date(2026, 11, 3)) == (False, None, 1)
    ok, rho, n = g.open(date(2026, 11, 4))
    assert n == 2 and ok and rho == pytest.approx(1.0)                              # 'c' (same day) is not used
    assert _spearman([1, 2, 3], [3, 2, 1]) == pytest.approx(-1.0)
    cfg = config()
    rows = rows_with({})
    days = {date(2026, 11, 2): day([sig(rows, 70 + k, name='A%d' % k) for k in range(12)], rows, cfg),
            date(2026, 11, 3): day([sig(rows, 150, name='B')], rows, cfg)}
    st = precompute_strength(days)
    assert all(st['A%d' % k][0] is None for k in range(12)) and st['B'][0] is not None


def test_decomposition_is_exact_on_the_shared_path():
    for r in read('sizing_decomposition.csv'):
        if r['same_path_as_1_contract'] == 'True':
            assert float(r['leverage_effect_usd']) + float(r['selection_effect_usd']) == pytest.approx(float(r['net_usd_same_price']), abs=0.02)
    synthetic = [{'quantity': q, 'signal_id': s, 'entry_time': '2026-11-0%dT06:00' % d} for q, s, d in ((1, 'a', 1), (3, 'b', 1), (2, 'c', 2))]
    base = {'a': {'net_usd': -10.0}, 'b': {'net_usd': 20.0}, 'c': {'net_usd': 5.0}}
    d = study.decomposition(synthetic, base)
    assert d['leverage_effect_usd'] == pytest.approx(2 * 15) and d['selection_effect_usd'] == pytest.approx(-1 * -10 + 1 * 20 + 0)


def test_committed_results_show_no_verified_selection_skill_inside_a_root():
    for r in read('sizing_decomposition.csv'):
        if r['scope'] in ('MGC_OOS', 'MCL_OOS') and r['same_path_as_1_contract'] == 'True':
            assert float(r['selection_perm_p_value']) > 0.05 or float(r['selection_effect_usd']) < 0
    for r in read('policy_comparison.csv'):
        if r['scope'].endswith('OOS'):
            assert float(r['net_usd']) <= 0                                         # no policy turns H1 positive out of sample


# ---------------------------------------------------------------- live code bounds (unchanged) at large sizes

@pytest.mark.parametrize('q', [15, 20, 45])
def test_live_port_checks_hold_at_large_sizes(tmp_path, q):
    cfg = config()
    cfg['risk'].update(max_contracts=q, max_gross_krw=10 ** 12, strategy_loss_limit_usd=10 ** 4)
    assert broker(cfg, ask_qty=q, tmp_path=tmp_path)._authorize(order(q), False)['approved']
    with pytest.raises(ValueError, match='ORDERABLE_QUANTITY'):
        broker(cfg, ask_qty=q, orderable=q - 1, tmp_path=tmp_path)._authorize(order(q), False)
    with pytest.raises(ValueError, match='QUOTE_SIZE'):
        broker(cfg, ask_qty=q - 1, tmp_path=tmp_path)._authorize(order(q), False)
    with pytest.raises(ValueError, match='POSITION_LIMIT'):
        broker(config(), ask_qty=q, tmp_path=tmp_path)._authorize(order(q), False)  # the committed config keeps 1 contract


def test_live_configuration_and_runner_are_untouched():
    cfg = load_config()
    assert cfg['risk']['max_contracts'] == 1 and cfg['risk']['max_gross_krw'] == 100_000_000 and cfg['risk']['strategy_loss_limit_usd'] == 150
    live = QUANT.parents[1]
    for folder in ('execution', 'strategy', 'market', 'review', 'config'):
        for path in (live / folder).glob('*.*'):
            assert 'research_sizing' not in path.read_text(encoding='utf-8')
    for path in QUANT.glob('*.py'):
        text = path.read_text(encoding='utf-8')
        assert 'DemoOrderPort' not in text and 'ReadClient' not in text and 'anthropic' not in text.lower()
