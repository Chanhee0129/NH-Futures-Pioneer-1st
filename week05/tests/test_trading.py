"""실제 접속·주문·학습 없이 자동매매의 상태 전이와 입력을 검증한다."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

import pandas as pd
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
sys.path.insert(0, str(ROOT / "models" / "code"))

from week05.trading.engine import JsonStore, TradingEngine
from week05.trading.model import (
    DataNotReady, FrozenModel, ModelError, completed_bars, volume_baseline,
)
from week05.trading import nh
from week05.trading import run as runner


UTC = timezone.utc
KST = ZoneInfo("Asia/Seoul")
MODEL_HASH = "a" * 64
SYMBOL = "MGCZ26"


def moment(hour=10, minute=0, second=0):
    return datetime(2026, 11, 19, hour, minute, second, tzinfo=KST).astimezone(UTC)


def signal(decision, *, generated=None, side="LONG", model_hash=MODEL_HASH):
    return {
        "decision_id": decision.isoformat(),
        "bar_start": (decision - timedelta(minutes=5)).isoformat(),
        "decision_at": decision.isoformat(),
        "generated_at": (generated or decision + timedelta(seconds=3)).isoformat(),
        "side": side,
        "probability_up": 0.75 if side == "LONG" else 0.25,
        "reference_price": 4000.0,
        "features": {"return_5m": 0.001},
        "model_hash": model_hash,
    }


class FakeBroker:
    """주문 접수와 체결을 별도로 제어하는 메모리 중개사."""

    account_tag = "offline-demo-account"

    def __init__(self, now):
        self.now = now
        self.position = 0
        self.orders = []
        self.market_calls = []
        self.cancel_calls = []
        self.market_outcome = "ACK"
        self.cancel_outcome = "ACK"
        self.confirm_cancel = True
        self.before_market = None
        self.snapshot_error = None
        self.connected = True

    def clock(self):
        return self.now

    def get_quote(self):
        return {"symbol": SYMBOL, "last": 4000.0, "observed_at": self.now.isoformat(),
                "received_at": self.now.isoformat(), "connected": self.connected}

    def snapshot(self, symbol):
        if self.snapshot_error is not None:
            raise self.snapshot_error
        return {"position": self.position, "orders": deepcopy(self.orders)}

    def market(self, side, closing=False):
        if self.before_market is not None:
            self.before_market()
        self.market_calls.append((side, closing))
        order_id = str(len(self.market_calls)) if self.market_outcome == "ACK" else None
        if order_id is not None:
            self.orders.append({"order_id": order_id, "symbol": SYMBOL, "side": side,
                                "quantity": 1, "filled": 0, "remaining": 1,
                                "cancelled": False, "status": "ACCEPTED",
                                "average_price": None, "_closing": closing})
        return {"outcome": self.market_outcome, "order_id": order_id, "code": "OFFLINE"}

    def cancel(self, order):
        self.cancel_calls.append(order["order_id"])
        if self.confirm_cancel and self.cancel_outcome == "ACK":
            for candidate in self.orders:
                if candidate["order_id"] == order["order_id"]:
                    candidate.update(cancelled=True, remaining=0, status="CANCELLED")
        return {"outcome": self.cancel_outcome, "order_id": order["order_id"], "code": "OFFLINE"}

    def fill(self, order_id=None):
        order = self.orders[-1] if order_id is None else next(
            row for row in self.orders if row["order_id"] == order_id)
        order.update(filled=1, remaining=0, status="FILLED", average_price=4000.0)
        self.position = 0 if order["_closing"] else (1 if order["side"] == "LONG" else -1)


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.state_path = Path(self.temporary.name) / "state.json"
        self.store = None
        self.engine = None

    def tearDown(self):
        if self.store is not None:
            self.store.close()
        self.temporary.cleanup()

    def boot(self, decision=None, *, end_at=None, enabled=True):
        self.decision = decision or moment()
        self.broker = FakeBroker(self.decision - timedelta(seconds=1))
        self.store = JsonStore(self.state_path)
        self.engine = TradingEngine(
            self.broker, self.store, model_hash=MODEL_HASH, enable_orders=enabled,
            start_at=self.decision - timedelta(hours=1),
            end_at=end_at or self.decision + timedelta(hours=2),
            clock=self.broker.clock, poll_interval=0)
        self.engine.tick(self.broker.now)
        return self.engine

    def tick(self, at, candidate=None):
        self.broker.now = at
        return self.engine.tick(at, candidate)

    def enter(self, decision=None):
        decision = decision or self.decision
        self.tick(decision + timedelta(seconds=3), signal(decision))

    def hold(self, decision=None):
        self.enter(decision)
        self.assertEqual(len(self.broker.market_calls), 1)
        self.broker.fill()
        self.tick((decision or self.decision) + timedelta(seconds=4))
        self.assertEqual(self.engine.state["position"], 1)

    def test_intent_is_durable_before_market_submission(self):
        self.boot()
        recorded = []

        def inspect_durable_state():
            document = self.store.load()
            recorded.append(deepcopy(document))
            self.assertIsNotNone(document.get("pending"))

        self.broker.before_market = inspect_durable_state
        self.enter()
        self.assertEqual(len(recorded), 1)

    def test_acknowledgement_does_not_mean_fill(self):
        self.boot()
        self.enter()
        self.assertEqual(self.engine.state["position"], 0)
        self.assertEqual(self.engine.state["phase"], "ENTRY_PENDING")
        self.tick(self.decision + timedelta(seconds=4))
        self.assertEqual(self.engine.state["position"], 0)
        self.broker.fill()
        self.tick(self.decision + timedelta(seconds=5))
        self.assertEqual(self.engine.state["position"], 1)
        self.assertEqual(self.engine.state["phase"], "HOLDING")

    def test_duplicate_bar_submits_once(self):
        self.boot()
        candidate = signal(self.decision)
        for seconds in (3, 4, 5, 6):
            self.tick(self.decision + timedelta(seconds=seconds), candidate)
        self.assertEqual(self.broker.market_calls, [("LONG", False)])

    def test_rejected_entry_does_not_retry_same_bar(self):
        self.boot()
        self.broker.market_outcome = "REJECTED"
        self.enter()
        self.tick(self.decision + timedelta(seconds=4), signal(self.decision))
        self.assertEqual(len(self.broker.market_calls), 1)

    def test_unknown_submission_never_resends(self):
        self.boot()
        self.broker.market_outcome = "UNKNOWN"
        self.enter()
        self.tick(self.decision + timedelta(seconds=14), signal(self.decision))
        later = self.decision + timedelta(minutes=5)
        self.tick(later + timedelta(seconds=3), signal(later))
        self.assertEqual(len(self.broker.market_calls), 1)
        self.assertFalse(self.engine.shutdown(self.broker.now))

    def test_known_unfilled_order_is_cancelled_once_after_ten_seconds(self):
        self.boot()
        self.broker.confirm_cancel = False
        self.enter()
        self.tick(self.decision + timedelta(seconds=12))
        self.assertEqual(self.broker.cancel_calls, [])
        self.tick(self.decision + timedelta(seconds=13))
        self.tick(self.decision + timedelta(seconds=14))
        self.tick(self.decision + timedelta(seconds=15))
        self.assertEqual(self.broker.cancel_calls, ["1"])
        self.assertEqual(len(self.broker.market_calls), 1)

    def test_fill_history_and_position_must_agree(self):
        self.boot()
        self.enter()
        self.broker.position = 1
        self.tick(self.decision + timedelta(seconds=4))
        self.assertNotEqual(self.engine.state["phase"], "HOLDING")
        self.assertEqual(len(self.broker.market_calls), 1)

    def test_position_and_filled_history_confirm_entry(self):
        self.boot()
        self.hold()
        self.assertEqual(self.engine.state["phase"], "HOLDING")
        self.assertEqual(datetime.fromisoformat(self.engine.state["exit_due"]),
                         self.decision + timedelta(minutes=30))

    def test_restart_preserves_original_exit_deadline(self):
        self.boot()
        self.hold()
        expected = self.engine.state["exit_due"]
        self.store.close()
        self.store = JsonStore(self.state_path)
        self.broker.now = self.decision + timedelta(minutes=20)
        self.engine = TradingEngine(
            self.broker, self.store, model_hash=MODEL_HASH, enable_orders=True,
            start_at=self.decision - timedelta(hours=1), end_at=self.decision + timedelta(hours=2),
            clock=self.broker.clock, poll_interval=0)
        self.tick(self.broker.now)
        self.assertEqual(self.engine.state["exit_due"], expected)
        self.tick(self.decision + timedelta(minutes=30))
        self.assertEqual(self.broker.market_calls, [("LONG", False), ("SHORT", True)])

    def test_manual_close_synchronizes_without_an_extra_exit_order(self):
        self.boot()
        self.hold()
        self.broker.position = 0
        self.tick(self.decision + timedelta(minutes=1))
        self.assertEqual(self.engine.state["position"], 0)
        self.assertEqual(len(self.broker.market_calls), 1)
        self.tick(self.decision + timedelta(minutes=1, seconds=1), signal(self.decision))
        self.assertEqual(len(self.broker.market_calls), 1)

    def test_manual_flat_with_live_exit_cancels_before_new_entry(self):
        self.boot()
        self.hold()
        due = self.decision + timedelta(minutes=30)
        self.tick(due)
        self.broker.position = 0
        self.tick(due + timedelta(seconds=1), signal(due, generated=due + timedelta(seconds=1)))
        self.assertEqual(self.broker.cancel_calls, ["2"])
        self.assertEqual(len(self.broker.market_calls), 2)
        self.tick(due + timedelta(seconds=2), signal(due, generated=due + timedelta(seconds=1)))
        self.assertEqual(len(self.broker.market_calls), 2)

    def test_holding_consumes_new_signal(self):
        self.boot()
        self.hold()
        new_decision = self.decision + timedelta(minutes=5)
        self.tick(new_decision + timedelta(seconds=3), signal(new_decision, side="SHORT"))
        self.assertEqual(self.broker.market_calls, [("LONG", False)])

    def test_foreign_position_or_open_order_blocks_entries(self):
        for external in ("position", "order"):
            with self.subTest(external=external):
                if self.store is not None:
                    self.store.close()
                self.state_path = Path(self.temporary.name) / (external + ".json")
                self.boot()
                if external == "position":
                    self.broker.position = 1
                else:
                    self.broker.orders.append({"order_id": "external", "symbol": SYMBOL,
                                               "side": "LONG", "quantity": 1, "filled": 0,
                                               "remaining": 1, "cancelled": False,
                                               "status": "ACCEPTED", "average_price": None})
                self.enter()
                self.assertEqual(self.broker.market_calls, [])

    def test_unknown_ack_with_order_id_does_not_cancel_after_timeout(self):
        self.boot()
        original = self.broker.market

        def unknown_ack(side, closing=False):
            ack = original(side, closing)
            return {**ack, "outcome": "UNKNOWN"}

        self.broker.market = unknown_ack
        self.enter()
        self.tick(self.decision + timedelta(seconds=14))
        self.assertEqual(len(self.broker.market_calls), 1)
        self.assertEqual(self.broker.cancel_calls, [])
        self.assertFalse(self.engine.shutdown(self.broker.now))

    def test_foreign_unknown_order_with_zero_remaining_blocks_entry(self):
        self.boot()
        self.broker.orders.append({"order_id": "external", "symbol": SYMBOL, "side": "LONG",
                                   "quantity": 1, "filled": 0, "remaining": 0,
                                   "cancelled": False, "status": "UNKNOWN", "average_price": None})
        self.enter()
        self.assertEqual(self.broker.market_calls, [])
        self.assertTrue(self.engine.state["halted"])

    def test_write_forbidden_survives_restart_and_model_change(self):
        self.boot()
        self.hold()
        self.broker.account_tag = "different-offline-account"
        self.tick(self.decision + timedelta(minutes=1))
        self.assertTrue(self.engine.state["halted"])
        self.assertTrue(self.engine.state["write_forbidden"])
        original_reason = self.engine.state["halt_reason"]
        self.store.close()
        self.store = JsonStore(self.state_path)
        self.broker.account_tag = "offline-demo-account"
        self.broker.now = self.decision + timedelta(minutes=31)
        self.engine = TradingEngine(
            self.broker, self.store, model_hash="b" * 64, enable_orders=True,
            start_at=self.decision - timedelta(hours=1), end_at=self.decision + timedelta(hours=2),
            clock=self.broker.clock, poll_interval=0)
        self.assertTrue(self.engine.state["write_forbidden"])
        self.assertEqual(self.engine.state["halt_reason"], original_reason)
        self.assertFalse(self.engine.shutdown(self.broker.now))
        self.assertEqual(self.broker.market_calls, [("LONG", False)])
        self.assertEqual(self.broker.cancel_calls, [])

    def test_stale_signal_and_wrong_model_are_rejected(self):
        self.boot()
        self.tick(self.decision + timedelta(seconds=16), signal(self.decision))
        next_decision = self.decision + timedelta(minutes=5)
        self.tick(next_decision + timedelta(seconds=3), signal(next_decision, model_hash="b" * 64))
        self.assertEqual(self.broker.market_calls, [])

    def delay_snapshot(self, seconds=2):
        original = self.broker.snapshot

        def delayed(symbol):
            self.broker.now += timedelta(seconds=seconds)
            return original(symbol)

        self.broker.snapshot = delayed

    def test_snapshot_latency_does_not_misclassify_fresh_stream_quote_as_future(self):
        self.boot()
        self.delay_snapshot()
        self.tick(self.decision + timedelta(seconds=3), signal(self.decision))
        self.assertEqual(self.broker.now, self.decision + timedelta(seconds=5))
        self.assertEqual(self.broker.market_calls, [("LONG", False)])
        self.assertEqual(self.engine.state["phase"], "ENTRY_PENDING")

    def test_quote_snapshot_latency_does_not_treat_concurrent_trade_as_future(self):
        self.boot()
        original = self.broker.get_quote

        def freshly_received_quote():
            self.broker.now += timedelta(milliseconds=1)
            return original()

        self.broker.get_quote = freshly_received_quote
        self.tick(self.decision + timedelta(seconds=3), signal(self.decision))
        self.assertEqual(self.broker.market_calls, [("LONG", False)])
        self.assertEqual(self.engine.state["phase"], "ENTRY_PENDING")

    def test_snapshot_latency_expiring_signal_still_blocks_entry(self):
        self.boot()
        self.delay_snapshot()
        at = self.decision + timedelta(seconds=14)
        self.tick(at, signal(self.decision, generated=at))
        self.assertEqual(self.broker.now, self.decision + timedelta(seconds=16))
        self.assertEqual(self.broker.market_calls, [])
        self.assertEqual(self.engine.state["last_status"], "STALE_SIGNAL")

    def test_snapshot_latency_does_not_allow_genuinely_stale_quote(self):
        self.boot()
        self.delay_snapshot()

        def old_quote():
            old = self.broker.now - timedelta(seconds=16)
            return {"symbol": SYMBOL, "last": 4000.0, "observed_at": old.isoformat(),
                    "received_at": old.isoformat(), "connected": True}

        self.broker.get_quote = old_quote
        self.tick(self.decision + timedelta(seconds=3), signal(self.decision))
        self.assertEqual(self.broker.market_calls, [])
        self.assertEqual(self.engine.state["last_status"], "STALE_QUOTE")

    def test_snapshot_latency_does_not_allow_genuinely_future_quote(self):
        self.boot()
        self.delay_snapshot()

        def future_quote():
            future = self.broker.now + timedelta(seconds=1)
            return {"symbol": SYMBOL, "last": 4000.0, "observed_at": future.isoformat(),
                    "received_at": future.isoformat(), "connected": True}

        self.broker.get_quote = future_quote
        self.tick(self.decision + timedelta(seconds=3), signal(self.decision))
        self.assertEqual(self.broker.market_calls, [])
        self.assertEqual(self.engine.state["last_status"], "STALE_QUOTE")

    def test_last_decision_accepts_grace_and_exits_at_2350(self):
        last = moment(23, 20)
        self.boot(last, end_at=last + timedelta(hours=2))
        self.hold(last)
        self.assertEqual(datetime.fromisoformat(self.engine.state["exit_due"]), moment(23, 50))
        self.tick(moment(23, 50))
        self.assertEqual(self.broker.market_calls, [("LONG", False), ("SHORT", True)])

    def test_after_last_decision_no_new_entry(self):
        after = moment(23, 25)
        self.boot(after, end_at=after + timedelta(hours=1))
        self.enter(after)
        self.assertEqual(self.broker.market_calls, [])

    def test_last_decision_accepts_exactly_fifteen_second_grace(self):
        last = moment(23, 20)
        self.boot(last, end_at=last + timedelta(hours=1))
        at = last + timedelta(seconds=15)
        self.tick(at, signal(last, generated=at))
        self.assertEqual(self.broker.market_calls, [("LONG", False)])

    def test_before_seven_am_no_entry(self):
        before = moment(6, 55)
        self.boot(before)
        self.enter(before)
        self.assertEqual(self.broker.market_calls, [])

    def test_shutdown_closes_position_without_waiting_for_model_or_stream(self):
        self.boot()
        self.hold()
        self.broker.connected = False
        self.broker.now = self.decision + timedelta(minutes=1)
        self.assertFalse(self.engine.shutdown(self.broker.now))
        self.assertEqual(self.broker.market_calls[-1], ("SHORT", True))
        self.broker.fill()
        self.broker.now += timedelta(seconds=1)
        self.assertTrue(self.engine.shutdown(self.broker.now))

    def test_snapshot_failure_cannot_claim_completion(self):
        self.boot()
        self.broker.snapshot_error = RuntimeError("offline snapshot unavailable")
        self.assertFalse(self.engine.shutdown(self.broker.now))

    def test_disabled_orders_do_not_submit(self):
        self.boot(enabled=False)
        self.enter()
        self.assertEqual(self.broker.market_calls, [])

    def test_runtime_end_requires_full_thirty_minute_entry_horizon(self):
        end = moment(10, 12)
        self.boot(end_at=end)
        self.enter()
        self.assertEqual(self.broker.market_calls, [])


class ModelInputTests(unittest.TestCase):
    def setUp(self):
        starts = pd.date_range("2026-11-19 00:00", periods=105, freq="5min", tz="UTC")
        close = 4000.0 + np.arange(len(starts)) * 0.1
        self.bars = pd.DataFrame({
            "start_utc": starts, "ticker": SYMBOL, "open": close - 0.05,
            "high": close + 0.5, "low": close - 0.5, "close": close, "volume": 20,
            "interval_minutes": 5,
        })
        self.latest = starts[-1]
        self.now = (self.latest + pd.Timedelta(minutes=5, seconds=3)).to_pydatetime()
        days = pd.bdate_range(end=self.latest.normalize() - pd.Timedelta(days=1), periods=25)
        self.history = pd.DataFrame({
            "start_utc": days + (self.latest - self.latest.normalize()),
            "ticker": "MGCZ6", "volume": 10,
        })

    def frozen(self, probability=0.75):
        frozen = FrozenModel.__new__(FrozenModel)
        frozen.symbol = SYMBOL
        frozen.model_hash = MODEL_HASH
        frozen.threshold = 0.5
        frozen._volume_history = self.history
        frozen._model = Mock()
        frozen._model.predict_proba.return_value = np.array([[1 - probability, probability]])
        return frozen

    def test_unfinished_bar_cannot_change_features(self):
        frozen = self.frozen()
        expected = frozen.predict(self.bars, self.now)
        forming = self.bars.iloc[[-1]].copy()
        forming["start_utc"] += pd.Timedelta(minutes=5)
        forming[["open", "high", "low", "close"]] = [20000.0, 20001.0, 19999.0, 20000.5]
        forming["volume"] = 1_000_000
        actual = frozen.predict(pd.concat([self.bars, forming], ignore_index=True), self.now)
        self.assertEqual(actual["features"], expected["features"])
        self.assertEqual(actual["decision_id"], expected["decision_id"])
        frozen._model.fit.assert_not_called()

    def test_complete_bar_waits_two_seconds(self):
        early = (self.latest + pd.Timedelta(minutes=5, seconds=1)).to_pydatetime()
        self.assertEqual(completed_bars(self.bars, early)["start_utc"].iloc[-1],
                         self.latest - pd.Timedelta(minutes=5))
        self.assertEqual(completed_bars(self.bars, self.now)["start_utc"].iloc[-1], self.latest)

    def test_missing_latest_or_naive_time_is_rejected(self):
        with self.assertRaises(DataNotReady):
            completed_bars(self.bars.iloc[:-1], self.now)
        with self.assertRaises(DataNotReady):
            completed_bars(self.bars, self.now.replace(tzinfo=None))

    def test_duplicate_values_are_idempotent_but_conflicts_fail(self):
        identical = pd.concat([self.bars, self.bars.iloc[[-1]]], ignore_index=True)
        self.assertEqual(len(completed_bars(identical, self.now)), len(self.bars))
        identical.loc[len(identical) - 1, "volume"] = 999
        with self.assertRaises(DataNotReady):
            completed_bars(identical, self.now)

    def test_unknown_gap_requires_new_warmup(self):
        gapped = self.bars.drop(index=50).reset_index(drop=True)
        frozen = self.frozen()
        with self.assertRaises(DataNotReady):
            frozen.predict(gapped, self.now)
        frozen._model.predict_proba.assert_not_called()

    def test_at_least_101_price_bars_are_required(self):
        frozen = self.frozen()
        with self.assertRaises(DataNotReady):
            frozen.predict(self.bars.iloc[-100:].reset_index(drop=True), self.now)
        frozen._model.predict_proba.assert_not_called()

    def test_relative_volume_uses_only_last_twenty_prior_weekdays(self):
        history = self.history.copy()
        history["volume"] = np.arange(1, len(history) + 1)
        contaminated = pd.concat([
            history,
            pd.DataFrame({"start_utc": [self.latest, self.latest + pd.Timedelta(days=1)],
                          "ticker": ["MGCZ6", "MGCZ6"], "volume": [1_000_000, 1_000_000]}),
        ], ignore_index=True)
        mean, count = volume_baseline(contaminated, self.bars, self.latest)
        self.assertEqual(count, 20)
        self.assertAlmostEqual(mean, float(np.arange(6, 26).mean()))

    def test_relative_volume_requires_five_prior_matching_slots(self):
        with self.assertRaises(DataNotReady):
            volume_baseline(self.history.iloc[-4:], self.bars, self.latest)

    def test_prediction_schema_and_threshold_use_frozen_model(self):
        for probability, side in ((0.5, "LONG"), (0.499, "SHORT")):
            with self.subTest(probability=probability):
                frozen = self.frozen(probability)
                result = frozen.predict(self.bars, self.now)
                self.assertEqual(result["side"], side)
                self.assertEqual(result["model_hash"], MODEL_HASH)
                self.assertEqual(result["bar_start"], self.latest.isoformat())
                self.assertAlmostEqual(result["features"]["relative_volume"], 2.0)
                inputs = frozen._model.predict_proba.call_args.args[0]
                self.assertEqual(tuple(inputs.columns), tuple(result["features"]))
                self.assertTrue(np.isfinite(inputs.to_numpy()).all())

    def test_nonfinite_model_probability_is_rejected(self):
        frozen = self.frozen(float("nan"))
        with self.assertRaises(ModelError):
            frozen.predict(self.bars, self.now)

    def test_selection_cannot_substitute_another_model(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "models").mkdir()
            (root / "models" / "selected_model.json").write_text(
                json.dumps({"type": "logistic", "symbol": SYMBOL, "threshold": 0.5}),
                encoding="utf-8")
            with self.assertRaises(ModelError):
                FrozenModel(root)


def raw_bar(clock="095500", **changes):
    row = {"occurs1_ref_dt": "20261119", "occurs1_exch_tm": clock,
           "occurs1_sym": SYMBOL, "occurs1_open_pric": "4,000.0",
           "occurs1_high_pric": "4001", "occurs1_low_pric": "3999",
           "occurs1_close_pric": "4000.5", "occurs1_cum_trd_qty": "20"}
    return {**row, **changes}


def raw_order(**changes):
    row = {"occurs1_ord_no": "000123", "occurs1_sym": SYMBOL,
           "occurs1_trd_tp": "1", "occurs1_ord_qty": "1", "occurs1_exec_qty": "0",
           "occurs1_ord_rem_qty": "1", "occurs1_cxl_qty": "0", "occurs1_ord_sts": "1"}
    return {**row, **changes}


class BrokerOfflineTests(unittest.TestCase):
    def setUp(self):
        self.environment = {"NH_ENV": "DEMO", "NH_DEMO_OVERSEAS_APP_KEY": "offline-key",
                            "NH_DEMO_OVERSEAS_APP_SECRET": "offline-secret"}
        self.environment_patch = patch.object(nh, "_read_env", return_value=self.environment.copy())
        self.environment_mock = self.environment_patch.start()
        self.addCleanup(self.environment_patch.stop)
        self.sleep_patch = patch.object(nh.time, "sleep")
        self.sleep_mock = self.sleep_patch.start()
        self.addCleanup(self.sleep_patch.stop)
        network_guard = patch.object(nh.requests.sessions.Session, "request",
                                     side_effect=AssertionError("실제 네트워크 호출 금지"))
        network_guard.start()
        self.addCleanup(network_guard.stop)
        self.session = Mock()
        self.response = Mock(status_code=200)
        self.response.json.return_value = {"err_cd": "00000", "ord_no": "123"}
        self.session.request.return_value = self.response

    def broker(self, enabled=False):
        broker = nh.DemoBroker(ROOT, enable_orders=enabled, session=self.session)
        broker.clock = lambda: moment(10, 0, 3)
        broker._token = "offline-token"
        return broker

    def test_bars_use_kst_start_and_exclude_forming_bar(self):
        frame = nh.parse_bars([raw_bar("100000"), raw_bar()], now=moment(10, 0, 3))
        self.assertEqual(len(frame), 1)
        self.assertEqual(frame["start_utc"].iloc[0].to_pydatetime(), moment(9, 55))
        self.assertEqual(frame["ticker"].iloc[0], "MGCZ6")
        self.assertEqual(frame["close"].iloc[0], 4000.5)

    def test_bars_reject_conflicts_wrong_symbol_and_nonfive_minute_time(self):
        invalid = [
            [raw_bar(), raw_bar(occurs1_close_pric="4000.75")],
            [raw_bar(occurs1_sym="MGCJ27")],
            [raw_bar("095600")],
        ]
        for rows in invalid:
            with self.subTest(rows=rows), self.assertRaises(nh.BrokerError):
                nh.parse_bars(rows, now=moment(10, 0, 3))

    def test_order_acceptance_is_not_reported_as_fill(self):
        order = nh.normalize_order(raw_order())
        self.assertEqual(order["order_id"], "123")
        self.assertEqual(order["filled"], 0)
        self.assertEqual(order["remaining"], 1)
        self.assertEqual(order["status"], "ACCEPTED")
        filled = nh.normalize_order(raw_order(occurs1_exec_qty="1", occurs1_ord_rem_qty="0",
                                              occurs1_ord_sts="6", occurs1_ord_avg_pric="4000.5"))
        self.assertEqual(filled["status"], "FILLED")
        self.assertEqual(filled["average_price"], 4000.5)

    def test_order_quantity_inconsistency_is_rejected(self):
        with self.assertRaises(nh.BrokerError):
            nh.normalize_order(raw_order(occurs1_exec_qty="1", occurs1_ord_rem_qty="1"))

    def test_orders_require_explicit_enablement(self):
        broker = self.broker()
        with self.assertRaises(nh.BrokerError):
            broker.market("LONG")
        self.session.request.assert_not_called()

    def test_live_environment_is_rejected_before_any_request(self):
        self.environment_mock.return_value = {**self.environment, "NH_ENV": "LIVE"}
        with self.assertRaises(nh.BrokerError):
            self.broker(enabled=True)
        self.session.request.assert_not_called()

    def test_market_payload_is_one_contract_native_market_order(self):
        broker = self.broker(enabled=True)
        self.response.json.return_value = {"err_cd": "00000", "new_buy_ord_psb_qty": "1",
                                           "ord_no": "123"}
        result = broker.market("LONG")
        self.assertEqual(result["outcome"], "ACK")
        self.assertEqual(self.session.request.call_count, 2)
        first, second = self.session.request.call_args_list
        self.assertTrue(first.args[1].endswith("/orderable-quantity"))
        self.assertEqual(second.args[0], "POST")
        self.assertEqual(second.args[1], nh.HOST + "/trade/v1/overseas/order")
        body = second.kwargs["json"]
        self.assertEqual((body["sym"], body["ord_qty"], body["glb_ord_tp_cd"], body["ord_pric"]),
                         (SYMBOL, "1", "1", "0"))
        self.assertFalse(second.kwargs["allow_redirects"])

    def test_timeout_order_is_unknown_and_never_retried(self):
        broker = self.broker(enabled=True)
        self.session.request.side_effect = RuntimeError("offline timeout")
        result = broker.market("SHORT", closing=True)
        self.assertEqual(result["outcome"], "UNKNOWN")
        self.session.request.assert_called_once()

    def test_no_orderable_contract_prevents_order_submission(self):
        broker = self.broker(enabled=True)
        self.response.json.return_value = {"err_cd": "00000", "new_buy_ord_psb_qty": "0"}
        result = broker.market("LONG")
        self.assertEqual(result["outcome"], "REJECTED")
        self.session.request.assert_called_once()
        self.assertTrue(self.session.request.call_args.args[1].endswith("/orderable-quantity"))

    def test_unauthorized_order_does_not_refresh_and_retry(self):
        broker = self.broker(enabled=True)
        self.response.status_code = 401
        self.response.json.return_value = {"errorCode": "TOKEN_EXPIRED"}
        result = broker.market("SHORT", closing=True)
        self.assertEqual(result["outcome"], "UNKNOWN")
        self.session.request.assert_called_once()

    def test_chart_request_uses_native_five_minute_interval(self):
        broker = self.broker()
        self.response.json.return_value = {"Occurs1": [raw_bar()], "nrec": "1", "nxt_key": ""}
        frame = broker.fetch_bars(now=moment(10, 0, 3))
        self.assertEqual(len(frame), 1)
        call = self.session.request.call_args
        self.assertEqual(call.args[1], nh.HOST + "/trade/v1/overseas/chart-minute")
        self.assertEqual(call.kwargs["json"]["dcnt"], "5")
        self.assertEqual(call.kwargs["json"]["sym"], SYMBOL)

    def test_trade_only_quote_is_valid_and_book_cannot_refresh_trade_time(self):
        broker = self.broker()
        received = moment(10, 0, 3)
        broker._handle_market({"header": {"action_code": "FA", "action_sym": SYMBOL},
                               "body": {"ko_trd_dt": "20261119", "ko_exec_tm": "100000",
                                        "last_pric": "4000.5"}}, received=received)
        trade_only = broker.get_quote()
        self.assertTrue(trade_only["connected"])
        self.assertIsNone(trade_only["bid"])
        self.assertIsNone(trade_only["ask"])
        broker._handle_market({"header": {"action_code": "FB", "action_sym": SYMBOL},
                               "body": {"ko_exec_tm": "100001", "bid_pric_1": "4000.4",
                                        "ask_pric_1": "4000.6"}}, received=received + timedelta(seconds=10))
        quote = broker.get_quote()
        self.assertTrue(quote["connected"])
        self.assertEqual(datetime.fromisoformat(quote["observed_at"]), moment(10, 0))
        self.assertEqual(datetime.fromisoformat(quote["received_at"]), received)
        broker._disconnected()
        self.assertIsNone(broker.get_quote())

    def test_book_alone_cannot_create_quote(self):
        broker = self.broker()
        broker._handle_market({"header": {"action_code": "FB", "action_sym": SYMBOL},
                               "body": {"bid_pric_1": "4000.4", "ask_pric_1": "4000.6"}})
        self.assertIsNone(broker.get_quote())

    def test_trade_quote_requires_explicit_valid_date_and_time(self):
        broker = self.broker()
        with self.assertRaises(nh.BrokerError):
            broker._handle_market({"header": {"action_code": "FA", "action_sym": SYMBOL},
                                   "body": {"ko_exec_tm": "100000", "last_pric": "4000.5"}})
        self.assertIsNone(broker.get_quote())

    def test_empty_response_cannot_be_mistaken_for_flat_account(self):
        for response in ({}, {"nrec": "1"}, {"Occurs1": None}, {"Occurs1": [], "nrec": "1"}):
            with self.subTest(response=response), self.assertRaises(nh.BrokerError):
                nh.DemoBroker._rows(response)
        self.assertEqual(nh.DemoBroker._rows({"nrec": "0"}), [])
        self.assertEqual(nh.DemoBroker._rows({"Occurs1": []}), [])

    def test_entry_guard_runs_after_rate_wait_and_blocks_expired_post(self):
        broker = self.broker(enabled=True)
        self.response.json.return_value = {"new_buy_ord_psb_qty": "1"}
        current = [moment(10, 0, 14)]

        def rate_wait(_seconds):
            current[0] += timedelta(seconds=1)

        self.sleep_mock.side_effect = rate_wait
        broker.clock = lambda: current[0]
        checked = []

        def check_at_post():
            checked.append(broker.clock())
            self.assertEqual(self.session.request.call_count, 1)
            self.assertGreaterEqual(self.sleep_mock.call_count, 2)
            return broker.clock() - moment(10, 0) <= timedelta(seconds=15)

        broker.before_entry_send = check_at_post
        result = broker.market("LONG")
        self.assertEqual(result["outcome"], "REJECTED")
        self.assertEqual(result["code"], "ENTRY_EXPIRED")
        self.assertEqual(checked, [moment(10, 0, 16)])
        self.session.request.assert_called_once()
        self.assertTrue(self.session.request.call_args.args[1].endswith("/orderable-quantity"))

    def test_entry_guard_exception_blocks_post_but_does_not_block_exit_or_cancel(self):
        broker = self.broker(enabled=True)
        self.response.json.return_value = {"new_buy_ord_psb_qty": "1", "ord_no": "123"}
        broker.before_entry_send = Mock(side_effect=RuntimeError("offline expiration"))
        self.assertEqual(broker.market("LONG")["code"], "ENTRY_EXPIRED")
        self.session.request.assert_called_once()
        broker.before_entry_send.assert_called_once_with()
        self.session.request.reset_mock()
        broker.before_entry_send.reset_mock()
        self.assertEqual(broker.market("SHORT", closing=True)["outcome"], "ACK")
        self.assertEqual(broker.cancel(nh.normalize_order(raw_order()))["outcome"], "ACK")
        self.assertEqual(self.session.request.call_count, 2)
        broker.before_entry_send.assert_not_called()


class RunnerPureTests(unittest.TestCase):
    def options(self, *arguments):
        return runner.parser().parse_args(list(arguments))

    def test_default_schedule_starts_at_next_boundary_without_replay(self):
        start, end, first, cutoff = runner.schedule(self.options(), moment(10, 0))
        self.assertEqual(start, moment(10, 5))
        self.assertEqual(first, moment(10, 5))
        self.assertEqual(end, moment(23, 50))
        self.assertEqual(cutoff, moment(23, 20))

    def test_explicit_earlier_start_does_not_replay_old_bars(self):
        start, _, first, _ = runner.schedule(self.options("--start", "09:00"), moment(10, 2, 30))
        self.assertEqual(start, moment(9))
        self.assertEqual(first, moment(10, 5))

    def test_before_open_waits_until_seven(self):
        start, _, first, _ = runner.schedule(self.options(), moment(6, 31))
        self.assertEqual(start, moment(7))
        self.assertEqual(first, moment(7))

    def test_custom_end_keeps_thirty_minute_entry_horizon(self):
        start, end, first, cutoff = runner.schedule(
            self.options("--start", "10:00", "--end", "11:00"), moment(9, 59))
        self.assertEqual((start, first), (moment(10), moment(10)))
        self.assertEqual(end, moment(11))
        self.assertEqual(cutoff, moment(10, 30))
        with self.assertRaises(ValueError):
            runner.schedule(self.options("--start", "10:00", "--end", "10:29"), moment(9, 59))

    def test_2320_is_last_available_decision(self):
        start, end, first, cutoff = runner.schedule(self.options(), moment(23, 19, 59))
        self.assertEqual((start, first, cutoff), (moment(23, 20),) * 3)
        self.assertEqual(end, moment(23, 50))
        start, _, first, cutoff = runner.schedule(self.options(), moment(23, 20))
        self.assertEqual(start, moment(23, 20))
        self.assertEqual(first, moment(23, 25))
        self.assertGreater(first, cutoff)

    def test_late_restart_has_recovery_window_without_new_entry(self):
        start, end, first, cutoff = runner.schedule(self.options(), moment(23, 30))
        self.assertEqual(start, moment(23, 20))
        self.assertEqual(end, moment(23, 50))
        self.assertEqual(first, moment(23, 35))
        self.assertEqual(cutoff, moment(23, 20))
        self.assertGreater(first, cutoff)

    def test_custom_window_without_rounded_entry_boundary_is_rejected(self):
        with self.assertRaises(ValueError):
            runner.schedule(self.options("--start", "07:23", "--end", "07:53"), moment(6, 50))

    def test_finished_session_requires_new_operating_date(self):
        with self.assertRaises(ValueError):
            runner.schedule(self.options(), moment(23, 50))

    def test_next_day_schedule_uses_requested_day(self):
        start, end, first, cutoff = runner.schedule(
            self.options("--date", "2026-11-20"), moment(23, 30))
        tomorrow = timedelta(days=1)
        self.assertEqual((start, first), (moment(7) + tomorrow,) * 2)
        self.assertEqual(end, moment(23, 50) + tomorrow)
        self.assertEqual(cutoff, moment(23, 20) + tomorrow)

    def test_past_or_weekend_operating_date_is_rejected(self):
        for day in ("2026-11-18", "2026-11-21"):
            with self.subTest(day=day), self.assertRaises(ValueError):
                runner.schedule(self.options("--date", day), moment(10))

    def test_non_boundary_start_uses_next_completed_bar(self):
        _, _, first, _ = runner.schedule(
            self.options("--date", "2026-11-20", "--start", "07:23"), moment(23, 30))
        self.assertEqual(first, moment(7, 25) + timedelta(days=1))

    def bars(self):
        return pd.DataFrame({"start_utc": pd.date_range(moment(), periods=2, freq="5min"),
                             "ticker": "MGCZ6", "open": [4000.0, 4001.0],
                             "high": [4001.0, 4002.0], "low": [3999.0, 4000.0],
                             "close": [4000.5, 4001.5], "volume": [10, 20]})

    def test_merge_uses_latest_correction_without_mutating_input(self):
        existing = self.bars()
        original = existing.copy(deep=True)
        incoming = existing.iloc[[0]].copy()
        incoming["volume"] = 99
        merged = runner.merge_bars(existing, incoming)
        self.assertEqual(len(merged), 2)
        self.assertEqual(merged["volume"].tolist(), [99, 20])
        self.assertTrue(merged["start_utc"].is_monotonic_increasing)
        pd.testing.assert_frame_equal(existing, original)
        pd.testing.assert_frame_equal(runner.merge_bars(existing, incoming.iloc[:0]), existing)

    def test_missing_cache_returns_empty_canonical_columns(self):
        with tempfile.TemporaryDirectory() as temporary:
            bars = runner.read_bars(Path(temporary) / "missing.csv")
        self.assertTrue(bars.empty)
        self.assertEqual(list(bars.columns), runner.COLUMNS)

    def test_cache_roundtrip_sorts_and_preserves_utc(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "nh" / "bars.csv"
            runner.save_bars(path, self.bars().iloc[::-1])
            bars = runner.read_bars(path)
            pd.testing.assert_frame_equal(bars, self.bars(), check_freq=False)
            self.assertFalse(path.with_suffix(".csv.tmp").exists())

    def test_cache_rejects_duplicate_timestamps_or_wrong_contract(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "bars.csv"
            duplicate = pd.concat([self.bars(), self.bars().iloc[[0]]], ignore_index=True)
            wrong_symbol = self.bars().assign(ticker="MGCJ7")
            for bars in (duplicate, wrong_symbol):
                with self.subTest(duplicate=len(bars) == 3):
                    runner.save_bars(path, bars)
                    with self.assertRaises(ValueError):
                        runner.read_bars(path)


class RunnerEventPollingTests(unittest.TestCase):
    """평상시 계좌 폴링을 멈추면서 주문·청산 시점의 확인을 유지한다."""

    class LoopStopped(RuntimeError):
        pass

    def boot(self, phase="FLAT_READY"):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.store = JsonStore(Path(temporary.name) / "state.json")
        self.addCleanup(self.store.close)
        self.broker = FakeBroker(moment(9, 59, 59))
        self.events = []

        def emit(status, *_args, **_fields):
            self.events.append(status)

        self.emit = emit
        self.engine = TradingEngine(
            self.broker, self.store, model_hash=MODEL_HASH, enable_orders=True,
            start_at=moment(9), end_at=moment(12), emit=emit,
            clock=self.broker.clock, poll_interval=0)
        self.engine.tick(self.broker.now)
        if phase in ("HOLDING", "ENTRY_PENDING"):
            self.broker.now = moment(10, 0, 3)
            self.engine.tick(self.broker.now, signal(moment(10)))
            if phase == "HOLDING":
                self.broker.fill()
                self.broker.now = moment(10, 0, 4)
                self.engine.tick(self.broker.now)
        self.events.clear()
        self.snapshot = Mock(wraps=self.broker.snapshot)
        self.broker.snapshot = self.snapshot

    def run_for(self, start, stop, *, first=None, fill_at=None):
        current = [start]
        origin = start
        filled = [False]
        self.broker.now = start
        self.model = Mock()

        def predict(_bars, now):
            decision = pd.Timestamp(now).floor("5min").to_pydatetime()
            return signal(decision, generated=now)

        self.model.predict.side_effect = predict
        bars = pd.DataFrame({
            "start_utc": [moment(9, 55)], "ticker": ["MGCZ6"],
            "open": [4000.0], "high": [4001.0], "low": [3999.0],
            "close": [4000.5], "volume": [10],
        })

        def clock():
            self.broker.now = current[0]
            return current[0]

        def sleep(seconds):
            current[0] += timedelta(seconds=float(seconds))
            self.broker.now = current[0]
            if fill_at is not None and not filled[0] and current[0] >= fill_at:
                self.broker.fill()
                filled[0] = True
            if current[0] >= stop:
                raise self.LoopStopped()

        with (patch.object(runner, "utc_now", side_effect=clock),
              patch.object(runner.time, "monotonic", side_effect=lambda: (current[0] - origin).total_seconds()),
              patch.object(runner.time, "sleep", side_effect=sleep),
              patch.object(runner, "save_bars") as save,
              patch.object(self.broker, "fetch_bars", return_value=bars, create=True) as fetch,
              patch.object(self.broker, "start_stream", create=True),
              patch.object(nh.requests.sessions.Session, "request",
                           side_effect=AssertionError("실제 네트워크 호출 금지"))):
            with self.assertRaises(self.LoopStopped):
                runner.loop(self.broker, self.model, bars,
                            Path("unused-offline-bars.csv"), self.engine, self.emit,
                            first or moment(11), moment(11, 30), moment(12))
        return fetch, save

    def test_next_account_check_uses_only_lifecycle_events(self):
        self.boot()
        now = moment(10, 1)
        end = moment(12)
        self.assertEqual(runner.next_account_check(self.engine, now, end), end)
        self.engine.state.update(position=1, exit_due=moment(10, 30).isoformat())
        self.assertEqual(runner.next_account_check(self.engine, now, end), moment(10, 30))
        self.assertEqual(runner.next_account_check(self.engine, now, moment(10, 20)), moment(10, 20))
        self.engine.state["pending"] = {"order_id": "offline"}
        self.assertEqual(runner.next_account_check(self.engine, now, end), now + timedelta(seconds=3))
        self.engine.state.update(pending=None, account_verified=False)
        self.assertEqual(runner.next_account_check(self.engine, now, end), now + timedelta(seconds=3))

    def test_holding_one_minute_does_not_query_account(self):
        self.boot("HOLDING")
        self.run_for(moment(10, 1), moment(10, 2))
        self.snapshot.assert_not_called()
        self.assertNotIn("HEARTBEAT", self.events)
        self.assertEqual(self.broker.market_calls, [("LONG", False)])

    def test_flat_waits_for_new_signal_without_account_polling(self):
        self.boot()
        self.run_for(moment(10, 1), moment(10, 2), first=moment(10, 5))
        self.snapshot.assert_not_called()
        self.assertNotIn("HEARTBEAT", self.events)
        self.assertEqual(self.broker.market_calls, [])

    def test_holding_predicts_new_bar_without_account_query_and_reports_busy(self):
        self.boot("HOLDING")
        fetch, save = self.run_for(moment(10, 4, 59), moment(10, 5, 6), first=moment(10, 5))
        fetch.assert_called_once()
        save.assert_called_once()
        self.model.predict.assert_called_once()
        self.assertIn("SIGNAL", self.events)
        self.assertEqual(self.events.count("SIGNAL_SKIPPED_BUSY"), 1)
        self.snapshot.assert_not_called()
        self.assertEqual(self.broker.market_calls, [("LONG", False)])

    def test_exit_deadline_queries_account_before_close_order(self):
        self.boot("HOLDING")
        checked_at = []

        def record(*args, **kwargs):
            checked_at.append(self.broker.now)
            return FakeBroker.snapshot(self.broker, *args, **kwargs)

        self.snapshot.side_effect = record
        self.run_for(moment(10, 29, 58), moment(10, 30, 2))
        self.assertEqual(checked_at, [moment(10, 30)])
        self.assertEqual(self.broker.market_calls, [("LONG", False), ("SHORT", True)])
        self.assertEqual(self.engine.state["phase"], "EXIT_PENDING")

    def test_pending_fill_confirmation_remains_then_polling_stops(self):
        self.boot("ENTRY_PENDING")
        self.run_for(moment(10, 0, 4), moment(10, 1, 4), fill_at=moment(10, 0, 6))
        self.snapshot.assert_called_once_with(SYMBOL)
        self.assertEqual(self.engine.state["position"], 1)
        self.assertEqual(self.engine.state["phase"], "HOLDING")
        self.assertEqual(self.broker.market_calls, [("LONG", False)])

    def test_new_flat_signal_still_checks_account_and_submits_once(self):
        self.boot()
        self.run_for(moment(10, 4, 59), moment(10, 5, 4), first=moment(10, 5))
        self.snapshot.assert_called_once_with(SYMBOL)
        self.assertEqual(self.broker.market_calls, [("LONG", False)])
        self.assertEqual(self.engine.state["phase"], "ENTRY_PENDING")

    def test_successful_account_log_is_file_only_but_busy_and_error_are_visible(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "events.jsonl"
            events = runner.Events(path)
            with patch("builtins.print") as terminal:
                events("NH_API", endpoint="open-interest", status=200, code="OK")
                terminal.assert_not_called()
                events("SIGNAL_SKIPPED_BUSY")
                terminal.assert_called_once()
                self.assertIn("SIGNAL_SKIPPED_BUSY", terminal.call_args.args[0])
                events("NH_API", endpoint="open-interest", status=500, code="HTTP_ERROR")
                self.assertEqual(terminal.call_count, 2)
            saved = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
            self.assertEqual([row["status"] for row in saved], ["NH_API", "SIGNAL_SKIPPED_BUSY", "NH_API"])
            self.assertEqual(saved[-1]["api_status"], 500)


if __name__ == "__main__":
    unittest.main()
