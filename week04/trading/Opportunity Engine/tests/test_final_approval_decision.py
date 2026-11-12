"""실제 모델 호출 없이 승인 후 가격 변동과 전달 경계를 검사한다."""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from opportunity.decision_runtime import DecisionCoordinator
from opportunity.engine import OpportunityEngine
from tests.helpers import config, shock, warm_engine
from tests.test_decision_runtime import Execution, Provider, Recorder, finish, reasons


@pytest.fixture
def flow():
    resources = []

    def make(*, approval_is_final=True, provider=None, **config_changes):
        cfg = config(**config_changes)
        engine = OpportunityEngine(cfg)
        rows, _ = warm_engine(engine)
        event = engine.update(shock(rows))
        assert event["status"] == "candidate"
        clock = [engine.latest.observed_at]
        provider = provider or Provider(delayed=True)
        execution, recorder = Execution(), Recorder()
        coordinator = DecisionCoordinator(cfg, engine, execution, provider, recorder,
                                          clock=lambda: clock[0], approval_is_final=approval_is_final)
        resources.append((coordinator, provider))
        assert coordinator.capture(event)
        assert provider.entered.wait(1)
        return coordinator, provider, execution, engine, event, clock, recorder

    yield make
    for coordinator, provider in resources:
        provider.release.set()
        coordinator.close(timeout=1)


def move_quotes(engine, candidate, at, z):
    frozen = candidate["frozen_spread"]
    current = engine.latest
    index_mid = (current.index.bid + current.index.ask) / 2
    residual = frozen["mean"] + z * frozen["std"]
    stock_mid = frozen["reference_naver"] * (
        1 + residual + frozen["beta"] * (index_mid / frozen["reference_index"] - 1))
    stock_mid = round(stock_mid, 3)
    row = replace(current, observed_at=at,
                  naver=replace(current.naver, bid=round(stock_mid-.001, 3),
                                ask=round(stock_mid+.001, 3), quote_time=at),
                  index=replace(current.index, quote_time=at))
    assert engine.refresh_quotes(row)["status"] == "quote_refreshed"
    return engine._trade_evaluation(candidate, row, at)


@pytest.mark.parametrize("latest_z", [0.5, 12.0])
@pytest.mark.parametrize("approval_is_final", [False, True])
def test_approval_after_market_moves_uses_final_decision(flow, latest_z, approval_is_final):
    coordinator, provider, execution, engine, event, clock, recorder = flow(
        approval_is_final=approval_is_final, cost_filter_enabled=False)
    original = deepcopy(event["candidate"])
    clock[0] += timedelta(seconds=19)
    check = move_quotes(engine, original, clock[0], latest_z)
    assert check["ready"] is True
    assert check["z_score"] == pytest.approx(latest_z, abs=0.003)
    provider.release.set()
    events = finish(coordinator, provider)
    assert len(execution.calls) == 1
    if approval_is_final:
        reviewed, _ = execution.calls[0]
        assert reviewed["legs"] == original["legs"]
        assert reviewed["frozen_spread"] == original["frozen_spread"]
        assert reviewed["risk_plan"] == original["risk_plan"]
        assert reviewed["trade_estimate"] == original["trade_estimate"]
        assert reviewed["approval_is_final"] is True
        assert reviewed["requires_independent_risk_check"] is False
        assert reviewed["snapshot"] == engine.latest.to_dict()
        approvals = [e for e in events if e["status"] == "decision_approved"]
        assert len(approvals) == 1
        assert approvals[0]["reason"] == "llm_approved_direct_entry"
        assert len([e for name, e in recorder.rows
                    if name == "events" and e["status"] == "decision_approved"]) == 1
    else:
        reviewed, _ = execution.calls[0]
        assert reviewed["trade_estimate"] == check
        assert reviewed["requires_independent_risk_check"] is True
        assert not any(e.get("status") == "decision_approved" for e in events)


def test_negative_estimated_profit_does_not_reject_final_approval(flow, monkeypatch):
    coordinator, provider, execution, engine, event, _, _ = flow(
        cost_filter_enabled=False, slippage_ticks=1000)
    assert event["candidate"]["trade_estimate"]["net_profit_if_target_reached"] < 0
    monkeypatch.setattr(engine, "_trade_evaluation", lambda *_: pytest.fail("승인 후 시장 재검사"))
    provider.release.set()
    finish(coordinator, provider)
    assert len(execution.calls) == 1


@pytest.mark.parametrize("approval_is_final", [False, True])
def test_additional_provider_guard_is_skipped_only_for_final_approval(flow, approval_is_final):
    provider = Provider(delayed=True)
    calls = []
    provider.recheck_risk = lambda *args: calls.append(args) or False
    coordinator, provider, execution, _, _, _, _ = flow(
        provider=provider, approval_is_final=approval_is_final)
    provider.release.set()
    finish(coordinator, provider)
    assert len(calls) == (0 if approval_is_final else 1)
    assert bool(execution.calls) is approval_is_final


@pytest.mark.parametrize("decision", ["WAIT", "REJECT"])
def test_final_mode_never_forwards_non_enter_decisions(flow, decision):
    provider = Provider(decision, delayed=True)
    coordinator, provider, execution, _, _, _, recorder = flow(provider=provider)
    provider.release.set()
    finish(coordinator, provider)
    assert not execution.calls
    assert "llm_approved_direct_entry" not in reasons(recorder)


def test_final_approval_can_preserve_candidate_snapshot_without_latest_market(flow):
    coordinator, provider, execution, engine, event, _, _ = flow()
    engine.latest = None
    provider.release.set()
    finish(coordinator, provider)
    assert execution.calls[0][0]["snapshot"] == event["candidate"]["snapshot"]


def test_final_mode_keeps_candidate_identity_and_expiry_checks(flow):
    coordinator, provider, execution, engine, _, _, recorder = flow()
    engine.pending_candidate["legs"][0]["quantity"] += 1
    provider.release.set()
    finish(coordinator, provider)
    assert not execution.calls
    assert "candidate_replaced_or_modified" in reasons(recorder)

    coordinator, provider, execution, _, _, clock, recorder = flow()
    clock[0] += timedelta(seconds=31)
    provider.release.set()
    finish(coordinator, provider)
    assert not execution.calls
    assert "decision_expired_or_future" in reasons(recorder)


def test_final_mode_does_not_submit_the_same_candidate_twice(flow):
    coordinator, provider, execution, _, event, _, recorder = flow()
    provider.release.set()
    finish(coordinator, provider)
    assert not coordinator.capture(event)
    assert "duplicate_candidate" in reasons(recorder)
    assert len(execution.calls) == 1
    assert coordinator.summary()["approval_is_final"] is True


def test_final_mode_keeps_active_position_block(flow):
    coordinator, provider, execution, engine, _, _, recorder = flow()
    engine.position_active = True
    provider.release.set()
    finish(coordinator, provider)
    assert not execution.calls
    assert "position_or_orders_active" in reasons(recorder)
