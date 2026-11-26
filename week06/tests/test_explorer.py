"""PECO Risk Explorer: 실제 엔진 코드로 만든 TEST FIXTURE와 11/25 원장으로 화면 데이터를 검증한다."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from week06.explorer import metrics
from week06.explorer.collector import JsonlTail, ResultsCollector, read_ledger
from week06.explorer.event_schema import CAPTURE_MAPPING, STATUS_INFO, capture_class
from week06.explorer.fixtures import generate
from week06.explorer.replay import build_day, view
from week06.explorer.server import make_server, parser as server_parser
from week06.trading import risk
from week06.trading.observe import ObservationTap
from week06.trading.run import parser as trade_parser

WEEK06 = Path(__file__).resolve().parents[1]
UTC = timezone.utc
KST = timezone(timedelta(hours=9))


class FixtureCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(generate(Path(cls.tmp.name))["root"])
        cls.collector = ResultsCollector(cls.root, source_mode="TEST_FIXTURE")
        cls.collector.poll()
        cls.day = build_day(cls.collector, "2026-11-20")
        cls.full = view(cls.day)
        cls.trades = {t.get("trade_no"): t for t in cls.full["trades"]}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def events(self, status, day=None):
        return [e for e in (day or self.full)["events"] if e["event_type"] == status]


class RiskDisplayTests(FixtureCase):
    def test_01_long_short_levels_match_engine(self):
        plan = {"stop_ticks": 52, "target_ticks": 79}
        for side in ("LONG", "SHORT"):
            for entry in ("4000.0", "3490.8", "3516.8"):
                with self.subTest(side=side, entry=entry):
                    self.assertEqual(metrics.exit_levels(side, entry, 52, 79), risk.exit_levels(plan, side, entry))

    def test_02_session_multipliers_match_engine(self):
        engine = [(w, str(s), str(t)) for _, _, w, s, t in risk.SESSION_ATR]
        shown = [(w["window"], w["stop"], w["target"]) for w in metrics.SESSION_WINDOWS]
        self.assertEqual(engine, shown)
        self.assertEqual(metrics.window_for("19:59")["window"], "morning")
        self.assertEqual(metrics.window_for("20:00")["window"], "evening")
        self.assertEqual(metrics.window_for("23:30")["window"], "evening")
        self.assertIsNone(metrics.window_for("23:35"))

    def test_03_levels_use_actual_fill_price(self):
        for no in (1, 2, 3):
            t = self.trades[no]
            fill = self.events("ENTRY_FILL_RECONCILED")[no - 1]["event_payload"]
            expected = risk.exit_levels(t["risk_plan"], t["side"], fill["average_price"])
            self.assertEqual((Decimal(t["stop_price"]), Decimal(t["target_price"])), expected)
            self.assertEqual(t["evidence"]["stop_price"], "RAW_LOG")

    def test_04_stale_book_and_stale_header(self):
        cut = self.trades[1]["entry_filled_at"]
        v = view(self.day, (datetime.fromisoformat(cut) + timedelta(seconds=55)).isoformat())
        self.assertEqual(v["risk_monitor"]["book_fresh"], False)  # 21:01 관측 호가는 30초 경과
        args = server_parser().parse_args(["--mode", "live", "--no-process-probe", "--results-root", str(self.root),
                                           "--no-reference-week05", "--port", "0"])
        server, app = make_server(args)
        try:
            app.stop.set()
            app.probe._last = time.monotonic() + 3600  # 폴링 스레드가 프로세스 목록을 덮어쓰지 않게 함
            app.probe.processes = [{"pid": 1, "mode": "NH_DEMO"}]
            app.probe.enabled = True
            self.assertEqual(app.status("week06", "2026-11-20")["label"], "STALE")
            app.probe.processes = []
            self.assertEqual(app.status("week06", "2026-11-20")["label"], "DISCONNECTED")
        finally:
            server.server_close()
            app.stop.set()

    def test_05_ack_is_not_fill(self):
        ack = self.events("ENTRY_ACKNOWLEDGED_NOT_FILLED")[0]
        v = view(self.day, ack["event_time_utc"])
        t = v["trades"][0]
        self.assertEqual(t["status"], "PENDING")
        self.assertIsNone(t["entry_price"])
        self.assertIsNone(t["stop_price"])
        self.assertEqual(v["kpis"]["entry_fills"], 0)
        self.assertEqual(v["kpis"]["entry_acks"], 1)

    def test_06_stop_loss_replay(self):
        t = self.trades[1]
        self.assertEqual(t["reason"], "STOP_LOSS")
        self.assertEqual(t["trigger"]["reason"], "STOP_LOSS")
        self.assertEqual(t["slippage"]["level_to_trigger_ticks"], 3)
        self.assertEqual(t["slippage"]["trigger_to_fill_ticks"], 9)
        self.assertEqual(capture_class(self.events("RISK_EXIT_TRIGGERED")[0]), "STOP_LOSS_TRIGGERED")

    def test_07_take_profit_replay(self):
        t = self.trades[2]
        self.assertEqual((t["side"], t["reason"], t["trigger"]["reason"]), ("SHORT", "TAKE_PROFIT", "TAKE_PROFIT"))
        self.assertLessEqual(Decimal(str(t["trigger_price"])), Decimal(t["target_price"]))
        self.assertEqual(capture_class(self.events("RISK_EXIT_TRIGGERED")[1]), "TAKE_PROFIT_TRIGGERED")

    def test_08_time_exit_without_atr_trigger(self):
        t = self.trades[3]
        self.assertEqual(t["reason"], "TIME_EXIT")
        self.assertIsNone(t["trigger"])
        self.assertEqual(t["exit_request_reason"], "TIME_EXIT")
        request = [e for e in self.events("EXIT_REQUEST_DURABLE") if e["trade_id"] == t["trade_id"]][0]
        self.assertEqual(capture_class(request), "TIME_EXIT_REQUESTED")

    def test_09_busy_skip_and_duplicate_blocking(self):
        busy = self.events("SIGNAL_SKIPPED_BUSY")
        self.assertGreaterEqual(len(busy), 6)
        self.assertTrue(all(e["category"] == "blocked" for e in busy))
        self.assertIn(self.trades[3]["trade_id"], {e["trade_id"] for e in busy})
        self.assertEqual(self.full["kpis"]["entry_requests"], 4)

    def test_10_account_failure_and_unknown_order(self):
        self.assertEqual(self.events("SNAPSHOT_UNAVAILABLE")[0]["category"], "error")
        unknown = self.events("ORDER_STATE_UNKNOWN")
        self.assertTrue(unknown and capture_class(unknown[0]) == "ORDER_STATE_UNKNOWN")
        self.assertEqual(self.full["reconciliation"]["status"], "SESSION_UNRESOLVED")
        self.assertGreaterEqual(self.full["kpis"]["order_unknown"], 1)

    def test_11_book_outage_and_recovery_linked(self):
        down, up = self.events("RISK_EXIT_BOOK_UNAVAILABLE")[0], self.events("RISK_EXIT_MONITOR_READY")[0]
        self.assertLess(down["event_time_utc"], up["event_time_utc"])
        self.assertEqual(down["trade_id"], self.trades[1]["trade_id"])
        self.assertEqual(up["trade_id"], self.trades[1]["trade_id"])

    def test_13_runtime_events_deduplicated(self):
        raw = [json.loads(line)["status"] for line in (self.root / "events.jsonl").read_text(encoding="utf-8").splitlines()]
        for status in ("ENTRY_FILL_RECONCILED", "EXIT_FILLED", "RISK_EXIT_TRIGGERED", "ORDER_STATE_UNKNOWN"):
            with self.subTest(status=status):
                self.assertEqual(len(self.events(status)), raw.count(status))
        merged = self.events("ENTRY_FILL_RECONCILED")[0]
        self.assertEqual({Path(s["file"]).name for s in merged["sources"]}, {"events.jsonl", "runtime.jsonl"})

    def test_14_sessions_and_restart(self):
        sessions = self.full["sessions"]
        self.assertEqual([s["terminal"] for s in sessions], ["SESSION_FLAT_CONFIRMED", "UNRESOLVED_ACCOUNT_STATE"])
        self.assertEqual(len({s["session_id"] for s in sessions}), 2)
        unresolved = [t for t in self.full["trades"] if t["status"] != "CLOSED"]
        self.assertEqual(len(unresolved), 1)
        self.assertIsNone(unresolved[0]["entry_price"])

    def test_15_session_reconciliation_status(self):
        first = view(self.day, "2026-11-20T13:10:00+00:00")  # 22:10 KST: 세션1 종료 직후
        self.assertEqual(first["reconciliation"]["status"], "PASS")
        self.assertEqual(first["reconciliation"]["event"]["event_type"], "SESSION_FLAT_CONFIRMED")

    def test_18_replay_hides_future(self):
        signal = self.events("SIGNAL")[0]
        at_signal = view(self.day, signal["event_time_utc"])
        self.assertEqual(at_signal["trades"], [])
        self.assertTrue(all(e["trade_id"] is None for e in at_signal["events"] if e["event_type"] == "SIGNAL"))
        cut = datetime.fromisoformat(signal["event_time_utc"])
        self.assertTrue(all(datetime.fromisoformat(b["start_utc"]) + timedelta(minutes=5) <= cut for b in at_signal["bars"]))
        trigger = self.events("RISK_EXIT_TRIGGERED")[0]
        holding = view(self.day, (datetime.fromisoformat(trigger["event_time_utc"]) - timedelta(seconds=1)).isoformat())
        t = holding["trades"][0]
        self.assertEqual(t["status"], "OPEN")
        for key in ("exit_price", "reason", "gross_pnl_usd", "ledger_line", "trigger_price"):
            self.assertIsNone(t[key], key)
        self.assertEqual(holding["kpis"]["trade_count"], 0)

    def test_capture_mapping_uses_real_statuses(self):
        known = set(STATUS_INFO)
        for item in CAPTURE_MAPPING:
            for key in item["statuses"]:
                name = key.split(":")[0]
                if not name.startswith("@"):
                    self.assertIn(name, known, item["capture"])


class ParsingTests(unittest.TestCase):
    def test_12_partial_and_corrupt_jsonl(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "runtime.jsonl"
            path.write_bytes(b'\xef\xbb\xbf{"time_kst":"2026-11-26T09:00:00+09:00","status":"A"}\n{broken\n{"time_kst":"2026-11-26T09:00:01+09:00","st')
            tail = JsonlTail(path)
            tail.poll()
            self.assertEqual([(r[2] or {}).get("status") for r in tail.records], ["A", None])
            self.assertEqual(tail.records[1][3], "CORRUPT_JSON")
            self.assertGreater(tail.pending_tail, 0)
            with path.open("ab") as stream:
                stream.write(b'atus":"B"}\n')
            tail.poll()
            self.assertEqual(tail.records[-1][2]["status"], "B")
            path.write_bytes(b'{"time_kst":"2026-11-26T10:00:00+09:00","status":"C"}\n')  # 교체(크기 감소)
            tail.poll()
            self.assertEqual(tail.replaced, 1)
            self.assertEqual([r[2]["status"] for r in tail.records], ["C"])

    def test_ledger_bom_and_duplicate_trade_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "trades.csv"
            path.write_text("﻿trade_id,gross_pnl_usd\nx,1\nx,2\ny,3\nz,", encoding="utf-8")
            rows, issues = read_ledger(path)
            self.assertEqual([r["trade_id"] for r in rows], ["x", "y"])
            self.assertTrue(any(i.startswith("DUPLICATE_TRADE_ID") for i in issues))
            self.assertIn("INCOMPLETE_LAST_ROW", issues)


class GoldenNovember25Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        collector = ResultsCollector(WEEK06 / "results/trading/MGCZ26", source_mode="HISTORICAL_REPLAY",
                                     engine_running=lambda: False)
        collector.poll()
        cls.day = view(build_day(collector, "2026-11-25"))

    def test_golden_ledger_metrics(self):
        k = self.day["kpis"]
        self.assertEqual((k["trade_count"], k["wins"], k["losses"]), (8, 4, 4))
        self.assertEqual((k["gross_profit_usd"], k["gross_loss_usd"], k["gross_pnl_usd"]), (443.0, -604.0, -161.0))
        self.assertEqual(k["estimated_net_pnl_usd"], -193.0)
        self.assertEqual(k["max_drawdown_usd"], 555.0)
        self.assertEqual((k["stop_loss_count"], k["take_profit_count"], k["time_exit_count"]), (4, 1, 3))

    def test_19_fee_is_estimate_not_actual(self):
        k = self.day["kpis"]
        self.assertEqual(k["fee"]["basis"], "ESTIMATE")
        self.assertEqual(k["fee"]["per_trade_round_trip_usd"], 4.0)
        self.assertFalse(k["actual_fee_recorded"])

    def test_trade5_report_derived_decomposition(self):
        t = next(t for t in self.day["trades"] if t["trade_no"] == 5)
        self.assertEqual((t["entry_price"], t["stop_price"], t["trigger_price"], t["exit_price"]),
                         ("3490.8", "3478.8", "3477.7", "3475.1"))
        self.assertEqual(t["planned_loss_usd"], 120)
        self.assertEqual(t["slippage"]["level_to_trigger_ticks"], 11)
        self.assertEqual(t["slippage"]["trigger_to_fill_ticks"], 26)
        self.assertEqual(t["gross_pnl_usd"], "-157.0")
        self.assertEqual(t["evidence"]["stop_price"], "REPORT_DERIVED")
        self.assertEqual(t["evidence"]["trigger_price"], "REPORT_DERIVED")
        self.assertEqual(t["evidence"]["exit_price"], "LEDGER")

    def test_no_fabricated_signal_or_quotes(self):
        self.assertFalse(any(e["event_type"] == "SIGNAL" for e in self.day["events"]))
        self.assertTrue(all(t["probability_up"] is None for t in self.day["trades"]))
        # 5분봉은 NH 캐시(엔진이 실제로 받은 봉)에서만 온다. 캐시가 없으면 비어 있어야 한다.
        self.assertIn(self.day["bar_source"], ("NONE", "CACHE"))
        if self.day["bar_source"] == "NONE":
            self.assertEqual(self.day["bars"], [])
        else:
            from week06.explorer.collector import read_bars_csv
            cached = {b["start_utc"]: b for b in read_bars_csv(WEEK06 / "results/trading/MGCZ26/cache/MGCZ26.csv")}
            self.assertTrue(all(cached.get(b["start_utc"]) == b for b in self.day["bars"]))
        self.assertEqual(self.day["reconciliation"]["status"], "PASS_REPORT_DERIVED")


class BacktestPageTests(unittest.TestCase):
    def test_backtest_numbers_come_from_summary(self):
        bt = metrics.Backtest(WEEK06 / "results/backtest_through_2026-11-24")
        summary = json.loads((WEEK06 / "results/backtest_through_2026-11-24/summary.json").read_text(encoding="utf-8"))
        expected = {"full": {"baseline": (2165, 18991, 2930, -1484), "atr": (2789, 18106, 2435, -1196),
                             "limited": (1958, 4153, 3590, -287)},
                    "holdout": {"baseline": (50, -1501, 1904, -801), "atr": (64, -222, 687, -212),
                                "limited": (38, -231, 576, -233)}}
        for sample, rows in expected.items():
            table = {r["strategy"]: r for r in bt.table(sample)}
            for key, values in rows.items():
                with self.subTest(sample=sample, key=key):
                    r = table[key]
                    self.assertEqual((r["trade_count"], r["net_pnl_usd"], r["max_drawdown_usd"], r["worst_day_usd"]), values)
                    self.assertEqual(r["net_pnl_usd"], summary[sample]["variants"][key]["metrics"]["net_pnl_usd"])
        same = {r["strategy"]: r for r in bt.same_entry("full")}
        self.assertEqual(same["atr"]["max_drawdown_usd"], 3558)  # 동일 진입에서 MDD 증가도 표시
        curves = bt.curves("full")
        self.assertEqual(round(curves["atr"][-1][1]), 18106)
        self.assertEqual(max(p[2] for p in curves["atr"]), 2435)
        self.assertEqual(bt.summary["assumptions"]["round_trip_cost_usd"], 6)


class NonInterferenceTests(unittest.TestCase):
    def test_20a_server_does_not_import_trading_or_nh(self):
        code = ("import sys, week06.explorer.server, week06.explorer.capture; "
                "print(sorted(m for m in sys.modules if m.startswith('week06.trading')))")
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                             cwd=WEEK06.parent, timeout=120)
        self.assertEqual(out.stdout.strip(), "[]", out.stderr)

    def test_20b_running_engine_files_not_opened(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(generate(Path(tmp))["root"])
            collector = ResultsCollector(root, source_mode="LIVE_DEMO", engine_running=lambda: True)
            opened = []
            real_open = Path.open

            def spy(self, *a, **k):
                opened.append(self.name)
                return real_open(self, *a, **k)
            Path.open = spy
            try:
                collector.poll()
                bars, source = collector.bars("2026-11-20")
            finally:
                Path.open = real_open
            self.assertNotIn("state.json", opened)
            self.assertNotIn("MGCZ26.csv", opened)
            self.assertIsNone(collector.state_snapshot)
            self.assertEqual(collector.state_skipped_reason, "ENGINE_RUNNING_STATE_NOT_OPENED")
            self.assertEqual(source, "OBSERVATION")

    def test_20c_server_is_read_only_and_local(self):
        args = server_parser().parse_args(["--mode", "replay", "--port", "0", "--no-process-probe"])
        server, app = make_server(args)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{server.server_address[1]}"
            for method in ("POST", "PUT", "DELETE"):
                with self.assertRaises(HTTPError) as ctx:
                    urlopen(Request(base + "/api/day", method=method, data=b"{}"), timeout=10)
                self.assertEqual(ctx.exception.code, 405)
            with urlopen(base + "/api/status", timeout=10) as r:
                self.assertEqual(json.loads(r.read())["label"], "HISTORICAL REPLAY")
            with self.assertRaises(HTTPError):
                urlopen(base + "/static/../../trading/nh.py", timeout=10)
        finally:
            server.shutdown()
            server.server_close()
            app.stop.set()
        with self.assertRaises(SystemExit):
            make_server(server_parser().parse_args(["--host", "0.0.0.0", "--port", "0", "--no-process-probe"]))

    def test_20d_observation_tap_never_blocks_or_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            tap = ObservationTap(Path(tmp) / "observation.jsonl", interval=0, maxsize=1)
            tap._stop.set()
            tap._thread.join(timeout=2)  # 기록 스레드를 멈춰 큐를 가득 채운다

            class Broker:
                def get_quote(self):
                    return {"bid": 1, "ask": 2}

            class Engine:
                state = {"position": 1, "pending": None, "entry_signal": {"decision_id": "d", "risk_plan": {}}}

            started = time.monotonic()
            for _ in range(200):
                tap.offer_tick(Broker(), Engine())
            self.assertLess(time.monotonic() - started, 0.5)
            self.assertGreaterEqual(tap.dropped, 199)

            class Broken:
                def get_quote(self):
                    raise RuntimeError("boom")
            tap.offer_tick(Broken(), Engine())
            self.assertEqual(tap.offer_errors, 1)

    def test_20e_observation_tap_writes_snapshot_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "obs.jsonl"
            tap = ObservationTap(path, interval=0)
            state = {"position": 1, "pending": {"side": "LONG"}, "entry_signal": None}

            class Engine:
                pass
            engine = Engine()
            engine.state = state
            tap.offer_tick(None, engine)
            state["pending"]["side"] = "SHORT"  # 거래 스레드가 이후에 바꿔도 기록은 복사본
            tap.close(timeout=3)
            row = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(row["state"]["pending"]["side"], "LONG")

    def test_20f_observe_flag_is_opt_in(self):
        self.assertFalse(trade_parser().parse_args(["--demo-orders"]).observe)
        self.assertTrue(trade_parser().parse_args(["--demo-orders", "--observe"]).observe)


if __name__ == "__main__":
    unittest.main()
