"""가상 계좌로 청산 이후 재진입과 중단 경계를 확인한다."""
from contextlib import ExitStack
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
import sys
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

from opportunity import execution_runtime
from opportunity.decision_providers import MockDecisionProvider
from opportunity.engine import OpportunityEngine
from opportunity.execution_rehearsal import RehearsalBroker
from opportunity.pipeline_commands import PipelineSession
from tests.helpers import config, shock, snapshot, warm_engine


class MemoryRecorder:
    def __init__(self, directory):
        self.directory, self.rows = directory, []

    def emit(self, name, value):
        self.rows.append((name, deepcopy(value)))


class ReentryRun:
    def __init__(self, directory, *, llm_enabled=True):
        self.cfg = config()
        self.engine = OpportunityEngine(self.cfg)
        self.history, _ = warm_engine(self.engine)
        self.row = shock(self.history)
        self.now = self.row.observed_at
        self.ticks = 0.0
        self.broker = RehearsalBroker()
        self.provider = MockDecisionProvider(clock=lambda: self.now) if llm_enabled else None
        self.recorder = MemoryRecorder(directory)
        self.session = PipelineSession(
            self.cfg, self.engine, self.broker, self.provider, self.recorder,
            base=directory, mode="rehearsal", clock=lambda: self.now,
        )

    def start(self):
        self.session.start()

    def pump(self, predicate, *, drain=True):
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if drain:
                self.session.poll()
            if predicate():
                return
            time.sleep(0.001)
        raise AssertionError(self.session.summary())

    def feed(self, row):
        self.row, self.now = row, row.observed_at
        self.session.capture({"type": "snapshot", "snapshot": row.to_dict()})
        event = self.engine.update(row)
        self.session.capture({"type": "engine", "result": event})
        self.session.poll()
        return event

    def advance(self, expected, *, drain=True):
        self.ticks += 2.1
        self.session.execution._wake.set()
        self.pump(lambda: self.session.execution.summary().get("phase") == expected,
                  drain=drain)

    def z_row(self, minute, z):
        model = self.engine.model
        stats = self.engine._stats(model["beta"])
        index = self.row.index.close
        spread = stats["mean"] + z * stats["std"]
        stock = model["reference_naver"] * (
            1 + spread + model["beta"] * (index / model["reference_index"] - 1)
        )
        return snapshot(minute, stock, index)

    def target_row(self, minute):
        candidate = self.session.executor.candidate
        stock_leg, index_leg = candidate["legs"]
        index = self.row.index.close
        target = candidate["frozen_spread"]["target_cash_spread"]
        stock = (target + index_leg["quantity"] * self.cfg.index.multiplier * index) / (
            stock_leg["quantity"] * self.cfg.stock.multiplier
        )
        stock += -1 if candidate["direction"] == "SHORT_SPREAD" else 1
        return snapshot(minute, stock, index)

    def open_first(self):
        event = self.feed(self.row)
        assert event["status"] == "candidate", event
        self.pump(lambda: self.session.execution.summary().get("phase") == "ENTERING")
        self.advance("OPEN")
        return event["candidate"]["candidate_id"]

    def close_pair(self, minute, *, drain=True):
        expected = self.session.execution.summary()["completed_pairs"] + 1
        self.feed(self.target_row(minute))
        self.advance("EXITING")
        # 청산 확인은 분봉 완성보다 늦을 수 있다. 다음 봉은 쿨다운 안에 든다.
        self.now += timedelta(seconds=10)
        self.advance("CLOSED", drain=drain)
        self.pump(lambda: self.session.execution.summary()["completed_pairs"] == expected and
                  (not drain or not self.engine.position_active), drain=drain)


def _reentry_run(tmp_path, *, llm_enabled=True):
    with ExitStack() as stack:
        stack.enter_context(patch("urllib.request.OpenerDirector.open",
                                  side_effect=AssertionError("외부 연결 금지")))
        stack.enter_context(patch("socket.create_connection",
                                  side_effect=AssertionError("외부 연결 금지")))
        run = ReentryRun(tmp_path, llm_enabled=llm_enabled)
        stack.enter_context(patch.object(
            execution_runtime, "time", SimpleNamespace(monotonic=lambda: run.ticks)
        ))
        run.start()
        try:
            yield run
        finally:
            run.session.close()


@pytest.fixture
def reentry(tmp_path):
    yield from _reentry_run(tmp_path)


@pytest.fixture
def quant_reentry(tmp_path):
    yield from _reentry_run(tmp_path, llm_enabled=False)


def test_quant_only_reenters_after_verified_close_cooldown_and_rearm(quant_reentry):
    run = quant_reentry
    first_id = run.open_first()
    run.close_pair(36)
    assert run.session.execution.summary()["completed_pairs"] == 1
    assert not run.session.execution.summary()["worker_finished"]
    assert not run.engine.position_active
    assert not run.engine.armed
    assert run.engine.cooldown_until == run.now + timedelta(seconds=60)
    assert run.session.decisions is None
    assert run.feed(run.z_row(37, 4))["reason"] == "cooldown"
    assert run.feed(run.z_row(38, 4))["reason"] == "excursion_already_reported"
    assert run.feed(run.z_row(39, 0))["status"] == "observing"
    assert run.engine.armed
    second = run.feed(run.z_row(40, 4))
    assert second["status"] == "candidate"
    assert second["candidate"]["candidate_id"] != first_id
    run.pump(lambda: run.session.execution.summary().get("phase") == "ENTERING")
    run.advance("OPEN")
    run.close_pair(41)
    summary = run.session.summary()
    assert summary["execution"]["completed_pairs"] == 2
    assert summary["execution"]["candidate_attempts"] == 2
    assert summary["simulated_orders"] == 8
    assert summary["llm_calls"] == 0
    assert not summary["approval_required"]
    assert not summary["execution"]["approval_consumed"]
    assert not summary["execution"]["synthetic_approval_used"]
    assert not [row for name, row in run.recorder.rows if name in {"llm_decisions", "reviewed_candidates"}]


def test_verified_close_rearms_and_requires_new_signal_and_approval(reentry):
    run = reentry
    first_id = run.open_first()
    run.close_pair(36)
    assert run.session.execution.summary()["completed_pairs"] == 1
    assert not run.session.execution.summary()["worker_finished"]
    assert not run.session.decisions.summary()["decision_stopped"]
    assert not run.engine.position_active
    assert not run.engine.armed
    assert run.engine.cooldown_until == run.now + timedelta(seconds=60)
    old_approval = [row for name, row in run.recorder.rows if name == "reviewed_candidates"][0]
    assert not run.session.execution.submit_reviewed(old_approval, now=run.now)
    assert run.session.execution.drain()[-1]["reason"] == "llm_approval_already_consumed"

    during_cooldown = run.feed(run.z_row(37, 4))
    assert during_cooldown["reason"] == "cooldown"
    still_displaced = run.feed(run.z_row(38, 4))
    assert still_displaced["reason"] == "excursion_already_reported"
    reset = run.feed(run.z_row(39, 0))
    assert reset["status"] == "observing"
    assert run.engine.armed
    second = run.feed(run.z_row(40, 4))
    assert second["status"] == "candidate", second
    assert second["candidate"]["candidate_id"] != first_id
    run.pump(lambda: run.session.execution.summary().get("phase") == "ENTERING")
    assert run.session.decisions.summary()["provider_calls"] == 2
    assert run.session.execution.summary()["candidate_attempts"] == 2
    decisions = [row for name, row in run.recorder.rows if name == "llm_decisions"]
    assert len(decisions) == 2
    assert decisions[0]["decision_id"] != decisions[1]["decision_id"]
    run.advance("OPEN")
    run.close_pair(41)
    assert run.session.execution.summary()["completed_pairs"] == 2
    assert run.broker.orders_sent == 8
    assert run.broker.positions() == []


def test_account_reconciliation_failure_keeps_reentry_disabled(reentry):
    run = reentry
    run.open_first()
    with patch.object(run.broker, "positions", side_effect=RuntimeError("가상 조회 실패")):
        run.advance("RECOVERY_REQUIRED")
    run.pump(lambda: run.session.execution.summary()["worker_finished"])
    state = run.session.execution.summary()
    assert state["recovery_required"]
    assert state["completed_pairs"] == 0
    assert state["candidate_attempts"] == 1
    assert run.engine.position_active
    assert run.session.decisions.summary()["decision_stopped"]


def test_second_entry_precheck_failure_does_not_reuse_previous_flat_state(reentry):
    run = reentry
    first_id = run.open_first()
    run.close_pair(36)
    run.feed(run.z_row(38, 0))
    with patch.object(run.broker, "orderable", return_value=0):
        second = run.feed(run.z_row(39, 4))
        assert second["status"] == "candidate", second
        run.pump(lambda: run.session.execution.summary()["worker_finished"])
    state = run.session.execution.summary()
    assert state["candidate_id"] == first_id
    assert state["reason"] == "insufficient_orderable_quantity"
    assert state["candidate_attempts"] == 2
    assert state["completed_pairs"] == 1
    assert run.session.decisions.summary()["decision_stopped"]
    assert run.broker.orders_sent == 4


def test_stop_between_flat_confirmation_and_main_drain_blocks_reentry(reentry):
    run = reentry
    run.open_first()
    run.close_pair(36, drain=False)
    run.session.stop("테스트 종료")
    run.pump(lambda: run.session.execution.summary()["worker_finished"])
    assert run.session.execution.summary()["stop_requested"]
    assert run.session.execution.summary()["candidate_attempts"] == 1
    reviewed = [row for name, row in run.recorder.rows if name == "reviewed_candidates"][0]
    assert not run.session.execution.submit_reviewed(reviewed, now=run.now)
    assert run.broker.orders_sent == 4
