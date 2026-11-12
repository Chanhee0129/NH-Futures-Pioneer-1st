"""Position-sizing research: engine parity with the 1-contract backtest, entry checks, sizing rule, committed results."""
from datetime import datetime, timedelta
from pathlib import Path
import csv
import json

import pytest

from week03.competition.common import KST, load_config
from week03.competition.market.features import build
from week03.competition.research import backtest
from week03.competition.research_sizing import depth as depth_mod
from week03.competition.research_sizing.engine import Account, Policy, adaptive_quantity, replay_day, summarize
from week03.competition.strategy.hypotheses import LONG, SHORT
from week03.competition.tests.fakes import config, instruments, signal

RESULTS = Path(__file__).resolve().parents[1] / 'results_20261112'
PACKAGE = Path(__file__).resolve().parents[1]


def rows_with(moves, n=300, price=4000.0):
    """Flat 1-minute bars from 14:00 KST; moves = {index: {'high': x, 'low': y, ...}}."""
    start = datetime(2026, 11, 12, 14, 0, tzinfo=KST)
    series = [{'start': start + timedelta(minutes=i), 'end': start + timedelta(minutes=i + 1), 'open': price, 'high': price,
               'low': price, 'close': price, 'volume': 20, 'session': None} for i in range(n)]
    rows = build(series)
    for i, change in moves.items():
        rows[i] = dict(rows[i], **change)
    return rows


def sig(rows, i, direction=LONG, risk=10, target=15, name=None):
    s = signal(direction, rows[i]['close'], risk, target)
    return i, {**s, 'bar_end': rows[i]['t'], 'signal_id': name or 'MGC-TEST-%d' % i}


def day(pairs, rows, cfg, exit_config=None):
    inst = instruments()['MGC']
    fill = backtest.Fill(cfg, 'MGC')
    return [{'i': i, 's': s, 'rows': rows, 'inst': inst, 'fill': fill, 'exit': exit_config or cfg['strategy']['exit']} for i, s in pairs]


def account():
    return Account(100000.0, 1336.7, {'MGC': 2209, 'MCL': 926})


def test_baseline_policy_equals_the_committed_backtest_simulator():
    """Same signals, same bars: the sizing engine at 1 contract is trade-for-trade the 1-contract backtest."""
    cfg = config()
    rows = rows_with({72: {'high': 4003.0}, 91: {'low': 3997.0}, 120: {'high': 4001.0, 'low': 3998.0}, 150: {'low': 3996.0}})
    pairs = [sig(rows, 70), sig(rows, 90), sig(rows, 118, SHORT), sig(rows, 149, SHORT), sig(rows, 200)]
    inst = instruments()['MGC']
    expected = backtest.simulate_day(pairs, rows, inst, cfg, backtest.Fill(cfg, 'MGC'), cfg['strategy']['exit'])
    trades, blocked = replay_day(day(pairs, rows, cfg), cfg, Policy.baseline(cfg), account())
    assert len(trades) == len(expected) >= 4
    for got, want in zip(trades, expected):
        assert {k: got[k] for k in want} == want
        assert got['quantity'] == 1


def test_quantity_scales_pnl_and_fees_when_no_rule_binds():
    cfg = config()
    rows = rows_with({72: {'high': 4003.0}})
    one, _ = replay_day(day([sig(rows, 70)], rows, cfg), cfg, Policy.baseline(cfg), account())
    three, _ = replay_day(day([sig(rows, 70)], rows, cfg), cfg, Policy('x3', 3, loss_limit_usd=450), account())
    assert one[0]['reason'] == three[0]['reason'] == 'TARGET'
    assert three[0]['net_usd'] == pytest.approx(3 * one[0]['net_usd'])
    assert three[0]['fees_usd'] == 3 * one[0]['fees_usd'] == 12
    assert three[0]['margin_usd'] == 3 * 2209 and three[0]['notional_krw'] == pytest.approx(3 * one[0]['notional_krw'], abs=2)


def test_extra_slippage_only_worsens_fills_and_keeps_the_levels():
    cfg = config()
    rows = rows_with({72: {'high': 4003.0}})
    base, _ = replay_day(day([sig(rows, 70)], rows, cfg), cfg, Policy('q2', 2, loss_limit_usd=300), account())
    worse, _ = replay_day(day([sig(rows, 70)], rows, cfg), cfg, Policy('q2s', 2, loss_limit_usd=300, slip=lambda root, q: 1.5), account())
    assert worse[0]['reason'] == base[0]['reason'] == 'TARGET'
    # 0.5 tick more on each side, 2 contracts, 1 USD per tick
    assert worse[0]['net_usd'] == pytest.approx(base[0]['net_usd'] - 2 * 0.5 * 2)


def test_notional_cap_blocks_two_gold_contracts_but_not_one():
    """MGC at 4000 is about 53.5M KRW per contract: the live 100M KRW cap admits 1 and rejects 2."""
    cfg = config()
    rows = rows_with({72: {'high': 4003.0}})
    cap = cfg['risk']['max_gross_krw']
    assert cap == 100000000
    one, blocked_one = replay_day(day([sig(rows, 70)], rows, cfg), cfg, Policy('q1', 1, loss_limit_usd=150, max_gross_krw=cap), account())
    two, blocked_two = replay_day(day([sig(rows, 70)], rows, cfg), cfg, Policy('q2', 2, loss_limit_usd=150, max_gross_krw=cap), account())
    assert len(one) == 1 and not blocked_one and one[0]['notional_krw'] < cap
    assert two == [] and blocked_two[0]['reason'] == 'NOTIONAL_CAP' and blocked_two[0]['notional_krw'] > cap


def test_live_position_limit_rejects_every_larger_order():
    cfg = config()
    assert cfg['risk']['max_contracts'] == 1
    rows = rows_with({72: {'high': 4003.0}})
    trades, blocked = replay_day(day([sig(rows, 70)], rows, cfg), cfg,
                                 Policy('live', 2, loss_limit_usd=150, max_contracts=cfg['risk']['max_contracts']), account())
    assert trades == [] and [b['reason'] for b in blocked] == ['POSITION_LIMIT']


def test_loss_limit_closes_a_large_position_before_its_stop_and_ends_the_day():
    """5 contracts with a 40-tick stop plan to lose 200 USD; the live rule realized + unrealized <= -150 cuts it at 30 ticks."""
    cfg = config()
    rows = rows_with({72: {'low': 3990.0}, 82: {'high': 4003.0}})
    pairs = [sig(rows, 70, risk=40, target=60), sig(rows, 80)]
    free, _ = replay_day(day(pairs, rows, cfg), cfg, Policy('free', 5, loss_limit_usd=750), account())
    assert free[0]['reason'] == 'STOP' and free[0]['net_usd'] < -200 and len(free) == 2
    kept, blocked = replay_day(day(pairs, rows, cfg), cfg, Policy('limit', 5, loss_limit_usd=150, intratrade_limit=True), account())
    assert len(kept) == 1 and kept[0]['reason'] == 'STRATEGY_LOSS_LIMIT'
    # 30 ticks of adverse move plus one tick of exit slippage on 5 contracts, plus 20 USD of fees
    assert kept[0]['gross_usd'] == pytest.approx(-155.0) and kept[0]['net_usd'] == pytest.approx(-175.0)
    assert kept[0]['net_usd'] > free[0]['net_usd']
    assert [b['reason'] for b in blocked] == ['STRATEGY_LOSS_LIMIT']
    m = summarize(kept, blocked, equity_usd=100000, live_limit_usd=150, live_cap_krw=1e8)
    assert m['days_over_live_loss_limit'] == 1 and m['trades_planned_loss_over_budget'] == 1 and m['trades_over_live_notional_cap'] == 1


def test_adaptive_quantity_follows_the_risk_formula_and_every_cap():
    cfg = config()
    inst = instruments()['MGC']
    fill = backtest.Fill(cfg, 'MGC')
    s = signal(LONG, 4000.0, 10, 15)                                   # 10 USD stop + 9 USD round trip = 19 USD per contract
    free = Policy('a', 'ADAPTIVE', loss_limit_usd=150, risk_per_trade_usd=60)
    assert adaptive_quantity(free, s, inst, fill, account(), 4000.0, 0.0) == (3, [])          # floor(60 / 19)
    capped = Policy('b', 'ADAPTIVE', loss_limit_usd=150, risk_per_trade_usd=60, max_gross_krw=1e8)
    assert adaptive_quantity(capped, s, inst, fill, account(), 4000.0, 0.0) == (1, ['NOTIONAL'])
    assert adaptive_quantity(free, s, inst, fill, account(), 4000.0, -120.0) == (1, ['REMAINING_BUDGET'])   # 30 USD of budget left
    assert adaptive_quantity(free, s, inst, fill, account(), 4000.0, -140.0)[0] == 0                         # 10 USD left: no trade
    small = Policy('c', 'ADAPTIVE', loss_limit_usd=150, risk_per_trade_usd=15)
    assert adaptive_quantity(small, s, inst, fill, account(), 4000.0, 0.0) == (0, ['RISK_PER_TRADE'])
    wide = signal(LONG, 4000.0, 40, 60)                                # a wider stop takes fewer contracts for the same budget
    assert adaptive_quantity(free, wide, inst, fill, account(), 4000.0, 0.0)[0] == 1


def test_quote_size_gate_is_reproducible_and_close_to_its_probability():
    policy = Policy('f', 3, loss_limit_usd=150, quote_pass=lambda root, side, q: 0.6, seed=7)
    draws = [policy.quote_ok('MGC', 'BUY', 3, 'S-%d' % i) for i in range(2000)]
    assert draws == [policy.quote_ok('MGC', 'BUY', 3, 'S-%d' % i) for i in range(2000)]
    assert 0.55 < sum(draws) / len(draws) < 0.65
    assert Policy('g', 3, loss_limit_usd=150).quote_ok('MGC', 'BUY', 3, 'S-1') is True


def test_depth_walk_and_slip_model():
    levels = [(0, 2), (1, 1), (3, 5)]                                  # (ticks from best, size)
    assert depth_mod.walk(levels, 1) == (0.0, 0)
    assert depth_mod.walk(levels, 3) == (pytest.approx(1 / 3), 0)
    assert depth_mod.walk(levels, 5) == (pytest.approx((1 + 2 * 3) / 5), 0)
    assert depth_mod.walk(levels, 10) == (pytest.approx((1 + 5 * 3 + 2 * 4) / 10), 2)
    snaps = [{'BUY': levels, 'SELL': levels, 'spread_ticks': 2.0}, {'BUY': [(0, 5)], 'SELL': [(0, 1), (1, 9)], 'spread_ticks': 2.0}]
    stats = depth_mod.statistics(snaps)
    assert stats['BUY']['3']['p_best_size_ge_q'] == 0.5 and stats['SELL']['3']['p_best_size_ge_q'] == 0.0
    model = depth_mod.SlipModel({'MGC': stats}, 1, 'neutral')
    assert model('MGC', 1) == 1 and model('MGC', 3) > 1
    assert depth_mod.SlipModel({'MGC': stats}, 1, 'conservative')('MGC', 3) >= model('MGC', 3) + 1
    assert model.pass_probability('MGC', 'BUY', 3) == 0.5


# ---- committed results --------------------------------------------------------------------
def read(name):
    return list(csv.DictReader((RESULTS / name).open(encoding='utf-8')))


def test_committed_run_reproduced_the_1_contract_ledgers_and_the_rehearsal():
    v = json.loads((RESULTS / 'verification.json').read_text(encoding='utf-8'))
    ledgers = Path(__file__).resolve().parents[2] / 'results' / 'research_20261112'
    for cell in ('MGC:H1', 'MCL:H1'):
        committed = [json.loads(x) for x in (ledgers / ('oos_trades_%s.jsonl' % cell.replace(':', '_'))).read_text(encoding='utf-8').splitlines()]
        assert v[cell]['recomputed_equals_committed'] and v[cell]['sizing_engine_equals_committed']
        assert v[cell]['committed_trades'] == len(committed)
        assert v[cell]['sizing_engine_net_usd'] == round(sum(t['net_usd'] for t in committed), 2)
        base = [r for r in read('sizing_summary.csv') if r['scope'] == cell and r['scenario'] == 'A_linear' and r['quantity'] == '1'][0]
        assert float(base['net_usd']) == v[cell]['sizing_engine_net_usd'] and int(base['trades']) == len(committed)
    assert v['rehearsal_20261112']['match'] and v['rehearsal_20261112']['reproduced_net_usd_from_fills'] == 197.0
    scaling = {(r['scenario'], r['quantity']): float(r['net_usd']) for r in read('rehearsal_20261112_fill_scaling.csv')}
    assert scaling[('A_linear', '1')] == 197.0 and scaling[('A_linear', '5')] == 985.0


def test_committed_results_keep_every_quantity_at_1_identical_to_the_baseline():
    rows = [r for r in read('sizing_summary.csv') if r['quantity'] == '1']
    by_scope = {}
    for r in rows:
        by_scope.setdefault(r['scope'], set()).add((r['trades'], r['net_usd'], r['max_drawdown_usd']))
    assert by_scope and all(len(v) == 1 for v in by_scope.values())          # at 1 contract no scenario changes the path


def test_committed_results_show_the_live_limits_binding():
    rows = read('sizing_summary.csv')
    for r in rows:
        if r['scenario'] == 'LIVE_CONFIG_AS_IS' and r['quantity'] != '1':
            assert r['trades'] == '0' and 'POSITION_LIMIT' in r['blocked']
        if r['scope'] == 'MGC:H1' and r['scenario'] == 'E_margin_notional' and r['quantity'] != '1':
            assert r['trades'] == '0' and 'NOTIONAL_CAP' in r['blocked']
        if r['scenario'] in ('E_margin_notional', 'E_stress', 'LIVE_CONFIG_AS_IS'):
            assert r['trades_over_live_notional_cap'] == '0'
    feasible = {(r['root'], r['quantity']): r for r in read('feasibility.csv')}
    assert feasible[('MGC', '1')]['executable_today'] == 'True' and feasible[('MCL', '1')]['executable_today'] == 'True'
    assert all(r['executable_today'] == 'False' for (root, q), r in feasible.items() if q != '1')
    assert feasible[('MGC', '2')]['notional_ok'] == 'False' and feasible[('MCL', '3')]['notional_ok'] == 'True'


def test_live_configuration_and_live_code_are_untouched_by_the_research():
    cfg = load_config()
    assert cfg['risk']['max_contracts'] == 1 and cfg['risk']['strategy_loss_limit_usd'] == 150 and cfg['risk']['max_gross_krw'] == 100000000
    for path in PACKAGE.glob('*.py'):
        text = path.read_text(encoding='utf-8')
        assert 'from ..execution' not in text and 'competition.execution' not in text and 'import execution' not in text
        assert 'DemoOrderPort' not in text and 'place(' not in text and 'ReadClient' not in text
    live = PACKAGE.parent
    for folder in ('execution', 'strategy', 'market', 'review'):
        for path in (live / folder).glob('*.py'):
            assert 'research_sizing' not in path.read_text(encoding='utf-8')
    assert 'research_sizing' not in (live / 'cli.py').read_text(encoding='utf-8')
