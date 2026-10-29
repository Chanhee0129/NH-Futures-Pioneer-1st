"""Offline reproductions of PRE-PHASE-2 policy, not approval of emergency liquidation.

All October 28 executions here are synthetic. No trading network is available.
The fixture explicitly sets recovery_policy=None to preserve historical controls.
Production defaults and Phase 2 cases are exercised in test_phase2_recovery.py.
"""
import contextlib
import importlib.util
import io
import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch
import unittest

import test_average_prices as support

run = support.run
spec = importlib.util.spec_from_file_location("early_exit_diagnostics", support.WEEK / "archive" / "investigate_early_exit.py")
diagnostic = importlib.util.module_from_spec(spec)
spec.loader.exec_module(diagnostic)


class IncidentCase(support.OfflineCase):
    def harness(self, failure_domain=None, persistent=False, exit_mode=None, quotes_fail=False):
        """Real execute_demo/run/abort/close, fake clock and broker only."""
        moment = [datetime(2026, 10, 28, 14, 59, tzinfo=run.KST)]
        plan = run.make_schedule("20261028", "14:59", "15:00", "15:30")
        log = Mock(directory=self.directory, secrets=())
        guard = Mock(state=None, directory=self.directory)
        guard.__enter__ = Mock(return_value=guard)
        guard.__exit__ = Mock(return_value=False)
        broker = Mock(settings={"NH_APP_KEY": "OFFLINE_TEST_IDENTIFIER"}, orders_sent=0,
                      authorization=None, last_request={})
        parser_broker = self.broker([])
        ledger, sent, observed_events, queries = [], [], [], []
        failure_used = [False]

        def sleep(seconds):
            moment[0] += timedelta(seconds=seconds)

        def wait(target):
            moment[0] = max(moment[0], target)
            return moment[0]

        session = run.DemoSession(broker, log, guard, plan, support.SYMBOL,
            now=lambda: moment[0], sleep=sleep, wait=wait, monotonic=lambda: moment[0].timestamp(),
            quantity=10, allowed_prefixes=("A67",), capture_quotes=True, recovery_policy=None)

        def emit(event, **values):
            observed_events.append((moment[0], event, values))

        log.emit.side_effect = emit

        def query(domain):
            queries.append((moment[0], domain))
            if domain == failure_domain and moment[0].strftime("%H%M%S") >= "151000":
                if persistent or not failure_used[0]:
                    failure_used[0] = True
                    raise run.BrokerError("Synthetic read-only failure: " + domain)

        def orders():
            query("orders")
            return [dict(order) for order in ledger]

        def positions():
            query("positions")
            net = sum(order["filled"] * (1 if order["side"] == "BUY" else -1) for order in ledger)
            if not net:
                return []
            row = support.position_row(0, occurs1_trd_div="1" if net > 0 else "2",
                                       occurs1_opint_qty=str(abs(net)), occurs1_cls_psb_qty=str(abs(net)))
            parser_broker._rows.return_value = [row]
            return parser_broker.positions()

        def send(symbol, side, quantity):
            # Real broker invokes these after auth and just before its Mock transport.
            for name in ("_pre_order_guard", "_final_order_guard"):
                callback = broker.__dict__.get(name)
                if callable(callback):
                    callback()
            sent.append((moment[0], side, quantity))
            broker.orders_sent += 1
            broker.last_request = {"sent_at": moment[0].isoformat()}
            if ledger and exit_mode == "unknown":
                raise run.UnknownOrderOutcome("Synthetic uncertain exit response")
            if ledger and exit_mode == "auth_failure":
                raise run.BrokerError("Synthetic authentication failure before exit transport")
            filled = 4 if ledger and exit_mode == "partial" else quantity
            row = support.order_row(0, side=run.SIDE[side], quantity=quantity, filled=filled,
                                    remaining=quantity-filled, order_id=str(len(ledger)+1))
            row["occurs1_trd_dt"] = "20261028"
            row["occurs1_exch_rcv_tm"] = moment[0].strftime("%H%M%S")
            parser_broker._rows.return_value = [row]
            order = parser_broker.orders()[0]
            ledger.append(order)
            return {"id": order["id"], "sent_at": moment[0].isoformat(),
                    "received_at": moment[0].isoformat()}

        def request(name, payload):
            queries.append((moment[0], name))
            if name == "price-bid":
                if quotes_fail:
                    raise run.BrokerError("Synthetic market read failure")
                return {"sym": support.SYMBOL, "Occurs1": []}
            return {"sym_exch": support.SYMBOL, "lst_trd_dt": "20261215",
                    "mltplr": "1000000", "last_pric": "107.85"}

        broker.orders.side_effect = orders
        broker.positions.side_effect = positions
        broker.send_order.side_effect = send
        broker.cancel_order.side_effect = run.UnknownOrderOutcome("Synthetic uncertain cancellation")
        broker.orderable.return_value = 10
        broker.request.side_effect = request
        args = SimpleNamespace(resume=False, quantity=10, strategy_run=True,
                               symbol=support.SYMBOL, date="20261028")

        def execute():
            with patch.object(run, "RuntimeGuard", return_value=guard), \
                 patch.object(run, "DemoBroker", return_value=broker), \
                 patch.object(run, "DemoSession", return_value=session), \
                 patch.object(run, "prepare_signal", return_value={"direction": "SELL"}), \
                 patch.object(run, "save_market_history"), contextlib.redirect_stdout(io.StringIO()):
                return run.execute_demo(args, log, plan)

        return SimpleNamespace(session=session, broker=broker, execute=execute, sent=sent,
                               events=observed_events, queries=queries, moment=moment,
                               plan=plan, ledger=ledger)


class CurrentPolicyReproductionTests(IncidentCase):
    def test_normal_short_position_exits_at_1530(self):
        h = self.harness()
        self.assertTrue(h.execute())
        self.assertEqual([(t.strftime("%H:%M"), side, q) for t, side, q in h.sent],
                         [("15:00", "SELL", 10), ("15:30", "BUY", 10)])
        self.assertTrue(h.session.state["flat_verified"])
        self.assertFalse(any(event == "early_exit" for _, event, _ in h.events))

    def test_transient_order_read_failure_reproduces_1510_early_exit(self):
        h = self.harness(failure_domain="orders")
        self.assertFalse(h.execute())
        self.assertEqual(h.sent[-1][0].strftime("%H:%M:%S"), "15:10:00")
        self.assertEqual(h.sent[-1][1:], ("BUY", 10))
        self.assertTrue(any(event == "demo_error" for _, event, _ in h.events))
        self.assertTrue(any(event == "early_exit" for _, event, _ in h.events))
        self.assertFalse(any(event == "exit_trigger" for _, event, _ in h.events))
        self.assertEqual(h.session.state["phase"], "completed")

    def test_transient_position_read_failure_also_reproduces_early_exit(self):
        h = self.harness(failure_domain="positions")
        h.execute()
        self.assertEqual(h.sent[-1][0].strftime("%H:%M"), "15:10")
        self.assertEqual(len(h.sent), 2)

    def test_persistent_position_failure_does_not_guess_quantity(self):
        h = self.harness(failure_domain="positions", persistent=True)
        self.assertFalse(h.execute())
        self.assertEqual(len(h.sent), 1)
        self.assertEqual(h.session.state["phase"], "attention")
        self.assertFalse(h.session.state["flat_verified"])

    def test_persistent_order_failure_does_not_resend(self):
        h = self.harness(failure_domain="orders", persistent=True)
        h.execute()
        self.assertEqual(len(h.sent), 1)
        self.assertEqual(h.session.state["phase"], "attention")

    def test_short_market_gap_at_1510_has_no_market_subscription_to_fail(self):
        h = self.harness()
        h.execute()
        calls = [(t, name) for t, name in h.queries if "15:10:00" <= t.strftime("%H:%M:%S") < "15:11:00"]
        self.assertTrue(calls)
        self.assertEqual({name for _, name in calls}, {"orders", "positions"})
        self.assertEqual(h.sent[-1][0], h.plan.exit)

    def test_long_market_gap_and_optional_quote_failure_keep_schedule(self):
        h = self.harness(quotes_fail=True)
        self.assertTrue(h.execute())
        self.assertEqual(h.sent[-1][0], h.plan.exit)
        self.assertEqual(sum(event == "quotes_unavailable" for _, event, _ in h.events), 2)
        middle = {name for t, name in h.queries if "15:10:00" <= t.strftime("%H:%M:%S") < "15:29:30"}
        self.assertEqual(middle, {"orders", "positions"})

    def test_1530_uncertain_exit_response_not_resent(self):
        h = self.harness(exit_mode="unknown")
        self.assertFalse(h.execute())
        self.assertEqual(len(h.sent), 2)
        self.assertEqual(h.sent[-1][0], h.plan.exit)
        self.assertEqual(h.session.state["phase"], "attention")
        h.broker.cancel_order.assert_not_called()

    def test_1530_pretransport_auth_failure_not_resent(self):
        h = self.harness(exit_mode="auth_failure")
        h.execute()
        self.assertEqual(len(h.sent), 2)
        self.assertEqual(h.session.state["phase"], "attention")

    def test_partial_exit_uncertain_cancel_not_duplicated(self):
        h = self.harness(exit_mode="partial")
        h.execute()
        self.assertEqual(len(h.sent), 2)
        self.assertEqual(h.broker.cancel_order.call_count, 1)
        self.assertEqual(h.session.expected_position(), -6)
        self.assertEqual(h.session.state["phase"], "attention")

    @unittest.skip("Not applicable: runner has no WebSocket client, access-key or resubscribe path")
    def test_websocket_disconnect_reconnect(self):
        pass


class RestFailureClassificationTests(support.OfflineCase):
    def test_stale_minute_bar_rejected_before_entry_not_holding_watchdog(self):
        plan = run.make_schedule("20261028", "14:59", "15:00", "15:30")
        body = {"sym": support.SYMBOL, "Occurs1": [{"occurs1_ref_dt": "20261028",
                "occurs1_exch_tm": "145000", "occurs1_close_pric": "107.50"}]}
        with self.assertRaises(run.RehearsalError):
            run.cutoff_signal(body, support.SYMBOL, plan, "107.85", quantity=10)

    def test_weekend_schedule_guard_is_distinct_from_data_failure(self):
        with self.assertRaises(run.RehearsalError):
            run.make_schedule("20261031", "14:59", "15:00", "15:30")
        plan = run.make_schedule("20261028", "14:59", "15:00", "15:30")
        self.assertEqual(plan.exit.hour, 15)
        # Accepting a weekday schedule is not proof of trading availability or absence of a halt.

    def real_broker(self, transport):
        broker = run.DemoBroker(Mock(secrets=()), settings={}, transport=transport)
        broker.ensure_token = Mock()
        return broker

    def test_authentication_http_failure_is_not_retried(self):
        transport = Mock(return_value=(401, {}))
        broker = self.real_broker(transport)
        with self.assertRaises(run.BrokerError):
            broker.orders()
        self.assertEqual(transport.call_count, 1)
        self.assertEqual(diagnostic.response_category({"http_status": 401}), "authentication_http_error")

    def test_rate_limit_is_distinct_but_current_runner_has_no_backoff(self):
        transport = Mock(return_value=(429, {}))
        broker = self.real_broker(transport)
        broker.sleep = Mock()
        with self.assertRaises(run.BrokerError):
            broker.positions()
        self.assertEqual(transport.call_count, 1)
        broker.sleep.assert_not_called()
        self.assertEqual(diagnostic.response_category({"http_status": 429}), "rate_limit_http_error")

    def test_token_renewal_failure_occurs_before_order_transport(self):
        transport = Mock()
        broker = self.real_broker(transport)
        broker.ensure_token.side_effect = run.BrokerError("Synthetic expired token renewal failure")
        with self.assertRaises(run.BrokerError):
            broker.send_order(support.SYMBOL, "BUY", 1)
        transport.assert_not_called()

    def test_empty_response_is_not_valid_flat_position(self):
        broker = self.real_broker(Mock(return_value=(200, {})))
        with self.assertRaises(run.BrokerError):
            broker.positions()

    def test_malformed_json_does_not_prove_market_closed(self):
        broker = self.real_broker(Mock(side_effect=json.JSONDecodeError("synthetic", "", 0)))
        with self.assertRaises(run.BrokerError):
            broker.orders()
        self.assertEqual(broker.orders_sent, 0)

    def test_business_rejection_is_not_calendar_or_halt_evidence(self):
        self.assertEqual(diagnostic.response_category({"http_status": 200, "codes": {"msg_cd": "TEST_REJECT"}}),
                         "business_error")
        self.assertEqual(diagnostic.response_category({"http_status": 200, "codes": {"msg_cd": "0000"}}),
                         "http_and_logged_codes_ok_payload_unverified")


class TimelineTests(support.OfflineCase):
    def write_events(self, records):
        path = self.directory / "events.jsonl"
        path.write_text("\n".join(json.dumps(record) for record in records) + "\n", encoding="utf-8")
        return path

    def test_previous_day_is_not_incident_evidence(self):
        self.write_events([{"recorded_at": "2026-10-27T15:10:00+09:00", "event": "early_exit"}])
        result = diagnostic.investigate(self.directory, "20261028")
        self.assertEqual(result["status"], "NO_TARGET_DATE_LOGS")
        self.assertEqual(result["timeline"], [])
        self.assertEqual(result["cause"], "UNCONFIRMED")

    def test_timezone_and_requested_window(self):
        self.write_events([{"recorded_at": "2026-10-28T06:10:00+00:00", "event": "early_exit"},
                           {"recorded_at": "2026-10-28T15:36:00+09:00", "event": "demo_finished"}])
        result = diagnostic.investigate(self.directory, "20261028")
        self.assertEqual(len(result["timeline"]), 1)
        self.assertIn("15:10:00+09:00", result["timeline"][0]["at"])
        self.assertEqual(result["target_date_event_count"], 2)

    def test_diagnostic_output_excludes_raw_secret_or_account_values(self):
        marker = "PRIVATE_SENTINEL_DO_NOT_EXPORT"
        self.write_events([{"recorded_at": "2026-10-28T15:10:00+09:00", "event": "demo_error",
                            "reason": marker, "authorization": marker, "account": marker}])
        result = diagnostic.investigate(self.directory, "20261028")
        self.assertNotIn(marker, json.dumps(result))
        self.assertNotIn(marker, diagnostic.render(result))
        self.assertTrue(result["timeline"][0]["source_reason_present"])

    def test_missing_or_naive_timestamp_not_silently_assigned_to_incident(self):
        self.write_events([{"recorded_at": "2026-10-28T15:10:00", "event": "demo_error"}])
        result = diagnostic.investigate(self.directory, "20261028")
        self.assertEqual(result["status"], "INCOMPLETE_OR_INVALID_EVIDENCE")
        self.assertEqual(len(result["issues"]), 1)

    def test_api_success_does_not_verify_market_freshness_or_position(self):
        self.write_events([{"recorded_at": "2026-10-28T15:10:00+09:00", "event": "broker_response",
                            "api": "price", "http_status": 200, "codes": {}}])
        result = diagnostic.investigate(self.directory, "20261028")
        last = result["last_observations_in_window"]
        self.assertIsNone(last["market_observation"])
        self.assertIsNone(last["position_observation"])
        self.assertIsNotNone(last["api_response"])

    def test_existing_oct27_log_replays_without_source_changes(self):
        root = support.WEEK / "results"
        before = {p: p.read_bytes() for p in root.rglob("events.jsonl")}
        result = diagnostic.investigate(root, "20261027")
        self.assertGreater(result["target_date_event_count"], 0)
        self.assertEqual(result["issues"], [])
        self.assertTrue(any(row["event"] == "flat_verified" for row in result["timeline"]))
        self.assertTrue(all(p.read_bytes() == data for p, data in before.items()))

    def test_output_refuses_existing_directory(self):
        with self.assertRaises(FileExistsError):
            diagnostic.main(["--results-root", str(self.directory), "--output-dir", str(self.directory)])


if __name__ == "__main__":
    unittest.main()
