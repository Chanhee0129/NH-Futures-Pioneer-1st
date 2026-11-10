"""비용 필터 전환을 가상 시세와 주문 없는 사전 검사로 검증한다."""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from opportunity.engine import OpportunityEngine
from opportunity.execution import ExecutionError, PairExecutor
from opportunity.models import EngineConfig
from tests.helpers import config, shock, warm_engine


def candidate_event(cfg, direction=1):
    engine = OpportunityEngine(cfg)
    rows, _ = warm_engine(engine)
    row = shock(rows, direction=direction)
    return engine, row, engine.update(row)


def expensive_config(enabled):
    base = config(cost_filter_enabled=enabled)
    return replace(base, naver=replace(base.stock, fee_per_contract=10000))


def test_legacy_config_keeps_cost_filter_enabled_and_false_round_trips():
    legacy = config().to_dict()
    legacy.pop("cost_filter_enabled")
    assert EngineConfig.from_dict(legacy).cost_filter_enabled is True
    assert EngineConfig.from_dict(config(cost_filter_enabled=False).to_dict()).cost_filter_enabled is False


@pytest.mark.parametrize("invalid", [None, 0, 1, "true", "false", [], {}])
def test_cost_filter_requires_json_boolean(invalid):
    raw = config().to_dict()
    raw["cost_filter_enabled"] = invalid
    with pytest.raises(ValueError, match="cost_filter_enabled"):
        EngineConfig.from_dict(raw)


@pytest.mark.parametrize("direction", [1, -1])
def test_disabling_only_cost_filter_allows_negative_net_candidate_and_keeps_estimate(direction):
    enabled, _, blocked = candidate_event(expensive_config(True), direction)
    disabled, _, allowed = candidate_event(expensive_config(False), direction)
    assert blocked["status"] == "blocked"
    assert blocked["reason"] == "cost_exceeds_opportunity"
    assert enabled.pending_candidate is None
    assert allowed["status"] == "candidate"
    assert disabled.pending_candidate is not None
    before, after = blocked["trade_check"], allowed["candidate"]["trade_estimate"]
    assert before["cost_filter_enabled"] is True
    assert after["cost_filter_enabled"] is False
    assert before["cost_filter_passed"] is after["cost_filter_passed"] is False
    assert after["ready"] is True
    assert after["net_profit_if_target_reached"] < 0
    assert after["round_trip_cost"] > 0
    for field in ("round_trip_cost", "cost_components", "gross_profit_if_target_reached",
                  "net_profit_if_target_reached", "z_score", "fees_estimated", "fee_sources"):
        assert after[field] == before[field]
    assert allowed["orders_sent"] == 0


def test_disabled_filter_still_records_when_economics_pass():
    _, _, event = candidate_event(config(cost_filter_enabled=False))
    assert event["status"] == "candidate"
    estimate = event["candidate"]["trade_estimate"]
    assert estimate["cost_filter_enabled"] is False
    assert estimate["cost_filter_passed"] is True


@pytest.mark.parametrize("enabled", [True, False])
def test_executor_recomputes_cost_with_same_toggle_before_any_order(tmp_path, enabled):
    # 기존 후보의 저비용 추정치를 신뢰하지 않고 현재 설정으로 재계산한다.
    _, row, event = candidate_event(config())
    candidate = event["candidate"]
    assert candidate["trade_estimate"]["cost_filter_passed"] is True
    broker = SimpleNamespace(environment="DEMO", simulation=True)
    executor = PairExecutor(expensive_config(enabled), broker, tmp_path / "journal.jsonl",
                            lock_path=tmp_path / "account.lock", now=lambda: row.observed_at)
    try:
        if enabled:
            with pytest.raises(ExecutionError, match="cost_exceeds_opportunity"):
                executor._validate_candidate(candidate, row.observed_at)
        else:
            assert executor._validate_candidate(candidate, row.observed_at) == row
        assert executor.orders_sent == 0
    finally:
        executor.close()


@pytest.mark.parametrize("problem", ["stale_quote", "insufficient_quote_depth",
                                    "gross_notional_limit", "executable_signal_not_valid",
                                    "unverified_instrument_metadata"])
def test_disabling_cost_filter_keeps_other_execution_checks(problem):
    cfg = expensive_config(False)
    _, row, event = candidate_event(cfg)
    candidate = deepcopy(event["candidate"])
    now = row.observed_at
    if problem == "stale_quote":
        now += timedelta(seconds=cfg.max_quote_age_seconds + 1)
    elif problem == "insufficient_quote_depth":
        row = replace(row, naver=replace(row.stock, bid_qty=0))
    elif problem == "gross_notional_limit":
        cfg = replace(cfg, max_gross_notional=1)
    elif problem == "executable_signal_not_valid":
        candidate["frozen_spread"]["mean"] += 1
    else:
        cfg = replace(cfg, naver=replace(cfg.stock, fee_per_contract=None))
    result = OpportunityEngine(cfg)._trade_evaluation(candidate, row, now)
    assert result["ready"] is False
    assert result["reason"] == problem


def test_disabling_cost_filter_keeps_entry_signal_and_stop_band():
    cfg = expensive_config(False)
    for amplitude, reason in ((0.0001, "below_entry_threshold"), (0.1, "beyond_stop_band")):
        engine = OpportunityEngine(cfg)
        rows, _ = warm_engine(engine)
        result = engine.update(shock(rows, amplitude=amplitude))
        assert result["reason"] == reason
        assert engine.pending_candidate is None

