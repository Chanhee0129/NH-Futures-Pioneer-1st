"""Fresh exit validation and dispatch-time guards. Offline transports only."""
from datetime import datetime, timedelta
import threading
from unittest.mock import Mock

import test_average_prices as support
import test_early_exit_diagnostics as incident
import test_transient_read_recovery as recovery

run = support.run


class ExitDispatchGuards(incident.IncidentCase):
    def wired(self):
        return recovery.TransientReadRecoveryTests.wired_harness(self, "timeout", failures=0)

    def test_already_flat_before_exit_never_sends_opposite_order(self):
        h = self.wired()
        positions = h.broker.positions.side_effect
        h.broker.positions.side_effect = lambda: [] if h.moment[0] >= h.plan.exit else positions()
        self.assertFalse(h.execute())
        self.assertEqual(len(h.sent), 1)
        self.assertEqual(h.session.state["phase"], "attention")
        self.assertFalse(h.session.state["flat_verified"])

    def test_changed_quantity_or_closable_is_not_resized_from_stale_plan(self):
        for change in ({"quantity": 6, "closable": 6}, {"closable": 0}, {"side": "BUY"}):
            with self.subTest(change=change):
                h = self.wired()
                original = h.broker.positions.side_effect

                def positions():
                    rows = original()
                    if h.moment[0] >= h.plan.exit:
                        rows[0].update(change)
                    return rows

                h.broker.positions.side_effect = positions
                self.assertFalse(h.execute())
                self.assertEqual(len(h.sent), 1)
                self.assertFalse(h.session.state["flat_verified"])

    def test_entry_order_missing_in_latest_snapshot_blocks_exit(self):
        h = self.wired()
        original = h.broker.orders.side_effect
        h.broker.orders.side_effect = lambda: [] if h.moment[0] >= h.plan.exit else original()
        self.assertFalse(h.execute())
        self.assertEqual(len(h.sent), 1)

    def test_account_key_identity_change_blocks_exit_without_printing_key(self):
        h = self.wired()
        wait = h.session.wait

        def changed_wait(target):
            result = wait(target)
            if target == h.plan.exit:
                h.broker.settings = {"NH_APP_KEY": "DIFFERENT_OFFLINE_IDENTITY"}
            return result

        h.session.wait = changed_wait
        self.assertFalse(h.execute())
        self.assertEqual(len(h.sent), 1)
        self.assertNotIn("DIFFERENT_OFFLINE_IDENTITY", str(h.events))

    def test_state_change_after_intent_store_marks_not_sent(self):
        h = self.wired()

        def save(state):
            if state["phase"] == "exit_pending":
                h.broker.positions.side_effect = lambda: []

        h.session.guard.save.side_effect = save
        self.assertFalse(h.execute())
        self.assertEqual(len(h.sent), 1)
        exit_leg = h.session.state["legs"][h.session.state["exit"]]
        self.assertTrue(exit_leg["not_sent"])
        self.assertIsNone(exit_leg["sent_at"])
        self.assertEqual(exit_leg["not_sent_reason"], "exit_revalidation_failed")
        # abort must not poll/retry a positively identified pre-dispatch rejection.
        self.assertEqual(h.broker.send_order.call_count, 2)  # entry + blocked exit method, only one transport

    def test_state_store_delay_past_cutoff_marks_not_sent(self):
        session = self.session()
        now = [datetime(2026, 10, 27, 15, 34, 59, tzinfo=run.KST)]
        session.now = lambda: now[0]
        session.monotonic = lambda: now[0].timestamp()
        entry = self.parsed_order(0)
        self.set_observations(session, entry)
        session.broker.orders.return_value = [entry]
        session.broker.positions.return_value = self.broker([support.position_row(0)]).positions()

        def save(state):
            if state["phase"] == "exit_pending":
                now[0] = datetime(2026, 10, 27, 15, 35, 1, tzinfo=run.KST)

        session.guard.save.side_effect = save
        with self.assertRaises(run.OrderNotSent):
            session.close()
        session.broker.send_order.assert_not_called()
        self.assertTrue(session.state["legs"][-1]["not_sent"])

    def test_final_revalidation_query_failure_is_not_sent_or_resent(self):
        h = self.wired()

        def save(state):
            if state["phase"] == "exit_pending":
                h.broker.orders.side_effect = run.BrokerError("Synthetic last query failure")

        h.session.guard.save.side_effect = save
        self.assertFalse(h.execute())
        self.assertEqual(len(h.sent), 1)
        self.assertTrue(h.session.state["legs"][-1]["not_sent"])

    def test_resume_with_already_filled_exit_does_not_send_again(self):
        h = self.wired()
        self.assertTrue(h.execute())
        previous = len(h.sent)
        h.session.store(phase="attention", flat_verified=False)
        h.session.run(resume=True)
        self.assertEqual(len(h.sent), previous)
        self.assertTrue(h.session.state["flat_verified"])

    def test_real_broker_session_without_account_binding_fails_closed(self):
        session = self.session()
        broker = recovery.Broker(Mock(secrets=()), settings={}, transport=Mock())
        session.broker = broker
        with self.assertRaises(run.OrderNotSent) as raised:
            session.close()
        self.assertEqual(raised.exception.reason, "account_identity_missing")
        broker.transport.assert_not_called()

    def test_residual_toctou_external_fill_after_final_read_cannot_be_atomically_prevented(self):
        h = self.wired()
        emit = h.session.log.emit.side_effect
        injected = [False]
        parser = recovery.Broker(Mock(secrets=()), settings={}, max_order_quantity=10)
        parser._rows = Mock()

        def late_external_fill(event, **values):
            emit(event, **values)
            if event == "reconciliation" and h.session.state["phase"] == "exit_pending" and not injected[0]:
                # Both query responses already exist. Another client trades before our request.
                injected[0] = True
                raw = support.order_row(0, side="1", order_id="99")
                raw.update(occurs1_trd_dt="20261028", occurs1_exch_rcv_tm="153000")
                parser._rows.return_value = [raw]
                h.ledger.append(parser.orders()[0])

        h.session.log.emit.side_effect = late_external_fill
        self.assertFalse(h.execute())
        self.assertTrue(injected[0])
        self.assertEqual(len(h.sent), 2)
        self.assertEqual(sum(o["filled"] * (1 if o["side"] == "BUY" else -1) for o in h.ledger), 10)
        self.assertFalse(h.session.state["flat_verified"])

    def test_same_process_concurrent_close_and_direct_order_are_blocked(self):
        session = self.session()
        entry = self.parsed_order(0)
        exit_order = self.parsed_order(0, side="2", order_id="2")
        position = self.broker([support.position_row(0)]).positions()[0]
        self.set_observations(session, entry)
        ready, release = threading.Event(), threading.Event()
        dispatched, errors = [], []

        def orders():
            if not dispatched:
                ready.set()
                if not release.wait(3):
                    raise AssertionError("Test synchronization timed out")
            return [entry, exit_order] if dispatched else [entry]

        def send(*args):
            dispatched.append(args)
            return {"id": exit_order["id"], "sent_at": session.now().isoformat(), "received_at": session.now().isoformat()}

        session.broker.orders.side_effect = orders
        session.broker.positions.side_effect = lambda: [] if dispatched else [position]
        session.broker.send_order.side_effect = send

        def close():
            try:
                session.close()
            except BaseException as exc:
                errors.append(type(exc).__name__)

        worker = threading.Thread(target=close)
        worker.start()
        try:
            self.assertTrue(ready.wait(3))
            with self.assertRaises(run.OrderNotSent):
                session.close()
            other = recovery.Broker(Mock(secrets=()), settings={}, transport=Mock())
            other.ensure_token = Mock()
            with self.assertRaises(run.OrderNotSent):
                other.send_order(support.SYMBOL, "SELL", 1)
            other.transport.assert_not_called()
        finally:
            release.set()
            worker.join(3)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(len(dispatched), 1)


class ActualBrokerDispatchGuards(support.OfflineCase):
    def adapter(self):
        now = [datetime(2026, 10, 28, 15, 34, 59, tzinfo=run.KST)]
        broker = recovery.Broker(Mock(secrets=()), settings={}, now=lambda: now[0],
                                 transport=Mock(return_value=(200, {"ord_no": "1"})))
        broker.ensure_token = Mock()
        return broker, now

    def assert_blocked(self, broker):
        with self.assertRaises(run.OrderNotSent):
            broker.send_order(support.SYMBOL, "BUY", 1)
        broker.transport.assert_not_called()
        self.assertEqual(broker.orders_sent, 0)

    def test_authentication_delay_rechecks_at_transport_boundary(self):
        broker, now = self.adapter()
        broker.ensure_token.side_effect = lambda _: now.__setitem__(0, now[0] + timedelta(seconds=2))
        self.assert_blocked(broker)

    def test_request_log_delay_rechecks_at_transport_boundary(self):
        broker, now = self.adapter()

        def emit(event, **values):
            if event == "broker_request":
                now[0] += timedelta(seconds=2)

        broker.log.emit.side_effect = emit
        self.assert_blocked(broker)

    def test_latest_query_delay_rechecks_at_transport_boundary(self):
        broker, now = self.adapter()
        broker._pre_order_guard = lambda: now.__setitem__(0, now[0] + timedelta(seconds=2))
        self.assert_blocked(broker)

    def test_new_trading_day_does_not_reuse_previous_order_window(self):
        broker, now = self.adapter()
        now[0] += timedelta(days=1)
        self.assert_blocked(broker)

    def test_clock_without_timezone_is_not_assumed_safe(self):
        broker, now = self.adapter()
        now[0] = now[0].replace(tzinfo=None)
        self.assert_blocked(broker)

    def test_exact_cutoff_is_exclusive_and_reason_has_kst_basis(self):
        broker, now = self.adapter()
        now[0] += timedelta(seconds=1)
        self.assert_blocked(broker)
        events = [call.kwargs for call in broker.log.emit.call_args_list if call.args[0] == "order_dispatch_blocked"]
        self.assertEqual(events[-1]["exclusive_until"], "15:35:00")
        self.assertEqual(events[-1]["clock_basis"], "local_wall_clock_KST")

    def test_monotonic_close_deadline_blocks_even_inside_wall_clock_window(self):
        broker, now = self.adapter()
        broker._final_order_guard = lambda: run.check_order_window(
            now[0], "20261028", broker.log, stage="exit", deadline=180, monotonic=lambda: 181)
        self.assert_blocked(broker)

    def test_dispatch_timestamp_is_recorded_without_claiming_server_receipt(self):
        broker, now = self.adapter()
        ack = broker.send_order(support.SYMBOL, "BUY", 1)
        self.assertEqual(ack["dispatch_checked_at"], now[0].isoformat())
        self.assertEqual(broker.transport.call_count, 1)

    def test_transport_delay_cannot_guarantee_server_receipt_before_cutoff(self):
        broker, now = self.adapter()

        def transport(*args):
            now[0] += timedelta(seconds=2)
            return 200, {"ord_no": "1"}

        broker.transport.side_effect = transport
        ack = broker.send_order(support.SYMBOL, "BUY", 1)
        self.assertIn("15:34:59", ack["dispatch_checked_at"])
        self.assertIn("15:35:01", ack["received_at"])
        self.assertEqual(broker.transport.call_count, 1)

    def test_reentrant_mutation_is_blocked(self):
        broker, _ = self.adapter()

        def transport(*args):
            with self.assertRaises(run.OrderNotSent):
                broker.send_order(support.SYMBOL, "BUY", 1)
            return 200, {"ord_no": "1"}

        broker.transport.side_effect = transport
        broker.send_order(support.SYMBOL, "BUY", 1)
        self.assertEqual(broker.transport.call_count, 1)
