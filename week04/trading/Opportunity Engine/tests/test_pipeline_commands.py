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
from opportunity.app_token import AppTokenError
from opportunity.decision_providers import MockDecisionProvider
from opportunity.demo_broker import DemoPairBroker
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

    def test_cost_filter_override_preserves_configuration_when_unspecified(self):
        disabled = replace(demo_config(), cost_filter_enabled=False)
        self.assertIs(pipeline._execution_config(disabled, self.args()), disabled)
        self.assertTrue(pipeline._execution_config(disabled, self.args(cost_filter_enabled=True)).cost_filter_enabled)
        self.assertFalse(disabled.cost_filter_enabled)

    def test_cost_filter_modes_are_recorded_and_keep_full_quant_rehearsal(self):
        for enabled in (True, False):
            with self.subTest(enabled=enabled):
                directory, result = pipeline.run_pipeline(
                    self.args(llm_provider="none", cost_filter_enabled=enabled), self.base)
                self.assertTrue(result["success"], result)
                self.assertIs(result["cost_filter_enabled"], enabled)
                self.assertEqual(result["simulated_orders"], 4)
                self.assertEqual(result["orders_sent"], 0)
                self.assertEqual(result["llm_calls"], 0)
                settings = json.loads((directory / "settings_used.json").read_text(encoding="utf-8"))
                self.assertIs(settings["cost_filter_enabled"], enabled)
                events = [json.loads(line) for line in (directory / "events.jsonl").read_text(encoding="utf-8").splitlines()]
                mode = next(event for event in events if event.get("status") == "cost_filter_mode")
                self.assertIs(mode["cost_filter_enabled"], enabled)
                self.assertTrue(mode["cost_estimates_recorded"])
        self.assert_no_external_call()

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

    def test_quant_only_enters_and_closes_without_constructing_any_llm_component(self):
        with patch("opportunity.decision_providers.ConfiguredDecisionProvider") as configured, \
                patch("opportunity.decision_providers.MockDecisionProvider") as mocked, \
                patch("opportunity.decision_runtime.DecisionCoordinator") as decisions:
            directory, result = pipeline.run_pipeline(self.args(llm_provider="none"), self.base)
        self.assertTrue(result["success"], result)
        self.assertFalse(result["llm_enabled"])
        self.assertFalse(result["approval_required"])
        self.assertEqual(result["decision_mode"], "quant_only")
        self.assertIsNone(result["model_provider"])
        self.assertFalse(result["synthetic_model"])
        self.assertEqual(result["llm_calls"], 0)
        self.assertEqual(result["simulated_orders"], 4)
        self.assertEqual(result["orders_sent"], 0)
        self.assertEqual(result["counts"]["llm_decisions"], 0)
        self.assertEqual(result["counts"]["reviewed_candidates"], 0)
        self.assertEqual(result["execution"]["phase"], "CLOSED")
        self.assertTrue(result["execution"]["flat_verified"])
        self.assertTrue(result["execution"]["repeat_after_close"])
        self.assertFalse(result["execution"]["approval_consumed"])
        self.assertFalse(result["execution"]["synthetic_approval_used"])
        self.assertFalse(result["decision_flow"]["enabled"])
        self.assertFalse((directory / "llm_audit").exists())
        configured.assert_not_called()
        mocked.assert_not_called()
        decisions.assert_not_called()
        self.assert_no_external_call()

    def test_quant_only_still_requires_demo_order_opt_in_and_rejects_llm_inputs(self):
        for changes in ({"mode": "demo", "llm_provider": "none", "demo_orders": False},
                        {"llm_provider": "none", "llm_evidence": "unused.json"},
                        {"llm_provider": "none", "llm_risk_config": "unused.json"}):
            with self.subTest(changes=changes), patch.object(pipeline, "_provider") as provider:
                with self.assertRaises(ValueError):
                    pipeline.run_pipeline(self.args(**changes), self.base)
                provider.assert_not_called()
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

    def test_app_token_selection_is_shared_by_calibration_history_websocket_and_broker(self):
        self._app_token_selection_is_shared("configured")

    def test_quant_only_keeps_app_token_calibration_history_and_broker_wiring(self):
        self._app_token_selection_is_shared("none")

    def test_live_cost_override_reaches_calibration_warmup_and_executor(self):
        self._app_token_selection_is_shared("none", cost_filter_enabled=False)

    def _app_token_selection_is_shared(self, llm_provider, cost_filter_enabled=None):
        from opportunity.demo_broker import DemoPairBroker
        from opportunity.execution import PairExecutor
        config = self.live_config()
        provider = MockDecisionProvider("ENTER", clock=self.clock) if llm_provider != "none" else None
        if provider is not None:
            provider.context_summary = lambda: {}
        references, brokers = {}, []
        fake_token = "FAKE_PIPELINE_APP_TOKEN_NEVER_REAL"
        credentials = {"NH_ENV": "DEMO", "NH_APP_KEY": "FAKE_PIPELINE_APP_KEY",
                       "NH_APP_SECRET": "FAKE_PIPELINE_APP_SECRET"}

        class FixedDate:
            now = staticmethod(lambda tz: PipelineCommandTests.clock())

        class AppAuthentication:
            def __init__(self, *, environ, clock):
                self.environ = dict(environ)
                self.clock, self.calls = clock, 0
                references["selected_provider"] = self

            def get_access_token(self, **kwargs):
                self.calls += 1
                return fake_token

            @property
            def authentication_metadata(self):
                return {"source": "app_cache", "token_obtained": True,
                        "expires_at": "2026-11-10T10:00:00+09:00"}

        def calibration(config, auth, **kwargs):
            self.assertIs(config.cost_filter_enabled, cost_filter_enabled is not False)
            references["calibration"] = auth
            self.assertEqual(auth.get_access_token(), fake_token)
            return config

        def warmup(config, auth, stream, recorder, base, **kwargs):
            self.assertIs(config.cost_filter_enabled, cost_filter_enabled is not False)
            references["history"] = auth
            self.assertEqual(auth.get_access_token(), fake_token)

        def broker_factory(**kwargs):
            references["broker"] = kwargs["session_provider"]
            self.assertTrue(kwargs["orders_enabled"])
            broker = DemoPairBroker(**kwargs, transport=lambda *a: self.fail("계좌·주문 호출 금지"))
            brokers.append(broker)
            return broker

        def executor_factory(*args, **kwargs):
            self.assertIs(args[0].cost_filter_enabled, cost_filter_enabled is not False)
            kwargs["lock_path"] = self.base / "offline_execution.lock"
            return PairExecutor(*args, **kwargs)

        class OfflineWebSocket:
            def __init__(self, symbols, *, session_provider):
                references["websocket"] = session_provider
                self.received_market_messages = 1

            def run(self, on_message, on_disconnect, **kwargs):
                def receive():
                    on_disconnect(PipelineCommandTests.clock(), "stream_stopped")
                    return {"received_market_messages": 1}
                return receive

        with patch.object(pipeline, "datetime", FixedDate), \
                patch.object(pipeline, "_provider", return_value=provider), \
                patch.object(pipeline, "PairExecutor", side_effect=executor_factory), \
                patch("opportunity.environment.load_live_environment", return_value=credentials), \
                patch("opportunity.app_token.AppTokenSessionProvider", AppAuthentication), \
                patch("opportunity.nh_websocket.DemoSessionProvider") as automatic, \
                patch("opportunity.runtime_calibration.prepare_daily_config", side_effect=calibration), \
                patch("opportunity.bootstrap.warmup_live", side_effect=warmup), \
                patch("opportunity.demo_broker.DemoPairBroker", side_effect=broker_factory), \
                patch("opportunity.nh_websocket.NHWebSocketClient", OfflineWebSocket), \
                patch.object(pipeline.asyncio, "run", side_effect=lambda callback: callback()):
            directory, result = pipeline.run_pipeline(
                self.args(mode="demo", llm_provider=llm_provider, demo_orders=True,
                          config=config, use_app_token=True, warmup=True,
                          cost_filter_enabled=cost_filter_enabled), self.base)
        self.assertTrue(result["success"], result)
        self.assertIs(result["cost_filter_enabled"], cost_filter_enabled is not False)
        self.assertTrue(json.loads(Path(config).read_text(encoding="utf-8"))["cost_filter_enabled"])
        selected = references["selected_provider"]
        for stage in ("calibration", "history", "websocket", "broker"):
            self.assertIs(references[stage], references["calibration"])
            self.assertIs(references[stage].provider, selected)
        automatic.assert_not_called()
        self.assertEqual(selected.calls, 3)
        self.assertEqual(result["authentication"]["source"], "app_cache")
        self.assertEqual(result["orders_sent"], 0)
        self.assertEqual(result["llm_calls"], 0)
        self.assertEqual(brokers[0].requests_attempted, 0)
        self.assertTrue(result["execution_worker_joined"])
        self.assertTrue(result["decision_worker_joined"])
        if provider is not None:
            self.assertTrue(provider.closed)
        else:
            self.assertFalse(result["llm_enabled"])
            self.assertFalse(result["approval_required"])
            self.assertEqual(result["decision_flow"]["provider_calls"], 0)
        saved = "\n".join(path.read_text(encoding="utf-8") for path in directory.glob("*.json*"))
        for secret in (fake_token, credentials["NH_APP_KEY"], credentials["NH_APP_SECRET"]):
            self.assertNotIn(secret, saved)
        self.assert_no_external_call()

    def test_invalid_app_token_stops_before_workers_without_automatic_fallback(self):
        from opportunity.app_token import AppTokenError
        config = self.live_config()
        provider = MockDecisionProvider("ENTER", clock=self.clock)

        class FixedDate:
            now = staticmethod(lambda tz: PipelineCommandTests.clock())

        with patch.object(pipeline, "datetime", FixedDate), \
                patch.object(pipeline, "_provider", return_value=provider), \
                patch("opportunity.environment.load_live_environment", return_value={"NH_ENV": "DEMO"}), \
                patch("opportunity.app_token.AppTokenSessionProvider") as app, \
                patch("opportunity.nh_websocket.DemoSessionProvider") as automatic, \
                patch("opportunity.demo_broker.DemoPairBroker") as broker, \
                patch.object(pipeline, "PipelineSession") as session:
            app.return_value.get_access_token.side_effect = AppTokenError("앱의 국내 모의 토큰이 만료됐습니다.")
            app.return_value.authentication_metadata = {"source": "app_cache", "token_obtained": False}
            _, result = pipeline.run_pipeline(
                self.args(mode="paper", config=config, use_app_token=True), self.base)
        self.assertFalse(result["success"])
        self.assertEqual(result["failure_stage"], "broker_configuration")
        self.assertEqual(result["error"], "앱의 국내 모의 토큰이 만료됐습니다.")
        self.assertEqual(result["authentication"]["source"], "app_cache")
        self.assertEqual(result["orders_sent"], 0)
        self.assertEqual(result["llm_calls"], 0)
        self.assertTrue(provider.closed)
        automatic.assert_not_called()
        broker.assert_not_called()
        session.assert_not_called()
        self.assert_no_external_call()

    def test_rehearsal_cannot_read_app_token(self):
        with patch.object(pipeline, "_provider") as provider:
            with self.assertRaises(ValueError):
                pipeline.run_pipeline(self.args(use_app_token=True), self.base)
        provider.assert_not_called()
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

    def paper_callback_run(self, *, received, disconnect_reason=None, seed_snapshot=False,
                           callback=None, disconnect_details=None, stop_after_failure=False,
                           llm_provider="mock"):
        """이벤트 루프 대신 콜백을 동기 호출하되 실제 종료·작업자 경로를 사용한다."""
        config = self.live_config()
        provider = MockDecisionProvider("ENTER", clock=self.clock) if llm_provider != "none" else None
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
                self.received_market_messages = received
                self.disconnect_details = dict(disconnect_details or {})
            def run(self, on_message, on_disconnect, **kwargs):
                def receive():
                    calls.append("receive_started")
                    if seed_snapshot:
                        sessions[0].capture({"type": "snapshot", "snapshot": row.to_dict()})
                    if callback is not None:
                        callback(sessions[0], on_message, kwargs["on_idle"], calls)
                    if disconnect_reason is not None:
                        try:
                            on_disconnect(PipelineCommandTests.clock(), disconnect_reason)
                        finally:
                            if stop_after_failure:
                                self.disconnect_details = {"reason": "stream_stopped"}
                                on_disconnect(PipelineCommandTests.clock(), "stream_stopped")
                        calls.append("disconnect_returned")
                    return {"received_market_messages": received}
                return receive
        with patch.object(pipeline, "datetime", FixedDate), \
                patch.object(pipeline, "_provider", return_value=provider), \
                patch.object(pipeline, "PipelineSession", side_effect=session_factory), \
                patch("opportunity.environment.load_live_environment", return_value={"NH_ENV": "DEMO"}), \
                patch("opportunity.runtime_calibration.prepare_daily_config", side_effect=lambda config, *a, **k: config), \
                patch("opportunity.nh_websocket.NHWebSocketClient", CallbackWebSocket), \
                patch.object(pipeline.asyncio, "run", side_effect=lambda callback: callback()) as async_run, \
                patch("opportunity.demo_broker.DemoPairBroker") as broker:
            _, result = pipeline.run_pipeline(self.args(mode="paper", config=config, llm_provider=llm_provider), self.base)
        async_run.assert_called_once()
        broker.assert_not_called()
        self.assertEqual(result["orders_sent"], 0)
        self.assertEqual(result["simulated_orders"], 0)
        self.assertEqual(result["llm_calls"], 0)
        self.assertTrue(result["execution_worker_joined"])
        self.assertTrue(result["decision_worker_joined"])
        if provider is not None:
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

    def test_quant_only_disconnection_still_invalidates_quotes_and_closes_worker(self):
        result, session, _, calls = self.paper_callback_run(
            received=1, disconnect_reason="network_error", seed_snapshot=True, llm_provider="none")
        self.assertFalse(result["success"])
        self.assertEqual(result["pipeline_failure_reason"], "market_connection_lost")
        self.assertEqual(result["execution"]["stop_reason"], "feed_disconnected")
        self.assertIsNone(session.execution.latest_snapshot())
        self.assertIsNone(session.decisions)
        self.assertFalse(result["llm_enabled"])
        self.assertEqual(calls, ["receive_started"])

    def test_quant_only_invalid_stream_still_halts_without_a_decision_worker(self):
        def callback(session, on_message, on_idle, calls):
            session.capture({"type": "stream", "status": "invalid_stream_record",
                             "reason": "invalid_stream_data"})
            on_idle(self.clock())
            calls.append("unexpected_loop_continued")
        result, session, _, calls = self.paper_callback_run(
            received=1, seed_snapshot=True, callback=callback, llm_provider="none")
        self.assertFalse(result["success"])
        self.assertEqual(result["pipeline_failure_reason"], "market_stream_invalid")
        self.assertIsNone(session.decisions)
        self.assertEqual(calls, ["receive_started"])

    def test_fatal_stream_event_stops_the_live_loop_after_capture_returns(self):
        for status in ("stream_reset", "invalid_stream_record"):
            for trigger in ("message", "idle"):
                with self.subTest(status=status, trigger=trigger):
                    def callback(session, on_message, on_idle, calls):
                        # reset() 내부의 emit에서 예외를 던지면 재귀 reset이 생길 수 있다.
                        session.capture({"type": "stream", "status": status,
                                         "reason": "invalid_stream_data"})
                        calls.append("capture_returned")
                        if trigger == "message":
                            on_message({}, self.clock())
                        else:
                            on_idle(self.clock())
                        calls.append("unexpected_loop_continued")
                    result, session, _, calls = self.paper_callback_run(
                        received=1, seed_snapshot=True, callback=callback)
                    self.assertFalse(result["success"])
                    self.assertIsNotNone(result["error"])
                    self.assertEqual(result["pipeline_failure_reason"], "market_stream_invalid")
                    self.assertTrue(result["decision_flow"]["decision_stopped"])
                    self.assertTrue(result["execution"]["stop_requested"])
                    self.assertIsNone(session.execution.latest_snapshot())
                    self.assertEqual(calls, ["receive_started", "capture_returned"])

    def test_websocket_failure_keeps_original_phase_and_status_after_cleanup(self):
        for reason, phase in (("authentication_failed", "authentication"),
                              ("session_init_failed", "session_init"),
                              ("subscription_rejected", "subscribing")):
            with self.subTest(reason=reason):
                diagnostic = {"reason": reason, "phase": phase, "http_status": 401,
                              "exception_type": "StreamConnectionError", "market_messages": 0,
                              "close_reason": "FAKE_PRIVATE_WS_DETAIL_NEVER_REAL"}
                result, session, _, _ = self.paper_callback_run(
                    received=0, disconnect_reason=reason, disconnect_details=diagnostic,
                    stop_after_failure=True)
                self.assertFalse(result["success"])
                self.assertEqual(result["pipeline_failure_reason"], "market_connection_lost")
                self.assertEqual(result["websocket_disconnect"]["reason"], reason)
                self.assertEqual(result["websocket_disconnect"]["phase"], phase)
                self.assertEqual(result["websocket_disconnect"]["http_status"], 401)
                self.assertIn(reason, result["error"])
                self.assertNotIn("FAKE_PRIVATE_WS_DETAIL_NEVER_REAL", json.dumps(result))
                self.assertEqual(session.execution.summary()["stop_reason"], "feed_disconnected")

    def test_unexpected_decision_stop_cannot_leave_a_live_quote_only_loop(self):
        def callback(session, on_message, on_idle, calls):
            session.decisions.request_stop("unexpected_test_stop")
            calls.append("decision_stopped")
            on_idle(self.clock())
            calls.append("unexpected_loop_continued")
        result, _, _, calls = self.paper_callback_run(
            received=1, seed_snapshot=True, callback=callback)
        self.assertFalse(result["success"])
        self.assertIsNotNone(result["error"])
        self.assertEqual(result["pipeline_failure_reason"], "decision_worker_stopped")
        self.assertEqual(calls, ["receive_started", "decision_stopped"])

    def test_run_command_routes_to_common_pipeline_and_returns_success(self):
        spec = importlib.util.spec_from_file_location("_approved_pipeline_cli_test", BASE / "run.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        output = self.base / "cli_run"
        with patch("builtins.print"):
            code = module.main(["run", "--mock-decision", "WAIT", "--no-cost-filter", "--output", str(output)])
        self.assertEqual(code, 0)
        report = json.loads((output / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(report["pipeline_mode"], "rehearsal")
        self.assertFalse(report["cost_filter_enabled"])
        self.assertTrue(report["approval_required"])
        self.assertEqual(report["orders_sent"], 0)
        self.assertEqual(report["llm_calls"], 0)
        self.assert_no_external_call()


if __name__ == "__main__":
    unittest.main()
