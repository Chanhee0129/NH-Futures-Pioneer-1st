"""NH 점검 주기 통합 검사. 가상 시계·가짜 계좌만 사용하며 외부 호출은 금지한다."""
import copy
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
import importlib.util
import io
from pathlib import Path
import queue
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("nh_poll_schedule_target", ROOT / "run_new.py")
run = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(run)
AT = datetime(2026, 11, 4, 0, 0, tzinfo=timezone.utc)


class PollScheduleTests(unittest.TestCase):
    def simulate(self, *, quote_delay=0, refresh_delay=0, pm_at=None,
                 interrupt_at=None, flatten_at=185, fail_first_quote=False,
                 fail_first_refresh=False, risk_interval=60):
        elapsed = [0.0]
        quote_starts, check_completions, events, observed_health = [], [], [], []
        inbox = queue.Queue()
        injected, interrupted = [False], [False]

        def now():
            return AT + timedelta(seconds=elapsed[0])

        def advance(seconds):
            elapsed[0] = round(elapsed[0] + seconds, 6)
            if elapsed[0] > 1500:
                raise AssertionError("가상 실행의 종료 조건이 충족되지 않음")
            if pm_at is not None and not injected[0] and elapsed[0] >= pm_at:
                injected[0] = True
                inbox.put({"ok": True, "p": .70, "status": "GAMMA_DISPLAY_ONLY",
                           "received_at": now().isoformat(), "sent_at": now().isoformat()})

        def sleep(seconds):
            advance(seconds)
            if interrupt_at is not None and not interrupted[0] and elapsed[0] >= interrupt_at:
                interrupted[0] = True
                raise KeyboardInterrupt

        args = run.make_parser().parse_args(["--mode", "collect", "--date", "2026-11-04",
            "--start", "09:00", "--end", "23:30", "--risk-interval", str(risk_interval)])
        with patch.object(run, "now_utc", side_effect=now):
            config, session = run.configuration(args)
        args.mode = "demo"
        session.update(start=AT.isoformat(), end=(AT + timedelta(seconds=1000)).isoformat(),
                       flatten_at=(AT + timedelta(seconds=flatten_at)).isoformat(),
                       entry_cutoff=(AT + timedelta(seconds=flatten_at)).isoformat())

        with TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            root = Path(tmp)
            store = run.Store(root / "state.json")
            store.data = {"version": run.VERSION, "identity": "fake", "mode": "demo",
                "config": config, "session": session, "result_directory": str(root / "results"),
                "active": None, "trades": [], "entries_by_day": {}, "last_exit_at": None,
                "halt_reason": None, "signal": run.PoliticalSignal(config).state}
            store.save()
            client = Mock(identity="fake")
            client.preflight.return_value = {"expiry_cutoff": (AT + timedelta(days=1)).isoformat()}
            journal = Mock(directory=root / "results")
            executor = Mock()
            executor.entry_blockers.return_value = ["모의 검사: 신규 진입 차단"]
            executor.entry_allowed.return_value = False
            actual = run.Executor(client, store, journal, config, clock=now)
            reviewer = Mock(failure=None)
            elections = Mock()
            refresh_count = [0]

            def quote():
                quote_starts.append(elapsed[0])
                if len(quote_starts) == 1:
                    # 초기화의 복구 모드를 우회하지 않도록 초기화 후 보유 상황을 모사한다.
                    store.data["active"] = {"id": "fixture_owned"}
                advance(quote_delay)
                if fail_first_quote and len(quote_starts) == 1:
                    raise run.BrokerError("fixture_quote_timeout")
                return {"bid": 100, "ask": 100.01, "bid_qty": 1, "ask_qty": 1,
                        "spread_ticks": 1, "observed_at": now().isoformat(), "received_at": now().isoformat()}

            def observe_quote(value, at):
                events.append(("observe_quote", elapsed[0]))
                actual.observe_quote(value, at)
                observed_health.append(copy.deepcopy(store.data.get("active", {}).get("quote_health")))

            def refresh():
                refresh_count[0] += 1
                events.append(("refresh", elapsed[0]))
                advance(refresh_delay)
                if fail_first_refresh and refresh_count[0] == 1:
                    check_completions.append(elapsed[0])
                    raise run.BrokerError("fixture_reconciliation_failed")
                return {"position": {"gross": 0}, "pending": []}

            def manage(at, signal, value, stopping=False):
                events.append(("manage_stop" if stopping else "manage", elapsed[0]))
                check_completions.append(elapsed[0])
                if stopping:
                    store.data["active"] = None

            client.quote.side_effect = quote
            executor.observe_quote.side_effect = observe_quote
            executor.refresh.side_effect = refresh
            executor.manage.side_effect = manage
            with ExitStack() as stack:
                patches = [(run, "ROOT", root), (run, "Store", Mock(return_value=store)),
                    (run, "initialize", Mock(return_value=False)), (run, "protect_legacy_state", Mock()),
                    (run, "credentials", Mock(return_value=("fake", "fake"))),
                    (run, "NHClient", Mock(return_value=client)), (run, "Journal", Mock(return_value=journal)),
                    (run, "ReviewedExecutor", Mock(return_value=executor)),
                    (run, "CandidateReviewer", Mock(return_value=reviewer)),
                    (run, "ElectionObserver", Mock(return_value=elections)),
                    (run, "write_report", Mock()), (run, "now_utc", now),
                    (run.time, "monotonic", lambda: elapsed[0]), (run.time, "sleep", sleep),
                    (run.queue, "Queue", Mock(return_value=inbox)),
                    (run.threading, "Thread", Mock()),
                    (run.request, "build_opener", Mock(side_effect=AssertionError("외부 접속 금지")))]
                for owner, name, replacement in patches:
                    stack.enter_context(patch.object(owner, name, replacement))
                stack.enter_context(patch("sys.stdout", new=io.StringIO()))
                self.assertEqual(run.run_session(args, config, session), 0)
            client.send_order.assert_not_called()
            executor.enter.assert_not_called()
            self.assertEqual(session["status"], "COMPLETED")
            return {"quote_starts": quote_starts, "completions": check_completions,
                    "events": events, "health": observed_health, "pm_injected": injected[0],
                    "stopped": interrupted[0]}

    def test_waits_sixty_seconds_after_slow_successful_check_finishes(self):
        result = self.simulate(quote_delay=75, refresh_delay=7, flatten_at=300)
        self.assertEqual(result["quote_starts"][:2], [0, 142])
        self.assertEqual(result["completions"][0], 82)

    def test_thirty_second_poll_waits_after_slow_failed_check(self):
        result = self.simulate(quote_delay=75, refresh_delay=7, fail_first_quote=True,
                               flatten_at=300, risk_interval=30)
        self.assertEqual(result["quote_starts"][:2], [0, 112])
        self.assertEqual(result["completions"][0], 82)

    def test_thirty_second_poll_is_not_advanced_by_political_observation(self):
        result = self.simulate(pm_at=20, risk_interval=30)
        self.assertEqual(result["quote_starts"][:3], [0, 30, 60])

    def test_failed_slow_quote_also_waits_sixty_seconds_before_retry(self):
        result = self.simulate(quote_delay=75, refresh_delay=7,
                               fail_first_quote=True, flatten_at=300)
        self.assertEqual(result["quote_starts"][:2], [0, 142])
        self.assertIsNotNone(result["health"][0]["unavailable_since"])

    def test_new_political_observation_does_not_advance_nh_poll(self):
        result = self.simulate(pm_at=20)
        self.assertTrue(result["pm_injected"])
        self.assertEqual(result["quote_starts"][:3], [0, 60, 120])

    def test_quote_outage_is_saved_before_failed_reconciliation(self):
        result = self.simulate(fail_first_quote=True, fail_first_refresh=True)
        self.assertEqual(result["events"][:2], [("observe_quote", 0), ("refresh", 0)])
        self.assertEqual(result["health"][0]["unavailable_since"], AT.isoformat())
        self.assertEqual(result["quote_starts"][:2], [0, 60])

    def test_user_interrupt_brings_forward_cleanup_without_waiting_for_next_poll(self):
        result = self.simulate(interrupt_at=20)
        self.assertTrue(result["stopped"])
        self.assertEqual(result["quote_starts"][:2], [0, 20])
        self.assertIn(("manage_stop", 20), result["events"])

    def test_flatten_deadline_brings_forward_cleanup_without_waiting_for_next_poll(self):
        result = self.simulate(flatten_at=20)
        self.assertEqual(result["quote_starts"][:2], [0, 20])
        self.assertIn(("manage_stop", 20), result["events"])


if __name__ == "__main__":
    unittest.main()
