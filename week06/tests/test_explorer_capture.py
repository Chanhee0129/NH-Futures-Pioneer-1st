"""자동 캡처: 이벤트 고정 URL로 촬영하고 manifest·SHA256·이벤트 시각이 일치하는지 검증한다(Playwright 필요)."""
import importlib.util
import json
from pathlib import Path
import tempfile
import threading
import unittest

from week06.explorer import capture
from week06.explorer.fixtures import generate
from week06.explorer.server import make_server, parser as server_parser


@unittest.skipUnless(importlib.util.find_spec("playwright"), "playwright 미설치")
class CaptureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(generate(Path(cls.tmp.name) / "fx")["root"])
        args = server_parser().parse_args(["--mode", "fixture", "--fixture-root", str(root), "--port", "0",
                                           "--no-process-probe"])
        cls.server, cls.app = make_server(args)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.shots = Path(cls.tmp.name) / "shots"
        # 캡처 파일 경로를 week06 기준 상대경로로 기록하므로 임시 폴더도 week06 아래로 매핑한다.
        cls.old_week06 = capture.WEEK06
        capture.WEEK06 = Path(cls.tmp.name)
        data = capture.get_json(cls.base, "/api/capture-candidates", date="2026-11-20")
        cls.trigger = next(c for c in data["candidates"] if c["capture"] == "STOP_LOSS_TRIGGERED")
        worker_args = capture.parser().parse_args(["--url", cls.base, "--mode", "fixture", "--date", "2026-11-20",
                                                   "--event", cls.trigger["event_id"], "--once",
                                                   "--out", str(cls.shots)])
        cls.code = capture.Worker(worker_args).run()
        cls.manifest_path = cls.shots / "20261120" / "screenshot_manifest.json"

    @classmethod
    def tearDownClass(cls):
        capture.WEEK06 = cls.old_week06
        cls.server.shutdown()
        cls.server.server_close()
        cls.app.stop.set()
        cls.tmp.cleanup()

    def test_16_capture_written_for_real_event(self):
        self.assertEqual(self.code, 0)
        manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        entries = [c for c in manifest["captures"] if c["capture_status"] == "OK"]
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        png = Path(self.tmp.name) / entry["screenshot_path"]
        self.assertTrue(png.exists())
        self.assertEqual(png.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
        self.assertRegex(png.name, r"^01_stop_loss_trigger_20261120_\d{6}\.png$")
        self.assertEqual(entry["capture_class"], "TEST_FIXTURE_CAPTURE")
        self.assertIn("as_of=", entry["url"])
        self.assertIn(self.trigger["event_id"], entry["url"])

    def test_17_metadata_matches_event_and_file(self):
        result = capture.verify_manifest(self.manifest_path, self.base)
        self.assertTrue(result["pass"], result)
        entry = json.loads(self.manifest_path.read_text(encoding="utf-8"))["captures"][0]
        self.assertEqual(entry["event_time"], self.trigger["event_time_utc"])
        self.assertEqual(entry["event_id"], self.trigger["event_id"])
        for key in ("screenshot_path", "event_id", "decision_id", "trade_id", "event_time", "captured_at",
                    "capture_delay_ms", "source_mode", "capture_mode", "original_event_reference",
                    "screenshot_sha256", "capture_status"):
            self.assertIn(key, entry)

    def test_tampered_file_is_detected(self):
        entry = json.loads(self.manifest_path.read_text(encoding="utf-8"))["captures"][0]
        png = Path(self.tmp.name) / entry["screenshot_path"]
        original = png.read_bytes()
        try:
            png.write_bytes(original + b"x")
            result = capture.verify_manifest(self.manifest_path)
            self.assertFalse(result["pass"])
            self.assertEqual(result["problems"][0]["problem"], "SHA256_MISMATCH")
        finally:
            png.write_bytes(original)


if __name__ == "__main__":
    unittest.main()
