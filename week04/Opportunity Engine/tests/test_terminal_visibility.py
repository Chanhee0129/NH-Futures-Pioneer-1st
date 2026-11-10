"""실제 접속 없이 거래 실패·진행 상태의 화면 누락과 비밀값 노출을 검사한다."""
from contextlib import ExitStack, redirect_stderr
from datetime import datetime
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import sys
import unittest

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

from opportunity.decision_providers import MockDecisionProvider
from opportunity.engine import OpportunityEngine
from opportunity.execution_rehearsal import RehearsalBroker
from opportunity.io import RunRecorder
from opportunity.models import KST
from opportunity.pipeline_commands import PipelineSession
from opportunity.synthetic import demo_config, demo_snapshots
from opportunity.terminal_events import print_terminal_event, terminal_event


PRIVATE = "FAKE_PRIVATE_TERMINAL_TOKEN_NEVER_REAL"
NOW = datetime(2026, 11, 9, 10, 0, tzinfo=KST)


class TerminalVisibilityTests(unittest.TestCase):
    def setUp(self):
        root = BASE / "results"
        root.mkdir(exist_ok=True)
        temporary = TemporaryDirectory(prefix="terminal_visibility_", dir=root)
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("외부 연결 금지")))
        stack.enter_context(patch("socket.create_connection", side_effect=AssertionError("외부 연결 금지")))
        stack.enter_context(patch("subprocess.Popen", side_effect=AssertionError("외부 모델 실행 금지")))

    def recorder(self):
        recorder = RunRecorder(None, self.base, "terminal_test", demo_config().to_dict())
        self.addCleanup(recorder.finish)
        return recorder

    def session(self, *, with_candidate=False):
        config = demo_config()
        engine = OpportunityEngine(config)
        at = NOW
        candidate_event = None
        if with_candidate:
            for row in demo_snapshots():
                result = engine.update(row)
                if result.get("status") == "candidate":
                    at = row.observed_at
                    candidate_event = {"type": "engine", "result": result}
                    break
            self.assertIsNotNone(candidate_event)
        recorder = self.recorder()
        provider = MockDecisionProvider("REJECT", clock=lambda: at)
        session = PipelineSession(config, engine, RehearsalBroker(), provider, recorder,
                                  base=self.base, mode="rehearsal", clock=lambda: at)
        self.addCleanup(session.close)
        return session, recorder, candidate_event

    def test_executor_event_field_displays_state_changes_and_entry_failure(self):
        for phase in ("ENTERING", "OPEN", "CANCELLING", "EXITING", "CLOSED", "RECOVERY_REQUIRED"):
            with self.subTest(phase=phase):
                output = terminal_event({"event": "state_changed", "phase": phase,
                                         "reason": "entry_requested", "at": NOW.isoformat()})
                self.assertIsInstance(output, dict)
                self.assertEqual(output["status"], "state_changed")
                self.assertEqual(output["phase"], phase)
                self.assertTrue(output.get("message"))
        blocked = terminal_event({"event": "entry_blocked", "phase": "IDLE",
                                  "reason": "account_precheck_failed"})
        self.assertEqual(blocked["status"], "entry_blocked")
        self.assertEqual(blocked["reason"], "account_precheck_failed")
        self.assertIn("진입", blocked["message"])

    def test_broker_authentication_failure_keeps_only_safe_diagnostics(self):
        output = terminal_event({"status": "broker_response", "api": "open-interest",
                                 "http_status": 401, "codes": {"errorCode": "EGW023"},
                                 "request_succeeded": False, "orders_sent": 0,
                                 "errorMessage": PRIVATE, "access_token": PRIVATE})
        self.assertEqual(output["http_status"], 401)
        self.assertEqual(output["api"], "open-interest")
        self.assertEqual(output["codes"], {"errorCode": "EGW023"})
        self.assertNotIn(PRIVATE, json.dumps(output))

    def test_timeout_and_http200_business_failure_remain_visible(self):
        timeout = terminal_event({"status": "broker_request_failed", "api": "order-history",
                                  "reason": "timeout", "transport_reason": "timeout"})
        self.assertIsInstance(timeout, dict)
        self.assertEqual(timeout["transport_reason"], "timeout")
        rejected = terminal_event({"status": "broker_response", "api": "order",
                                   "http_status": 200, "codes": {"errorCode": "ETR999"},
                                   "request_succeeded": False})
        self.assertIsInstance(rejected, dict)
        self.assertEqual(rejected["http_status"], 200)
        self.assertEqual(rejected["codes"], {"errorCode": "ETR999"})

    def test_normal_broker_responses_and_expected_approval_wait_are_quiet(self):
        for event in ({"status": "broker_response", "api": "open-interest", "http_status": 200,
                       "request_succeeded": True, "codes": {}},
                      {"status": "execution_candidate_blocked", "reason": "llm_approval_required"},
                      {"status": "snapshot", "message": PRIVATE},
                      {"status": "unknown_status", "message": PRIVATE}):
            with self.subTest(status=event["status"]):
                self.assertIsNone(terminal_event(event))

    def test_quant_candidate_is_not_displayed_as_model_approved(self):
        result = terminal_event({"status": "execution_candidate_queued",
                                 "reason": "quant_candidate_revalidated"})
        self.assertIn("규칙 후보", result["message"])
        self.assertNotIn("승인", result["message"])

    def test_approval_quote_expiry_and_order_outcomes_are_visible(self):
        events = [
            {"status": "execution_candidate_blocked", "reason": "stale_execution_quote"},
            {"status": "decision_requested", "reason": "candidate_submitted"},
            {"status": "decision_response_blocked", "reason": "decision_provider_failed"},
            {"status": "decision_ignored", "reason": "candidate_expired"},
            {"status": "expired", "reason": "candidate_expired"},
            {"event": "order_intent", "phase": "ENTERING"},
            {"event": "order_acknowledged", "phase": "ENTERING"},
            {"event": "order_rejected", "phase": "ENTERING"},
            {"event": "order_not_sent", "phase": "ENTERING"},
        ]
        for event in events:
            with self.subTest(event=event):
                self.assertIsInstance(terminal_event(event), dict)

    def test_untrusted_text_fields_are_never_echoed(self):
        event = {"event": "entry_blocked", "phase": "IDLE", "reason": PRIVATE,
                 "message": PRIVATE, "error": PRIVATE, "error_type": PRIVATE,
                 "candidate_id": PRIVATE, "symbol": PRIVATE, "account_no": PRIVATE,
                 "api": PRIVATE, "codes": {"errorCode": PRIVATE},
                 "http_status": True, "orders_sent": -1, "cancels_sent": PRIVATE}
        output = terminal_event(event)
        self.assertIsInstance(output, dict)
        self.assertNotIn(PRIVATE, json.dumps(output))
        self.assertEqual(output.get("reason"), "details_in_log")
        for key in ("candidate_id", "symbol", "account_no", "error", "error_type", "http_status"):
            self.assertNotIn(key, output)

    def test_printer_outputs_one_safe_json_line_to_stderr(self):
        buffer = StringIO()
        with redirect_stderr(buffer):
            print_terminal_event({"event": "entry_blocked", "phase": "IDLE",
                                  "reason": "account_precheck_failed", "errorMessage": PRIVATE})
        lines = buffer.getvalue().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertEqual(json.loads(lines[0])["status"], "entry_blocked")
        self.assertNotIn(PRIVATE, lines[0])

    def test_recorder_sink_runs_after_file_flush_and_only_for_events(self):
        recorder = self.recorder()
        recorded = []
        def sink(event):
            saved = (recorder.directory / "events.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(json.loads(saved[-1]), event)
            recorded.append(event)
        recorder.event_sink = sink
        event = {"status": "decision_requested", "reason": "candidate_submitted"}
        recorder.emit("events", event)
        recorder.emit("observations", {"data_kind": "synthetic"})
        self.assertEqual(recorded, [event])

    def test_console_failure_cannot_erase_or_abort_saved_event(self):
        recorder = self.recorder()
        def failed_sink(event):
            raise OSError("테스트용 화면 출력 실패")
        recorder.event_sink = failed_sink
        event = {"event": "entry_blocked", "reason": "account_precheck_failed"}
        recorder.emit("events", event)
        saved = (recorder.directory / "events.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(json.loads(saved[0]), event)
        self.assertEqual(recorder.counts["events"], 1)

    def test_decision_capture_is_visible_before_polling(self):
        session, recorder, event = self.session(with_candidate=True)
        output = StringIO()
        with redirect_stderr(output):
            session.capture(event)
        statuses = [json.loads(line)["status"] for line in output.getvalue().splitlines()]
        self.assertEqual(statuses.count("decision_requested"), 1)
        self.assertNotIn("execution_candidate_blocked", statuses)
        self.assertIn("decision_requested", (recorder.directory / "events.jsonl").read_text(encoding="utf-8"))

    def test_poll_does_not_repeat_an_event_already_printed_when_recorded(self):
        session, recorder, _ = self.session()
        event = {"status": "rejected", "reason": "model_rejected"}
        output = StringIO()
        with redirect_stderr(output):
            recorder.emit("events", event)
            with patch.object(session.decisions, "poll", return_value=[event]):
                session.poll()
        statuses = [json.loads(line)["status"] for line in output.getvalue().splitlines()]
        self.assertEqual(statuses.count("rejected"), 1)


if __name__ == "__main__":
    unittest.main()
