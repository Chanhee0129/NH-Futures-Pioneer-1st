"""완료 분봉 신호를 호가 Z로 다시 거절하지 않는지 오프라인 검증한다."""
from dataclasses import replace
from math import ceil, floor
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from llm_bridge.decision_adapter import FinalDecisionAdapter
from llm_bridge.fixtures import FixtureProvider
from llm_bridge.logging import AuditLogger
from llm_bridge.reversion_validator import MarketGroundedValidator
from llm_bridge.risk import cash_spread_guard
from opportunity.engine import OpportunityEngine
from opportunity.llm_runtime_context import build_runtime_risk
from tests.helpers import config, shock, warm_engine


def candidate_with_different_quote_z(direction, signed_quote_z):
    base = config(cost_filter_enabled=False)
    cfg = replace(base, naver=replace(base.stock, name="NAVER 시험 선물", underlying_name="NAVER"))
    original_engine = OpportunityEngine(cfg)
    bars, _ = warm_engine(original_engine)
    row = shock(bars, direction=direction)
    original = original_engine.update(row)
    assert original["status"] == "candidate", original
    frozen = original["candidate"]["frozen_spread"]
    index_mid = (row.index.bid + row.index.ask) / 2
    residual = frozen["mean"] + direction * signed_quote_z * frozen["std"]
    stock_mid = frozen["reference_naver"] * (
        1 + residual + frozen["beta"] * (index_mid / frozen["reference_index"] - 1)
    )
    changed = replace(row, naver=replace(
        row.stock, bid=(floor(stock_mid * 1000) - 1) / 1000,
        ask=(ceil(stock_mid * 1000) + 1) / 1000))
    engine = OpportunityEngine(cfg)
    warm_engine(engine, bars)
    event = engine.update(changed)
    return cfg, engine, changed, event


@pytest.mark.parametrize("direction", [1, -1])
@pytest.mark.parametrize("signed_quote_z", [0.5, -0.5, 12.0],
                         ids=["below_entry", "opposite_side", "beyond_stop"])
def test_bar_signal_reaches_both_model_stages_despite_different_quote_z(
        tmp_path, direction, signed_quote_z):
    cfg, engine, row, event = candidate_with_different_quote_z(direction, signed_quote_z)
    assert event["status"] == "candidate", event
    candidate = event["candidate"]
    assert cfg.entry_z <= abs(candidate["signal"]["z_score"]) < cfg.stop_z
    assert candidate["trade_estimate"]["z_score"] == pytest.approx(
        direction * signed_quote_z, abs=0.003)
    assert candidate["trade_estimate"]["ready"] is True
    policy = build_runtime_risk(cfg, candidate, row.observed_at)
    guard = cash_spread_guard(candidate, cfg, row, row.observed_at, policy, "MOCK")
    assert guard.allowed, guard.reasons

    log = AuditLogger(tmp_path / "review", clock=lambda: row.observed_at.isoformat())
    model = FixtureProvider()
    reviewer = MarketGroundedValidator(model, log, mode="MOCK", risk_policy=policy)
    try:
        reviewed = reviewer.review(candidate, cfg, tuple(engine.history))
        assert reviewed["status"] == "EVALUATED", reviewed
        assert [stage for stage, _ in model.calls] == ["event_analyst", "reversion_validator"]
        assert reviewed["market_card"]["signal"]["z_score"] == pytest.approx(
            candidate["signal"]["z_score"])
        native = FinalDecisionAdapter.to_native(reviewed, candidate, row.observed_at)
        assert native["decision"] == "ENTER"
        applied = engine.accept_decision(native, row.observed_at, recheck_market=False)
        assert applied["status"] == "reviewed_candidate", applied
        assert applied["candidate"]["legs"] == candidate["legs"]
        assert applied["orders_sent"] == 0
    finally:
        log.close()


@pytest.mark.parametrize("amplitude,reason", [(0.0001, "below_entry_threshold"),
                                           (0.1, "beyond_stop_band")])
def test_completed_bar_entry_band_remains_the_signal_condition(amplitude, reason):
    engine = OpportunityEngine(config(cost_filter_enabled=False))
    bars, _ = warm_engine(engine)
    result = engine.update(shock(bars, amplitude=amplitude))
    assert result["reason"] == reason
    assert engine.pending_candidate is None
