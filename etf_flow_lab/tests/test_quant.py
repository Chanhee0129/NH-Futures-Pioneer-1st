from datetime import date

import pytest

from etf_flow_lab.quant import contracts as C
from etf_flow_lab.quant import costs, exposure, rebalance, roll


def test_reset_adjustment_long_2x():
    # +2x, A=100, r=+1% -> needs +2*(1)*100*0.01 = +2 (buy)
    assert rebalance.reset_adjustment(2, 100.0, 0.01) == pytest.approx(2.0)
    assert rebalance.reset_adjustment(2, 100.0, -0.01) == pytest.approx(-2.0)


def test_reset_adjustment_inverse():
    # -1x: L(L-1)=2 ; -2x: L(L-1)=6 ; both buy after an up move
    assert rebalance.reset_adjustment(-1, 100.0, 0.01) == pytest.approx(2.0)
    assert rebalance.reset_adjustment(-2, 100.0, 0.01) == pytest.approx(6.0)
    assert rebalance.reset_adjustment(1, 100.0, 0.05) == 0.0


def test_reset_adjustment_matches_exact_rebalance():
    L, A, r = 2.0, 1_000.0, 0.03
    exposure_after_move = L * A * (1 + r)
    assets_after = A * (1 + L * r)
    assert L * assets_after - exposure_after_move == pytest.approx(rebalance.reset_adjustment(L, A, r))


def test_aggregate_flow_nets_and_flags_missing_share():
    funds = [rebalance.FundState("X1", "005930", 2, 1e9, 0.5),
             rebalance.FundState("X2", "005930", -1, 1e9, None),
             rebalance.FundState("Y1", "000660", 2, 2e9, 1.0)]
    out = rebalance.aggregate_flow(funds, {"005930": 0.01, "000660": -0.02},
                                   {"005930": 100_000, "000660": 1_000_000}, "disclosed_share")
    assert out["005930"]["krw"] == pytest.approx(2e7 + 2e7)
    assert out["005930"]["missing_share"] == 1
    assert out["005930"]["contracts"] == pytest.approx(2e7 * 0.5 / (100_000 * 10))
    assert out["000660"]["contracts"] == pytest.approx(-8e7 / (1_000_000 * 10))
    allf = rebalance.aggregate_flow(funds, {"005930": 0.01}, {"005930": 100_000}, "all_futures")
    assert allf["005930"]["contracts"] == pytest.approx(4e7 / 1e6)


def test_flow_pressure_requires_known_volume():
    assert rebalance.flow_pressure(10, None) is None
    assert rebalance.flow_pressure(10, 0) is None
    assert rebalance.flow_pressure(10, 200) == pytest.approx(0.05)


def test_basket_exposure_separates_stock_and_futures():
    b = exposure.Basket("E", "2026-11-27", cu_shares=1000, nav_per_share=10_000, holdings=[
        exposure.Holding("STOCK", "삼성전자", "005930", 50, price=100_000),         # 5,000,000
        exposure.Holding("FUTURES", "삼성전자 F 202612", "A116C000", 15, price=100_000),  # 15,000,000
        exposure.Holding("CASH", "원화예금", None, 3_000_000),
    ])
    e = exposure.basket_exposure(b)
    assert e["cu_value"] == 10_000_000
    assert e["stock_exposure"] == pytest.approx(0.5)
    assert e["futures_exposure"] == pytest.approx(1.5)
    assert e["total_exposure"] == pytest.approx(2.0)
    assert e["futures_share"] == pytest.approx(0.75)


def test_basket_missing_price_is_none_not_zero():
    b = exposure.Basket("E", "2026-11-27", 1000, None, [exposure.Holding("FUTURES", "F", "A", 3)])
    e = exposure.basket_exposure(b)
    assert e["futures_exposure"] is None and e["missing_holdings"] == ["F"]


def test_creation_unit_scaling():
    # 15 contracts per CU of 1,000 shares, 2.5m shares outstanding -> 37,500 contracts
    assert exposure.fund_futures_contracts(15, 2_500_000, 1_000) == pytest.approx(37_500)


def test_ticks_and_multiplier():
    assert C.tick_size(179_700) == 100
    assert C.tick_size(1_111_000) == 1_000
    assert C.tick_size(200_000) == 500
    assert C.tick_value(179_700) == 1_000
    assert C.notional(179_700, 3) == 179_700 * 10 * 3


def test_last_trading_days_match_nh_master():
    assert C.last_trading_day(2026, 12) == date(2026, 12, 10)
    assert C.last_trading_day(2027, 1) == date(2027, 1, 14)
    assert C.last_trading_day(2027, 3) == date(2027, 3, 11)
    assert C.last_trading_day(2026, 11) == date(2026, 11, 12)


def test_contract_code_and_front_month():
    assert C.contract_code("A11", 2026, 12) == "A116C000"
    assert C.contract_code("A50", 2027, 1) == "A5071000"
    assert C.front_and_next(date(2026, 12, 10)) == ((2026, 12), (2027, 1))
    assert C.front_and_next(date(2026, 12, 11)) == ((2027, 1), (2027, 2))


def test_roll_window_and_schedule_no_double_count():
    rule = roll.RollRule()
    days = roll.roll_window(2026, 12, rule)
    assert days == [date(2026, 12, 7), date(2026, 12, 8), date(2026, 12, 9), date(2026, 12, 10)]
    sched = roll.roll_schedule(-400, 2026, 12, rule)   # inverse fund short 400 near contracts
    assert sum(r["far_trade"] for r in sched) == pytest.approx(-400)   # ends short 400 in far month
    assert sum(r["near_trade"] for r in sched) == pytest.approx(400)   # buys back near
    for r in sched:
        assert r["near_trade"] + r["far_trade"] == pytest.approx(0)    # roll is exposure-neutral


def test_spread_pnl():
    # long far / short near 2 contracts; spread widens by 300 KRW -> 2*10*300
    assert roll.spread_pnl(101_000, 100_000, 101_500, 100_200, 2) == pytest.approx(6_000)
    with pytest.raises(ValueError):
        roll.spread_pnl(1, 1, 1, 1, 1.5)


def test_costs_ordering():
    p = 179_700
    vals = [costs.round_trip_cost(p, p, 1, costs.MODELS[k]) for k in ("C0", "C1", "C2", "C3", "C4")]
    assert vals[0] == 0
    assert vals == sorted(vals)
    # C2 = fees + half tick each side = fees + 1 tick round trip
    fees = 2 * (costs.COMMISSION_RATE + costs.EXCHANGE_FEE_RATE) * p * 10
    assert vals[2] == pytest.approx(fees + 100 * 10)
    assert costs.cost_per_side(p, 0, costs.MODELS["C3"]) == 0
