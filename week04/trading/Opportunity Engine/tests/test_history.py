"""실제 접속 없이 과거 차트의 검증·페이지 경계·시각 변환을 검사한다."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from opportunity.diagnostics import DiagnosticFailure
from opportunity.history import HistoryHTTP, HistoryFailure, SOURCE, prepare_history, _request_body
from opportunity.models import KST, MarketLeg, PairSnapshot
from tests.helpers import config


DAY = datetime(2026, 11, 9, 9, 0, tzinfo=KST)
NOW = DAY + timedelta(hours=1, minutes=10, seconds=30)
SYMBOLS = ("TEST_NAVER", "TEST_INDEX")


def fixture(*, label="start", count=8, day=DAY, constant=False, reference_start=2):
    records = {symbol: [] for symbol in SYMBOLS}
    references = []
    for i in range(count):
        end = day + timedelta(minutes=i + 1)
        stamp = end - timedelta(minutes=1) if label == "start" else end
        legs = []
        for j, symbol in enumerate(SYMBOLS):
            close = (190000 if j == 0 else 790) + (0 if constant else i * (100 if j == 0 else 0.2))
            volume = 100 + i * 13 + j * 7
            records[symbol].append({"occurs1_ref_dt": stamp.strftime("%Y%m%d"),
                                    "occurs1_exch_tm": stamp.strftime("%H%M%S"),
                                    "occurs1_close_pric": str(close), "occurs1_cum_trd_qty": str(volume)})
            legs.append(MarketLeg(symbol, end, close, volume))
        references.append(PairSnapshot(end + timedelta(seconds=3), "live_market",
                                       "NH_DOMESTIC_DEMO_WS", *legs))
    return records, references[reference_start:reference_start + 4]


def response(symbol, rows, cursor="99999999"):
    return {"sym": symbol, "nrec": str(len(rows)), "Occurs1": deepcopy(rows), "nxt_key": cursor}


class FakeHTTP:
    def __init__(self, records=None, handler=None):
        self.records = records or {}
        self.handler = handler
        self.requests = []

    def fetch_chart(self, body, token):
        self.requests.append(deepcopy(body))
        if self.handler:
            return self.handler(body)
        rows = [row for row in self.records.get(body["sym"], [])
                if row["occurs1_ref_dt"] == body["inq_strt_dt"]]
        return response(body["sym"], rows)


class HistoryTests(unittest.TestCase):
    def run_history(self, http, refs, **kwargs):
        return prepare_history(config(beta_window=3, baseline_window=3), "test-token", refs,
                               now=NOW, http=http, clock=lambda: NOW + timedelta(seconds=3), **kwargs)

    def test_start_labels_and_per_bar_volume_are_verified_before_conversion(self):
        raw, refs = fixture()
        http = FakeHTTP(raw)
        rows, report = self.run_history(http, refs)
        self.assertEqual(report["status"], "ready")
        self.assertEqual(report["time_label"], "start")
        self.assertEqual(report["label_shift_seconds"], 60)
        self.assertEqual(report["return_samples"], 7)
        self.assertEqual(len(http.requests), 2)
        self.assertEqual(rows[0].naver.bar_end, DAY + timedelta(minutes=1))
        self.assertEqual(rows[1].naver.volume, 113)  # 거래량을 다시 차분하지 않는다.
        self.assertEqual(rows[0].observed_at, NOW + timedelta(seconds=3))
        self.assertEqual(rows[0].data_kind, "recorded_market")
        self.assertEqual(rows[0].source, SOURCE)
        self.assertIsNone(rows[0].naver.bid)
        self.assertEqual(report["raw_chart_rows"][SYMBOLS[0]][0]["label_time"], DAY.isoformat())
        self.assertTrue(all(r["nght_tp"] == "1" and r["dcnt"] == "1" and r["cidx_yn"] == "0"
                            and r["fut_cidx_exp_mod"] == "0" for r in http.requests))

    def test_end_labels_have_no_shift(self):
        raw, refs = fixture(label="end")
        rows, report = self.run_history(FakeHTTP(raw), refs)
        self.assertEqual(report["time_label"], "end")
        self.assertEqual(report["label_shift_seconds"], 0)
        self.assertEqual(rows[0].naver.bar_end, DAY + timedelta(minutes=1))

    def test_quote_refresh_duplicates_do_not_inflate_reference_sample_count(self):
        raw, refs = fixture()
        rows, report = self.run_history(FakeHTTP(raw), refs * 100)
        self.assertTrue(rows)
        self.assertEqual(report["reference_bars"], 4)

    def test_wrong_close_or_volume_prevents_seeding(self):
        for field in ("occurs1_close_pric", "occurs1_cum_trd_qty"):
            with self.subTest(field=field):
                raw, refs = fixture()
                raw[SYMBOLS[0]][3][field] = "999999"
                rows, report = self.run_history(FakeHTTP(raw), refs)
                self.assertEqual(rows, [])
                self.assertEqual(report["reason"], "chart_reference_mismatch")

    def test_ambiguous_time_labels_fail_closed(self):
        raw, refs = fixture(constant=True)
        for symbol in SYMBOLS:
            for row in raw[symbol]:
                row["occurs1_cum_trd_qty"] = "100"
        refs = [replace(row, naver=replace(row.naver, volume=100), index=replace(row.index, volume=100)) for row in refs]
        rows, report = self.run_history(FakeHTTP(raw), refs)
        self.assertEqual(rows, [])
        self.assertEqual(report["reason"], "ambiguous_chart_time_label")

    def test_synthetic_and_other_provider_references_are_rejected_before_requests(self):
        raw, refs = fixture()
        for bad in (replace(refs[0], data_kind="synthetic"), replace(refs[0], source="OTHER")):
            http = FakeHTTP(raw)
            rows, report = self.run_history(http, [bad, *refs[1:]])
            self.assertEqual(rows, [])
            self.assertEqual(report["reason"], "invalid_reference_provenance")
            self.assertEqual(http.requests, [])

    def test_future_reference_and_conflicting_duplicate_are_rejected(self):
        raw, refs = fixture()
        rows, report = self.run_history(FakeHTTP(raw), [replace(refs[0], observed_at=NOW + timedelta(seconds=1)), *refs[1:]])
        self.assertEqual(report["reason"], "future_reference")
        rows, report = self.run_history(FakeHTTP(raw), [*refs, replace(refs[0], naver=replace(refs[0].naver, close=123))])
        self.assertEqual(report["reason"], "conflicting_reference_bars")

    def test_missing_overlap_is_bounded_and_returns_no_rows(self):
        raw, refs = fixture()
        for symbol in SYMBOLS:
            raw[symbol] = raw[symbol][:2]
        http = FakeHTTP(raw)
        rows, report = self.run_history(http, refs, lookback_days=1)
        self.assertEqual(rows, [])
        self.assertEqual(report["reason"], "insufficient_reference_overlap")
        self.assertEqual(len(http.requests), 4)  # 최초 두 조회 + 종목별 참조 시간창 1회.
        self.assertTrue(all(body["inq_strt_dt"] == "20261109" for body in http.requests))

    def test_day_cursor_is_not_followed_when_first_page_is_sufficient(self):
        raw, refs = fixture()
        http = FakeHTTP(handler=lambda body: response(body["sym"], raw[body["sym"]], "20261109090000"))
        rows, report = self.run_history(http, refs)
        self.assertEqual(len(rows), 8)
        self.assertEqual(report["duplicate_pages"], 0)
        self.assertEqual(len(http.requests), 2)
        self.assertTrue(all(body["nxt_key"] == "99999999" for body in http.requests))

    def test_page_limit_is_hard_bound(self):
        raw, refs = fixture()
        count = {symbol: 0 for symbol in SYMBOLS}
        def handler(body):
            symbol = body["sym"]
            i = count[symbol]
            count[symbol] += 1
            return response(symbol, raw[symbol][i:i + 1], str(20261109090000 + i))
        http = FakeHTTP(handler=handler)
        rows, report = self.run_history(http, refs, lookback_days=1, max_pages_per_day=2)
        self.assertEqual(rows, [])
        self.assertEqual(len(http.requests), 4)
        self.assertTrue(all(q["pages"] == 1 for q in report["queries"] if q["purpose"] == "day"))
        self.assertTrue(all(q["pages"] == 1 for q in report["queries"] if q["purpose"] == "reference"))

    def test_conflicting_repeated_bar_is_not_silently_overwritten(self):
        raw, refs = fixture()
        def handler(body):
            payload = deepcopy(raw[body["sym"]])
            if body["sym"] == SYMBOLS[1]:
                if body["strt_tm"] == "090000":
                    payload = payload[:3]
                else:
                    payload[2]["occurs1_close_pric"] = "123"
            return response(body["sym"], payload, "20261109090000")
        rows, report = self.run_history(FakeHTTP(handler=handler), refs)
        self.assertEqual(rows, [])
        self.assertEqual(report["reason"], "conflicting_chart_rows")
        self.assertEqual(report["conflicting_rows"], 1)

    def test_unfinished_future_wrong_date_and_outside_session_rows_are_filtered(self):
        raw, refs = fixture()
        for symbol in SYMBOLS:
            template = raw[symbol][0]
            for stamp, day in (("101000", "20261109"), ("101100", "20261109"),
                               ("084500", "20261109"), ("090000", "20261108")):
                raw[symbol].append({**template, "occurs1_ref_dt": day, "occurs1_exch_tm": stamp})
        # 일부 서버가 요청 날짜 밖 자료를 돌려줘도 로컬에서 차단한다.
        http = FakeHTTP(handler=lambda body: response(body["sym"], raw[body["sym"]]))
        rows, report = self.run_history(http, refs)
        self.assertEqual(len(rows), 8)
        self.assertEqual(report["provisional_unfinished_rows"], 2)
        self.assertEqual(report["future_rows"], 2)
        self.assertEqual(report["outside_date_rows"], 2)
        self.assertEqual(report["outside_session_rows"], 2)

    def test_missing_one_leg_and_zero_volume_are_not_forward_filled(self):
        raw, refs = fixture()
        raw[SYMBOLS[0]][0]["occurs1_cum_trd_qty"] = "0"
        raw[SYMBOLS[1]] = raw[SYMBOLS[1]][1:]
        rows, report = self.run_history(FakeHTTP(raw), refs)
        self.assertEqual(len(rows), 7)
        self.assertEqual(report["empty_volume_rows"], 1)
        self.assertEqual(rows[0].naver.bar_end, DAY + timedelta(minutes=2))

    def test_reference_day_is_queried_first_without_unrelated_dates(self):
        friday = DAY - timedelta(days=3)
        raw, refs = fixture(day=friday)
        http = FakeHTTP(raw)
        rows, report = self.run_history(http, refs, lookback_days=4)
        self.assertEqual(len(rows), 8)
        self.assertEqual(len(http.requests), 2)
        self.assertEqual({r["inq_strt_dt"] for r in http.requests}, {"20261106"})

    def test_oldest_25_rows_can_be_recovered_with_reference_and_fill_windows(self):
        raw, refs = fixture(count=85, reference_start=60)
        def handler(body):
            rows = raw[body["sym"]]
            if body["strt_tm"] == "090000" and body["ed_tm"] == "154500":
                rows = rows[:72 if body["sym"] == SYMBOLS[0] else 25]
            else:
                rows = [row for row in rows if body["strt_tm"] <= row["occurs1_exch_tm"] <= body["ed_tm"]]
            return response(body["sym"], rows)
        http = FakeHTTP(handler=handler)
        rows, report = prepare_history(config(beta_window=60, baseline_window=60), "test-token", refs,
                                      now=NOW, http=http, clock=lambda: NOW + timedelta(seconds=3))
        self.assertEqual(report["status"], "ready")
        self.assertGreaterEqual(report["return_samples"], 60)
        self.assertGreaterEqual(len(rows), 61)
        self.assertEqual(report["time_label"], "start")
        self.assertTrue(any(q["purpose"] == "reference" for q in report["queries"]))
        self.assertTrue(any(q["purpose"] == "fill" for q in report["queries"]))
        self.assertTrue(all(body["inq_strt_dt"] == "20261109" for body in http.requests))
        self.assertLessEqual(len(http.requests), 20)
        for query in report["queries"]:
            for attempt in query["attempts"]:
                self.assertIn("elapsed_ms", attempt)
                self.assertIn("first_returned_label", attempt)
                self.assertIn("last_returned_label", attempt)

    def test_ignored_reference_window_is_not_retried_on_unrelated_previous_days(self):
        raw, refs = fixture(count=85, reference_start=60)
        http = FakeHTTP(handler=lambda body: response(body["sym"], raw[body["sym"]][:72 if body["sym"] == SYMBOLS[0] else 25]))
        rows, report = self.run_history(http, refs)
        self.assertEqual(rows, [])
        self.assertEqual(report["reason"], "insufficient_reference_overlap")
        self.assertEqual(len(http.requests), 3)
        self.assertEqual(report["ignored_time_windows"], 1)
        self.assertEqual(report["outside_time_rows"], 25)
        self.assertTrue(all(body["inq_strt_dt"] == "20261109" for body in http.requests))

    def test_timeout_on_older_day_preserves_verified_partial_history(self):
        raw, refs = fixture(count=70)
        def handler(body):
            if body["inq_strt_dt"] != "20261109":
                raise DiagnosticFailure("timeout")
            return response(body["sym"], raw[body["sym"]])
        http = FakeHTTP(handler=handler)
        rows, report = prepare_history(config(beta_window=100, baseline_window=100), "test-token", refs,
                                      now=NOW, http=http, clock=lambda: NOW + timedelta(seconds=3))
        self.assertEqual(report["status"], "partial")
        self.assertEqual(report["reason"], "history_timeout")
        self.assertEqual(len(rows), 70)
        self.assertEqual(report["time_label"], "start")
        failed = report["queries"][-1]
        self.assertEqual(failed["error"], "history_timeout")
        self.assertEqual(failed["stop_reason"], "request_failed")
        self.assertEqual(failed["attempts"][-1]["error"], "history_timeout")

    def test_request_budget_preserves_only_already_verified_history(self):
        raw, refs = fixture()
        http = FakeHTTP(raw)
        with patch("opportunity.history.MAX_HISTORY_REQUESTS", 4):
            rows, report = prepare_history(config(beta_window=100, baseline_window=100), "test-token", refs,
                                          now=NOW, http=http, clock=lambda: NOW + timedelta(seconds=3))
        self.assertEqual(report["status"], "partial")
        self.assertEqual(report["reason"], "history_request_limit")
        self.assertEqual(len(rows), 8)
        self.assertEqual(len(http.requests), 4)

    def test_invalid_later_response_does_not_retain_previously_verified_rows(self):
        raw, refs = fixture(count=70)
        def handler(body):
            if body["inq_strt_dt"] != "20261109":
                return response("WRONG_SYMBOL", [])
            return response(body["sym"], raw[body["sym"]])
        rows, report = prepare_history(config(beta_window=100, baseline_window=100), "test-token", refs,
                                      now=NOW, http=FakeHTTP(handler=handler), clock=lambda: NOW + timedelta(seconds=3))
        self.assertEqual(rows, [])
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["reason"], "chart_symbol_mismatch")

    def test_timeout_cannot_skip_revalidation_of_newly_added_reference_rows(self):
        raw, refs = fixture(count=70)
        older, older_refs = fixture(day=DAY - timedelta(days=3))
        older[SYMBOLS[0]][3]["occurs1_close_pric"] = "123"
        def handler(body):
            if body["inq_strt_dt"] == "20261109":
                return response(body["sym"], raw[body["sym"]])
            if body["sym"] == SYMBOLS[1]:
                raise DiagnosticFailure("timeout")
            return response(body["sym"], older[body["sym"]])
        rows, report = prepare_history(config(beta_window=100, baseline_window=100), "test-token",
                                      [*refs, *older_refs], now=NOW, http=FakeHTTP(handler=handler),
                                      clock=lambda: NOW + timedelta(seconds=3))
        self.assertEqual(rows, [])
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["reason"], "chart_reference_mismatch")
        self.assertEqual(report["queries"][-1]["error"], "history_timeout")

    def test_http_adapter_accepts_only_minute_aligned_domestic_day_windows(self):
        http = HistoryHTTP(SYMBOLS)
        http._read = lambda req, limit: json.dumps(response(SYMBOLS[0], [])).encode()
        body = _request_body(SYMBOLS[0], DAY.date(), "99999999", "095900", "100400")
        self.assertEqual(http.fetch_chart(body, "test-token")["sym"], SYMBOLS[0])
        for start, end in (("085900", "100400"), ("095900", "160000"),
                           ("100500", "100400"), ("095930", "100400")):
            with self.subTest(start=start, end=end), self.assertRaises(HistoryFailure):
                http.fetch_chart({**body, "strt_tm": start, "ed_tm": end}, "test-token")

    def test_bad_relationship_does_not_trigger_search_for_a_better_beta(self):
        raw, refs = fixture(constant=True)
        http = FakeHTTP(raw)
        rows, report = self.run_history(http, refs)
        self.assertEqual(len(rows), 8)
        self.assertEqual(len(http.requests), 2)
        self.assertTrue(report["sufficient_samples"])

    def test_too_few_return_samples_returns_valid_partial_history(self):
        raw, refs = fixture(count=6)
        cfg = config(beta_window=20, baseline_window=20)
        rows, report = prepare_history(cfg, "test-token", refs, now=NOW, http=FakeHTTP(raw),
                                      clock=lambda: NOW + timedelta(seconds=2), lookback_days=1)
        self.assertEqual(report["status"], "partial")
        self.assertEqual(len(rows), 6)
        self.assertEqual(report["return_samples"], 5)

    def test_server_errors_wrong_symbol_and_bad_numbers_are_safe(self):
        raw, refs = fixture()
        secret = "test-private-token-in-exception"
        def throwing(body):
            raise RuntimeError("https://private?access_key=" + secret)
        for handler, expected in (
            (throwing, "history_fetch_failed"),
            (lambda body: {"errorMessage": secret}, "chart_server_error"),
            (lambda body: response("WRONG", []), "chart_symbol_mismatch"),
            (lambda body: response(body["sym"], [{**raw[body["sym"]][0], "occurs1_close_pric": secret}]), "invalid_chart_number"),
        ):
            with self.subTest(expected=expected):
                rows, report = self.run_history(FakeHTTP(handler=handler), refs)
                self.assertEqual(rows, [])
                self.assertEqual(report["reason"], expected)
                self.assertNotIn(secret, json.dumps(report))

    def test_http_adapter_rejects_non_chart_requests_without_connecting(self):
        http = HistoryHTTP(SYMBOLS)
        with self.assertRaises(HistoryFailure):
            http.fetch_chart({"path": "/trade/v1/domestic/order"}, "test-token")

    def test_history_http_spaces_request_starts_without_polling_or_real_sleep(self):
        class Clock:
            now = 0.0
            waits = []
            def __call__(self):
                return self.now
            def sleep(self, seconds):
                self.waits.append(seconds)
                self.now += seconds
        clock = Clock()
        http = HistoryHTTP(SYMBOLS, clock=clock, sleep=clock.sleep)
        starts = []
        def read(req, limit):
            starts.append(clock.now)
            clock.now += 0.05
            return json.dumps(response(SYMBOLS[0], [])).encode()
        http._read = read
        body = _request_body(SYMBOLS[0], DAY.date(), "99999999")
        for _ in range(3):
            http.fetch_chart(body, "test-token")
        self.assertEqual(starts, [0.0, 0.25, 0.5])
        self.assertEqual(len(clock.waits), 2)
        self.assertEqual(len(starts), 3)

    def test_http_auth_error_records_only_safe_codes_and_is_not_retried(self):
        raw, refs = fixture()
        secret = "private-key-must-not-appear"
        def handler(body):
            raise DiagnosticFailure("http_error", http_status=401, codes={
                "errorCode": "EGW036", "error.code": "EGW023", "error": "invalid_token",
                "message": secret, "err_cd": secret, "unknown": "EAU030"})
        http = FakeHTTP(handler=handler)
        rows, report = self.run_history(http, refs)
        expected = {"errorCode": "EGW036", "error.code": "EGW023", "error": "invalid_token"}
        self.assertEqual(rows, [])
        self.assertEqual(len(http.requests), 1)
        self.assertEqual(report["http_status"], 401)
        self.assertEqual(report["api_error_codes"], expected)
        self.assertEqual(report["queries"][0]["attempts"][0]["api_error_codes"], expected)
        self.assertNotIn(secret, json.dumps(report))

    def test_empty_and_mismatched_response_shapes_are_recorded_without_relaxing_validation(self):
        raw, refs = fixture()
        cases = (
            ({"nrec": "0"}, False, "null", 0, None, "chart_count_mismatch"),
            ({"nrec": "0", "Occurs1": None}, True, "null", 0, None, "chart_count_mismatch"),
            ({"nrec": "0", "Occurs1": []}, True, "array", 0, 0, "insufficient_reference_overlap"),
            ({"nrec": "1"}, False, "null", 1, None, "chart_count_mismatch"),
            ({"nrec": "2", "Occurs1": [raw[SYMBOLS[0]][0]]}, True, "array", 2, 1, "chart_count_mismatch"),
            ({"nrec": True, "Occurs1": []}, True, "array", None, 0, "chart_count_mismatch"),
            ({"nrec": "0", "Occurs1": {}}, True, "object", 0, None, "chart_count_mismatch"),
        )
        for payload, present, row_type, declared, actual, reason in cases:
            with self.subTest(payload=payload):
                http = FakeHTTP(handler=lambda body: {"sym": body["sym"], "nxt_key": "99999999", **payload})
                rows, report = self.run_history(http, refs)
                self.assertEqual(rows, [])
                self.assertEqual(report["reason"], reason)
                shape = report["queries"][0]["attempts"][0]["response_shape"]
                self.assertEqual(shape["occurs1_present"], present)
                self.assertEqual(shape["occurs1_type"], row_type)
                self.assertEqual(shape.get("declared_count"), declared)
                self.assertEqual(shape.get("actual_rows"), actual)
                self.assertTrue(shape["symbol_matches"])

    def test_response_shape_never_records_arbitrary_field_values(self):
        _, refs = fixture()
        secret = "private-key-and-token-in-response"
        payload = {"sym": secret, "nrec": secret, "Occurs1": {"secret": secret}, "extra": secret}
        rows, report = self.run_history(FakeHTTP(handler=lambda body: payload), refs)
        self.assertEqual(rows, [])
        self.assertEqual(report["reason"], "chart_symbol_mismatch")
        shape = report["queries"][0]["attempts"][0]["response_shape"]
        self.assertEqual(shape["nrec_type"], "string")
        self.assertEqual(shape["occurs1_type"], "object")
        self.assertFalse(shape["symbol_matches"])
        self.assertNotIn("declared_count", shape)
        self.assertNotIn(secret, json.dumps(report))


if __name__ == "__main__":
    unittest.main()
