"""저장 예측 형식의 합성 자료로 거래 선별과 양방향 비용 계산을 확인한다."""
from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
import sys
import unittest
from zoneinfo import ZoneInfo


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import profitability as study


KST = ZoneInfo("Asia/Seoul")
D = Decimal


def prediction(hour=9, minute=5, *, day=16, side="LONG", entry="4000", exit_price="4001"):
    decision = datetime(2026, 11, day, hour, minute, tzinfo=KST)
    return {
        "bar_start_kst": (decision - timedelta(minutes=5)).isoformat(),
        "decision_kst": decision.isoformat(), "entry_kst": decision.isoformat(),
        "exit_kst": (decision + timedelta(minutes=30)).isoformat(),
        "ticker": "MGCZ6", "split": "test", "entry_price": entry,
        "exit_price": exit_price,
        "xgboost_probability_up": "0.75" if side == "LONG" else "0.25",
        "xgboost_prediction": "1" if side == "LONG" else "0",
    }


class TradeSelectionTests(unittest.TestCase):
    def test_hold_thirty_minutes_and_wait_for_a_strictly_later_signal(self):
        rows = [prediction(9, minute) for minute in (5, 5, 10, 15, 20, 25, 30, 35, 40)]
        trades = study.build_trades(list(reversed(rows)), "morning")
        self.assertEqual([row["entry_time"].strftime("%H:%M") for row in trades], ["09:05", "09:40"])
        self.assertEqual([row["exit_time"].strftime("%H:%M") for row in trades], ["09:35", "10:10"])
        self.assertTrue(all(row["exit_time"] - row["entry_time"] == timedelta(minutes=30) for row in trades))
        self.assertGreater(trades[1]["entry_time"], trades[0]["exit_time"])

    def test_morning_window_includes_1130_entry_but_nothing_later(self):
        rows = [prediction(8, 55), prediction(9, 0), prediction(11, 30),
                prediction(11, 35), prediction(12, 0)]
        trades = study.build_trades(rows, "morning")
        self.assertEqual([row["entry_time"].strftime("%H:%M") for row in trades], ["09:00", "11:30"])
        self.assertEqual(trades[-1]["exit_time"].strftime("%H:%M"), "12:00")

    def test_evening_window_includes_2320_entry_and_closes_by_2350(self):
        rows = [prediction(20, 55), prediction(21, 0), prediction(23, 20), prediction(23, 25)]
        trades = study.build_trades(rows, "evening")
        self.assertEqual([row["entry_time"].strftime("%H:%M") for row in trades], ["21:00", "23:20"])
        self.assertEqual(trades[-1]["exit_time"].strftime("%H:%M"), "23:50")

    def test_combined_window_keeps_the_two_nonoverlapping_sessions(self):
        rows = [prediction(9, 5), prediction(9, 10), prediction(21, 0), prediction(21, 5)]
        trades = study.build_trades(rows, "combined")
        self.assertEqual([row["window"] for row in trades], ["morning", "evening"])
        self.assertEqual(len(trades), 2)

    def test_each_day_has_its_own_entry_schedule(self):
        rows = [prediction(9, 5, day=16), prediction(9, 5, day=17)]
        trades = study.build_trades(rows, "morning")
        self.assertEqual(len(trades), 2)
        self.assertNotEqual(trades[0]["date_kst"], trades[1]["date_kst"])

    def test_training_rows_never_enter_the_backtest(self):
        training = {**prediction(9, 0), "split": "train"}
        trades = study.build_trades([training, prediction(9, 5)], "morning")
        self.assertEqual(len(trades), 1)
        self.assertEqual(trades[0]["entry_time"].strftime("%H:%M"), "09:05")

    def test_weekend_rows_are_excluded(self):
        self.assertEqual(study.build_trades([prediction(day=21)], "morning"), [])

    def test_probability_threshold_and_saved_prediction_must_agree(self):
        threshold = {**prediction(), "xgboost_probability_up": "0.5"}
        self.assertEqual(study.build_trades([threshold], "morning")[0]["side"], "LONG")
        for invalid in ({**threshold, "xgboost_prediction": "0"},
                        {**threshold, "xgboost_probability_up": "NaN"},
                        {**threshold, "xgboost_probability_up": "1.01"}):
            with self.subTest(invalid=invalid), self.assertRaises(study.ProfitabilityError):
                study.build_trades([invalid], "morning")

    def test_wrong_contract_or_non_thirty_minute_target_is_rejected(self):
        base = prediction()
        invalid = [
            {**base, "ticker": "MGCG7"},
            {**base, "exit_kst": "2026-11-16T09:40:00+09:00"},
            {**base, "entry_kst": "2026-11-16T09:10:00+09:00"},
        ]
        for row in invalid:
            with self.subTest(row=row), self.assertRaises(study.ProfitabilityError):
                study.build_trades([row], "morning")


class CostCalculationTests(unittest.TestCase):
    def winning_trades(self):
        return study.build_trades([
            prediction(day=16, side="LONG", entry="4000", exit_price="4001"),
            prediction(day=17, side="SHORT", entry="4000", exit_price="3999"),
        ], "morning")

    def test_long_and_short_use_the_same_mgc_multiplier_and_round_trip_cost(self):
        trades = self.winning_trades()
        self.assertEqual([row["gross_pnl_usd"] for row in trades], [D("10"), D("10")])
        metrics = study.trade_metrics(trades, fee_per_side=2, slippage_ticks=1)
        self.assertEqual(metrics["trades"], 2)
        self.assertEqual(metrics["gross_pnl_usd"], D("20"))
        self.assertEqual(metrics["explicit_fee_usd"], D("8"))
        self.assertEqual(metrics["slippage_usd"], D("4"))
        self.assertEqual(metrics["net_pnl_usd"], D("8"))

    def test_adverse_short_move_is_a_loss_before_and_after_cost(self):
        trades = study.build_trades([prediction(side="SHORT", exit_price="4001")], "morning")
        metrics = study.trade_metrics(trades)
        self.assertEqual(metrics["gross_pnl_usd"], D("-10"))
        self.assertEqual(metrics["net_pnl_usd"], D("-16"))
        self.assertEqual(metrics["net_losses"], 1)

    def test_actual_fills_subtract_fees_without_double_counting_slippage(self):
        metrics = study.trade_metrics(self.winning_trades(), fee_per_side=2,
                                      slippage_ticks=99, actual=True)
        self.assertEqual(metrics["gross_pnl_usd"], D("20"))
        self.assertEqual(metrics["explicit_fee_usd"], D("8"))
        self.assertEqual(metrics["slippage_usd"], D("0"))
        self.assertEqual(metrics["net_pnl_usd"], D("12"))

    def test_fees_and_slippage_scale_with_quantity_on_both_sides(self):
        trade = {**self.winning_trades()[0], "quantity": 3, "gross_pnl_usd": D("30")}
        metrics = study.trade_metrics([trade], fee_per_side=2, slippage_ticks=1)
        self.assertEqual(metrics["explicit_fee_usd"], D("12"))
        self.assertEqual(metrics["slippage_usd"], D("6"))
        self.assertEqual(metrics["net_pnl_usd"], D("12"))

    def test_empty_trades_have_no_fabricated_profit_or_win_rate(self):
        metrics = study.trade_metrics([])
        self.assertEqual(metrics["trades"], 0)
        for key in ("gross_pnl_usd", "explicit_fee_usd", "slippage_usd", "net_pnl_usd"):
            self.assertEqual(metrics[key], D("0"))
        for key in ("average_net_usd", "net_win_rate_percent", "profit_factor",
                    "break_even_round_trip_total_cost_usd", "break_even_fee_per_side_after_slippage_usd"):
            self.assertIsNone(metrics[key])

    def test_closed_trade_drawdown_uses_exit_order_and_net_pnl(self):
        first, second = self.winning_trades()
        first = {**first, "gross_pnl_usd": D("10")}
        second = {**second, "gross_pnl_usd": D("-10")}
        metrics = study.trade_metrics([second, first])
        self.assertEqual(metrics["net_pnl_usd"], D("-12"))
        self.assertEqual(metrics["closed_trade_max_drawdown_usd"], D("16"))
        self.assertEqual(metrics["profit_factor"], D("0.25"))

    def test_break_even_cost_is_reported_per_contract_and_per_side(self):
        metrics = study.trade_metrics(self.winning_trades())
        self.assertEqual(metrics["break_even_round_trip_total_cost_usd"], D("10"))
        self.assertEqual(metrics["break_even_fee_per_side_after_slippage_usd"], D("4"))

    def test_negative_cost_assumptions_are_rejected(self):
        trades = self.winning_trades()
        for fee, ticks in ((-1, 1), (2, -1)):
            with self.subTest(fee=fee, ticks=ticks), self.assertRaises(study.ProfitabilityError):
                study.trade_metrics(trades, fee_per_side=fee, slippage_ticks=ticks)


if __name__ == "__main__":
    unittest.main()
