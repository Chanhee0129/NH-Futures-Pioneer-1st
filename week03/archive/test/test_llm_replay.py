"""과거 입력 재평가의 시점·원본 보존 검사. 실제 모델·네트워크·주문 호출 없음."""
import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from week03.archive.test import replay_llm_case as replay


class ReplayTests(unittest.TestCase):
    def test_prepare_preserves_all_observations_and_original_file(self):
        before = replay.SOURCE_CASE.read_bytes()
        original = json.loads(before)["payload"]
        payload, report = replay.prepare()
        for key in original:
            if key != "election":
                self.assertEqual(payload[key], original[key])
        changed = {"usable", "max_age_seconds", "age_filter_enabled", "freshness_scope", "unavailable_reason"}
        for key in original["election"].keys() - changed:
            self.assertEqual(payload["election"][key], original["election"][key])
        self.assertEqual(payload["political"]["reference"], .905)
        self.assertEqual(payload["political"]["current"], .915)
        self.assertEqual(payload["horizon_minutes"], 60)
        self.assertTrue(payload["election"]["usable"])
        self.assertEqual(report["orders_generated"], 0)
        self.assertFalse(report["future_election_or_trade_outcome_added"])
        self.assertEqual(replay.SOURCE_CASE.read_bytes(), before)

    def test_one_mock_inference_no_broker_or_source_fetch_and_separate_report(self):
        before = replay.SOURCE_CASE.read_bytes()
        client = Mock()
        client.infer.return_value = {"status": "OK", "decision": {"semantic_decision": "ABSTAIN", "reason": "모의 응답"},
                                     "completed_at": "2026-11-04T01:20:00+00:00", "error": None}
        with TemporaryDirectory(dir=Path(__file__).parent) as tmp, \
             patch.object(replay, "ROOT", Path(tmp)), \
             patch.object(replay.run, "QwenLocal", return_value=client), \
             patch.object(replay.run, "NHClient", side_effect=AssertionError("계좌 접근 금지")), \
             patch.object(replay.run, "credentials", side_effect=AssertionError("인증정보 접근 금지")), \
             patch.object(replay.run, "fetch_election_snapshot", side_effect=AssertionError("새 개표 수신 금지")), \
             patch.object(replay.run.request, "build_opener", side_effect=AssertionError("외부 접속 금지")):
            # 코드 해시는 실제 실행기 경로를 읽도록 준비를 먼저 완료한다.
            with patch.object(replay, "prepare", return_value=self.prepared()):
                directory, report = replay.replay_once()
            self.assertTrue((directory / "input.json").is_file())
            self.assertEqual(json.loads((directory / "report.json").read_text(encoding="utf-8"))["status"], "OK")
        client.infer.assert_called_once()
        self.assertEqual(report["orders_generated"], 0)
        self.assertFalse(report["original_trading_decision"])
        self.assertEqual(replay.SOURCE_CASE.read_bytes(), before)

    @staticmethod
    def prepared():
        original_root = replay.SOURCE_CASE.parents[3]
        with patch.object(replay, "ROOT", original_root):
            return replay.prepare()

    def test_other_skip_reason_or_tampered_hash_is_rejected(self):
        original = json.loads(replay.SOURCE_CASE.read_text(encoding="utf-8"))
        for mutation in (lambda c: c.update(error="other_error"),
                         lambda c: c.update(input_sha256="wrong"),
                         lambda c: c.update(prompt_sha256="wrong")):
            with self.subTest(mutation=mutation), TemporaryDirectory(dir=Path(__file__).parent) as tmp:
                data = copy.deepcopy(original)
                mutation(data)
                path = Path(tmp) / "case.json"
                path.write_text(json.dumps(data), encoding="utf-8")
                with self.assertRaises(ValueError):
                    replay.prepare(path)

    def test_prepare_only_never_constructs_model_client(self):
        prepared = replay.prepare()
        with TemporaryDirectory(dir=Path(__file__).parent) as tmp, \
             patch.object(replay, "ROOT", Path(tmp)), patch.object(replay, "prepare", return_value=prepared), \
             patch.object(replay.run, "QwenLocal", side_effect=AssertionError("모델 호출 금지")):
            _, report = replay.replay_once(prepare_only=True)
        self.assertEqual(report["status"], "PREPARED")
        self.assertFalse(report["inference_requested"])


if __name__ == "__main__":
    unittest.main()
