"""주식선물 비교 수집의 요청 범위·부분 실패·공통 표본을 실제 접속 없이 검사한다."""
from collections import Counter
from copy import deepcopy
from dataclasses import replace
from datetime import datetime
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from opportunity.diagnostics import DiagnosticFailure
from opportunity.models import Instrument, KST
from opportunity.stock_comparison import (collect_stock_comparison, comparison_markdown,
                                          comparison_summary)
from tests.helpers import config
from tests.test_stock_comparison_analysis import fixture


NOW = datetime(2026, 11, 9, 13, 0, tzinfo=KST)
TOKEN = "private-comparison-token"
# 삼성전자·하이닉스 코드는 테스트 전용이며 실제 거래 종목코드가 아니다.
SYMBOLS = {"NAV": "A566B000", "SAM": "A111B000", "SK": "A112B000", "IDX": "A056B000"}
NAMES = {"NAV": "NAVER", "SAM": "삼성전자", "SK": "SK하이닉스", "IDX": "미니코스피"}


def comparison_config():
    return config(
        naver=Instrument(SYMBOLS["NAV"], "NAVER", multiplier=10, contract_month="2026-11",
                         expiry_date="2026-11-12"),
        index=Instrument(SYMBOLS["IDX"], "미니코스피200", multiplier=50000,
                         contract_month="2026-11", expiry_date="2026-11-12"))


def master_line(name, symbol):
    fields = [""] * 26
    for index, value in {0: "6", 1: "F", 2: "1", 4: "20261112", 5: "day",
                         7: "STKFBASE", 8: symbol, 9: symbol,
                         10: f"{name} F 202611 ( 10)", 11: f"{name} F 202611 ( 10)",
                         17: "10", 22: symbol}.items():
        fields[index] = value
    return ";".join(fields)


class FakeComparisonHTTP:
    def __init__(self):
        self.calls, self.master_calls = [], 0
        self.master_text = "\n".join(master_line(NAMES[key], SYMBOLS[key]) for key in ("NAV", "SAM", "SK"))
        self.quote_failures, self.chart_failures = {}, {}
        self.quotes = {}
        for key, symbol in SYMBOLS.items():
            self.quotes[symbol] = {"sym_exch": symbol, "sym_nm": f"{NAMES[key]} F 202611",
                                   "lst_trd_dt": "20261112", "mltplr": "50000" if key == "IDX" else "10",
                                   "last_pric": "101", "bid_pric": "100", "ask_pric": "102",
                                   "trd_qty": "500", "pd_trd_qty": "1000", "opint": "1500"}
        self.charts = {}
        for key, rows in fixture().items():
            symbol = SYMBOLS[key]
            occurs = [{"occurs1_ref_dt": row["date"].replace("-", ""),
                       "occurs1_close_pric": row["close"],
                       "occurs1_cum_trd_qty": str(row["volume"])} for row in rows]
            self.charts[symbol] = {"sym": symbol, "nght_tp": "1", "nrec": str(len(occurs)),
                                   "nxt_key": "0", "Occurs1": occurs}

    def master(self):
        self.master_calls += 1
        return self.master_text

    def allow_compared_symbols(self, contracts, index_symbol):
        self.allowed_symbols = {item["symbol"] for item in contracts} | {index_symbol}

    def fetch_quote(self, symbol, token):
        assert token == TOKEN and symbol in self.allowed_symbols
        self.calls.append(("quote", symbol))
        if symbol in self.quote_failures:
            raise self.quote_failures[symbol]
        return deepcopy(self.quotes[symbol])

    def fetch_chart(self, body, token):
        symbol = body["sym"]
        assert token == TOKEN and symbol in self.allowed_symbols
        # inq_ed_dt is exclusive on NH chart-daily, so the collector requests through today.
        assert body["inq_ed_dt"] == "20261109" and body["cidx_yn"] == "0"
        self.calls.append(("chart", symbol))
        if symbol in self.chart_failures:
            raise self.chart_failures[symbol]
        return deepcopy(self.charts[symbol])


class StockComparisonCollectionTests(unittest.TestCase):
    def collect(self, http, cfg=None, progress=None):
        return collect_stock_comparison(cfg or comparison_config(), TOKEN, now=NOW,
                                        http=http, clock=lambda: NOW, progress=progress)

    def test_four_quotes_and_four_charts_share_one_index_and_common_sample(self):
        http, cfg = FakeComparisonHTTP(), comparison_config()
        before_config, before_charts = cfg.to_dict(), deepcopy(http.charts)
        result = self.collect(http, cfg)
        self.assertEqual(result["status"], "success")
        self.assertEqual((result["requests"], result["quote_requests"], result["chart_requests"]), (8, 4, 4))
        self.assertEqual(http.master_calls, 1)
        self.assertEqual(Counter(http.calls), Counter((kind, symbol) for kind in ("quote", "chart")
                                                     for symbol in SYMBOLS.values()))
        analysis = result["analysis"]
        self.assertEqual(analysis["common_return_samples"], 35)
        self.assertEqual(analysis["windows"]["30"]["samples"], 30)
        self.assertEqual(analysis["windows"]["60"]["status"], "unavailable")
        for key, beta in (("NAV", 0.2), ("SAM", 1.5), ("SK", -0.7)):
            fit = analysis["all_available"]["fits"][SYMBOLS[key]]
            self.assertAlmostEqual(fit["beta"], beta, places=10)
            self.assertAlmostEqual(fit["r_squared"], 1.0, places=10)
        self.assertEqual(cfg.to_dict(), before_config)
        self.assertEqual(http.charts, before_charts)
        self.assertFalse(result["live_configuration_changed"])
        self.assertFalse(result["calibration_ready"])
        self.assertEqual(result["orders_sent"], 0)
        self.assertEqual(result["fills_generated"], 0)

    def test_auth_and_quota_failures_stop_all_later_requests(self):
        for kind in ("quote", "chart"):
            for status in (401, 403, 429):
                with self.subTest(kind=kind, status=status):
                    http = FakeComparisonHTTP()
                    failures = http.quote_failures if kind == "quote" else http.chart_failures
                    failures[SYMBOLS["SAM"]] = DiagnosticFailure(
                        "http_error", http_status=status, codes={"errorCode": "EGW036", "raw": TOKEN})
                    result = self.collect(http)
                    self.assertEqual(result["stopped_reason"], "http_authorization_or_rate_limit")
                    self.assertEqual(len(http.calls), 3 if kind == "quote" else 4)
                    self.assertEqual(result["quotes"][SYMBOLS["IDX"]]["status"], "not_checked")
                    self.assertEqual(result["analysis"]["status"], "no_common_samples")
                    self.assertNotIn(TOKEN, json.dumps(result))

    def test_samsung_and_hynix_configurations_compare_the_same_three_stocks(self):
        for key in ("SAM", "SK"):
            with self.subTest(selected_stock=NAMES[key]):
                http, base = FakeComparisonHTTP(), comparison_config()
                selected = replace(base.naver, symbol=SYMBOLS[key],
                                   name=f"{NAMES[key]} 주식선물 2026-11")
                cfg = replace(base, naver=selected)
                before = cfg.to_dict()
                result = self.collect(http, cfg)
                self.assertEqual(result["status"], "success")
                self.assertEqual(result["requests"], 8)
                self.assertEqual([item["symbol"] for item in result["stocks"]],
                                 [SYMBOLS[name] for name in ("NAV", "SAM", "SK")])
                self.assertTrue(result["quotes"][selected.symbol]["identity_verified"])
                self.assertEqual(result["analysis"]["common_return_samples"], 35)
                self.assertEqual(cfg.to_dict(), before)

    def test_unknown_selected_stock_or_wrong_multiplier_stops_before_quotes(self):
        base = comparison_config()
        invalid_instruments = (
            replace(base.naver, symbol="A113B000", name="비교 대상 밖 주식선물"),
            replace(base.naver, symbol=SYMBOLS["SAM"], name="삼성전자", multiplier=100),
            replace(base.naver, symbol=SYMBOLS["SK"], name="SK하이닉스", multiplier=100),
        )
        for selected in invalid_instruments:
            with self.subTest(symbol=selected.symbol, multiplier=selected.multiplier):
                http = FakeComparisonHTTP()
                result = self.collect(http, replace(base, naver=selected))
                self.assertEqual(result["stopped_reason"], "contract_discovery_failed")
                self.assertEqual(result["discovery"]["reason"], "configured_contract_mismatch")
                self.assertEqual(result["requests"], 0)
                self.assertEqual(http.calls, [])

    def test_identity_mismatch_skips_only_that_chart_and_blocks_common_fit(self):
        http = FakeComparisonHTTP()
        http.quotes[SYMBOLS["SK"]]["sym_exch"] = SYMBOLS["SAM"]
        result = self.collect(http)
        self.assertEqual(len(http.calls), 7)
        self.assertNotIn(("chart", SYMBOLS["SK"]), http.calls)
        self.assertIn(("chart", SYMBOLS["IDX"]), http.calls)
        self.assertEqual(result["legs"][SYMBOLS["SK"]]["reason"], "contract_identity_unverified")
        self.assertEqual(result["analysis"]["status"], "no_common_samples")
        self.assertEqual(result["status"], "partial")

    def test_master_disagrees_with_config_stops_before_market_requests(self):
        http = FakeComparisonHTTP()
        http.master_text = http.master_text.replace(SYMBOLS["NAV"], "A113B000")
        result = self.collect(http)
        self.assertEqual(result["stopped_reason"], "contract_discovery_failed")
        self.assertEqual(result["discovery"]["reason"], "configured_contract_mismatch")
        self.assertEqual(result["requests"], 0)
        self.assertEqual(http.calls, [])
        self.assertEqual(result["raw_daily_rows"], {})

    def test_name_variants_reach_quotes_but_name_conflicts_keep_diagnostics(self):
        http = FakeComparisonHTTP()
        rows = [line.split(";") for line in http.master_text.splitlines()]
        rows[1][10] = "삼성전자 F 202611"
        rows[1][11] = "SAMSUNG ELECTRONICS F 202611"
        rows[2][11] = "SK HYNIX F 202611 (10)"
        http.master_text = "\n".join(";".join(row) for row in rows)
        result = self.collect(http)
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["requests"], 8)
        self.assertEqual(result["discovery"]["master_fields"]["matched_rows"], 3)
        self.assertNotIn("master_fields", comparison_summary(result)["discovery"])
        self.assertTrue(result["quotes"][SYMBOLS["SAM"]]["identity_verified"])

        rows[1][11] = "SK하이닉스 F 202611 (10)"
        failed_http = FakeComparisonHTTP()
        failed_http.master_text = "\n".join(";".join(row) for row in rows)
        failed = self.collect(failed_http)
        self.assertEqual(failed["discovery"]["reason"], "comparison_master_name_mismatch")
        self.assertEqual(failed_http.calls, [])
        self.assertEqual(comparison_summary(failed)["discovery"]["master_fields"]["rows"][1]["secondary_name"],
                         "SK하이닉스 F 202611 (10)")

    def test_partial_quote_preserves_identity_and_allows_daily_comparison(self):
        http = FakeComparisonHTTP()
        http.quotes[SYMBOLS["SAM"]]["ask_pric"] = ""
        result = self.collect(http)
        quote = result["quotes"][SYMBOLS["SAM"]]
        self.assertEqual(quote["status"], "partial")
        self.assertTrue(quote["identity_verified"])
        self.assertIsNone(quote["bid_ask_spread_bps"])
        self.assertEqual(result["legs"][SYMBOLS["SAM"]]["status"], "available")
        self.assertEqual(result["analysis"]["common_return_samples"], 35)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(len(http.calls), 8)

    def test_unknown_exception_text_and_debug_response_never_enter_outputs(self):
        http, progress = FakeComparisonHTTP(), []
        http.quote_failures[SYMBOLS["SAM"]] = RuntimeError("Bearer " + TOKEN)
        http.chart_failures[SYMBOLS["SK"]] = RuntimeError("https://example.invalid/?token=" + TOKEN)
        http.quotes[SYMBOLS["NAV"]]["debug"] = TOKEN
        http.charts[SYMBOLS["NAV"]]["debug"] = TOKEN
        result = self.collect(http, progress=progress.append)
        output = json.dumps([result, comparison_summary(result), comparison_markdown(result), progress])
        self.assertNotIn(TOKEN, output)
        self.assertNotIn("example.invalid", output)
        self.assertEqual(result["quotes"][SYMBOLS["SAM"]]["reason"], "history_fetch_failed")
        self.assertEqual(result["legs"][SYMBOLS["SK"]]["reason"], "history_fetch_failed")
        self.assertIn(("chart", SYMBOLS["IDX"]), http.calls)

    def test_expired_contract_stops_without_master_or_market_access(self):
        http, cfg = FakeComparisonHTTP(), comparison_config()
        cfg = replace(cfg, naver=replace(cfg.naver, expiry_date="2026-11-06"),
                      index=replace(cfg.index, expiry_date="2026-11-06"))
        result = self.collect(http, cfg)
        self.assertEqual(result["stopped_reason"], "configured_contract_expired")
        self.assertEqual(http.calls, [])
        self.assertEqual(http.master_calls, 0)


if __name__ == "__main__":
    unittest.main()
