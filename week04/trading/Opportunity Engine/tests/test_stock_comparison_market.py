"""합성 마스터와 시세로 종목 식별·고정 조회 경계를 검사한다."""
from datetime import date
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from opportunity.daily_history import _daily_body
from opportunity.diagnostics import DiagnosticFailure, ReadOnlyHTTP
from opportunity.stock_comparison_market import (
    ComparisonHTTP, PRICE_PATH, discover_stock_contracts, master_name_diagnostics, parse_quote,
)


# 실거래 종목코드 확인 자료가 아니라 파서 경계 검사용 합성 식별자이다.
STOCKS = (("NAVER", "A566B000"), ("삼성전자", "A996B000"), ("SK하이닉스", "A986B000"))
STAMP = "2026-11-09T13:00:00+09:00"


def master_row(name, symbol, *, month="202611", expiry="20261112", **overrides):
    fields = ["6", "F", "1", "S99", expiry, "day", "", "STKFBASE", symbol, symbol,
              f"{name} F {month} ( 10)", f"{name} F {month} ( 10)", "100", "90", "0",
              "004", "0", "10", "4", "Y", "0", "0", symbol, "ABC", "01", "99"]
    for index, value in overrides.items():
        fields[int(index)] = value
    return ";".join(fields)


def contracts():
    return discover_stock_contracts("\n".join(master_row(*item) for item in STOCKS), "2026-11")


def quote(contract):
    return {"sym_exch": contract["symbol"], "sym_nm": f'{contract["name"]} F 202611 (10)',
            "lst_trd_dt": "20261112", "last_pric": "100000", "ask_pric": "100100",
            "bid_pric": "100000", "trd_qty": "123", "pd_trd_qty": "200", "opint": "1000", "mltplr": "10"}


class StockComparisonMarketTests(unittest.TestCase):
    def test_same_month_exact_names_and_identical_duplicates(self):
        rows = [master_row(*item) for item in reversed(STOCKS)]
        rows += [rows[0], master_row("삼성전자우", "A976B000"),
                 master_row("NAVER", "A566C000", month="202612", expiry="20261210")]
        result = discover_stock_contracts("\n".join(rows), "2026-11")
        self.assertEqual([item["name"] for item in result], [item[0] for item in STOCKS])
        self.assertEqual(result[0]["expiry_date"], "2026-11-12")

    def test_preferred_stock_does_not_replace_missing_common_stock(self):
        rows = [master_row(*item) for item in STOCKS if item[0] != "삼성전자"]
        rows += [master_row("삼성전자우", "A976B000")]
        with self.assertRaisesRegex(DiagnosticFailure, "comparison_master_missing_contract"):
            discover_stock_contracts("\n".join(rows), "2026-11")

    def test_conflict_ambiguity_and_schema_mismatches_fail(self):
        base = [master_row(*item) for item in STOCKS]
        bad_rows = [master_row(*STOCKS[0], **{"12": "110"}), master_row("NAVER", "A976B000")]
        for row in bad_rows:
            with self.subTest(row=row), self.assertRaises(DiagnosticFailure):
                discover_stock_contracts("\n".join(base + [row]), "2026-11")
        for overrides in ({"9": "A976B000"}, {"1": "O"}, {"5": "night"}, {"17": "20"},
                          {"4": "20261210"}, {"11": "삼성전자 F 202611 (10)"}):
            with self.subTest(overrides=overrides), self.assertRaises(DiagnosticFailure):
                discover_stock_contracts("\n".join([master_row(*STOCKS[0], **overrides)] + base[1:]), "2026-11")

    def test_hynix_alias_and_whitespace_are_canonical(self):
        rows = [master_row(*item) for item in STOCKS[:2]] + [master_row("하이닉스", STOCKS[2][1])]
        self.assertEqual(discover_stock_contracts("\n".join(rows), "2026-11")[2]["name"], "SK하이닉스")

    def test_secondary_display_names_need_not_use_primary_name_language(self):
        # 영문 보조명은 가능한 형식의 합성 사례이며 실제 실패 행을 재현했다고 주장하지 않는다.
        rows = [master_row(*STOCKS[0]),
                master_row(*STOCKS[1], **{"11": "SAMSUNG ELECTRONICS F 202611 (10)"}),
                master_row(*STOCKS[2], **{"11": "SK HYNIX F 202611"})]
        selected = discover_stock_contracts("\n".join(rows), "2026-11")
        self.assertEqual([item["symbol"] for item in selected], [item[1] for item in STOCKS])

    def test_multiplier_comes_from_separate_field_when_name_omits_it(self):
        for primary, secondary in (("NAVER F 202611", "NAVER F 202611"),
                                   ("NAVER F 202611", "NAVER F 202611 (10)"),
                                   ("NAVER F 202611 (10)", "NAVER F 202611")):
            with self.subTest(primary=primary, secondary=secondary):
                rows = [master_row(*STOCKS[0], **{"10": primary, "11": secondary})]
                rows += [master_row(*item) for item in STOCKS[1:]]
                self.assertEqual(discover_stock_contracts("\n".join(rows), "2026-11")[0]["master_multiplier"], 10)

    def test_secondary_conflicts_and_invalid_explicit_multiplier_still_fail(self):
        changes = ({"11": "SAMSUNG F 202612 (10)"},
                   {"11": "SAMSUNG F 202611 (20)"},
                   {"11": "SAMSUNG F 202611 (0)"},
                   {"10": "NAVER F 202611 (0)"},
                   {"10": "NAVER F 202611", "17": ""},
                   {"10": "NAVER F 202611", "11": "삼성전자 F 202611"})
        for overrides in changes:
            with self.subTest(overrides=overrides), self.assertRaises(DiagnosticFailure):
                rows = [master_row(*STOCKS[0], **overrides)] + [master_row(*item) for item in STOCKS[1:]]
                discover_stock_contracts("\n".join(rows), "2026-11")

    def test_diagnostics_include_bounded_public_fields_before_parse_failure(self):
        row = master_row(*STOCKS[0], **{"11": "NAVER F 202612", "12": "unselected-value"})
        raw = "\n".join([row] * 30 + [master_row("삼성전자우", "A976B000")])
        details = master_name_diagnostics(raw, "2026-11")
        self.assertEqual(details["matched_rows"], 30)
        self.assertEqual(len(details["rows"]), 24)
        self.assertTrue(details["truncated"])
        self.assertEqual(details["rows"][0]["field_count"], 26)
        self.assertEqual(details["rows"][0]["secondary_name"], "NAVER F 202612")
        self.assertNotIn("unselected-value", json.dumps(details))
        self.assertNotIn("삼성전자우", json.dumps(details, ensure_ascii=False))
        self.assertRaises(DiagnosticFailure, discover_stock_contracts, raw, "2026-11")

    def test_valid_quote_only_serializes_known_public_fields(self):
        contract = contracts()[0]
        raw = quote(contract)
        raw["private_unexpected"] = "do-not-echo"
        result = parse_quote(raw, contract, collected_at=STAMP)
        self.assertEqual(result["status"], "available")
        self.assertTrue(result["identity_verified"])
        self.assertFalse(result["freshness_verified"])
        self.assertEqual(result["notional_krw"], 1000000)
        self.assertAlmostEqual(result["bid_ask_spread_bps"], 100 / 100050 * 10000)
        self.assertNotIn("do-not-echo", json.dumps(result))

    def test_quote_identity_and_multiplier_mismatch_fail(self):
        contract = contracts()[0]
        for changes in ({"sym_exch": "A976B000"}, {"sym_exch": ""}, {"lst_trd_dt": "20261113"},
                        {"lst_trd_dt": None}, {"sym_nm": "삼성전자 F 202611 (10)"},
                        {"sym_nm": "NAVER F 202612 (10)"}, {"mltplr": "20"},
                        {"sym_nm": "NAVER F 202611 (20)"}, {"errorCode": "EGW023"}):
            with self.subTest(changes=changes), self.assertRaises(DiagnosticFailure):
                parse_quote({**quote(contract), **changes}, contract, collected_at=STAMP)

    def test_optional_numbers_and_locked_crossed_quotes_are_partial(self):
        contract = contracts()[0]
        raw = {**quote(contract), "last_pric": "NaN", "trd_qty": "1.5", "mltplr": ""}
        result = parse_quote(raw, contract, collected_at=STAMP)
        self.assertEqual(result["status"], "partial")
        for key in ("last_price", "volume", "multiplier", "notional_krw"):
            self.assertIsNone(result[key])
        for ask in ("100000", "99900"):
            result = parse_quote({**quote(contract), "ask_pric": ask}, contract, collected_at=STAMP)
            self.assertIsNone(result["bid_ask_spread_bps"])
            self.assertIn("crossed_or_locked_quote", result["quality_flags"])

    def test_index_requires_mini_name_and_exact_expiry(self):
        contract = {"kind": "index", "name": "미니코스피200", "symbol": "A056B000",
                    "contract_month": "2026-11", "expiry_date": "2026-11-12", "configured_multiplier": 50000}
        for name in ("미니코스피 F 202611", "미니코스피200 F 202611"):
            raw = {**quote(contract), "sym_nm": name, "mltplr": "50000"}
            self.assertTrue(parse_quote(raw, contract, collected_at=STAMP)["identity_verified"])
        with self.assertRaises(DiagnosticFailure):
            parse_quote({**quote(contract), "sym_nm": "코스피 F 202611", "mltplr": "50000"},
                        contract, collected_at=STAMP)

    def test_allowlist_fixed_quote_and_chart_routes_share_spacing(self):
        current = [0.0]
        sleeps = []
        def sleep(seconds):
            sleeps.append(seconds)
            current[0] += seconds
        http = ComparisonHTTP((STOCKS[0][1], "A056B000"), clock=lambda: current[0], sleep=sleep)
        selected = contracts()
        with self.assertRaises(DiagnosticFailure):
            http.fetch_quote(STOCKS[1][1], "fake-token")
        http.allow_compared_symbols(selected, "A056B000")
        with patch.object(ReadOnlyHTTP, "_read", return_value=b"{}") as read:
            http.fetch_quote(STOCKS[1][1], "fake-token")
            req, limit = read.call_args.args
            self.assertTrue(req.full_url.endswith(PRICE_PATH))
            self.assertEqual(json.loads(req.data), {"sym": STOCKS[1][1]})
            self.assertEqual(req.method, "POST")
            http.fetch_chart(_daily_body(STOCKS[2][1], date(2026, 5, 13), date(2026, 11, 8)), "fake-token")
            self.assertEqual(sleeps, [0.25])
            self.assertTrue(read.call_args.args[0].full_url.endswith("/chart-daily"))
        for symbol in ("/order", "A976B000", "https://example.test"):
            with self.assertRaises(DiagnosticFailure):
                http.fetch_quote(symbol, "fake-token")
        with self.assertRaises(DiagnosticFailure):
            http.market("/trade/v1/domestic/order", {}, "fake-token")


if __name__ == "__main__":
    unittest.main()
