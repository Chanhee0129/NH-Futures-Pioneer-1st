"""비교 명령의 저장·인증·기존 설정 보존을 네트워크 없이 검증한다."""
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
from opportunity.stock_comparison import collect_stock_comparison
from tests.test_stock_comparison import FakeComparisonHTTP, NOW, TOKEN, comparison_config


class StockComparisonCLITests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.config_path = self.base / "config.json"
        self.config_path.write_text(json.dumps(comparison_config().to_dict()), encoding="utf-8")
        self.args = SimpleNamespace(config=str(self.config_path), env_file=None,
                                    calendar_days=180, output=str(self.base / "output"))

    def test_complete_collection_is_saved_without_secrets_or_config_change(self):
        before = self.config_path.read_bytes()
        fake = FakeComparisonHTTP()

        def collect(config, token, **kwargs):
            return collect_stock_comparison(config, token, now=NOW, http=fake, clock=lambda: NOW)

        with patch("opportunity.environment.load_live_environment", return_value={"NH_ENV": "DEMO", "NH_APP_KEY": "private-key"}), \
             patch("opportunity.nh_websocket.DemoSessionProvider") as provider, \
             patch("opportunity.stock_comparison.collect_stock_comparison", collect), \
             patch.object(run, "OpportunityEngine", side_effect=AssertionError("엔진 실행 금지")), \
             patch("opportunity.nh_websocket.NHWebSocketClient", side_effect=AssertionError("수신 금지")):
            provider.return_value.get_access_token.return_value = TOKEN
            directory, summary = run.execute_compare_stocks(self.args)
        self.assertEqual(summary["availability_status"], "success")
        self.assertEqual(summary["common_return_samples"], 35)
        self.assertEqual(summary["requests"], 8)
        self.assertFalse(summary["live_configuration_changed"])
        self.assertEqual(summary["orders_sent"], 0)
        self.assertEqual(self.config_path.read_bytes(), before)
        for filename in ("stock_comparison_report.json", "stock_comparison_summary.json", "stock_comparison.md"):
            text = (directory / filename).read_text(encoding="utf-8")
            self.assertNotIn(TOKEN, text)
            self.assertNotIn("private-key", text)
        self.assertIn("삼성전자", (directory / "stock_comparison.md").read_text(encoding="utf-8"))

    def test_auth_failure_records_safe_reason_and_never_fetches_market_data(self):
        with patch("opportunity.environment.load_live_environment", return_value={"NH_ENV": "DEMO"}), \
             patch("opportunity.nh_websocket.DemoSessionProvider") as provider, \
             patch("opportunity.stock_comparison.collect_stock_comparison") as collect:
            provider.return_value.get_access_token.side_effect = RuntimeError("Bearer private-failed-token")
            directory, summary = run.execute_compare_stocks(self.args)
        collect.assert_not_called()
        self.assertEqual(summary["stopped_reason"], "authentication_failed")
        self.assertEqual(summary["availability_status"], "failed")
        for path in directory.iterdir():
            self.assertNotIn("private-failed-token", path.read_text(encoding="utf-8"))

    def test_cli_partial_result_and_default_query_span(self):
        with patch.object(run, "execute_compare_stocks", return_value=(self.base, {"availability_status": "partial"})) as handler, \
             redirect_stdout(io.StringIO()):
            code = run.main(["compare-stocks", "--config", str(self.config_path)])
        self.assertEqual(code, 1)
        self.assertEqual(handler.call_args.args[0].calendar_days, 180)


if __name__ == "__main__":
    unittest.main()
