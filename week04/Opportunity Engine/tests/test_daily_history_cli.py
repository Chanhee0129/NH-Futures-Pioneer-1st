"""일봉 진단의 인증·기록 경계와 기존 매매 설정 불변을 검사한다."""
from contextlib import redirect_stdout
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
from tests.helpers import config


class DailyHistoryCLITests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.config_path = self.base / "config.json"
        self.config_path.write_text(json.dumps(config().to_dict()), encoding="utf-8")
        self.args = SimpleNamespace(config=str(self.config_path), env_file=None,
                                    calendar_days=180, output=str(self.base / "output"))

    def test_daily_probe_never_changes_engine_or_claims_beta_readiness(self):
        before = self.config_path.read_bytes()
        def probe(cfg, token, *, now, calendar_days):
            self.assertEqual(calendar_days, 180)
            self.assertEqual(token, "private-daily-token")
            return {"status": "success", "requests": 2, "legs": {},
                    "common_close_count": 61, "close_count_sufficient": True,
                    "common_positive_close_dates": ["2026-11-05", "2026-11-06"]}
        with patch("opportunity.environment.load_live_environment", return_value={"NH_ENV": "DEMO"}), \
             patch("opportunity.nh_websocket.DemoSessionProvider") as provider, \
             patch("opportunity.daily_history.probe_daily_history", probe), \
             patch("opportunity.nh_websocket.NHWebSocketClient", side_effect=AssertionError("수신 금지")), \
             patch.object(run, "OpportunityEngine", side_effect=AssertionError("엔진 생성 금지")), \
             patch("asyncio.run", side_effect=AssertionError("이벤트 루프 금지")):
            provider.return_value.get_access_token.return_value = "private-daily-token"
            directory, result = run.execute_check_history_daily(self.args)
            provider.return_value.get_access_token.assert_called_once_with()
        self.assertTrue(result["close_count_sufficient"])
        self.assertFalse(result["calibration_ready"])
        self.assertFalse(result["history_loaded"])
        self.assertEqual(result["orders_sent"], 0)
        self.assertEqual(result["authentication"], {"token_source": "app_key", "token_acquired": True})
        self.assertEqual(result["counts"]["ws_messages"], 0)
        self.assertEqual(self.config_path.read_bytes(), before)
        self.assertTrue((directory / "daily_history_report.json").exists())
        for path in directory.iterdir():
            self.assertNotIn("private-daily-token", path.read_text(encoding="utf-8"))

    def test_auth_failure_is_recorded_without_exposing_exception(self):
        with patch("opportunity.environment.load_live_environment", return_value={"NH_ENV": "DEMO"}), \
             patch("opportunity.nh_websocket.DemoSessionProvider") as provider, \
             patch("opportunity.daily_history.probe_daily_history") as probe:
            provider.return_value.get_access_token.side_effect = RuntimeError("Bearer private-daily-secret")
            directory, result = run.execute_check_history_daily(self.args)
        probe.assert_not_called()
        self.assertEqual(result["stopped_reason"], "history_authentication_failed")
        self.assertFalse(result["authentication"]["token_acquired"])
        for path in directory.iterdir():
            self.assertNotIn("private-daily-secret", path.read_text(encoding="utf-8"))

    def test_invalid_period_precedes_credential_access(self):
        self.args.calendar_days = 366
        with patch("opportunity.environment.load_live_environment") as loader:
            with self.assertRaises(ValueError):
                run.execute_check_history_daily(self.args)
        loader.assert_not_called()

    def test_cli_daily_range_default_and_partial_exit(self):
        with patch.object(run, "execute_check_history_daily", return_value=(self.base, {"availability_status": "partial"})) as handler, \
             redirect_stdout(io.StringIO()):
            result = run.main(["check-history-daily", "--config", str(self.config_path)])
        self.assertEqual(result, 1)
        self.assertEqual(handler.call_args.args[0].calendar_days, 180)


if __name__ == "__main__":
    unittest.main()
