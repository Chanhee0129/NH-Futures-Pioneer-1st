"""조회 제한 중 보유·청산 상태를 유지하고, 확인된 기존 포지션만 복구한다."""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
import sys
import time
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from opportunity.execution import ExecutionError, PairExecutor
from opportunity.engine import OpportunityEngine
from opportunity.execution_runtime import TradeCoordinator
from opportunity import execution_runtime
from tests.helpers import config, shock, warm_engine
from tests.test_execution import Broker


class RateLimited(Exception):
    retryable = True

    def __init__(self, retry_after_seconds=0):
        self.retry_after_seconds = retry_after_seconds


class PollBroker(Broker):
    def __init__(self, row, behaviors=None):
        super().__init__(row, behaviors)
        self.failures = {"orders": [], "positions": []}
        self.calls = {"orders": 0, "positions": 0}

    def _query(self, name):
        self.calls[name] += 1
        if self.failures[name]:
            error = self.failures[name].pop(0)
            if error:
                raise error

    def orders(self):
        self._query("orders")
        return super().orders()

    def positions(self):
        self._query("positions")
        return super().positions()


@pytest.fixture
def setup(tmp_path):
    resources = []

    def make(*, behaviors=None, approval=False):
        cfg = config()
        engine = OpportunityEngine(cfg)
        history, _ = warm_engine(engine)
        row = shock(history)
        candidate = engine.update(row)["candidate"]
        clock = [row.observed_at]
        if approval:
            candidate.update(reviewed_at=clock[0].isoformat(), llm_decision={
                "decision": "ENTER", "candidate_id": candidate["candidate_id"],
                "decision_id": "test-approved", "model_version": "mock:unit-test",
                "valid_until": candidate["expires_at"], "synthetic": True,
            })
        broker = PollBroker(row, behaviors)
        executor = PairExecutor(cfg, broker, tmp_path / f"journal{len(resources)}.jsonl",
                                lock_path=tmp_path / f"lock{len(resources)}", now=lambda: clock[0],
                                approval_is_final=approval)
        resources.append(executor)
        return executor, broker, candidate, clock, row

    yield make
    for executor in resources:
        executor.close()


@pytest.mark.parametrize("query", ["orders", "positions"])
def test_one_rate_limit_keeps_open_position_and_recovers_without_another_entry(setup, query):
    ex, broker, candidate, clock, row = setup()
    ex.enter(candidate)
    ex.step(row)
    broker.failures[query] = [RateLimited()]
    state = ex.step(row)
    assert state["phase"] == "OPEN" and state["position_active"]
    assert state["account_poll_degraded"] and not state["recovery_required"]
    assert state["account_poll_delay_seconds"] == 2
    calls = deepcopy(broker.calls)
    clock[0] += timedelta(seconds=1)
    ex.step(row)
    assert broker.calls == calls
    clock[0] += timedelta(seconds=1)
    state = ex.step(row)
    assert state["phase"] == "OPEN" and not state["account_poll_degraded"]
    assert state["account_poll_failures_total"] == 1
    assert len(broker.send_calls) == 2


def test_repeated_rate_limits_back_off_and_honor_retry_after(setup):
    ex, broker, candidate, clock, row = setup()
    ex.enter(candidate)
    ex.step(row)
    broker.failures["orders"] = [RateLimited() for _ in range(6)] + [RateLimited(90)]
    for delay in [2, 4, 8, 16, 30, 30, 90]:
        state = ex.step(row)
        assert state["phase"] == "OPEN"
        assert state["account_poll_delay_seconds"] == delay
        clock[0] += timedelta(seconds=delay)
    state = ex.step(row)
    assert state["account_poll_failures"] == 0
    assert state["account_poll_failures_total"] == 7
    assert len(broker.send_calls) == 2


def test_force_exit_waits_for_fresh_account_after_rate_limit(setup):
    ex, broker, candidate, clock, row = setup()
    ex.enter(candidate)
    ex.step(row)
    broker.failures["positions"] = [RateLimited()]
    ex.step(row)
    state = ex.force_exit("user_exit")
    assert state["phase"] == "OPEN" and state["pending_exit_reason"] == "user_exit"
    assert len(broker.send_calls) == 2
    clock[0] += timedelta(seconds=2)
    state = ex.step(row)
    assert state["phase"] == "EXITING"
    assert len(broker.send_calls) == 4
    ex.step(row)
    assert ex.phase == "CLOSED" and ex.flat_verified


def test_stop_signal_is_latched_without_account_requests_during_backoff(setup):
    ex, broker, candidate, clock, row = setup()
    ex.enter(candidate)
    ex.step(row)
    broker.failures["orders"] = [RateLimited(20)]
    ex.step(row)
    counts = deepcopy(broker.calls)
    clock[0] += timedelta(seconds=1)
    ex._exit_signal = lambda at: "spread_stop"
    state = ex.observe_market(row)
    assert state["pending_exit_reason"] == "spread_stop"
    assert broker.calls == counts and len(broker.send_calls) == 2
    ex._exit_signal = lambda at: None  # 가격이 되돌아와도 이미 발생한 청산 요청은 유지한다.
    clock[0] += timedelta(seconds=19)
    assert ex.step(row)["phase"] == "EXITING"
    assert ex.exit_reason == "spread_stop" and len(broker.send_calls) == 4


@pytest.mark.parametrize("phase", ["ENTERING", "CANCELLING", "EXITING"])
def test_rate_limit_preserves_each_unsettled_phase(setup, phase):
    behaviors = ["partial", "pending"] if phase == "CANCELLING" else None
    ex, broker, candidate, clock, row = setup(behaviors=behaviors)
    ex.enter(candidate)
    if phase == "EXITING":
        ex.step(row)
        ex.force_exit("test_exit")
    elif phase == "CANCELLING":
        broker.failures["orders"] = [RateLimited()]
        ex.force_exit("test_exit")
        assert ex.phase == phase
        return
    broker.failures["orders"] = [RateLimited()]
    state = ex.step(row)
    assert state["phase"] == phase and state["account_poll_degraded"]
    assert not state["recovery_required"]


def test_unclassified_account_error_and_actual_mismatch_still_require_recovery(setup):
    ex, broker, candidate, clock, row = setup()
    ex.enter(candidate)
    ex.step(row)
    broker.failures["orders"] = [TimeoutError()]
    assert ex.step(row)["phase"] == "RECOVERY_REQUIRED"
    assert len(broker.send_calls) == 2


def test_second_leg_read_only_rate_limit_never_repeats_first_entry(setup):
    ex, broker, candidate, clock, row = setup()
    calls = []

    def orderable(*args):
        calls.append(args)
        if len(calls) == 4:  # 사전 두 레그, 첫 레그, 두 번째 레그의 실제 송신 전 조회
            raise RateLimited()
        return 100

    broker.orderable = orderable
    state = ex.enter(candidate)
    assert state["phase"] == "CANCELLING" and state["account_poll_degraded"]
    assert len(broker.send_calls) == 1
    ex.step(row)
    assert len(broker.send_calls) == 1
    clock[0] += timedelta(seconds=2)
    ex.step(row)
    assert ex.phase == "EXITING" and len(broker.send_calls) == 2
    assert broker.send_calls[1][0] == broker.send_calls[0][0]
    assert broker.send_calls[1][1] != broker.send_calls[0][1]
    ex.step(row)
    assert ex.phase == "CLOSED" and ex.flat_verified


def test_restore_open_has_no_network_or_new_entry_and_keeps_original_holding_start(setup):
    original, broker, candidate, clock, row = setup(approval=True)
    original.enter(candidate)
    original.step(row)
    prior = original.summary()
    opened = original.opened_at
    original.close()
    resumed, fresh, other, resumed_clock, resumed_row = setup(approval=True)
    fresh.rows = deepcopy(broker.rows)
    resumed_clock[0] = clock[0] + timedelta(minutes=15)
    assert fresh.calls == {"orders": 0, "positions": 0}
    state = resumed.restore_open(candidate, prior, opened_at=opened)
    assert state["phase"] == "OPEN" and state["orders_sent"] == 2
    assert resumed.opened_at == opened and resumed.latest is None
    assert state["resume_verified"] is False
    assert fresh.calls == {"orders": 0, "positions": 0} and fresh.send_calls == []
    resumed.step()
    assert resumed.phase == "OPEN" and all(o["observed"] for o in resumed.orders.values())
    assert resumed.summary()["resume_verified"] is True
    assert fresh.send_calls == []
    assert resumed.enter(candidate)["reason"] == "execution_already_active"


def test_worker_observes_market_during_backoff_without_extra_account_calls(setup, monkeypatch):
    ex, broker, candidate, clock, row = setup()
    ex.enter(candidate)
    ex.step(row)
    broker.failures["orders"] = [RateLimited(20)]
    ticks = [100.0]
    monkeypatch.setattr(execution_runtime, "time", SimpleNamespace(monotonic=lambda: ticks[0]))
    engine = SimpleNamespace(position_active=True)
    coordinator = TradeCoordinator(ex.config, engine, ex, clock=lambda: clock[0], simulation=True)
    coordinator.update_snapshot(row)
    coordinator.start()

    def wait_for(predicate):
        deadline = time.monotonic() + 2
        while not predicate() and time.monotonic() < deadline:
            time.sleep(0.001)
        assert predicate()

    try:
        wait_for(lambda: coordinator.summary().get("account_poll_degraded"))
        counts = deepcopy(broker.calls)
        ex._exit_signal = lambda at: "spread_stop"
        clock[0] += timedelta(seconds=1)
        ticks[0] += 1
        coordinator.update_snapshot(replace(row, observed_at=clock[0]))
        wait_for(lambda: coordinator.summary().get("pending_exit_reason") == "spread_stop")
        assert broker.calls == counts and len(broker.send_calls) == 2
        clock[0] += timedelta(seconds=19)
        ticks[0] += 19
        coordinator._wake.set()
        wait_for(lambda: len(broker.send_calls) == 4)
        clock[0] += timedelta(seconds=2)
        ticks[0] += 2
        coordinator._wake.set()
        wait_for(lambda: coordinator.summary().get("worker_finished"))
        assert coordinator.summary()["phase"] == "CLOSED"
    finally:
        coordinator.request_stop()
        assert coordinator.join(3)


@pytest.mark.parametrize("problem", ["closed_manually", "partial_order", "exit_order", "missing_order"])
def test_restore_open_never_reenters_or_closes_a_different_account_state(setup, problem):
    old, broker, candidate, clock, row = setup(approval=True)
    old.enter(candidate)
    old.step(row)
    prior = old.summary()
    opened = old.opened_at
    old.close()
    resumed, fresh, _, _, _ = setup(approval=True)
    fresh.rows = deepcopy(broker.rows)
    if problem in {"partial_order", "exit_order"}:
        prior["orders"][0]["filled"] -= problem == "partial_order"
        if problem == "exit_order":
            prior["orders"][0]["scope"] = "exit"
        with pytest.raises(ExecutionError):
            resumed.restore_open(candidate, prior, opened_at=opened)
    else:
        if problem == "closed_manually":
            fresh.position_override = []
        else:
            fresh.rows = fresh.rows[:1]
        resumed.restore_open(candidate, prior, opened_at=opened)
        resumed.step()
        assert resumed.phase == "RECOVERY_REQUIRED"
    assert fresh.send_calls == []
