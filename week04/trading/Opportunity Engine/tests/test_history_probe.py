"""과거 날짜 제공 여부 진단의 범위·자료 품질·중단 조건을 검사한다."""
from copy import deepcopy
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from opportunity.diagnostics import DiagnosticFailure
from opportunity.history_probe import probe_history, probe_history_windows
from opportunity.models import KST
from tests.helpers import config
from tests.test_history import FakeHTTP, response


NOW = datetime(2026, 11, 9, 11, 30, tzinfo=KST)


def row(day, minute, volume=10, price="100"):
    return {"occurs1_ref_dt": day, "occurs1_exch_tm": minute,
            "occurs1_close_pric": price, "occurs1_cum_trd_qty": str(volume)}


def available(body):
    return response(body["sym"], [row(body["inq_strt_dt"], minute)
                                  for minute in ("090000", "090100", "090200")],
                    cursor="20261106090000")


class HistoryProbeTests(unittest.TestCase):
    def probe(self, http, *, weekdays=2, **kwargs):
        return probe_history(config(), "private-test-token", now=NOW, weekdays=weekdays,
                             http=http, clock=lambda: NOW, **kwargs)

    def test_previous_weekdays_only_and_no_cursor_following(self):
        http = FakeHTTP(handler=available)
        result = self.probe(http, weekdays=20)
        self.assertEqual(result["status"], "success")
        self.assertEqual(len(http.requests), 40)
        self.assertEqual(result["checked_weekdays"], 20)
        self.assertEqual(result["weekdays_with_both_legs"], 20)
        self.assertEqual(result["days"][0]["date"], "2026-11-06")
        self.assertEqual(result["days"][-1]["date"], "2026-10-12")
        self.assertEqual(result["common_bars"], 60)
        self.assertEqual(result["return_samples"], 40)  # 다음 날까지 수익률을 연결하지 않는다.
        self.assertTrue(all(body["nxt_key"] == "99999999" for body in http.requests))
        self.assertTrue(all(body["strt_tm"] == "090000" and body["ed_tm"] == "154500"
                            and body["inq_strt_dt"] == body["inq_ed_dt"] for body in http.requests))
        self.assertEqual(result["time_label"], "unverified")
        self.assertFalse(result["history_loaded"])
        self.assertEqual(result["orders_sent"], 0)

    def test_empty_date_is_not_reported_as_available_or_known_holiday(self):
        def handler(body):
            if body["inq_strt_dt"] == "20261106":
                return response(body["sym"], [])
            return available(body)
        result = self.probe(FakeHTTP(handler=handler))
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["checked_weekdays"], 2)
        self.assertEqual(result["weekdays_with_both_legs"], 1)
        self.assertEqual(result["days"][0]["common_positive_bars"], 0)
        self.assertEqual(result["days"][0]["legs"]["TEST_NAVER"]["reason"], "empty_response")
        self.assertEqual(result["calendar_basis"], "weekdays_excluding_today_holidays_not_checked")

    def test_date_ignoring_response_never_counts_todays_data(self):
        def handler(body):
            return response(body["sym"], [row("20261109", "090000"), row("20261109", "090100")])
        result = self.probe(FakeHTTP(handler=handler))
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["common_bars"], 0)
        self.assertEqual(result["raw_chart_rows"]["TEST_NAVER"], [])
        leg = result["days"][0]["legs"]["TEST_NAVER"]
        self.assertEqual(leg["outside_date_rows"], 2)
        self.assertEqual(leg["reason"], "requested_date_not_returned")

    def test_missing_leg_and_missing_minutes_are_not_filled(self):
        def handler(body):
            if body["inq_strt_dt"] == "20261105" and body["sym"] == "TEST_INDEX":
                return response(body["sym"], [])
            return response(body["sym"], [row(body["inq_strt_dt"], minute, volume)
                                           for minute, volume in (("090000", 10), ("090100", 0),
                                                                   ("090300", 10), ("090400", 10))])
        result = self.probe(FakeHTTP(handler=handler))
        self.assertEqual(result["common_bars"], 3)
        self.assertEqual(result["return_samples"], 1)
        self.assertEqual(result["weekdays_with_both_legs"], 1)
        leg = result["days"][0]["legs"]["TEST_INDEX"]
        self.assertEqual(leg["valid_rows"], 4)
        self.assertEqual(leg["positive_volume_rows"], 3)
        self.assertEqual(leg["zero_volume_rows"], 1)
        self.assertEqual(leg["missing_minute_slots"], 1)

    def test_invalid_count_keeps_shape_but_never_raw_response(self):
        def handler(body):
            return {"sym": body["sym"], "nrec": "2", "Occurs1": [],
                    "debug": "private-test-token", "nxt_key": "99999999"}
        result = self.probe(FakeHTTP(handler=handler), weekdays=1)
        leg = result["days"][0]["legs"]["TEST_NAVER"]
        self.assertEqual(leg["reason"], "chart_count_mismatch")
        self.assertEqual(leg["response_shape"]["declared_count"], 2)
        self.assertEqual(leg["response_shape"]["actual_rows"], 0)
        self.assertNotIn("private-test-token", json.dumps(result))

    def test_duplicates_deduplicate_but_conflicts_reject_entire_leg(self):
        def handler(body):
            good = row(body["inq_strt_dt"], "090000")
            second = deepcopy(good)
            if body["sym"] == "TEST_INDEX":
                second["occurs1_close_pric"] = "200"
            return response(body["sym"], [good, second])
        result = self.probe(FakeHTTP(handler=handler), weekdays=1)
        self.assertEqual(result["days"][0]["legs"]["TEST_NAVER"]["duplicate_rows"], 1)
        bad = result["days"][0]["legs"]["TEST_INDEX"]
        self.assertEqual(bad["conflicting_rows"], 1)
        self.assertEqual(bad["status"], "failed")
        self.assertEqual(result["raw_chart_rows"]["TEST_INDEX"], [])
        self.assertEqual(result["common_bars"], 0)

    def test_authorization_or_throttling_errors_stop_immediately(self):
        for status in (401, 403, 429):
            with self.subTest(status=status):
                def handler(body):
                    raise DiagnosticFailure("http_error", http_status=status,
                                            codes={"errorCode": "EGW036", "message": "private-test-token"})
                http = FakeHTTP(handler=handler)
                result = self.probe(http)
                self.assertEqual(len(http.requests), 1)
                self.assertEqual(result["stopped_reason"], "http_authorization_or_rate_limit")
                leg = result["days"][0]["legs"]["TEST_NAVER"]
                self.assertEqual(leg["http_status"], status)
                self.assertEqual(leg["api_error_codes"], {"errorCode": "EGW036"})
                self.assertNotIn("private-test-token", json.dumps(result))

    def test_two_consecutive_transport_errors_stop_without_retry(self):
        for category, status in (("timeout", None), ("dns_error", None), ("http_error", 503)):
            with self.subTest(category=category):
                def handler(body):
                    raise DiagnosticFailure(category, http_status=status)
                http = FakeHTTP(handler=handler)
                result = self.probe(http)
                self.assertEqual(len(http.requests), 2)
                self.assertEqual(result["stopped_reason"], "consecutive_transport_failures")
                self.assertNotEqual(http.requests[0]["sym"], http.requests[1]["sym"])

    def test_success_between_transport_errors_resets_consecutive_count(self):
        def handler(body):
            if body["sym"] == "TEST_NAVER":
                raise DiagnosticFailure("timeout")
            return available(body)
        http = FakeHTTP(handler=handler)
        result = self.probe(http)
        self.assertEqual(len(http.requests), 4)
        self.assertIsNone(result["stopped_reason"])

    def test_budget_stops_new_requests_and_preserves_finished_day(self):
        elapsed = [0.0]
        def handler(body):
            elapsed[0] += 31
            return available(body)
        http = FakeHTTP(handler=handler)
        result = self.probe(http, weekdays=3, monotonic=lambda: elapsed[0])
        self.assertEqual(len(http.requests), 2)
        self.assertEqual(result["checked_weekdays"], 1)
        self.assertEqual(result["common_bars"], 3)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["stopped_reason"], "time_budget_reached")

    def test_exception_text_and_extra_response_fields_never_leak(self):
        def handler(body):
            if body["sym"] == "TEST_NAVER":
                raise RuntimeError("Bearer private-test-token")
            payload = available(body)
            payload["Occurs1"][0]["extra"] = "private-test-token"
            return payload
        result = self.probe(FakeHTTP(handler=handler), weekdays=1)
        self.assertNotIn("private-test-token", json.dumps(result))
        self.assertEqual(result["days"][0]["legs"]["TEST_NAVER"]["reason"], "history_fetch_failed")

    def test_invalid_weekday_count_rejected_before_http(self):
        for count in (0, 21, True, 1.5, "5"):
            with self.subTest(count=count):
                http = FakeHTTP(handler=available)
                with self.assertRaises(ValueError):
                    self.probe(http, weekdays=count)
                self.assertEqual(http.requests, [])


class HistoryWindowProbeTests(unittest.TestCase):
    def probe(self, http, **kwargs):
        return probe_history_windows(config(), "private-test-token", now=NOW,
                                     target_date=date(2026, 11, 5), http=http,
                                     clock=lambda: NOW, **kwargs)

    def test_default_small_windows_query_selected_leg_once_and_keep_actual_labels(self):
        def handler(body):
            return response(body["sym"], [row(body["inq_strt_dt"], body["strt_tm"]),
                                          row(body["inq_strt_dt"], body["ed_tm"])],
                            cursor="20261105090000")
        http = FakeHTTP(handler=handler)
        result = self.probe(http)
        self.assertEqual(len(http.requests), 2)
        self.assertEqual([(body["strt_tm"], body["ed_tm"]) for body in http.requests],
                         [("094000", "095900"), ("130000", "131900")])
        self.assertTrue(all(body["sym"] == "TEST_NAVER" and body["nxt_key"] == "99999999"
                            for body in http.requests))
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["valid_rows"], 4)
        self.assertEqual(result["available_windows"], 2)
        self.assertEqual(result["missing_minute_slots"], 36)  # 두 조회창 사이의 미조회 시간은 제외한다.
        self.assertEqual(result["first_label"], "2026-11-05T09:40:00+09:00")
        self.assertEqual(result["last_label"], "2026-11-05T13:19:00+09:00")
        self.assertEqual(result["coverage"], "sample_windows_only")
        self.assertEqual(result["time_label"], "unverified")
        self.assertFalse(result["history_loaded"])
        self.assertNotIn("return_samples", result)

    def test_ignored_date_and_time_filters_are_separate_and_do_not_duplicate_union(self):
        def handler(body):
            return response(body["sym"], [row("20261104", "094000"),
                                          row("20261105", "094000"), row("20261105", "095900"),
                                          row("20261105", "130000"), row("20261105", "131900")])
        result = self.probe(FakeHTTP(handler=handler), leg="index")
        self.assertEqual(result["symbol"], "TEST_INDEX")
        self.assertEqual(result["valid_rows"], 4)
        self.assertEqual(len(result["raw_chart_rows"]["TEST_INDEX"]), 4)
        self.assertTrue(all(item["outside_date_rows"] == 1 and item["outside_time_rows"] == 2
                            for item in result["windows"]))
        empty = self.probe(FakeHTTP(handler=lambda body: response(body["sym"], [row("20261105", "090000")])))
        self.assertEqual(empty["status"], "failed")
        self.assertEqual(empty["empty_queries"], 2)
        self.assertTrue(all(item["reason"] == "requested_time_window_not_returned" for item in empty["windows"]))

    def test_timeout_partial_data_and_error_text_remain_separate(self):
        def handler(body):
            if body["strt_tm"] == "094000":
                raise DiagnosticFailure("timeout")
            payload = response(body["sym"], [row("20261105", "130000")])
            payload["private"] = "private-test-token"
            return payload
        result = self.probe(FakeHTTP(handler=handler))
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["failed_queries"], 1)
        self.assertEqual(result["valid_rows"], 1)
        self.assertEqual(result["windows"][0]["reason"], "history_timeout")
        self.assertNotIn("private-test-token", json.dumps(result))

    def test_stop_on_auth_or_two_transport_failures_without_retry(self):
        windows = [("090000", "091900"), ("094000", "095900"), ("130000", "131900")]
        for category, status, expected in (("timeout", None, 2), ("http_error", 401, 1),
                                           ("http_error", 429, 1)):
            with self.subTest(category=category, status=status):
                def handler(body):
                    raise DiagnosticFailure(category, http_status=status)
                http = FakeHTTP(handler=handler)
                result = self.probe(http, windows=windows)
                self.assertEqual(len(http.requests), expected)
                self.assertEqual(result["failed_queries"], expected)
                self.assertEqual(result["windows"][-1]["status"], "not_checked")
                self.assertIsNotNone(result["stopped_reason"])

    def test_invalid_date_windows_and_time_budget(self):
        invalid = [
            {"target_date": NOW.date()}, {"target_date": date(2026, 11, 8)},
            {"target_date": NOW.date() - timedelta(days=61)}, {"target_date": "2026-11-05"},
            {"target_date": NOW}, {"leg": "other"}, {"windows": []},
            {"windows": [("094000", "095900"), ("095900", "101900")]},
            {"windows": [("084000", "085900")]}, {"windows": [("094001", "095900")]},
        ]
        for changes in invalid:
            with self.subTest(changes=changes):
                http = FakeHTTP(handler=available)
                args = {"now": NOW, "target_date": date(2026, 11, 5), "http": http, **changes}
                with self.assertRaises(ValueError):
                    probe_history_windows(config(), "private-test-token", **args)
                self.assertEqual(http.requests, [])
        elapsed = [0.0]
        def handler(body):
            elapsed[0] += 31
            return response(body["sym"], [row(body["inq_strt_dt"], body["strt_tm"])])
        result = self.probe(FakeHTTP(handler=handler), monotonic=lambda: elapsed[0],
                            windows=[("090000", "091900"), ("094000", "095900"), ("130000", "131900")])
        self.assertEqual(result["requests"], 2)
        self.assertEqual(result["stopped_reason"], "time_budget_reached")
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["valid_rows"], 2)


if __name__ == "__main__":
    unittest.main()
