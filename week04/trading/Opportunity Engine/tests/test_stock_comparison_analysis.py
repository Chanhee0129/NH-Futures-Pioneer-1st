"""세 주식선물 비교의 공통 표본·시간 경계·회귀 계산을 검증한다."""
from copy import deepcopy
from datetime import date, timedelta
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from opportunity.stock_comparison_analysis import analyze_stocks


STOCKS = [{"name": "NAVER", "symbol": "NAV"},
          {"name": "삼성전자", "symbol": "SAM"},
          {"name": "SK하이닉스", "symbol": "SK"}]
AS_OF = "2026-11-09T13:00:00+09:00"


def fixture(sample_count=35):
    days, day = [], date(2026, 11, 6)
    while len(days) < sample_count + 1:
        if day.weekday() < 5:
            days.append(day.isoformat())
        day -= timedelta(days=1)
    days.reverse()
    prices = {"IDX": 100.0, "NAV": 1000.0, "SAM": 2000.0, "SK": 3000.0}
    betas = {"NAV": 0.2, "SAM": 1.5, "SK": -0.7}
    data = {symbol: [] for symbol in prices}
    for i, day in enumerate(days):
        if i:
            market = [0.01, -0.02, 0.015, -0.005, 0.025, -0.01, 0.02][(i - 1) % 7]
            prices["IDX"] *= 1 + market
            for symbol, beta in betas.items():
                prices[symbol] *= 1 + 0.0003 + beta * market
        for symbol in prices:
            data[symbol].append({"symbol": symbol, "date": day, "close": str(prices[symbol]), "volume": 100 + i})
    return data


def analyze(data, **kwargs):
    return analyze_stocks(data, STOCKS, "IDX", as_of=AS_OF, **kwargs)


class StockComparisonAnalysisTests(unittest.TestCase):
    def test_known_intercept_beta_and_negative_correlation_on_identical_dates(self):
        result = analyze(fixture())
        self.assertEqual(result["common_return_samples"], 35)
        self.assertEqual(result["status"], "ready")
        for key in ("10", "20", "30"):
            window = result["windows"][key]
            self.assertEqual(window["samples"], int(key))
            self.assertEqual(len(window["return_date_pairs"]), int(key))
            for symbol, beta in (("NAV", 0.2), ("SAM", 1.5), ("SK", -0.7)):
                fit = window["fits"][symbol]
                self.assertTrue(fit["ready"])
                self.assertAlmostEqual(fit["beta"], beta, places=11)
                self.assertAlmostEqual(fit["intercept"], 0.0003, places=11)
                self.assertAlmostEqual(fit["r_squared"], 1.0, places=11)
                self.assertAlmostEqual(fit["correlation"], -1.0 if beta < 0 else 1.0, places=11)
        self.assertFalse(result["calendar_continuity_verified"])
        self.assertFalse(result["intraday_mean_reversion_verified"])
        self.assertFalse(result["operational_calibration_changed"])
        json.dumps(result, allow_nan=False)

    def test_insufficient_window_does_not_silently_use_shorter_sample(self):
        result = analyze(fixture())
        sixty = result["windows"]["60"]
        self.assertEqual(sixty["status"], "unavailable")
        self.assertEqual(sixty["samples"], 0)
        self.assertEqual(sixty["available_samples"], 35)
        self.assertIsNone(sixty["fits"]["SAM"]["beta"])
        self.assertEqual(result["all_available"]["samples"], 35)
        enough = analyze(fixture(60))["windows"]["60"]
        self.assertEqual(enough["status"], "ready")
        self.assertEqual(enough["samples"], 60)

    def test_missing_or_zero_day_excludes_both_adjacent_returns_for_all_stocks(self):
        for missing in (False, True):
            with self.subTest(missing=missing):
                data = fixture()
                removed_day = data["SAM"][20]["date"]
                if missing:
                    del data["SAM"][20]
                else:
                    data["SAM"][20]["volume"] = 0
                    data["SAM"][20]["close"] = "9999999"
                result = analyze(data)
                self.assertEqual(result["common_return_samples"], 33)
                self.assertEqual(result["excluded_intervals"], 2)
                for interval in result["common_return_date_pairs"]:
                    self.assertNotIn(removed_day, interval.values())
                self.assertAlmostEqual(result["all_available"]["fits"]["SAM"]["beta"], 1.5, places=11)

    def test_current_and_future_rows_cannot_affect_fits(self):
        data = fixture()
        original = analyze(data)
        for symbol, rows in data.items():
            rows.extend([{"symbol": symbol, "date": day, "close": "unfinished", "volume": None}
                         for day in ("2026-11-09", "2026-11-10")])
            rows.reverse()
        actual = analyze(data)
        self.assertEqual(actual["windows"], original["windows"])
        self.assertEqual(actual["all_available"], original["all_available"])
        self.assertEqual(actual["instruments"]["NAV"]["today_or_future_rows_excluded"], 2)

    def test_volume_median_uses_same_last_twenty_positive_dates(self):
        data = fixture()
        del data["SK"][20]
        data["NAV"][19]["volume"] = 0
        result = analyze(data)
        dates = result["common_positive_close_dates"][-20:]
        for instrument in result["instruments"].values():
            self.assertEqual(instrument["volume_dates"], dates)
            self.assertEqual(instrument["volume_sample_count"], 20)
            self.assertEqual(instrument["median_daily_volume"], 125.5)
        self.assertEqual(result["instruments"]["NAV"]["zero_volume_rows"], 1)
        self.assertEqual(result["instruments"]["SK"]["valid_rows"], 35)

    def test_absent_stock_does_not_change_universe_or_rank_remaining_stocks(self):
        data = fixture()
        del data["SAM"]
        result = analyze(data)
        self.assertEqual(result["status"], "no_common_samples")
        self.assertEqual(result["common_return_samples"], 0)
        self.assertEqual(result["instruments"]["SAM"]["valid_rows"], 0)
        self.assertIsNone(result["all_available"]["fits"]["NAV"]["beta"])

    def test_zero_variance_is_not_reported_as_zero_beta_or_perfect_fit(self):
        data = fixture()
        for row in data["NAV"]:
            row["close"] = "1000"
        result = analyze(data)
        self.assertEqual(result["status"], "partial")
        fit = result["all_available"]["fits"]["NAV"]
        self.assertFalse(fit["ready"])
        self.assertEqual(fit["reason"], "zero_return_variance")
        self.assertIsNone(fit["beta"])
        for row in data["IDX"]:
            row["close"] = "100"
        self.assertEqual(analyze(data)["status"], "unavailable")

    def test_conflicting_duplicates_and_bad_values_are_rejected(self):
        original = fixture()
        for field, value in (("close", "nan"), ("close", -1), ("volume", -1),
                             ("volume", 0.5), ("volume", True), ("symbol", "OTHER")):
            with self.subTest(field=field, value=value):
                data = deepcopy(original)
                data["NAV"][5][field] = value
                with self.assertRaises(ValueError):
                    analyze(data)
        duplicate = deepcopy(original["NAV"][5])
        original["NAV"].append(duplicate)
        self.assertEqual(analyze(original)["instruments"]["NAV"]["duplicate_rows"], 1)
        duplicate["close"] = "99999"
        with self.assertRaises(ValueError):
            analyze(original)

    def test_analysis_does_not_mutate_input_or_configuration(self):
        data = fixture()
        before, stocks_before = deepcopy(data), deepcopy(STOCKS)
        analyze(data)
        self.assertEqual(data, before)
        self.assertEqual(STOCKS, stocks_before)


if __name__ == "__main__":
    unittest.main()
