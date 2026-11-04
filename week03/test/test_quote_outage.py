"""30초 점검과 5분 시세 장애 유예 검증. 실제 HTTP·주문 호출 없음."""
from datetime import datetime, timedelta, timezone
import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("week03_quote_outage_test_target", ROOT / "run_new.py")
run = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(run)
AT = datetime(2026, 11, 4, 0, 0, tzinfo=timezone.utc)


def settings():
    args = run.make_parser().parse_args([
        "--mode", "collect", "--date", "2026-11-04", "--start", "09:00", "--end", "23:30"])
    with patch.object(run, "now_utc", return_value=AT):
        return run.configuration(args)


def quote(at=AT, bid=100, ask=100.02, observed_at=None):
    return {"bid": bid, "ask": ask, "bid_qty": 1, "ask_qty": 1, "spread_ticks": 2,
            "received_at": at.isoformat(), "observed_at": (observed_at or at).isoformat()}


class QuoteFreshnessTests(unittest.TestCase):
    def test_default_poll_is_thirty_seconds(self):
        config, _ = settings()
        self.assertEqual(config["risk_interval"], 30)
        self.assertEqual(run.NH_QUOTE_MAX_AGE_SECONDS, 60)
        self.assertEqual(run.NH_QUOTE_OUTAGE_SECONDS, 300)

    def test_freshness_accepts_sixty_rejects_sixty_one_seconds(self):
        self.assertTrue(run.quote_is_fresh(quote(), AT + timedelta(seconds=60)))
        self.assertFalse(run.quote_is_fresh(quote(), AT + timedelta(seconds=61)))

    def test_recent_http_receipt_does_not_make_old_source_fresh(self):
        fresh_receipt = AT + timedelta(seconds=61)
        self.assertFalse(run.quote_is_fresh(quote(fresh_receipt, observed_at=AT), fresh_receipt))

    def test_future_receipt_and_malformed_timestamps_are_rejected(self):
        self.assertFalse(run.quote_is_fresh(quote(AT + timedelta(seconds=1)), AT))
        self.assertFalse(run.quote_is_fresh({"received_at": "bad", "observed_at": "bad"}, AT))

    def test_client_accepts_source_age_sixty_but_rejects_sixty_one(self):
        for age in (60, 61):
            with self.subTest(age=age):
                client = run.NHClient("fake-key", "fake-secret")
                client.last_received = AT.isoformat()
                observed = (AT - timedelta(seconds=age)).astimezone(run.NH_KST)
                client.read = Mock(return_value={
                    "sym": run.NH_SYMBOL, "biz_dt": observed.strftime("%Y%m%d"),
                    "qt_rcv_tm": observed.strftime("%H%M%S"),
                    "bid_pric_1": "100.00", "ask_pric_1": "100.02", "bid_qty_1": "1", "ask_qty_1": "1"})
                if age == 60:
                    self.assertEqual(client.quote()["bid"], 100)
                else:
                    with self.assertRaisesRegex(run.BrokerError, "nh_quote_stale_or_clock_mismatch"):
                        client.quote()


class QuoteOutageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(self.tmp.cleanup)
        self.config, self.session = settings()
        self.store = run.Store(Path(self.tmp.name) / "state.json")
        self.store.data = {"version": run.VERSION, "active": None, "entries_by_day": {},
                           "trades": [], "session": self.session, "halt_reason": None, "last_exit_at": None}
        self.journal = Mock()
        self.client = Mock()
        self.client.send_order.side_effect = AssertionError("실제 또는 예상하지 않은 주문 호출 금지")
        self.executor = run.Executor(self.client, self.store, self.journal, self.config)
        self.executor.exit = Mock()
        self.trade = {"id": "test-trade", "side": 1, "reference": .70, "signal": {"id": "signal"},
                      "entry_day": "2026-11-04", "legs": {"entry": {
                          "purpose": "entry", "side": 1, "quantity": 1, "status": "FILLED",
                          "broker_id": "11", "submitted_at": AT.isoformat(),
                          "fill": {"price": 100, "time": AT.isoformat(), "quantity": 1}}}}
        self.store.data["active"] = self.trade
        self.executor.observe_quote(quote(), AT)

    def signal(self, at, p=.73, error=None):
        signal = run.PoliticalSignal(self.config)
        signal.state.update(reference=.70, last=p, last_ok_at=at.isoformat(), last_error=error)
        return signal

    def manage(self, seconds, received_quote=None, p=.73, stopping=False):
        at = AT + timedelta(seconds=seconds)
        self.executor.manage(at, self.signal(at, p), received_quote, stopping=stopping)

    def test_transient_failure_keeps_position_and_does_not_send_order(self):
        self.manage(60)
        self.manage(120)
        self.executor.exit.assert_not_called()
        self.client.send_order.assert_not_called()
        self.assertIs(self.store.data["active"], self.trade)
        self.assertEqual(self.trade["quote_health"]["unavailable_since"], AT.isoformat())

    def test_five_minute_boundary_is_since_last_valid_receipt(self):
        self.manage(299)
        self.executor.exit.assert_not_called()
        self.manage(300)
        self.executor.exit.assert_called_once_with("oil_quote_unavailable_5min")

    def test_first_failure_without_previous_quote_starts_own_timer(self):
        del self.trade["quote_health"]
        self.manage(60)
        self.assertEqual(self.trade["quote_health"]["unavailable_since"], (AT + timedelta(seconds=60)).isoformat())
        self.manage(359)
        self.executor.exit.assert_not_called()
        self.manage(360)
        self.executor.exit.assert_called_once_with("oil_quote_unavailable_5min")

    def test_success_resets_outage_then_new_failure_gets_full_grace(self):
        self.manage(120)
        recovered = AT + timedelta(seconds=180)
        self.manage(180, quote(recovered))
        health = self.trade["quote_health"]
        self.assertIsNone(health["unavailable_since"])
        self.assertEqual(health["last_valid_received_at"], recovered.isoformat())
        self.manage(479)
        self.executor.exit.assert_not_called()
        self.manage(480)
        self.executor.exit.assert_called_once_with("oil_quote_unavailable_5min")
        self.assertEqual(sum(c.args[0] == "oil_quote_recovered" for c in self.journal.event.call_args_list), 1)

    def test_success_at_timeout_recovers_instead_of_flattening(self):
        self.manage(240)
        recovered = AT + timedelta(seconds=300)
        self.manage(300, quote(recovered))
        self.executor.exit.assert_not_called()
        self.assertIsNone(self.trade["quote_health"]["unavailable_since"])

    def test_saved_outage_survives_store_reload(self):
        self.manage(120)
        restored = run.Store(self.store.path)
        executor = run.Executor(self.client, restored, self.journal, self.config)
        executor.exit = Mock()
        at = AT + timedelta(seconds=300)
        executor.manage(at, self.signal(at), None)
        executor.exit.assert_called_once_with("oil_quote_unavailable_5min")
        self.assertEqual(restored.data["active"]["quote_health"]["unavailable_since"], AT.isoformat())

    def test_repeated_same_quote_object_cannot_reset_outage_forever(self):
        frozen = quote()
        for second in (60, 120, 180, 240):
            self.manage(second, frozen)
        self.executor.exit.assert_not_called()
        self.manage(300, frozen)
        self.executor.exit.assert_called_once_with("oil_quote_unavailable_5min")
        self.assertEqual(self.trade["quote_health"]["last_valid_received_at"], AT.isoformat())

    def test_repeated_stale_source_with_new_receipts_cannot_reset_outage(self):
        for second in (120, 180, 240):
            at = AT + timedelta(seconds=second)
            self.manage(second, quote(at, observed_at=AT))
        self.executor.exit.assert_not_called()
        self.manage(300, quote(AT + timedelta(seconds=300), observed_at=AT))
        self.executor.exit.assert_called_once_with("oil_quote_unavailable_5min")

    def test_observe_quote_persists_before_account_reconciliation(self):
        at = AT + timedelta(seconds=60)
        self.executor.observe_quote(None, at)
        self.client.snapshot.side_effect = run.BrokerError("account_unavailable")
        with self.assertRaises(run.BrokerError):
            self.executor.refresh()
        saved = run.Store(self.store.path).data["active"]["quote_health"]
        self.assertEqual(saved["unavailable_since"], AT.isoformat())
        self.assertEqual(saved["checked_at"], at.isoformat())
        self.client.send_order.assert_not_called()

    def test_explicit_stop_does_not_wait_for_quote_grace(self):
        self.manage(60, stopping=True)
        self.executor.exit.assert_called_once_with("session_end_or_stop")

    def test_political_reversal_can_exit_during_quote_grace(self):
        self.manage(60, p=.69)
        self.executor.exit.assert_called_once_with("political_probability_returned_to_reference")

    def test_political_failure_can_exit_during_quote_grace(self):
        at = AT + timedelta(seconds=60)
        self.executor.manage(at, self.signal(at, error="HTTP_503"), None)
        self.executor.exit.assert_called_once_with("political_data_unavailable")

    def test_holding_limit_still_applies_without_quote(self):
        self.config["hold_min"] = 1
        self.manage(60)
        self.executor.exit.assert_called_once_with("maximum_holding")

    def test_twenty_tick_stop_and_take_still_apply(self):
        for bid, ask, reason in ((99.80, 99.82, "stop_loss"), (100.20, 100.22, "take_profit")):
            with self.subTest(reason=reason):
                self.executor.exit.reset_mock()
                at = AT + timedelta(seconds=60)
                self.manage(60, quote(at, bid=bid, ask=ask))
                self.executor.exit.assert_called_once_with(reason)

    def test_existing_exit_leg_does_not_generate_duplicate_exit(self):
        self.trade["legs"]["exit"] = {"submitted_at": (AT + timedelta(seconds=300)).isoformat(),
                                      "status": "ACK", "broker_id": "12"}
        self.manage(300)
        self.executor.exit.assert_not_called()
        self.client.send_order.assert_not_called()

    def test_flat_account_has_no_outage_liquidation_and_no_fresh_entry(self):
        self.store.data["active"] = None
        at = AT + timedelta(seconds=300)
        self.executor.manage(at, self.signal(at), None)
        self.executor.exit.assert_not_called()
        signal = self.signal(at)
        signal.decision = Mock(return_value={"side": 1, "id": "candidate"})
        blockers = self.executor.entry_blockers(at, signal, None)
        self.assertIn("신선한 MCL 호가 없음", blockers)
        self.client.send_order.assert_not_called()

    def test_entry_seeds_timer_from_final_preorder_quote(self):
        self.store.data["active"] = None
        at = AT + timedelta(seconds=10)
        signal = self.signal(at)
        candidate = {"side": 1, "id": "new-candidate"}
        signal.decision = Mock(return_value=candidate)
        signal.consume = Mock()
        self.executor.clock = lambda: at
        self.executor.refresh = Mock(return_value={"orders": [], "deposit": {"cur_cd": "USD"}})
        self.executor._send = Mock()
        self.client.orderable.return_value = True
        self.client.quote.return_value = quote(at)
        self.assertTrue(self.executor.enter(candidate, signal))
        health = self.store.data["active"]["quote_health"]
        self.assertEqual(health["last_valid_received_at"], at.isoformat())
        self.assertIsNone(health["unavailable_since"])
        self.executor._send.assert_called_once_with("entry", 1)
        self.client.send_order.assert_not_called()


if __name__ == "__main__":
    unittest.main()
