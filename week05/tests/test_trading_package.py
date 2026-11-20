"""제출용 실행 파일만 복사해 접속 없이 예측·도움말·자산 검사를 확인한다."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest


ROOT = Path(__file__).resolve().parents[1]
MODEL_SHA256 = "46d748cc310d493312c7df5e54371c117b7cbf54e4faf81b761fc5a4a21a8cf4"

# 접속을 시도하면 즉시 실패한다. 키·계좌·시세 API 없이 실행해야 하는 검사다.
BLOCK_NETWORK = """
import socket

def forbidden_network(*args, **kwargs):
    raise AssertionError("패키지 오프라인 검사 중 네트워크 접속을 시도했습니다.")

socket.socket.connect = forbidden_network
socket.socket.connect_ex = forbidden_network
socket.create_connection = forbidden_network
"""


class StandaloneTradingPackageTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="week05_submission_")
        self.addCleanup(self.temporary.cleanup)
        self.workspace = Path(self.temporary.name)
        self.week = self.workspace / "week05"
        self.week.mkdir()
        shutil.copy2(ROOT / "run.py", self.week / "run.py")
        shutil.copy2(ROOT / "requirements.txt", self.week / "requirements.txt")
        shutil.copytree(
            ROOT / "trading", self.week / "trading",
            ignore=shutil.ignore_patterns("runtime", "__pycache__", "*.pyc"),
        )
        for name in ("data", "models", "scripts", "docs", "tests", ".env"):
            self.assertFalse((self.week / name).exists(), name)

    def isolated(self, code):
        # -I로 기존 PYTHONPATH와 사용자 site 설정의 영향을 배제한다.
        program = (BLOCK_NETWORK + "\nimport sys\nfrom pathlib import Path\n"
                   + "sys.dont_write_bytecode = True\n"
                   + "sys.path.insert(0, str(Path.cwd()))\n" + textwrap.dedent(code))
        environment = os.environ.copy()
        environment["PYTHONIOENCODING"] = "utf-8"
        result = subprocess.run(
            [sys.executable, "-I", "-c", program], cwd=self.workspace,
            env=environment, capture_output=True, encoding="utf-8", errors="replace", timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def test_model_predicts_without_research_folders_or_network(self):
        output = self.isolated("""
            import json
            import math
            import pandas as pd
            from week05.trading.model import FrozenModel

            model = FrozenModel(Path.cwd() / "week05")
            starts = pd.date_range("2026-11-19 09:00", periods=105, freq="5min", tz="Asia/Seoul")
            rows = []
            for index, start in enumerate(starts):
                close = 3740.0 + index * 0.025 + 0.4 * math.sin(index / 4)
                rows.append({"start_utc": start.tz_convert("UTC"), "ticker": "MGCZ26",
                             "open": close - 0.1, "high": close + 0.3,
                             "low": close - 0.4, "close": close, "volume": 1000 + index})
            now = (starts[-1] + pd.Timedelta(minutes=5, seconds=3)).to_pydatetime()
            signal = model.predict(pd.DataFrame(rows), now)
            assert len(signal["features"]) == 12
            assert all(math.isfinite(value) for value in signal["features"].values())
            assert 0 <= signal["probability_up"] <= 1
            assert signal["volume_history_count"] >= 5
            assert signal["history_count"] == 105
            assert signal["side"] == ("LONG" if signal["probability_up"] >= 0.5 else "SHORT")
            print(json.dumps({"probability_up": signal["probability_up"],
                              "feature_count": len(signal["features"]),
                              "model_hash": signal["model_hash"]}))
        """)
        result = json.loads(output.strip())
        self.assertEqual(result["model_hash"], MODEL_SHA256)
        self.assertEqual(result["feature_count"], 12)
        self.assertGreaterEqual(result["probability_up"], 0)
        self.assertLessEqual(result["probability_up"], 1)
        self.assertFalse((self.week / "data").exists())
        self.assertFalse((self.week / "models").exists())

    def test_trade_help_runs_without_research_folders_or_network(self):
        output = self.isolated("""
            import runpy
            sys.argv = [str(Path.cwd() / "week05/run.py"), "--trade", "--help"]
            runpy.run_path(sys.argv[0], run_name="__main__")
        """)
        self.assertIn("--demo-orders", output)
        self.assertIn("--probe", output)
        self.assertFalse((self.week / "results").exists())

    def test_tampered_model_or_volume_baseline_is_rejected(self):
        selection = json.loads((self.week / "trading/assets/selected_model.json").read_text(encoding="utf-8-sig"))
        manifest = json.loads((self.week / "trading/assets/runtime_manifest.json").read_text(encoding="utf-8-sig"))
        paths = (self.week / selection["model_path"], self.week / manifest["volume_history_path"])
        for path in paths:
            with self.subTest(asset=path.name):
                original = path.read_bytes()
                try:
                    path.write_bytes(original + b" ")
                    output = self.isolated("""
                        from week05.trading.model import FrozenModel, ModelError
                        try:
                            FrozenModel(Path.cwd() / "week05")
                        except ModelError:
                            print("ASSET_REJECTED")
                        else:
                            raise AssertionError("변조한 매매 자산을 허용했습니다.")
                    """)
                    self.assertIn("ASSET_REJECTED", output)
                finally:
                    path.write_bytes(original)


if __name__ == "__main__":
    unittest.main()
