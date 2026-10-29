"""Policy and corrected safety regressions: fake clock, real runner/parser, Mock exchange.

Optional export executes the same scenarios with networking blocked. No actual
October 28 incident data, credentials or live trading transport is used.
"""
import argparse
import contextlib
import hashlib
import io
import json
from datetime import datetime, timedelta
from pathlib import Path
import unittest
from unittest.mock import Mock

import test_average_prices as support
import test_early_exit_diagnostics as incident
import test_transient_read_recovery as recovery

run = support.run


def moment(hhmmss):
    return datetime.strptime("20261028" + hhmmss, "%Y%m%d%H%M%S").replace(tzinfo=run.KST)


SCENARIOS = [
    (name, api) for name in ("one_failure", "three_failures", "recover_1515", "through_1530")
    for api in ("order-history", "open-interest")
] + [
    ("market_down_at_exit", "price-bid"),
    ("unknown_before_exit", "order-history"),
    ("lost_ack_known_fill", "order-history"),
    ("lost_ack_reads_down", "order-history"),
    ("unknown_after_preparation", "order-history"),
    ("foreign_order_after_preparation", "order-history"),
    ("validation_crosses_order_cutoff", "order-history"),
]


class PersistentOutageTests(incident.IncidentCase):
    def scenario(self, name, api="order-history"):
        h = recovery.TransientReadRecoveryTests.wired_harness(self, "timeout", failures=0)
        base_transport = h.wire.transport.side_effect
        base_send = h.broker.send_order.side_effect
        reads, errors, acknowledgements = [], [], []
        flags = {"lost_ack": False, "foreign": None, "cutoff_delay": False}
        remaining = [1 if name == "one_failure" else 3 if name == "three_failures" else None]
        last_success = {"order-history": None, "open-interest": None, "price-bid": None}
        read_at_exit = []

        parser = recovery.Broker(Mock(secrets=()), settings={}, max_order_quantity=10)
        parser._rows = Mock()

        def fault_due(start, requested_api):
            if requested_api != api:
                return False
            if name in {"one_failure", "three_failures"}:
                return start >= moment("151000") and remaining[0] > 0
            if name == "recover_1515":
                return moment("151000") <= start < moment("151500")
            if name == "through_1530":
                return moment("151000") <= start <= moment("153000")
            if name in {"market_down_at_exit", "unknown_before_exit"}:
                return start >= moment("152930")
            if name == "unknown_after_preparation":
                return start >= moment("153000")
            if name == "lost_ack_reads_down":
                return flags["lost_ack"]
            return False

        def transport(path, payload, authorization=None):
            requested_api = next(key for key, value in run.PATHS.items() if value == path)
            self.assertNotIn(requested_api, run.MUTATIONS)
            start = h.moment[0]
            if fault_due(start, requested_api):
                if remaining[0] is not None:
                    remaining[0] -= 1
                h.session.sleep(5)  # declared simulation latency, not measured server latency
                errors.append({"api": requested_api, "started_at": start.isoformat(),
                               "failed_at": h.moment[0].isoformat(), "type": "TimeoutError"})
                raise TimeoutError("Synthetic five-second timeout")
            if name == "validation_crosses_order_cutoff" and requested_api == "order-history" and not flags["cutoff_delay"]:
                flags["cutoff_delay"] = True
                h.session.sleep(2)
            status, body = base_transport(path, payload, authorization)
            if requested_api == "order-history":
                # Preserve actual simulated receipt times for lost-response reconciliation.
                for raw, order in zip(body["Occurs1"], h.ledger):
                    raw["occurs1_exch_rcv_tm"] = order["exchange_received_time"].replace(":", "")
            reads.append({"api": requested_api, "received_at": h.moment[0].isoformat()})
            if requested_api in last_success:
                last_success[requested_api] = h.moment[0].isoformat()
            return status, body

        def send(symbol, side, quantity):
            if side == "BUY":
                read_at_exit.append({"sent_at": h.moment[0].isoformat(),
                                     "last_successful_reads": dict(last_success)})
            ack = base_send(symbol, side, quantity)
            if side == "BUY" and flags["foreign"] is not None:
                # Adversarial but possible: another pending BUY fills after our BUY.
                flags["foreign"].update(filled=10, remaining=0)
            if side == "BUY" and name in {"lost_ack_known_fill", "lost_ack_reads_down"}:
                flags["lost_ack"] = True
                raise run.UnknownOrderOutcome("Synthetic response loss AFTER exchange acceptance")
            acknowledgements.append({"side": side, "received_at": h.moment[0].isoformat()})
            return ack

        h.wire.transport.side_effect = transport
        h.broker.send_order.side_effect = send
        if name == "foreign_order_after_preparation":
            base_wait = h.session.wait

            def wait(target):
                now = base_wait(target)
                if target == h.plan.exit:
                    raw = support.order_row(0, side="1", filled=0, remaining=10, order_id="99")
                    raw.update(occurs1_trd_dt="20261028", occurs1_exch_rcv_tm="152945")
                    parser._rows.return_value = [raw]
                    flags["foreign"] = parser.orders()[0]
                    h.ledger.append(flags["foreign"])
                return now

            h.session.wait = wait

        dispatch_block_reason = None
        if name == "validation_crosses_order_cutoff":
            raw = support.order_row(0, side="2")
            raw["occurs1_trd_dt"] = "20261028"
            parser._rows.return_value = [raw]
            entry = parser.orders()[0]
            h.ledger.append(entry)
            self.set_observations(h.session, entry)
            h.session.store(phase="holding")
            h.moment[0] = moment("153459")
            try:
                h.session.close()
                success = h.session.state["phase"] == "completed"
            except run.OrderNotSent as exc:
                success = False
                dispatch_block_reason = exc.reason
        else:
            success = h.execute()

        stopped = h.moment[0]
        last_before_probe = dict(last_success)
        events = [event for _, event, _ in h.events]
        reconciliations = [(t, values) for t, event, values in h.events if event == "reconciliation"]
        result = {
            "scenario": name, "failed_api": api,
            "evidence_type": "OFFLINE_MOCK_NOT_ACTUAL_INCIDENT",
            "timeout_seconds_per_attempt": 5,
            "runner_success": success, "runner_returned_at": stopped.isoformat(),
            "dispatch_block_reason": dispatch_block_reason,
            "phase": h.session.state["phase"], "flat_verified": h.session.state["flat_verified"],
            "transmissions": [{"at": t.isoformat(), "side": side, "quantity": qty} for t, side, qty in h.sent],
            "exit_transmission_count": sum(side == "BUY" for _, side, _ in h.sent),
            "mock_cancel_calls": h.broker.cancel_order.call_count,
            "acknowledgements": acknowledgements,
            "read_state_at_exit_send": read_at_exit,
            "last_successful_reads_at_return": last_before_probe,
            "last_reconciliation_at": reconciliations[-1][0].isoformat() if reconciliations else None,
            "early_exit_event": "early_exit" in events,
            "attention_event": "attention_required" in events,
            "uncertain_order_identified": "order_identified_after_uncertain_response" in events,
            "read_retry_exhausted_count": events.count("read_retry_exhausted"),
            "failed_reads": errors,
            "mock_exchange_truth_net_quantity": sum(o["filled"] * (1 if o["side"] == "BUY" else -1) for o in h.ledger),
            "truth_note": "Mock ledger is an external oracle, NOT verified state available to the runner.",
        }
        if name in {"recover_1515", "through_1530"}:
            # No automatic restart: independent, explicitly marked read-only inspection.
            h.moment[0] = moment("151500" if name == "recover_1515" else "153001")
            before_send_count = len(h.sent)
            recovered_orders, recovered_positions = h.wire.orders(), h.wire.positions()
            result["separate_post_return_probe"] = {
                "at": h.moment[0].isoformat(), "order_count": len(recovered_orders),
                "positions": [{"side": p["side"], "quantity": p["quantity"]} for p in recovered_positions],
                "runner_phase_unchanged": h.session.state["phase"],
                "automatic_orders_after_recovery": len(h.sent) - before_send_count,
                "note": "Explicit test-only read probe after runner returned; not automatic recovery.",
            }
        return result

    def test_one_failure_both_read_domains_keep_1530(self):
        for api in ("order-history", "open-interest"):
            with self.subTest(api=api):
                r = self.scenario("one_failure", api)
                self.assertTrue(r["runner_success"])
                self.assertEqual(r["transmissions"][-1]["at"], moment("153000").isoformat())
                self.assertEqual(r["exit_transmission_count"], 1)
                self.assertTrue(r["flat_verified"])

    def test_three_failures_both_read_domains_early_close_after_recovery(self):
        for api in ("order-history", "open-interest"):
            with self.subTest(api=api):
                r = self.scenario("three_failures", api)
                self.assertEqual(r["transmissions"][-1]["at"], moment("151018").isoformat())
                self.assertTrue(r["early_exit_event"])
                self.assertTrue(r["flat_verified"])
                self.assertEqual(r["exit_transmission_count"], 1)

    def test_five_minute_outage_stops_before_recovery_and_does_not_resume(self):
        for api in ("order-history", "open-interest"):
            with self.subTest(api=api):
                r = self.scenario("recover_1515", api)
                self.assertEqual(r["phase"], "attention")
                self.assertEqual(r["exit_transmission_count"], 0)
                self.assertLess(r["runner_returned_at"], moment("151500").isoformat())
                self.assertEqual(r["separate_post_return_probe"]["positions"], [{"side": "SELL", "quantity": 10}])
                self.assertEqual(r["separate_post_return_probe"]["automatic_orders_after_recovery"], 0)

    def test_outage_through_1530_no_guess_and_no_background_schedule(self):
        for api in ("order-history", "open-interest"):
            with self.subTest(api=api):
                r = self.scenario("through_1530", api)
                self.assertEqual(r["exit_transmission_count"], 0)
                self.assertEqual(r["phase"], "attention")
                self.assertFalse(r["flat_verified"])
                self.assertEqual(r["mock_exchange_truth_net_quantity"], -10)

    def test_price_failure_does_not_block_verified_scheduled_close(self):
        r = self.scenario("market_down_at_exit", "price-bid")
        self.assertTrue(r["flat_verified"])
        self.assertEqual(r["transmissions"][-1]["at"], moment("153000").isoformat())
        self.assertEqual(r["exit_transmission_count"], 1)

    def test_order_unknown_during_exit_preparation_blocks_exit(self):
        r = self.scenario("unknown_before_exit")
        self.assertEqual(r["exit_transmission_count"], 0)
        self.assertEqual(r["phase"], "attention")

    def test_accepted_exit_response_lost_is_identified_without_resend(self):
        r = self.scenario("lost_ack_known_fill")
        self.assertEqual(r["exit_transmission_count"], 1)
        self.assertTrue(r["uncertain_order_identified"])
        self.assertTrue(r["flat_verified"])
        self.assertEqual(r["mock_exchange_truth_net_quantity"], 0)

    def test_response_loss_and_read_outage_do_not_claim_verified_flat(self):
        r = self.scenario("lost_ack_reads_down")
        self.assertEqual(r["exit_transmission_count"], 1)
        self.assertFalse(r["flat_verified"])
        self.assertEqual(r["phase"], "attention")
        self.assertEqual(r["mock_exchange_truth_net_quantity"], 0)

    def test_fresh_snapshot_blocks_1530_read_outage_before_send(self):
        r = self.scenario("unknown_after_preparation")
        self.assertEqual(r["exit_transmission_count"], 0)
        self.assertEqual(r["read_state_at_exit_send"], [])
        self.assertFalse(r["flat_verified"])
        self.assertEqual(r["phase"], "attention")

    def test_new_pending_order_after_snapshot_blocks_opposite_order(self):
        r = self.scenario("foreign_order_after_preparation")
        self.assertEqual(r["exit_transmission_count"], 0)
        self.assertEqual(r["mock_exchange_truth_net_quantity"], -10)
        self.assertEqual(r["phase"], "attention")
        self.assertFalse(r["flat_verified"])

    def test_read_latency_cannot_cross_existing_order_time_cutoff(self):
        r = self.scenario("validation_crosses_order_cutoff")
        self.assertEqual(r["runner_returned_at"], moment("153501").isoformat())
        self.assertEqual(r["exit_transmission_count"], 0)
        self.assertEqual(r["dispatch_block_reason"], "outside_order_window")


def export(path):
    rows = []
    for name, api in SCENARIOS:
        case = PersistentOutageTests()
        case.setUp()
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                rows.append(case.scenario(name, api))
        finally:
            case.doCleanups()
    result = {"evidence_type": "OFFLINE_MOCK_NOT_ACTUAL_INCIDENT",
              "run_py_sha256": hashlib.sha256((support.WEEK / "run.py").read_bytes()).hexdigest(),
              "clock": "2026-10-28 KST synthetic clock; each timeout consumes 5 simulated seconds",
              "warnings": ["Passing tests do not eliminate external TOCTOU or verify live server behavior.",
                           "Actual incident cause remains unknown without logs.",
                           "No credentials or actual trading transport used."], "scenarios": rows}
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    print("Exported", len(rows), "offline scenarios")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=Path)
    args, rest = parser.parse_known_args()
    if args.export:
        if rest:
            parser.error("Unexpected arguments")
        export(args.export)
    else:
        unittest.main(argv=[__file__, *rest])
