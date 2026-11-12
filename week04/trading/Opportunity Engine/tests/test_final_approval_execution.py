"""LLM 최종 승인 뒤 전략을 재판단하지 않고 주문하는 경계를 검증한다."""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from opportunity.engine import OpportunityEngine
from opportunity.execution import ExecutionError, PairExecutor
from opportunity.execution_runtime import TradeCoordinator
from tests.helpers import config, shock, warm_engine
from tests.test_execution import Broker
from tests.test_execution_runtime import FakeExecutor


@pytest.fixture
def approved_setup(tmp_path):
    executors = []

    def make(*, direction=1, approval_is_final=True):
        cfg = config()
        engine = OpportunityEngine(cfg)
        rows, _ = warm_engine(engine)
        snapshot = shock(rows, direction=direction)
        event = engine.update(snapshot)
        assert event["status"] == "candidate"
        candidate = deepcopy(event["candidate"])
        clock = [snapshot.observed_at + timedelta(seconds=1)]
        candidate["reviewed_at"] = clock[0].isoformat()
        candidate["llm_decision"] = {
            "candidate_id": candidate["candidate_id"],
            "decision_id": "approved-1", "decision": "ENTER",
            "model_version": "test:approved", "valid_until": candidate["expires_at"],
            "synthetic": True,
        }
        broker = Broker(snapshot)
        executor = PairExecutor(cfg, broker, tmp_path / f"journal{len(executors)}.jsonl",
                                lock_path=tmp_path / f"lock{len(executors)}",
                                now=lambda: clock[0], approval_is_final=approval_is_final)
        executors.append(executor)
        return cfg, engine, broker, executor, candidate, snapshot, clock

    yield make
    for executor in executors:
        executor.close()


@pytest.mark.parametrize("direction", [1, -1])
def test_final_approval_sends_both_legs_after_z_moves_past_stop(approved_setup, monkeypatch, direction):
    cfg, engine, broker, executor, candidate, row, clock = approved_setup(direction=direction)
    moved = replace(row, naver=replace(row.naver, bid=row.naver.bid + direction * 50,
                                      ask=row.naver.ask + direction * 50))
    check = engine._trade_evaluation(candidate, moved, clock[0])
    assert check["ready"] is True
    assert abs(check["z_score"]) >= cfg.stop_z
    candidate["snapshot"] = moved.to_dict()
    candidate["trade_estimate"]["net_profit_if_target_reached"] = -1_000_000
    broker.snapshot = moved
    executor.snapshot_provider = lambda: moved
    monkeypatch.setattr(OpportunityEngine, "_trade_evaluation",
                        lambda *_: pytest.fail("승인 뒤 전략 검사를 다시 호출함"))
    executor.entry_risk_check = lambda *_: pytest.fail("승인 뒤 별도 위험 검사를 호출함")

    result = executor.enter(candidate)

    assert result["orders_sent"] == 2
    assert result["approval_is_final"] is True
    assert broker.send_calls == [(leg["symbol"], leg["side"], leg["quantity"])
                                 for leg in candidate["legs"]]


def test_final_approval_does_not_repeat_quote_age_depth_or_fees(approved_setup, monkeypatch):
    cfg, engine, broker, executor, candidate, row, clock = approved_setup()
    old = row.observed_at - timedelta(minutes=5)
    moved = replace(row, naver=replace(row.naver, bid_qty=0, ask_qty=0, quote_time=old),
                    index=replace(row.index, bid_qty=0, ask_qty=0, quote_time=old))
    executor.config = replace(cfg, naver=replace(cfg.stock, fee_per_contract=None, fee_rate=None),
                              index=replace(cfg.index, fee_per_contract=None, fee_rate=None))
    executor.snapshot_provider = lambda: moved
    monkeypatch.setattr(OpportunityEngine, "_trade_evaluation",
                        lambda *_: pytest.fail("전략 검사가 재호출됨"))

    assert executor.enter(candidate)["orders_sent"] == 2


def test_final_approval_sends_both_legs_when_current_estimated_profit_is_negative(approved_setup):
    cfg, engine, broker, executor, candidate, row, clock = approved_setup()
    expensive = replace(cfg, slippage_ticks=100_000, cost_filter_enabled=True)
    check = OpportunityEngine(expensive)._trade_evaluation(candidate, row, clock[0])
    assert check["reason"] == "cost_exceeds_opportunity"
    assert check["net_profit_if_target_reached"] < 0
    candidate["trade_estimate"] = check
    executor.config = expensive

    assert executor.enter(candidate)["orders_sent"] == 2


def test_account_calls_crossing_candidate_ttl_do_not_split_approved_pair(approved_setup):
    cfg, engine, broker, executor, candidate, row, clock = approved_setup()
    initial_positions = broker.positions

    def delayed_positions():
        clock[0] += timedelta(seconds=cfg.candidate_ttl_seconds + 1)
        return initial_positions()

    broker.positions = delayed_positions
    executor.snapshot_provider = lambda: row

    assert executor.enter(candidate)["orders_sent"] == 2
    assert clock[0].isoformat() > candidate["expires_at"]


@pytest.mark.parametrize("change", ["not_enter", "wrong_candidate", "missing_id", "late_review"])
def test_final_mode_still_requires_real_matching_timely_approval(approved_setup, change):
    cfg, engine, broker, executor, candidate, row, clock = approved_setup()
    if change == "not_enter":
        candidate["llm_decision"]["decision"] = "REJECT"
    elif change == "wrong_candidate":
        candidate["llm_decision"]["candidate_id"] = "another-candidate"
    elif change == "missing_id":
        candidate["llm_decision"]["decision_id"] = ""
    else:
        candidate["reviewed_at"] = candidate["expires_at"]
        clock[0] += timedelta(minutes=1)

    assert executor.enter(candidate)["orders_sent"] == 0
    assert not broker.send_calls


def test_final_mode_keeps_account_capacity_and_existing_position_checks(approved_setup):
    cfg, engine, broker, executor, candidate, row, clock = approved_setup()
    broker.orderable_value = 0
    assert executor.enter(candidate)["reason"] == "insufficient_orderable_quantity"
    broker.orderable_value = 100
    broker.extra_positions = [{"symbol": "OTHER", "side": "BUY", "quantity": 1, "closable": 1}]
    assert executor.enter(candidate)["reason"] == "existing_account_position"
    assert not broker.send_calls


def test_final_mode_keeps_candidate_duplicate_guard(approved_setup):
    cfg, engine, broker, executor, candidate, row, clock = approved_setup()
    assert executor.enter(candidate)["orders_sent"] == 2
    with pytest.raises(ExecutionError, match="candidate_already_attempted"):
        executor._validate_candidate(candidate, clock[0])


def test_default_executor_does_not_retest_latest_quote_z(approved_setup):
    cfg, engine, broker, executor, candidate, row, clock = approved_setup(approval_is_final=False)
    moved = replace(row, naver=replace(row.naver, bid=row.naver.bid + 50,
                                      ask=row.naver.ask + 50))
    executor.snapshot_provider = lambda: moved
    assert executor.enter(candidate)["orders_sent"] == 2
    assert len(broker.send_calls) == 2


def test_final_coordinator_skips_strategy_and_clock_checks_and_keeps_duplicate_guard(approved_setup):
    cfg, engine, broker, executor, candidate, row, clock = approved_setup()
    worker = FakeExecutor(block_enter=True)
    worker.broker = broker
    coordinator = TradeCoordinator(cfg, engine, worker, clock=lambda: clock[0],
                                   approval_required=True, simulation=True, approval_is_final=True)
    engine._trade_evaluation = lambda *_: pytest.fail("승인 후 전략 검사가 재호출됨")
    coordinator._snapshot_problem = lambda *_: pytest.fail("승인 후 시계 검사가 재호출됨")
    coordinator.start()
    assert worker.started.wait(1)
    try:
        clock[0] += timedelta(minutes=1)
        assert coordinator.submit_reviewed(candidate)
        assert worker.entered.wait(1)
        assert not coordinator.submit_reviewed(candidate)
        assert coordinator.summary()["approval_is_final"] is True
    finally:
        coordinator.request_stop()
        worker.allow_enter.set()
        assert coordinator.join(2)
        coordinator.drain()


def test_final_coordinator_requires_approval_mode(approved_setup):
    cfg, engine, broker, executor, candidate, row, clock = approved_setup()
    with pytest.raises(ValueError, match="LLM"):
        TradeCoordinator(cfg, engine, executor, approval_is_final=True)


def test_final_coordinator_keeps_shutdown_guard(approved_setup):
    cfg, engine, broker, executor, candidate, row, clock = approved_setup()
    worker = FakeExecutor()
    worker.broker = broker
    coordinator = TradeCoordinator(cfg, engine, worker, clock=lambda: clock[0],
                                   approval_required=True, simulation=True, approval_is_final=True)
    coordinator.start()
    assert worker.started.wait(1)
    try:
        coordinator.request_stop()
        assert not coordinator.submit_reviewed(candidate)
    finally:
        assert coordinator.join(2)
        coordinator.drain()
