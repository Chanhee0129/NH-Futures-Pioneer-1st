"""시점·결측·학습 구간 선택과 상품별 손익 단위 회귀 검사."""
from datetime import datetime, timedelta, timezone

import pytest

from week05_old.data_massive import validate as module


def sample():
    t = datetime(2024, 11, 20, 7, tzinfo=timezone.utc)
    event = {"event_id": "cpi", "time": t, "release_datetime_kst": "2024-11-20T16:00:00+09:00"}
    rows = {}
    for minute, opening, close in ((-1, 1.30, 1.30), (2, 1.301, 1.301),
                                   (3, 1.302, 1.302), (4, 1.3005, 1.3005),
                                   (9, 1.3015, 1.3015), (19, 1.3002, 1.3002),
                                   (34, 1.3012, 1.3012)):
        rows[t + timedelta(minutes=minute)] = {"open": opening, "close": close, "ticker": "M6BZ4"}
    return event, rows


def test_signal_completed_then_delayed_open_fill_and_exact_holding():
    event, rows = sample()
    trade, reason = module.baseline_trade(event, rows, "M6B", "momentum", 5)
    assert reason == "OK"
    assert trade["entry_time_utc"] == "2024-11-20T07:04:00+00:00"
    assert trade["exit_time_utc"] == "2024-11-20T07:09:00+00:00"
    assert trade["entry_price"] == 1.3005
    assert trade["gross_ticks"] == 10
    assert trade["gross_usd"] == 6.25
    reverse, _ = module.baseline_trade(event, rows, "M6B", "reversal", 5)
    assert reverse["gross_ticks"] == -10
    # 필요한 시각의 가격만으로 계산합니다.
    assert len(rows) < 10


def test_missing_exit_is_excluded_without_searching_for_a_later_fill():
    event, rows = sample()
    del rows[event["time"] + timedelta(minutes=9)]
    trade, reason = module.baseline_trade(event, rows, "M6B", "momentum", 5)
    assert trade is None
    assert reason == "MISSING_EXIT"


def test_zero_initial_change_is_not_assigned_a_direction():
    event, rows = sample()
    rows[event["time"] + timedelta(minutes=2)]["close"] = 1.30
    trade, reason = module.baseline_trade(event, rows, "M6B", "momentum", 15)
    assert trade is None
    assert reason == "ZERO_INITIAL_MOVE"


@pytest.mark.parametrize("product,expected", [("6B", 27), ("M6B", 4.5)])
def test_contract_multiplier_and_round_trip_cost_are_applied_once(product, expected):
    instrument = module.instrument_for(product, product + "Z4")
    costs = module.cost_scenarios(1)
    assert costs["base"].round_trip(instrument) == expected
    trade = {"gross_ticks": 10, "gross_usd": 10 * instrument.tick_value}
    result = module.metrics([trade], instrument, costs)
    assert result["scenarios"]["base"]["total_net_usd"] == trade["gross_usd"] - expected


def test_policy_selection_uses_only_common_training_events():
    instrument = module.instrument_for("6B", "6BZ4")
    costs = module.cost_scenarios(1)
    def trade(event_id, ticks):
        return {"event_id": event_id, "gross_ticks": ticks, "gross_usd": ticks * instrument.tick_value}
    results = {("momentum", 5): [trade("a", 1), trade("b", 1000), trade("test", 10000)],
               ("reversal", 15): [trade("a", 2), trade("c", -1000), trade("test", -10000)]}
    selected, common, _ = module.select_policy(results, {"a", "b", "c"}, instrument, costs)
    assert common == {"a"}
    assert selected == {"direction": "reversal", "holding_minutes": 15}
    # 평가 사건의 손익을 바꿔도 학습 선택은 같습니다.
    results["momentum", 5][-1]["gross_usd"] = -1e10
    results["reversal", 15][-1]["gross_usd"] = 1e10
    assert module.select_policy(results, {"a", "b", "c"}, instrument, costs)[0] == selected


def test_no_common_training_events_produces_no_selection():
    instrument = module.instrument_for("6B", "6BZ4")
    results = {("momentum", 5): [{"event_id": "a", "gross_ticks": 1, "gross_usd": 6.25}],
               ("reversal", 15): [{"event_id": "b", "gross_ticks": 2, "gross_usd": 12.5}]}
    selected, common, _ = module.select_policy(results, {"a", "b"}, instrument, module.cost_scenarios(1))
    assert selected is None
    assert not common


def test_pairing_compares_only_same_event_rule_and_holding():
    rows = [dict(product="6B", event_id="a", direction="momentum", holding_minutes=5, split="test",
                 gross_ticks=2, net_base_usd=-14.5, side="LONG"),
            dict(product="M6B", event_id="a", direction="momentum", holding_minutes=5, split="test",
                 gross_ticks=1, net_base_usd=-3.875, side="LONG"),
            dict(product="M6B", event_id="b", direction="momentum", holding_minutes=5, split="test",
                 gross_ticks=1, net_base_usd=-3.875, side="LONG")]
    pairs = module.paired_comparison(rows)
    assert len(pairs) == 1
    assert pairs[0]["event_id"] == "a"
    assert pairs[0]["same_entry_side"]
