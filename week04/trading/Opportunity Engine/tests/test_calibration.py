from copy import deepcopy
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from opportunity.calibration import build_daily_calibration, validate_daily_calibration
from opportunity.models import KST
from tests.helpers import config


NOW = datetime(2026, 11, 9, 14, 0, tzinfo=KST)


def fixture():
    base = config()
    cfg = replace(base,
                  naver=replace(base.naver, symbol="TEST_SAMSUNG", contract_month="2026-11", expiry_date="2026-11-12"),
                  index=replace(base.index, contract_month="2026-11", expiry_date="2026-11-12"))
    days = []
    day = date(2026, 10, 1)
    while day < NOW.date():
        if day.weekday() < 5:
            days.append(day)
        day += timedelta(days=1)
    rows = []
    for i, (before, after) in enumerate(zip(days, days[1:])):
        index_return = (i % 7 - 3) / 100
        rows.append({"before": before.isoformat(), "after": after.isoformat(),
                     "returns": {cfg.naver.symbol: 0.001 + 1.2 * index_return,
                                 cfg.index.symbol: index_return}})
    leg = lambda item: {"symbol": item.symbol, "contract_month": item.contract_month,
                        "expiry_date": item.expiry_date}
    report = {
        "status": "success", "mode": "domestic_demo_stock_comparison",
        "source": "NH_DOMESTIC_DEMO_REST", "as_of": (NOW - timedelta(minutes=2)).isoformat(),
        "completed_at": (NOW - timedelta(minutes=1)).isoformat(),
        "contract_series": "same_month_without_roll", "stocks": [leg(cfg.naver)],
        "index": leg(cfg.index), "analysis": {
            "status": "ready", "index_symbol": cfg.index.symbol, "exploratory": True,
            "calendar_continuity_verified": False, "intraday_mean_reversion_verified": False,
            "common_daily_returns": rows,
        },
    }
    return cfg, report


class DailyCalibrationTests(unittest.TestCase):
    def test_known_beta_is_recomputed_from_last_twenty_returns(self):
        cfg, report = fixture()
        value = build_daily_calibration(report, cfg, NOW)
        fit = validate_daily_calibration(value, cfg, NOW + timedelta(minutes=5))
        self.assertAlmostEqual(fit["beta"], 1.2)
        self.assertAlmostEqual(fit["intercept"], 0.001)
        self.assertAlmostEqual(fit["r_squared"], 1)
        self.assertEqual(fit["samples"], 20)
        self.assertEqual(fit["return_frequency"], "daily")
        self.assertEqual(value["returns"][0]["before"], report["analysis"]["common_daily_returns"][-20]["before"])
        self.assertFalse(fit["calendar_continuity_verified"])
        self.assertFalse(fit["intraday_mean_reversion_verified"])
        self.assertNotIn("authentication", value)

    def test_next_day_and_before_creation_cannot_reuse_calibration(self):
        cfg, report = fixture()
        value = build_daily_calibration(report, cfg, NOW)
        for now in (NOW + timedelta(days=1), NOW - timedelta(seconds=1)):
            with self.subTest(now=now), self.assertRaises(ValueError):
                validate_daily_calibration(value, cfg, now)

    def test_other_symbol_month_or_expiry_is_rejected(self):
        cfg, report = fixture()
        value = build_daily_calibration(report, cfg, NOW)
        for changes in ({"symbol": "TEST_NAVER"}, {"contract_month": "2026-12"}, {"expiry_date": "2026-11-13"}):
            wrong = replace(cfg, naver=replace(cfg.naver, **changes))
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                validate_daily_calibration(value, wrong, NOW)

    def test_expiry_day_is_blocked(self):
        cfg, report = fixture()
        expired = replace(cfg, naver=replace(cfg.naver, expiry_date="2026-11-09"),
                          index=replace(cfg.index, expiry_date="2026-11-09"))
        with self.assertRaises(ValueError):
            build_daily_calibration(report, expired, NOW)

    def test_incomplete_future_and_duplicate_return_intervals_are_rejected(self):
        cfg, report = fixture()
        for mode in ("today", "future", "duplicate", "reversed"):
            bad = deepcopy(report)
            rows = bad["analysis"]["common_daily_returns"]
            if mode == "today":
                rows[-1]["after"] = "2026-11-09"
            elif mode == "future":
                rows[-1]["after"] = "2026-11-10"
            elif mode == "duplicate":
                rows[-1] = deepcopy(rows[-2])
            else:
                rows[-1]["before"] = rows[-1]["after"]
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                build_daily_calibration(bad, cfg, NOW)

    def test_nonfinite_boolean_missing_and_impossible_returns_are_rejected(self):
        cfg, report = fixture()
        for invalid in (float("nan"), float("inf"), True, None, -1, -2, "0.03"):
            bad = deepcopy(report)
            bad["analysis"]["common_daily_returns"][-1]["returns"][cfg.naver.symbol] = invalid
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                build_daily_calibration(bad, cfg, NOW)

    def test_insufficient_samples_are_not_silently_shortened(self):
        cfg, report = fixture()
        report["analysis"]["common_daily_returns"] = report["analysis"]["common_daily_returns"][-19:]
        with self.assertRaises(ValueError):
            build_daily_calibration(report, cfg, NOW, 20)

    def test_future_or_previous_session_report_is_rejected(self):
        cfg, report = fixture()
        for stamp in (NOW + timedelta(seconds=1), NOW - timedelta(days=1)):
            bad = deepcopy(report)
            bad["as_of"] = stamp.isoformat()
            with self.subTest(stamp=stamp), self.assertRaises(ValueError):
                build_daily_calibration(bad, cfg, NOW)

    def test_saved_fit_tampering_is_detected_by_recalculation(self):
        cfg, report = fixture()
        value = build_daily_calibration(report, cfg, NOW)
        value["fit"]["beta"] = 5
        with self.assertRaises(ValueError):
            validate_daily_calibration(value, cfg, NOW)

    def test_original_report_is_not_mutated(self):
        cfg, report = fixture()
        before = deepcopy(report)
        value = build_daily_calibration(report, cfg, NOW)
        value["returns"][0]["stock_return"] = 0.5
        self.assertEqual(report, before)

    def test_failed_foreign_or_claimed_verified_report_is_rejected(self):
        cfg, report = fixture()
        for change in ("failed", "source", "verified"):
            bad = deepcopy(report)
            if change == "failed":
                bad["status"] = "partial"
            elif change == "source":
                bad["source"] = "synthetic"
            else:
                bad["analysis"]["intraday_mean_reversion_verified"] = True
            with self.subTest(change=change), self.assertRaises(ValueError):
                build_daily_calibration(bad, cfg, NOW)

    def test_zero_variance_fails_instead_of_default_beta(self):
        cfg, report = fixture()
        for row in report["analysis"]["common_daily_returns"]:
            row["returns"][cfg.index.symbol] = 0
        with self.assertRaises(ValueError):
            build_daily_calibration(report, cfg, NOW)


if __name__ == "__main__":
    unittest.main()
