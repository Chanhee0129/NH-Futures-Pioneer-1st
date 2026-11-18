"""Offline tests for the Databento acquisition decision rules (synthetic; no API)."""
import unittest
from datetime import datetime, timedelta, timezone

from week05.results.gbp48_recovery import fetch_databento as fd

UTC = timezone.utc


class ContractChoice(unittest.TestCase):
    def test_uses_last_prior_session_only_and_skips_spreads_and_micro(self):
        t = datetime(2025, 9, 5, 6, tzinfo=UTC)
        daily = [
            (datetime(2025, 9, 3, tzinfo=UTC), "6BU5", 90_000), (datetime(2025, 9, 3, tzinfo=UTC), "6BZ5", 20_000),
            (datetime(2025, 9, 4, tzinfo=UTC), "6BU5", 60_000), (datetime(2025, 9, 4, tzinfo=UTC), "6BZ5", 40_000),
            (datetime(2025, 9, 4, tzinfo=UTC), "6BU5-6BZ5", 999_999), (datetime(2025, 9, 4, tzinfo=UTC), "M6BZ5", 999_999),
            (datetime(2025, 9, 5, tzinfo=UTC), "6BZ5", 500_000),   # event day: must be ignored
        ]
        sym, ev = fd.choose_contract(daily, t, "6B")
        self.assertEqual(sym, "6BU5")
        self.assertEqual(ev["session"], datetime(2025, 9, 4, tzinfo=UTC).isoformat())
        self.assertEqual(fd.choose_contract(daily, t, "M6B")[0], "M6BZ5")

    def test_no_prior_session_blocks(self):
        self.assertIsNone(fd.choose_contract([], datetime(2025, 1, 1, tzinfo=UTC), "6B")[0])


class WindowClassification(unittest.TestCase):
    def test_missing_minute_with_trade_is_unexplained(self):
        t = datetime(2026, 9, 16, 6, tzinfo=UTC)
        bars = {t + timedelta(minutes=i) for i in range(-30, 65) if i not in (-24, 17)}
        trades = [t + timedelta(minutes=17, seconds=5)]
        c = fd.classify_window(bars, trades, t)
        self.assertEqual((c["present"], c["required"]), (93, 95))
        self.assertEqual(c["no_trade_confirmed_rel"], [-24])
        self.assertEqual(c["unexplained_missing_rel"], [17])
        self.assertFalse(c["window_complete"])

    def test_all_gaps_proven_no_trade_completes_without_filling(self):
        t = datetime(2026, 9, 16, 6, tzinfo=UTC)
        bars = {t + timedelta(minutes=i) for i in range(-30, 65) if i != -11}
        c = fd.classify_window(bars, [], t)
        self.assertTrue(c["window_complete"])
        self.assertEqual(c["present"], 94)

    def test_plan_covers_48_events_three_requests_each(self):
        reqs = fd.request_plan(fd.load_events())
        self.assertEqual(len(reqs), 144)
        w = [r for r in reqs if r["schema"] == "ohlcv-1m"]
        self.assertTrue(all((datetime.fromisoformat(r["end"]) - datetime.fromisoformat(r["start"]))
                            == timedelta(minutes=95) for r in w))


if __name__ == "__main__":
    unittest.main()
