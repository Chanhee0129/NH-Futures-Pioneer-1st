"""분봉 인증 오류의 동일 토큰 비교와 원래 실패 보존을 외부 연결 없이 검사한다."""
from contextlib import ExitStack
from datetime import datetime
import io
import json
from pathlib import Path
import sys
from unittest.mock import MagicMock, patch
import unittest
from urllib import error

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from opportunity.diagnostics import MINI_PATH
from opportunity.history import CHART_PATH, HistoryHTTP
from opportunity.history_probe import probe_history
from opportunity.models import KST
from tests.helpers import config


NOW = datetime(2026, 11, 10, 10, 20, tzinfo=KST)
TOKEN = "private-probe-token"


def reply(payload):
    response = MagicMock()
    response.getcode.return_value = 200
    response.read.return_value = json.dumps(payload).encode("utf-8")
    response.__enter__.return_value = response
    return response


def unauthorized(req, status=401, code="EGW023"):
    return error.HTTPError(
        req.full_url, status, "Unauthorized", {},
        io.BytesIO(json.dumps({"errorCode": code, "message": TOKEN}).encode("utf-8")),
    )


class HistoryProbeAuthTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch("socket.create_connection", side_effect=AssertionError("외부 연결 금지")))
        self.auth = self.stack.enter_context(patch(
            "opportunity.nh_websocket.DemoSessionProvider.get_access_token",
            side_effect=AssertionError("토큰 재발급 금지"),
        ))
        self.opener = self.stack.enter_context(patch("opportunity.diagnostics.request.build_opener"))
        self.requests, self.elapsed, self.sleeps = [], [0.0], []
        self.http = HistoryHTTP(("TEST_NAVER", "TEST_INDEX"),
                                clock=lambda: self.elapsed[0], sleep=self.sleep)

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.elapsed[0] += seconds

    def probe(self, handler):
        def open_request(req, timeout):
            self.requests.append(req)
            self.assertEqual(req.get_header("Authorization"), "Bearer " + TOKEN)
            self.assertEqual(req.get_method(), "POST")
            self.assertEqual(timeout, 10.0)
            self.assertTrue(req.full_url.endswith((CHART_PATH, MINI_PATH)))
            return handler(req)
        self.opener.return_value.open.side_effect = open_request
        result = probe_history(config(), TOKEN, now=NOW, weekdays=6, http=self.http,
                               clock=lambda: NOW, monotonic=lambda: self.elapsed[0])
        self.auth.assert_not_called()
        self.assertNotIn(TOKEN, json.dumps(result))
        return result

    def assert_original_failure(self, report, status=401, code="EGW023"):
        leg = report["days"][0]["legs"]["TEST_NAVER"]
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["stopped_reason"], "http_authorization_or_rate_limit")
        self.assertEqual(report["common_bars"], 0)
        self.assertEqual(report["chart_requests"], 1)
        self.assertFalse(report["history_loaded"])
        self.assertEqual(report["orders_sent"], 0)
        self.assertEqual(report["fills_generated"], 0)
        self.assertTrue(all(not rows for rows in report["raw_chart_rows"].values()))
        self.assertEqual(leg["status"], "failed")
        self.assertEqual(leg["reason"], "history_http_error")
        self.assertEqual(leg["http_status"], status)
        self.assertEqual(leg["api_error_codes"], {"errorCode": code})
        self.assertEqual(leg["request_auth"], {
            "scope": "client_request_before_open",
            "authorization_header_present": True,
            "bearer_token_present": True,
        })
        self.assertEqual(report["days"][0]["legs"]["TEST_INDEX"]["status"], "not_checked")
        self.assertTrue(all(leg["status"] == "not_checked" for day in report["days"][1:]
                            for leg in day["legs"].values()))

    def test_egw023_compares_same_token_once_at_opener_and_preserves_chart_failure(self):
        def handler(req):
            if req.full_url.endswith(CHART_PATH):
                body = json.loads(req.data)
                self.assertEqual(body["inq_strt_dt"], "20261109")
                self.assertEqual(body["sym"], "TEST_NAVER")
                raise unauthorized(req)
            self.assertEqual(json.loads(req.data), {"prd": "05"})
            return reply({"nrec": "1", "Occurs1": [{"occurs1_prd": "05"}]})

        report = self.probe(handler)
        self.assert_original_failure(report)
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(report["requests"], 2)
        self.assertEqual(self.sleeps, [0.25])
        control = report["auth_control"]
        self.assertEqual(control["status"], "success")
        self.assertEqual(control["http_status"], 200)
        self.assertTrue(control["same_token"])
        self.assertTrue(control["request_auth"]["authorization_header_present"])
        self.assertTrue(control["request_auth"]["bearer_token_present"])

    def test_other_auth_or_rate_errors_never_send_a_control_or_retry(self):
        for status, code in ((401, "EGW036"), (403, "EGW023"), (429, "EGW023")):
            with self.subTest(status=status, code=code):
                self.requests.clear()
                def handler(req):
                    raise unauthorized(req, status, code)
                report = self.probe(handler)
                self.assert_original_failure(report, status, code)
                self.assertEqual(len(self.requests), 1)
                self.assertEqual(report["requests"], 1)
                self.assertEqual(report["auth_control"]["status"], "not_checked")

    def test_control_failure_never_overwrites_original_failure_or_leaks_text(self):
        for failure in ("http", "timeout", "unexpected"):
            with self.subTest(failure=failure):
                self.requests.clear()
                def handler(req):
                    if req.full_url.endswith(CHART_PATH) or failure == "http":
                        raise unauthorized(req)
                    if failure == "timeout":
                        raise TimeoutError(TOKEN)
                    raise RuntimeError(TOKEN)
                report = self.probe(handler)
                self.assert_original_failure(report)
                self.assertEqual(len(self.requests), 2)
                self.assertEqual(report["requests"], 2)
                self.assertEqual(report["auth_control"]["status"], "failed")

    def test_expired_probe_budget_blocks_even_the_control_request(self):
        def handler(req):
            self.elapsed[0] = 60.0
            raise unauthorized(req)
        report = self.probe(handler)
        self.assert_original_failure(report)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(report["requests"], 1)
        self.assertEqual(report["auth_control"], {
            "status": "not_checked", "reason": "time_budget_reached",
        })


if __name__ == "__main__":
    unittest.main()
