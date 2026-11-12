"""날짜별 조회 진단은 인증·조회만 수행하고 매매용 엔진 상태를 만들지 않는다."""
from contextlib import redirect_stdout
from datetime import datetime, timedelta
import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import run
from opportunity.models import KST
from tests.helpers import config


class HistoryRangeCLITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.config_path = self.base / "config.json"
        self.config_path.write_text(json.dumps(config().to_dict()), encoding="utf-8")
        self.args = SimpleNamespace(config=str(self.config_path), env_file=None,
                                    weekdays=20, output=str(self.base / "output"))

    def test_range_check_uses_token_without_websocket_or_engine(self):
        calls = []
        class Provider:
            def __init__(self, **kwargs):
                pass
            def get_access_token(self):
                calls.append("token")
                return "private-range-test-token"
            def __call__(self):
                raise AssertionError("웹소켓 키 요청 금지")
        def probe(cfg, token, *, now, weekdays):
            self.assertEqual(token, "private-range-test-token")
            self.assertEqual(weekdays, 20)
            calls.append("probe")
            return {"mode": "domestic_demo_history_probe", "status": "partial", "days": [],
                    "requests": 40, "requested_weekdays": 20, "checked_weekdays": 20,
                    "weekdays_with_both_legs": 2, "common_bars": 100,
                    "return_samples": 98, "time_label": "unverified"}
        with patch("opportunity.environment.load_live_environment", return_value={"NH_ENV": "DEMO"}), \
             patch("opportunity.nh_websocket.DemoSessionProvider", Provider), \
             patch("opportunity.history_probe.probe_history", probe), \
             patch("opportunity.nh_websocket.NHWebSocketClient", side_effect=AssertionError("수신 금지")), \
             patch.object(run, "OpportunityEngine", side_effect=AssertionError("엔진 초기화 금지")), \
             patch("asyncio.run", side_effect=AssertionError("이벤트 루프 금지")):
            directory, result = run.execute_check_history_range(self.args)
        self.assertEqual(calls, ["token", "probe"])
        self.assertEqual(result["weekdays_with_both_legs"], 2)
        self.assertEqual(result["counts"]["ws_messages"], 0)
        self.assertEqual(result["orders_sent"], 0)
        self.assertFalse(result["history_loaded"])
        self.assertFalse(result["websocket_connection_tested"])
        self.assertTrue((directory / "history_range_report.json").exists())
        for path in directory.iterdir():
            self.assertNotIn("private-range-test-token", path.read_text(encoding="utf-8"))

    def test_authentication_failure_is_saved_without_raw_error_or_chart_request(self):
        with patch("opportunity.environment.load_live_environment", return_value={"NH_ENV": "DEMO"}), \
             patch("opportunity.nh_websocket.DemoSessionProvider") as provider, \
             patch("opportunity.history_probe.probe_history") as probe:
            provider.return_value.get_access_token.side_effect = RuntimeError("Bearer private-secret")
            directory, result = run.execute_check_history_range(self.args)
        probe.assert_not_called()
        self.assertEqual(result["stopped_reason"], "history_authentication_failed")
        self.assertEqual(result["requests"], 0)
        for path in directory.iterdir():
            self.assertNotIn("private-secret", path.read_text(encoding="utf-8"))

    def test_invalid_range_is_rejected_before_reading_credentials(self):
        self.args.weekdays = 21
        with patch("opportunity.environment.load_live_environment") as loader:
            with self.assertRaises(ValueError):
                run.execute_check_history_range(self.args)
        loader.assert_not_called()

    def test_cli_status_preserves_partial_availability(self):
        for status, expected in (("success", 0), ("partial", 1), ("failed", 1)):
            with self.subTest(status=status), \
                 patch.object(run, "execute_check_history_range", return_value=(self.base, {"availability_status": status})) as handler, \
                 redirect_stdout(io.StringIO()) as output:
                code = run.main(["check-history-range", "--config", str(self.config_path), "--weekdays", "5"])
                self.assertEqual(code, expected)
                self.assertEqual(handler.call_args.args[0].weekdays, 5)
                self.assertEqual(json.loads(output.getvalue())["availability_status"], status)

    def test_summary_keeps_failure_reasons_and_does_not_claim_calibration(self):
        result = run.history_range_summary({"status": "partial", "days": [
            {"legs": {"TEST_NAVER": {"status": "failed", "reason": "chart_count_mismatch"},
                      "TEST_INDEX": {"status": "available"}}}]})
        self.assertEqual(result["failed_queries"], 1)
        self.assertEqual(result["failure_reasons"], ["chart_count_mismatch"])
        self.assertFalse(result["history_loaded"])
        self.assertNotIn("beta", result)
        self.assertNotIn("calibration_ready", result)

    def test_windows_check_queries_only_selected_leg_and_saves_safe_report(self):
        target = datetime.now(KST).date() - timedelta(days=1)
        while target.weekday() >= 5:
            target -= timedelta(days=1)
        self.args.date = target.isoformat()
        self.args.leg = "naver"
        def probe(cfg, token, *, now, target_date, leg):
            self.assertEqual(target_date, target)
            self.assertEqual(leg, "naver")
            return {"status": "partial", "target_date": target.isoformat(), "symbol": cfg.naver.symbol,
                    "requests": 2, "available_windows": 1, "positive_volume_rows": 20,
                    "windows": [{"start_time": "094000", "end_time": "095900", "status": "available"},
                                {"start_time": "130000", "end_time": "131900", "status": "failed", "reason": "history_timeout"}]}
        with patch("opportunity.environment.load_live_environment", return_value={"NH_ENV": "DEMO"}), \
             patch("opportunity.nh_websocket.DemoSessionProvider") as provider, \
             patch("opportunity.history_probe.probe_history_windows", probe), \
             patch("opportunity.nh_websocket.NHWebSocketClient", side_effect=AssertionError("수신 금지")), \
             patch.object(run, "OpportunityEngine", side_effect=AssertionError("엔진 초기화 금지")):
            provider.return_value.get_access_token.return_value = "private-window-token"
            directory, result = run.execute_check_history_windows(self.args)
        self.assertEqual(result["coverage"], "sample_windows_only")
        self.assertFalse(result["history_loaded"])
        self.assertEqual(result["orders_sent"], 0)
        self.assertEqual(result["windows"][1]["reason"], "history_timeout")
        for path in directory.iterdir():
            self.assertNotIn("private-window-token", path.read_text(encoding="utf-8"))

    def test_windows_future_date_is_rejected_before_authentication(self):
        self.args.date = (datetime.now(KST).date() + timedelta(days=7)).isoformat()
        with patch("opportunity.environment.load_live_environment") as loader:
            with self.assertRaises(ValueError):
                run.execute_check_history_windows(self.args)
        loader.assert_not_called()

    def test_windows_cli_routes_date_and_selected_leg(self):
        with patch.object(run, "execute_check_history_windows", return_value=(self.base, {"availability_status": "partial"})) as handler, \
             redirect_stdout(io.StringIO()):
            code = run.main(["check-history-windows", "--config", str(self.config_path),
                             "--date", "2026-11-05", "--leg", "naver"])
        self.assertEqual(code, 1)
        self.assertEqual(handler.call_args.args[0].date, "2026-11-05")
        self.assertEqual(handler.call_args.args[0].leg, "naver")


if __name__ == "__main__":
    unittest.main()
