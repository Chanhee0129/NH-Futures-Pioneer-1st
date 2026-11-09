"""공통 승인 파이프라인과 명령행의 모드 경계를 외부 접속 없이 확인한다."""
from contextlib import ExitStack
from dataclasses import replace
from datetime import datetime
import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
import sys
import unittest


BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

from opportunity import pipeline_commands as pipeline
from opportunity.decision_providers import MockDecisionProvider
from opportunity.models import KST
from opportunity.synthetic import demo_config, demo_snapshots


class PipelineCommandTests(unittest.TestCase):
    def setUp(self):
        root = BASE / "results"
        root.mkdir(exist_ok=True)
        temporary = TemporaryDirectory(prefix="pipeline_commands_", dir=root)
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.http = stack.enter_context(patch("urllib.request.OpenerDirector.open",
                                             side_effect=AssertionError("network forbidden")))
        self.socket = stack.enter_context(patch("socket.create_connection",
                                               side_effect=AssertionError("network forbidden")))
        self.process = stack.enter_context(patch("subprocess.Popen",
                                                side_effect=AssertionError("model process forbidden")))

    def args(self, **changes):
        values = dict(mode="rehearsal", llm_provider="mock", mock_decision="ENTER",
                      config=None, env_file=None, llm_evidence=None, llm_risk_config=None,
                      duration=1800, demo_orders=False, warmup=False,
                      history_reference=None, output=None)
        values.update(changes)
        return SimpleNamespace(**values)

    def live_config(self):
        config = demo_config()
        config = replace(config,
                         naver=replace(config.stock, symbol="A116B000", expiry_date="2026-11-12"),
                         index=replace(config.index, symbol="A056B000", expiry_date="2026-11-12"))
        path = self.base / "config.json"
        path.write_text(json.dumps(config.to_dict()), encoding="utf-8")
        return str(path)

    @staticmethod
    def clock():
        return datetime(2026, 11, 9, 10, 0, tzinfo=KST)

    def assert_no_external_call(self):
        self.http.assert_not_called()
        self.socket.assert_not_called()
        self.process.assert_not_called()

    def test_enter_uses_shared_approval_pipeline_and_closes_four_virtual_orders(self):
        with patch("opportunity.decision_providers.ConfiguredDecisionProvider") as configured:
            directory, result = pipeline.run_pipeline(self.args(), self.base)
        self.assertTrue(result["success"], result)
        self.assertTrue(result["approval_required"])
        self.assertEqual(result["simulated_orders"], 4)
        self.assertEqual(result["orders_sent"], 0)
        self.assertEqual(result["llm_calls"], 0)
        self.assertTrue(result["synthetic_model"])
        self.assertEqual(result["execution"]["phase"], "CLOSED")
        self.assertTrue(result["execution"]["flat_verified"])
        self.assertTrue(result["execution_worker_joined"])
        self.assertTrue(result["decision_worker_joined"])
        self.assertGreater(result["counts"]["candidates"], 0)
        self.assertGreater(result["counts"]["llm_decisions"], 0)
        self.assertGreater(result["counts"]["reviewed_candidates"], 0)
        self.assertEqual(json.loads((directory / "summary.json").read_text(encoding="utf-8")), result)
        configured.assert_not_called()
        self.assert_no_external_call()

    def test_reject_and_wait_do_not_authorize_virtual_orders(self):
        for decision, status in (("REJECT", "rejected"), ("WAIT", "waiting")):
            with self.subTest(decision=decision):
                _, result = pipeline.run_pipeline(self.args(mock_decision=decision), self.base)
                self.assertTrue(result["success"], result)
                self.assertEqual(result["orders_sent"], 0)
                self.assertEqual(result["simulated_orders"], 0)
                self.assertEqual(result["llm_calls"], 0)
                self.assertEqual(result["counts"]["reviewed_candidates"], 0)
                self.assertGreater(result["statuses"].get(status, 0), 0)
                self.assertTrue(result["execution_worker_joined"])
                self.assertTrue(result["decision_worker_joined"])
        self.assert_no_external_call()

    def test_invalid_demo_modes_are_rejected_before_provider_or_broker_construction(self):
        for changes in ({"mode": "demo", "llm_provider": "mock", "demo_orders": True},
                        {"mode": "demo", "llm_provider": "configured", "demo_orders": False},
                        {"mode": "paper", "demo_orders": True},
                        {"mode": "rehearsal", "llm_provider": "configured"}):
            with self.subTest(changes=changes), patch.object(pipeline, "_provider") as provider, \
                    patch("opportunity.demo_broker.DemoPairBroker") as broker:
                with self.assertRaises(ValueError):
                    pipeline.run_pipeline(self.args(**changes), self.base)
                provider.assert_not_called()
                broker.assert_not_called()
        self.assert_no_external_call()

    def test_configured_initialization_failure_does_not_start_auth_or_order_worker(self):
        config = self.live_config()
        class FixedDate:
            now = staticmethod(lambda tz: PipelineCommandTests.clock())
        with patch.object(pipeline, "datetime", FixedDate), \
                patch("opportunity.decision_providers.ConfiguredDecisionProvider",
                      side_effect=RuntimeError("PRIVATE_CONFIGURATION_VALUE")), \
                patch("opportunity.nh_websocket.DemoSessionProvider") as auth, \
                patch("opportunity.demo_broker.DemoPairBroker") as broker, \
                patch.object(pipeline, "PipelineSession") as session:
            directory, result = pipeline.run_pipeline(
                self.args(mode="paper", llm_provider="configured", config=config), self.base)
        self.assertFalse(result["success"])
        self.assertEqual(result["orders_sent"], 0)
        self.assertEqual(result["llm_calls"], 0)
        self.assertNotIn("PRIVATE_CONFIGURATION_VALUE", (directory / "summary.json").read_text(encoding="utf-8"))
        auth.assert_not_called()
        broker.assert_not_called()
        session.assert_not_called()
        self.assert_no_external_call()

    def test_websocket_failure_closes_actual_coordinators_executor_and_provider(self):
        config = self.live_config()
        provider = MockDecisionProvider("ENTER", clock=self.clock)
        sessions = []
        real_session = pipeline.PipelineSession
        def session_factory(*args, **kwargs):
            session = real_session(*args, **kwargs)
            sessions.append(session)
            return session
        class FixedDate:
            now = staticmethod(lambda tz: PipelineCommandTests.clock())
        class FailingWebSocket:
            def __init__(self, *args, **kwargs):
                pass
            def run(self, *args, **kwargs):
                # 초기 연결 전 실패도 기존 작업자를 정리해야 한다.
                raise RuntimeError("PRIVATE_SOCKET_ERROR")
        with patch.object(pipeline, "datetime", FixedDate), \
                patch.object(pipeline, "_provider", return_value=provider), \
                patch.object(pipeline, "PipelineSession", side_effect=session_factory), \
                patch("opportunity.environment.load_live_environment", return_value={"NH_ENV": "DEMO"}), \
                patch("opportunity.nh_websocket.NHWebSocketClient", FailingWebSocket), \
                patch("opportunity.demo_broker.DemoPairBroker") as broker:
            directory, result = pipeline.run_pipeline(self.args(mode="paper", config=config), self.base)
        self.assertFalse(result["success"])
        self.assertEqual(result["orders_sent"], 0)
        self.assertEqual(result["simulated_orders"], 0)
        self.assertEqual(result["llm_calls"], 0)
        self.assertTrue(result["execution_worker_joined"])
        self.assertTrue(result["decision_worker_joined"])
        self.assertTrue(provider.closed)
        self.assertEqual(len(sessions), 1)
        self.assertTrue(sessions[0].executor._closed)
        self.assertNotIn("PRIVATE_SOCKET_ERROR", (directory / "summary.json").read_text(encoding="utf-8"))
        broker.assert_not_called()
        self.assert_no_external_call()

    def paper_callback_run(self, *, received, disconnect_reason=None, seed_snapshot=False):
        """이벤트 루프 대신 콜백을 동기 호출하되 실제 종료·작업자 경로를 사용한다."""
        config = self.live_config()
        provider = MockDecisionProvider("ENTER", clock=self.clock)
        sessions, calls = [], []
        real_session = pipeline.PipelineSession
        original = demo_snapshots()[0]
        row = replace(original, observed_at=self.clock(), data_kind="live_market",
                      source="NH_DOMESTIC_DEMO_WS",
                      naver=replace(original.stock, symbol="A116B000", bar_end=self.clock(), quote_time=self.clock()),
                      index=replace(original.index, symbol="A056B000", bar_end=self.clock(), quote_time=self.clock()))
        def session_factory(*args, **kwargs):
            session = real_session(*args, **kwargs)
            sessions.append(session)
            return session
        class FixedDate:
            now = staticmethod(lambda tz: PipelineCommandTests.clock())
        class CallbackWebSocket:
            def __init__(self, *args, **kwargs):
                pass
            def run(self, on_message, on_disconnect, **kwargs):
                def receive():
                    calls.append("receive_started")
                    if seed_snapshot:
                        sessions[0].capture({"type": "snapshot", "snapshot": row.to_dict()})
                    if disconnect_reason is not None:
                        on_disconnect(PipelineCommandTests.clock(), disconnect_reason)
                        calls.append("disconnect_returned")
                    return {"received_market_messages": received}
                return receive
        with patch.object(pipeline, "datetime", FixedDate), \
                patch.object(pipeline, "_provider", return_value=provider), \
                patch.object(pipeline, "PipelineSession", side_effect=session_factory), \
                patch("opportunity.environment.load_live_environment", return_value={"NH_ENV": "DEMO"}), \
                patch("opportunity.nh_websocket.NHWebSocketClient", CallbackWebSocket), \
                patch.object(pipeline.asyncio, "run", side_effect=lambda callback: callback()) as async_run, \
                patch("opportunity.demo_broker.DemoPairBroker") as broker:
            _, result = pipeline.run_pipeline(self.args(mode="paper", config=config), self.base)
        async_run.assert_called_once()
        broker.assert_not_called()
        self.assertEqual(result["orders_sent"], 0)
        self.assertEqual(result["simulated_orders"], 0)
        self.assertEqual(result["llm_calls"], 0)
        self.assertTrue(result["execution_worker_joined"])
        self.assertTrue(result["decision_worker_joined"])
        self.assertTrue(provider.closed)
        self.assertTrue(sessions[0].executor._closed)
        self.assert_no_external_call()
        return result, sessions[0], row, calls

    def test_zero_market_messages_cannot_report_verified_connection_or_success(self):
        result, _, _, _ = self.paper_callback_run(received=0)
        self.assertFalse(result["success"])
        self.assertFalse(result["connection_verified"])
        self.assertFalse(result["paired_observations_received"])
        self.assertEqual(result["received_market_messages"], 0)
        self.assertIsNotNone(result["error"])

    def test_normal_duration_stop_preserves_latest_quote_and_has_no_error(self):
        result, session, row, calls = self.paper_callback_run(
            received=1, disconnect_reason="stream_stopped", seed_snapshot=True)
        self.assertTrue(result["success"], result)
        self.assertTrue(result["connection_verified"])
        self.assertTrue(result["paired_observations_received"])
        self.assertIsNone(result["error"])
        self.assertEqual(result["execution"]["stop_reason"], "duration_finished")
        self.assertEqual(session.execution.latest_snapshot(), row)
        self.assertEqual(calls, ["receive_started", "disconnect_returned"])

    def test_network_disconnect_invalidates_quote_and_ends_run_without_reconnect(self):
        result, session, _, calls = self.paper_callback_run(
            received=1, disconnect_reason="network_error", seed_snapshot=True)
        self.assertFalse(result["success"])
        self.assertIsNotNone(result["error"])
        self.assertEqual(result["execution"]["stop_reason"], "feed_disconnected")
        self.assertIsNone(session.execution.latest_snapshot())
        # 단절 콜백이 예외를 전달하므로 클라이언트가 재접속 루프로 돌아가지 않는다.
        self.assertEqual(calls, ["receive_started"])

    def test_run_command_routes_to_common_pipeline_and_returns_success(self):
        spec = importlib.util.spec_from_file_location("_approved_pipeline_cli_test", BASE / "run.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        output = self.base / "cli_run"
        with patch("builtins.print"):
            code = module.main(["run", "--mock-decision", "WAIT", "--output", str(output)])
        self.assertEqual(code, 0)
        report = json.loads((output / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(report["pipeline_mode"], "rehearsal")
        self.assertTrue(report["approval_required"])
        self.assertEqual(report["orders_sent"], 0)
        self.assertEqual(report["llm_calls"], 0)
        self.assert_no_external_call()


if __name__ == "__main__":
    unittest.main()
