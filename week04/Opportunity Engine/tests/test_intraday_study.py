"""저장 시세 수렴 분석의 시간 경계·고정 청산 기준을 실제 접속 없이 검사한다."""
from copy import deepcopy
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from opportunity.intraday_study import analyze_session, fit_daily_before
from opportunity.models import KST
from tests.helpers import config, snapshot


DAY = date(2026, 11, 9)
DAILY_DATES = ["2026-10-27", "2026-10-28", "2026-10-29", "2026-10-30",
               "2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06"]
QUALITY = {"minute_semantics_verified": True, "complete_session": False}


def daily_report():
    market, stock = 100.0, 1000.0
    market_returns = [0.01, -0.02, 0.015, -0.005, 0.025, -0.01, 0.02, -0.015]
    rows = {"TEST_NAVER": [], "TEST_INDEX": []}
    for i, day in enumerate(DAILY_DATES):
        if i:
            change = market_returns[i - 1]
            market *= 1 + change
            stock *= 1 + 0.0001 + 1.2 * change
        for symbol, price in (("TEST_NAVER", stock), ("TEST_INDEX", market)):
            rows[symbol].append({"symbol": symbol, "date": day, "close": str(price), "volume": 100})
    return {"raw_daily_rows": rows, "calendar_continuity_verified": False}


def study_config(**changes):
    options = {"beta_window": 20, "baseline_window": 3, "entry_z": 2.0,
               "exit_z": 0.5, "stop_z": 3.5, "rearm_z": 1.0,
               "max_holding_seconds": 1800, "cooldown_seconds": 0}
    options.update(changes)
    return config(**options)


def intraday(prices, *, start=None):
    kwargs = {"start": start} if start is not None else {}
    # 실제 접속 없이 과거 REST 입력 형식만 재현한 고정 자료다.
    return [replace(snapshot(i, price, 100.0, **kwargs), data_kind="recorded_market",
                    source="NH_DOMESTIC_DEMO_REST") for i, price in enumerate(prices)]


class DailyFitBeforeSessionTests(unittest.TestCase):
    def test_past_return_regression_does_not_claim_full_operational_sample(self):
        result = fit_daily_before(daily_report(), study_config(), DAY)
        self.assertTrue(result["ready"])
        self.assertEqual(result["samples"], 8)
        self.assertEqual(result["required_samples"], 20)
        self.assertFalse(result["operational_sample_requirement_met"])
        self.assertEqual(result["first_price_date"], "2026-10-27")
        self.assertEqual(result["last_price_date"], "2026-11-06")
        self.assertAlmostEqual(result["beta"], 1.2, places=10)
        self.assertAlmostEqual(result["r_squared"], 1.0, places=10)

    def test_evaluation_day_and_future_closes_cannot_change_calibration(self):
        report = daily_report()
        original = fit_daily_before(report, study_config(), DAY)
        changed = deepcopy(report)
        for symbol, rows in changed["raw_daily_rows"].items():
            rows.extend([{"symbol": symbol, "date": "2026-11-09", "close": "9999999", "volume": 100},
                         {"symbol": symbol, "date": "2026-11-10", "close": "1", "volume": 100}])
            rows.reverse()
        actual = fit_daily_before(changed, study_config(), DAY)
        for key in ("samples", "beta", "r_squared", "first_price_date", "last_price_date"):
            self.assertEqual(actual[key], original[key])
        friday = fit_daily_before(report, study_config(), date(2026, 11, 6))
        self.assertEqual(friday["last_price_date"], "2026-11-05")
        self.assertEqual(friday["samples"], 7)

    def test_zero_volume_or_one_leg_missing_does_not_bridge_daily_gap(self):
        for missing in (False, True):
            with self.subTest(missing=missing):
                report = daily_report()
                rows = report["raw_daily_rows"]["TEST_NAVER"]
                if missing:
                    del rows[4]
                else:
                    rows[4]["volume"] = 0
                    rows[4]["close"] = "9999999"
                result = fit_daily_before(report, study_config(), DAY)
                self.assertTrue(result["ready"])
                # 8개 수익률 중 누락일의 진입·이탈 구간 둘을 제외해야 한다.
                self.assertEqual(result["samples"], 6)
                self.assertAlmostEqual(result["beta"], 1.2, places=10)

    def test_window_caps_returns_and_too_few_samples_do_not_produce_beta(self):
        report = daily_report()
        capped = fit_daily_before(report, study_config(beta_window=3), DAY)
        self.assertEqual(capped["samples"], 3)
        self.assertTrue(capped["operational_sample_requirement_met"])
        self.assertEqual(capped["first_price_date"], "2026-11-03")
        for rows in report["raw_daily_rows"].values():
            del rows[3:]
        too_short = fit_daily_before(report, study_config(), DAY)
        self.assertFalse(too_short["ready"])
        self.assertEqual(too_short["samples"], 2)


class IntradayExcursionTests(unittest.TestCase):
    def study(self, rows, **changes):
        return analyze_session(rows, daily_report(), study_config(**changes), quality=QUALITY)

    def test_current_bar_is_excluded_and_future_prices_cannot_rewrite_entry(self):
        rows = intraday([100, 101, 99, 103])
        prefix = self.study(rows)
        extended = self.study(rows + intraday([100, 101, 99, 103, 110, 90])[4:])
        entry = prefix["excursions"][0]
        self.assertEqual(entry["entry_time"], rows[3].naver.bar_end.isoformat())
        self.assertAlmostEqual(entry["entry_mean"], 0.0, places=12)
        self.assertAlmostEqual(entry["entry_std"], 0.01, places=12)
        self.assertAlmostEqual(entry["entry_z"], 3.0, places=10)
        observation = next(v for v in prefix["observations"] if v["timestamp"] == entry["entry_time"])
        self.assertEqual(observation["baseline_last_bar_end"], rows[2].naver.bar_end.isoformat())
        self.assertEqual(extended["observations"][:len(prefix["observations"])], prefix["observations"])
        for key in ("entry_time", "entry_spread", "entry_mean", "entry_std", "entry_z", "target_spread", "stop_spread"):
            self.assertEqual(extended["excursions"][0][key], entry[key])
        # 마지막 봉에서 생긴 신호는 같은 봉에서 청산한 것으로 처리하지 않는다.
        self.assertEqual(entry["outcome"], "censored_end")
        self.assertEqual(entry["hold_seconds"], 0)

    def test_frozen_targets_survive_rolling_mean_drift_for_both_directions(self):
        for sign, direction in ((1, "SHORT_SPREAD"), (-1, "LONG_SPREAD")):
            with self.subTest(direction=direction):
                prices = [100 + sign * offset for offset in [0, 1, -1, 3, 3, 3, 3, 0]]
                rows = intraday(prices)
                result = self.study(rows)
                event = result["excursions"][0]
                self.assertEqual(event["direction"], direction)
                self.assertAlmostEqual(event["target_spread"], sign * 0.005, places=12)
                self.assertAlmostEqual(event["stop_spread"], sign * 0.035, places=12)
                self.assertEqual(event["outcome"], "target")
                self.assertEqual(event["last_observed_time"], rows[7].naver.bar_end.isoformat())
                self.assertEqual(event["hold_seconds"], 240)
                self.assertAlmostEqual(event["max_favorable_bps"], 300.0, places=8)
                self.assertAlmostEqual(event["max_adverse_bps"], 0.0, places=8)
                self.assertEqual(result["summary"]["total_excursions"], 1)

    def test_stop_is_measured_against_frozen_band_and_tracks_adverse_move(self):
        rows = intraday([100, 101, 99, 103, 104])
        event = self.study(rows)["excursions"][0]
        self.assertEqual(event["outcome"], "stop")
        self.assertEqual(event["hold_seconds"], 60)
        self.assertAlmostEqual(event["max_adverse_bps"], 100.0, places=8)
        self.assertAlmostEqual(event["max_favorable_bps"], 0.0, places=8)

    def test_gap_censors_active_path_and_requires_new_contiguous_baseline(self):
        rows = intraday([100, 101, 99, 103])
        rows += [replace(snapshot(minute, price, 100.0), data_kind="recorded_market",
                         source="NH_DOMESTIC_DEMO_REST")
                 for minute, price in zip(range(5, 10), [100, 101, 99, 103, 100])]
        result = self.study(rows)
        self.assertEqual(len(result["excursions"]), 2)
        first, second = result["excursions"]
        self.assertEqual(first["outcome"], "censored_gap")
        self.assertEqual(first["last_observed_time"], rows[3].naver.bar_end.isoformat())
        self.assertEqual(first["hold_seconds"], 0)
        self.assertEqual(second["entry_time"], rows[7].naver.bar_end.isoformat())
        self.assertEqual(second["outcome"], "target")
        summary = result["summary"]
        self.assertEqual(summary["total_excursions"], 2)
        self.assertEqual(summary["completed_excursions"], 1)
        self.assertEqual(summary["censored_excursions"], 1)
        self.assertEqual(summary["outcome_counts"]["censored_gap"], 1)
        self.assertEqual(summary["target_rate_among_completed"], 1.0)

    def test_unfinished_path_is_censored_instead_of_counted_as_timeout_or_loss(self):
        rows = intraday([100, 101, 99, 103, 103])
        result = self.study(rows)
        event = result["excursions"][0]
        self.assertEqual(event["outcome"], "censored_end")
        self.assertEqual(event["last_observed_time"], rows[-1].naver.bar_end.isoformat())
        self.assertEqual(event["hold_seconds"], 60)
        self.assertEqual(result["summary"]["completed_excursions"], 0)
        self.assertEqual(result["summary"]["censored_excursions"], 1)
        self.assertIsNone(result["summary"]["target_rate_among_completed"])

    def test_observed_timeout_and_session_end_are_distinct(self):
        rows = intraday([100, 101, 99, 103, 103, 103])
        event = self.study(rows, max_holding_seconds=120)["excursions"][0]
        self.assertEqual(event["outcome"], "timeout")
        self.assertEqual(event["hold_seconds"], 120)
        late = intraday([100, 101, 99, 103, 103, 103, 103],
                        start=datetime(2026, 11, 9, 14, 55, tzinfo=KST))
        event = self.study(late, flatten_time="15:01")["excursions"][0]
        self.assertEqual(event["outcome"], "session_end")
        self.assertEqual(event["last_observed_time"], late[-1].naver.bar_end.isoformat())

    def test_duplicate_times_or_wrong_symbol_are_rejected(self):
        rows = intraday([100, 101, 99, 103])
        with self.assertRaises(ValueError):
            self.study(rows + [rows[-1]])
        wrong = replace(rows[-1], naver=replace(rows[-1].naver, symbol="OTHER"))
        with self.assertRaises(ValueError):
            self.study(rows[:-1] + [wrong])

    def test_observed_target_does_not_relax_operational_requirements_or_change_inputs(self):
        rows = intraday([100, 101, 99, 103, 100])
        cfg, report = study_config(), daily_report()
        before_config, before_report = cfg.to_dict(), deepcopy(report)
        result = analyze_session(rows, report, cfg, quality=QUALITY)
        self.assertEqual(result["excursions"][0]["outcome"], "target")
        self.assertTrue(result["calibration"]["ready"])
        self.assertFalse(result["calibration"]["operational_sample_requirement_met"])
        self.assertFalse(result["operational_eligibility"]["allowed"])
        self.assertIn("insufficient_daily_beta_samples", result["operational_eligibility"]["reasons"])
        self.assertEqual(result["orders_sent"], 0)
        self.assertEqual(result["fills_generated"], 0)
        self.assertEqual(cfg.to_dict(), before_config)
        self.assertEqual(report, before_report)


if __name__ == "__main__":
    unittest.main()
