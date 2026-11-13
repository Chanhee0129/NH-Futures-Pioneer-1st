"""실제 네트워크 없이 주문 작업자와 시세 수신의 경계·중단 처리를 검사한다."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta
import json
from pathlib import Path
import sys
import threading
import time
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from opportunity.execution_runtime import TradeCoordinator
from opportunity.io import RunRecorder
from opportunity.models import KST
from tests.helpers import config, snapshot


class Clock:
    def __init__(self, now):
        self.value = now

    def __call__(self):
        return self.value


class MainThreadEngine:
    def __init__(self, row):
        self.owner = threading.get_ident()
        self.latest = row
        self.last_seen = row.observed_at
        self.position_active = False
        self.checks = 0

    def _trade_evaluation(self, candidate, row, now):
        assert threading.get_ident() == self.owner
        self.checks += 1
        return {"ready": True, "checked_at": now.isoformat()}

    def set_position_active(self, active, now):
        assert threading.get_ident() == self.owner
        self.position_active = active
        self.last_seen = now


class Recorder:
    def __init__(self):
        self.owner = threading.get_ident()
        self.events = []

    def emit(self, name, event):
        assert threading.get_ident() == self.owner
        self.events.append((name, event))


class FakeExecutor:
    mode = "DEMO"

    def __init__(self, *, block_enter=False, block_start=False, fail_enter=False,
                 close_on_step=False):
        self.emit = None
        self.started = threading.Event()
        self.entered = threading.Event()
        self.allow_enter = threading.Event()
        self.allow_start = threading.Event()
        if not block_enter:
            self.allow_enter.set()
        if not block_start:
            self.allow_start.set()
        self.fail_enter = fail_enter
        self.close_on_step = close_on_step
        self.closed = False
        self.active = False
        self.orders_sent = 0
        self.calls = []
        self.candidate = None
        self.worker_ids = set()
        self.polled = threading.Event()

    def _call(self, name):
        self.worker_ids.add(threading.get_ident())
        self.calls.append(name)

    def enter(self, candidate, now=None):
        self._call("enter")
        self.entered.set()
        self.allow_enter.wait(5)
        if self.fail_enter:
            raise TimeoutError("this must not be retried")
        self.candidate = deepcopy(candidate)
        if self.entry_guard():
            self.active = True
            self.orders_sent += 2
            self.emit({"status": "pair_opened"})
        else:
            self.emit({"status": "entry_aborted"})

    def step(self, snapshot=None, now=None):
        self._call("step")
        self.polled.set()
        if self.close_on_step:
            self.active = False

    def force_exit(self, reason, now=None):
        self._call("force_exit")
        self.active = False
        self.emit({"status": "pair_closed", "reason": reason})

    def summary(self):
        self.started.set()
        self.allow_start.wait(5)
        return {"state": "OPEN" if self.active else "CLOSED", "position_active": self.active,
                "orders_sent": self.orders_sent, "recovery_required": False,
                "flat_verified": not self.active}

    def close(self):
        self._call("close")
        self.closed = True


class CoordinatorTests(unittest.TestCase):
    def setUp(self):
        self.row = replace(snapshot(35, 1000, 100), data_kind="live_market")
        self.clock = Clock(self.row.observed_at)
        self.engine = MainThreadEngine(self.row)
        self.recorder = Recorder()
        self.cfg = config()
        self.candidate = {
            "candidate_id": "one-candidate", "created_at": self.clock().isoformat(),
            "expires_at": (self.clock()+timedelta(seconds=30)).isoformat(),
            "legs": [{"symbol": self.cfg.stock.symbol}, {"symbol": self.cfg.index.symbol}],
            "snapshot": self.row.to_dict(),
        }
        self.runtimes = []

    def tearDown(self):
        for coordinator, executor in self.runtimes:
            executor.allow_start.set()
            executor.allow_enter.set()
            coordinator.request_stop()
            coordinator.join(3)
            coordinator.drain()

    def runtime(self, *, approval_required=False, simulation=False, **kwargs):
        executor = FakeExecutor(**kwargs)
        executor.broker = SimpleNamespace(simulation=simulation)
        coordinator = TradeCoordinator(self.cfg, self.engine, executor, self.recorder, clock=self.clock,
                                       approval_required=approval_required, simulation=simulation)
        self.runtimes.append((coordinator, executor))
        coordinator.start()
        self.assertTrue(executor.started.wait(1))
        return coordinator, executor

    def capture(self, coordinator, candidate=None):
        return coordinator.capture({"type": "engine", "result": {
            "status": "candidate", "candidate": candidate or self.candidate}})

    def approved(self, **decision_changes):
        candidate = deepcopy(self.candidate)
        candidate["reviewed_at"] = self.clock().isoformat()
        candidate["llm_decision"] = {
            "candidate_id": candidate["candidate_id"], "decision_id": "decision-1",
            "decision": "ENTER", "model_version": "test:configured-model",
            "valid_until": (self.clock() + timedelta(seconds=20)).isoformat(),
            **decision_changes,
        }
        return candidate

    def test_account_wait_does_not_block_feed_or_write_recorder_off_thread(self):
        coordinator, executor = self.runtime(block_enter=True)
        self.assertTrue(self.capture(coordinator))
        self.assertTrue(executor.entered.wait(1))
        self.assertTrue(self.engine.position_active)
        for _ in range(100):
            coordinator.capture({"type": "snapshot", "snapshot": self.row.to_dict()})
        self.assertEqual(self.recorder.events, [])
        coordinator.drain()
        self.assertTrue(self.recorder.events)
        self.assertFalse(self.capture(coordinator))
        coordinator.request_stop()
        executor.allow_enter.set()
        self.assertTrue(coordinator.join(2))
        coordinator.drain()
        self.assertEqual(executor.orders_sent, 0)
        self.assertEqual(executor.calls.count("enter"), 1)
        self.assertEqual(len(executor.worker_ids), 1)
        self.assertNotIn(threading.get_ident(), executor.worker_ids)
        self.assertFalse(self.engine.position_active)

    def test_broker_events_are_queued_off_thread_and_written_by_main_thread(self):
        root = Path(__file__).resolve().parents[1] / "results"
        root.mkdir(exist_ok=True)
        temporary = TemporaryDirectory(prefix="broker_event_queue_", dir=root)
        self.addCleanup(temporary.cleanup)
        recorder = RunRecorder(Path(temporary.name) / "run", root, "queue_test", self.cfg.to_dict())
        self.addCleanup(recorder.finish)
        owner = threading.get_ident()
        original_emit = recorder.emit
        recorded_threads = []
        def main_thread_emit(name, event):
            self.assertEqual(threading.get_ident(), owner)
            recorded_threads.append(threading.get_ident())
            original_emit(name, event)
        recorder.emit = main_thread_emit
        original_callbacks = []
        response = {"status": "broker_response", "api": "open-interest", "http_status": 401,
                    "codes": {"errorCode": "EGW023"}}
        class EmittingExecutor(FakeExecutor):
            def __init__(self):
                super().__init__()
                self.entry_returned = threading.Event()
            def enter(self, candidate, now=None):
                self.broker.emit(response)
                super().enter(candidate, now)
                self.entry_returned.set()
        executor = EmittingExecutor()
        executor.broker = SimpleNamespace(
            simulation=False, emit=lambda event: original_callbacks.append(event))
        coordinator = TradeCoordinator(self.cfg, self.engine, executor, recorder, clock=self.clock)
        self.runtimes.append((coordinator, executor))
        coordinator.start()
        self.assertTrue(executor.started.wait(1))
        self.assertTrue(self.capture(coordinator))
        self.assertTrue(executor.entry_returned.wait(1))

        self.assertEqual(original_callbacks, [])
        self.assertEqual(recorded_threads, [])
        event_file = recorder.directory / "events.jsonl"
        self.assertEqual(event_file.read_text(encoding="utf-8"), "")
        events = coordinator.drain()
        self.assertIn(response, events)
        saved = [json.loads(line) for line in event_file.read_text(encoding="utf-8").splitlines()]
        self.assertIn(response, saved)
        self.assertTrue(recorded_threads)
        self.assertEqual(set(recorded_threads), {owner})

        # 큐 연결은 기존 단일 진입과 정상 종료 동작을 바꾸지 않는다.
        self.assertEqual(executor.calls.count("enter"), 1)
        self.assertEqual(executor.orders_sent, 2)
        coordinator.request_stop()
        self.assertTrue(coordinator.join(2))
        coordinator.drain()
        self.assertEqual(executor.calls.count("force_exit"), 1)
        self.assertTrue(executor.closed)
        self.assertFalse(self.engine.position_active)

    def test_expired_candidate_is_not_queued_or_position_locked(self):
        coordinator, executor = self.runtime()
        self.clock.value += timedelta(seconds=31)
        self.assertFalse(self.capture(coordinator))
        self.assertFalse(self.engine.position_active)
        self.assertNotIn("enter", executor.calls)
        self.assertEqual(coordinator.drain()[-1]["reason"], "candidate_expired_or_future")

    def test_worker_rechecks_ttl_after_waiting_in_queue(self):
        coordinator, executor = self.runtime(block_start=True)
        self.assertTrue(self.capture(coordinator))
        self.clock.value += timedelta(seconds=31)
        executor.allow_start.set()
        self.assertTrue(coordinator.join(2))
        events = coordinator.drain()
        self.assertNotIn("enter", executor.calls)
        self.assertTrue(any(e.get("reason") == "candidate_expired_or_future" for e in events))
        self.assertFalse(self.engine.position_active)

    def test_feed_disconnect_during_account_wait_prevents_new_orders(self):
        coordinator, executor = self.runtime(block_enter=True)
        self.capture(coordinator)
        self.assertTrue(executor.entered.wait(1))
        coordinator.capture({"type": "stream", "status": "stream_reset", "reason": "disconnected"})
        self.assertFalse(executor.entry_guard())
        self.assertIsNone(executor.snapshot_provider())
        executor.allow_enter.set()
        self.assertTrue(coordinator.join(2))
        coordinator.drain()
        self.assertEqual(executor.orders_sent, 0)
        self.assertEqual(coordinator.summary()["stop_reason"], "disconnected")

    def test_one_pair_and_polling_are_not_driven_by_every_market_tick(self):
        coordinator, executor = self.runtime(close_on_step=True)
        self.capture(coordinator)
        self.assertTrue(executor.entered.wait(1))
        for _ in range(200):
            coordinator.update_snapshot(self.row)
        self.assertEqual(executor.calls.count("step"), 0)
        self.assertFalse(self.capture(coordinator))
        self.assertTrue(executor.polled.wait(3))
        self.assertTrue(coordinator.join(1))
        coordinator.drain()
        self.assertEqual(executor.calls.count("step"), 1)
        self.assertEqual(coordinator.summary()["candidate_attempts"], 1)
        self.assertFalse(self.capture(coordinator))

    def test_bounded_shutdown_marks_unknown_state_and_never_retries_enter(self):
        coordinator, executor = self.runtime(block_enter=True)
        self.capture(coordinator)
        self.assertTrue(executor.entered.wait(1))
        coordinator.request_stop()
        self.assertFalse(coordinator.join(0.01))
        self.assertTrue(coordinator.summary()["recovery_required"])
        executor.allow_enter.set()
        self.assertTrue(coordinator.join(2))
        coordinator.drain()
        self.assertTrue(self.engine.position_active)  # 시간초과는 자동으로 복구 완료 취급하지 않는다.
        self.assertEqual(executor.calls.count("enter"), 1)

    def test_exception_after_entry_request_is_not_retried_or_reported_flat(self):
        coordinator, executor = self.runtime(fail_enter=True)
        self.capture(coordinator)
        self.assertTrue(coordinator.join(2))
        events = coordinator.drain()
        self.assertEqual(executor.calls.count("enter"), 1)
        self.assertTrue(coordinator.summary()["recovery_required"])
        self.assertTrue(self.engine.position_active)
        self.assertTrue(any(e.get("error_type") == "TimeoutError" for e in events))

    def test_missing_fee_or_fast_account_poll_is_rejected(self):
        no_fee = replace(self.cfg, naver=replace(self.cfg.stock, fee_per_contract=None))
        with self.assertRaisesRegex(ValueError, "수수료"):
            TradeCoordinator(no_fee, self.engine, FakeExecutor())
        with self.assertRaisesRegex(ValueError, "2초"):
            TradeCoordinator(self.cfg, self.engine, FakeExecutor(), poll_interval=0.1)

    def test_candidate_is_detached_from_callers_mutable_event(self):
        coordinator, executor = self.runtime(block_start=True)
        self.capture(coordinator)
        self.candidate["candidate_id"] = "mutated-after-enqueue"
        executor.allow_start.set()
        self.assertTrue(executor.entered.wait(1))
        coordinator.request_stop()
        self.assertTrue(coordinator.join(2))
        self.assertEqual(executor.candidate["candidate_id"], "one-candidate")

    def test_approval_mode_blocks_raw_candidate_without_consuming_attempt(self):
        coordinator, executor = self.runtime(approval_required=True)
        self.assertFalse(self.capture(coordinator))
        self.assertEqual(coordinator.summary()["candidate_attempts"], 0)
        self.assertFalse(self.engine.position_active)
        self.assertNotIn("enter", executor.calls)
        self.assertEqual(coordinator.drain()[-1]["reason"], "llm_approval_required")

    def test_reviewed_entry_keeps_quant_checks_and_truncates_approval_deadline(self):
        coordinator, executor = self.runtime(approval_required=True)
        candidate = self.approved()
        self.assertTrue(coordinator.submit_reviewed(candidate))
        self.assertTrue(executor.entered.wait(1))
        coordinator.request_stop()
        self.assertTrue(coordinator.join(2))
        self.assertEqual(self.engine.checks, 1)
        self.assertEqual(executor.candidate["expires_at"], candidate["llm_decision"]["valid_until"])
        self.assertEqual(executor.candidate["decision_source"], "llm_approved")
        self.assertTrue(coordinator.summary()["approval_consumed"])
        self.assertTrue(coordinator.summary()["approval_required"])
        self.assertTrue(coordinator.summary()["llm_used"])
        self.assertEqual(coordinator.summary()["llm_use_basis"], "configured_review_approval")
        self.assertEqual(coordinator.summary()["model_calls_by_coordinator"], 0)

    def test_reject_wait_missing_id_model_and_candidate_mismatch_are_blocked(self):
        coordinator, executor = self.runtime(approval_required=True)
        cases = [
            ({"decision": "REJECT"}, "llm_approval_not_enter"),
            ({"decision": "WAIT"}, "llm_approval_not_enter"),
            ({"decision_id": " "}, "llm_approval_id_missing"),
            ({"model_version": " "}, "llm_approval_model_missing"),
            ({"candidate_id": "different"}, "llm_approval_candidate_mismatch"),
        ]
        for change, reason in cases:
            with self.subTest(change=change):
                self.assertFalse(coordinator.submit_reviewed(self.approved(**change)))
                self.assertEqual(coordinator.drain()[-1]["reason"], reason)
        self.assertFalse(coordinator.submit_reviewed(self.candidate))
        self.assertEqual(coordinator.drain()[-1]["reason"], "invalid_llm_approval")
        self.assertFalse(self.engine.position_active)
        self.assertNotIn("enter", executor.calls)

    def test_expired_future_and_missing_approval_dates_are_blocked(self):
        coordinator, executor = self.runtime(approval_required=True)
        expired = self.approved(valid_until=(self.clock() - timedelta(seconds=1)).isoformat())
        self.assertFalse(coordinator.submit_reviewed(expired))
        self.assertEqual(coordinator.drain()[-1]["reason"], "llm_approval_expired_or_future")
        future = self.approved()
        future["reviewed_at"] = (self.clock()+timedelta(seconds=1)).isoformat()
        self.assertFalse(coordinator.submit_reviewed(future))
        self.assertEqual(coordinator.drain()[-1]["reason"], "llm_approval_review_time_invalid")
        missing = self.approved()
        del missing["llm_decision"]["valid_until"]
        self.assertFalse(coordinator.submit_reviewed(missing))
        self.assertEqual(coordinator.drain()[-1]["reason"], "invalid_llm_approval")
        self.assertNotIn("enter", executor.calls)

    def test_duplicate_decision_and_candidate_are_never_queued_twice(self):
        coordinator, executor = self.runtime(approval_required=True, block_start=True)
        first = self.approved()
        self.assertTrue(coordinator.submit_reviewed(first))
        self.assertFalse(coordinator.submit_reviewed(first))
        self.assertEqual(coordinator.drain()[-1]["reason"], "llm_approval_already_consumed")
        second = self.approved(decision_id="another-decision")
        self.assertFalse(coordinator.submit_reviewed(second))
        self.assertEqual(coordinator.drain()[-1]["reason"], "llm_approval_already_consumed")
        self.assertEqual(coordinator.summary()["candidate_attempts"], 1)

    def test_worker_checks_shorter_model_deadline_after_queue_delay(self):
        coordinator, executor = self.runtime(approval_required=True, block_start=True)
        candidate = self.approved(valid_until=(self.clock()+timedelta(seconds=2)).isoformat())
        self.assertTrue(coordinator.submit_reviewed(candidate))
        self.clock.value += timedelta(seconds=3)
        executor.allow_start.set()
        self.assertTrue(coordinator.join(2))
        self.assertNotIn("enter", executor.calls)
        self.assertTrue(any(event.get("reason") == "candidate_expired_or_future" for event in coordinator.drain()))

    def test_synthetic_approval_cannot_reach_real_demo_executor(self):
        coordinator, executor = self.runtime(approval_required=True)
        self.assertFalse(coordinator.submit_reviewed(self.approved(synthetic=True)))
        self.assertEqual(coordinator.drain()[-1]["reason"], "synthetic_approval_forbidden")
        self.assertEqual(coordinator.summary()["candidate_attempts"], 0)
        self.assertNotIn("enter", executor.calls)

    def test_simulation_explicitly_allows_synthetic_approval_and_market(self):
        self.row = replace(self.row, data_kind="synthetic")
        self.engine.latest = self.row
        coordinator, executor = self.runtime(approval_required=True, simulation=True)
        self.assertTrue(coordinator.submit_reviewed(self.approved(synthetic=True, model_version="test:mock")))
        self.assertTrue(executor.entered.wait(1))
        coordinator.request_stop()
        self.assertTrue(coordinator.join(2))
        result = coordinator.summary()
        self.assertEqual(result["execution_mode"], "simulated_broker")
        self.assertTrue(result["synthetic_approval_used"])
        self.assertTrue(result["approval_consumed"])
        self.assertFalse(result["llm_used"])
        self.assertEqual(result["llm_use_basis"], "synthetic_approval")
        self.assertTrue(all(not event.get("llm_used", False) for event in coordinator.drain()))
        self.assertEqual(result["model_calls_by_coordinator"], 0)

    def test_simulation_mode_requires_simulated_broker(self):
        executor = FakeExecutor()
        executor.broker = SimpleNamespace(simulation=False)
        with self.assertRaisesRegex(ValueError, "가상 브로커"):
            TradeCoordinator(self.cfg, self.engine, executor, simulation=True)

    def test_quant_mode_does_not_silently_accept_approval_api(self):
        coordinator, executor = self.runtime()
        self.assertFalse(coordinator.submit_reviewed(self.approved()))
        self.assertEqual(coordinator.drain()[-1]["reason"], "approval_mode_disabled")
        self.assertFalse(coordinator.summary()["approval_required"])

    def test_llm_enter_does_not_bypass_quant_cost_revalidation(self):
        coordinator, executor = self.runtime(approval_required=True)
        self.engine._trade_evaluation = lambda *_: {"ready": False, "reason": "cost_exceeds_opportunity"}
        self.assertFalse(coordinator.submit_reviewed(self.approved()))
        self.assertEqual(coordinator.drain()[-1]["reason"], "cost_exceeds_opportunity")
        self.assertNotIn("enter", executor.calls)


if __name__ == "__main__":
    unittest.main()
