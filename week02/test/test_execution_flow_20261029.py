"""조회 장애 청산 정책의 오프라인 회귀. 실제 인증·통신·주문 금지."""
from __future__ import annotations

import contextlib
import copy
import io
import json
import socket
import sys
import tempfile
import unittest
from dataclasses import asdict
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

WEEK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEEK / "tests"))
import test_average_prices as support

run = support.run
SAFE_TEMP = r"C:\Users\jch16\AppData\Local\Temp"


class MemoryGuard:
    def __init__(self, directory):
        self.directory = directory
        self.state = None
        self.saved = []

    def save(self, state):
        self.state = copy.deepcopy(state)
        self.saved.append(copy.deepcopy(state))

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Scenario:
    """실제 DemoBroker/Session/execute_demo, 가짜 인증·HTTP 응답·시계."""
    def __init__(self, case, *, start="14:59", entry="15:00", exit="15:30",
                 read_fault=None, faults_until=None, fault_count=None,
                 exit_ack="normal", entry_fill=10, external_close=0,
                 unexplained_position=None, exit_fill=None):
        self.case = case
        self.plan = run.make_schedule("20261028", start, entry, exit)
        self.moment = self.plan.cutoff
        self.guard = MemoryGuard(case.directory / "runtime")
        self.ledger = []
        self.calls = []
        self.sent = []
        self.cancelled = []
        self.events = []
        self.attempts = 0
        self.read_fault = read_fault
        self.faults_until = faults_until
        self.fault_count = fault_count
        self.exit_ack = exit_ack
        self.entry_fill = entry_fill
        self.external_close = external_close
        self.external_applied = False
        self.unexplained_position = unexplained_position
        self.exit_fill = exit_fill
        self.after_entry = None
        self.sleep_hook = None
        self.session = None
        self.broker = None
        self.log = None

    def now(self):
        return self.moment

    def sleep(self, seconds):
        if seconds < 0:
            raise AssertionError("Negative sleep")
        self.moment += timedelta(seconds=seconds)
        if self.sleep_hook:
            self.sleep_hook(self)

    def wait(self, target):
        self.moment = max(self.moment, target)
        if self.sleep_hook:
            self.sleep_hook(self)
        return self.moment

    def append_order(self, side, quantity, *, filled=None, source="R"):
        filled = quantity if filled is None else filled
        row = support.order_row(0, quantity=quantity, filled=filled,
            remaining=quantity-filled, side=run.SIDE[side], order_id=str(len(self.ledger)+1))
        row.update(occurs1_trd_dt="20261028", occurs1_med_div=source,
            occurs1_exch_rcv_tm=self.moment.strftime("%H%M%S"),
            occurs1_exch_exec_tm=self.moment.strftime("%H%M%S") if filled else "000000")
        self.ledger.append(row)
        return row

    def transport(self, path, payload, authorization=None):
        name = next((k for k, value in run.PATHS.items() if value == path), None)
        if name is None:
            raise AssertionError("Unexpected authentication/network path")
        self.calls.append((self.moment, name))
        if name == "order":
            side, quantity = {"1": "BUY", "2": "SELL"}[payload["trd_div"]], int(payload["ord_qty"])
            is_exit = bool(self.sent)
            self.sent.append((self.moment, side, quantity))
            if is_exit and self.exit_ack == "unknown_no_accept":
                raise TimeoutError("offline order response unavailable")
            filled = (self.exit_fill if is_exit and self.exit_fill is not None
                      else self.entry_fill if not is_exit else quantity)
            row = self.append_order(side, quantity, filled=filled)
            if not is_exit and self.after_entry:
                self.after_entry(self)
            if is_exit and self.exit_ack == "lost_after_accept":
                raise TimeoutError("offline response loss after acceptance")
            return 200, {"ord_no": row["occurs1_ord_no"]}
        if name == "cancel":
            self.cancelled.append((self.moment, copy.deepcopy(payload)))
            row = next(row for row in self.ledger if row["occurs1_ord_no"] == str(int(payload["org_ord_no"])))
            row["occurs1_cxl_qty"] = row["occurs1_rem_ord_qty"]
            row["occurs1_rem_ord_qty"] = "0"
            return 200, {"ord_no": "9000"}
        if self.moment >= self.plan.exit and self.external_close and not self.external_applied:
            self.external_applied = True
            self.append_order("BUY", self.external_close, source="H")
        active_fault = self.moment >= self.plan.exit and name == self.read_fault
        if self.faults_until is not None:
            active_fault = active_fault and self.moment < self.faults_until
        if self.fault_count is not None:
            active_fault = active_fault and self.fault_count > 0
        if active_fault:
            if self.fault_count is not None:
                self.fault_count -= 1
            self.moment += timedelta(seconds=5)
            raise TimeoutError("offline read deadline")
        if name == "order-history":
            return 200, {"nrec": str(len(self.ledger)), "nxt_key": "", "Occurs1": copy.deepcopy(self.ledger)}
        if name == "open-interest":
            net = sum(int(row["occurs1_exec_qty"]) * (1 if row["occurs1_trd_div"] == "1" else -1)
                      for row in self.ledger)
            if self.moment >= self.plan.exit and self.unexplained_position is not None:
                net = self.unexplained_position
            rows = [] if net == 0 else [support.position_row(0,
                occurs1_trd_div="1" if net > 0 else "2", occurs1_opint_qty=str(abs(net)),
                occurs1_cls_psb_qty=str(abs(net)))]
            return 200, {"nrec": str(len(rows)), "nxt_key": "", "Occurs1": rows}
        if name == "price":
            return 200, {"sym_exch": support.SYMBOL, "lst_trd_dt": "20261215",
                         "mltplr": "1000000", "last_pric": "107.85"}
        if name == "price-bid":
            return 200, {"sym": support.SYMBOL, "Occurs1": []}
        raise AssertionError("Unplanned fake API call: " + name)

    def execute(self, *, resume=False, preparation_error=None):
        self.attempts += 1
        folder = self.case.directory / ("run_" + str(self.attempts))
        folder.mkdir()
        self.log = Mock(directory=folder, secrets=())
        self.log.emit.side_effect = lambda event, **data: self.events.append((self.moment, event, data))
        self.broker = run.DemoBroker(self.log, settings={"NH_APP_KEY": "OFFLINE_TEST_IDENTIFIER"},
            now=self.now, sleep=self.sleep, transport=self.transport, max_order_quantity=10)
        self.broker.connect = Mock(return_value=self.broker)
        self.broker.ensure_token = Mock()
        self.broker.orderable = Mock(return_value=10)
        policy = run.RecoveryPolicy(mode="scheduled_cached_once")
        args = SimpleNamespace(resume=resume, quantity=10, strategy_run=True,
            symbol=support.SYMBOL, date="20261028", recovery_policy=policy)
        original = run.DemoSession

        def factory(*a, **kw):
            kw.update(now=self.now, sleep=self.sleep, wait=self.wait, monotonic=lambda: self.moment.timestamp())
            self.session = original(*a, **kw)
            return self.session

        with patch.object(run, "RuntimeGuard", return_value=self.guard), \
             patch.object(run, "DemoBroker", return_value=self.broker), \
             patch.object(run, "DemoSession", side_effect=factory), \
             patch.object(run, "prepare_signal", side_effect=preparation_error,
                          return_value={"direction": "SELL"}), \
             patch.object(run, "save_market_history"), contextlib.redirect_stdout(io.StringIO()):
            return run.execute_demo(args, self.log, self.plan)


class CachedExitPolicyTests(unittest.TestCase):
    def setUp(self):
        for target in ("socket.socket", "socket.create_connection", "urllib.request.urlopen",
                       "urllib.request.OpenerDirector.open"):
            guard = patch(target, side_effect=AssertionError("실제 네트워크 접근 금지"))
            guard.start()
            self.addCleanup(guard.stop)
        settings_guard = patch.object(run, "read_settings", side_effect=AssertionError("실제 인증파일 접근 금지"))
        settings_guard.start()
        self.addCleanup(settings_guard.stop)
        tmp = tempfile.TemporaryDirectory(prefix="week02_cached_policy_", dir=SAFE_TEMP)
        self.directory = Path(tmp.name)
        self.addCleanup(tmp.cleanup)

    def test_normal_exit_has_no_holding_queries(self):
        h = Scenario(self)
        self.assertTrue(h.execute(), h.session.state.get("manual_reason"))
        self.assertEqual([(side, qty) for _, side, qty in h.sent], [("SELL", 10), ("BUY", 10)])
        self.assertEqual(h.sent[-1][0], h.plan.exit)
        self.assertEqual([name for at, name in h.calls if h.plan.entry < at < h.plan.exit], [])
        self.assertTrue(h.session.state["flat_verified"])
        cached = [state for state in h.guard.saved if state.get("phase") == "holding"]
        self.assertTrue(cached)
        self.assertEqual(cached[0]["last_verified_position"]["quantity"], 10)
        self.assertIsNotNone(cached[0].get("position_verified_at"))

    def test_morning_schedule_uses_relative_exit_budget(self):
        h = Scenario(self, start="11:09", entry="11:10", exit="11:15", read_fault="open-interest")
        self.assertFalse(h.execute())
        self.assertEqual([(side, qty) for _, side, qty in h.sent], [("SELL", 10), ("BUY", 10)])
        self.assertGreaterEqual(h.moment, h.plan.exit + timedelta(seconds=180))
        self.assertLess(h.moment, h.plan.exit + timedelta(seconds=210))
        self.assertFalse(h.session.state["flat_verified"])

    def test_persistent_position_outage_still_sends_one_exit(self):
        h = Scenario(self, read_fault="open-interest")
        self.assertFalse(h.execute())
        self.assertEqual(len(h.sent), 2)
        self.assertEqual(h.sent[-1][1:], ("BUY", 10))
        self.assertLess(h.sent[-1][0], h.plan.exit + timedelta(seconds=40))
        self.assertEqual(h.cancelled, [])
        self.assertEqual(h.session.state["phase"], "attention")
        self.assertFalse(h.session.state["flat_verified"])

    def test_persistent_history_outage_still_sends_one_exit(self):
        h = Scenario(self, read_fault="order-history")
        self.assertFalse(h.execute())
        self.assertEqual(len(h.sent), 2)
        self.assertEqual(h.sent[-1][1:], ("BUY", 10))
        self.assertFalse(h.session.state["flat_verified"])

    def test_fallback_then_read_recovery_confirms_flat(self):
        h = Scenario(self, read_fault="open-interest", fault_count=3)
        self.assertTrue(h.execute(), h.session.state.get("manual_reason"))
        self.assertEqual(len(h.sent), 2)
        self.assertTrue(h.session.state["flat_verified"])

    def test_last_revalidation_outage_still_submits_only_once(self):
        h = Scenario(self)
        transport = h.transport
        positions_after_due = [0]
        def last_read_failure(path, payload, authorization=None):
            if path == run.PATHS["open-interest"] and h.moment >= h.plan.exit:
                positions_after_due[0] += 1
                if positions_after_due[0] >= 2:
                    h.moment += timedelta(seconds=5)
                    raise TimeoutError("offline last revalidation failure")
            return transport(path, payload, authorization)
        h.transport = last_read_failure
        self.assertFalse(h.execute())
        self.assertEqual(len(h.sent), 2)
        self.assertEqual(h.sent[-1][1:], ("BUY", 10))
        self.assertEqual(h.cancelled, [])

    def test_lost_ack_after_acceptance_is_identified_without_duplicate(self):
        h = Scenario(self, exit_ack="lost_after_accept")
        self.assertTrue(h.execute(), h.session.state.get("manual_reason"))
        self.assertEqual(len(h.sent), 2)
        self.assertEqual(len(h.ledger), 2)

    def test_lost_ack_without_visible_order_never_retries_mutation(self):
        h = Scenario(self, exit_ack="unknown_no_accept")
        self.assertFalse(h.execute())
        self.assertEqual(len(h.sent), 2)
        self.assertEqual(h.cancelled, [])
        self.assertFalse(h.session.state["flat_verified"])

    def test_fallback_and_lost_ack_never_double_submit(self):
        h = Scenario(self, read_fault="open-interest", exit_ack="lost_after_accept")
        self.assertFalse(h.execute())
        self.assertEqual(len(h.sent), 2)
        self.assertEqual(len(h.ledger), 2)
        self.assertEqual(h.cancelled, [])

    def test_partial_entry_uses_four_confirmed_contracts(self):
        h = Scenario(self, entry_fill=4, read_fault="open-interest")
        self.assertFalse(h.execute())
        self.assertEqual([(side, qty) for _, side, qty in h.sent], [("SELL", 10), ("BUY", 4)])
        self.assertEqual(len(h.cancelled), 1)
        self.assertEqual(h.cancelled[0][1]["ord_qty"], "6")

    def test_entry_settled_at_cancel_check_still_creates_verified_cache(self):
        h = Scenario(self, entry_fill=4, read_fault="open-interest")
        transport = h.transport
        def entry_completes(path, payload, authorization=None):
            if (path == run.PATHS["order-history"] and h.ledger
                    and h.moment >= h.plan.entry + timedelta(seconds=20)):
                h.ledger[0].update(occurs1_exec_qty="10", occurs1_rem_ord_qty="0",
                                   occurs1_exch_exec_tm=h.moment.strftime("%H%M%S"))
            return transport(path, payload, authorization)
        h.transport = entry_completes
        self.assertFalse(h.execute())
        self.assertEqual([(side, qty) for _, side, qty in h.sent], [("SELL", 10), ("BUY", 10)])
        self.assertEqual(h.cancelled, [])
        self.assertTrue(h.session.state.get("cached_exit_attempted"))

    def test_partial_fallback_exit_does_not_resend_or_cancel(self):
        h = Scenario(self, read_fault="open-interest", fault_count=3, exit_fill=4)
        self.assertFalse(h.execute())
        self.assertEqual(len(h.sent), 2)
        self.assertEqual(h.cancelled, [])
        self.assertFalse(h.session.state["flat_verified"])

    def test_new_run_is_blocked_while_exit_outcome_unresolved(self):
        h = Scenario(self, read_fault="open-interest")
        self.assertFalse(h.execute())
        self.assertFalse(h.execute())
        self.assertEqual(len(h.sent), 2)

    def test_resume_after_unknown_exit_never_sends_again(self):
        h = Scenario(self, read_fault="open-interest", exit_ack="lost_after_accept")
        self.assertFalse(h.execute())
        h.read_fault = None
        self.assertTrue(h.execute(resume=True), h.session.state.get("manual_reason"))
        self.assertEqual(len(h.sent), 2)
        self.assertEqual(h.cancelled, [])
        self.assertTrue(h.session.state["flat_verified"])

    def test_process_loss_after_exit_acceptance_resumes_without_duplicate(self):
        h = Scenario(self)
        transport = h.transport
        class SimulatedProcessLoss(BaseException):
            pass
        def interrupted(path, payload, authorization=None):
            response = transport(path, payload, authorization)
            if path == run.PATHS["order"] and payload["trd_div"] == "1":
                raise SimulatedProcessLoss()
            return response
        h.transport = interrupted
        with self.assertRaises(SimulatedProcessLoss):
            h.execute()
        self.assertEqual(len(h.sent), 2)
        self.assertIsNotNone(h.guard.state["exit"])
        h.transport = transport
        h.execute(resume=True)
        self.assertEqual(len(h.sent), 2)
        self.assertTrue(h.session.state["flat_verified"])

    def test_cached_quantity_mismatch_cannot_send_fallback(self):
        h = Scenario(self, read_fault="open-interest")
        changed = [False]
        def corrupt(scenario):
            if scenario.session.state["phase"] == "holding" and not changed[0]:
                changed[0] = True
                scenario.session.state["last_verified_position"].update(quantity=9, closable=9)
                scenario.session.store()
        h.sleep_hook = corrupt
        self.assertFalse(h.execute())
        self.assertTrue(changed[0])
        self.assertEqual(len(h.sent), 1)

    def test_missing_verified_cache_cannot_send_fallback(self):
        h = Scenario(self, read_fault="open-interest")
        def invalidate(scenario):
            if scenario.session.state["phase"] == "holding":
                scenario.session.store(cached_exit_ready=False)
        h.sleep_hook = invalidate
        self.assertFalse(h.execute())
        self.assertEqual(len(h.sent), 1)

    def test_preparation_failure_before_any_order_is_retryable(self):
        h = Scenario(self)
        self.assertFalse(h.execute(preparation_error=run.RehearsalError("offline preparation failure")))
        self.assertEqual(h.session.state["phase"], "not_entered")
        self.assertEqual(h.sent, [])
        self.assertTrue(h.execute(), h.session.state.get("manual_reason"))
        self.assertEqual(len(h.sent), 2)

    def test_already_flat_with_external_filled_order_sends_no_exit(self):
        h = Scenario(self, external_close=10)
        self.assertTrue(h.execute(), h.session.state.get("manual_reason"))
        self.assertEqual(len(h.sent), 1)
        self.assertTrue(h.session.state["flat_verified"])
        self.assertEqual(h.session.state.get("external_close_qty"), 10)

    def test_partial_external_close_reconciles_and_closes_remainder(self):
        h = Scenario(self, external_close=4)
        self.assertTrue(h.execute(), h.session.state.get("manual_reason"))
        self.assertEqual([(side, qty) for _, side, qty in h.sent], [("SELL", 10), ("BUY", 6)])
        self.assertTrue(h.session.state["flat_verified"])
        self.assertEqual(h.session.state.get("external_close_qty"), 4)

    def test_unexplained_shrink_is_not_treated_as_query_outage(self):
        h = Scenario(self, unexplained_position=-6)
        self.assertFalse(h.execute())
        self.assertEqual(len(h.sent), 1)

    def test_observed_external_close_blocks_cache_when_position_query_fails(self):
        h = Scenario(self, external_close=10, read_fault="open-interest")
        self.assertFalse(h.execute())
        self.assertEqual(len(h.sent), 1)

    def test_unexpected_direction_is_not_treated_as_query_outage(self):
        h = Scenario(self, unexplained_position=10)
        self.assertFalse(h.execute())
        self.assertEqual(len(h.sent), 1)

    def test_different_entry_times_have_distinct_dedup_records(self):
        first = run.make_schedule("20261028", "11:09", "11:10", "11:15")
        second = run.make_schedule("20261028", "14:59", "15:00", "15:30")
        one = run.strategy_record_path(self.directory, "offline-owner", first)
        two = run.strategy_record_path(self.directory, "offline-owner", second)
        self.assertNotEqual(one, two)
        self.assertEqual(one, run.strategy_record_path(self.directory, "offline-owner", first))

    def test_same_entry_time_is_blocked_after_success(self):
        h = Scenario(self)
        self.assertTrue(h.execute())
        h.moment = h.plan.cutoff
        self.assertFalse(h.execute())
        self.assertEqual(len(h.sent), 2)

    def test_morning_completion_allows_afternoon_run_same_account(self):
        h = Scenario(self, start="11:09", entry="11:10", exit="11:15")
        self.assertTrue(h.execute(), h.session.state.get("manual_reason"))
        h.plan = run.make_schedule("20261028", "14:59", "15:00", "15:30")
        h.moment = h.plan.cutoff
        self.assertTrue(h.execute(), h.session.state.get("manual_reason"))
        self.assertEqual([(at.strftime("%H:%M"), side, qty) for at, side, qty in h.sent],
                         [("11:10", "SELL", 10), ("11:15", "BUY", 10),
                          ("15:00", "SELL", 10), ("15:30", "BUY", 10)])

    def test_configuration_preview_defaults_to_cached_once(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(run.main(["--date", "20261028"]), 0)
        self.assertIn('"mode": "scheduled_cached_once"', output.getvalue())


if __name__ == "__main__":
    def audit(event, args):
        if event.startswith("socket.") or event in {"subprocess.Popen", "os.system"}:
            raise AssertionError("외부 실행·네트워크 금지")
        if event == "open" and isinstance(args[0], (str, bytes)):
            path = Path(args[0].decode() if isinstance(args[0], bytes) else args[0])
            if path.name == ".env" or path.name.startswith(".env."):
                raise AssertionError("인증파일 읽기 금지")
    sys.addaudithook(audit)
    unittest.main(verbosity=2)
