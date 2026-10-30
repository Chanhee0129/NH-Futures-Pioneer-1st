"""10년 국채선물 다계약 실행의 오프라인 검증.

실제 인증정보나 네트워크를 사용하지 않는다. 주문 응답·부분체결·취소는
가짜 브로커로 재현하며, 실제 모의 서버의 다계약 응답 검증과 구분한다.
"""
from __future__ import annotations

import contextlib
import copy
import csv
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import demo_broker as broker
import test_api as api
import test_demo_validation as fixtures
import test_schedule as schedule


SYMBOL = "A676C000"


class MultiContractBroker:
    """주문별 누적체결과 남은 수량을 반환하는 메모리 브로커."""

    def __init__(self, clock, scenarios=None, orderable=20):
        self.clock = clock
        self.scenarios = list(scenarios or ["fill", "fill"])
        self.available_quantity = orderable
        self.rows = []
        self.sent = []
        self.cancelled = []
        self.cancel_additions = {}
        self.cancel_responses = {}
        self.fill_prices = {}
        self.last_request = {}
        self.orders_sent = 0
        self.external_positions = []
        self.settings = fixtures.SETTINGS
        self.authorization = "OFFLINE_FAKE_AUTHORIZATION"
        self.quote_requests = 0
        self.quote_payloads = []
        self.quote_failure = False

    def connect(self):
        return self

    def ensure_token(self, *args):
        pass

    def orders(self):
        return copy.deepcopy(self.rows)

    def positions(self):
        net = sum(row["filled"] * (1 if row["side"] == "BUY" else -1)
                  for row in self.rows)
        own = [] if not net else [{
            "symbol": SYMBOL, "side": "BUY" if net > 0 else "SELL",
            "quantity": abs(net), "closable": abs(net), "avg_price": "111.20",
        }]
        return copy.deepcopy(self.external_positions) + own

    def orderable(self, *args):
        return self.available_quantity

    def request(self, name, payload):
        if name == "price-bid":
            self.quote_requests += 1
            self.quote_payloads.append(copy.deepcopy(payload))
            if self.quote_failure:
                raise broker.BrokerError("오프라인 호가 조회 실패")
            return {"sym": SYMBOL, "qt_tm": self.clock.now().strftime("%H%M%S"),
                    "Occurs1": [{"occurs1_bid_best_pric": "111.20",
                                 "occurs1_ask_best_pric": "111.21",
                                 "occurs1_bid_qty": "30", "occurs1_ask_qty": "40"}]}
        if name != "price":
            raise AssertionError("준비하지 않은 오프라인 요청: " + name)
        return {
            "sym_exch": SYMBOL, "lst_trd_dt": "20261215",
            "mltplr": "1000000", "last_pric": "111.20",
        }

    def send_order(self, symbol, side, quantity=1):
        self.sent.append((symbol, side, quantity))
        self.orders_sent += 1
        now = self.clock.now()
        self.last_request = {"sent_at": now.isoformat()}
        scenario = self.scenarios.pop(0) if self.scenarios else "fill"
        scenario = {"mode": scenario} if isinstance(scenario, str) else dict(scenario)
        mode = scenario.get("mode", "fill")
        if mode == "reject":
            raise broker.OrderRejected("오프라인 주문 거절")
        if mode == "unknown_none":
            raise broker.UnknownOrderOutcome("오프라인 응답 유실, 내역 없음")
        filled = (quantity if mode in {"fill", "unknown_fill"}
                  else int(scenario.get("filled", 0)))
        if not 0 <= filled <= quantity:
            raise AssertionError("가짜 체결수량 범위 오류")
        price = scenario.get("price", "111.20" if len(self.sent) == 1 else "111.22")
        order_id = str(len(self.sent)).zfill(10)
        self.fill_prices[order_id] = price
        self.cancel_additions[order_id] = int(scenario.get("fill_during_cancel", 0))
        self.cancel_responses[order_id] = list(scenario.get("cancel_responses", []))
        row = {
            "id": order_id, "symbol": symbol, "side": side, "quantity": quantity,
            "filled": filled, "remaining": quantity - filled, "cancelled": 0,
            "status": "6" if filled else "1", "kind": "1",
            "date": now.strftime("%Y%m%d"), "avg_price": price if filled else None,
            "original_id": None, "exchange_execution_id": str(len(self.sent)),
            "source": "R", "exchange_received_time": now.strftime("%H:%M:%S"),
            "exchange_filled_time": now.strftime("%H:%M:%S") if filled else None,
        }
        self.rows.append(row)
        if mode == "unknown_fill":
            raise broker.UnknownOrderOutcome("오프라인 응답 유실, 체결내역 있음")
        return {
            "id": order_id, "sent_at": now.isoformat(), "received_at": now.isoformat(),
            "side": side, "quantity": quantity,
        }

    def cancel_order(self, order):
        self.cancelled.append((order["id"], order["remaining"]))
        row = next(item for item in self.rows if item["id"] == order["id"])
        outcomes = self.cancel_responses[row["id"]]
        outcome = outcomes.pop(0) if outcomes else "success"
        outcome = {"mode": outcome} if isinstance(outcome, str) else dict(outcome)
        extra = min(int(outcome.get("fill_before", 0)), row["remaining"])
        if extra:
            row["filled"] += extra
            row["remaining"] -= extra
            row["avg_price"] = self.fill_prices[row["id"]]
            row["status"] = "6"
        if outcome["mode"] == "reject":
            raise broker.OrderRejected("오프라인 명시적 취소 거절")
        if outcome["mode"] == "unknown":
            raise broker.UnknownOrderOutcome("오프라인 취소 응답 유실")
        additional = min(self.cancel_additions[row["id"]], row["remaining"])
        row["filled"] += additional
        row["cancelled"] += row["remaining"] - additional
        row["remaining"] = 0
        row["status"] = "6" if row["filled"] == row["quantity"] else "3"
        if row["filled"]:
            row["avg_price"] = self.fill_prices[row["id"]]
            row["exchange_filled_time"] = self.clock.now().strftime("%H:%M:%S")
        return {"id": "9999999999", "original_id": row["id"]}


class DelayedIntentGuard(fixtures.MemoryGuard):
    """첫 진입 의도 저장만 3초 걸리는 저장 장치."""

    def __init__(self, clock):
        super().__init__()
        self.clock = clock
        self.delayed = False

    def save(self, state):
        super().save(state)
        if state.get("phase") == "entry_pending" and not self.delayed:
            self.delayed = True
            self.clock.sleep(3)

class MultiContractSessionChecks(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(
            prefix="strategy_check_", dir=Path(__file__).resolve().parent)
        self.addCleanup(self.temporary.cleanup)
        self.plan = schedule.make_schedule("20261027", "09:50", "10:00", "10:30")

    def make(self, scenarios=None, *, quantity=10, available=20, clock=None,
             guard=None, service=None, resume=False, day_record=None, capture_quotes=False):
        clock = clock or fixtures.FakeClock()
        guard = guard or fixtures.MemoryGuard()
        service = service or MultiContractBroker(clock, scenarios, available)
        log = fixtures.ControllerLog(self.temporary.name)
        session = schedule.DemoSession(
            service, log, guard, self.plan, SYMBOL, quantity=quantity,
            allowed_prefixes=("A67",), now=clock.now, sleep=clock.sleep,
            wait=clock.wait, monotonic=clock.monotonic, resume=resume, day_record=day_record,
            capture_quotes=capture_quotes,
        )
        return session, service, clock, guard, log

    @staticmethod
    def signal(side="BUY"):
        return {
            "direction": side, "previous_close": "111.10", "cutoff_price": "111.20",
            "return": "0.00090009", "planned_quantity": 10 if side != "NO_TRADE" else 0,
        }

    def test_ten_contract_roundtrip_and_quantity_weighted_pnl(self):
        session, service, _, _, log = self.make()
        session.run(self.signal())
        session.report()
        self.assertEqual(service.sent, [(SYMBOL, "BUY", 10), (SYMBOL, "SELL", 10)])
        result = log.saved["summary.json"]
        self.assertEqual(result["status"], "completed")
        self.assertTrue(result["flat_verified"])
        self.assertEqual((result["entry_quantity"], result["exit_quantity"]), (10, 10))
        self.assertEqual(Decimal(result["gross_pnl_krw"]), Decimal("200000"))
        self.assertEqual(Decimal(result["gross_pnl_ticks"]), Decimal("2"))
        self.assertEqual(Decimal(result["gross_pnl_contract_ticks"]), Decimal("20"))

    def test_short_ten_contract_roundtrip_has_opposite_pnl_sign(self):
        session, service, _, _, log = self.make()
        session.run(self.signal("SELL"))
        session.report()
        self.assertEqual([item[1:] for item in service.sent], [("SELL", 10), ("BUY", 10)])
        self.assertEqual(Decimal(log.saved["summary.json"]["gross_pnl_krw"]), Decimal("-200000"))

    def test_insufficient_orderable_quantity_blocks_entry(self):
        session, service, _, _, _ = self.make(available=9)
        with self.assertRaises(schedule.RehearsalError):
            session.run(self.signal())
        self.assertEqual(service.sent, [])

    def test_partial_entry_cancels_remainder_and_closes_only_filled_quantity(self):
        session, service, _, _, log = self.make([
            {"mode": "partial", "filled": 4}, "fill",
        ])
        session.run(self.signal())
        session.report()
        self.assertEqual([item[2] for item in service.sent], [10, 4])
        self.assertEqual(service.cancelled, [("0000000001", 6)])
        result = log.saved["summary.json"]
        self.assertEqual((result["entry_quantity"], result["exit_quantity"]), (4, 4))
        self.assertEqual(Decimal(result["gross_pnl_krw"]), Decimal("80000"))
        self.assertTrue(result["flat_verified"])

    def test_explicit_cancel_rejection_retries_confirmed_remaining_quantity(self):
        session, service, _, _, _ = self.make([
            {"mode": "partial", "filled": 4, "cancel_responses": ["reject"]}, "fill",
        ])
        session.run(self.signal())
        self.assertEqual(service.cancelled, [("0000000001", 6), ("0000000001", 6)])
        self.assertEqual([item[2] for item in service.sent], [10, 4])
        self.assertTrue(session.state["flat_verified"])

    def test_cancel_rejection_after_more_fills_retries_updated_remainder(self):
        session, service, _, _, _ = self.make([
            {"mode": "partial", "filled": 4,
             "cancel_responses": [{"mode": "reject", "fill_before": 2}]}, "fill",
        ])
        session.run(self.signal())
        self.assertEqual(service.cancelled, [("0000000001", 6), ("0000000001", 4)])
        self.assertEqual([item[2] for item in service.sent], [10, 6])
        self.assertTrue(session.state["flat_verified"])

    def test_unknown_cancel_response_is_not_repeated_during_abort(self):
        session, service, _, _, _ = self.make([
            {"mode": "partial", "filled": 4, "cancel_responses": ["unknown"]},
        ])
        with self.assertRaises(schedule.RehearsalError):
            session.run(self.signal())
        with contextlib.redirect_stdout(io.StringIO()):
            session.abort()
        self.assertEqual(service.cancelled, [("0000000001", 6)])
        self.assertEqual(len(service.sent), 1)
        self.assertEqual(session.state["phase"], "attention")
        self.assertFalse(session.state["flat_verified"])

    def test_rejected_cancellation_attempts_are_capped_across_abort(self):
        session, service, _, _, _ = self.make([
            {"mode": "partial", "filled": 4, "cancel_responses": ["reject"] * 4},
        ])
        with self.assertRaises(schedule.RehearsalError):
            session.run(self.signal())
        with contextlib.redirect_stdout(io.StringIO()):
            session.abort()
        self.assertEqual(len(service.cancelled), 3)
        self.assertEqual(len(service.sent), 1)
        self.assertFalse(session.state["flat_verified"])

    def test_slow_intent_save_blocks_order_after_entry_deadline(self):
        clock = fixtures.FakeClock()
        guard = DelayedIntentGuard(clock)
        session, service, _, _, _ = self.make(clock=clock, guard=guard)
        session.run(self.signal())
        self.assertEqual(service.sent, [])
        self.assertTrue(session.state["legs"][0]["not_sent"])
        self.assertEqual(session.state["phase"], "not_entered")
        self.assertTrue(session.state["flat_verified"])

    def test_unsent_late_entry_is_cleaned_up_by_abort_and_resume(self):
        for action in ("abort", "resume"):
            with self.subTest(action=action):
                clock = fixtures.FakeClock()
                guard = DelayedIntentGuard(clock)
                session, service, _, _, _ = self.make(clock=clock, guard=guard)
                baseline = session.preflight(self.signal())
                clock.wait(self.plan.entry)
                leg = session.send("entry", "BUY", baseline)
                self.assertTrue(leg["not_sent"])
                if action == "resume":
                    session, _, _, _, _ = self.make(
                        clock=clock, guard=fixtures.MemoryGuard(guard.state),
                        service=service, resume=True,
                    )
                    session.run(resume=True)
                else:
                    session.abort()
                self.assertEqual(service.sent, [])
                self.assertEqual(session.state["phase"], "not_entered")
                self.assertTrue(session.state["flat_verified"])

    def test_quote_file_write_error_does_not_prevent_close(self):
        session, service, _, _, log = self.make(capture_quotes=True)
        original = log.save

        def save(name, value):
            if "_quotes_" in name:
                raise OSError("오프라인 호가 파일 저장 실패")
            return original(name, value)

        with patch.object(log, "save", side_effect=save):
            session.run(self.signal())
            session.report()
        failures = [event for event in log.events if event["event"] == "quotes_unavailable"]
        self.assertEqual(len(failures), 2)
        self.assertTrue(all(event["error_type"] == "OSError" for event in failures))
        self.assertEqual([item[2] for item in service.sent], [10, 10])
        self.assertTrue(log.saved["summary.json"]["flat_verified"])

    def test_best_effort_recorder_falls_back_without_exposing_secrets(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            log = schedule.Recorder("strategy_demo", self.plan, SYMBOL,
                                    root=Path(self.temporary.name) / "recorder")
        log.secrets = ("OFFLINE_SECRET_TEST",)
        original_open = Path.open

        def open_path(path, *args, **kwargs):
            if path == log.events:
                raise OSError("오프라인 이벤트 파일 장애")
            return original_open(path, *args, **kwargs)

        with patch.object(Path, "open", new=open_path), contextlib.redirect_stdout(output):
            with self.assertRaises(OSError):
                log.emit("normal_event")
            log.best_effort = True
            log.emit("cleanup_retry", details="OFFLINE_SECRET_TEST")
        self.assertIn("cleanup_retry", output.getvalue())
        self.assertNotIn("OFFLINE_SECRET_TEST", output.getvalue())

    def test_entry_fill_during_cancel_uses_reconciled_quantity(self):
        session, service, _, _, _ = self.make([
            {"mode": "partial", "filled": 4, "fill_during_cancel": 2}, "fill",
        ])
        session.run(self.signal())
        self.assertEqual([item[2] for item in service.sent], [10, 6])
        self.assertEqual((service.rows[0]["filled"], service.rows[0]["cancelled"]), (6, 4))
        self.assertTrue(session.state["flat_verified"])

    def test_partial_exit_retries_only_remaining_quantity_and_aggregates_pnl(self):
        session, service, _, _, log = self.make([
            "fill", {"mode": "partial", "filled": 4, "price": "111.21"},
            {"mode": "fill", "price": "111.23"},
        ])
        session.run(self.signal())
        session.report()
        self.assertEqual([item[2] for item in service.sent], [10, 10, 6])
        self.assertEqual(service.cancelled, [("0000000002", 6)])
        result = log.saved["summary.json"]
        self.assertEqual(result["exit_quantity"], 10)
        self.assertEqual(Decimal(result["gross_pnl_krw"]), Decimal("220000"))
        self.assertEqual(Decimal(result["gross_pnl_ticks"]), Decimal("2.2"))
        self.assertEqual(Decimal(result["gross_pnl_contract_ticks"]), Decimal("22"))
        self.assertTrue(result["flat_verified"])

    def test_exit_fill_during_cancel_reduces_next_close_quantity(self):
        session, service, _, _, _ = self.make([
            "fill", {"mode": "partial", "filled": 4, "fill_during_cancel": 2}, "fill",
        ])
        session.run(self.signal())
        self.assertEqual([item[2] for item in service.sent], [10, 10, 4])
        self.assertEqual(sum(row["filled"] for row in service.rows[1:]), 10)
        self.assertTrue(session.state["flat_verified"])

    def test_resume_unknown_entry_uses_saved_quantity_without_duplicate_entry(self):
        session, service, clock, guard, _ = self.make(["unknown_fill", "fill"])
        baseline = session.preflight(self.signal())
        clock.wait(self.plan.entry)
        session.send("entry", "BUY", baseline)
        self.assertEqual(guard.state["quantity"], 10)
        restored, _, _, _, _ = self.make(
            quantity=1, clock=clock, guard=fixtures.MemoryGuard(guard.state),
            service=service, resume=True,
        )
        restored.run(resume=True)
        self.assertEqual([item[2] for item in service.sent], [10, 10])
        self.assertTrue(restored.state["flat_verified"])

    def test_resume_partially_filled_exit_does_not_repeat_full_exit(self):
        session, service, clock, guard, _ = self.make([
            "fill", {"mode": "partial", "filled": 4}, "fill",
        ])
        baseline = session.preflight(self.signal())
        clock.wait(self.plan.entry)
        entry = session.send("entry", "BUY", baseline)
        self.assertEqual(session.poll(entry)["filled"], 10)
        clock.wait(self.plan.exit)
        session.send("exit", "SELL", service.orders())
        restored, _, _, _, _ = self.make(
            clock=clock, guard=fixtures.MemoryGuard(guard.state), service=service, resume=True,
        )
        restored.run(resume=True)
        self.assertEqual([item[2] for item in service.sent], [10, 10, 6])
        self.assertTrue(restored.state["flat_verified"])

    def test_unknown_exit_without_history_never_sends_replacement(self):
        session, service, _, _, _ = self.make(["fill", "unknown_none"])
        with self.assertRaises(schedule.RehearsalError):
            session.run(self.signal())
        session.abort()
        self.assertEqual([item[2] for item in service.sent], [10, 10])
        self.assertEqual(session.state["phase"], "attention")
        self.assertFalse(session.state["flat_verified"])
        self.assertEqual(service.positions()[0]["quantity"], 10)

    @staticmethod
    def parse_price_orders(specifications):
        """민감정보 없이 실제 응답의 수량·가격 형식만 재현한다."""
        rows = []
        for index, specification in enumerate(specifications, 1):
            quantity = specification.get("quantity", 10)
            filled = specification.get("filled", quantity)
            cancelled = quantity - filled
            row = fixtures.order_row(
                occurs1_ord_no=str(index).zfill(10),
                occurs1_org_ord_no=str(index).zfill(10),
                occurs1_sym=SYMBOL, occurs1_trd_div="1" if index == 1 else "2",
                occurs1_ord_qty=str(quantity), occurs1_exec_qty=str(filled),
                occurs1_rem_ord_qty="0", occurs1_cxl_qty=str(cancelled),
                occurs1_ord_sts="3" if cancelled else "6",
                occurs1_avg_exec_pric=specification.get("average", "0000000000.000000000"),
                occurs1_exec_pric=specification.get("execution"),
            )
            rows.append(row)
        transport = fixtures.Transport({"order-history": fixtures.page(rows)})
        client = broker.DemoBroker(
            fixtures.Log(), transport=transport, now=lambda: fixtures.NOW,
            settings=fixtures.SETTINGS, max_order_quantity=10,
        ).connect()
        return client.orders()

    def make_price_report(self, specifications, scenarios=None):
        session, service, _, _, log = self.make(scenarios)
        session.run(self.signal())
        observations = self.parse_price_orders(specifications)
        self.assertEqual(len(session.state["legs"]), len(observations))
        for leg, observation in zip(session.state["legs"], observations):
            self.assertEqual(leg["quantity"], observation["quantity"])
            leg["observation"] = observation
        session.report()
        return log.saved["summary.json"], log, observations

    def test_reported_execution_prices_survive_into_report_csv_and_markdown(self):
        entry_raw, exit_raw = "000000000107.850000000", "000000000107.810000000"
        result, log, observations = self.make_price_report([
            {"execution": entry_raw}, {"execution": exit_raw},
        ])
        self.assertEqual(Decimal(result["entry_price"]), Decimal("107.85"))
        self.assertEqual(Decimal(result["exit_price"]), Decimal("107.81"))
        self.assertEqual(result["price_basis"], "reported_execution")
        self.assertIsNone(result["entry_vwap"])
        self.assertIsNone(result["exit_vwap"])
        self.assertIsNone(result["gross_pnl_krw"])
        self.assertEqual(Decimal(result["reference_pnl_krw"]), Decimal("-400000"))
        self.assertEqual(Decimal(result["reference_pnl_ticks"]), Decimal("-4"))
        self.assertEqual(Decimal(result["reference_pnl_contract_ticks"]), Decimal("-40"))
        for observation, raw in zip(observations, (entry_raw, exit_raw)):
            self.assertIsNone(observation["avg_price"])
            self.assertEqual(observation["raw_execution_price"], raw)
            self.assertEqual(observation["raw_avg_exec_price"], "0000000000.000000000")
            self.assertEqual(Decimal(observation["fill_price"]), Decimal(raw))
            self.assertEqual(observation["price_source"], "reported_execution")
        with (log.directory / "trades.csv").open(encoding="utf-8-sig", newline="") as stream:
            trade = next(csv.DictReader(stream))
        self.assertEqual(Decimal(trade["entry_price"]), Decimal("107.85"))
        self.assertEqual(Decimal(trade["exit_price"]), Decimal("107.81"))
        self.assertEqual(Decimal(trade["reference_pnl_krw"]), Decimal("-400000"))
        self.assertEqual(trade["gross_pnl_krw"], "")
        report = (log.directory / "summary.md").read_text(encoding="utf-8")
        self.assertIn("107.85", report)
        self.assertIn("107.81", report)
        self.assertIn("참고", report)
        self.assertIn("-400000", report.replace(",", ""))

    def test_reference_pnl_aggregates_all_exit_legs_by_filled_quantity(self):
        result, _, _ = self.make_price_report([
            {"execution": "107.85"},
            {"quantity": 10, "filled": 4, "execution": "107.82"},
            {"quantity": 6, "execution": "107.80"},
        ], ["fill", {"mode": "partial", "filled": 4}, "fill"])
        self.assertEqual(result["exit_quantity"], 10)
        self.assertEqual(Decimal(result["exit_price"]), Decimal("107.808"))
        self.assertEqual(result["price_basis"], "reported_execution")
        self.assertEqual(Decimal(result["reference_pnl_krw"]), Decimal("-420000"))
        self.assertEqual(Decimal(result["reference_pnl_ticks"]), Decimal("-4.2"))
        self.assertEqual(Decimal(result["reference_pnl_contract_ticks"]), Decimal("-42"))
        self.assertIsNone(result["gross_pnl_krw"])

    def test_missing_average_and_execution_prices_leave_report_unavailable(self):
        result, _, observations = self.make_price_report([
            {"average": None, "execution": None}, {"average": "0", "execution": "0"},
        ])
        self.assertEqual(result["price_basis"], "unavailable")
        self.assertIsNone(result["entry_price"])
        self.assertIsNone(result["exit_price"])
        for field in ("gross_pnl_krw", "reference_pnl_krw", "reference_pnl_ticks",
                      "reference_pnl_contract_ticks"):
            self.assertIsNone(result[field])
        self.assertTrue(all(observation["fill_price"] is None for observation in observations))

    def test_valid_average_prices_take_priority_over_reported_execution_prices(self):
        result, _, observations = self.make_price_report([
            {"average": "107.845", "execution": "107.85"},
            {"average": "107.815", "execution": "107.81"},
        ])
        self.assertEqual(result["price_basis"], "average")
        self.assertEqual(Decimal(result["entry_price"]), Decimal("107.845"))
        self.assertEqual(Decimal(result["exit_price"]), Decimal("107.815"))
        self.assertEqual(Decimal(result["gross_pnl_krw"]), Decimal("-300000"))
        self.assertEqual(Decimal(observations[0]["fill_price"]), Decimal("107.845"))
        self.assertEqual(Decimal(observations[1]["fill_price"]), Decimal("107.815"))

    def test_mixed_average_and_reported_price_remains_reference_only(self):
        result, _, _ = self.make_price_report([
            {"average": "107.85", "execution": "107.86"},
            {"execution": "107.81"},
        ])
        self.assertEqual(result["price_basis"], "reported_execution")
        self.assertEqual(Decimal(result["reference_pnl_krw"]), Decimal("-400000"))
        self.assertIsNone(result["gross_pnl_krw"])

    def test_quote_request_includes_domestic_exchange_code(self):
        session, service, _, _, log = self.make(capture_quotes=True)
        session.record_quotes("entry")
        self.assertEqual(service.quote_payloads, [{"exch_cd": "KSP", "sym": SYMBOL}])
        self.assertTrue(any(event["event"] == "quotes_recorded" for event in log.events))

    def test_missing_multi_fill_average_does_not_invent_pnl(self):
        session, _, _, _, log = self.make(["fill", {"mode": "fill", "price": None}])
        session.run(self.signal())
        session.report()
        result = log.saved["summary.json"]
        self.assertEqual(result["status"], "completed")
        self.assertTrue(result["flat_verified"])
        self.assertIsNone(result["gross_pnl_krw"])
        self.assertIsNone(result["gross_pnl_ticks"])
        self.assertIsNone(result["gross_pnl_contract_ticks"])

    def test_partial_entry_is_closed_on_abort(self):
        session, service, clock, _, _ = self.make([
            {"mode": "partial", "filled": 4}, "fill",
        ])
        baseline = session.preflight(self.signal())
        clock.wait(self.plan.entry)
        session.send("entry", "BUY", baseline)
        session.abort()
        self.assertEqual([item[2] for item in service.sent], [10, 4])
        self.assertTrue(session.state["flat_verified"])

    def test_quote_failure_does_not_prevent_required_close(self):
        session, service, _, _, log = self.make(capture_quotes=True)
        service.quote_failure = True
        session.run(self.signal())
        self.assertEqual(service.quote_requests, 2)
        self.assertEqual([item[2] for item in service.sent], [10, 10])
        self.assertTrue(session.state["flat_verified"])
        self.assertEqual(sum(event["event"] == "quotes_unavailable" for event in log.events), 2)

    def test_execute_demo_strategy_wires_quantity_quotes_day_guard_and_reports(self):
        clock = fixtures.FakeClock()
        service = MultiContractBroker(clock)
        runtime = Path(self.temporary.name) / "runtime"
        guard = schedule.RuntimeGuard(runtime)
        log = schedule.Recorder("strategy_demo", self.plan, SYMBOL,
                                root=Path(self.temporary.name) / "results",
                                prefix="strategy", purpose="오프라인 통합검증")
        args = SimpleNamespace(resume=False, symbol=SYMBOL, date="20261027",
                               quantity=10, strategy_run=True)
        session_type = schedule.DemoSession

        def build_session(*values, **options):
            return session_type(*values, **options, now=clock.now, sleep=clock.sleep,
                                wait=clock.wait, monotonic=clock.monotonic)

        run_output = io.StringIO()
        with contextlib.ExitStack() as stack:
            stack.enter_context(contextlib.redirect_stdout(run_output))
            stack.enter_context(patch.object(schedule, "RuntimeGuard", return_value=guard))
            factory = stack.enter_context(patch.object(schedule, "DemoBroker", return_value=service))
            controller = stack.enter_context(patch.object(schedule, "DemoSession", side_effect=build_session))
            signal = stack.enter_context(patch.object(schedule, "prepare_signal", return_value=self.signal()))
            stack.enter_context(patch.object(schedule, "save_market_history", return_value=None))
            stack.enter_context(patch.object(api, "read_settings", side_effect=AssertionError("인증정보 읽기 금지")))
            stack.enter_context(patch.object(api, "post", side_effect=AssertionError("네트워크 금지")))
            stack.enter_context(patch.object(broker, "demo_post", side_effect=AssertionError("네트워크 금지")))
            success = schedule.execute_demo(args, log, self.plan)
        self.assertTrue(success, run_output.getvalue())
        factory.assert_called_once_with(log, max_order_quantity=10)
        self.assertEqual(signal.call_args.kwargs["quantity"], 10)
        self.assertEqual(controller.call_args.kwargs["allowed_prefixes"], ("A67",))
        self.assertTrue(controller.call_args.kwargs["capture_quotes"])
        self.assertEqual(service.quote_requests, 2)
        self.assertEqual([item[2] for item in service.sent], [10, 10])
        self.assertEqual(len(list(runtime.glob("strategy_days/*/20261027_A67.json"))), 1)
        saved_state = json.loads((runtime / "active.json").read_text(encoding="utf-8"))
        self.assertEqual((saved_state["phase"], saved_state["quantity"]), ("completed", 10))
        result = json.loads((log.directory / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual((result["entry_quantity"], result["exit_quantity"]), (10, 10))
        self.assertEqual(Decimal(result["gross_pnl_krw"]), Decimal("200000"))
        self.assertTrue(result["flat_verified"])
        for filename in ("summary.md", "trades.csv", "events.jsonl"):
            self.assertTrue((log.directory / filename).is_file())
        quotes = list(log.directory.glob("*_quotes_*.json"))
        self.assertEqual(len(quotes), 2)
        self.assertEqual(Decimal(json.loads(quotes[0].read_text(encoding="utf-8"))["spread_ticks"]), Decimal("1"))

    def test_completed_strategy_day_blocks_new_run_after_test_state_overwrite(self):
        marker = Path(self.temporary.name) / "strategy_days" / "20261027_A67.json"
        session, service, clock, _, _ = self.make(day_record=marker)
        session.run(self.signal())
        self.assertTrue(marker.exists())
        overwritten = fixtures.MemoryGuard({"phase": "completed", "symbol": "A656C000"})
        with self.assertRaises(schedule.RehearsalError):
            self.make(clock=clock, guard=overwritten, service=service, day_record=marker)
        self.assertEqual(len(service.sent), 2)

    def test_zero_signal_reserves_day_without_sending_order(self):
        marker = Path(self.temporary.name) / "strategy_days" / "20261027_A67.json"
        session, service, clock, _, _ = self.make(day_record=marker)
        session.run(self.signal("NO_TRADE"))
        self.assertEqual(service.sent, [])
        self.assertTrue(marker.exists())
        self.assertEqual(session.state["phase"], "no_trade")
        with self.assertRaises(schedule.RehearsalError):
            self.make(clock=clock, day_record=marker)

    def test_resume_is_allowed_with_existing_strategy_day_marker(self):
        marker = Path(self.temporary.name) / "strategy_days" / "20261027_A67.json"
        session, service, clock, guard, _ = self.make(day_record=marker)
        baseline = session.preflight(self.signal())
        clock.wait(self.plan.entry)
        session.send("entry", "BUY", baseline)
        self.assertTrue(marker.exists())
        restored, _, _, _, _ = self.make(
            quantity=1, clock=clock, guard=fixtures.MemoryGuard(guard.state),
            service=service, resume=True, day_record=marker,
        )
        restored.run(resume=True)
        self.assertEqual([item[2] for item in service.sent], [10, 10])
        self.assertTrue(restored.state["flat_verified"])

    def test_order_quantity_mismatch_is_not_accepted_as_own_order(self):
        session, service, clock, _, _ = self.make()
        baseline = session.preflight(self.signal())
        clock.wait(self.plan.entry)
        leg = session.send("entry", "BUY", baseline)
        service.rows[0].update(quantity=9, filled=9)
        with self.assertRaises(schedule.RehearsalError):
            session.resolve(leg, service.orders())
        self.assertEqual(len(service.sent), 1)


class MultiContractBrokerChecks(unittest.TestCase):
    def make(self, responses=None, maximum=10):
        transport = fixtures.Transport(responses)
        client = broker.DemoBroker(
            fixtures.Log(), transport=transport, now=lambda: fixtures.NOW,
            sleep=lambda _: None, settings=fixtures.SETTINGS, max_order_quantity=maximum,
        )
        client.connect()
        return client, transport

    def test_default_broker_limit_remains_one_contract(self):
        transport = fixtures.Transport()
        client = broker.DemoBroker(
            fixtures.Log(), transport=transport, now=lambda: fixtures.NOW,
            settings=fixtures.SETTINGS,
        ).connect()
        with self.assertRaises(broker.BrokerError):
            client.send_order(SYMBOL, "BUY", 10)
        self.assertFalse(any(call[0] == "order" for call in transport.calls))

    def test_explicit_ten_contract_limit_sends_market_fas_quantity(self):
        client, transport = self.make({"order": {"ord_no": "123", "msg_cd": ""}})
        answer = client.send_order(SYMBOL, "BUY", 10)
        payload = next(call[1] for call in transport.calls if call[0] == "order")
        self.assertEqual(payload["ord_qty"], "10")
        self.assertEqual((payload["ord_tp_cd"], payload["ord_pric"], payload["exec_cnd_cd"]),
                         ("2", "0", "1"))
        self.assertEqual(answer["quantity"], 10)

    def test_over_limit_quantity_is_rejected_before_order(self):
        client, transport = self.make()
        with self.assertRaises(broker.BrokerError):
            client.send_order(SYMBOL, "BUY", 11)
        self.assertFalse(any(call[0] == "order" for call in transport.calls))

    def test_cancel_uses_confirmed_remaining_quantity(self):
        client, transport = self.make({"cancel": {"ord_no": "124", "msg_cd": ""}})
        client.cancel_order({"id": "123", "symbol": SYMBOL, "side": "BUY", "remaining": 6})
        payload = next(call[1] for call in transport.calls if call[0] == "cancel")
        self.assertEqual(payload["ord_qty"], "6")
        self.assertEqual(payload["org_ord_no"], "0000000123")

    def test_execution_status_preserves_partial_fill_and_remaining_quantity(self):
        row = fixtures.order_row(
            occurs1_sym=SYMBOL, occurs1_ord_qty="10", occurs1_exec_qty="4",
            occurs1_rem_ord_qty="6", occurs1_cxl_qty="0", occurs1_ord_sts="6",
        )
        client, _ = self.make({"order-history": fixtures.page([row])})
        result = client.orders()[0]
        self.assertEqual((result["quantity"], result["filled"], result["remaining"]), (10, 4, 6))

    def test_execution_status_with_inconsistent_quantity_sum_is_rejected(self):
        row = fixtures.order_row(
            occurs1_sym=SYMBOL, occurs1_ord_qty="10", occurs1_exec_qty="4",
            occurs1_rem_ord_qty="5", occurs1_cxl_qty="0", occurs1_ord_sts="6",
        )
        client, _ = self.make({"order-history": fixtures.page([row])})
        with self.assertRaises(broker.SchemaError):
            client.orders()

    def test_multi_contract_average_does_not_use_last_execution_price(self):
        row = fixtures.order_row(
            occurs1_sym=SYMBOL, occurs1_ord_qty="10", occurs1_exec_qty="10",
            occurs1_avg_exec_pric="0", occurs1_exec_pric="111.24",
        )
        client, _ = self.make({"order-history": fixtures.page([row])})
        self.assertIsNone(client.orders()[0]["avg_price"])

    def test_multi_contract_average_is_preferred_over_last_execution(self):
        row = fixtures.order_row(
            occurs1_sym=SYMBOL, occurs1_ord_qty="10", occurs1_exec_qty="10",
            occurs1_avg_exec_pric="111.215", occurs1_exec_pric="111.24",
        )
        client, _ = self.make({"order-history": fixtures.page([row])})
        self.assertEqual(Decimal(client.orders()[0]["avg_price"]), Decimal("111.215"))


class StrategyCommandChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        name = "_week02_run_offline_validation"
        path = Path(__file__).resolve().parents[1] / "run.py"
        spec = importlib.util.spec_from_file_location(name, path)
        cls.command = importlib.util.module_from_spec(spec)
        sys.modules[name] = cls.command
        spec.loader.exec_module(cls.command)

    @classmethod
    def tearDownClass(cls):
        sys.modules.pop("_week02_run_offline_validation", None)

    def invoke_preview(self, argv):
        output, errors = io.StringIO(), io.StringIO()
        with contextlib.ExitStack() as stack:
            stack.enter_context(contextlib.redirect_stdout(output))
            stack.enter_context(contextlib.redirect_stderr(errors))
            clock = stack.enter_context(patch.object(self.command, "datetime", wraps=datetime))
            clock.now.return_value = fixtures.NOW
            for owner, name in ((api, "read_settings"), (api, "post"),
                                (broker, "demo_post"), (schedule, "execute_demo"),
                                (schedule, "Recorder")):
                stack.enter_context(patch.object(
                    owner, name, side_effect=AssertionError("설정 확인 중 금지된 접근: " + name)))
            for name in ("execute_demo", "Recorder"):
                if hasattr(self.command, name):
                    stack.enter_context(patch.object(
                        self.command, name, side_effect=AssertionError("설정 확인 중 실행·기록 금지")))
            for name in ("mkdir", "write_text", "open"):
                stack.enter_context(patch.object(
                    Path, name, side_effect=AssertionError("설정 확인 중 파일 접근 금지")))
            try:
                status = self.command.main(argv)
            except SystemExit as exc:
                status = exc.code
        return status, output.getvalue(), errors.getvalue()

    def test_default_command_only_previews_expected_strategy(self):
        status, output, _ = self.invoke_preview([])
        self.assertEqual(status, 0)
        for value in (SYMBOL, "10", "14:59", "15:00", "15:30"):
            self.assertIn(value, output)

    def test_quantity_range_is_one_through_twenty(self):
        for quantity in ("1", "20"):
            with self.subTest(quantity=quantity):
                status, _, _ = self.invoke_preview(["--quantity", quantity])
                self.assertEqual(status, 0)
        for quantity in ("0", "-1", "21", "1.5"):
            with self.subTest(quantity=quantity):
                status, _, _ = self.invoke_preview(["--quantity", quantity])
                self.assertEqual(status, 2)

    def test_resume_command_uses_saved_quantity_symbol_and_schedule(self):
        plan = schedule.make_schedule("20261027", "09:50", "10:00", "10:30")
        state = {"version": 1, "phase": "holding", "purpose": "strategy",
                 "quantity": 10, "symbol": SYMBOL, "day": "20261027", "schedule": plan.public()}
        output = io.StringIO()
        with contextlib.ExitStack() as stack:
            stack.enter_context(contextlib.redirect_stdout(output))
            stack.enter_context(patch.object(Path, "read_text", return_value=json.dumps(state)))
            for name in ("mkdir", "open", "write_text"):
                stack.enter_context(patch.object(Path, name, side_effect=AssertionError("파일 쓰기 금지")))
            stack.enter_context(patch.object(api, "read_settings", side_effect=AssertionError("인증정보 읽기 금지")))
            stack.enter_context(patch.object(api, "post", side_effect=AssertionError("네트워크 금지")))
            stack.enter_context(patch.object(broker, "demo_post", side_effect=AssertionError("네트워크 금지")))
            clock = stack.enter_context(patch.object(self.command, "datetime", wraps=datetime))
            clock.now.return_value = fixtures.NOW
            stack.enter_context(patch.object(schedule, "Recorder", return_value=fixtures.ControllerLog("OFFLINE_RESULT")))
            execute = stack.enter_context(patch.object(schedule, "execute_demo", return_value=True))
            status = self.command.main([
                "--demo-orders", "--resume", "--quantity", "1", "--symbol", "A656C000",
                "--cutoff", "12:00", "--entry", "12:10", "--exit", "12:30",
            ])
        self.assertEqual(status, 0)
        args, _, actual_plan = execute.call_args.args
        self.assertEqual((args.quantity, args.symbol), (10, SYMBOL))
        self.assertEqual(actual_plan.public(), plan.public())

    def test_resume_requires_explicit_demo_orders_flag(self):
        status, _, _ = self.invoke_preview(["--resume"])
        self.assertEqual(status, 2)


if __name__ == "__main__":
    unittest.main()






