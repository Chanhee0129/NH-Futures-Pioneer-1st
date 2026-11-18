"""Offline tests for zip_crosscheck.py (synthetic fixtures; no network, no real events)."""
import json
import socket
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from week05.results.gbp48_recovery import zip_crosscheck as zc

UTC = timezone.utc


class _NoNetwork(unittest.TestCase):
    def setUp(self):
        self._orig = socket.socket.connect
        socket.socket.connect = lambda *a, **k: (_ for _ in ()).throw(AssertionError("network"))

    def tearDown(self):
        socket.socket.connect = self._orig


class ExpiryRule(_NoNetwork):
    def test_third_wednesday(self):
        self.assertEqual(zc.third_wednesday(2026, 9), date(2026, 9, 16))
        self.assertEqual(zc.third_wednesday(2024, 12), date(2024, 12, 18))

    def test_last_trade_two_business_days_before(self):
        self.assertEqual(zc.last_trade_date(2026, 9), date(2026, 9, 14))
        self.assertEqual(zc.last_trade_date(2026, 12), date(2026, 12, 14))
        self.assertEqual(zc.last_trade_date(2024, 12), date(2024, 12, 16))
        self.assertEqual(zc.last_trade_date(2025, 6), date(2025, 6, 16))

    def test_holiday_skipped(self):
        # Juneteenth 2026 is Friday 19 June; synthetic check through the helper.
        self.assertFalse(zc.is_business_day(date(2026, 6, 19)))
        self.assertFalse(zc.is_business_day(date(2026, 6, 20)))

    def test_front_contract_rolls_after_expiry(self):
        self.assertEqual(zc.front_contract(datetime(2026, 8, 19, 6, tzinfo=UTC), "6B")[0], "6BU26")
        self.assertEqual(zc.front_contract(datetime(2026, 9, 14, 6, tzinfo=UTC), "6B")[0], "6BU26")
        self.assertEqual(zc.front_contract(datetime(2026, 9, 16, 6, tzinfo=UTC), "6B")[0], "6BZ26")
        self.assertEqual(zc.front_contract(datetime(2026, 12, 18, 7, tzinfo=UTC), "M6B")[0], "M6BH27")
        self.assertEqual(zc.front_contract(datetime(2024, 11, 20, 7, tzinfo=UTC), "6B")[0], "6BZ24")


def _call(sym, received, rows, dcnt="1", cid=1):
    return {"id": cid, "path": "/trade/v1/overseas/chart-minute",
            "request": {"sym": sym, "dcnt": dcnt}, "received_at": received,
            "response": {"Occurs1": rows}}


def _row(kst: datetime, o=1.3, h=1.31, l=1.29, c=1.305, v="5"):
    return {"occurs1_ref_dt": kst.strftime("%Y%m%d"), "occurs1_exch_tm": kst.strftime("%H%M%S"),
            "occurs1_open_pric": str(o), "occurs1_high_pric": str(h), "occurs1_low_pric": str(l),
            "occurs1_close_pric": str(c), "occurs1_cum_trd_qty": v}


class CaptureParsing(_NoNetwork):
    def _load(self, calls):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "cap.json"
            p.write_text(json.dumps({"calls": calls}), encoding="utf-8")
            return zc.load_bars([str(p)])

    def test_kst_label_to_utc(self):
        self.assertEqual(zc.bar_start_utc("20261118", "000900"),
                         datetime(2026, 11, 17, 15, 9, tzinfo=UTC))

    def test_incomplete_bad_and_non_1min_rows_rejected(self):
        k = datetime(2026, 11, 18, 0, 0, tzinfo=zc.KST)
        calls = [_call("6BZ26", "2026-11-17T15:02:30+00:00", [
            _row(k), _row(k + timedelta(minutes=1)),
            _row(k + timedelta(minutes=2)),                        # in progress at receipt
        ]),
            _call("6BZ26", "2026-11-17T15:30:00+00:00", [_row(k + timedelta(minutes=5), o=0)]),  # bad
            _call("6BZ26", "2026-11-17T15:30:00+00:00", [_row(k + timedelta(minutes=10))], dcnt="5"),
            _call("MGCZ26", "2026-11-17T15:30:00+00:00", [_row(k + timedelta(minutes=3))]),
        ]
        bars, stats = self._load(calls)
        self.assertEqual(sorted(bars["6BZ26"]), [datetime(2026, 11, 17, 15, 0, tzinfo=UTC),
                                                 datetime(2026, 11, 17, 15, 1, tzinfo=UTC)])
        self.assertEqual(stats["incomplete_rows"], 1)
        self.assertEqual(stats["non_positive_or_bad_ohlc_rows"], 1)
        self.assertEqual(stats["non_1min_calls_skipped"], 1)
        self.assertNotIn("MGCZ26", bars)

    def test_conflicting_closed_versions_dropped_not_averaged(self):
        k = datetime(2026, 11, 18, 0, 0, tzinfo=zc.KST)
        calls = [_call("6BZ26", "2026-11-17T15:30:00+00:00", [_row(k, v="5")]),
                 _call("6BZ26", "2026-11-17T15:31:00+00:00", [_row(k, v="9")], cid=2)]
        bars, stats = self._load(calls)
        self.assertEqual(bars["6BZ26"], {})
        self.assertEqual(stats["closed_version_conflicts"]["6BZ26"], 1)


class Windows(_NoNetwork):
    def test_no_interpolation_and_exact_counts(self):
        t = datetime(2026, 9, 16, 6, tzinfo=UTC)
        bars = {t + timedelta(minutes=i): (1, 1, 1, 1, 1) for i in range(-30, 65) if i not in (-24, 17)}
        for cid, (a, b) in zc.WINDOWS.items():
            present, required, missing = zc.window_coverage(bars, t, a, b)
            self.assertEqual(required, b - a)
            self.assertEqual(present + len(missing), required)
        present, required, missing = zc.window_coverage(bars, t, -30, 65)
        self.assertEqual((present, required), (93, 95))
        self.assertEqual([int((m - t).total_seconds() // 60) for m in missing], [-24, 17])

    def test_canonical_window_not_reduced(self):
        self.assertEqual(zc.WINDOWS[zc.CANONICAL], (-30, 65))
        self.assertEqual(zc.WINDOWS["A_LIVE_CPI_HISTORY_60_V1"], (-30, 30))


if __name__ == "__main__":
    unittest.main()
