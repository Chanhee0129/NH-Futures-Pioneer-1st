"""가짜 HTTP 응답만으로 계좌 인증 진단의 범위와 비밀값 보호를 확인한다."""
from copy import deepcopy
from datetime import datetime
from io import BytesIO
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from urllib.request import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from opportunity.demo_broker import BrokerError, DemoPairBroker, UnknownOrderOutcome
from opportunity.models import KST


NOW = datetime(2026, 11, 9, 14, 0, tzinfo=KST)
TOKEN_A = "FAKE_ACCOUNT_PROBE_TOKEN_A_NEVER_REAL"
TOKEN_B = "FAKE_ACCOUNT_PROBE_TOKEN_B_NEVER_REAL"
PRIVATE_RESPONSE = "FAKE_PRIVATE_ACCOUNT_RESPONSE_NEVER_REAL"
INSTRUMENTS = [{"symbol": "A116B000"}, {"symbol": "A056B000"}]


def empty_page():
    return {"nrec": "0", "Occurs1": [], "nxt_key": ""}


def unauthorized(message="Authorization header missing"):
    return {"errorCode": "EGW023", "errorMessage": message}


class MemoryProvider:
    environ = {"NH_ENV": "DEMO"}

    def __init__(self, tokens=None):
        self.tokens = list(tokens or [TOKEN_A])
        self.token = self.tokens[-1]
        self.calls = 0

    def get_access_token(self):
        self.calls += 1
        if self.tokens:
            self.token = self.tokens.pop(0)
        return self.token


class MemoryResponse(BytesIO):
    def __init__(self, status, body):
        super().__init__(json.dumps(body, ensure_ascii=False).encode("utf-8"))
        self.status = status

    def getcode(self):
        return self.status


class MemoryOpener:
    """실제 urllib Request를 받지만 네트워크 연결은 만들지 않는다."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []
        self.snapshots = []
        self.broker = None

    def open(self, req, timeout):
        self.requests.append(req)
        self.snapshots.append(deepcopy(self.broker.last_request))
        if not self.replies:
            raise AssertionError("예정하지 않은 추가 HTTP 요청")
        reply = self.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        return MemoryResponse(*reply)


class AccountAuthProbeTests(unittest.TestCase):
    def make(self, replies, *, tokens=None, orders_enabled=False):
        self.events = []
        self.provider = MemoryProvider(tokens)
        self.opener = MemoryOpener(replies)
        self.broker = DemoPairBroker(
            session_provider=self.provider, orders_enabled=orders_enabled,
            clock=lambda: NOW, min_request_interval=0, emit=self.events.append)
        self.opener.broker = self.broker
        patcher = patch("opportunity.demo_broker.request.build_opener", return_value=self.opener)
        patcher.start()
        self.addCleanup(patcher.stop)
        return self.broker

    def fail_preflight(self):
        with self.assertRaises(BrokerError) as caught:
            self.broker.account_preflight(INSTRUMENTS)
        return caught.exception

    def assert_client_auth(self, trace):
        self.assertEqual(trace["scope"], "client_request_before_open")
        self.assertIs(trace["authorization_header_present"], True)
        self.assertIs(trace["bearer_token_present"], True)
        self.assertIs(trace["single_bearer_prefix"], True)

    def test_control_is_initially_not_checked_and_does_not_connect(self):
        broker = self.make([])
        self.assertEqual(broker.auth_control, {"status": "not_checked"})
        self.assertEqual(self.provider.calls, 0)
        self.assertEqual(self.opener.requests, [])

    def test_request_auth_describes_actual_request_and_same_token(self):
        broker = self.make([(200, empty_page()), (401, unauthorized())])
        exc = self.fail_preflight()
        report = broker.failure_report(exc)

        self.assertEqual(len(self.opener.requests), 2)
        self.assertIsNone(self.opener.snapshots[0]["same_token_as_previous_request"])
        self.assertIs(report["last_request"]["same_token_as_previous_request"], True)
        self.assert_client_auth(report["last_request"]["request_auth"])
        for req in self.opener.requests:
            self.assertIsInstance(req, Request)
            self.assertEqual(req.get_header("Authorization"), "Bearer " + TOKEN_A)

    def test_token_change_between_requests_is_visible_without_token_values(self):
        broker = self.make([(200, empty_page()), (401, unauthorized())],
                           tokens=[TOKEN_A, TOKEN_A, TOKEN_B])
        exc = self.fail_preflight()
        report = broker.failure_report(exc)

        self.assertEqual(self.provider.calls, 3)
        self.assertIs(report["last_request"]["same_token_as_previous_request"], False)
        self.assertEqual(self.opener.requests[0].get_header("Authorization"), "Bearer " + TOKEN_A)
        self.assertEqual(self.opener.requests[1].get_header("Authorization"), "Bearer " + TOKEN_B)
        serialized = json.dumps(report) + json.dumps(self.events)
        self.assertNotIn(TOKEN_A, serialized)
        self.assertNotIn(TOKEN_B, serialized)

    def test_header_trace_uses_request_object_after_header_removal(self):
        broker = self.make([(200, empty_page())])

        def without_authorization(*args, **kwargs):
            req = Request(*args, **kwargs)
            req.remove_header("Authorization")
            return req

        with patch("opportunity.demo_broker.request.Request", side_effect=without_authorization):
            broker.request("open-interest", {"nxt_key": ""})
        self.assertIsNone(self.opener.requests[0].get_header("Authorization"))
        trace = broker.last_request["request_auth"]
        self.assertEqual(trace["scope"], "client_request_before_open")
        self.assertIs(trace["authorization_header_present"], False)

    def test_duplicate_bearer_prefix_is_reported_as_invalid_format(self):
        broker = self.make([(200, empty_page())], tokens=["Bearer " + TOKEN_A])
        broker.request("open-interest", {"nxt_key": ""})
        trace = broker.last_request["request_auth"]
        self.assertIs(trace["authorization_header_present"], True)
        self.assertIs(trace["single_bearer_prefix"], False)
        self.assertNotIn(TOKEN_A, json.dumps(broker.last_request))

    def test_control_uses_failed_token_once_without_provider_refresh(self):
        broker = self.make([(200, empty_page()), (401, unauthorized()), (200, empty_page())],
                           tokens=[TOKEN_A, TOKEN_A, TOKEN_B])
        exc = self.fail_preflight()
        failed_request = deepcopy(broker.last_request)
        failed_stages = deepcopy(broker.preflight_stages)
        provider_calls = self.provider.calls
        self.provider.token = "FAKE_DIFFERENT_TOKEN_AFTER_FAILURE_NEVER_REAL"

        broker.probe_failed_authorization()
        broker.probe_failed_authorization()
        report = broker.failure_report(exc)

        self.assertEqual(self.provider.calls, provider_calls)
        self.assertEqual(len(self.opener.requests), 3)
        self.assertEqual([req.full_url.rsplit("/", 1)[-1] for req in self.opener.requests],
                         ["open-interest", "order-history", "open-interest"])
        control_req = self.opener.requests[-1]
        self.assertEqual(control_req.get_header("Authorization"), "Bearer " + TOKEN_B)
        self.assertEqual(json.loads(control_req.data), {"nxt_key": ""})
        self.assertEqual(report["requests_attempted"], 3)
        self.assertEqual(report["last_request"], failed_request)
        self.assertEqual(report["stages"], failed_stages)
        self.assertEqual(report["failed_stage"], "order-history")
        self.assertIs(report["token_obtained"], True)
        self.assertIs(report["authentication_succeeded"], False)
        self.assertIs(report["account_queries_succeeded"], False)
        self.assertEqual(report["orders_sent"], 0)
        self.assertEqual(report["cancels_sent"], 0)
        control = report["auth_control"]
        self.assertEqual(control["status"], "ok")
        self.assertEqual(control["api"], "open-interest")
        self.assertEqual(control["http_status"], 200)
        self.assertIs(control["same_token_as_failed_request"], True)
        self.assert_client_auth(control["request_auth"])

    def test_control_failure_and_timeout_preserve_original_failure(self):
        for reply in ((401, unauthorized("Invalid token " + PRIVATE_RESPONSE)),
                      TimeoutError(PRIVATE_RESPONSE)):
            with self.subTest(reply=type(reply).__name__):
                broker = self.make([(200, empty_page()), (401, unauthorized()), reply])
                exc = self.fail_preflight()
                failed_request = deepcopy(broker.last_request)
                failed_stages = deepcopy(broker.preflight_stages)
                provider_calls = self.provider.calls

                broker.probe_failed_authorization()
                broker.probe_failed_authorization()
                report = broker.failure_report(exc)

                self.assertEqual(self.provider.calls, provider_calls)
                self.assertEqual(len(self.opener.requests), 3)
                self.assertEqual(report["requests_attempted"], 3)
                self.assertEqual(report["last_request"], failed_request)
                self.assertEqual(report["stages"], failed_stages)
                self.assertEqual(report["failed_stage"], "order-history")
                self.assertIs(report["account_queries_succeeded"], False)
                control = report["auth_control"]
                self.assertEqual(control["status"], "failed")
                self.assertIs(control["same_token_as_failed_request"], True)
                if isinstance(reply, tuple):
                    self.assertEqual(control["http_status"], 401)
                    self.assertEqual(control["codes"], {"errorCode": "EGW023"})
                else:
                    self.assertEqual(control["transport_reason"], "timeout")
                self.assertNotIn(PRIVATE_RESPONSE, json.dumps(report) + json.dumps(self.events))

    def test_other_http_errors_and_first_query_failure_do_not_probe(self):
        cases = [
            [(200, empty_page()), (403, unauthorized())],
            [(200, empty_page()), (401, {"errorCode": "EAU001"})],
            [(401, unauthorized())],
        ]
        for replies in cases:
            with self.subTest(statuses=[reply[0] for reply in replies]):
                broker = self.make(replies)
                exc = self.fail_preflight()
                failed_request = deepcopy(broker.last_request)
                calls = self.provider.calls
                count = len(self.opener.requests)
                broker.probe_failed_authorization()
                report = broker.failure_report(exc)
                self.assertEqual(report["auth_control"]["status"], "skipped")
                self.assertEqual(self.provider.calls, calls)
                self.assertEqual(len(self.opener.requests), count)
                self.assertEqual(report["last_request"], failed_request)

    def test_order_and_cancel_401_never_trigger_additional_request(self):
        for name in ("order", "cancel"):
            with self.subTest(api=name):
                broker = self.make([(401, unauthorized())], orders_enabled=True)
                # 직전 잔고 성공 표시가 있어도 주문 요청은 대조 대상이 아니다.
                broker.preflight_stages = [{"stage": "open-interest", "status": "ok"}]
                with self.assertRaises(UnknownOrderOutcome) as caught:
                    if name == "order":
                        broker.send_order("A116B000", "BUY", 1)
                    else:
                        broker.cancel_order({"id": "123", "symbol": "A116B000",
                                             "side": "BUY", "remaining": 1})
                calls = self.provider.calls
                failed_request = deepcopy(broker.last_request)
                broker.probe_failed_authorization()
                report = broker.failure_report(caught.exception)

                self.assertEqual(len(self.opener.requests), 1)
                self.assertEqual(report["requests_attempted"], 1)
                self.assertEqual(self.provider.calls, calls)
                self.assertEqual(report["auth_control"]["status"], "skipped")
                self.assertEqual(report["last_request"], failed_request)
                self.assertEqual(report["orders_sent"], int(name == "order"))
                self.assertEqual(report["cancels_sent"], int(name == "cancel"))

    def test_orders_enabled_client_does_not_probe_account_failure(self):
        broker = self.make([(200, empty_page()), (401, unauthorized())], orders_enabled=True)
        exc = self.fail_preflight()
        failed_request = deepcopy(broker.last_request)
        calls = self.provider.calls

        broker.probe_failed_authorization()
        report = broker.failure_report(exc)

        self.assertEqual(report["auth_control"]["status"], "skipped")
        self.assertEqual(report["last_request"], failed_request)
        self.assertEqual(self.provider.calls, calls)
        self.assertEqual(len(self.opener.requests), 2)
        self.assertEqual(report["orders_sent"], 0)
        self.assertEqual(report["cancels_sent"], 0)

    def test_control_requires_recorded_failed_order_history_stage(self):
        broker = self.make([(200, empty_page()), (401, unauthorized())])
        exc = self.fail_preflight()
        broker.preflight_stages = [row for row in broker.preflight_stages
                                   if row["stage"] != "order-history"]
        failed_request = deepcopy(broker.last_request)
        calls = self.provider.calls

        broker.probe_failed_authorization()
        report = broker.failure_report(exc)

        self.assertEqual(report["auth_control"]["status"], "skipped")
        self.assertEqual(report["last_request"], failed_request)
        self.assertEqual(self.provider.calls, calls)
        self.assertEqual(len(self.opener.requests), 2)

    def test_server_messages_are_classified_without_persisting_text(self):
        cases = [
            ("Authorization header missing " + PRIVATE_RESPONSE, "authorization_missing"),
            ("접근토큰 누락 " + PRIVATE_RESPONSE, "authorization_missing"),
            ("Invalid token " + PRIVATE_RESPONSE, "invalid_token"),
            ("유효하지 않은 접근토큰 " + PRIVATE_RESPONSE, "invalid_token"),
            (PRIVATE_RESPONSE, "other"),
            (None, "absent"),
        ]
        for message, expected in cases:
            with self.subTest(expected=expected):
                body = {"errorCode": "EGW023", "account_no": "FAKE_ACCOUNT_NUMBER_NEVER_REAL",
                        "access_token": PRIVATE_RESPONSE}
                if message is not None:
                    body["errorMessage"] = message
                broker = self.make([(200, empty_page()), (401, body), (200, empty_page())])
                exc = self.fail_preflight()
                broker.probe_failed_authorization()
                report = broker.failure_report(exc)

                self.assertEqual(report["last_request"]["error_message_kind"], expected)
                serialized = json.dumps(report, ensure_ascii=False) + json.dumps(self.events)
                for secret in (TOKEN_A, PRIVATE_RESPONSE, "FAKE_ACCOUNT_NUMBER_NEVER_REAL"):
                    self.assertNotIn(secret, serialized)


if __name__ == "__main__":
    unittest.main()
