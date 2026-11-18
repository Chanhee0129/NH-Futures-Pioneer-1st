"""Offline tests for massive_collect (fake HTTP session; no network, no key)."""
import json
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from week05.results.gbp48_recovery import massive_collect as mc

UTC = timezone.utc


class FakeResp:
    def __init__(self, code, body=None, headers=None):
        self.status_code, self.headers = code, headers or {}
        self.text = json.dumps(body) if body is not None else ""


class FakeSession:
    def __init__(self, responses):
        self.responses, self.seen = list(responses), []

    def get(self, url, headers=None, timeout=None):
        self.seen.append((url, headers))
        return self.responses.pop(0)


class Clock:
    def __init__(self):
        self.t, self.slept = 1000.0, []

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


class HttpLayer(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.p = [mock.patch.object(mc, "PRIVATE", root), mock.patch.object(mc, "PAGES", root / "pages"),
                  mock.patch.object(mc, "STATE", root / "rate.json"),
                  mock.patch.object(mc, "KEY_FILE", root / "absent_key.txt")]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()
        self.tmp.cleanup()

    def test_no_key_blocks(self):
        with mock.patch.dict("os.environ", {}, clear=True):
            with self.assertRaisesRegex(mc.AccessBlocked, "BLOCKED_NO_KEY"):
                mc.Client()

    def test_pagination_header_auth_retry_and_cache(self):
        clk = Clock()
        sess = FakeSession([
            FakeResp(429, {}, {"Retry-After": "7"}),
            FakeResp(200, {"results": [1], "next_url": "https://api.massive.com/x?cursor=c2"}),
            FakeResp(500, {}),
            FakeResp(200, {"results": [2]}),
        ])
        c = mc.Client(key="k", session=sess, sleep=clk.sleep, clock=clk)
        res, recs = c.get_all("/x", {"a": 1})
        self.assertEqual(res, [1, 2])
        self.assertEqual(len(recs), 2)
        self.assertIn(7.0, clk.slept)
        self.assertTrue(all("apiKey" not in u and h["Authorization"] == "Bearer k" for u, h in sess.seen))
        # resume: all pages now cached, no further HTTP
        c2 = mc.Client(key="k", session=FakeSession([]), sleep=clk.sleep, clock=clk)
        self.assertEqual(c2.get_all("/x", {"a": 1})[0], [1, 2])
        self.assertEqual(c2.calls, 0)

    def test_rate_limit_five_per_window(self):
        clk = Clock()
        times = []
        sess = FakeSession([FakeResp(200, {"results": [i]}) for i in range(16)])
        orig = sess.get
        sess.get = lambda *a, **k: (times.append(clk.t), orig(*a, **k))[1]
        c = mc.Client(key="k", session=sess, sleep=clk.sleep, clock=clk)
        for i in range(16):
            c.get(f"https://api.massive.com/p{i}")
            clk.t += 0.5
        self.assertEqual(len(times), 16)
        # any 6 consecutive requests span at least the rolling window
        self.assertTrue(all(times[i + 5] - times[i] >= mc.RATE_WINDOW - 1e-6 for i in range(len(times) - 5)))

    def test_rate_window_survives_restart(self):
        clk = Clock()
        c = mc.Client(key="k", session=FakeSession([FakeResp(200, {"results": []}) for _ in range(5)]),
                      sleep=clk.sleep, clock=clk)
        for i in range(5):
            c.get(f"https://api.massive.com/q{i}")
        self.assertEqual(clk.slept, [])
        c2 = mc.Client(key="k", session=FakeSession([FakeResp(200, {"results": []})]), sleep=clk.sleep, clock=clk)
        c2.get("https://api.massive.com/after-restart")
        self.assertEqual(len(clk.slept), 1)
        self.assertGreaterEqual(clk.slept[0], mc.RATE_WINDOW - 1e-6)

    def test_forbidden_is_access_blocked(self):
        c = mc.Client(key="k", session=FakeSession([FakeResp(403, {"status": "NOT_AUTHORIZED"})]))
        with self.assertRaisesRegex(mc.AccessBlocked, "HTTP_403"):
            c.get("https://api.massive.com/z")


class Logic(unittest.TestCase):
    def test_candidates_exclude_combos_and_expired(self):
        cons = [{"ticker": "6BZ4", "product_code": "6B", "type": "single", "first_trade_date": "2023-09-01", "last_trade_date": "2024-12-16"},
                {"ticker": "6BH5", "product_code": "6B", "type": None, "first_trade_date": "2023-12-01", "last_trade_date": "2025-03-17"},
                {"ticker": "6BU4", "product_code": "6B", "type": "single", "first_trade_date": "2023-06-01", "last_trade_date": "2024-09-16"},
                {"ticker": "6BZ4-6BH5", "product_code": "6B", "type": "combo", "first_trade_date": "2024-01-01", "last_trade_date": "2024-12-16"}]
        self.assertEqual([c["ticker"] for c in mc.candidates(cons, date(2024, 11, 20), "6B")], ["6BZ4", "6BH5"])

    def test_selection_ignores_event_day_session(self):
        sess = {"6BU5": [{"session_end_date": "2025-09-04", "volume": 50}, {"session_end_date": "2025-09-05", "volume": 1}],
                "6BZ5": [{"session_end_date": "2025-09-04", "volume": 40}, {"session_end_date": "2025-09-05", "volume": 999}]}
        sel, ev = mc.select_contract(sess, date(2025, 9, 5))
        self.assertEqual(sel, "6BU5")
        self.assertEqual(ev["session_end_date"], "2025-09-04")

    def _bars(self, t, skip=(), vol=2):
        return [{"window_start": mc.ns(t + timedelta(minutes=i)), "open": 1.3, "high": 1.31, "low": 1.29, "close": 1.3,
                 "volume": vol, "session_end_date": t.date().isoformat()} for i in range(-40, 70) if i not in skip]

    def test_classify_complete_and_gaps_never_filled(self):
        t = datetime(2025, 1, 15, 7, tzinfo=UTC)
        full = self._bars(t)
        c = mc.classify(full, t, sum(b["volume"] for b in full), "2025-01-15")
        self.assertTrue(c["complete_95"])
        gap = self._bars(t, skip=(5,))
        c = mc.classify(gap, t, sum(b["volume"] for b in gap), "2025-01-15")
        self.assertEqual((c["present"], c["gaps_rel"], c["gap_class"], c["complete_95"]), (94, [5], "NO_TRADE_CONSISTENT", False))
        c = mc.classify(gap, t, 10**6, "2025-01-15")
        self.assertEqual(c["gap_class"], "UNEXPLAINED")


if __name__ == "__main__":
    unittest.main()
