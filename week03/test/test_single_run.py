"""단일 실행 파일의 신호·체결·복구를 외부 접속 없이 확인한다."""
import copy
from datetime import datetime, timedelta, timezone
import importlib.util
import io
import itertools
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch


SPEC = importlib.util.spec_from_file_location("week03_single_run", Path(__file__).parents[1] / "run.py")
run = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(run)
UTC = timezone.utc
AT = datetime(2026, 11, 4, 0, 0, tzinfo=UTC)  # 한국시간 09:00


def settings():
    args = run.make_parser().parse_args(["--mode", "demo", "--date", "2026-11-04",
                                         "--start", "09:00", "--end", "23:30"])
    with patch.object(run, "now_utc", return_value=AT):
        return run.configuration(args)


def observation(p, minutes):
    received = AT + timedelta(minutes=minutes)
    return {"p": p, "sent_at": (received - timedelta(seconds=1)).isoformat(),
            "received_at": received.isoformat(),
            "source_price_freshness_verified": True}  # Offline verified-feed fixture, NOT Gamma.


def order_row(oid="11", side=1, price="100.00", received=AT, executed=None):
    executed = executed or received
    return {"occurs1_ord_no": oid, "occurs1_sym": run.NH_SYMBOL,
            "occurs1_trd_tp": "1" if side == 1 else "2", "occurs1_ord_qty": "1.000",
            "occurs1_exec_qty": "1.000", "occurs1_ord_rem_qty": "0.000",
            "occurs1_ord_avg_pric": "0.000", "occurs1_exec_pric": price,
            "occurs1_exec_tm": executed.astimezone(run.KST).strftime("%Y%m%d%H%M%S"),
            "occurs1_ord_rcv_tm": received.astimezone(run.KST).strftime("%Y%m%d%H%M%S"),
            "occurs1_med_div": "R", "occurs1_cxl_qty": "0"}


class CredentialsTests(unittest.TestCase):
    def test_dotenv_parser_accepts_bom_quotes_comments_and_equals(self):
        with TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            path = Path(tmp) / ".env"
            path.write_text("\ufeff# local test only\n\nNH_ENV=DEMO\n"
                            "NH_APP_KEY='fake=key#literal'\n"
                            'NH_APP_SECRET="fake-secret=abc" # trailing comment\n'
                            "UNQUOTED=fake#literal # trailing comment\n", encoding="utf-8")
            result = run.read_env_settings(path)
        self.assertEqual(result["NH_ENV"], "DEMO")
        self.assertEqual(result["NH_APP_KEY"], "fake=key#literal")
        self.assertEqual(result["NH_APP_SECRET"], "fake-secret=abc")
        self.assertEqual(result["UNQUOTED"], "fake#literal")

    def test_dotenv_values_are_not_expanded_or_executed(self):
        with TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            path = Path(tmp) / ".env"
            path.write_text('KEY="${SOME_VARIABLE}-$HOME-$(echo fake)"\n', encoding="utf-8")
            with patch.dict(run.os.environ, {"SOME_VARIABLE": "expanded-value"}, clear=True):
                value = run.read_env_settings(path)["KEY"]
        self.assertEqual(value, "${SOME_VARIABLE}-$HOME-$(echo fake)")

    def test_root_dotenv_is_used_from_another_working_directory(self):
        with TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            root = Path(tmp).resolve()
            other = root / "other"
            other.mkdir()
            (root / ".env").write_text("NH_ENV=DEMO\nNH_OVERSEAS_DEMO_APP_KEY=fake-file-key\n"
                                       "NH_OVERSEAS_DEMO_APP_SECRET=fake-file-secret\n", encoding="utf-8")
            (other / ".env").write_text("NH_ENV=DEMO\nNH_APP_KEY=wrong-key\nNH_APP_SECRET=wrong-secret\n", encoding="utf-8")
            previous = Path.cwd()
            try:
                os.chdir(other)
                with patch.object(run, "ROOT", root), patch.dict(run.os.environ, {}, clear=True), \
                        patch.object(run.getpass, "getpass") as prompt:
                    result = run.credentials()
            finally:
                os.chdir(previous)
        self.assertEqual(result, ("fake-file-key", "fake-file-secret"))
        prompt.assert_not_called()

    def test_process_pair_overrides_file_pair_without_prompt(self):
        with TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            root = Path(tmp)
            (root / ".env").write_text("NH_ENV=DEMO\nNH_OVERSEAS_DEMO_APP_KEY=fake-file-key\n"
                                       "NH_OVERSEAS_DEMO_APP_SECRET=fake-file-secret\n", encoding="utf-8")
            env = {"NH_OVERSEAS_DEMO_APP_KEY": "fake-process-key",
                   "NH_OVERSEAS_DEMO_APP_SECRET": "fake-process-secret"}
            with patch.object(run, "ROOT", root), patch.dict(run.os.environ, env, clear=True), \
                    patch.object(run.getpass, "getpass") as prompt:
                result = run.credentials()
        self.assertEqual(result, ("fake-process-key", "fake-process-secret"))
        prompt.assert_not_called()

    def test_partial_process_pair_does_not_mix_with_file_secret(self):
        with TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            root = Path(tmp)
            (root / ".env").write_text("NH_ENV=DEMO\nNH_OVERSEAS_DEMO_APP_KEY=fake-file-key\n"
                                       "NH_OVERSEAS_DEMO_APP_SECRET=fake-file-secret\n", encoding="utf-8")
            with patch.object(run, "ROOT", root), patch.dict(run.os.environ, {"NH_OVERSEAS_DEMO_APP_KEY": "fake-process-key"}, clear=True), \
                    patch.object(run.getpass, "getpass", return_value="fake-prompt-secret") as prompt:
                result = run.credentials()
        self.assertEqual(result, ("fake-process-key", "fake-prompt-secret"))
        prompt.assert_called_once()

    def test_file_supports_week02_style_aliases_in_demo_profile(self):
        with TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            root = Path(tmp)
            (root / ".env").write_text("NH_ENV=DEMO\nNH_APP_KEY=fake-alias-key\nNH_APP_SECRET=fake-alias-secret\n", encoding="utf-8")
            with patch.object(run, "ROOT", root), patch.dict(run.os.environ, {}, clear=True), \
                    patch.object(run.getpass, "getpass") as prompt:
                result = run.credentials()
        self.assertEqual(result, ("fake-alias-key", "fake-alias-secret"))
        prompt.assert_not_called()

    def test_missing_file_prompts_and_ignores_generic_process_keys(self):
        with TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            with patch.object(run, "ROOT", Path(tmp)), \
                    patch.dict(run.os.environ, {"NH_APP_KEY": "possibly-domestic", "NH_APP_SECRET": "possibly-domestic-secret"}, clear=True), \
                    patch.object(run.getpass, "getpass", side_effect=["fake-prompt-key", "fake-prompt-secret"]) as prompt:
                result = run.credentials()
        self.assertEqual(result, ("fake-prompt-key", "fake-prompt-secret"))
        self.assertEqual(prompt.call_count, 2)

    def test_real_file_profile_is_rejected_without_leaking_values(self):
        with TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            root = Path(tmp)
            (root / ".env").write_text("NH_ENV=REAL\nNH_APP_KEY=fake-private-key\nNH_APP_SECRET=fake-private-secret\n", encoding="utf-8")
            with patch.object(run, "ROOT", root), patch.dict(run.os.environ, {}, clear=True), \
                    patch.object(run.getpass, "getpass") as prompt:
                with self.assertRaises(ValueError) as raised:
                    run.credentials()
        self.assertNotIn("fake-private-key", str(raised.exception))
        self.assertNotIn("fake-private-secret", str(raised.exception))
        prompt.assert_not_called()


class SignalTests(unittest.TestCase):
    def setUp(self):
        self.config, _ = settings()
        self.signal = run.PoliticalSignal(self.config)
        self.signal.observe(observation(.70, 0))

    def test_first_threshold_observation_is_immediately_a_buy_signal(self):
        self.signal.observe(observation(.7199, 4))
        self.assertIsNone(self.signal.decision(AT + timedelta(minutes=4)))
        self.signal.observe(observation(.72, 5))
        candidate = self.signal.decision(AT + timedelta(minutes=5))
        self.assertIsNotNone(candidate)  # 두 번째 관측을 기다리지 않는다.
        self.assertEqual(candidate["side"], 1)
        first_id = candidate["id"]
        self.signal.observe(observation(.725, 10))
        candidate = self.signal.decision(AT + timedelta(minutes=10))
        self.assertEqual(candidate["side"], 1)
        self.assertEqual(candidate["id"], first_id)
        self.assertEqual(self.signal.state["reference"], .70)
        self.assertEqual(candidate["created_at"], observation(0, 5)["received_at"])
        # 다음 관측으로 최초 신호 시각이나 신호 ID를 새로 만들지 않는다.

    def test_negative_probability_move_is_sell(self):
        self.signal.observe(observation(.68, 5))
        self.assertEqual(self.signal.decision(AT + timedelta(minutes=5))["side"], -1)

    def test_duplicate_poll_does_not_create_a_second_signal(self):
        self.signal.observe(observation(.73, 5))
        first = self.signal.decision(AT + timedelta(minutes=5))
        self.signal.observe(observation(.73, 5))
        self.assertEqual(self.signal.decision(AT + timedelta(minutes=5))["id"], first["id"])
        self.signal.consume()
        self.signal.observe(observation(.73, 5))
        self.assertIsNone(self.signal.decision(AT + timedelta(minutes=5)))

    def test_ttl_is_not_extended_and_expired_episode_is_not_reissued(self):
        self.signal.observe(observation(.72, 5))
        self.signal.observe(observation(.73, 10))
        self.signal.observe(observation(.74, 15))
        self.assertEqual(self.signal.state["candidate"]["created_at"], observation(0, 5)["received_at"])
        self.assertIsNone(self.signal.decision(AT + timedelta(minutes=15, seconds=1)))
        self.signal.observe(observation(.75, 20))
        self.signal.observe(observation(.76, 25))
        self.assertIsNone(self.signal.decision(AT + timedelta(minutes=25)))
        self.assertFalse(self.signal.state["armed"])

    def test_consumed_episode_requires_observed_neutral_then_new_crossing(self):
        self.signal.observe(observation(.72, 5))
        self.signal.observe(observation(.73, 10))
        first_id = self.signal.decision(AT + timedelta(minutes=10))["id"]
        self.signal.consume()
        self.signal.observe(observation(.74, 15))
        self.assertIsNone(self.signal.decision(AT + timedelta(minutes=15)))
        self.signal.observe(observation(.705, 20))
        self.signal.observe(observation(.725, 25))
        self.signal.observe(observation(.73, 30))
        next_signal = self.signal.decision(AT + timedelta(minutes=30))
        self.assertIsNotNone(next_signal)
        self.assertNotEqual(next_signal["id"], first_id)

    def test_failed_poll_invalidates_signal_until_neutral(self):
        self.signal.observe(observation(.73, 5))
        self.signal.failure("TIMEOUT")
        self.signal.observe(observation(.74, 10))
        self.signal.observe(observation(.75, 15))
        self.assertIsNone(self.signal.decision(AT + timedelta(minutes=15)))
        self.signal.observe(observation(.70, 20))
        self.signal.observe(observation(.73, 25))
        self.signal.observe(observation(.74, 30))
        self.assertIsNotNone(self.signal.decision(AT + timedelta(minutes=30)))

    def test_missing_polls_also_invalidate_signal(self):
        self.signal.observe(observation(.73, 5))
        self.signal.observe(observation(.75, 20))
        self.signal.observe(observation(.76, 25))
        self.assertIsNone(self.signal.decision(AT + timedelta(minutes=25)))

    def test_restart_preserves_reference_and_first_crossing_time(self):
        self.signal.observe(observation(.73, 5))
        restored = run.PoliticalSignal(self.config, json.loads(json.dumps(self.signal.state)))
        restored.observe(observation(.74, 10))
        self.assertEqual(restored.state["reference"], .70)
        self.assertEqual(restored.decision(AT + timedelta(minutes=10))["created_at"], observation(0, 5)["received_at"])

    def test_closed_trade_reanchors_without_return_to_original_neutral(self):
        self.signal.observe(observation(.72, 5))
        first_id = self.signal.decision(AT + timedelta(minutes=5))["id"]
        self.signal.consume()
        after = AT + timedelta(minutes=10)
        self.signal.await_reference(after, reason="trade_closed")
        self.assertIsNone(self.signal.state["reference"])
        self.assertIsNone(self.signal.state["candidate"])
        self.assertIsNone(self.signal.decision(after))
        self.signal.observe(observation(.74, 15))
        self.assertEqual(self.signal.state["reference"], .74)
        self.assertEqual(self.signal.state["initial_reference"], .70)
        self.assertIsNone(self.signal.decision(AT + timedelta(minutes=15)))
        self.signal.observe(observation(.76, 20))
        second = self.signal.decision(AT + timedelta(minutes=20))
        self.assertEqual(second["side"], 1)
        self.assertNotEqual(second["id"], first_id)
        # 70%로 돌아오지 않고 70→72→74(새 기준)→76에서 재진입 신호가 생긴다.

    def test_reanchor_rejects_pre_close_request_that_arrives_late(self):
        after = AT + timedelta(minutes=10)
        self.signal.await_reference(after)
        late = observation(.90, 12)
        late["sent_at"] = (after - timedelta(seconds=1)).isoformat()
        self.signal.observe(late)
        self.assertIsNone(self.signal.state["reference"])
        self.assertIsNone(self.signal.decision(AT + timedelta(minutes=12)))
        fresh = observation(.74, 13)
        self.signal.observe(fresh)
        self.assertEqual(self.signal.state["reference"], .74)
        self.assertEqual(self.signal.state["reference_at"], fresh["received_at"])
        # 새 기준 설정 뒤에도 청산 전 요청의 지연 응답은 신호를 오염시키지 않는다.
        even_later = observation(.90, 14)
        even_later["sent_at"] = late["sent_at"]
        self.signal.observe(even_later)
        self.assertEqual(self.signal.state["reference"], .74)
        self.assertEqual(self.signal.state["last_ok_at"], fresh["received_at"])
        self.assertIsNone(self.signal.decision(AT + timedelta(minutes=14)))

    def test_reanchor_requires_provable_new_request_and_valid_time_order(self):
        after = AT + timedelta(minutes=10)
        rows = [observation(.74, 12) for _ in range(3)]
        rows[0].pop("sent_at")
        rows[1]["sent_at"] = after.isoformat()
        rows[2]["sent_at"] = (AT + timedelta(minutes=13)).isoformat()
        for row in rows:
            with self.subTest(row=row):
                signal = run.PoliticalSignal(self.config)
                signal.await_reference(after)
                signal.observe(row)
                self.assertIsNone(signal.state["reference"])
                self.assertIsNone(signal.decision(AT + timedelta(minutes=12)))

    def test_restart_preserves_wait_for_post_close_reference(self):
        after = AT + timedelta(minutes=10)
        self.signal.await_reference(after)
        restored = run.PoliticalSignal(self.config, json.loads(json.dumps(self.signal.state)))
        self.assertEqual(run.as_time(restored.state["reference_required_after"]), after)
        self.assertIsNone(restored.state["reference"])
        restored.observe(observation(.75, 15))
        self.assertEqual(restored.state["reference"], .75)
        self.assertIsNone(restored.decision(AT + timedelta(minutes=15)))
        restored.observe(observation(.73, 20))
        self.assertEqual(restored.decision(AT + timedelta(minutes=20))["side"], -1)

    def test_observations_alone_do_not_reanchor_an_open_trade(self):
        self.signal.observe(observation(.72, 5))
        self.signal.consume()
        self.signal.observe(observation(.78, 10))
        self.signal.observe(observation(.82, 15))
        self.assertEqual(self.signal.state["reference"], .70)
        self.assertIsNone(self.signal.decision(AT + timedelta(minutes=15)))


class ScheduleAndStateTests(unittest.TestCase):
    def test_signal_policy_is_recorded_for_recovery_compatibility(self):
        config, _ = settings()
        self.assertEqual(config["signal_policy"], "post_close_reference_immediate_v2")

    def test_daily_limits_are_disabled_by_default(self):
        config, _ = settings()
        self.assertEqual(config["max_entries"], 0)
        self.assertEqual(config["daily_loss_usd"], 0)

    def test_gamma_display_policy_is_default_and_verified_source_is_opt_in(self):
        config, _ = settings()
        self.assertEqual(config["execution_gate_policy"], "gamma_display_demo_v1")
        args = run.make_parser().parse_args([
            "--mode", "demo", "--date", "2026-11-04", "--start", "09:00", "--end", "23:30",
            "--require-verified-political-price"])
        with patch.object(run, "now_utc", return_value=AT):
            strict, _ = run.configuration(args)
        self.assertEqual(strict["execution_gate_policy"], "source_price_verified_v1")

    def test_stop_and_take_defaults_are_twenty_ticks(self):
        config, _ = settings()
        self.assertEqual(config["stop_ticks"], 20)
        self.assertEqual(config["take_ticks"], 20)

    def test_optional_daily_limits_accept_zero_and_positive_but_not_negative(self):
        base = ["--mode", "demo", "--date", "2026-11-04", "--start", "09:00", "--end", "23:30"]
        for option in ("--max-entries", "--daily-loss-usd"):
            for value in ("0", "5"):
                with self.subTest(option=option, value=value), patch.object(run, "now_utc", return_value=AT):
                    args = run.make_parser().parse_args(base + [option, value])
                    config, _ = run.configuration(args)
                    self.assertEqual(config["max_entries" if option == "--max-entries" else "daily_loss_usd"], float(value))
            with self.subTest(option=option, value="-1"), patch.object(run, "now_utc", return_value=AT):
                args = run.make_parser().parse_args(base + [option, "-1"])
                with self.assertRaises(ValueError):
                    run.configuration(args)

    def test_kst_date_and_exit_buffers(self):
        config, session = settings()
        self.assertEqual(run.as_time(session["start"]), AT)
        self.assertEqual(run.as_time(session["end"]), datetime(2026, 11, 4, 14, 30, tzinfo=UTC))
        self.assertEqual(run.as_time(session["entry_cutoff"]), datetime(2026, 11, 4, 14, 15, tzinfo=UTC))
        self.assertEqual(run.as_time(session["flatten_at"]), datetime(2026, 11, 4, 14, 28, tzinfo=UTC))
        self.assertEqual(config["quantity"], 1)

    def test_midnight_end_is_next_date_and_no_trade_before_0800(self):
        args = run.make_parser().parse_args(["--mode", "demo", "--date", "2026-11-04", "--start", "08:00", "--end", "24:00"])
        with patch.object(run, "now_utc", return_value=AT):
            _, session = run.configuration(args)
        self.assertEqual(run.as_time(session["end"]).astimezone(run.KST).isoformat(), "2026-11-05T00:00:00+09:00")
        self.assertFalse(run.nh_session_open(datetime(2026, 11, 3, 22, 59, tzinfo=UTC)))
        self.assertTrue(run.nh_session_open(datetime(2026, 11, 3, 23, 0, tzinfo=UTC)))

    def test_check_and_recovery_configuration_work_after_default_end(self):
        late = AT.replace(hour=14, minute=45)  # 한국시간 23:45
        for argv in (["--mode", "check"], ["--mode", "demo", "--recover-only"]):
            with self.subTest(argv=argv), patch.object(run, "now_utc", return_value=late):
                args = run.make_parser().parse_args(argv)
                _, session = run.configuration(args)
                self.assertEqual(session["date"], "2026-11-04")

    def test_state_tampering_is_not_silently_accepted(self):
        with TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            path = Path(tmp) / "state.json"
            store = run.Store(path)
            store.data = {"version": run.VERSION, "active": None}
            store.save()
            altered = json.loads(path.read_text(encoding="utf-8"))
            altered["active"] = {"quantity": 999}
            path.write_text(json.dumps(altered), encoding="utf-8")
            with self.assertRaises(ValueError):
                run.Store(path)

    def test_config_change_keeps_owned_trade_and_enters_recovery(self):
        config, session = settings()
        with TemporaryDirectory(dir=Path(__file__).parent) as tmp, patch.object(run, "ROOT", Path(tmp)):
            store = run.Store(Path(tmp) / "state.json")
            self.assertFalse(run.initialize(store, config, session, "demo", "fake-owner"))
            store.data["active"] = {"id": "owned-trade"}
            store.data["signal"]["reference"] = .70
            store.save()
            altered = {**config, "threshold_pp": 3}
            self.assertTrue(run.initialize(store, altered, session, "demo", "fake-owner"))
            self.assertEqual(store.data["active"]["id"], "owned-trade")
            self.assertEqual(store.data["config"]["threshold_pp"], 2)
            self.assertEqual(store.data["signal"]["reference"], .70)

    def test_copied_file_previews_without_project_modules_or_credentials(self):
        with TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            copied = Path(tmp) / "run.py"
            copied.write_bytes((Path(__file__).parents[1] / "run.py").read_bytes())
            result = subprocess.run([sys.executable, str(copied), "--mode", "collect", "--preview",
                "--date", "2026-11-04", "--start", "08:00", "--end", "23:30"],
                cwd=tmp, capture_output=True, text=True, encoding="utf-8", timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            preview = json.loads(result.stdout)
            self.assertEqual(preview["config"]["symbol"], "MCLZ26")
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), ["run.py"])


class PublicAccessTests(unittest.TestCase):
    def test_451_stops_probability_worker_after_one_request(self):
        inbox = run.queue.Queue()
        stopped = Mock()
        stopped.is_set.return_value = False
        failure = {"ok": False, "status": "HTTP_451", "permanent": True,
                   "received_at": AT.isoformat()}
        with patch.object(run, "fetch_probability", return_value=failure) as fetch:
            run.probability_worker(inbox, stopped, 300)
        fetch.assert_called_once_with()
        stopped.wait.assert_not_called()
        self.assertEqual(inbox.get_nowait(), failure)


class ExecutionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(self.tmp.cleanup)
        self.config, self.session = settings()
        self.store = run.Store(Path(self.tmp.name) / "state.json")
        self.store.data = {"version": run.VERSION, "active": None, "entries_by_day": {},
                           "trades": [], "session": self.session, "halt_reason": None,
                           "last_exit_at": None}
        initial_signal = run.PoliticalSignal(self.config)
        initial_signal.observe(observation(.70, 0))
        self.store.data["signal"] = initial_signal.state
        self.journal = Mock()
        self.client = Mock()
        self.clock = AT + timedelta(minutes=20)
        self.executor = run.Executor(self.client, self.store, self.journal, self.config, clock=lambda: self.clock)

    def trade(self, side=1, filled=True):
        entry = {"purpose": "entry", "side": side, "quantity": 1,
                 "submitted_at": AT.isoformat(), "status": "FILLED" if filled else "UNKNOWN", "broker_id": "11" if filled else None}
        if filled:
            entry["fill"] = {"price": 100.0, "time": AT.isoformat(), "quantity": 1}
        trade = {"id": "t1", "side": side, "reference": .70, "signal": {"id": "s1"},
                 "entry_day": "2026-11-04", "baseline_ids": ["10"], "legs": {"entry": entry},
                 "deposit_before": {"cur_cd": "USD", "fee": "0", "etc_fee": "0", "cls_pl_amt": "0", "dps_aset_amt": "100000"}}
        self.store.data["active"] = trade
        return trade

    def signal(self, p):
        s = run.PoliticalSignal(self.config)
        s.state.update(reference=.70, last=p, last_ok_at=self.clock.isoformat(), last_error=None)
        return s

    def quote(self, bid, ask):
        return {"bid": bid, "ask": ask, "received_at": self.clock.isoformat(),
                "observed_at": self.clock.isoformat(), "spread_ticks": 2,
                "bid_qty": 1, "ask_qty": 1}

    def ready_signal(self):
        signal = run.PoliticalSignal(self.config)
        signal.observe(observation(.70, 10))
        signal.observe(observation(.73, 15))
        signal.observe(observation(.735, 20))
        return signal

    def gamma_signal(self):
        signal = run.PoliticalSignal(self.config)
        for probability, minutes in ((.70, 15), (.73, 20)):
            row = observation(probability, minutes)
            row.update(status="GAMMA_DISPLAY_ONLY", source_price_freshness_verified=False)
            signal.observe(row)
        return signal

    def test_default_gamma_policy_submits_fake_order_without_claiming_verified_price(self):
        signal = self.gamma_signal()
        self.store.data["signal"] = signal.state
        self.client.snapshot.return_value = {
            "at": self.clock.isoformat(), "orders": [], "pending": [],
            "position": {"net": 0, "gross": 0, "closable": 0},
            "deposit": {"cur_cd": "USD", "fee": "0", "etc_fee": "0",
                        "cls_pl_amt": "0", "dps_aset_amt": "100000"}}
        self.client.orderable.return_value = True
        self.client.quote.return_value = self.quote(100, 100.02)
        self.client.send_order.return_value = "11"
        candidate = signal.decision(self.clock)
        self.assertIsNotNone(candidate)
        self.assertFalse(candidate["source_price_freshness_verified"])
        with patch("sys.stdout", new=io.StringIO()):
            self.assertTrue(self.executor.enter(candidate, signal))
        self.client.send_order.assert_called_once_with(1)
        self.assertFalse(signal.state["source_price_freshness_verified"])
        saved = run.Store(self.store.path).data
        self.assertFalse(saved["active"]["signal"]["source_price_freshness_verified"])
        self.assertEqual(saved["active"]["legs"]["entry"]["status"], "ACKNOWLEDGED")

    def test_explicit_verified_source_policy_blocks_gamma_before_broker_calls(self):
        self.config["execution_gate_policy"] = "source_price_verified_v1"
        signal = self.gamma_signal()
        candidate = signal.decision(self.clock)
        self.assertIsNotNone(candidate)
        self.assertEqual(run.political_entry_blockers(signal), ["POLITICAL_SOURCE_PRICE_FRESHNESS_UNVERIFIED"])
        self.assertFalse(self.executor.enter(candidate, signal))
        self.assertFalse(self.client.mock_calls)
        self.assertIsNotNone(signal.decision(self.clock))

    def test_explicit_verified_source_policy_accepts_verified_fixture(self):
        self.config["execution_gate_policy"] = "source_price_verified_v1"
        signal = self.ready_signal()
        self.assertEqual(self.executor.entry_blockers(self.clock, signal, self.quote(100, 100.02)), [])

    def test_legacy_policy_does_not_implicitly_accept_unverified_price(self):
        self.config.pop("execution_gate_policy", None)
        signal = self.gamma_signal()
        self.assertEqual(run.political_entry_blockers(signal), ["POLITICAL_SOURCE_PRICE_FRESHNESS_UNVERIFIED"])
        self.assertFalse(self.executor.enter(signal.decision(self.clock), signal))
        self.assertFalse(self.client.mock_calls)

    def test_unknown_policy_blocks_even_verified_fixture(self):
        self.config["execution_gate_policy"] = "unknown-policy"
        signal = self.ready_signal()
        self.assertTrue(run.political_entry_blockers(signal))
        self.assertFalse(self.executor.enter(signal.decision(self.clock), signal))
        self.assertFalse(self.client.mock_calls)

    def previous_large_loss(self):
        self.store.data["entries_by_day"]["2026-11-04"] = 100
        self.store.data["trades"] = [{"entry_day": "2026-11-04", "completion": "CLOSED",
                                      "fees_verified": False, "estimated_net_pnl_usd": -10000}]

    def test_default_daily_limits_allow_fresh_signal_after_many_entries_and_large_loss(self):
        self.previous_large_loss()
        signal = self.ready_signal()
        self.assertIsNotNone(signal.decision(self.clock))
        self.assertEqual(self.executor.entry_blockers(self.clock, signal, self.quote(100, 100.02)), [])
        self.assertTrue(self.executor.entry_allowed(self.clock, signal, self.quote(100, 100.02)))

    def test_disabled_daily_limits_keep_position_and_cooldown_guards(self):
        self.previous_large_loss()
        signal = self.ready_signal()
        self.store.data["last_exit_at"] = (self.clock - timedelta(minutes=5)).isoformat()
        self.assertIn("청산 후 대기 중", self.executor.entry_blockers(self.clock, signal, self.quote(100, 100.02)))
        self.store.data["last_exit_at"] = None
        self.trade()
        self.assertIn("기존 주문 또는 보유분 있음", self.executor.entry_blockers(self.clock, signal, self.quote(100, 100.02)))

    def test_new_post_close_reference_does_not_bypass_ten_minute_cooldown(self):
        closed_at = AT + timedelta(minutes=15)
        self.store.data["last_exit_at"] = closed_at.isoformat()
        signal = run.PoliticalSignal(self.config)
        signal.await_reference(closed_at)
        signal.observe(observation(.74, 16))
        signal.observe(observation(.76, 20))
        self.assertIsNotNone(signal.decision(self.clock))
        self.assertIn("청산 후 대기 중", self.executor.entry_blockers(self.clock, signal, self.quote(100, 100.02)))
        self.clock = AT + timedelta(minutes=25)
        signal.observe(observation(.765, 25))
        self.assertEqual(self.executor.entry_blockers(self.clock, signal, self.quote(100, 100.02)), [])

    def test_disabled_daily_loss_does_not_flatten_but_per_trade_stop_still_does(self):
        self.config.update(max_entries=0, daily_loss_usd=0)
        self.previous_large_loss()
        self.trade()
        self.executor.exit = Mock()
        self.executor.manage(self.clock, self.signal(.73), self.quote(100, 100.02))
        self.executor.exit.assert_not_called()
        self.executor.manage(self.clock, self.signal(.73), self.quote(99.80, 99.82))
        self.executor.exit.assert_called_once_with("stop_loss")

    def test_explicit_positive_daily_limits_still_block_and_flatten(self):
        self.previous_large_loss()
        signal = self.ready_signal()
        self.config.update(max_entries=2, daily_loss_usd=100)
        blockers = self.executor.entry_blockers(self.clock, signal, self.quote(100, 100.02))
        self.assertIn("일일 진입 한도", blockers)
        self.assertIn("일일 손실 한도", blockers)
        self.trade()
        self.executor.exit = Mock()
        self.executor.manage(self.clock, self.signal(.73), self.quote(100, 100.02))
        self.executor.exit.assert_called_once_with("daily_loss_limit")

    def test_stop_take_use_liquidation_side_and_exact_ticks(self):
        cases = [(1, 99.81, 99.83, 99.80, 99.82, "stop_loss"),
                 (1, 100.19, 100.21, 100.20, 100.22, "take_profit"),
                 (-1, 100.17, 100.19, 100.18, 100.20, "stop_loss"),
                 (-1, 99.79, 99.81, 99.78, 99.80, "take_profit")]
        for side, before_bid, before_ask, bid, ask, expected in cases:
            with self.subTest(side=side, expected=expected):
                self.trade(side)
                self.executor.exit = Mock()
                self.executor.manage(self.clock, self.signal(.73 if side == 1 else .67), self.quote(before_bid, before_ask))
                self.executor.exit.assert_not_called()  # 19틱까지는 청산하지 않는다.
                self.executor.manage(self.clock, self.signal(.73 if side == 1 else .67), self.quote(bid, ask))
                self.executor.exit.assert_called_once_with(expected)

    def test_probability_exit_uses_reference_not_entry_threshold(self):
        self.trade(1)
        self.executor.exit = Mock()
        self.executor.manage(self.clock, self.signal(.715), self.quote(100.0, 100.02))
        self.executor.exit.assert_not_called()
        self.executor.manage(self.clock, self.signal(.70), self.quote(100.0, 100.02))
        self.executor.exit.assert_called_once_with("political_probability_returned_to_reference")

    def test_held_trade_exits_when_probability_feed_fails(self):
        self.trade()
        signal = self.signal(.73)
        signal.failure("TIMEOUT")
        self.executor.exit = Mock()
        self.executor.manage(self.clock, signal, self.quote(100.0, 100.02))
        self.executor.exit.assert_called_once_with("political_data_unavailable")

    def test_average_zero_uses_single_unit_actual_fill(self):
        row = order_row(price="99.59", received=AT, executed=AT + timedelta(seconds=1))
        fill = run.parse_fill(row, 1, AT.isoformat(), (AT + timedelta(seconds=2)).isoformat())
        self.assertEqual(fill["price"], 99.59)
        self.assertEqual(fill["price_source"], "occurs1_exec_pric_single_unit")
        row["occurs1_ord_avg_pric"] = "99.60"
        self.assertIsNone(run.parse_fill(row, 1, AT.isoformat(), (AT + timedelta(seconds=2)).isoformat())["price"])

    def test_unknown_send_has_durable_intent_and_cannot_be_resent(self):
        trade = self.trade(filled=False)
        trade["legs"] = {}
        def fail_after_intent(side):
            saved = run.Store(self.store.path).data
            self.assertEqual(saved["active"]["legs"]["entry"]["status"], "INTENT")
            raise run.OrderUnknown("mock_response_lost")
        self.client.send_order.side_effect = fail_after_intent
        with patch("sys.stdout", new=io.StringIO()):
            self.executor._send("entry", 1)
        self.assertEqual(trade["legs"]["entry"]["status"], "UNKNOWN")
        with self.assertRaises(run.BrokerError):
            self.executor._send("entry", 1)
        self.client.send_order.assert_called_once_with(1)

    def test_unknown_ack_recovers_unique_order_without_resend(self):
        trade = self.trade(filled=False)
        self.client.snapshot.return_value = {"at": (AT + timedelta(seconds=10)).isoformat(),
            "orders": [order_row(received=AT, executed=AT + timedelta(seconds=1))], "pending": [],
            "position": {"net": 1, "gross": 1, "closable": 1}, "deposit": trade["deposit_before"]}
        self.executor.refresh()
        entry = self.store.data["active"]["legs"]["entry"]
        self.assertEqual(entry["broker_id"], "11")
        self.assertEqual(entry["status"], "FILLED")
        self.assertEqual(entry["fill"]["price"], 100.0)
        self.client.send_order.assert_not_called()

    def test_ambiguous_unknown_order_blocks_without_guessing(self):
        trade = self.trade(filled=False)
        self.client.snapshot.return_value = {"at": (AT + timedelta(seconds=10)).isoformat(),
            "orders": [order_row("11"), order_row("12")], "pending": [],
            "position": {"net": 1, "gross": 1, "closable": 1}, "deposit": trade["deposit_before"]}
        with self.assertRaisesRegex(run.BrokerError, "ambiguous"):
            self.executor.refresh()
        self.client.send_order.assert_not_called()

    def test_unknown_ack_does_not_claim_later_unrelated_order(self):
        trade = self.trade(filled=False)
        later = AT + timedelta(minutes=5)
        self.client.snapshot.return_value = {"at": (later + timedelta(seconds=10)).isoformat(),
            "orders": [order_row("12", received=later)], "pending": [],
            "position": {"net": 0, "gross": 0, "closable": 0}, "deposit": trade["deposit_before"]}
        self.executor.refresh()
        self.assertIsNone(self.store.data["active"]["legs"]["entry"]["broker_id"])
        self.assertEqual(self.store.data["active"]["legs"]["entry"]["status"], "UNKNOWN")
        self.client.send_order.assert_not_called()

    def test_price_revision_preserves_exposure_and_allows_flatten(self):
        trade = self.trade()
        revised = order_row("11", price="100.02", received=AT)
        self.client.snapshot.return_value = {"at": self.clock.isoformat(), "orders": [revised], "pending": [],
            "position": {"net": 1, "gross": 1, "closable": 1}, "deposit": trade["deposit_before"]}
        self.executor.refresh()
        self.assertIsNone(trade["legs"]["entry"]["fill"]["price"])
        self.assertTrue(trade["legs"]["entry"]["price_revision"])
        self.assertIn("flatten", self.store.data["halt_reason"])
        self.client.send_order.return_value = "12"
        with patch("sys.stdout", new=io.StringIO()):
            self.executor.exit("fill_price_or_time_unverified")
        self.client.send_order.assert_called_once_with(-1)

    def test_reports_include_current_session_only(self):
        self.store.data.update(mode="demo", signal=run.PoliticalSignal(self.config).state)
        self.store.data["session"]["id"] = "current"
        base = {"id": "old", "session_id": "old-session", "completion": "CLOSED", "gross_pnl_usd": 999,
                "fees_verified": True, "legs": {}}
        current = {**base, "id": "current", "session_id": "current", "gross_pnl_usd": 45}
        self.store.data["trades"] = [base, current]
        journal = run.Journal(Path(self.tmp.name) / "report")
        run.write_report(self.store, journal)
        report = json.loads((journal.directory / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(report["completed_trades"], 1)
        self.assertEqual(report["gross_pnl_usd_known_sum"], 45)

    def test_unowned_position_blocks_without_closing_someone_elses_trade(self):
        self.client.snapshot.return_value = {"at": AT.isoformat(), "orders": [], "pending": [],
            "position": {"net": 1, "gross": 1, "closable": 1}, "deposit": {}}
        with self.assertRaisesRegex(run.BrokerError, "unowned"):
            self.executor.refresh()
        self.assertEqual(self.store.data["halt_reason"], "unowned_position_or_order")
        self.client.send_order.assert_not_called()

    def test_completed_roundtrip_requires_flat_snapshot_and_records_actual_net(self):
        trade = self.trade()
        submitted = self.clock - timedelta(minutes=1)
        trade["legs"]["exit"] = {"purpose": "exit", "side": -1, "quantity": 1,
             "submitted_at": submitted.isoformat(), "status": "ACKNOWLEDGED", "broker_id": "12"}
        exit_row = order_row("12", side=-1, price="100.45", received=submitted,
                             executed=self.clock + timedelta(seconds=1))
        self.client.snapshot.return_value = {"at": (self.clock + timedelta(seconds=2)).isoformat(),
            "orders": [order_row("11", received=AT), exit_row], "pending": [],
            "position": {"net": 0, "gross": 0, "closable": 0},
            "deposit": {"cur_cd": "USD", "fee": "2", "etc_fee": "0", "cls_pl_amt": "45", "dps_aset_amt": "100043"}}
        with patch("sys.stdout", new=io.StringIO()):
            self.executor.refresh()
        self.assertIsNone(self.store.data["active"])
        complete = self.store.data["trades"][0]
        self.assertEqual(complete["gross_pnl_usd"], 45)
        self.assertEqual(complete["net_pnl_usd"], 43)
        self.assertTrue(complete["fees_verified"])
        self.assertEqual(complete["completion"], "CLOSED")
        state = self.store.data["signal"]
        self.assertIsNone(state["reference"])
        self.assertIsNone(state["candidate"])
        self.assertEqual(run.as_time(state["reference_required_after"]), self.clock + timedelta(seconds=2))
        self.client.send_order.assert_not_called()

    def test_exit_acknowledgement_without_fill_does_not_reset_reference(self):
        trade = self.trade()
        submitted = self.clock - timedelta(minutes=1)
        trade["legs"]["exit"] = {"purpose": "exit", "side": -1, "quantity": 1,
            "submitted_at": submitted.isoformat(), "status": "ACKNOWLEDGED", "broker_id": "12"}
        pending = order_row("12", side=-1, price="0", received=submitted)
        pending.update(occurs1_exec_qty="0", occurs1_ord_rem_qty="1", occurs1_exec_tm="")
        self.client.snapshot.return_value = {"at": self.clock.isoformat(),
            "orders": [order_row("11"), pending], "pending": [pending],
            "position": {"net": 1, "gross": 1, "closable": 1}, "deposit": trade["deposit_before"]}
        self.executor.refresh()
        self.assertIs(self.store.data["active"], trade)
        self.assertEqual(self.store.data["signal"]["reference"], .70)
        self.assertIsNone(self.store.data["signal"].get("reference_required_after"))

    def test_exit_fill_with_nonzero_position_does_not_reset_reference(self):
        trade = self.trade()
        submitted = self.clock - timedelta(minutes=1)
        trade["legs"]["exit"] = {"purpose": "exit", "side": -1, "quantity": 1,
            "submitted_at": submitted.isoformat(), "status": "ACKNOWLEDGED", "broker_id": "12"}
        filled = order_row("12", side=-1, price="100.20", received=submitted)
        self.client.snapshot.return_value = {"at": self.clock.isoformat(),
            "orders": [order_row("11"), filled], "pending": [],
            "position": {"net": 1, "gross": 1, "closable": 1}, "deposit": trade["deposit_before"]}
        with self.assertRaisesRegex(run.BrokerError, "exit_fill_position_mismatch"):
            self.executor.refresh()
        self.assertIs(self.store.data["active"], trade)
        self.assertEqual(self.store.data["signal"]["reference"], .70)

    def test_next_day_recovery_closes_owned_trade_without_new_entry_or_preflight(self):
        next_day = AT + timedelta(days=1)
        root = Path(self.tmp.name)
        args = run.make_parser().parse_args(["--mode", "demo", "--recover-only", "--date", "2026-11-05"])
        with patch.object(run, "now_utc", return_value=next_day):
            requested_config, requested_session = run.configuration(args)
        old_session = {**self.session, "id": "previous", "status": "RECOVERY_REQUIRED"}
        old_end = old_session["end"]
        trade = self.trade()
        trade["session_id"] = "previous"
        identity = "fake-owner"
        recovery_path = root / "runtime" / "single_run" / ("demo_" + identity + ".json")
        previous = run.Store(recovery_path)
        previous.data = {**self.store.data, "identity": identity, "mode": "demo", "config": self.config,
                         "session": old_session, "signal": self.signal(.73).state,
                         "result_directory": str(root / "results" / "previous")}
        previous.save()
        client = Mock(identity=identity)
        closed = False
        def send(side, cancel_id=None):
            nonlocal closed
            self.assertEqual(side, -1)
            self.assertIsNone(cancel_id)
            closed = True
            return "12"
        def snapshot():
            return {"at": (next_day + timedelta(seconds=2)).isoformat(), "pending": [],
                    "orders": [order_row("12", -1, "100.45", received=next_day,
                                         executed=next_day + timedelta(seconds=1))] if closed else [],
                    "position": {"net": 0 if closed else 1, "gross": 0 if closed else 1, "closable": 0 if closed else 1},
                    "deposit": {"cur_cd": "USD", "fee": "2" if closed else "0", "etc_fee": "0",
                                "cls_pl_amt": "45" if closed else "0", "dps_aset_amt": "100043" if closed else "100000"}}
        client.send_order.side_effect = send
        client.snapshot.side_effect = snapshot
        client.quote.return_value = {"bid": 100.45, "ask": 100.47, "bid_qty": 1, "ask_qty": 1,
                                    "spread_ticks": 2, "received_at": next_day.isoformat(), "observed_at": next_day.isoformat()}
        original_executor = run.Executor
        ticks = itertools.count(0, 5)
        with patch.object(run, "ROOT", root), patch.object(run, "credentials", return_value=("fake-key", "fake-secret")), \
                patch.object(run, "NHClient", return_value=client), patch.object(run, "now_utc", return_value=next_day), \
                patch.object(run, "Executor", side_effect=lambda *a, **kw: original_executor(*a, **kw, clock=lambda: next_day)), \
                patch.object(run.time, "monotonic", side_effect=lambda: next(ticks)), patch.object(run.time, "sleep"), \
                patch.object(run, "fetch_probability") as fetch, patch("sys.stdout", new=io.StringIO()):
            result = run.run_session(args, requested_config, requested_session)
        self.assertEqual(result, 0)
        saved = run.Store(recovery_path).data
        self.assertIsNone(saved["active"])
        self.assertEqual(saved["session"]["status"], "COMPLETED")
        self.assertEqual(saved["session"]["end"], old_end)
        self.assertEqual(len(saved["trades"]), 1)
        client.send_order.assert_called_once_with(-1)
        client.preflight.assert_not_called()
        fetch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
