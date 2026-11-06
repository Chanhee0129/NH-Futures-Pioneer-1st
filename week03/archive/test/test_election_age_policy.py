"""개표 자료 경과 시간 필터 해제 검증. 외부 접속·실제 모델·주문 호출 없음."""
from datetime import timedelta
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from week03.archive.test.test_run_new import AT, candidate, judgment, run, settings, snapshot


def old_election():
    row = snapshot(at=AT - timedelta(seconds=828))
    row.update(received_at=AT.isoformat(), requested_at=(AT - timedelta(seconds=1)).isoformat())
    return row


class ElectionAgePolicyTests(unittest.TestCase):
    def test_defaults_allow_old_election_and_poll_both_apis_every_thirty_seconds(self):
        _, config, _ = settings()
        self.assertEqual(config["risk_interval"], 30)
        self.assertEqual(config["election_interval"], 30)
        self.assertEqual(config["election_max_age"], 0)
        self.assertEqual(run.NH_QUOTE_OUTAGE_SECONDS, 300)

    def test_old_election_keeps_actual_age_without_claiming_freshness(self):
        context = run.election_context(old_election(), None, AT)
        self.assertTrue(context["usable"])
        self.assertFalse(context["age_filter_enabled"])
        self.assertEqual(context["relay_age_seconds"], 828)
        self.assertEqual(context["max_age_seconds"], 0)
        self.assertFalse(context["original_authority_freshness_verified"])

    def test_positive_optional_limit_still_rejects_old_election(self):
        context = run.election_context(old_election(), None, AT, max_age_seconds=300)
        self.assertFalse(context["usable"])
        self.assertTrue(context["age_filter_enabled"])
        self.assertEqual(context["unavailable_reason"], "ELECTION_STALE_RELAY_OR_RECEIPT")

    def test_disabling_age_limit_does_not_accept_invalid_data(self):
        mutations = [lambda r: r.update(status="ERROR", error="ELECTION_INCOMPLETE_READ"),
                     lambda r: r.update(data_as_of=(AT + timedelta(seconds=1)).isoformat()),
                     lambda r: r.update(data_as_of="invalid"),
                     lambda r: r["summary"].update(coverage_complete=False)]
        for mutate in mutations:
            with self.subTest(mutate=mutate):
                row = old_election()
                mutate(row)
                self.assertFalse(run.election_context(row, None, AT, max_age_seconds=0)["usable"])

    def test_cli_accepts_zero_limit_and_rejects_negative_limit(self):
        args, _, _ = settings()
        args.election_max_age = 0
        args.election_interval = 30
        with patch.object(run, "now_utc", return_value=AT):
            self.assertEqual(run.configuration(args)[0]["election_max_age"], 0)
            args.election_max_age = -1
            with self.assertRaises(ValueError):
                run.configuration(args)


class OldElectionInferenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(self.tmp.cleanup)
        self.guard = patch.object(run.request, "build_opener", side_effect=AssertionError("외부 접속 금지"))
        self.guard.start()
        self.addCleanup(self.guard.stop)

    def reviewer(self, policy="shadow", max_age=0, row=None):
        _, config, _ = settings(policy)
        config["election_max_age"] = max_age
        election = row or old_election()
        source = Mock()
        source.context.side_effect = lambda at, limit: run.election_context(election, None, at, max_age_seconds=limit)
        journal = run.Journal(Path(self.tmp.name) / policy / str(max_age))
        client = Mock()
        reviewer = run.CandidateReviewer(journal, config, "fixture", source, client=client)
        return reviewer, client

    def submit_and_infer(self, reviewer, client):
        signal = candidate()
        with patch("sys.stdout", new=io.StringIO()):
            reviewer.submit(signal, AT)
            record = reviewer.records[run.review_key(signal, "fixture")]
            self.assertEqual(record["status"], "PENDING")
            self.assertTrue(record["inference_requested"])

            def infer(payload):
                reviewer.stopped.set()
                return {"status": "OK", "decision": judgment(payload),
                        "completed_at": (AT + timedelta(seconds=1)).isoformat()}

            client.infer.side_effect = infer
            reviewer._work()
            reviewer.drain()
        client.infer.assert_called_once()
        self.assertEqual(record["status"], "OK")
        self.assertEqual(record["payload"]["election"]["relay_age_seconds"], 828)
        return signal, record

    def test_thirteen_minute_old_data_reaches_model_in_shadow_and_gate(self):
        for policy in ("shadow", "gate"):
            with self.subTest(policy=policy):
                reviewer, client = self.reviewer(policy)
                signal, record = self.submit_and_infer(reviewer, client)
                self.assertEqual(reviewer.gate_blockers(signal, AT + timedelta(seconds=2)), [])
                self.assertEqual(record["decision"]["semantic_decision"], "ALLOW")

    def test_disabled_election_limit_does_not_expire_input_at_five_minutes(self):
        reviewer, client = self.reviewer("gate")
        signal, _ = self.submit_and_infer(reviewer, client)
        self.assertEqual(reviewer.gate_blockers(signal, AT + timedelta(seconds=301)), [])
        self.assertEqual(reviewer.gate_blockers(signal, AT + timedelta(seconds=601)), ["LLM_CANDIDATE_EXPIRED"])

    def test_positive_limit_skips_inference_without_model_abstain(self):
        reviewer, client = self.reviewer("gate", max_age=300)
        signal = candidate()
        with patch("sys.stdout", new=io.StringIO()):
            reviewer.submit(signal, AT)
        record = reviewer.records[run.review_key(signal, "fixture")]
        self.assertEqual(record["status"], "SKIPPED_DATA")
        self.assertFalse(record["inference_requested"])
        self.assertIsNone(record["decision"])
        client.infer.assert_not_called()

    def test_unavailable_election_still_skips_inference_with_zero_limit(self):
        reviewer, client = self.reviewer(row={"status": "ERROR", "error": "ELECTION_HTTP_FAILURE"})
        signal = candidate()
        with patch("sys.stdout", new=io.StringIO()):
            reviewer.submit(signal, AT)
        record = reviewer.records[run.review_key(signal, "fixture")]
        self.assertEqual(record["status"], "SKIPPED_DATA")
        self.assertFalse(record["inference_requested"])
        client.infer.assert_not_called()


if __name__ == "__main__":
    unittest.main()
