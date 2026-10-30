"""인증정보·네트워크 없이 오류 진단 보존과 비밀정보 제거를 확인한다."""
import importlib.util
import json
import socket
import sys
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch


def offline_only(event, args):
    if event.startswith("socket.") or event in {"subprocess.Popen", "os.system"}:
        raise AssertionError("온라인 요청 및 외부 프로세스 금지")
    if event == "open" and isinstance(args[0], (str, bytes)):
        name = Path(args[0]).name
        if name == ".env" or name.startswith(".env."):
            raise AssertionError("인증정보 파일 읽기 금지")


sys.addaudithook(offline_only)
spec = importlib.util.spec_from_file_location("diagnostic_runner_20261029", Path(__file__).parents[1] / "run.py")
run = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = run
spec.loader.exec_module(run)


class Response:
    def __init__(self, status, raw, headers=None):
        self.code, self.raw, self.headers = status, raw, headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, size):
        if isinstance(self.raw, BaseException):
            raise self.raw
        return self.raw


class DiagnosticTests(unittest.TestCase):
    def broker(self, effect=None, *, transport=None):
        broker = run.DemoBroker(Mock(secrets=("demo-secret-value",)), settings={},
                                transport=transport or Mock(side_effect=effect), sleep=Mock(),
                                now=lambda: datetime(2026, 10, 29, 15, 30, tzinfo=run.KST),
                                max_order_quantity=10)
        broker.authorization = "Bearer demo-secret-value"
        broker.ensure_token = Mock()
        return broker

    def events(self, broker):
        return [call.kwargs for call in broker.log.emit.call_args_list if call.args[0] == "broker_failure"]

    def test_timeout_preserves_kind_elapsed_and_never_raw_exception(self):
        broker = self.broker([TimeoutError("PRIVATE_TEST_SENTINEL")] * 3)
        with self.assertRaises(run.TransientReadError) as raised:
            broker.orders()
        self.assertEqual(broker.transport.call_count, 3)
        self.assertEqual(raised.exception.diagnostic["exception_type"], "TimeoutError")
        self.assertIsNotNone(raised.exception.diagnostic["elapsed_ms"])
        self.assertIsNone(raised.exception.diagnostic["http_status"])
        self.assertNotIn("PRIVATE_TEST_SENTINEL", str(broker.log.emit.call_args_list))

    def test_dns_preserves_underlying_type_and_error_number(self):
        broker = self.broker([run.error.URLError(socket.gaierror(-2, "secret-host"))])
        with self.assertRaises(run.ReadAPIError) as raised:
            broker.orders()
        details = raised.exception.diagnostic
        self.assertEqual(details["exception_type"], "URLError")
        self.assertEqual(details["cause_type"], "gaierror")
        self.assertEqual(details["cause_errno"], -2)
        self.assertEqual(raised.exception.reason, "transport_failure")
        self.assertEqual(broker.transport.call_count, 1)
        self.assertNotIn("secret-host", str(details))

    def test_http_html_error_keeps_status_without_raw_body(self):
        broker = self.broker(transport=run.demo_post)
        response = Response(503, b"<html>PRIVATE_BODY_MARKER</html>", {"x-request-id": "test-request-123"})
        with patch.object(run.request, "build_opener", return_value=Mock(open=Mock(return_value=response))):
            with self.assertRaises(run.ReadAPIError) as raised:
                broker.orders()
        details = raised.exception.diagnostic
        self.assertEqual(details["http_status"], 503)
        self.assertEqual(details["exception_type"], "JSONDecodeError")
        self.assertEqual(details["stage"], "response_decode")
        self.assertEqual(details["response_request_id"], "test-request-123")
        self.assertEqual(raised.exception.reason, "server_response")
        self.assertNotIn("PRIVATE_BODY_MARKER", str(broker.log.emit.call_args_list))

    def test_http_500_empty_body_is_not_retryable_empty_success(self):
        broker = self.broker(transport=run.demo_post)
        opener = Mock(open=Mock(return_value=Response(500, b"")))
        with patch.object(run.request, "build_opener", return_value=opener):
            with self.assertRaises(run.ReadAPIError):
                broker.orders()
        self.assertEqual(opener.open.call_count, 1)
        self.assertEqual(self.events(broker)[0]["http_status"], 500)

    def test_http_200_empty_body_retries_and_keeps_status(self):
        broker = self.broker(transport=run.demo_post)
        opener = Mock(open=Mock(return_value=Response(200, b"")))
        with patch.object(run.request, "build_opener", return_value=opener):
            with self.assertRaises(run.TransientReadError):
                broker.orders()
        self.assertEqual(opener.open.call_count, 3)
        self.assertEqual(len(self.events(broker)), 3)
        self.assertEqual(self.events(broker)[0]["http_status"], 200)

    def test_http_read_timeout_keeps_received_status(self):
        broker = self.broker(transport=run.demo_post)
        opener = Mock(open=Mock(return_value=Response(200, TimeoutError("PRIVATE_RESPONSE"))))
        with patch.object(run.request, "build_opener", return_value=opener):
            with self.assertRaises(run.TransientReadError) as raised:
                broker.orders()
        self.assertEqual(raised.exception.diagnostic["stage"], "response_read")
        self.assertEqual(raised.exception.diagnostic["http_status"], 200)
        self.assertEqual(raised.exception.diagnostic["exception_type"], "TimeoutError")

    def test_nonempty_malformed_json_is_not_retried(self):
        broker = self.broker([json.JSONDecodeError("synthetic", "{", 1)])
        with self.assertRaises(run.ReadAPIError) as raised:
            broker.orders()
        self.assertEqual(broker.transport.call_count, 1)
        self.assertEqual(raised.exception.diagnostic["exception_type"], "JSONDecodeError")
        self.assertEqual(raised.exception.reason, "response_decode")

    def test_generic_transport_error_is_nonretryable_read_error(self):
        broker = self.broker([OSError("PRIVATE_ENDPOINT")])
        with self.assertRaises(run.ReadAPIError) as raised:
            broker.orders()
        self.assertEqual(broker.transport.call_count, 1)
        self.assertEqual(raised.exception.reason, "transport_failure")
        broker.sleep.assert_not_called()

    def test_response_logging_error_is_not_classified_as_read_outage(self):
        broker = self.broker([(200, {"nrec": "0", "nxt_key": "", "Occurs1": []})])
        def emit(event, **kwargs):
            if event != "broker_request":
                raise OSError("PRIVATE_LOCAL_PATH")
        broker.log.emit.side_effect = emit
        with self.assertRaises(run.BrokerError) as raised:
            broker.orders()
        self.assertNotIsInstance(raised.exception, (run.ReadAPIError, run.TransientReadError))
        self.assertEqual(raised.exception.diagnostic["stage"], "response_logging")
        self.assertEqual(broker.transport.call_count, 1)

    def test_business_message_keeps_reason_but_masks_secrets_accounts(self):
        body = {"msg_cd": "E001", "errorCode": "5039",
                "msg_cntn": "주문 불가 account=123456789012 authorization=Bearer demo-secret-value"}
        broker = self.broker([(200, body)])
        with self.assertRaises(run.ReadAPIError) as raised:
            broker.orders()
        details = raised.exception.diagnostic
        self.assertEqual(details["codes"]["msg_cd"], "E001")
        self.assertIn("주문 불가", details["messages"]["msg_cntn"])
        self.assertNotIn("123456789012", str(broker.log.emit.call_args_list))
        self.assertNotIn("demo-secret-value", str(broker.log.emit.call_args_list))

    def test_order_timeout_is_once_and_outcome_unknown_with_diagnostic(self):
        broker = self.broker([TimeoutError("secret")])
        with self.assertRaises(run.UnknownOrderOutcome) as raised:
            broker.send_order("A676C000", "BUY", 10)
        self.assertEqual(broker.transport.call_count, 1)
        self.assertEqual(broker.orders_sent, 1)
        self.assertEqual(raised.exception.diagnostic["exception_type"], "TimeoutError")
        broker.sleep.assert_not_called()

    def test_order_business_rejection_is_once_and_preserves_error_message(self):
        broker = self.broker([(200, {"msg_cd": "E001", "msg_cntn": "주문 수량 오류"})])
        with self.assertRaises(run.OrderRejected) as raised:
            broker.send_order("A676C000", "BUY", 10)
        self.assertEqual(raised.exception.diagnostic["messages"]["msg_cntn"], "주문 수량 오류")
        self.assertEqual(broker.transport.call_count, 1)

    def test_preparation_failure_has_safe_diagnostic(self):
        with patch.object(run, "post", side_effect=TimeoutError("PRIVATE_PREPARATION")):
            with self.assertRaises(run.BrokerError) as raised:
                run.query_check("chart-minute", {}, "unused-fake-auth", ())
        details = raised.exception.diagnostic
        self.assertEqual(details["api"], "chart-minute")
        self.assertEqual(details["exception_type"], "TimeoutError")
        self.assertIsNotNone(details["elapsed_ms"])
        self.assertNotIn("PRIVATE_PREPARATION", str(details))

    def test_local_logging_failure_does_not_duplicate_mutation(self):
        broker = self.broker([(200, {"ord_no": "123"})])
        def emit(event, **kwargs):
            if event != "broker_request":
                raise OSError("PRIVATE_LOCAL_PATH")
        broker.log.emit.side_effect = emit
        with self.assertRaises(run.UnknownOrderOutcome) as raised:
            broker.send_order("A676C000", "BUY", 10)
        self.assertEqual(broker.transport.call_count, 1)
        self.assertTrue(raised.exception.diagnostic["diagnostic_log_failed"])
        self.assertEqual(raised.exception.diagnostic["stage"], "response_logging")

    def authentication_broker(self, effect=None, *, transport=None):
        broker = self.broker(effect, transport=transport)
        broker.settings = {"NH_ENV": "DEMO", "NH_APP_KEY": "FAKE_APP_KEY_ONLY",
                           "NH_APP_SECRET": "FAKE_APP_SECRET_ONLY"}
        broker.authorization = None
        broker.ensure_token = run.DemoBroker.ensure_token.__get__(broker)
        return broker

    def test_authentication_timeout_preserves_original_diagnostic(self):
        broker = self.authentication_broker([TimeoutError("PRIVATE_AUTH_EXCEPTION")])
        with self.assertRaises(run.ReadAPIError) as raised:
            broker.ensure_token()
        details = raised.exception.diagnostic
        self.assertEqual(details["api"], "authentication")
        self.assertEqual(details["exception_type"], "TimeoutError")
        self.assertEqual(details["stage"], "authentication_transport")
        self.assertIsNone(details["http_status"])
        self.assertIsNotNone(details["elapsed_ms"])
        self.assertNotIn("PRIVATE_AUTH_EXCEPTION", str(broker.log.emit.call_args_list))
        self.assertEqual(broker.transport.call_count, 1)

    def test_authentication_error_records_only_redacted_error_fields(self):
        body = {"errorCode": "EGW001", "access_token": "FAKE_RETURNED_TOKEN",
                "msg_cntn": "인증 실패 FAKE_APP_KEY_ONLY FAKE_APP_SECRET_ONLY FAKE_RETURNED_TOKEN",
                "private_data": "SHOULD_NEVER_BE_LOGGED"}
        broker = self.authentication_broker([(401, body)])
        with self.assertRaises(run.ReadAPIError) as raised:
            broker.ensure_token()
        details = raised.exception.diagnostic
        self.assertEqual(details["http_status"], 401)
        self.assertEqual(details["codes"]["errorCode"], "EGW001")
        self.assertIn("인증 실패", details["messages"]["msg_cntn"])
        logged = str(broker.log.emit.call_args_list) + str(broker.last_request)
        for private in ("FAKE_APP_KEY_ONLY", "FAKE_APP_SECRET_ONLY", "FAKE_RETURNED_TOKEN", "SHOULD_NEVER_BE_LOGGED"):
            self.assertNotIn(private, logged)

    def test_authentication_html_error_keeps_http_status_and_parser_type(self):
        broker = self.authentication_broker(transport=run.demo_post)
        response = Response(502, b"<html>PRIVATE_AUTH_BODY</html>")
        with patch.object(run.request, "build_opener", return_value=Mock(open=Mock(return_value=response))):
            with self.assertRaises(run.ReadAPIError) as raised:
                broker.ensure_token()
        self.assertEqual(raised.exception.diagnostic["http_status"], 502)
        self.assertEqual(raised.exception.diagnostic["exception_type"], "JSONDecodeError")
        self.assertEqual(raised.exception.diagnostic["stage"], "authentication_response_decode")
        self.assertNotIn("PRIVATE_AUTH_BODY", str(broker.log.emit.call_args_list))

    def test_authentication_success_never_logs_token_or_response_body(self):
        broker = self.authentication_broker([(200, {"access_token": "FAKE_NEW_ACCESS_TOKEN",
            "token_type": "Bearer", "expires_in": "3600", "private_data": "PRIVATE_SUCCESS_BODY"})])
        broker.ensure_token()
        self.assertEqual(broker.authorization, "Bearer FAKE_NEW_ACCESS_TOKEN")
        self.assertEqual(self.events(broker), [])
        logged = str(broker.log.emit.call_args_list) + str(broker.last_request)
        self.assertNotIn("FAKE_NEW_ACCESS_TOKEN", logged)
        self.assertNotIn("PRIVATE_SUCCESS_BODY", logged)


if __name__ == "__main__":
    unittest.main()
