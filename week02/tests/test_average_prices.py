"""표준 라이브러리만 사용하는 오프라인 회귀. 실제 인증·통신·주문 금지."""
import contextlib
import csv
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from datetime import datetime
from decimal import Decimal
from unittest.mock import Mock, patch

WEEK = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("week02_test_run", WEEK / "run.py")
run = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = run
spec.loader.exec_module(run)
SYMBOL = "A676C000"
AVERAGE = "occurs1_avg_exec_pric"
POSITION_AVERAGE = "occurs1_avg_pric"
ABSENT = object()


def order_row(average="107.85", *, filled=10, remaining=0, quantity=10,
              cancelled=0, side="1", order_id="1"):
    row = {"occurs1_trd_div": side, "occurs1_ord_sts": "6" if filled else "1",
           "occurs1_ord_div_cd": "1", "occurs1_ord_qty": str(quantity),
           "occurs1_exec_qty": str(filled), "occurs1_rem_ord_qty": str(remaining),
           "occurs1_cxl_qty": str(cancelled), "occurs1_trd_dt": "20261027",
           "occurs1_ord_no": order_id, "occurs1_org_ord_no": "0",
           "occurs1_sym": SYMBOL, "occurs1_med_div": "R",
           "occurs1_exec_pric": "107.85", "occurs1_exch_rcv_tm": "150000",
           "occurs1_exch_exec_tm": "150001" if filled else "000000"}
    if average is not ABSENT:
        row[AVERAGE] = average
    return row


def position_row(average="107.85", **changes):
    row = {"occurs1_trd_div": "1", "occurs1_opint_qty": "10",
           "occurs1_cls_psb_qty": "10", "occurs1_sym": SYMBOL}
    if average is not ABSENT:
        row[POSITION_AVERAGE] = average
    row.update(changes)
    return row


class OfflineCase(unittest.TestCase):
    def setUp(self):
        # Fail even if a future regression accidentally reaches a network path.
        for target in ("socket.socket", "socket.create_connection",
                       "urllib.request.urlopen", "urllib.request.OpenerDirector.open"):
            guard = patch(target, side_effect=AssertionError("Network forbidden in regression tests"))
            guard.start()
            self.addCleanup(guard.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name)

    def broker(self, rows):
        broker = run.DemoBroker(Mock(secrets=()), settings={}, max_order_quantity=10)
        broker._rows = Mock(return_value=rows)
        return broker

    def parsed_order(self, average="107.85", **kwargs):
        return self.broker([order_row(average, **kwargs)]).orders()[0]

    def session(self):
        clock = lambda: datetime(2026, 10, 27, 15, 30, tzinfo=run.KST)
        plan = run.make_schedule("20261027", "14:59", "15:00", "15:30")
        log = Mock(directory=self.directory, secrets=())
        guard = Mock(state=None)
        broker = Mock()
        session = run.DemoSession(broker, log, guard, plan, SYMBOL, now=clock,
                                  sleep=lambda _: None, quantity=10, allowed_prefixes=("A67",), recovery_policy=None)
        session.store(multiplier="1000000", tick_size="0.01")
        return session

    def set_observations(self, session, entry, exits=()):
        legs = [{"stage": "entry", "side": entry["side"], "id": entry["id"],
                 "quantity": entry["quantity"], "observation": entry, "cancel_sent": False}]
        legs += [{"stage": "exit", "side": o["side"], "id": o["id"],
                  "quantity": o["quantity"], "observation": o, "cancel_sent": False} for o in exits]
        session.store(legs=legs, entry=0, exit=len(legs)-1 if exits else None)

    def report(self, entry=None, exits=None, phase="completed", flat=True):
        session = self.session()
        if entry is not None:
            self.set_observations(session, entry, exits or [])
        session.store(phase=phase, flat_verified=flat)
        session.report()
        result = next(c.args[1] for c in session.log.save.call_args_list if c.args[0] == "summary.json")
        with (self.directory / "trades.csv").open(encoding="utf-8-sig", newline="") as stream:
            csv_row = next(csv.DictReader(stream))
        self.assertEqual(result["execution_status"], csv_row["execution_status"])
        self.assertEqual(result["price_verification_status"], csv_row["price_verification_status"])
        return result


class AverageParserTests(OfflineCase):
    def test_positive_numeric_and_padded_strings(self):
        for raw in (107, 107.85, Decimal("107.85"), " 107.85 ", "00000000000107.850000000", "+107.85", "1.0785e2"):
            with self.subTest(raw=raw):
                parsed = run.parse_average_price({AVERAGE: raw}, AVERAGE)
                self.assertEqual(parsed["status"], "positive")
                self.assertEqual(Decimal(parsed["value"]), Decimal(str(raw).strip()))

    def test_zero(self):
        for raw in (0, 0.0, "0", "00000000000000.000000000", "-0.0"):
            with self.subTest(raw=raw):
                self.assertEqual(run.parse_average_price({AVERAGE: raw}, AVERAGE),
                                 {"status": "zero", "value": None, "error": None})

    def test_missing(self):
        self.assertEqual(run.parse_average_price({}, AVERAGE)["status"], "missing")

    def test_null(self):
        self.assertEqual(run.parse_average_price({AVERAGE: None}, AVERAGE)["status"], "null")

    def test_objects_arrays_and_booleans(self):
        class PretendNumber:
            def __str__(self):
                return "107.85"
        for raw in ({}, {"price": 107.85}, [], [107.85], True, False, PretendNumber()):
            with self.subTest(kind=type(raw).__name__):
                p = run.parse_average_price({AVERAGE: raw}, AVERAGE)
                self.assertEqual((p["status"], p["error"], p["value"]), ("invalid", "invalid_type", None))

    def test_nan_infinity(self):
        for raw in (float("nan"), float("inf"), float("-inf"), "NaN", "Infinity", "-Infinity", Decimal("sNaN")):
            with self.subTest(raw=str(raw)):
                p = run.parse_average_price({AVERAGE: raw}, AVERAGE)
                self.assertEqual(p["status"], "invalid")
                self.assertEqual(p["error"], "non_finite")

    def test_negative_and_bad_format(self):
        for raw in (-1, "-107.85", "", " ", "1_07.85", "107,85", "price", "１０７.８５"):
            with self.subTest(raw=raw):
                p = run.parse_average_price({AVERAGE: raw}, AVERAGE)
                self.assertEqual(p["status"], "invalid")
                self.assertIsNotNone(p["error"])

    def test_order_status_and_raw_value_preserved(self):
        for raw, expected in (("0", "zero"), (None, "null"), (ABSENT, "missing"), ({}, "invalid")):
            with self.subTest(state=expected):
                broker = self.broker([order_row(raw)])
                order = broker.orders()[0]
                self.assertEqual(order["avg_exec_price_status"], expected)
                self.assertEqual(order["raw_avg_exec_price"], None if raw is ABSENT else raw)
                self.assertIsNone(order["avg_price"])
                if expected == "invalid":
                    self.assertEqual(order["avg_exec_price_error"], "invalid_type")
                    self.assertEqual(broker.log.emit.call_args.args[0], "price_validation_error")

    def test_single_fill_does_not_promote_reference_to_vwap(self):
        order = self.parsed_order(0, filled=1, quantity=1)
        self.assertEqual(order["price_source"], "single_execution")
        self.assertEqual(order["execution_price"], "107.85")
        self.assertIsNone(order["avg_price"])
        self.assertIsNone(run.verified_order_average(order))

    def test_unfilled_has_no_fill_or_average(self):
        order = self.parsed_order("107.85", filled=0, remaining=10)
        self.assertIsNone(order["avg_price"])
        self.assertIsNone(order["fill_price"])
        self.assertFalse(self.session().settled(order))

    def test_partial_is_not_settled(self):
        order = self.parsed_order(0, filled=4, remaining=6)
        self.assertEqual((order["filled"], order["remaining"]), (4, 6))
        self.assertFalse(self.session().settled(order))

    def test_ten_filled_zero_average_is_settled(self):
        order = self.parsed_order(0)
        self.assertTrue(self.session().settled(order))
        self.assertEqual(order["price_source"], "reported_execution")
        self.assertIsNone(order["avg_price"])


class PositionAndBrokerTests(OfflineCase):
    def test_position_quantity_survives_unavailable_average(self):
        for value, status in ((0, "zero"), (ABSENT, "missing"), (None, "null"), ({}, "invalid")):
            with self.subTest(status=status):
                broker = self.broker([position_row(value)])
                p = broker.positions()[0]
                self.assertEqual((p["symbol"], p["side"], p["quantity"], p["closable"]), (SYMBOL, "BUY", 10, 10))
                self.assertIsNone(p["avg_price"])
                self.assertEqual(p["avg_price_status"], status)
                if status == "invalid":
                    self.assertEqual(broker.log.emit.call_args.args[0], "price_validation_error")

    def test_position_positive_average(self):
        self.assertEqual(self.broker([position_row()]).positions()[0]["avg_price"], "107.85")

    def test_invalid_closable_quantity_rejected(self):
        for qty in (None, -1, 11, "1.5", True, {}, "NaN"):
            with self.subTest(qty=qty), self.assertRaises(run.SchemaError):
                self.broker([position_row(0, occurs1_cls_psb_qty=qty)]).positions()

    def test_invalid_quantity_side_symbol_rejected(self):
        for change in ({"occurs1_opint_qty": "bad"}, {"occurs1_opint_qty": True},
                       {"occurs1_trd_div": "3"}, {"occurs1_trd_div": True}, {"occurs1_sym": None}):
            with self.subTest(change=change), self.assertRaises(run.SchemaError):
                self.broker([position_row(0, **change)]).positions()

    def test_business_failure_blocks_orders_and_positions(self):
        for method in ("orders", "positions"):
            with self.subTest(method=method):
                transport = Mock(return_value=(200, {"msg_cd": "FAILED", "nrec": "0", "nxt_key": ""}))
                broker = run.DemoBroker(Mock(secrets=()), transport=transport, settings={})
                broker.ensure_token = Mock()
                with self.assertRaises(run.BrokerError):
                    getattr(broker, method)()
                self.assertEqual(transport.call_count, 1)
                self.assertEqual(broker.orders_sent, 0)

    def test_transport_failure_is_not_empty_position(self):
        broker = run.DemoBroker(Mock(secrets=()), transport=Mock(side_effect=OSError), settings={})
        broker.ensure_token = Mock()
        with self.assertRaises(run.BrokerError):
            broker.positions()
        self.assertEqual(broker.orders_sent, 0)

    def test_malformed_page_not_treated_as_flat(self):
        for body in ({"nrec": "1", "nxt_key": "", "Occurs1": []}, {"nrec": "0"}):
            broker = run.DemoBroker(Mock(secrets=()), settings={})
            broker.request = Mock(return_value=body)
            with self.assertRaises(run.SchemaError):
                broker.positions()

    def test_order_quantity_inconsistency_rejected(self):
        for row in (order_row(filled=11), order_row(filled=4, remaining=5), order_row(filled=10, remaining=1)):
            with self.subTest(filled=row["occurs1_exec_qty"]), self.assertRaises(run.SchemaError):
                self.broker([row]).orders()


class ReportTests(OfflineCase):
    def test_completed_but_price_unverified_and_gross_blocked(self):
        entry = self.parsed_order(0)
        exit_order = self.parsed_order(0, side="2", order_id="2")
        exit_order.update(execution_price="107.81", fill_price="107.81")
        result = self.report(entry, [exit_order])
        self.assertEqual((result["status"], result["execution_status"], result["price_verification_status"]), ("completed", "completed", "unverified"))
        self.assertIsNone(result["gross_pnl_krw"])
        self.assertIsNone(result["entry_vwap"])
        self.assertEqual(Decimal(result["reference_pnl_krw"]), Decimal("-400000"))

    def test_positive_unused_average_cannot_confirm_pnl(self):
        result = self.report(self.parsed_order(), [self.parsed_order("107.81", side="2", order_id="2")])
        self.assertEqual(result["price_verification_status"], "unverified")
        self.assertIsNone(result["gross_pnl_krw"])
        self.assertIsNone(result["net_pnl_krw"])

    def test_quantity_weighted_multiple_exit_average(self):
        exits = [self.parsed_order("107.80", side="2", order_id="2", quantity=10, filled=4, cancelled=6),
                 self.parsed_order("107.90", side="2", order_id="3", quantity=6, filled=6)]
        for order, price in zip(exits, ("107.80", "107.90")):
            order.update(execution_price=price, fill_price=price)
        result = self.report(self.parsed_order(), exits)
        self.assertIsNone(result["exit_vwap"])
        self.assertIsNone(result["gross_pnl_krw"])
        self.assertEqual(Decimal(result["exit_price"]), Decimal("107.86"))
        self.assertEqual(Decimal(result["reference_pnl_krw"]), Decimal("100000"))

    def test_one_exit_missing_average_blocks_entire_confirmed_pnl(self):
        exits = [self.parsed_order("107.80", side="2", order_id="2", quantity=10, filled=4, cancelled=6),
                 self.parsed_order(ABSENT, side="2", order_id="3", quantity=6, filled=6)]
        result = self.report(self.parsed_order(), exits)
        self.assertIsNone(result["gross_pnl_krw"])
        self.assertIsNone(result["exit_vwap"])

    def test_invalid_average_status_is_not_missing(self):
        result = self.report(self.parsed_order({}), [self.parsed_order("107.81", side="2", order_id="2")])
        self.assertEqual(result["price_verification_status"], "invalid")
        self.assertIsNone(result["gross_pnl_krw"])

    def test_partial_pending_not_completed_or_verified(self):
        result = self.report(self.parsed_order(), [self.parsed_order("107.81", side="2", order_id="2", filled=4, remaining=6)], phase="exit_pending", flat=False)
        self.assertEqual(result["execution_status"], "exit_pending")
        self.assertEqual(result["price_verification_status"], "unverified")
        self.assertIsNone(result["gross_pnl_krw"])

    def test_stale_completed_flag_does_not_confirm_unsettled_quantities(self):
        result = self.report(self.parsed_order(filled=4, remaining=6),
                             [self.parsed_order("107.81", side="2", order_id="2", quantity=4, filled=4)])
        self.assertEqual(result["execution_status"], "unverified")
        self.assertIsNone(result["gross_pnl_krw"])

    def test_missing_flat_verification_blocks_pnl(self):
        result = self.report(self.parsed_order(), [self.parsed_order("107.81", side="2", order_id="2")], flat=False)
        self.assertEqual(result["execution_status"], "unverified")
        self.assertIsNone(result["gross_pnl_krw"])

    def test_no_trade_price_not_applicable(self):
        result = self.report(phase="no_trade")
        self.assertEqual(result["price_verification_status"], "not_applicable")
        self.assertIsNone(result["gross_pnl_krw"])

    def test_legacy_single_execution_average_is_not_trusted(self):
        order = self.parsed_order(0, quantity=1, filled=1)
        order.pop("avg_exec_price_status")
        order.pop("avg_exec_price_error")
        order["avg_price"] = "107.85"  # historical fallback; raw average remains zero
        self.assertIsNone(run.verified_order_average(order))

    def test_legacy_reported_average_is_not_verified_by_its_name(self):
        order = {"avg_price": "107.85", "price_source": "reported_average"}
        self.assertIsNone(run.verified_order_average(order))
        self.assertIsNone(run.verified_order_average({"avg_price": "107.85"}))


class ExecutionSafetyTests(OfflineCase):
    def scheduled_lifecycle(self, partial=False):
        session = self.session()
        moment = [datetime(2026, 10, 27, 14, 59, tzinfo=run.KST)]
        session.now = lambda: moment[0]
        session.monotonic = lambda: moment[0].timestamp()
        def sleep(seconds):
            moment[0] += run.timedelta(seconds=seconds)
        def wait(target):
            moment[0] = target
            return target
        session.sleep = sleep;session.wait = wait
        ledger = []
        def send(symbol, side, quantity):
            for name in ("_pre_order_guard", "_final_order_guard"):
                callback = session.broker.__dict__.get(name)
                if callable(callback):
                    callback()
            filled = 4 if partial and not ledger else quantity
            row = self.parsed_order(0, side=run.SIDE[side], quantity=quantity,
                                    filled=filled, remaining=quantity-filled, order_id=str(len(ledger)+1))
            ledger.append(row)
            return {"id":row["id"], "sent_at":moment[0].isoformat(), "received_at":moment[0].isoformat()}
        def positions():
            net = sum(o["filled"]*(1 if o["side"]=="BUY" else -1) for o in ledger)
            return self.broker([position_row(0, occurs1_opint_qty=str(net), occurs1_cls_psb_qty=str(net))]).positions() if net else []
        def cancel(order):
            original = next(o for o in ledger if o["id"]==order["id"])
            original.update(cancelled=original["remaining"], remaining=0)
            return {"id":"0000000099", "original_id":original["id"]}
        session.broker.send_order.side_effect = send
        session.broker.cancel_order.side_effect = cancel
        session.broker.orders.side_effect = lambda: [dict(o) for o in ledger]
        session.broker.positions.side_effect = positions
        session.broker.orderable.return_value = 10
        session.broker.request.return_value = {"sym_exch":SYMBOL,"lst_trd_dt":"20261215", "mltplr":"1000000", "last_pric":"107.85"}
        session.run({"direction":"BUY"})
        self.assertEqual(session.state["phase"], "completed")
        self.assertTrue(session.state["flat_verified"])
        session.report()
        result = next(c.args[1] for c in session.log.save.call_args_list if c.args[0]=="summary.json")
        self.assertEqual(result["price_verification_status"], "unverified")
        self.assertIsNone(result["gross_pnl_krw"])
        return session

    def test_full_scheduled_flow_zero_averages(self):
        session = self.scheduled_lifecycle()
        self.assertEqual([c.args for c in session.broker.send_order.call_args_list], [(SYMBOL,"BUY",10),(SYMBOL,"SELL",10)])
        session.broker.cancel_order.assert_not_called()

    def test_partial_entry_cancel_verified_before_closing_actual_quantity(self):
        session = self.scheduled_lifecycle(partial=True)
        self.assertEqual([c.args for c in session.broker.send_order.call_args_list], [(SYMBOL,"BUY",10),(SYMBOL,"SELL",4)])
        self.assertEqual(session.broker.cancel_order.call_count, 1)

    def test_runtime_guard_blocks_concurrent_process(self):
        with run.RuntimeGuard(self.directory / "runtime"):
            with self.assertRaises(run.RehearsalError):
                with run.RuntimeGuard(self.directory / "runtime"):
                    self.fail("Duplicate lock acquired")

    def test_missing_authentication_stops_before_transport(self):
        transport = Mock()
        broker = run.DemoBroker(Mock(secrets=()), settings={}, transport=transport)
        with self.assertRaises(run.BrokerError):broker.send_order(SYMBOL,"SELL",1)
        transport.assert_not_called()
        self.assertEqual(broker.orders_sent, 0)

    def test_zero_position_average_does_not_block_existing_close(self):
        session = self.session();entry = self.parsed_order(0)
        self.set_observations(session, entry)
        position = self.broker([position_row(0)]).positions()[0]
        exit_order = self.parsed_order(0, side="2", order_id="2")
        session.broker.send_order.return_value = {"id": exit_order["id"], "sent_at": session.now().isoformat(), "received_at": session.now().isoformat()}
        session.broker.orders.side_effect = [[entry], [entry, exit_order], [entry, exit_order]]
        session.broker.positions.side_effect = [[position], [], []]
        session.close(([entry], [position]))
        session.broker.send_order.assert_called_once_with(SYMBOL, "SELL", 10)
        session.broker.cancel_order.assert_not_called()
        self.assertEqual(session.state["phase"], "completed")
        self.assertTrue(session.state["flat_verified"])

    def test_invalid_holding_never_sends_close(self):
        for changes in ({"closable": 9}, {"quantity": 9, "closable": 9}, {"side": "SELL"}, {"symbol": "A670000"}):
            with self.subTest(changes=changes):
                session = self.session();entry = self.parsed_order(0)
                self.set_observations(session, entry)
                p = self.broker([position_row(0)]).positions()[0];p.update(changes)
                session.broker.orders.return_value = [entry]
                session.broker.positions.return_value = [p]
                with self.assertRaises(run.RehearsalError):session.close(([entry], [p]))
                session.broker.send_order.assert_not_called()

    def test_unknown_order_blocks_close(self):
        session = self.session();entry = self.parsed_order(0);self.set_observations(session, entry)
        p = self.broker([position_row(0)]).positions()[0]
        foreign = self.parsed_order(0, order_id="3")
        session.broker.orders.return_value = [entry, foreign]
        session.broker.positions.return_value = [p]
        with self.assertRaises(run.RehearsalError):session.close(([entry, foreign], [p]))
        session.broker.send_order.assert_not_called()

    def test_partial_unsettled_exit_never_adds_order(self):
        session = self.session();entry = self.parsed_order(0)
        partial = self.parsed_order(0, side="2", order_id="2", filled=4, remaining=6)
        self.set_observations(session, entry, [partial])
        session.poll = Mock(return_value=None);session.cancel_pending = Mock(return_value=None)
        with self.assertRaises(run.RehearsalError):session.close()
        session.broker.send_order.assert_not_called()

    def test_query_failure_never_sends_order(self):
        session = self.session();self.set_observations(session, self.parsed_order(0))
        session.broker.orders.side_effect = run.BrokerError("synthetic query failure")
        with self.assertRaises(run.BrokerError):session.close()
        session.broker.send_order.assert_not_called()

    def test_unknown_entry_response_not_resent(self):
        session = self.session();session.now = lambda: session.plan.entry
        session.broker.send_order.side_effect = run.UnknownOrderOutcome("synthetic uncertain result")
        session.broker.last_request = {"sent_at": session.now().isoformat()}
        leg = session.send("entry", "BUY", [], quantity=10)
        self.assertEqual(leg["response_error"], "UnknownOrderOutcome")
        session.poll = Mock(return_value=None);session.cancel_pending = Mock(return_value=None)
        with contextlib.redirect_stdout(io.StringIO()):session.abort()
        self.assertEqual(session.broker.send_order.call_count, 1)
        self.assertEqual(session.state["phase"], "attention")

    def test_daily_duplicate_entry_guard(self):
        session = self.session();session.day_record = self.directory / "day.json"
        session.reserve_day()
        with self.assertRaises(run.RehearsalError):session.reserve_day()
        session.broker.send_order.assert_not_called()

    def test_duplicate_order_ids_rejected(self):
        session = self.session();o = self.parsed_order()
        session.broker.orders.return_value = [o, o];session.broker.positions.return_value = []
        with self.assertRaises(run.SchemaError):session.snapshot()

    def test_finish_requires_no_pending_orders_or_positions(self):
        for orders, positions in (([self.parsed_order(0, filled=4, remaining=6)], []),
                                  ([], self.broker([position_row(0)]).positions())):
            with self.subTest(position=bool(positions)):
                session = self.session();session.broker.orders.return_value = orders;session.broker.positions.return_value = positions
                with self.assertRaises(run.RehearsalError):session.finish("completed")
                self.assertFalse(session.state["flat_verified"])

    def test_cumulative_fill_not_double_counted(self):
        session = self.session();partial = self.parsed_order(0, filled=4, remaining=6)
        self.set_observations(session, partial);leg = session.state["legs"][0]
        session.resolve(leg, [self.parsed_order(0)])
        self.assertEqual(session.expected_position(), 10)
        with self.assertRaises(run.SchemaError):session.resolve(leg, [partial])

    def test_preview_and_schedule_unchanged(self):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            # Preview invariants must not depend on the weekday the tests run.
            self.assertEqual(run.main(["--date", "20261030"]), 0)
        self.assertIn("14:59", output.getvalue())
        self.assertIn("15:00", output.getvalue())
        self.assertIn("15:30", output.getvalue())

    def test_recorder_masks_nested_invalid_average_payload(self):
        with contextlib.redirect_stdout(io.StringIO()):
            log = run.Recorder("DEMO", self.session().plan, SYMBOL, root=self.directory)
            log.secrets = ("REDACTION_SENTINEL",)
            log.emit("price_validation_error", raw_avg_exec_price={"authorization": "REDACTION_SENTINEL"})
        self.assertNotIn("REDACTION_SENTINEL", log.events.read_text(encoding="utf-8"))


class StoredResponseReplayTests(OfflineCase):
    def test_saved_recovered_order_rows_replay(self):
        path = next((WEEK / "results").glob("strategy_*/recovered_order_details_*.json"))
        payload = json.loads(path.read_text(encoding="utf-8"))
        # Project only parser fields; do not copy credentials, account or real order IDs into fixtures.
        allowed = set(order_row())
        rows = [{k:v for k,v in row.items() if k in allowed} for row in payload["rows"]]
        for i,row in enumerate(rows):row["occurs1_ord_no"] = str(i+1);row["occurs1_org_ord_no"] = "0"
        parsed = self.broker(rows).orders()
        self.assertEqual(len(parsed), 2)
        self.assertEqual({Decimal(o["execution_price"]) for o in parsed}, {Decimal("107.85"), Decimal("107.81")})
        self.assertTrue(all(o["filled"]==10 and o["avg_exec_price_status"]=="zero" and o["avg_price"] is None for o in parsed))
        entry = next(o for o in parsed if o["side"]=="BUY")
        exit_order = next(o for o in parsed if o["side"]=="SELL")
        result = self.report(entry, [exit_order])
        self.assertEqual(result["execution_status"], "completed")
        self.assertEqual(result["price_verification_status"], "unverified")
        self.assertIsNone(result["gross_pnl_krw"])
        self.assertEqual(Decimal(result["reference_pnl_krw"]), Decimal("-400000"))

    def test_all_saved_diagnostic_filters_replay(self):
        path = next((WEEK / "results").glob("strategy_*/fill_price_diagnostic_*.json"))
        payload = json.loads(path.read_text(encoding="utf-8"));total = 0
        for query in payload["queries"]:
            for i,record in enumerate(query["rows"]):
                row = {k:v for k,v in record["fields"].items() if k in set(order_row())}
                row.update(occurs1_ord_no=str(i+1), occurs1_org_ord_no="0")
                order = self.broker([row]).orders()[0]
                self.assertEqual(order["avg_exec_price_status"], "zero")
                self.assertEqual(order["filled"], 10);total += 1
        self.assertEqual(len(payload["queries"]), 6)
        self.assertEqual([len(q["rows"]) for q in payload["queries"]], [2, 2, 2, 2, 1, 1])
        self.assertEqual(total, 10)

    def test_saved_position_observation_remains_quantity_evidence_only(self):
        path = next((WEEK / "results").glob("strategy_*/events.jsonl"))
        events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        positions = [p for e in events for p in e.get("positions", []) if p["quantity"]]
        self.assertTrue(positions)
        self.assertTrue(all(p["quantity"]==10 and Decimal(p["avg_price"])>0 for p in positions))
        # These are normalized observations, not a retained raw open-interest response.
        session = self.session();self.set_observations(session, self.parsed_order(0))
        self.assertEqual(session.check_holding(([self.parsed_order(0)], [positions[0]])), 10)


if __name__ == "__main__":
    unittest.main()
