"""네트워크 없이 국내 모의 주문 경계·계좌 응답 파싱을 검사한다."""
from copy import deepcopy
from datetime import datetime, timedelta
import json
from pathlib import Path
import socket
import ssl
import sys
import unittest
from urllib.error import URLError
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from opportunity.demo_broker import (DemoPairBroker, BrokerError, BrokerNotSent,
                                      BrokerRejected, UnknownOrderOutcome, PATHS)
from opportunity.models import KST
from opportunity.diagnostics import DiagnosticFailure

NOW = datetime(2026, 11, 9, 14, 0, tzinfo=KST)


class Provider:
    environ = {"NH_ENV": "DEMO"}

    def __init__(self):
        self.calls = 0

    def get_access_token(self):
        self.calls += 1
        return "FAKE_TEST_TOKEN_NEVER_REAL"


def page(rows, cursor=""):
    return {"nrec": str(len(rows)), "Occurs1": rows, "nxt_key": cursor}


def position(**changes):
    row = {"occurs1_sym": "A116B000", "occurs1_trd_div": "1", "occurs1_opint_qty": "2.000",
           "occurs1_cls_psb_qty": "2.000", "occurs1_avg_pric": "189000"}
    return {**row, **changes}


def order(**changes):
    row = {"occurs1_ord_no": "123", "occurs1_org_ord_no": "0000000123",
           "occurs1_sym": "A116B000", "occurs1_trd_div": "1", "occurs1_ord_qty": "2",
           "occurs1_exec_qty": "2", "occurs1_rem_ord_qty": "0", "occurs1_cxl_qty": "0",
           "occurs1_ord_sts": "6", "occurs1_ord_div_cd": "1", "occurs1_trd_dt": "20261109",
           "occurs1_avg_exec_pric": "0", "occurs1_exec_pric": "189000",
           "occurs1_exch_rcv_tm": "140001", "occurs1_exch_exec_tm": "140002"}
    return {**row, **changes}


class Transport:
    def __init__(self, responses=None):
        self.responses = responses or {}
        self.calls = []

    def __call__(self, path, payload, authorization):
        name = path.rsplit("/", 1)[-1]
        self.calls.append((name, deepcopy(payload)))
        result = self.responses.get(name)
        if isinstance(result, list):
            result = result.pop(0)
        if isinstance(result, BaseException):
            raise result
        if result is None:
            result = {"open-interest": page([]), "order-history": page([]),
                      "orderable-quantity": {"ord_psb_qty": "17.0"},
                      "deposit": {"fee": "230", "ord_psb_tot_amt": "10000000"},
                      "order": {"ord_no": "124"}, "cancel": {"ord_no": "125"}}[name]
        return result if isinstance(result, tuple) else (200, deepcopy(result))


class BrokerTests(unittest.TestCase):
    def make(self, responses=None, **kwargs):
        self.events, self.transport, self.provider = [], Transport(responses), Provider()
        client = DemoPairBroker(session_provider=self.provider, transport=self.transport,
                               clock=kwargs.pop("clock", lambda: NOW), min_request_interval=0,
                               emit=self.events.append, **kwargs)
        return client

    def test_default_is_readonly_without_auth_or_transmission(self):
        broker = self.make()
        with self.assertRaises(BrokerNotSent):
            broker.send_order("A116B000", "BUY", 2)
        with self.assertRaises(BrokerNotSent):
            broker.cancel_order({"id": "123", "symbol": "A116B000", "side": "BUY", "remaining": 1})
        self.assertEqual(self.transport.calls, [])
        self.assertEqual(self.provider.calls, 0)

    def test_real_environment_rejected_before_auth(self):
        with self.assertRaises(ValueError):
            DemoPairBroker(credentials={"NH_ENV": "REAL"})
        provider = Provider()
        provider.environ = {"NH_ENV": "REAL"}
        with self.assertRaises(ValueError):
            DemoPairBroker(session_provider=provider)

    def test_supplied_credentials_do_not_read_week02_environment(self):
        with patch("pathlib.Path.read_bytes", side_effect=AssertionError("unexpected file read")):
            broker = DemoPairBroker(credentials={"NH_ENV": "DEMO", "NH_ACCESS_TOKEN": "FAKE"})
        self.assertEqual(broker.environment, "DEMO")

    def test_timeout_bounds(self):
        for timeout in (0, 11, True, float("nan"), float("inf")):
            with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                self.make(timeout=timeout)

    def test_market_order_ack_is_not_a_fill(self):
        broker = self.make(orders_enabled=True)
        ack = broker.send_order("A116B000", "BUY", 2)
        self.assertEqual(ack["id"], "0000000124")
        self.assertNotIn("filled", ack)
        self.assertEqual(broker.orders_sent, 1)
        self.assertEqual(self.transport.calls[0], ("order", {"sym": "A116B000", "trd_div": "1",
            "ord_tp_cd": "2", "ord_qty": "2", "ord_pric": "0", "exec_cnd_cd": "1"}))

    def test_unknown_order_no_retry_or_secret_in_error(self):
        broker = self.make({"order": TimeoutError("FAKE_TEST_TOKEN_NEVER_REAL")}, orders_enabled=True)
        with self.assertRaises(UnknownOrderOutcome) as caught:
            broker.send_order("A116B000", "BUY", 2)
        self.assertEqual(len(self.transport.calls), 1)
        self.assertEqual(caught.exception.outcome, "unknown")
        self.assertNotIn("FAKE_TEST_TOKEN", str(caught.exception) + json.dumps(self.events))

    def test_missing_order_identifier_is_unknown(self):
        broker = self.make({"order": {"errorCode": "0", "ord_no": "0"}}, orders_enabled=True)
        with self.assertRaises(UnknownOrderOutcome):
            broker.send_order("A116B000", "BUY", 2)
        self.assertEqual(len(self.transport.calls), 1)

    def test_explicit_business_rejection_is_distinct(self):
        broker = self.make({"order": {"errorCode": "ETR999", "message": "FAKE_TEST_TOKEN_NEVER_REAL"}}, orders_enabled=True)
        with self.assertRaises(BrokerRejected) as caught:
            broker.send_order("A116B000", "BUY", 2)
        self.assertTrue(caught.exception.rejected)
        response = next(event for event in self.events if event["status"] == "broker_response")
        self.assertFalse(response["request_succeeded"])
        self.assertEqual(response["http_status"], 200)
        self.assertEqual(response["codes"], {"errorCode": "ETR999"})
        self.assertNotIn("FAKE_TEST_TOKEN", str(caught.exception) + json.dumps(self.events))

    def test_http_failure_does_not_prove_order_rejection(self):
        broker = self.make({"order": (500, {"errorCode": "ETR999"})}, orders_enabled=True)
        with self.assertRaises(UnknownOrderOutcome):
            broker.send_order("A116B000", "BUY", 2)

    def test_preparation_failure_proves_order_not_sent(self):
        broker = self.make(orders_enabled=True)
        self.provider.get_access_token = lambda: (_ for _ in ()).throw(RuntimeError("SECRET"))
        with self.assertRaises(BrokerNotSent):
            broker.send_order("A116B000", "BUY", 2)
        self.assertEqual(self.transport.calls, [])

    def test_final_order_guard_sees_change_during_authentication(self):
        broker = self.make(orders_enabled=True)
        state = {"allowed": True}
        def authenticate():
            state["allowed"] = False
            return "FAKE_TEST_TOKEN_NEVER_REAL"
        self.provider.get_access_token = authenticate
        broker.before_order_send = lambda: state["allowed"]
        with self.assertRaisesRegex(BrokerNotSent, "final_order_guard_blocked"):
            broker.send_order("A116B000", "BUY", 2)
        self.assertEqual(self.transport.calls, [])
        self.assertEqual(broker.orders_sent, 0)
        self.assertEqual(broker.requests_attempted, 0)

    def test_final_order_guard_sees_change_during_rate_wait(self):
        broker = self.make(orders_enabled=True)
        state = {"allowed": True, "waited": False}
        def wait(_):
            state.update(allowed=False, waited=True)
        broker.min_request_interval = 0.25
        broker._last_request_started = 0
        broker.monotonic = lambda: 0
        broker.sleep = wait
        broker.before_order_send = lambda: state["allowed"]
        with self.assertRaisesRegex(BrokerNotSent, "final_order_guard_blocked"):
            broker.send_order("A116B000", "BUY", 2)
        self.assertTrue(state["waited"])
        self.assertEqual(self.transport.calls, [])
        self.assertEqual(broker.orders_sent, 0)

    def test_final_guard_error_is_safe_not_sent_and_lock_is_released(self):
        broker = self.make(orders_enabled=True)
        def reject():
            raise RuntimeError("SECRET_FROM_GUARD")
        broker.before_order_send = reject
        with self.assertRaisesRegex(BrokerNotSent, "final_order_guard_blocked") as caught:
            broker.send_order("A116B000", "BUY", 2)
        self.assertNotIn("SECRET_FROM_GUARD", str(caught.exception))
        self.assertEqual(self.transport.calls, [])
        broker.before_order_send = None
        close = broker.send_order("A116B000", "SELL", 2)
        self.assertEqual(close["id"], "0000000124")
        self.assertEqual(broker.orders_sent, 1)

    def test_cancel_does_not_apply_entry_order_guard(self):
        broker = self.make(orders_enabled=True)
        broker.before_order_send = lambda: False
        result = broker.cancel_order({"id": "123", "symbol": "A116B000", "side": "BUY", "remaining": 1})
        self.assertEqual(result["original_id"], "0000000123")
        self.assertEqual(broker.cancels_sent, 1)

    def test_order_window_and_quantity_enforced(self):
        broker = self.make(orders_enabled=True, max_order_quantity=3)
        for qty in (0, 4, 1.5, True):
            with self.subTest(quantity=qty), self.assertRaises(BrokerNotSent):
                broker.send_order("A116B000", "BUY", qty)
        broker.now = lambda: NOW.replace(hour=16)
        with self.assertRaises(BrokerNotSent):
            broker.send_order("A116B000", "BUY", 1)
        self.assertEqual(self.transport.calls, [])

    def test_read_only_preflight_checks_all_directions_and_no_orders(self):
        broker = self.make()
        report = broker.account_preflight([{"symbol": "A116B000", "price": 189000},
                                          {"symbol": "A056B000", "price": 790}])
        self.assertTrue(report["account_clear"])
        self.assertEqual(len(report["orderable"]), 4)
        self.assertEqual(report["orders_sent"], 0)
        self.assertEqual(report["deposit"]["fee"], "230")
        self.assertFalse(any(name in {"order", "cancel"} for name, _ in self.transport.calls))
        self.assertNotIn("FAKE_TEST_TOKEN", json.dumps(report) + json.dumps(self.events))

    def test_existing_account_exposure_blocks_clear_flag(self):
        broker = self.make({"open-interest": page([position()]), "order-history": page([
            order(occurs1_exec_qty="0", occurs1_rem_ord_qty="2", occurs1_ord_sts="1")])})
        report = broker.account_preflight([{"symbol": "A116B000", "price": 189000},
                                          {"symbol": "A056B000", "price": 790}])
        self.assertFalse(report["account_clear"])
        self.assertEqual(report["open_position_count"], 1)
        self.assertEqual(report["pending_order_count"], 1)

    def test_response_schema_is_not_empty_account(self):
        for response in ({"nrec": "1", "Occurs1": [], "nxt_key": ""},
                         {"nrec": "0"}, page([position(occurs1_trd_div="9")]),
                         page([position(occurs1_opint_qty="1.5")])):
            with self.subTest(response=response):
                broker = self.make({"open-interest": response})
                with self.assertRaises(BrokerError):
                    broker.positions()

    def test_positions_read_all_pages_and_reject_cycles(self):
        broker = self.make({"open-interest": [page([position()], "NEXT"), page([])]})
        self.assertEqual(broker.positions()[0]["quantity"], 2)
        self.assertEqual(self.transport.calls[1][1]["nxt_key"], "NEXT")
        broker = self.make({"open-interest": page([], "NEXT")})
        with self.assertRaises(BrokerError):
            broker.positions()
        self.assertEqual(len(self.transport.calls), 2)

    def test_unused_average_is_not_converted_to_verified_pnl_price(self):
        broker = self.make({"order-history": page([order()])})
        row = broker.orders()[0]
        self.assertIsNone(row["avg_price"])
        self.assertEqual(row["fill_price"], "189000")
        self.assertEqual(row["price_source"], "reported_execution")
        self.assertEqual(row["date"], "20261109")
        self.assertNotIn("raw_avg_exec_price", row)
        self.assertNotIn("raw_execution_price", row)

    def test_invalid_fill_quantities_fail_closed(self):
        broker = self.make({"order-history": page([order(occurs1_exec_qty="3")])})
        with self.assertRaises(BrokerError):
            broker.orders()

    def test_cancel_sends_only_confirmed_remainder(self):
        broker = self.make(orders_enabled=True)
        ack = broker.cancel_order({"id": "123", "symbol": "A116B000", "side": "BUY", "remaining": 1})
        self.assertEqual(ack["original_id"], "0000000123")
        self.assertEqual(self.transport.calls[0][1]["ord_qty"], "1")
        self.assertEqual(broker.cancels_sent, 1)

    def test_read_failure_is_not_retried_in_adapter(self):
        broker = self.make({"open-interest": TimeoutError("SECRET")})
        with self.assertRaises(BrokerError):
            broker.positions()
        self.assertEqual(len(self.transport.calls), 1)

    def test_auth_rejection_event_contains_safe_http_details_without_response_text(self):
        broker = self.make({"open-interest": (401, {
            "errorCode": "EGW023", "errorMessage": "Invalid token FAKE_TEST_TOKEN_NEVER_REAL",
            "access_token": "PRIVATE_RESPONSE_TOKEN", "account_no": "123456789012"})})
        with self.assertRaises(BrokerError):
            broker.positions()
        response = next(event for event in self.events if event["status"] == "broker_response")
        self.assertEqual(response["api"], "open-interest")
        self.assertEqual(response["http_status"], 401)
        self.assertEqual(response["codes"], {"errorCode": "EGW023"})
        self.assertEqual(response["error_message_kind"], "invalid_token")
        self.assertFalse(response["request_succeeded"])
        self.assertEqual(response["orders_sent"], 0)
        self.assertEqual(len(self.transport.calls), 1)
        serialized = json.dumps(self.events)
        for secret in ("FAKE_TEST_TOKEN_NEVER_REAL", "PRIVATE_RESPONSE_TOKEN", "123456789012"):
            self.assertNotIn(secret, serialized)

    def test_timeout_event_preserves_order_uncertainty_and_never_retries(self):
        for name, expected in (("open-interest", BrokerError), ("order", UnknownOrderOutcome)):
            with self.subTest(api=name):
                broker = self.make({name: TimeoutError("PRIVATE_TIMEOUT_BODY")}, orders_enabled=True)
                with self.assertRaises(expected):
                    if name == "order":
                        broker.send_order("A116B000", "BUY", 1)
                    else:
                        broker.positions()
                event = next(row for row in self.events if row["status"] == "broker_request_failed")
                self.assertEqual(event["api"], name)
                self.assertEqual(event["reason"], "response_unconfirmed")
                self.assertEqual(event["transport_reason"], "timeout")
                self.assertTrue(event["request_attempted"])
                self.assertEqual(event["orders_sent"], int(name == "order"))
                self.assertEqual(len(self.transport.calls), 1)
                self.assertNotIn("PRIVATE_TIMEOUT_BODY", json.dumps(self.events))

    def test_preparation_auth_failure_event_does_not_imply_order_was_sent(self):
        broker = self.make(orders_enabled=True)
        def reject_auth():
            raise DiagnosticFailure("http_error", http_status=403,
                                    codes={"errorCode": "EAU001", "message": "PRIVATE_AUTH_TEXT"})
        self.provider.get_access_token = reject_auth
        with self.assertRaises(BrokerNotSent):
            broker.send_order("A116B000", "BUY", 1)
        event = self.events[-1]
        self.assertEqual(event["status"], "broker_request_failed")
        self.assertEqual(event["reason"], "request_preparation_failed")
        self.assertEqual(event["http_status"], 403)
        self.assertEqual(event["codes"], {"errorCode": "EAU001"})
        self.assertFalse(event["request_attempted"])
        self.assertEqual(event["orders_sent"], 0)
        self.assertEqual(broker.requests_attempted, 0)
        self.assertEqual(self.transport.calls, [])
        self.assertNotIn("PRIVATE_AUTH_TEXT", json.dumps(self.events))

    def test_emit_failure_cannot_change_success_rejection_or_unknown_order_result(self):
        cases = (({"ord_no": "124"}, None),
                 ({"errorCode": "ETR999"}, BrokerRejected),
                 (TimeoutError("PRIVATE_TIMEOUT_TEXT"), UnknownOrderOutcome))
        for response, expected in cases:
            with self.subTest(outcome=expected):
                broker = self.make({"order": response}, orders_enabled=True)
                def broken_sink(event):
                    raise RuntimeError("PRIVATE_OUTPUT_ERROR")
                broker.emit = broken_sink
                broker.connect()
                if expected is None:
                    self.assertEqual(broker.send_order("A116B000", "BUY", 1)["id"], "0000000124")
                else:
                    with self.assertRaises(expected) as caught:
                        broker.send_order("A116B000", "BUY", 1)
                    self.assertNotIn("PRIVATE_OUTPUT_ERROR", str(caught.exception))
                self.assertEqual(len(self.transport.calls), 1)
                self.assertEqual(broker.requests_attempted, 1)
                self.assertEqual(broker.orders_sent, 1)

    def test_connect_failure_event_is_safe_and_does_not_attempt_account_request(self):
        broker = self.make()
        def failed_auth():
            raise DiagnosticFailure("http_error", http_status=401, codes={"errorCode": "EAU001"})
        self.provider.get_access_token = failed_auth
        with self.assertRaises(BrokerError):
            broker.connect()
        event = self.events[-1]
        self.assertEqual(event["status"], "broker_request_failed")
        self.assertEqual(event["api"], "access_token")
        self.assertEqual(event["reason"], "authentication_failed")
        self.assertEqual(event["http_status"], 401)
        self.assertFalse(event["request_attempted"])
        self.assertEqual(event["orders_sent"], 0)
        self.assertEqual(self.transport.calls, [])

    def test_price_parser_events_follow_rebound_sink_and_ignore_sink_errors(self):
        broker = self.make()
        rebound = []
        broker.emit = rebound.append
        broker.log.emit("price_validation_error", api="price", value="PRIVATE_PRICE_TEXT")
        self.assertEqual(rebound, [{"status": "broker_price_unverified", "api": "price"}])
        self.assertEqual(self.events, [])
        def broken_sink(event):
            raise RuntimeError("PRIVATE_OUTPUT_ERROR")
        broker.emit = broken_sink
        broker.log.emit("price_validation_error", api="price")

    def test_unknown_endpoint_rejected(self):
        broker = self.make()
        with self.assertRaises(BrokerNotSent):
            broker.request("overseas/order", {})
        self.assertEqual(self.provider.calls, 0)

    def test_deposit_only_allows_numeric_selected_fields(self):
        broker = self.make({"deposit": {"fee": "12.50", "acct_no": "SECRET_ACCOUNT"}})
        result = broker.deposit()
        self.assertEqual(result["fee"], "12.50")
        self.assertNotIn("SECRET_ACCOUNT", json.dumps(result))
        broker = self.make({"deposit": {"fee": "NaN"}})
        with self.assertRaises(BrokerError):
            broker.deposit()

    def test_preflight_fetches_price_when_not_supplied(self):
        broker = self.make({"price": [{"sym_exch": "A116B000", "last_pric": "189000"},
                                      {"sym_exch": "A056B000", "last_pric": "790"}]})
        report = broker.account_preflight([{"symbol": "A116B000"}, {"symbol": "A056B000"}])
        self.assertEqual(report["orderable"][0]["price"], 189000)
        self.assertEqual(report["orderable"][2]["price"], 790)
        self.assertEqual(report["orderable"][0]["price_source"], "REST_snapshot")
        self.assertFalse(report["orderable"][0]["price_freshness_verified"])

    def test_current_price_rejects_wrong_symbol_or_invalid_price(self):
        for body in ({"sym_exch": "OTHER", "last_pric": "189000"},
                     {"sym_exch": "A116B000", "last_pric": "0"},
                     {"sym_exch": "A116B000", "last_pric": "NaN"},
                     {"sym_exch": "A116B000", "last_pric": "1e1000"}):
            with self.subTest(body=body):
                broker = self.make({"price": body})
                with self.assertRaises(BrokerError):
                    broker.current_price("A116B000")

    def test_failure_report_retains_http_code_and_failed_stage_without_body(self):
        broker = self.make({"open-interest": (403, {"errorCode": "EAU001", "message": "FAKE_TEST_TOKEN_NEVER_REAL",
                                                   "account_no": "123456789012", "access_token": "PRIVATE_RESPONSE_TOKEN"})})
        with self.assertRaises(BrokerError) as caught:
            broker.account_preflight([{"symbol": "A116B000"}, {"symbol": "A056B000"}])
        report = broker.failure_report(caught.exception)
        self.assertTrue(report["token_obtained"])
        self.assertFalse(report["authentication_succeeded"])
        self.assertFalse(report["account_queries_succeeded"])
        self.assertEqual(report["failed_stage"], "open-interest")
        self.assertEqual(report["reason"], "account_response_failed")
        self.assertEqual(report["last_request"]["api"], "open-interest")
        self.assertEqual(report["last_request"]["http_status"], 403)
        self.assertEqual(report["last_request"]["codes"], {"errorCode": "EAU001"})
        self.assertEqual(report["requests_attempted"], 1)
        self.assertEqual(report["orders_sent"], 0)
        self.assertEqual([(item["stage"], item["status"]) for item in report["stages"]],
                         [("access_token", "ok"), ("open-interest", "failed")])
        serialized = json.dumps(report) + json.dumps(self.events)
        for secret in ("FAKE_TEST_TOKEN_NEVER_REAL", "PRIVATE_RESPONSE_TOKEN", "123456789012"):
            self.assertNotIn(secret, serialized)

    def test_failure_report_exposes_null_schema_without_treating_it_as_empty(self):
        broker = self.make({"open-interest": {"nrec": "0", "Occurs1": None, "nxt_key": ""}})
        with self.assertRaises(BrokerError) as caught:
            broker.account_preflight([{"symbol": "A116B000"}, {"symbol": "A056B000"}])
        report = broker.failure_report(caught.exception)
        self.assertEqual(report["reason"], "account_page_rows")
        self.assertEqual(report["failed_stage"], "open-interest")
        schema = report["last_request"]["response_schema"]
        self.assertEqual(schema["nrec"], "str")
        self.assertEqual(schema["Occurs1"], "null")
        self.assertEqual(schema["nxt_key"], "str")

    def test_missing_field_and_bad_count_schema_preserve_failure_reason(self):
        for body, reason, cursor_type in (({"nrec": "0"}, "account_page_schema", "missing"),
                                          ({"nrec": "0", "Occurs1": [], "nxt_key": None}, "account_page_schema", "null"),
                                          ({"nrec": "1", "Occurs1": [], "nxt_key": ""}, "account_page_rows", "str")):
            with self.subTest(body=body):
                broker = self.make({"open-interest": body})
                with self.assertRaises(BrokerError) as caught:
                    broker.account_preflight([{"symbol": "A116B000"}, {"symbol": "A056B000"}])
                report = broker.failure_report(caught.exception)
                self.assertEqual(report["reason"], reason)
                self.assertEqual(report["last_request"]["response_schema"]["nxt_key"], cursor_type)
                if isinstance(body.get("Occurs1"), list):
                    self.assertEqual(report["last_request"]["response_schema"]["Occurs1"], "list")
                    self.assertEqual(report["last_request"]["response_schema"]["rows_count"], 0)

    def test_arbitrary_exception_and_malicious_error_code_do_not_leak(self):
        broker = self.make({"open-interest": (400, {"errorCode": "PRIVATE_RESPONSE_TOKEN", "msg_cd": "123456789012",
                                                   "account_no": "123456789012", "message": "SENSITIVE_MESSAGE"})})
        with self.assertRaises(BrokerError) as caught:
            broker.account_preflight([{"symbol": "A116B000"}, {"symbol": "A056B000"}])
        reports = [broker.failure_report(caught.exception),
                   broker.failure_report(RuntimeError("ARBITRARY_PRIVATE_TOKEN 123456789012"))]
        output = json.dumps(reports)
        for value in ("PRIVATE_RESPONSE_TOKEN", "123456789012", "SENSITIVE_MESSAGE", "ARBITRARY_PRIVATE_TOKEN"):
            self.assertNotIn(value, output)

    def test_authentication_failure_is_distinct_from_account_failure(self):
        broker = self.make()
        self.provider.get_access_token = lambda: (_ for _ in ()).throw(RuntimeError("PRIVATE_AUTH_ERROR"))
        with self.assertRaises(BrokerError) as caught:
            broker.account_preflight([{"symbol": "A116B000"}, {"symbol": "A056B000"}])
        report = broker.failure_report(caught.exception)
        self.assertFalse(report["authentication_succeeded"])
        self.assertEqual(report["failed_stage"], "access_token")
        self.assertEqual(report["reason"], "authentication_failed")
        self.assertEqual(report["requests_attempted"], 0)
        self.assertNotIn("PRIVATE_AUTH_ERROR", json.dumps(report))

    def test_authentication_http_status_and_api_code_are_preserved(self):
        broker = self.make()
        def failed_auth():
            raise DiagnosticFailure("http_error", http_status=403, codes={"errorCode": "EAU001"})
        self.provider.get_access_token = failed_auth
        with self.assertRaises(BrokerError) as caught:
            broker.account_preflight([{"symbol": "A116B000"}, {"symbol": "A056B000"}])
        report = broker.failure_report(caught.exception)
        self.assertFalse(report["authentication_succeeded"])
        self.assertEqual(report["last_request"]["api"], "access_token")
        self.assertEqual(report["last_request"]["http_status"], 403)
        self.assertEqual(report["last_request"]["codes"], {"errorCode": "EAU001"})

    def test_network_failure_classification_does_not_expose_exception_text(self):
        cases = ((URLError(socket.gaierror(11001, "PRIVATE_DNS_TEXT")), "dns_error"),
                 (TimeoutError("PRIVATE_TIMEOUT_TEXT"), "timeout"),
                 (ssl.SSLError("PRIVATE_TLS_TEXT"), "tls_error"))
        for failure, reason in cases:
            with self.subTest(reason=reason):
                broker = self.make({"open-interest": failure})
                with self.assertRaises(BrokerError) as caught:
                    broker.account_preflight([{"symbol": "A116B000"}, {"symbol": "A056B000"}])
                report = broker.failure_report(caught.exception)
                self.assertEqual(report["last_request"]["transport_reason"], reason)
                self.assertEqual(report["failed_stage"], "open-interest")
                self.assertNotIn("PRIVATE_", json.dumps(report))

    def test_preflight_stages_include_successes_and_symbol_side_context(self):
        broker = self.make({"price": [{"sym_exch": "A116B000", "last_pric": "189000"},
                                      {"sym_exch": "A056B000", "last_pric": "790"}]})
        broker.account_preflight([{"symbol": "A116B000"}, {"symbol": "A056B000"}])
        stages = broker.preflight_stages
        self.assertEqual(len(stages), 10)
        self.assertTrue(all(stage["status"] == "ok" for stage in stages))
        self.assertEqual([stage["stage"] for stage in stages[:3]], ["access_token", "open-interest", "order-history"])
        quantities = [(stage["symbol"], stage["side"]) for stage in stages if stage["stage"] == "orderable-quantity"]
        self.assertEqual(quantities, [("A116B000", "BUY"), ("A116B000", "SELL"),
                                      ("A056B000", "BUY"), ("A056B000", "SELL")])

    def test_orderable_failure_identifies_the_affected_symbol_and_side(self):
        broker = self.make({"orderable-quantity": [{"ord_psb_qty": "17"}, (403, {"errorCode": "EAU001"})]})
        with self.assertRaises(BrokerError) as caught:
            broker.account_preflight([{"symbol": "A116B000", "price": 189000},
                                      {"symbol": "A056B000", "price": 790}])
        report = broker.failure_report(caught.exception)
        self.assertEqual(report["failed_stage"], "orderable-quantity")
        failed = report["stages"][-1]
        self.assertEqual(failed["symbol"], "A116B000")
        self.assertEqual(failed["side"], "SELL")
        self.assertEqual(failed["status"], "failed")


if __name__ == "__main__":
    unittest.main()
