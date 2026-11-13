"""실행 중 거래를 건드리지 않고 로그에서 필요한 상태만 읽는지 확인한다."""
from contextlib import redirect_stderr
from io import StringIO
import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest
import sys

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
from opportunity.watch import watch_events


class WatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory(prefix="watch_test_", dir=BASE / "results")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)

    def test_latest_run_hides_quote_noise_and_preserves_safe_failure(self):
        old = self.base / "results/approved_pipeline_demo_20261109/events.jsonl"
        new = self.base / "results/approved_pipeline_demo_20261110/events.jsonl"
        old.parent.mkdir(parents=True)
        new.parent.mkdir(parents=True)
        old.write_text('{"status":"candidate"}\n', encoding="utf-8")
        secret = "FAKE_PRIVATE_WATCH_TOKEN_NEVER_REAL"
        rows = [dict(status="quote_refreshed", reason=secret),
                dict(status="volume_recovered", reason=secret),
                dict(status="decision_response_blocked", reason="llm_review_validation_failed", token=secret)]
        new.write_text("\n".join(json.dumps(row) for row in rows) + "\ninvalid\n", encoding="utf-8")
        original = new.read_bytes()
        output = StringIO()
        with redirect_stderr(output), patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("네트워크 금지")):
            self.assertEqual(watch_events(self.base, follow=False), 0)
        shown = output.getvalue()
        self.assertIn("llm_review_validation_failed", shown)
        for hidden in (secret, "quote_refreshed", "volume_recovered", '"candidate"'):
            self.assertNotIn(hidden, shown)
        self.assertEqual(new.read_bytes(), original)

    def test_follow_waits_for_complete_utf8_record_and_ends_when_run_finishes(self):
        path = self.base / "events.jsonl"
        path.write_bytes(b"")
        raw = (json.dumps({"event": "entry_blocked", "reason": "account_precheck_failed",
                           "unused": "한글"}, ensure_ascii=False) + "\n").encode("utf-8")
        split = raw.index("한글".encode("utf-8")) + 1
        parts = [raw[:split], raw[split:]]
        def append(_):
            with path.open("ab") as source:
                source.write(parts.pop(0))
            if not parts:
                (path.parent / "summary.json").write_text("{}", encoding="utf-8")
        output = StringIO()
        with redirect_stderr(output):
            self.assertEqual(watch_events(self.base, input_path=path, sleep=append), 0)
        self.assertEqual(output.getvalue().count('"status": "entry_blocked"'), 1)
        self.assertIn("이번 후보 진입 안 됨", output.getvalue())

    def test_cli_watch_does_not_initialize_trading_or_read_credentials(self):
        path = self.base / "events.jsonl"
        path.write_text('{"status":"expired","reason":"candidate_expired"}\n', encoding="utf-8")
        spec = importlib.util.spec_from_file_location("_watch_cli_test", BASE / "run.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with redirect_stderr(StringIO()), \
             patch("opportunity.environment.load_live_environment", side_effect=AssertionError("인증 읽기 금지")), \
             patch("opportunity.pipeline_commands.run_pipeline", side_effect=AssertionError("거래 실행 금지")), \
             patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("네트워크 금지")):
            self.assertEqual(module.main(["watch", "--input", str(path), "--once"]), 0)


if __name__ == "__main__":
    unittest.main()
