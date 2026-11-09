"""자동 위험 맥락의 출처·선택 한도·기존 퀀트 제약을 오프라인으로 확인한다."""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from llm_bridge.risk import CashSpreadRiskPolicy, cash_spread_guard
from opportunity.engine import OpportunityEngine
from opportunity.llm_runtime_context import build_runtime_risk
from tests.helpers import config, history, shock, warm_engine


@pytest.fixture
def pair():
    base = config()
    cfg = replace(base,
                  naver=replace(base.stock, name="NAVER 주식선물", underlying_name="NAVER",
                                contract_month="2026-11", expiry_date="2026-11-12",
                                fee_source="TEST_CONFIG_ACCOUNT_RATE_UNVERIFIED"),
                  index=replace(base.index, name="미니코스피200", contract_month="2026-11",
                                expiry_date="2026-11-12", fee_source="TEST_CONFIG_ACCOUNT_RATE_UNVERIFIED"))
    rows = [replace(row, data_kind="live_market", source="NH_DOMESTIC_DEMO_WS") for row in history()]
    engine = OpportunityEngine(cfg)
    warm_engine(engine, rows)
    row = replace(shock(rows), data_kind="live_market", source="NH_DOMESTIC_DEMO_WS")
    event = engine.update(row)
    assert event["status"] == "candidate", event
    return cfg, event["candidate"], row


def test_default_policy_preserves_quant_rules_without_inventing_limits_or_verification(pair):
    cfg, candidate, row = pair
    before = deepcopy(candidate)
    policy = build_runtime_risk(cfg, candidate, row.observed_at)
    assert policy.policy_basis == "native_quant"
    assert policy.max_position_loss_krw is policy.min_reward_risk is None
    assert policy.cost_verified_at is None
    assert policy.instruments == []
    assert policy.provenance["account_fee_verified"] is False
    assert policy.provenance["external_metadata_verified_by_this_builder"] is False
    assert policy.provenance["fees_estimated"] is True
    assert policy.provenance["instruments"][0]["fee_source"] == cfg.stock.fee_source
    assert policy.provenance["instruments"][0]["configuration"]["expiry_date"] == cfg.stock.expiry_date
    assert cash_spread_guard(candidate, cfg, row, row.observed_at, policy, "SHADOW").allowed
    assert candidate == before


def test_manual_policy_still_requires_verified_metadata_and_explicit_limits(pair):
    cfg, candidate, row = pair
    policy = CashSpreadRiskPolicy()
    assert policy.policy_basis == "manual_verified"
    result = cash_spread_guard(candidate, cfg, row, row.observed_at, policy, "SHADOW")
    assert not result.allowed
    assert {"RISK_LIMITS_NOT_CONFIGURED", "CONTRACT_SESSION_NOT_VERIFIED", "COST_NOT_VERIFIED"} <= set(result.reasons)


def test_empty_native_policy_does_not_bypass_guard(pair):
    cfg, candidate, row = pair
    policy = CashSpreadRiskPolicy(policy_basis="native_quant")
    result = cash_spread_guard(candidate, cfg, row, row.observed_at, policy, "SHADOW")
    assert not result.allowed
    assert "NATIVE_POLICY_PROVENANCE_MISMATCH" in result.reasons


def test_optional_limits_only_apply_when_explicitly_configured(pair):
    cfg, candidate, row = pair
    default = build_runtime_risk(cfg, candidate, row.observed_at)
    expected = cash_spread_guard(candidate, cfg, row, row.observed_at, default, "SHADOW")
    policy = build_runtime_risk(cfg, candidate, row.observed_at,
                                {"WEEK04_MAX_POSITION_LOSS_KRW": str(expected.stop_loss_krw / 2),
                                 "WEEK04_MIN_REWARD_RISK": str(expected.reward_risk * 2)})
    result = cash_spread_guard(candidate, cfg, row, row.observed_at, policy, "SHADOW")
    assert not result.allowed
    assert {"POSITION_LOSS_LIMIT", "INVALID_NET_REWARD_RISK"} <= set(result.reasons)


@pytest.mark.parametrize("value", ["", "  ", None])
def test_blank_limits_remain_unspecified(pair, value):
    cfg, candidate, row = pair
    policy = build_runtime_risk(cfg, candidate, row.observed_at,
                               {"WEEK04_MAX_POSITION_LOSS_KRW": value, "WEEK04_MIN_REWARD_RISK": value})
    assert policy.max_position_loss_krw is policy.min_reward_risk is None


@pytest.mark.parametrize("value", ["0", "-1", "nan", "inf", True, "secret_invalid_value"])
def test_invalid_limits_fail_without_echoing_values(pair, value):
    cfg, candidate, row = pair
    with pytest.raises(ValueError, match="invalid_optional_llm_risk_limit:WEEK04_MAX_POSITION_LOSS_KRW") as captured:
        build_runtime_risk(cfg, candidate, row.observed_at, {"WEEK04_MAX_POSITION_LOSS_KRW": value})
    assert "secret_invalid_value" not in str(captured.value)


def test_policy_for_different_candidate_or_configuration_cannot_be_reused(pair):
    cfg, candidate, row = pair
    policy = build_runtime_risk(cfg, candidate, row.observed_at)
    changed = deepcopy(candidate)
    changed["candidate_id"] = "another-candidate"
    result = cash_spread_guard(changed, cfg, row, row.observed_at, policy, "SHADOW")
    assert "NATIVE_POLICY_PROVENANCE_MISMATCH" in result.reasons
    result = cash_spread_guard(candidate, replace(cfg, cost_buffer=2), row, row.observed_at, policy, "SHADOW")
    assert "NATIVE_POLICY_PROVENANCE_MISMATCH" in result.reasons


def test_approval_recheck_keeps_latest_quote_and_depth_requirements(pair):
    cfg, candidate, row = pair
    policy = build_runtime_risk(cfg, candidate, row.observed_at)
    stale = row.observed_at + timedelta(seconds=6)
    result = cash_spread_guard(candidate, cfg, row, stale, policy, "SHADOW")
    assert not result.allowed
    assert "STALE_OR_FUTURE_QUOTE" in result.reasons
    thin = replace(row, naver=replace(row.stock, bid_qty=0, ask_qty=0))
    result = cash_spread_guard(candidate, cfg, thin, row.observed_at, policy, "SHADOW")
    assert not result.allowed
    assert "INSUFFICIENT_DEPTH" in result.reasons


def test_native_policy_preserves_cost_buffer_check(pair):
    cfg, candidate, row = pair
    costly = replace(cfg, cost_buffer=1_000_000)
    with pytest.raises(ValueError, match="NATIVE_COST_EXCEEDS_OPPORTUNITY"):
        build_runtime_risk(costly, candidate, row.observed_at)


def test_builder_rejects_expired_contract_and_changed_exit_plan(pair):
    cfg, candidate, row = pair
    changed = deepcopy(candidate)
    expired = replace(cfg, naver=replace(cfg.stock, expiry_date=row.observed_at.date().isoformat()))
    changed["legs"][0]["expiry_date"] = expired.stock.expiry_date
    with pytest.raises(ValueError, match="NATIVE_CONTRACT_EXPIRED_OR_UNSPECIFIED"):
        build_runtime_risk(expired, changed, row.observed_at)
    changed = deepcopy(candidate)
    changed["risk_plan"]["max_holding_seconds"] += 1
    with pytest.raises(ValueError, match="NATIVE_EXIT_PLAN_CHANGED"):
        build_runtime_risk(cfg, changed, row.observed_at)


def test_context_tracks_effective_tick_at_current_quote_instead_of_stored_tick(pair):
    cfg, candidate, row = pair
    # 같은 가격대에서 유효한 실제 호가 규칙이 저장된 진단용 tick_size보다 우선한다.
    scaled = replace(cfg, naver=replace(cfg.stock, tick_rule="krx_stock_futures", tick_size=500))
    row = replace(row, naver=replace(row.stock, bid=1000, ask=1001, close=1000.5))
    changed = deepcopy(candidate)
    changed["snapshot"] = row.to_dict()
    frozen = changed["frozen_spread"]
    from opportunity.statistics import spread_value
    midpoint_spread = spread_value(1000.5, (row.index.bid + row.index.ask) / 2,
                                  frozen["beta"], frozen["reference_naver"], frozen["reference_index"])
    # 손절·목표 규칙은 그대로 두고 이 가격을 유효한 진입 z=3으로 만드는 검사용 기준이다.
    frozen["mean"] = midpoint_spread - 3 * frozen["std"]
    cash = changed["legs"][0]["quantity"] * scaled.stock.multiplier * 1000.5 - changed["legs"][1]["quantity"] * scaled.index.multiplier * ((row.index.bid + row.index.ask) / 2)
    frozen["target_cash_spread"] = cash - 10_000
    frozen["stop_cash_spread"] = cash + 10_000
    policy = build_runtime_risk(scaled, changed, row.observed_at)
    assert policy.provenance["instruments"][0]["configuration"]["tick_size"] == 500
    assert policy.provenance["instruments"][0]["effective_tick_size"] == 1


def test_provenance_cannot_claim_account_verified_fees(pair):
    cfg, candidate, row = pair
    policy = build_runtime_risk(cfg, candidate, row.observed_at)
    provenance = deepcopy(policy.provenance)
    provenance["account_fee_verified"] = True
    bad = policy.model_copy(update={"provenance": provenance})
    result = cash_spread_guard(candidate, cfg, row, row.observed_at, bad, "SHADOW")
    assert "NATIVE_POLICY_PROVENANCE_MISMATCH" in result.reasons


def test_unrelated_credentials_are_not_copied_into_policy(pair):
    cfg, candidate, row = pair
    policy = build_runtime_risk(cfg, candidate, row.observed_at,
                               {"ANTHROPIC_API_KEY": "not-a-real-key-do-not-log",
                                "NH_ACCOUNT": "private-account-fixture"})
    saved = policy.model_dump_json()
    assert "not-a-real-key-do-not-log" not in saved
    assert "private-account-fixture" not in saved
    assert "ANTHROPIC_API_KEY" not in saved


def test_missing_fee_cannot_be_filled_by_automatic_context(pair):
    cfg, candidate, row = pair
    missing = replace(cfg, naver=replace(cfg.stock, fee_per_contract=None, fee_rate=None))
    with pytest.raises(ValueError, match="NATIVE_UNVERIFIED_INSTRUMENT_METADATA"):
        build_runtime_risk(missing, candidate, row.observed_at)


def test_future_policy_context_is_rejected(pair):
    cfg, candidate, row = pair
    policy = build_runtime_risk(cfg, candidate, row.observed_at)
    provenance = deepcopy(policy.provenance)
    provenance["evaluated_at"] = (row.observed_at + timedelta(seconds=1)).isoformat()
    bad = policy.model_copy(update={"provenance": provenance})
    result = cash_spread_guard(candidate, cfg, row, row.observed_at, bad, "SHADOW")
    assert "NATIVE_POLICY_TIME_INVALID" in result.reasons
