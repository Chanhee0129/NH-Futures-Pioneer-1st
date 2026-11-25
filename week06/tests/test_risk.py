"""과거 봉과 가짜 계좌만 사용하는 6주차 위험관리 검증."""

from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest
from zoneinfo import ZoneInfo

import pandas as pd

from week06.trading.engine import JsonStore, TradingEngine
from week06.trading.risk import build_risk_plan, exit_reason
from week06.trading.run import parser, schedule


KST = ZoneInfo("Asia/Seoul")
MODEL_HASH = "a" * 64
SYMBOL = "MGCZ26"


def decision_at(hour, minute=0):
    return datetime(2026, 11, 25, hour, minute, tzinfo=KST)


def bar_history(decision, high=4003.0, low=3997.0):
    starts = pd.date_range(end=decision - timedelta(minutes=5), periods=13, freq="5min")
    return pd.DataFrame({"start_utc": starts.tz_convert("UTC"), "ticker": SYMBOL,
                         "open": 4000.0, "high": high, "low": low, "close": 4000.0,
                         "volume": 1})


class RiskPlanTests(unittest.TestCase):
    def test_session_multipliers_and_tick_rounding(self):
        examples = [(decision_at(7), "morning", 74, 113), (decision_at(19, 55), "morning", 74, 113),
                    (decision_at(20), "evening", 78, 118), (decision_at(23, 30), "evening", 78, 118)]
        for decision, window, stop, target in examples:
            with self.subTest(decision=decision):
                plan = build_risk_plan(bar_history(decision), decision)
                self.assertEqual({**plan, "atr_ticks": Decimal(plan["atr_ticks"])},
                                 {"window": window, "atr_ticks": Decimal(60), "stop_ticks": stop,
                                  "target_ticks": target})

    def test_true_range_uses_previous_close_and_excludes_open_bar(self):
        decision = decision_at(10)
        bars = bar_history(decision)
        bars.loc[0, ["low", "close"]] = 3990.0
        open_bar = bars.iloc[[-1]].copy()
        open_bar.loc[:, "start_utc"] += timedelta(minutes=5)
        open_bar["high"] = 5000.0
        open_bar["low"] = 3000.0
        bars = pd.concat([bars, open_bar], ignore_index=True)

        plan = build_risk_plan(bars, decision)

        self.assertAlmostEqual(float(plan["atr_ticks"]), 790 / 12)
        self.assertEqual(plan["stop_ticks"], 81)
        self.assertEqual(plan["target_ticks"], 123)

    def test_missing_completed_bar_and_outside_session_fail_closed(self):
        decision = decision_at(10)
        bars = bar_history(decision)
        self.assertIsNone(build_risk_plan(bars.drop(index=4), decision))
        self.assertIsNone(build_risk_plan(bars.iloc[:-1], decision))
        outside = decision_at(6, 55)
        self.assertIsNone(build_risk_plan(bar_history(outside), outside))

    def test_long_and_short_exit_boundaries_use_executable_price(self):
        decision = decision_at(10)
        plan = build_risk_plan(bar_history(decision), decision)
        examples = [
            ("LONG", "3992.7", None),
            ("LONG", "3992.6", "STOP_LOSS"),
            ("LONG", "4011.3", "TAKE_PROFIT"),
            ("SHORT", "4007.3", None),
            ("SHORT", "4007.4", "STOP_LOSS"),
            ("SHORT", "3988.7", "TAKE_PROFIT"),
        ]
        for side, price, expected in examples:
            with self.subTest(side=side, price=price):
                self.assertEqual(exit_reason(plan, side, "4000.0", price), expected)


class ScheduleTests(unittest.TestCase):
    def test_default_end_uses_2330_and_explicit_earlier_end_reserves_30_minutes(self):
        examples = [("23:30", None, decision_at(23, 30), decision_at(23, 50)),
                    ("20:30", "21:00", decision_at(20, 30), decision_at(21))]
        for start_arg, end_arg, decision, end in examples:
            with self.subTest(start=start_arg, end=end_arg):
                options = ["--demo-orders", "--start", start_arg]
                if end_arg is not None:
                    options += ["--end", end_arg]
                args = parser().parse_args(options)
                self.assertEqual(schedule(args, decision - timedelta(minutes=2)), (decision, end, decision, decision))


class OfflineBroker:
    account_tag = "offline-risk-account"

    def __init__(self, now):
        self.now = now
        self.position = 0
        self.orders = []
        self.market_calls = []
        self.bid, self.ask = 3999.9, 4000.1
        self.book_at = None

    def clock(self):
        return self.now

    def get_quote(self):
        return {"symbol": SYMBOL, "last": 4000.0, "connected": True,
                "observed_at": self.now.isoformat(), "received_at": self.now.isoformat(),
                "bid": self.bid, "ask": self.ask,
                "book_received_at": (self.book_at or self.now).isoformat()}

    def snapshot(self, symbol):
        return {"position": self.position, "orders": [dict(order) for order in self.orders]}

    def market(self, side, closing=False):
        if not closing and not self.before_entry_send():
            return {"outcome": "REJECTED"}
        self.market_calls.append((side, closing))
        order_id = str(len(self.orders) + 1)
        self.orders.append({"order_id": order_id, "symbol": SYMBOL, "side": side,
                            "quantity": 1, "filled": 0, "remaining": 1, "status": "ACCEPTED",
                            "average_price": None})
        return {"outcome": "ACK", "order_id": order_id}

    def fill(self, at_price):
        self.orders[-1].update(filled=1, remaining=0, status="FILLED", average_price=at_price)
        self.position += 1 if self.orders[-1]["side"] == "LONG" else -1


class RiskEngineTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.state_path = Path(temporary.name) / "state.json"
        self.broker = OfflineBroker(decision_at(10))
        self.restart(decision_at(7), decision_at(12))

    def restart(self, start, end):
        if hasattr(self, "store"):
            self.store.close()
        self.store = JsonStore(self.state_path)
        self.addCleanup(self.store.close)
        self.engine = TradingEngine(self.broker, self.store, model_hash=MODEL_HASH,
                                    enable_orders=True, start_at=start, end_at=end,
                                    clock=self.broker.clock, poll_interval=0)
        return self.engine

    def signal(self, at, bars=None, side="LONG"):
        plan = build_risk_plan(bar_history(at) if bars is None else bars, at)
        return self.submit_signal(at, plan, side)

    def submit_signal(self, at, plan, side="LONG"):
        self.broker.now = at + timedelta(seconds=3)
        return self.engine.tick(self.broker.now, {
            "decision_id": at.isoformat(), "bar_start": (at - timedelta(minutes=5)).isoformat(),
            "decision_at": at.isoformat(), "generated_at": self.broker.now.isoformat(),
            "side": side, "probability_up": .75 if side == "LONG" else .25,
            "model_hash": MODEL_HASH, "risk_plan": plan,
        })

    def fill(self, at, price):
        self.broker.fill(price)
        self.broker.now = at
        return self.engine.tick(at)

    def enter(self, at):
        self.signal(at)
        self.assertEqual(self.broker.market_calls, [("LONG", False)])
        self.fill(at + timedelta(seconds=4), 4000.0)
        self.assertEqual(self.engine.state["position"], 1)

    def test_high_atr_plan_can_submit_entry(self):
        decision = decision_at(10)
        status = self.signal(decision, bar_history(decision, high=4020.0))
        self.assertEqual(status, "ENTRY_ACKNOWLEDGED_NOT_FILLED")
        self.assertEqual(self.broker.market_calls, [("LONG", False)])
        self.assertEqual(self.engine.state["entry_signal"]["risk_plan"]["stop_ticks"], 282)

    def test_missing_or_invalid_atr_plan_prevents_submission(self):
        missing = decision_at(10)
        self.assertEqual(self.signal(missing, bar_history(missing).drop(index=4)), "RISK_PLAN_UNAVAILABLE")
        malformed = decision_at(10, 5)
        bad_plan = {**build_risk_plan(bar_history(malformed), malformed), "target_ticks": 0}
        self.assertEqual(self.submit_signal(malformed, bad_plan), "RISK_PLAN_UNAVAILABLE")
        self.assertEqual(self.broker.market_calls, [])

    def test_risk_exit_ignores_old_book_and_remains_latched_on_restart(self):
        decision = decision_at(10)
        self.enter(decision)
        at = decision + timedelta(minutes=1)
        self.broker.now = at
        self.broker.bid, self.broker.ask = 3992.6, 3992.7
        self.broker.book_at = at - timedelta(seconds=60)
        self.assertFalse(self.engine.watch_risk(at))
        self.assertEqual(self.broker.market_calls, [("LONG", False)])
        self.broker.book_at = at
        self.assertTrue(self.engine.watch_risk(at))

        self.broker.bid, self.broker.ask = 3999.9, 4000.1
        self.restart(decision_at(9), decision_at(12))
        self.engine.tick(at)
        self.assertEqual(self.broker.market_calls, [("LONG", False), ("SHORT", True)])
        self.assertEqual(self.engine.state["pending"]["reason"], "STOP_LOSS")
        self.engine.tick(at)
        self.assertEqual(len(self.broker.market_calls), 2)

    def test_restart_manages_hold_with_legacy_atr_plan(self):
        decision = decision_at(10)
        self.enter(decision)
        self.engine.state["entry_signal"]["risk_plan"].update(planned_loss_usd=80, trade_limit_usd=104)
        self.store.save(self.engine.state)
        self.restart(decision_at(9), decision_at(12))

        self.broker.now = decision + timedelta(minutes=1)
        self.broker.bid, self.broker.ask = 4011.3, 4011.4
        self.assertTrue(self.engine.watch_risk(self.broker.now))
        self.engine.tick(self.broker.now)
        self.assertEqual(self.engine.state["pending"]["reason"], "TAKE_PROFIT")
        self.assertEqual(self.broker.market_calls, [("LONG", False), ("SHORT", True)])

    def test_evening_entry_allowed_after_recorded_morning_loss_and_restart(self):
        decision = decision_at(10)
        self.enter(decision)
        at = decision + timedelta(minutes=1)
        self.broker.now = at
        self.broker.bid, self.broker.ask = 3970.0, 3970.1
        self.assertTrue(self.engine.watch_risk(at))
        self.engine.tick(at)
        self.fill(at + timedelta(seconds=1), 3970.0)
        self.assertEqual(self.engine.state["position"], 0)
        self.assertEqual(self.engine.state["last_trade"]["gross_pnl_usd"], -300)

        self.broker.bid, self.broker.ask = 3999.9, 4000.1
        self.restart(decision_at(21), decision_at(23, 50))
        self.assertEqual(self.signal(decision_at(21)), "ENTRY_ACKNOWLEDGED_NOT_FILLED")
        self.assertEqual(self.broker.market_calls, [("LONG", False), ("SHORT", True), ("LONG", False)])

    def test_time_exit_remains_available_without_a_fresh_book(self):
        decision = decision_at(10)
        self.enter(decision)
        due = decision + timedelta(minutes=30)
        self.broker.now = due
        self.broker.book_at = decision

        self.engine.tick(due)

        self.assertEqual(self.broker.market_calls, [("LONG", False), ("SHORT", True)])
        self.assertEqual(self.engine.state["pending"]["reason"], "TIME_EXIT")

    def test_order_at_2030_uses_an_earlier_explicit_end(self):
        decision, end = decision_at(20, 30), decision_at(21)
        self.restart(decision, end)
        self.enter(decision)
        self.assertEqual(datetime.fromisoformat(self.engine.state["exit_due"]), end)
        self.assertEqual(self.engine.state["entry_signal"]["risk_plan"]["window"], "evening")

    def test_earliest_order_boundary_is_0700(self):
        self.assertEqual(self.signal(decision_at(6, 55)), "OUTSIDE_ENTRY_WINDOW")
        self.assertEqual(self.broker.market_calls, [])
        self.enter(decision_at(7))

    def test_last_order_at_2330_is_closed_at_2350(self):
        decision, end = decision_at(23, 30), decision_at(23, 50)
        self.restart(decision, end)
        self.enter(decision)
        self.assertEqual(datetime.fromisoformat(self.engine.state["exit_due"]), end)

        self.broker.now = end
        self.engine.tick(end)
        self.assertEqual(self.broker.market_calls, [("LONG", False), ("SHORT", True)])
        self.assertEqual(self.engine.state["pending"]["reason"], "TIME_EXIT")

    def test_after_2330_cannot_submit_entry(self):
        self.restart(decision_at(21), decision_at(23, 50))
        self.assertEqual(self.signal(decision_at(23, 35)), "OUTSIDE_ENTRY_WINDOW")
        self.assertEqual(self.broker.market_calls, [])

    def test_unknown_manual_close_pnl_allows_next_entry_when_flat(self):
        decision = decision_at(10)
        self.enter(decision)
        self.broker.position = 0
        self.broker.now = decision + timedelta(minutes=1)
        self.engine.tick(self.broker.now)

        status = self.signal(decision_at(10, 5))

        self.assertEqual(status, "ENTRY_ACKNOWLEDGED_NOT_FILLED")
        self.assertEqual(self.broker.market_calls, [("LONG", False), ("LONG", False)])


if __name__ == "__main__":
    unittest.main()
