"""가짜 HTTP로 일회성 API 진단을 검사한다. 실제 인증 파일과 서버는 사용하지 않는다."""
import gzip
import io
import json
from dataclasses import replace
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib import error

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from opportunity.diagnostics import (
    DiagnosticFailure, MASTER_URL, MINI_PATH, NoRedirect, PRODUCT_PATH,
    ReadOnlyHTTP, check_api, save_report, HTTP_ERROR_BODY_LIMIT,
)
from tests.helpers import config as engine_config


class FakeHTTP:
    def __init__(self):
        self.calls = []
        self.product = {"nrec": "2", "Occurs1": [
            {"occurs1_dtl_cd_ko_nm": "NAVER FAKE_ACCESS_TOKEN", "occurs1_mltplr": "10", "unknown": "PRIVATE_DATA"},
            {"occurs1_dtl_cd_ko_nm": "미니 코스피", "occurs1_mltplr": "50000", "occurs1_tick_val": "0.02"},
        ]}
        self.mini = {"nrec": "1", "Occurs1": [
            {"occurs1_sym_exch": "TEST_MINI", "occurs1_exp_mon": "26/12",
             "occurs1_last_pric": "400.1", "unknown": "PRIVATE_DATA"},
        ]}

    def auth(self, method, path, body=None, token=None):
        self.calls.append((method, path))
        return {"access_token": "FAKE_ACCESS_TOKEN"} if method == "POST" else {"access_key": "FAKE_SOCKET_KEY"}

    def market(self, path, body, token):
        self.calls.append(("POST", path))
        return self.product if path == PRODUCT_PATH else self.mini

    def master(self):
        self.calls.append(("GET", MASTER_URL))
        return "other public line\nNAVER 035420 PUBLIC_MASTER_ROW\n네이버 PUBLIC_KOREAN_ROW"


class Response:
    def __init__(self, raw):
        self.raw = raw

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def getcode(self):
        return 200

    def read(self, limit):
        return self.raw[:limit]


class DiagnosticsTests(unittest.TestCase):
    def http_failure(self, body, *, token="FAKE_ACCESS_TOKEN"):
        stream = io.BytesIO(body)
        failure = error.HTTPError("https://private/?access_key=PRIVATE_KEY", 401,
                                  "PRIVATE_EXCEPTION_MESSAGE", {}, stream)
        with patch("opportunity.diagnostics.request.build_opener") as factory:
            factory.return_value.open.side_effect = failure
            with self.assertRaises(DiagnosticFailure) as caught:
                ReadOnlyHTTP().market(MINI_PATH, {"prd": "05"}, token)
        self.assertTrue(stream.closed)
        self.assertEqual(caught.exception.http_status, 401)
        return caught.exception

    def test_http_401_preserves_only_official_error_code_fields(self):
        body = {"errorCode": "EGW036", "errorStatus": 401,
                "errorMessage": "PRIVATE_TOKEN PRIVATE_KEY", "errorPath": "https://private/"}
        failure = self.http_failure(json.dumps(body).encode())
        self.assertEqual(failure.codes, {"errorCode": "EGW036"})
        self.assertEqual(str(failure), "http_error")
        nested = self.http_failure(json.dumps({"error": {"code": "EG047", "message": "PRIVATE_TOKEN"}}).encode())
        self.assertEqual(nested.codes, {"error.code": "EG047"})

    def test_http_oauth_error_enum_is_retained_without_description(self):
        failure = self.http_failure(json.dumps({"error": "invalid_token", "error_description": "expired PRIVATE_TOKEN"}).encode())
        self.assertEqual(failure.codes, {"error": "invalid_token"})
        unknown = self.http_failure(json.dumps({"error": "invalid_token PRIVATE_TOKEN"}).encode())
        self.assertEqual(unknown.codes, {})

    def test_http_error_rejects_credentials_and_arbitrary_code_strings(self):
        failure = self.http_failure(json.dumps({
            "code": "FAKE_ACCESS_TOKEN", "errorCode": "EGW036 PRIVATE_TOKEN",
            "error_code": "https://private/?access_key=PRIVATE_KEY", "msg_cd": "A" * 10000,
            "rt_cd": True, "message": "PRIVATE_TOKEN", "error": ["PRIVATE_TOKEN"],
        }).encode())
        self.assertEqual(failure.codes, {})
        # 인증값이 우연히 코드 형식과 같아도 응답에 다시 노출하지 않는다.
        echoed = self.http_failure(b'{"errorCode":"EGW036"}', token="EGW036")
        self.assertEqual(echoed.codes, {})

    def test_http_error_invalid_or_oversized_json_keeps_status_and_closes_stream(self):
        self.assertEqual(self.http_failure(b"<html>PRIVATE_TOKEN</html>").codes, {})
        body = json.dumps({"errorCode": "EGW036", "message": "x" * (HTTP_ERROR_BODY_LIMIT + 10)}).encode()
        class BoundedStream(io.BytesIO):
            def read(self, size=-1):
                self.requested = size
                return super().read(size)
        stream = BoundedStream(body)
        failure = error.HTTPError("https://private/", 401, "PRIVATE", {}, stream)
        with patch("opportunity.diagnostics.request.build_opener") as factory:
            factory.return_value.open.side_effect = failure
            with self.assertRaises(DiagnosticFailure) as caught:
                ReadOnlyHTTP().market(MINI_PATH, {"prd": "05"}, "FAKE_ACCESS_TOKEN")
        self.assertEqual(stream.requested, HTTP_ERROR_BODY_LIMIT)
        self.assertTrue(stream.closed)
        self.assertEqual(caught.exception.http_status, 401)
        self.assertEqual(caught.exception.codes, {})

    def test_http_error_body_read_failure_does_not_hide_original_status(self):
        class BrokenStream(io.BytesIO):
            def read(self, size=-1):
                raise OSError("PRIVATE_TOKEN")
        stream = BrokenStream()
        failure = error.HTTPError("https://private/", 401, "PRIVATE", {}, stream)
        with patch("opportunity.diagnostics.request.build_opener") as factory:
            factory.return_value.open.side_effect = failure
            with self.assertRaises(DiagnosticFailure) as caught:
                ReadOnlyHTTP().market(MINI_PATH, {"prd": "05"}, "FAKE_ACCESS_TOKEN")
        self.assertEqual(caught.exception.http_status, 401)
        self.assertEqual(caught.exception.codes, {})
        self.assertTrue(stream.closed)

    def report(self, http, config=None):
        with TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text("NH_ENV=DEMO\nNH_APP_KEY=FAKE_APP_KEY\nNH_APP_SECRET=FAKE_APP_SECRET\n", encoding="utf-8")
            return check_api(path, transport=http, environ={}, config=config)

    def test_payload_without_status_codes_succeeds_and_secrets_are_not_logged(self):
        http = FakeHTTP()
        report = self.report(http)
        self.assertTrue(report["success"])
        self.assertTrue(report["authentication_succeeded"])
        self.assertTrue(report["websocket_key_issued"])
        self.assertFalse(report["websocket_connection_tested"])
        self.assertEqual(report["orders_sent"], 0)
        self.assertEqual(report["mini_futures"][0]["occurs1_exp_mon"], "26/12")
        self.assertEqual(report["mini_product_details"][0]["occurs1_mltplr"], "50000")
        self.assertEqual(report["stock_master_matches"]["match_count"], 2)
        self.assertEqual(report["stock_product_details"], report["naver_product_details"])
        self.assertEqual(report["selected_stock"]["name"], "NAVER")
        self.assertEqual(report["selected_stock"]["selection_source"], "legacy_default")
        self.assertFalse(report["stock_master_matches"]["symbols_auto_selected"])
        self.assertEqual(len(http.calls), 5)
        encoded = json.dumps(report)
        for forbidden in ("FAKE_ACCESS_TOKEN", "FAKE_SOCKET_KEY", "FAKE_APP_KEY", "FAKE_APP_SECRET", "PRIVATE_DATA"):
            self.assertNotIn(forbidden, encoded)
        with TemporaryDirectory() as directory:
            saved = save_report(report, Path(directory))
            self.assertEqual([p.name for p in saved.iterdir()], ["report.json"])

    def test_selected_samsung_and_hynix_filter_products_and_public_master(self):
        cases = (("삼성전자", "005930", "A116B000"),
                 ("SK하이닉스", "000660", "A506B000"))
        for name, underlying_symbol, symbol in cases:
            with self.subTest(name=name):
                http, base = FakeHTTP(), engine_config()
                http.product = {"nrec": "4", "Occurs1": [
                    {"occurs1_dtl_cd_ko_nm": "NAVER", "occurs1_mltplr": "10"},
                    {"occurs1_dtl_cd_ko_nm": "삼성전자 005930", "occurs1_mltplr": "10"},
                    {"occurs1_dtl_cd_ko_nm": "SK 하이닉스 000660", "occurs1_mltplr": "10"},
                    {"occurs1_dtl_cd_ko_nm": "미니 코스피", "occurs1_mltplr": "50000"},
                ]}
                def master():
                    http.calls.append(("GET", MASTER_URL))
                    return "NAVER 035420\n삼성전자 005930\nSK 하이닉스 000660"
                http.master = master
                cfg = replace(base, naver=replace(base.naver, name=f"{name} 주식선물 2026-11",
                              symbol=symbol, underlying_name=name, contract_month="2026-11",
                              expiry_date="2026-11-12"))
                report = self.report(http, cfg)
                self.assertTrue(report["success"])
                self.assertEqual(len(report["stock_product_details"]), 1)
                self.assertIn(underlying_symbol, report["stock_product_details"][0]["occurs1_dtl_cd_ko_nm"])
                self.assertEqual(report["naver_product_details"], [])
                self.assertEqual(report["stock_master_matches"]["match_count"], 1)
                self.assertIn(underlying_symbol, report["stock_master_matches"]["rows"][0])
                self.assertEqual(report["selected_stock"]["name"], name)
                self.assertEqual(report["selected_stock"]["configured_symbol"], symbol)
                self.assertEqual(report["selected_stock"]["expiry_date"], "2026-11-12")
                self.assertFalse(report["selected_stock"]["identity_verified"])
                self.assertFalse(report["stock_master_matches"]["symbols_auto_selected"])
                self.assertEqual(len(http.calls), 5)
                self.assertEqual(report["orders_sent"], 0)

    def test_company_selection_uses_underlying_name_then_display_name(self):
        base = engine_config()
        http = FakeHTTP()
        http.product["Occurs1"][0]["occurs1_dtl_cd_ko_nm"] = "삼성전자"
        for underlying_name, display_name in (("삼성전자", "선택한 주식선물"),
                                              (None, "삼성전자 주식선물 2026-11")):
            with self.subTest(underlying_name=underlying_name):
                cfg = replace(base, naver=replace(base.naver, underlying_name=underlying_name,
                                                  name=display_name))
                report = self.report(http, cfg)
                self.assertEqual(report["selected_stock"]["name"], "삼성전자")
                self.assertEqual(len(report["stock_product_details"]), 1)

    def test_unsupported_or_ambiguous_company_does_not_query_http(self):
        base = engine_config()
        for name in ("다른 회사", "삼성전자와 SK하이닉스"):
            with self.subTest(name=name):
                http = FakeHTTP()
                cfg = replace(base, naver=replace(base.naver, underlying_name=name))
                with self.assertRaises(ValueError):
                    self.report(http, cfg)
                self.assertEqual(http.calls, [])

    def test_explicit_server_error_identifies_stage_without_server_message(self):
        http = FakeHTTP()
        http.product = {"rt_cd": "1", "msg_cd": "ERR123", "msg": "PRIVATE_SERVER_MESSAGE", "Occurs1": [], "nrec": "0"}
        report = self.report(http)
        self.assertFalse(report["success"])
        self.assertEqual(report["failed_steps"], ["product_detail"])
        self.assertEqual(len(report["mini_futures"]), 1)
        self.assertNotIn("PRIVATE_SERVER_MESSAGE", json.dumps(report))

    def test_bad_structure_and_authentication_failure_are_distinct(self):
        http = FakeHTTP()
        http.mini = {"nrec": "1", "Occurs1": {"unexpected": "PRIVATE_DATA"}}
        report = self.report(http)
        self.assertEqual(report["failed_steps"], ["mini_futures"])
        http = FakeHTTP()
        def fail_auth(*args, **kwargs):
            raise DiagnosticFailure("http_error", http_status=401)
        http.auth = fail_auth
        report = self.report(http)
        self.assertEqual(report["failed_steps"], ["access_token"])
        self.assertFalse(report["authentication_succeeded"])
        self.assertEqual(http.calls, [("GET", MASTER_URL)])

    def test_key_failure_keeps_token_for_independent_rest_checks(self):
        http = FakeHTTP()
        normal_auth = http.auth
        def auth(method, path, body=None, token=None):
            if method == "GET":
                raise DiagnosticFailure("http_error", http_status=403)
            return normal_auth(method, path, body, token)
        http.auth = auth
        report = self.report(http)
        self.assertTrue(report["authentication_succeeded"])
        self.assertFalse(report["websocket_key_issued"])
        self.assertEqual(report["failed_steps"], ["websocket_key"])
        self.assertEqual(len(report["mini_futures"]), 1)
        self.assertIn(("POST", PRODUCT_PATH), http.calls)
        self.assertIn(("POST", MINI_PATH), http.calls)

    def test_redirect_is_refused_and_error_url_is_discarded(self):
        self.assertIsNone(NoRedirect().redirect_request(None, None, 302, "private", {}, "https://other.invalid"))
        with patch("opportunity.diagnostics.request.build_opener") as factory:
            factory.return_value.open.side_effect = error.HTTPError("https://private/?token=SECRET", 302, "SECRET", {}, None)
            with self.assertRaises(DiagnosticFailure) as caught:
                ReadOnlyHTTP().market(MINI_PATH, {"prd": "05"}, "FAKE_ACCESS_TOKEN")
            self.assertIsInstance(factory.call_args.args[0], NoRedirect)
        self.assertEqual(caught.exception.category, "redirect_refused")
        self.assertEqual(caught.exception.http_status, 302)
        self.assertNotIn("SECRET", str(caught.exception))

    def test_public_master_is_decoded_without_authentication_header(self):
        raw = gzip.compress("네이버 035420\n".encode("cp949"))
        with patch("opportunity.diagnostics.request.build_opener") as factory:
            factory.return_value.open.return_value = Response(raw)
            self.assertIn("네이버", ReadOnlyHTTP().master())
            req = factory.return_value.open.call_args.args[0]
            self.assertEqual(req.full_url, MASTER_URL)
            self.assertIsNone(req.get_header("Authorization"))
            self.assertEqual(req.get_method(), "GET")
            self.assertEqual(factory.return_value.open.call_args.kwargs["timeout"], 10)
        with patch("opportunity.diagnostics.request.build_opener") as factory, \
                patch("opportunity.diagnostics.MASTER_TEXT_LIMIT", 2):
            factory.return_value.open.return_value = Response(raw)
            with self.assertRaises(DiagnosticFailure) as caught:
                ReadOnlyHTTP().master()
            self.assertEqual(caught.exception.category, "master_too_large")

    def test_order_paths_and_unapproved_bodies_never_reach_transport(self):
        with patch("opportunity.diagnostics.request.build_opener", side_effect=AssertionError("HTTP 금지")):
            for path, body in (("/trade/v1/domestic/order", {}), (MINI_PATH, {"prd": "guessed"}), (PRODUCT_PATH, {"unexpected": "x"})):
                with self.assertRaises(DiagnosticFailure):
                    ReadOnlyHTTP().market(path, body, "FAKE_ACCESS_TOKEN")
            with self.assertRaises(DiagnosticFailure):
                ReadOnlyHTTP().auth("POST", "/trade/v1/domestic/order", {})

    def test_invalid_environment_stops_before_any_http(self):
        http = FakeHTTP()
        with TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text("NH_ENV=REAL\nNH_APP_KEY=PRIVATE_KEY\n", encoding="utf-8")
            report = check_api(path, transport=http, environ={})
        self.assertEqual(report["failed_steps"], ["environment"])
        self.assertEqual(http.calls, [])
        self.assertNotIn("PRIVATE_KEY", json.dumps(report))


if __name__ == "__main__":
    unittest.main()
