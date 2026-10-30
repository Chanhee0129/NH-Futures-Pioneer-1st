"""예약 청산 보고서 회귀: 네트워크 없이 합성 상태만 사용합니다."""
import csv
import importlib.util
from pathlib import Path
import sys
import unittest


WEEK = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("report_policy_fixture", WEEK / "tests" / "test_average_prices.py")
fixture = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = fixture
spec.loader.exec_module(fixture)


class ExecutionReportPolicyTests(fixture.OfflineCase):
    def build(self, *, own_exit=10, external=0, phase="completed", flat=True):
        session = self.session()
        entry = self.parsed_order(0)
        exits = []
        if own_exit:
            order = self.parsed_order(0, side="2", order_id="2", quantity=own_exit, filled=own_exit)
            order.update(execution_price="107.81", fill_price="107.81", exchange_filled_time="15:30:00.125")
            exits.append(order)
        self.set_observations(session, entry, exits)
        session.state["legs"][0]["sent_at"] = "2026-10-27T15:00:00+09:00"
        if exits:
            session.state["legs"][1]["sent_at"] = "2026-10-27T15:30:00+09:00"
        session.store(phase=phase, flat_verified=flat, external_close_qty=external,
                      exit_reason="scheduled", finished_at="2026-10-27T15:30:02+09:00")
        return session

    def output(self, session):
        session.report()
        result = next(c.args[1] for c in session.log.save.call_args_list if c.args[0] == "summary.json")
        with (self.directory / "trades.csv").open(encoding="utf-8-sig", newline="") as stream:
            csv_row = next(csv.DictReader(stream))
        for key in ("exit_outcome", "termination_reason", "scheduled_exit", "actual_exit",
                    "exit_verified_at", "exit_order_status", "exit_submission_unverified",
                    "external_close_quantity", "remaining_position_quantity", "remaining_position_verified",
                    "last_verified_position_quantity", "last_verified_position_side", "last_verified_position_at", "error"):
            self.assertEqual(csv_row[key], "" if result[key] is None else str(result[key]), key)
        text = (self.directory / "summary.md").read_text(encoding="utf-8")
        self.assertIn(result["exit_outcome_label"], text)
        self.assertIn(result["exit_order_status_label"], text)
        return result, text

    def test_scheduled_close_has_actual_fill_and_verified_zero(self):
        result, _ = self.output(self.build())
        self.assertEqual(result["exit_outcome"], "scheduled_close")
        self.assertEqual(result["actual_exit"], "2026-10-27T15:30:00.125000+09:00")
        self.assertEqual(result["remaining_position_quantity"], 0)
        self.assertEqual(result["exit_order_status"], "fills_confirmed")
        self.assertEqual(result["reference_pnl_krw"], "-400000.00")

    def test_operator_early_exit_is_not_labeled_scheduled(self):
        session = self.build()
        session.state["legs"][1]["sent_at"] = "2026-10-27T15:10:27+09:00"
        session.state["legs"][1]["observation"]["exchange_filled_time"] = "15:10:27.492"
        session.store(emergency_reason="explicit_operator_stop_healthy", last_error="KeyboardInterrupt")
        result, text = self.output(session)
        self.assertEqual(result["exit_outcome"], "early_close")
        self.assertIn("KeyboardInterrupt", text)
        self.assertEqual(result["actual_exit"], "2026-10-27T15:10:27.492000+09:00")

    def test_cached_fallback_completion_is_visible(self):
        session = self.build()
        session.store(exit_reason="scheduled_cached_fallback")
        result, _ = self.output(session)
        self.assertEqual(result["exit_outcome"], "scheduled_close_cached_fallback")
        self.assertEqual(result["execution_status"], "completed")

    def test_response_loss_keeps_actual_remaining_unknown(self):
        session = self.build(own_exit=0, phase="attention", flat=False)
        session.state["legs"].append({"stage": "exit", "side": "SELL", "quantity": 10,
            "id": None, "sent_at": "2026-10-27T15:30:00+09:00", "response_error": "UnknownOrderOutcome"})
        session.store(exit=1, exit_reason="scheduled_cached_fallback", exit_submission_unverified=True,
                      manual_reason="exit_verification_timeout", last_error="TransientReadError",
                      last_verified_position={"quantity": 10, "side": "BUY"},
                      position_verified_at="2026-10-27T15:00:02+09:00")
        result, text = self.output(session)
        self.assertEqual(result["exit_outcome"], "unresolved")
        self.assertEqual(result["exit_order_status"], "response_unknown")
        self.assertTrue(result["exit_submission_unverified"])
        self.assertIsNone(result["remaining_position_quantity"])
        self.assertIsNone(result["actual_exit"])
        self.assertIsNone(result["exit_verified_at"])
        self.assertEqual(result["last_verified_position_quantity"], 10)
        self.assertIn("현재 잔고 보장 아님", text)

    def test_acknowledgement_without_fill_is_not_completed(self):
        session = self.build(own_exit=0, phase="attention", flat=False)
        session.state["legs"].append({"stage": "exit", "side": "SELL", "quantity": 10,
            "id": "2", "sent_at": "2026-10-27T15:30:00+09:00"})
        session.store(exit=1)
        result, _ = self.output(session)
        self.assertEqual(result["exit_order_status"], "acknowledged_fills_unverified")
        self.assertEqual(result["exit_outcome"], "unresolved")
        self.assertIsNone(result["reference_pnl_krw"])

    def test_preparation_failure_records_no_entry_and_error(self):
        session = self.session()
        session.store(phase="not_entered", last_error="Synthetic preparation failure", flat_verified=False)
        result, text = self.output(session)
        self.assertEqual(result["exit_outcome"], "not_entered")
        self.assertEqual(result["exit_order_status"], "not_requested")
        self.assertIn("Synthetic preparation failure", text)

    def test_full_external_close_verified_without_fabricated_pnl(self):
        session = self.build(own_exit=0, external=10)
        session.store(exit_reason="external_close")
        result, _ = self.output(session)
        self.assertEqual(result["exit_outcome"], "external_close")
        self.assertEqual(result["execution_status"], "completed")
        self.assertIsNone(result["actual_exit"])
        self.assertIsNone(result["reference_pnl_krw"])

    def test_partial_external_close_does_not_claim_full_strategy_pnl(self):
        result, _ = self.output(self.build(own_exit=6, external=4))
        self.assertEqual(result["exit_outcome"], "mixed_close")
        self.assertEqual(result["execution_status"], "completed")
        self.assertIsNone(result["reference_pnl_krw"])

    def test_not_sent_intent_is_not_reported_as_transmitted(self):
        session = self.build(own_exit=0, phase="attention", flat=False)
        session.state["legs"].append({"stage": "exit", "side": "SELL", "quantity": 10,
                                      "id": None, "not_sent": True})
        session.store(exit=1)
        result, _ = self.output(session)
        self.assertEqual(result["exit_order_status"], "not_sent")
        self.assertIsNone(result["exit_send_delay_seconds"])

    def test_errors_are_redacted_in_json_csv_and_markdown(self):
        session = self.session()
        session.log.secrets = ("synthetic-private-value",)
        session.store(phase="not_entered", last_error="Failure synthetic-private-value")
        result, text = self.output(session)
        self.assertEqual(result["error"], "Failure [제외]")
        self.assertNotIn("synthetic-private-value", text)
        self.assertNotIn("synthetic-private-value", (self.directory / "trades.csv").read_text(encoding="utf-8-sig"))


if __name__ == "__main__":
    unittest.main()
