"""Separate synthetic LLM-to-Paper harness. No NH authentication or broker.

Virtual historical market time advances by real monotonic elapsed seconds during
inference. Synthetic constant-price quote heartbeats keep exercising the native
5s quote gate; neither candidate TTL nor model latency is frozen or extended.
These observations, fees, contracts and fills are exclusively test fixtures.
"""
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
import time

from .decision_providers import _request, _response, _CountingTransport, DecisionProviderError
from .engine import OpportunityEngine
from .execution_rehearsal import RehearsalBroker
from .io import RunRecorder
from .pipeline_commands import PipelineSession
from .synthetic import demo_config, demo_snapshots


class SyntheticReviewProvider:
    synthetic = True  # Approval may only reach a simulation coordinator.

    def __init__(self, config, log, transport):
        from llm_bridge.reversion_validator import MarketGroundedValidator
        from llm_bridge.risk import CashSpreadRiskPolicy
        self.config, self.log, self.transport = config, log, transport
        self.model_version, self.stage_calls = transport.model_version, 0
        self.policy = CashSpreadRiskPolicy(max_position_loss_krw=1_000_000, min_reward_risk=0.1)
        self.reviewer = MarketGroundedValidator(_CountingTransport(transport, self._count), log,
                                               mode="MOCK", risk_policy=self.policy)
        self.results = []

    def _count(self):
        self.stage_calls += 1

    @property
    def llm_calls(self):
        return 0 if self.model_version.startswith("mock:") else self.stage_calls

    def review(self, request):
        from llm_bridge.decision_adapter import FinalDecisionAdapter
        value = _request(request)
        if value["candidate"].get("data_kind") != "synthetic":
            raise DecisionProviderError("synthetic_candidate_required")
        result = self.reviewer.review(value["candidate"], self.config, value["history"])
        self.results.append(result)
        self.log.write("llm_decisions", {"kind": "synthetic_paper_review", "review": result})
        if result["status"] != "EVALUATED":
            raise DecisionProviderError("synthetic_review_not_evaluated")
        native = FinalDecisionAdapter.to_native(result, value["candidate"], self.reviewer.now())
        return _response(value, decision_id=result["decision"]["decision_id"],
                         decision=native["decision"], reason=native["reason"],
                         model_version=self.model_version, evidence=native["evidence"])

    def recheck_risk(self, candidate, snapshot, now):
        from llm_bridge.risk import cash_spread_guard
        return cash_spread_guard(candidate, self.config, snapshot, now, self.policy, "MOCK").allowed

    def usage_summary(self):
        return self.transport.usage_summary() if hasattr(self.transport, "usage_summary") else None

    def close(self):
        self.log.close()


def run(base, *, output=None, env_file=None, configured=False, transport_factory=None):
    from llm_bridge.logging import AuditLogger
    from llm_bridge.fixtures import FixtureProvider
    from week04.trading.llm_decision.providers import ConfiguredProvider
    from week04.trading.llm_decision.environment import llm_settings
    config = demo_config()
    # Keep native synthetic price path and thresholds; identify the tested company.
    config = replace(config, naver=replace(config.stock, symbol="SYN_SAMSUNG", name="가상 삼성전자",
                                           underlying_name="삼성전자"))
    rows = [replace(row, naver=replace(row.naver, symbol=config.stock.symbol)) for row in demo_snapshots()]
    current, started = [rows[0].observed_at], [time.monotonic()]
    def clock():
        return current[0] + timedelta(seconds=time.monotonic()-started[0])
    recorder = RunRecorder(output, Path(base), "synthetic_llm_paper", config.to_dict())
    log = AuditLogger(recorder.directory/"llm_audit", clock=lambda: clock().isoformat())
    session = provider = None
    failure = None
    try:
        if transport_factory is not None:
            transport = transport_factory(log)
        elif configured:
            if not env_file:
                raise ValueError("Explicit approved model environment file required")
            transport = ConfiguredProvider(log, config=llm_settings(env_file))
        else:
            transport = FixtureProvider()
        provider = SyntheticReviewProvider(config, log, transport)
        engine, broker = OpportunityEngine(config), RehearsalBroker()
        session = PipelineSession(config, engine, broker, provider, recorder,
                                  base=base, mode="rehearsal", clock=clock)
        session.start()
        for row in rows:
            current[0], started[0] = row.observed_at, time.monotonic()
            session.capture({"type": "snapshot", "snapshot": row.to_dict()})
            event = engine.update(row)
            session.capture({"type": "engine", "result": event})
            if event["status"] == "candidate":
                break
        else:
            raise RuntimeError("Synthetic candidate not generated")
        deadline, last_quote = time.monotonic()+35, 0.0
        while time.monotonic() < deadline:
            if time.monotonic()-last_quote >= 0.25:
                now = clock()
                quote = replace(row, observed_at=now,
                    naver=replace(row.naver, quote_time=now), index=replace(row.index, quote_time=now))
                session.capture({"type": "snapshot", "snapshot": quote.to_dict()})
                engine.refresh_quotes(quote)
                last_quote = time.monotonic()
            session.poll()
            if session.execution.summary().get("phase") in {"OPEN", "RECOVERY_REQUIRED"}:
                break
            if (provider.results and not session.decisions.summary().get("decision_pending")
                    and recorder.statuses.get("reviewed_candidate", 0) == 0):
                break
            time.sleep(0.01)
    except Exception as exc:
        failure = type(exc).__name__  # Never serialize arbitrary exception content.
    finally:
        if session:
            session.close()
        elif provider:
            provider.close()
        else:
            log.close()
    details = session.summary() if session else {}
    state = details.get("execution", {})
    details.update(input_kind="synthetic", quote_source="synthetic_constant_price_heartbeat",
                   clock_basis="historical_fixture_plus_real_elapsed_time", nh_orders_sent=0,
                   orders_sent=0, real_market_candidate_verified=False,
                   stage_calls=provider.stage_calls if provider else 0,
                   llm_calls=provider.llm_calls if provider else 0,
                   synthetic_model=provider.model_version.startswith("mock:") if provider else None,
                   synthetic_approval=True,
                   decision_counter_basis="Coordinator classifies synthetic approvals as mock; llm_calls here counts real transport attempts",
                   actions=[(r.get("decision") or {}).get("action", r["status"]) for r in provider.results] if provider else [],
                   success=bool(not failure and state.get("phase") == "CLOSED" and state.get("flat_verified")),
                   notice="Synthetic prices/contracts/fees/fills. Model may be real. NH order/fill/close NOT VERIFIED.")
    return recorder.directory, recorder.finish(error=failure, execution=details)
