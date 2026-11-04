"""새 독립 실행기의 개표 해석·후보 심사·주문 분리 검사. 외부 접속 없음."""
import copy
from datetime import datetime, timedelta, timezone
from http.client import HTTPException, IncompleteRead
import importlib.util
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import MagicMock, Mock, call, patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("week03_new_run_test_target", ROOT / "run_new.py")
run = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(run)
AT = datetime(2026, 11, 4, 0, 0, tzinfo=timezone.utc)


def settings(policy="gate"):
    args = run.make_parser().parse_args(["--mode", "collect", "--date", "2026-11-04",
        "--start", "09:00", "--end", "23:30", "--llm-policy", policy])
    with patch.object(run, "now_utc", return_value=AT):
        config, session = run.configuration(args)
    return args, config, session


def candidate():
    return {"id": "1", "created_at": AT.isoformat(), "reference_generation": 1,
            "side": 1, "reference": .70, "p": .72, "source_price_freshness_verified": False}


def election_data(at=AT):
    contests = []
    for state in sorted(run.ELECTION_STATES):
        contests.append({"id": "senate:" + state, "chamber": "senate",
            "jurisdiction": {"country": "US", "state": state}, "seats": 1,
            "special": state in {"FL", "OH"}, "totalVotes": 0, "reportingPct": 0,
            "updatedAt": at.isoformat(), "call": None,
            "candidates": [{"id": state + party, "name": state + party,
                            "group": party, "votes": 0, "pct": 0, "winner": False}
                           for party in ("D", "R")]})
    return {"test": False, "generatedAt": at.isoformat(), "dataAsOf": at.isoformat(),
            "election": {"country": "US", "date": "2026-11-03",
                         "chambers": [{"id": "senate", "seats": 100, "up": 35,
                                       "holdover": {"D": 32, "R": 31, "I": 2}}]},
            "contests": contests}


def snapshot(data=None, at=AT):
    data = data or election_data(at)
    return {"status": "OK", "requested_at": (at - timedelta(seconds=1)).isoformat(),
            "received_at": at.isoformat(), "data_as_of": data["dataAsOf"],
            "generated_at": data["generatedAt"], "raw": data, "summary": run.inspect_election(data)}


def judgment(payload, decision="ALLOW"):
    return {"relationship_id": payload["relationship_id"], "model": run.LLM_MODEL,
            "horizon_minutes": payload["horizon_minutes"], "economic_plausibility": "POSSIBLE",
            "transmission_direction": "POSITIVE", "horizon_assessment": "NOT_ESTABLISHED",
            "hypotheses": {key: {"assessment": "POSSIBLE" if key != "H_ZERO" else "NOT_REJECTED",
                                  "reason": "조건부 경제적 전달 경로를 검토합니다."}
                           for key in ("H_PLUS", "H_MINUS", "H_ZERO")},
            "main_uncertainties": ["아직 확인하지 못한 불확실성"] * 5,
            "semantic_decision": decision, "reason": "이것은 모의 응답이며 실제 경제 판단 결과가 아닙니다."}


class ElectionTests(unittest.TestCase):
    def test_zero_votes_are_unreported_not_called(self):
        result = run.inspect_election(election_data())
        self.assertEqual(result["race_count"], 35)
        self.assertEqual(result["holdover_total"], 65)
        self.assertEqual(result["state_counts"], {"UNREPORTED": 35})
        self.assertEqual(result["provider_called_by_group"], {})
        self.assertIsNone(result["original_authority_published_at"])
        self.assertFalse(result["vote_share_is_win_probability"])

    def test_leading_tied_and_called_are_distinct(self):
        data = election_data()
        race = data["contests"][0]
        race["totalVotes"] = 10
        for row, votes in zip(race["candidates"], (7, 3)):
            row.update(votes=votes, pct=votes * 10)
        self.assertEqual(run.inspect_election(data)["races"][0]["state_status"], "LEADING")
        race["candidates"][0]["winner"] = True
        self.assertEqual(run.inspect_election(data)["races"][0]["state_status"], "LEADING")
        race["call"] = {"winners": [race["candidates"][0]["id"]], "caller": "fixture provider"}
        result = run.inspect_election(data)["races"][0]
        self.assertEqual(result["state_status"], "PROVIDER_CALLED")
        self.assertFalse(result["called"]["is_government_certification"])
        race["call"] = None
        for row in race["candidates"]:
            row.update(votes=5, pct=50)
        self.assertEqual(run.inspect_election(data)["races"][0]["state_status"], "TIED")

    def test_missing_duplicate_negative_votes_bad_shares_and_call_rejected(self):
        changes = [lambda d: d["contests"].pop(),
                   lambda d: d["contests"].__setitem__(1, copy.deepcopy(d["contests"][0])),
                   lambda d: d["contests"][0]["candidates"][0].update(votes=-1),
                   lambda d: d["contests"][0]["candidates"][0].update(pct=999),
                   lambda d: d["contests"][0].update(call={"winners": ["unknown"], "caller": "x"})]
        for change in changes:
            with self.subTest(change=change):
                data = election_data()
                change(data)
                with self.assertRaises(ValueError):
                    run.inspect_election(data)

    def test_latest_receipt_does_not_make_old_relay_fresh(self):
        row = snapshot()
        row["data_as_of"] = (AT - timedelta(minutes=10)).isoformat()
        context = run.election_context(row, None, AT, max_age_seconds=300)
        self.assertFalse(context["usable"])
        self.assertIn("STALE", context["unavailable_reason"])

    def test_future_data_rejected(self):
        row = snapshot()
        row["data_as_of"] = (AT + timedelta(seconds=1)).isoformat()
        self.assertFalse(run.election_context(row, None, AT)["usable"])

    def test_unchanged_data_is_not_failure_and_time_only_is_not_count_change(self):
        old = snapshot(at=AT - timedelta(minutes=1))
        current = snapshot(at=AT)
        context = run.election_context(current, old, AT)
        self.assertTrue(context["usable"])
        self.assertTrue(context["has_comparable_previous_snapshot"])
        self.assertEqual(context["changed_race_count"], 0)
        self.assertFalse(context["original_authority_freshness_verified"])


class SourceTransportRecoveryTests(unittest.TestCase):
    def test_incomplete_election_body_is_discarded_and_next_fetch_succeeds(self):
        response = MagicMock(status=200)
        response.__enter__.return_value = response
        response.read.side_effect = [IncompleteRead(b'{"partial":', 20),
                                    json.dumps(election_data()).encode("utf-8")]
        opener = Mock()
        opener.open.return_value = response
        with patch.object(run.request, "build_opener", return_value=opener), \
             patch.object(run, "inspect_election", wraps=run.inspect_election) as inspect:
            incomplete = run.fetch_election_snapshot()
            self.assertEqual(incomplete["status"], "ERROR")
            self.assertEqual(incomplete["error"], "ELECTION_INCOMPLETE_READ")
            self.assertIsNone(incomplete["raw"])
            self.assertIsNone(incomplete["summary"])
            self.assertIsNotNone(incomplete["received_at"])
            inspect.assert_not_called()
            recovered = run.fetch_election_snapshot()
            self.assertEqual(recovered["status"], "OK")
            self.assertEqual(recovered["summary"]["race_count"], 35)
            inspect.assert_called_once()
        self.assertEqual(opener.open.call_count, 2)

    def test_other_http_protocol_error_is_an_election_failure_record(self):
        opener = Mock()
        opener.open.side_effect = HTTPException("fixture protocol error")
        with patch.object(run.request, "build_opener", return_value=opener):
            result = run.fetch_election_snapshot()
        self.assertEqual(result["status"], "ERROR")
        self.assertIn("HTTP_PROTOCOL", result["error"])
        self.assertIsNone(result["raw"])
        self.assertIsNone(result["summary"])

    def test_election_worker_exception_does_not_stop_next_scheduled_poll(self):
        observer = run.ElectionObserver(Mock(), interval=60)
        observer.stopped = Mock()
        observer.stopped.is_set.side_effect = [False, False, True]
        observer.stopped.wait.return_value = False
        with patch.object(run, "fetch_election_snapshot", side_effect=[RuntimeError("fixture failure"), snapshot()]) as fetch:
            observer._work()
        first, second = observer.inbox.get_nowait(), observer.inbox.get_nowait()
        self.assertEqual(first["status"], "ERROR")
        self.assertEqual(first["error"], "ELECTION_WORKER_RuntimeError")
        self.assertIsNotNone(first["requested_at"])
        self.assertIsNotNone(first["received_at"])
        self.assertEqual(second["status"], "OK")
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(observer.stopped.wait.call_args_list, [call(60), call(60)])
        self.assertTrue(observer.inbox.empty())

    def test_gamma_incomplete_response_returns_nonpermanent_failure(self):
        response = MagicMock(status=200)
        response.__enter__.return_value = response
        response.read.side_effect = IncompleteRead(b'{"partial":', 20)
        opener = Mock()
        opener.open.return_value = response
        with patch.object(run.request, "build_opener", return_value=opener):
            result = run.fetch_probability()
        self.assertFalse(result["ok"])
        self.assertFalse(result["permanent"])
        self.assertIsNotNone(result["received_at"])

    def test_gamma_broken_http_error_body_does_not_escape(self):
        body = Mock()
        body.read.side_effect = IncompleteRead(b"partial error", 40)
        failure = run.error.HTTPError(run.GAMMA_URL, 503, "fixture HTTP failure", {}, body)
        opener = Mock()
        opener.open.side_effect = failure
        with patch.object(run.request, "build_opener", return_value=opener):
            result = run.fetch_probability()
        self.assertFalse(result["ok"])
        self.assertFalse(result["permanent"])
        self.assertEqual(result["status"], "HTTP_503")
        body.close.assert_called_once()

    def test_probability_worker_exception_waits_and_polls_again(self):
        inbox = run.queue.Queue()
        stopped = Mock()
        stopped.is_set.side_effect = [False, False]
        stopped.wait.side_effect = [False, True]
        with patch.object(run, "fetch_probability", side_effect=[RuntimeError("fixture failure"), {"ok": True}]) as fetch:
            run.probability_worker(inbox, stopped, 300)
        failed, recovered = inbox.get_nowait(), inbox.get_nowait()
        self.assertFalse(failed["ok"])
        self.assertFalse(failed["permanent"])
        self.assertTrue(recovered["ok"])
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(stopped.wait.call_args_list, [call(300), call(300)])


class ReviewerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(self.tmp.cleanup)
        _, self.config, self.session = settings()
        self.journal = run.Journal(Path(self.tmp.name))
        self.elections = Mock()
        self.context = run.election_context(snapshot(), None, AT)
        self.elections.context.return_value = self.context
        self.client = Mock()
        self.reviewer = run.CandidateReviewer(self.journal, self.config, "session", self.elections, client=self.client)
        self.candidate = candidate()

    def submit(self):
        with patch("sys.stdout", new=io.StringIO()):
            self.reviewer.submit(self.candidate, AT)
        return self.reviewer.records[run.review_key(self.candidate, "session")]

    def finish(self, label="ALLOW", status="OK"):
        record = self.submit()
        record.update(status=status, decision=judgment(record["payload"], label),
                      completed_at=(AT + timedelta(seconds=1)).isoformat())
        return record

    def test_candidate_is_frozen_and_submitted_only_once(self):
        record = self.submit()
        self.submit()
        self.assertEqual(self.reviewer.jobs.qsize(), 1)
        self.assertEqual(self.reviewer.calls, 1)
        self.candidate["p"] = .90
        self.context["counts"]["race_count"] = 2
        self.assertEqual(record["candidate"]["p"], .72)
        self.assertEqual(record["payload"]["political"]["current"], .72)
        self.assertEqual(record["payload"]["election"]["counts"]["race_count"], 35)

    def test_gate_allows_only_valid_allow(self):
        record = self.finish()
        at = AT + timedelta(seconds=2)
        self.assertEqual(self.reviewer.gate_blockers(self.candidate, at), [])
        for label in ("VETO", "ABSTAIN"):
            record["decision"]["semantic_decision"] = label
            self.assertEqual(self.reviewer.gate_blockers(self.candidate, at), ["LLM_" + label])
        record.update(status="ERROR", decision=None)
        self.assertEqual(self.reviewer.gate_blockers(self.candidate, at), ["LLM_ERROR"])

    def test_gate_rejects_expired_signal_and_changed_reference_generation(self):
        self.finish()
        self.assertEqual(self.reviewer.gate_blockers(self.candidate, AT + timedelta(minutes=11)), ["LLM_CANDIDATE_EXPIRED"])
        self.candidate["reference_generation"] += 1
        self.assertEqual(self.reviewer.gate_blockers(self.candidate, AT + timedelta(seconds=2)), ["LLM_NOT_ASSESSED"])

    def test_gate_rejects_future_completion_and_stale_context(self):
        record = self.finish()
        self.assertEqual(self.reviewer.gate_blockers(self.candidate, AT), ["LLM_INVALID_DECISION_TIME"])
        self.elections.context.return_value = {"usable": False}
        self.assertEqual(self.reviewer.gate_blockers(self.candidate, AT + timedelta(seconds=2)), ["LLM_ELECTION_CURRENTLY_UNUSABLE"])

    def test_gate_rejects_changed_election_content_but_accepts_timestamp_only_refresh(self):
        self.finish()
        next_row = snapshot(at=AT + timedelta(seconds=2))
        self.elections.context.return_value = run.election_context(next_row, snapshot(), AT + timedelta(seconds=2))
        self.assertEqual(self.reviewer.gate_blockers(self.candidate, AT + timedelta(seconds=2)), [])
        data = election_data(AT + timedelta(seconds=3))
        race = data["contests"][0]
        race["totalVotes"] = 10
        race["candidates"][0].update(votes=10, pct=100)
        self.elections.context.return_value = run.election_context(snapshot(data, AT + timedelta(seconds=3)), snapshot(), AT + timedelta(seconds=3))
        self.assertEqual(self.reviewer.gate_blockers(self.candidate, AT + timedelta(seconds=3)), ["LLM_ELECTION_CONTENT_CHANGED"])

    def test_gate_rejects_old_original_relay_even_if_new_fetch_is_recent(self):
        self.config["election_max_age"] = 300
        record = self.finish()
        record["payload"]["election"]["relay_data_as_of"] = (AT - timedelta(seconds=299)).isoformat()
        self.assertEqual(self.reviewer.gate_blockers(self.candidate, AT + timedelta(seconds=2)), ["LLM_ELECTION_INPUT_STALE"])

    def test_shadow_does_not_block_orders_on_any_review_status(self):
        self.config["llm_policy"] = "shadow"
        for value in (None, self.candidate):
            self.assertEqual(self.reviewer.gate_blockers(value, AT), [])

    def test_invalid_election_does_not_become_model_abstain(self):
        self.elections.context.return_value = {"usable": False}
        record = self.submit()
        self.assertEqual(record["status"], "SKIPPED_DATA")
        self.assertIsNone(record["decision"])
        self.assertEqual(self.reviewer.calls, 0)
        self.assertTrue(self.reviewer.jobs.empty())

    def test_interrupted_job_not_retried_on_restart(self):
        self.submit()
        resumed = run.CandidateReviewer(self.journal, self.config, "session", self.elections, client=self.client)
        with patch("sys.stdout", new=io.StringIO()):
            resumed.submit(self.candidate, AT)
        self.assertTrue(resumed.jobs.empty())
        self.assertEqual(next(iter(resumed.records.values()))["status"], "INTERRUPTED")
        self.assertEqual(resumed.calls, 1)

    def test_corrupt_cache_disables_reviews_but_recovery_can_ignore_cache(self):
        record = self.submit()
        path = self.journal.directory / "llm_cases" / (record["key"] + ".json")
        path.write_text("{invalid", encoding="utf-8")
        with patch("sys.stdout", new=io.StringIO()):
            corrupted = run.CandidateReviewer(self.journal, self.config, "session", self.elections, client=self.client)
        self.assertEqual(corrupted.failure, "review_cache_invalid")
        self.assertEqual(corrupted.gate_blockers(self.candidate, AT), ["LLM_AUXILIARY_UNAVAILABLE"])
        recovery = run.CandidateReviewer(self.journal, self.config, "session", self.elections, client=self.client, disabled=True)
        self.assertIsNone(recovery.failure)
        self.assertEqual(recovery.records, {})
        recovery.start()
        self.assertIsNone(recovery.thread)
        recovery.close()

    def test_mutated_cached_payload_is_not_reused(self):
        record = self.submit()
        record["payload"]["political"]["current"] = .99
        self.reviewer._save(record)
        with patch("sys.stdout", new=io.StringIO()):
            restarted = run.CandidateReviewer(self.journal, self.config, "session", self.elections, client=self.client)
        self.assertEqual(restarted.failure, "review_cache_invalid")

    def test_slow_llm_does_not_block_existing_stop_loss(self):
        entered, release = threading.Event(), threading.Event()
        def slow(payload):
            entered.set()
            release.wait(timeout=3)
            return {"status": "OK", "decision": judgment(payload), "completed_at": (AT + timedelta(seconds=1)).isoformat()}
        self.client.infer.side_effect = slow
        self.reviewer.start()
        try:
            self.submit()
            self.assertTrue(entered.wait(timeout=1))
            signal = run.PoliticalSignal(self.config)
            signal.state.update(reference=.70, last=.72, last_ok_at=AT.isoformat(), last_error=None)
            trade = {"side": 1, "reference": .70, "legs": {"entry": {"fill": {"price": 100., "time": AT.isoformat()}}}}
            store = Mock(data={"active": trade, "halt_reason": None})
            executor = run.ReviewedExecutor(Mock(), store, self.journal, self.config, reviewer=self.reviewer)
            executor.exit = Mock()
            quote = {"bid": 99.79, "ask": 99.81, "observed_at": AT.isoformat(), "received_at": AT.isoformat()}
            executor.manage(AT + timedelta(seconds=2), signal, quote)
            executor.exit.assert_called_once_with("stop_loss")
            self.assertFalse(release.is_set())
        finally:
            release.set()
            self.reviewer.thread.join(timeout=2)
            self.reviewer.close()


class OutputValidationTests(unittest.TestCase):
    def setUp(self):
        _, config, _ = settings()
        self.payload = run.build_review_payload(candidate(), "session", run.election_context(snapshot(), None, AT), config, AT)

    def test_relaxed_allow_works_without_proven_horizon(self):
        body = judgment(self.payload)
        self.assertEqual(run.validate_llm_output(body, self.payload)["semantic_decision"], "ALLOW")

    def test_wrong_direction_extra_field_and_identity_are_errors(self):
        for edit in (lambda x: x.update(transmission_direction="NEGATIVE"),
                     lambda x: x.update(extra="not allowed"),
                     lambda x: x.update(relationship_id="someone_else")):
            body = judgment(self.payload)
            edit(body)
            with self.assertRaises(run.QwenError):
                run.validate_llm_output(body, self.payload)

    def test_abstain_is_a_valid_result(self):
        body = judgment(self.payload, "ABSTAIN")
        self.assertEqual(run.validate_llm_output(body, self.payload)["semantic_decision"], "ABSTAIN")


class DiagnosticsAndIsolationTests(unittest.TestCase):
    def test_auxiliary_io_error_does_not_interrupt_recovery_manage(self):
        with TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            root = Path(tmp)
            args, config, session = settings()
            args.mode, args.recover_only = "demo", True
            session["status"] = "RECOVERY_REQUIRED"
            state_path = root / "runtime" / "run_new" / "demo_fake.json"
            store = run.Store(state_path)
            store.data = {"version": run.VERSION, "identity": "fake", "mode": "demo", "config": config,
                          "session": session, "result_directory": str(root / "results" / "test"),
                          "active": {"id": "owned"}, "trades": [], "entries_by_day": {},
                          "last_exit_at": None, "halt_reason": None, "signal": run.PoliticalSignal(config).state}
            store.save()
            client = Mock(identity="fake")
            client.quote.return_value = {"bid": 100, "ask": 100.01, "bid_qty": 1, "ask_qty": 1,
                                         "spread_ticks": 1, "observed_at": AT.isoformat(), "received_at": AT.isoformat()}
            executor = Mock()
            executor.refresh.return_value = {"position": {"gross": 0}, "pending": []}
            executor.entry_blockers.return_value = []
            def manage(*a, **kw):
                store.data["active"] = None
            executor.manage.side_effect = manage
            with patch.object(run, "ROOT", root), patch.object(run, "now_utc", return_value=AT), \
                 patch.object(run, "credentials", return_value=("fake", "fake")), \
                 patch.object(run, "NHClient", return_value=client), patch.object(run, "Store", return_value=store), \
                 patch.object(run, "ReviewedExecutor", return_value=executor), \
                 patch.object(run.ElectionObserver, "drain", side_effect=OSError("fixture disk error")), \
                 patch.object(run, "fetch_probability") as probability, patch.object(run.QwenLocal, "infer") as inference, \
                 patch("sys.stdout", new=io.StringIO()):
                self.assertEqual(run.run_session(args, config, session), 0)
            executor.manage.assert_called_once()
            self.assertTrue(executor.manage.call_args.kwargs["stopping"])
            executor.enter.assert_not_called()
            client.send_order.assert_not_called()
            probability.assert_not_called()
            inference.assert_not_called()
            self.assertEqual(store.data["session"]["status"], "COMPLETED")

    def test_sources_and_llm_test_never_read_nh_credentials_or_construct_broker(self):
        for mode in ("sources", "llm-test"):
            with self.subTest(mode=mode), TemporaryDirectory(dir=Path(__file__).parent) as tmp:
                args, config, _ = settings()
                args.mode = mode
                fake_llm = Mock()
                fake_llm.infer.side_effect = lambda p: {"status": "OK", "decision": judgment(p, "ABSTAIN")}
                with patch.object(run, "ROOT", Path(tmp)), patch.object(run, "now_utc", return_value=AT), \
                     patch.object(run, "fetch_probability", return_value={"ok": True, "status": "GAMMA_DISPLAY_ONLY", "p": .72}), \
                     patch.object(run, "fetch_election_snapshot", return_value=snapshot()), \
                     patch.object(run, "QwenLocal", return_value=fake_llm), \
                     patch.object(run, "NHClient") as broker, patch.object(run, "credentials") as credentials, \
                     patch("sys.stdout", new=io.StringIO()):
                    self.assertEqual(run.diagnostic_new(args, config), 0)
                broker.assert_not_called()
                credentials.assert_not_called()
                self.assertEqual(fake_llm.infer.call_count, 2 if mode == "llm-test" else 0)
                if mode == "llm-test":
                    self.assertTrue(all(call.args[0]["synthetic_test"] for call in fake_llm.infer.call_args_list))

    def test_unfinished_legacy_state_blocks_new_runner(self):
        with TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            root = Path(tmp)
            path = root / "runtime" / "single_run" / "demo_fixture.json"
            data = {"active": None, "session": {"status": "RECOVERY_REQUIRED"}}
            run.atomic_json(path, {**data, "checksum": run.digest(data)})
            with patch.object(run, "ROOT", root):
                with self.assertRaisesRegex(ValueError, "미완료"):
                    run.protect_legacy_state("demo_fixture")
                data["session"]["status"] = "COMPLETED"
                run.atomic_json(path, {**data, "checksum": run.digest(data)})
                run.protect_legacy_state("demo_fixture")

    def test_single_file_help_and_preview_work_without_project_modules(self):
        with TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            script = Path(tmp) / "run_new.py"
            shutil.copyfile(ROOT / "run_new.py", script)
            for arguments in (["--help"], ["--mode", "collect", "--date", "2026-11-04", "--start", "09:00", "--end", "23:30", "--preview"]):
                result = subprocess.run([sys.executable, "-I", str(script), *arguments], cwd=tmp,
                                        capture_output=True, text=True, encoding="utf-8", timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr + result.stdout)


if __name__ == "__main__":
    unittest.main()
