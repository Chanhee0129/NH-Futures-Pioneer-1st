"""Actual REST adapter + strategy, fake transport/clock only; no network or credentials."""
import json
from datetime import datetime
from unittest.mock import Mock, patch

import test_average_prices as support
import test_early_exit_diagnostics as incident

run = support.run
Broker = run.DemoBroker


class TransientReadRecoveryTests(incident.IncidentCase):
    def wired_harness(self, failure, *, api="order-history", failures=1):
        h = self.harness()
        # Each subtest must keep its own exclusive-create report, like a real run.
        report_dir = self.directory / f"scenario_{len(list(self.directory.iterdir()))}"
        report_dir.mkdir()
        h.session.log.directory = report_dir
        h.session.store(result_directory=str(report_dir))
        attempts = []
        remaining = [failures]

        def transport(path, payload, authorization=None):
            name = next(key for key, value in run.PATHS.items() if value == path)
            self.assertNotIn(name, run.MUTATIONS)
            attempts.append((h.moment[0], name))
            if (name == api and h.moment[0].strftime("%H%M%S") >= "151000"
                    and (remaining[0] is None or remaining[0] > 0)):
                if remaining[0] is not None:
                    remaining[0] -= 1
                if failure == "timeout":
                    raise TimeoutError("Synthetic timeout; raw detail must not enter retry logs")
                if failure == "disconnect":
                    raise ConnectionResetError("Synthetic disconnect")
                if failure == "empty":
                    return 200, {}
                if failure == "empty_json":
                    raise json.JSONDecodeError("Synthetic empty body", "", 0)
                if failure == "url_timeout":
                    raise run.error.URLError(TimeoutError("Synthetic urllib timeout"))
                if failure == "auth":
                    return 401, {}
                if failure == "rate_limit":
                    return 429, {}
                if failure == "mismatch":
                    return 200, {"nrec": "1", "nxt_key": "", "Occurs1": [support.position_row(
                        0, occurs1_trd_div="2", occurs1_opint_qty="9", occurs1_cls_psb_qty="9")]}
                raise AssertionError("Unknown synthetic fault")
            if name == "order-history":
                rows = []
                for order in h.ledger:
                    row = support.order_row(0, side=run.SIDE[order["side"]], quantity=order["quantity"],
                        filled=order["filled"], remaining=order["remaining"], cancelled=order["cancelled"],
                        order_id=order["id"])
                    row["occurs1_trd_dt"] = "20261028"
                    rows.append(row)
                return 200, {"nrec": str(len(rows)), "nxt_key": "", "Occurs1": rows}
            if name == "open-interest":
                net = sum(order["filled"] * (1 if order["side"] == "BUY" else -1) for order in h.ledger)
                rows = [] if not net else [support.position_row(0, occurs1_trd_div="1" if net > 0 else "2",
                    occurs1_opint_qty=str(abs(net)), occurs1_cls_psb_qty=str(abs(net)))]
                return 200, {"nrec": str(len(rows)), "nxt_key": "", "Occurs1": rows}
            if name == "price":
                return 200, {"sym_exch": support.SYMBOL, "lst_trd_dt": "20261215",
                             "mltplr": "1000000", "last_pric": "107.85"}
            if name == "price-bid":
                return 200, {"sym": support.SYMBOL, "Occurs1": []}
            raise AssertionError("Unexpected transport path")

        wire = Broker(h.session.log, settings={}, transport=Mock(side_effect=transport),
                      now=lambda: h.moment[0], sleep=h.session.sleep, max_order_quantity=10)
        wire.ensure_token = Mock()
        h.broker.orders.side_effect = wire.orders
        h.broker.positions.side_effect = wire.positions
        h.broker.request.side_effect = wire.request
        h.wire, h.attempts = wire, attempts
        return h

    def assert_scheduled(self, h):
        self.assertTrue(h.execute())
        self.assertEqual([(t.strftime("%H:%M:%S"), side, qty) for t, side, qty in h.sent],
                         [("15:00:00", "SELL", 10), ("15:30:00", "BUY", 10)])
        self.assertTrue(h.session.state["flat_verified"])
        self.assertFalse(any(event == "early_exit" for _, event, _ in h.events))
        h.broker.cancel_order.assert_not_called()

    def test_legacy_single_attempt_timeout_empty_disconnect_each_causes_1510_exit(self):
        # Bypass only the new retry wrapper to retain a reproducible pre-fix control.
        once = getattr(Broker, "_request_once", Broker.request)
        for fault in ("timeout", "empty", "disconnect"):
            with self.subTest(fault=fault), patch.object(Broker, "request", once):
                h = self.wired_harness(fault)
                self.assertFalse(h.execute())
                self.assertEqual(h.sent[-1][0].strftime("%H:%M:%S"), "15:10:00")
                self.assertEqual(h.sent[-1][1:], ("BUY", 10))
                self.assertTrue(any(event == "early_exit" for _, event, _ in h.events))

    def test_timeout_recovers_until_scheduled_exit(self):
        self.assert_scheduled(self.wired_harness("timeout"))

    def test_empty_response_recovers_until_scheduled_exit(self):
        self.assert_scheduled(self.wired_harness("empty"))

    def test_disconnect_recovers_until_scheduled_exit(self):
        self.assert_scheduled(self.wired_harness("disconnect"))

    def test_urllib_timeout_and_empty_http_body_recover(self):
        for fault in ("url_timeout", "empty_json"):
            with self.subTest(fault=fault):
                self.assert_scheduled(self.wired_harness(fault))

    def test_position_read_recovers_without_changing_verified_quantity(self):
        for fault in ("timeout", "empty", "disconnect"):
            with self.subTest(fault=fault):
                self.assert_scheduled(self.wired_harness(fault, api="open-interest"))

    def test_two_failures_use_bounded_backoff_and_log_recovery(self):
        h = self.wired_harness("timeout", failures=2)
        self.assert_scheduled(h)
        times = [t for t, api in h.attempts if api == "order-history"
                 and "15:10:00" <= t.strftime("%H:%M:%S") < "15:10:10"]
        self.assertEqual([(t-times[0]).total_seconds() for t in times], [0, 1, 3])
        retries = [values for _, event, values in h.events if event == "read_retry"]
        self.assertEqual([r["delay_seconds"] for r in retries], [1, 2])
        self.assertTrue(any(event == "read_recovered" for _, event, _ in h.events))

    def test_exhaustion_retains_existing_abort_policy_after_reconciliation(self):
        h = self.wired_harness("timeout", failures=3)
        self.assertFalse(h.execute())
        self.assertEqual(h.sent[-1][0].strftime("%H:%M:%S"), "15:10:03")
        self.assertTrue(any(event == "read_retry_exhausted" for _, event, _ in h.events))
        self.assertTrue(any(event == "early_exit" for _, event, _ in h.events))

    def test_persistent_failure_never_guesses_exit_quantity(self):
        h = self.wired_harness("disconnect", api="open-interest", failures=None)
        self.assertFalse(h.execute())
        self.assertEqual(len(h.sent), 1)
        self.assertEqual(h.session.state["phase"], "attention")

    def test_market_only_failure_retries_at_exit_preparation_then_keeps_schedule(self):
        h = self.wired_harness("empty", api="price-bid")
        self.assert_scheduled(h)
        self.assertTrue(any(event == "read_recovered" and values["api"] == "price-bid"
                            for _, event, values in h.events))

    def test_market_only_persistent_failure_does_not_trigger_early_exit(self):
        self.assert_scheduled(self.wired_harness("timeout", api="price-bid", failures=None))

    def test_optional_quote_failure_at_1510_recovers_without_opposite_order(self):
        # The normal strategy does not poll quotes at 15:10. Exercise its optional
        # collector at that instant without adding a live subscription to production.
        for fault in ("timeout", "empty", "disconnect"):
            with self.subTest(fault=fault):
                h = self.wired_harness(fault, api="price-bid")
                original_sleep = h.session.sleep
                injected = [False]

                def sleep(seconds):
                    original_sleep(seconds)
                    if not injected[0] and h.moment[0].strftime("%H%M%S") >= "151000":
                        injected[0] = True
                        h.session.record_quotes("observation")

                h.session.sleep = sleep
                self.assert_scheduled(h)
                self.assertTrue(any(t.strftime("%H:%M:%S") == "15:10:00" and api == "price-bid"
                                    for t, api in h.attempts))
                self.assertTrue(any(event == "read_recovered" and values["domain"] == "market"
                                    for _, event, values in h.events))

    def test_mismatch_is_not_retried_as_network_noise(self):
        h = self.wired_harness("mismatch", api="open-interest")
        self.assertFalse(h.execute())
        self.assertTrue(any(event == "early_exit" for _, event, _ in h.events))
        self.assertFalse(any(event == "read_retry" for _, event, _ in h.events))


class RetryBoundaryTests(support.OfflineCase):
    def adapter(self, effect):
        log = Mock(secrets=())
        broker = Broker(log, settings={}, transport=Mock(side_effect=effect), sleep=Mock(),
                        now=lambda: datetime(2026, 10, 28, 15, 30, tzinfo=run.KST))
        broker.ensure_token = Mock()
        return broker

    def test_mutation_timeout_empty_disconnect_never_retried(self):
        for fault in (TimeoutError("synthetic"), ConnectionResetError("synthetic"), (200, {})):
            for operation in ("order", "cancel"):
                with self.subTest(fault=type(fault).__name__, operation=operation):
                    broker = self.adapter([fault])
                    payload = {"sym": support.SYMBOL, "trd_div": "1", "ord_qty": "1"}
                    payload.update({"ord_tp_cd": "2", "ord_pric": "0", "exec_cnd_cd": "1"}
                                   if operation == "order" else {"org_ord_no": "1"})
                    with self.assertRaises(run.UnknownOrderOutcome):
                        broker.request(operation, payload)
                    self.assertEqual(broker.transport.call_count, 1)
                    broker.sleep.assert_not_called()

    def test_http_auth_rate_limit_and_business_errors_not_retried(self):
        for response in ((401, {}), (403, {}), (429, {}), (500, {}), (200, {"msg_cd": "TEST_ERROR"})):
            with self.subTest(status=response[0]):
                broker = self.adapter([response])
                with self.assertRaises(run.BrokerError):
                    broker.request("order-history", {})
                self.assertEqual(broker.transport.call_count, 1)
                broker.sleep.assert_not_called()

    def test_nonempty_malformed_json_or_schema_not_retried(self):
        for response in (json.JSONDecodeError("synthetic", "{", 1), (200, {"nrec": "bad"})):
            with self.subTest(response_type=type(response).__name__):
                broker = self.adapter([response])
                with self.assertRaises(run.BrokerError):
                    broker.orders()
                self.assertEqual(broker.transport.call_count, 1)
                broker.sleep.assert_not_called()

    def test_local_logging_error_is_not_network_retry(self):
        broker = self.adapter([(200, {"nrec": "0", "nxt_key": "", "Occurs1": []})])
        broker.log.emit.side_effect = OSError("Synthetic local disk failure")
        with self.assertRaises(OSError):
            broker.orders()
        broker.transport.assert_not_called()
        broker.sleep.assert_not_called()

    def test_retry_logs_do_not_include_exception_payload(self):
        marker = "PRIVATE_TEST_SENTINEL"
        broker = self.adapter([TimeoutError(marker), (200, {"nrec": "0", "nxt_key": "", "Occurs1": []})])
        self.assertEqual(broker.orders(), [])
        self.assertNotIn(marker, str(broker.log.emit.call_args_list))

    def test_keyboard_interrupt_not_retried(self):
        broker = self.adapter([KeyboardInterrupt()])
        with self.assertRaises((run.BrokerError, KeyboardInterrupt)):
            broker.orders()
        self.assertEqual(broker.transport.call_count, 1)
        broker.sleep.assert_not_called()

    def test_valid_empty_position_list_is_not_transport_failure(self):
        broker = self.adapter([(200, {"nrec": "0", "nxt_key": "", "Occurs1": []})])
        self.assertEqual(broker.positions(), [])
        self.assertEqual(broker.transport.call_count, 1)
        broker.sleep.assert_not_called()

    def test_page_retry_preserves_cursor_and_does_not_duplicate_rows(self):
        broker = self.adapter([
            (200, {"nrec": "1", "nxt_key": "NEXT", "Occurs1": [{"sample": 1}]}),
            TimeoutError("synthetic"),
            (200, {"nrec": "1", "nxt_key": "", "Occurs1": [{"sample": 2}]}),
        ])
        self.assertEqual(broker._rows("order-history", {}), [{"sample": 1}, {"sample": 2}])
        self.assertEqual([call.args[1]["nxt_key"] for call in broker.transport.call_args_list],
                         ["", "NEXT", "NEXT"])
