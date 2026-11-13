"""실제 접속 없이 일봉 가용성·날짜 필터·인증정보 경계를 검사한다."""
from datetime import datetime, timedelta
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock, patch
from urllib import error

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from opportunity.daily_history import (DAILY_PATH, DailyHistoryHTTP, _daily_body,
                                       _daily_request_dates, probe_daily_history)
from opportunity.diagnostics import DiagnosticFailure, MINI_PATH
from opportunity.history import HistoryFailure
from opportunity.models import KST
from tests.helpers import config
from tests.test_history import FakeHTTP, response


NOW = datetime(2026, 11, 9, 12, 0, tzinfo=KST)


def row(day, close="100", volume=10):
    return {"occurs1_ref_dt": day, "occurs1_close_pric": close, "occurs1_cum_trd_qty": str(volume)}


class DailyHistoryTests(unittest.TestCase):
    def probe(self, http, **kwargs):
        return probe_daily_history(config(), "private-daily-token", now=NOW, http=http,
                                   clock=lambda: NOW, **kwargs)

    def test_two_first_pages_keep_same_contracts_and_only_count_common_positive_dates(self):
        days = []
        cursor = NOW.date() - timedelta(days=1)
        while len(days) < 65:
            if cursor.weekday() < 5:
                days.append(cursor.strftime("%Y%m%d"))
            cursor -= timedelta(days=1)
        http = FakeHTTP(handler=lambda body: response(body["sym"], [row(day) for day in days], "20260701000000"))
        result = self.probe(http)
        self.assertEqual(result["status"], "success")
        self.assertEqual(len(http.requests), 2)
        self.assertEqual(result["common_close_count"], 65)
        self.assertTrue(result["close_count_sufficient"])
        self.assertFalse(result["calendar_continuity_verified"])
        self.assertFalse(result["calibration_ready"])
        self.assertFalse(result["history_loaded"])
        self.assertNotIn("beta", result)
        for body in http.requests:
            self.assertEqual(body, _daily_body(body["sym"], NOW.date()-timedelta(days=179), NOW.date()))
        self.assertEqual(result["legs"]["TEST_NAVER"]["last_date"], "2026-11-06")

    def test_exclusive_end_server_returns_latest_completed_day(self):
        now = datetime(2026, 11, 11, 10, 0, tzinfo=KST)
        def handler(body):
            end = datetime.strptime(body["inq_ed_dt"], "%Y%m%d").date()
            rows = [row(day) for day in ("20261109", "20261110")
                    if datetime.strptime(day, "%Y%m%d").date() < end]
            return response(body["sym"], rows)
        http = FakeHTTP(handler=handler)
        report = probe_daily_history(config(), "test-token", now=now, http=http, clock=lambda: now)
        self.assertEqual(len(http.requests), 2)
        self.assertEqual(report["requested_end_date"], "2026-11-11")
        self.assertEqual(report["daily_sample_before_date"], "2026-11-11")
        for leg in report["legs"].values():
            self.assertEqual(leg["last_date"], "2026-11-10")
            self.assertEqual(leg["freshness"]["status"], "CURRENT")

    def test_inclusive_end_response_still_excludes_current_and_future_daily_rows(self):
        now = datetime(2026, 11, 11, 10, 0, tzinfo=KST)
        raw = [row("20261109"), row("20261110"), row("20261111", close="invalid"),
               row("20261112", close="invalid")]
        http = FakeHTTP(handler=lambda body: response(body["sym"], raw))
        report = probe_daily_history(config(), "test-token", now=now, http=http, clock=lambda: now)
        self.assertTrue(report["current_session_excluded"])
        self.assertEqual(report["common_positive_close_dates"], ["2026-11-09", "2026-11-10"])
        for leg in report["legs"].values():
            self.assertEqual(leg["today_or_future_rows"], 2)
            self.assertEqual(leg["last_date"], "2026-11-10")

    def test_wider_request_does_not_mark_missing_yesterday_current(self):
        now = datetime(2026, 11, 11, 10, 0, tzinfo=KST)
        http = FakeHTTP(handler=lambda body: response(body["sym"], [row("20261109")]))
        report = probe_daily_history(config(), "test-token", now=now, http=http, clock=lambda: now)
        self.assertFalse(report["calibration_ready"])
        for leg in report["legs"].values():
            self.assertEqual(leg["freshness"]["status"], "MISSING_LATEST_SESSION")
            self.assertFalse(leg["freshness"]["latest_session_present"])

    def test_current_end_request_keeps_thirty_and_365_day_http_limits(self):
        for days in (30, 365):
            with self.subTest(days=days):
                start, end = _daily_request_dates(NOW.date(), days)
                self.assertEqual((end - start).days + 1, days)
                client = DailyHistoryHTTP(("TEST_NAVER", "TEST_INDEX"))
                raw = json.dumps(response("TEST_NAVER", [])).encode()
                with patch("opportunity.diagnostics.ReadOnlyHTTP._read", return_value=raw) as read:
                    client.fetch_chart(_daily_body("TEST_NAVER", start, end), "test-token")
                read.assert_called_once()

    def test_today_future_outside_weekends_zero_volume_and_duplicates_are_separate(self):
        raw = [row("20261106"), row("20261106"), row("20261105", volume=0),
               row("20261109", close="invalid"), row("20261110"), row("20261107"), row("20260101")]
        result = self.probe(FakeHTTP(handler=lambda body: response(body["sym"], raw)))
        leg = result["legs"]["TEST_NAVER"]
        self.assertEqual(leg["today_or_future_rows"], 2)
        self.assertEqual(leg["outside_date_rows"], 1)
        self.assertEqual(leg["weekend_rows"], 1)
        self.assertEqual(leg["duplicate_rows"], 1)
        self.assertEqual(leg["zero_volume_rows"], 1)
        self.assertEqual(result["common_positive_close_dates"], ["2026-11-06"])
        self.assertFalse(result["close_count_sufficient"])

    def test_shape_mismatch_and_exception_text_never_leak_credentials(self):
        def handler(body):
            if body["sym"] == "TEST_NAVER":
                return {"sym": body["sym"], "nrec": "2", "Occurs1": [], "debug": "private-daily-token"}
            raise RuntimeError("Bearer private-daily-token")
        result = self.probe(FakeHTTP(handler=handler))
        self.assertEqual(result["legs"]["TEST_NAVER"]["reason"], "chart_count_mismatch")
        self.assertEqual(result["legs"]["TEST_NAVER"]["response_shape"]["actual_rows"], 0)
        self.assertEqual(result["legs"]["TEST_INDEX"]["reason"], "history_fetch_failed")
        self.assertNotIn("private-daily-token", json.dumps(result))

    def test_observed_empty_daily_form_is_distinct_from_null_array_or_server_error(self):
        for extra, reason in (({}, "empty_response"), ({"Occurs1": None}, "chart_count_mismatch"),
                              ({"errorCode": "EGW036"}, "chart_server_error")):
            with self.subTest(extra=extra):
                http = FakeHTTP(handler=lambda body: {"sym": body["sym"], "nght_tp": "1",
                                                      "nrec": "0", "nxt_key": "0", **extra})
                result = self.probe(http)
                leg = result["legs"]["TEST_NAVER"]
                self.assertEqual(leg["reason"], reason)
                self.assertEqual(result["common_close_count"], 0)
                self.assertFalse(result["calibration_ready"])
                if not extra:
                    self.assertEqual(leg["status"], "empty")
                    self.assertEqual(leg["empty_response_form"], "zero_count_without_array")
                    self.assertFalse(leg["response_shape"]["occurs1_present"])
                else:
                    self.assertEqual(leg["status"], "failed")

    def test_conflicting_duplicate_rejects_entire_leg_while_preserving_other_leg(self):
        def handler(body):
            raw = [row("20261106")]
            if body["sym"] == "TEST_NAVER":
                raw.append(row("20261106", close="101"))
            return response(body["sym"], raw)
        result = self.probe(FakeHTTP(handler=handler))
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["raw_daily_rows"]["TEST_NAVER"], [])
        self.assertEqual(result["legs"]["TEST_NAVER"]["conflicting_rows"], 1)
        self.assertEqual(len(result["raw_daily_rows"]["TEST_INDEX"]), 1)
        self.assertEqual(result["common_close_count"], 0)

    def test_timeout_preserves_second_leg_but_auth_or_rate_failure_stops(self):
        for status in (None, 401, 403, 429):
            with self.subTest(status=status):
                def handler(body):
                    if body["sym"] == "TEST_NAVER":
                        raise DiagnosticFailure("timeout" if status is None else "http_error",
                                                http_status=status, codes={"errorCode": "EGW036", "raw": "private-daily-token"})
                    return response(body["sym"], [row("20261106")])
                http = FakeHTTP(handler=handler)
                result = self.probe(http)
                self.assertEqual(len(http.requests), 2 if status is None else 1)
                self.assertEqual(result["status"], "partial" if status is None else "failed")
                self.assertEqual(result["legs"]["TEST_INDEX"]["status"], "available" if status is None else "not_checked")
                self.assertNotIn("private-daily-token", json.dumps(result))

    def test_invalid_options_rejected_before_requests_and_missing_dates_not_filled(self):
        http = FakeHTTP(handler=lambda body: response(body["sym"], [row("20261106"), row("20261102")]))
        for bad in (True, 0, 29, 366, "180"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.probe(http, calendar_days=bad)
        self.assertEqual(http.requests, [])
        result = self.probe(http)
        self.assertEqual(result["common_close_count"], 2)
        self.assertEqual(result["common_positive_close_dates"], ["2026-11-02", "2026-11-06"])
        self.assertFalse(result["calendar_continuity_verified"])

    def test_http_whitelist_endpoint_and_pacing(self):
        elapsed, sleeps, requests = [0.0], [], []
        def sleep(seconds):
            sleeps.append(seconds)
            elapsed[0] += seconds
        client = DailyHistoryHTTP(("TEST_NAVER", "TEST_INDEX"), clock=lambda: elapsed[0], sleep=sleep)
        def read(req, limit):
            requests.append(req)
            return json.dumps(response(json.loads(req.data)["sym"], [])).encode()
        start, end = NOW.date()-timedelta(days=180), NOW.date()-timedelta(days=1)
        with patch("opportunity.diagnostics.ReadOnlyHTTP._read", side_effect=read):
            for symbol in ("TEST_NAVER", "TEST_INDEX"):
                client.fetch_chart(_daily_body(symbol, start, end), "token")
        self.assertEqual(sleeps, [0.25])
        self.assertTrue(all(req.full_url == "https://apidemo.futures.co.kr" + DAILY_PATH for req in requests))
        for changes in ({"sym": "OTHER"}, {"cidx_yn": "1"}, {"nxt_key": "20260101"}, {"dcnt": "1"}):
            with self.subTest(changes=changes), self.assertRaises(HistoryFailure):
                client.fetch_chart({**_daily_body("TEST_NAVER", start, end), **changes}, "token")
        self.assertEqual(len(requests), 2)

    def test_egw023_compares_same_token_at_opener_once_and_keeps_original_failure(self):
        requests, elapsed, sleeps = [], [0.0], []
        def sleep(seconds):
            sleeps.append(seconds)
            elapsed[0] += seconds
        client = DailyHistoryHTTP(("TEST_NAVER", "TEST_INDEX"), clock=lambda: elapsed[0], sleep=sleep)
        def open_request(req, timeout):
            requests.append(req)
            self.assertEqual(req.get_header("Authorization"), "Bearer private-daily-token")
            self.assertEqual(req.get_method(), "POST")
            self.assertEqual(timeout, 10.0)
            if req.full_url.endswith(DAILY_PATH):
                raise error.HTTPError(req.full_url, 401, "Unauthorized", {},
                                      io.BytesIO(b'{"errorCode":"EGW023","message":"private-daily-token"}'))
            self.assertTrue(req.full_url.endswith(MINI_PATH))
            self.assertEqual(json.loads(req.data), {"prd": "05"})
            reply = MagicMock()
            reply.getcode.return_value = 200
            reply.read.return_value = b'{"nrec":"1","Occurs1":[{"occurs1_prd":"05"}]}'
            reply.__enter__.return_value = reply
            return reply
        with patch("opportunity.diagnostics.request.build_opener") as factory:
            factory.return_value.open.side_effect = open_request
            result = self.probe(client)
        self.assertEqual(len(requests), 2)
        self.assertEqual(sleeps, [0.25])
        self.assertEqual(result["requests"], 2)
        self.assertEqual(result["chart_requests"], 1)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["auth_control"]["status"], "success")
        self.assertEqual(result["auth_control"]["http_status"], 200)
        self.assertTrue(result["auth_control"]["same_token"])
        leg = result["legs"]["TEST_NAVER"]
        self.assertEqual(leg["http_status"], 401)
        self.assertEqual(leg["api_error_codes"], {"errorCode": "EGW023"})
        self.assertEqual(leg["request_auth"], {"scope": "client_request_before_open",
                                              "authorization_header_present": True, "bearer_token_present": True})
        self.assertEqual(result["legs"]["TEST_INDEX"]["status"], "not_checked")
        self.assertEqual(result["common_close_count"], 0)
        self.assertNotIn("private-daily-token", json.dumps(result))

    def test_other_auth_and_rate_failures_never_make_control_request(self):
        for status, code in ((401, "EG047"), (403, "EGW023"), (429, "EGW023")):
            with self.subTest(status=status, code=code):
                client = DailyHistoryHTTP(("TEST_NAVER", "TEST_INDEX"))
                with patch("opportunity.diagnostics.ReadOnlyHTTP._read",
                           side_effect=DiagnosticFailure("http_error", http_status=status, codes={"errorCode": code})) as read:
                    result = self.probe(client)
                self.assertEqual(read.call_count, 1)
                self.assertEqual(result["auth_control"]["status"], "not_checked")

    def test_failed_control_never_overwrites_daily_failure_or_exposes_exception(self):
        for failure in (DiagnosticFailure("http_error", http_status=401, codes={"errorCode": "EGW023"}),
                        DiagnosticFailure("timeout"), RuntimeError("private-daily-token")):
            with self.subTest(failure=type(failure).__name__):
                client = DailyHistoryHTTP(("TEST_NAVER", "TEST_INDEX"), clock=lambda: 0.0, sleep=lambda _: None)
                with patch("opportunity.diagnostics.ReadOnlyHTTP._read", side_effect=[
                    DiagnosticFailure("http_error", http_status=401, codes={"errorCode": "EGW023"}), failure,
                ]) as read:
                    result = self.probe(client)
                self.assertEqual(read.call_count, 2)
                self.assertEqual(result["legs"]["TEST_NAVER"]["http_status"], 401)
                self.assertEqual(result["auth_control"]["status"], "failed")
                self.assertEqual(result["status"], "failed")
                self.assertEqual(result["orders_sent"], 0)
                self.assertNotIn("private-daily-token", json.dumps(result))


if __name__ == "__main__":
    unittest.main()
