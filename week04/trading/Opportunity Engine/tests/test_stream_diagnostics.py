"""소켓·모델·주문 없이 한 번의 웹소켓 연결 검사를 재현한다."""
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
import json
import sys
import unittest

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
from opportunity import stream_diagnostics as stream
from opportunity.app_token import AppTokenError
from opportunity.synthetic import demo_config


PRIVATE = "FAKE_STREAM_DIAGNOSTIC_PRIVATE_TOKEN_NEVER_REAL"
SYMBOLS = ["A116B000", "A056B000"]


class StreamDiagnosticTests(unittest.TestCase):
    def setUp(self):
        (BASE / "results").mkdir(exist_ok=True)
        temporary = TemporaryDirectory(prefix="stream_diagnostic_test_", dir=BASE / "results")
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        config = demo_config()
        config = replace(config, naver=replace(config.stock, symbol=SYMBOLS[0]),
                         index=replace(config.index, symbol=SYMBOLS[1]))
        self.config = self.base / "config.json"
        self.config.write_text(json.dumps(config.to_dict()), encoding="utf-8")
        self.args = SimpleNamespace(config=str(self.config), env_file=None, use_app_token=True,
                                    duration=10, output=None)
        self.credentials = {"NH_ENV": "DEMO", "NH_APP_KEY": PRIVATE, "NH_APP_SECRET": PRIVATE}
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.http = stack.enter_context(patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("실제 API 금지")))
        self.socket = stack.enter_context(patch("socket.create_connection", side_effect=AssertionError("실제 소켓 금지")))
        self.process = stack.enter_context(patch("subprocess.Popen", side_effect=AssertionError("모델 실행 금지")))

    def run_fake(self, *, failure=None, channels=None, after_messages=False):
        references = {}

        class Authentication:
            def __init__(self, *, environ):
                self.environ = dict(environ)
                self.access_calls = self.socket_key_calls = 0
                self.authentication_metadata = {"source": "app_cache", "token_obtained": True,
                    "expires_at": "2026-11-11T11:14:34+09:00", "access_token": PRIVATE}
                references["authentication"] = self

            def get_access_token(self):
                self.access_calls += 1
                return PRIVATE

            def __call__(self):
                self.socket_key_calls += 1
                return self.get_access_token(), PRIVATE

        class WebSocket:
            def __init__(self, symbols, *, session_provider, max_reconnects):
                references["symbols"] = symbols
                references["session"] = session_provider
                references["max_reconnects"] = max_reconnects
                references["client"] = self
                self.provider = session_provider
                self.disconnect_details = {}

            def run(self, on_message, on_disconnect, *, duration):
                references["duration"] = duration
                def exercise():
                    self.provider()
                    try:
                        if failure is None or after_messages:
                            for channel, symbol in channels or []:
                                on_message({"header": {"action_code": channel, "action_sym": symbol},
                                            "body": {"sym": symbol, "ignored": PRIVATE}}, None)
                        if failure is not None:
                            self.disconnect_details = {**failure, "token": PRIVATE, "message": PRIVATE}
                            on_disconnect(None, failure["reason"])
                    finally:
                        # 검사 구현이 클라이언트 종료 후 상태에 의존하지 않는지도 재현한다.
                        self.disconnect_details = {"reason": "stream_stopped"}
                        on_disconnect(None, "stream_stopped")
                    return {}
                return exercise

        with patch.object(stream, "load_live_environment", return_value=self.credentials), \
             patch.object(stream, "AppTokenSessionProvider", Authentication), \
             patch.object(stream, "DemoSessionProvider") as automatic, \
             patch.object(stream, "NHWebSocketClient", WebSocket), \
             patch.object(stream.asyncio, "run", side_effect=lambda exercise: exercise()):
            directory, report = stream.check_stream(self.args, self.base)
        automatic.assert_not_called()
        self.assertEqual(references["max_reconnects"], 0)
        self.assertEqual(references["symbols"], SYMBOLS)
        self.assertIs(references["session"].provider, references["authentication"])
        self.assertEqual(references["authentication"].socket_key_calls, 1)
        self.assertEqual(report["orders_sent"], 0)
        self.assertEqual(report["cancels_sent"], 0)
        self.assertEqual(report["llm_calls"], 0)
        saved = (directory / "report.json").read_text(encoding="utf-8")
        self.assertNotIn(PRIVATE, saved)
        self.assertEqual(json.loads(saved), report)
        self.http.assert_not_called()
        self.socket.assert_not_called()
        self.process.assert_not_called()
        return report

    def test_four_channels_confirm_connection_and_complete_channel_coverage(self):
        channels = [(channel, symbol) for symbol in SYMBOLS for channel in ("KA", "KB")]
        report = self.run_fake(channels=channels)
        self.assertTrue(report["success"])
        self.assertTrue(report["connection_verified"])
        self.assertTrue(report["subscriptions_verified"])
        self.assertTrue(report["all_channels_received"])
        self.assertEqual(report["received_market_messages"], 4)
        self.assertIsNone(report["failure_stage"])

    def test_only_one_channel_does_not_claim_all_channels_received(self):
        report = self.run_fake(channels=[("KB", SYMBOLS[0])])
        self.assertTrue(report["success"])
        self.assertTrue(report["subscriptions_verified"])
        self.assertFalse(report["all_channels_received"])
        self.assertEqual(report["received_market_messages"], 1)

    def test_empty_connection_is_not_a_verified_success(self):
        report = self.run_fake()
        self.assertFalse(report["success"])
        self.assertFalse(report["connection_verified"])
        self.assertFalse(report["subscriptions_verified"])
        self.assertEqual(report["reason"], "market_messages_not_received")

    def test_first_failure_phase_and_http_status_survive_final_stop(self):
        cases = [
            {"reason": "authentication_failed", "phase": "authentication", "http_status": 401,
             "exception_type": "StreamConnectionError"},
            {"reason": "dns_error", "phase": "connecting", "exception_type": "gaierror"},
            {"reason": "session_init_failed", "phase": "session_init", "exception_type": "StreamConnectionError"},
            {"reason": "subscription_rejected", "phase": "subscribing", "exception_type": "StreamConnectionError"},
        ]
        for failure in cases:
            with self.subTest(reason=failure["reason"]):
                report = self.run_fake(failure=failure)
                self.assertFalse(report["success"])
                self.assertEqual(report["failure_stage"], failure["phase"])
                self.assertEqual(report["websocket_disconnect"], failure)
                self.assertEqual(report["received_market_messages"], 0)

    def test_disconnect_after_market_delivery_preserves_received_evidence_but_fails(self):
        report = self.run_fake(channels=[("KB", SYMBOLS[0])], after_messages=True,
                               failure={"reason": "connection_closed", "phase": "streaming"})
        self.assertFalse(report["success"])
        self.assertTrue(report["connection_verified"])
        self.assertEqual(report["failure_stage"], "streaming")

    def test_session_rejection_keeps_classification_without_server_message(self):
        report = self.run_fake(failure={
            "reason": "session_init_failed", "phase": "session_init", "close_code": 1007,
            "response_diagnostics": {"protocol_code": "INIT", "init_success_exact": False,
                                     "init_success_after_strip": False, "server_message_kind": "invalid_token",
                                     "response_schema": {"msg": "str"}, "raw_response": PRIVATE},
            "close_message_kind": "invalid_token", "close_reason": PRIVATE,
        })
        failure = report["websocket_disconnect"]
        self.assertFalse(report["success"])
        self.assertEqual(failure["response_diagnostics"]["server_message_kind"], "invalid_token")
        self.assertEqual(failure["close_message_kind"], "invalid_token")
        self.assertEqual(failure["close_code"], 1007)
        self.assertNotIn(PRIVATE, json.dumps(report))

    def test_invalid_app_token_never_constructs_client_or_automatic_provider(self):
        with patch.object(stream, "load_live_environment", return_value=self.credentials), \
             patch.object(stream, "AppTokenSessionProvider") as app, \
             patch.object(stream, "DemoSessionProvider") as automatic, \
             patch.object(stream, "NHWebSocketClient") as client:
            app.return_value.get_access_token.side_effect = AppTokenError(PRIVATE)
            app.return_value.authentication_metadata = {"source": "app_cache", "token_obtained": False,
                                                        "error": PRIVATE}
            directory, report = stream.check_stream(self.args, self.base)
        self.assertFalse(report["success"])
        self.assertEqual(report["reason"], "app_token_unavailable")
        self.assertEqual(report["failure_stage"], "authentication")
        self.assertNotIn(PRIVATE, (directory / "report.json").read_text(encoding="utf-8"))
        automatic.assert_not_called()
        client.assert_not_called()

    def test_invalid_duration_is_rejected_before_file_or_authentication_access(self):
        for duration in (0, -1, 31, True, "10", float("nan"), float("inf")):
            with self.subTest(duration=duration), \
                 patch.object(stream, "read_json", side_effect=AssertionError("파일 읽기 금지")), \
                 patch.object(stream, "load_live_environment", side_effect=AssertionError("인증 읽기 금지")):
                args = SimpleNamespace(**{**vars(self.args), "duration": duration})
                with self.assertRaises(ValueError):
                    stream.check_stream(args, self.base)


if __name__ == "__main__":
    unittest.main()
