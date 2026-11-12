"""음수 추정 순손익 후보의 모델 검토·승인 연결을 합성 자료로 검사한다."""
from dataclasses import replace

from week04.trading.llm_decision.opportunity_adapter import import_opportunity

import_opportunity()

from llm_bridge.decision_adapter import FinalDecisionAdapter
from llm_bridge.fixtures import FixtureProvider
from llm_bridge.logging import AuditLogger
from llm_bridge.reversion_validator import MarketGroundedValidator
from opportunity.engine import OpportunityEngine
from opportunity.llm_runtime_context import build_runtime_risk
from opportunity.synthetic import demo_config, demo_snapshots


def test_cost_filter_off_negative_net_reaches_both_model_stages_and_native_approval(tmp_path):
    config = replace(demo_config(), cost_filter_enabled=False, slippage_ticks=1_000)
    engine = OpportunityEngine(config)
    for row in demo_snapshots():
        event = engine.update(row)
        if event["status"] == "candidate":
            break
    assert event["status"] == "candidate"
    candidate = event["candidate"]
    assert candidate["trade_estimate"]["net_profit_if_target_reached"] < 0
    assert candidate["trade_estimate"]["cost_filter_passed"] is False

    policy = build_runtime_risk(config, candidate, row.observed_at)
    log = AuditLogger(tmp_path / "negative_net_flow", clock=lambda: row.observed_at.isoformat())
    provider = FixtureProvider()
    reviewer = MarketGroundedValidator(provider, log, mode="MOCK", risk_policy=policy)
    try:
        reviewed = reviewer.review(candidate, config, tuple(engine.history))
        assert reviewed["status"] == "EVALUATED", reviewed
        assert reviewed["guard"]["allowed"] is True
        assert reviewed["guard"]["target_net_pnl_krw"] < 0
        assert [stage for stage, _ in provider.calls] == ["event_analyst", "reversion_validator"]
        assert reviewed["decision"]["action"] == "FOLLOW_QUANT"

        applied = FinalDecisionAdapter(engine, reviewer, lambda _: None).apply(reviewed, row.observed_at)
        assert applied["status"] == "reviewed_candidate", applied
        assert applied["candidate"]["execution_allowed"] is False
        assert applied["orders_sent"] == 0
    finally:
        log.close()
