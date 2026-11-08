"""KA/KB 가상 메시지로 분봉 집계와 엔진 연결을 검증한다."""
from datetime import datetime, timedelta
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from opportunity.engine import OpportunityEngine
from opportunity.models import KST
from opportunity.streaming import StreamOpportunity, normalize_message
from tests.helpers import config, shock, warm_engine


SYMBOLS = ("TEST_NAVER", "TEST_INDEX")
START = datetime(2026, 11, 9, 9, 0, tzinfo=KST)


def at(minute=0, second=10):
    return START + timedelta(minutes=minute, seconds=second)


def trade(symbol, when, *, cumulative=1, quantity=1, price=None):
    return {"header": {"action_code": "KA", "action_sym": symbol},
            "body": {"sym": symbol, "tick_div": "1", "exch_tm": when.strftime("%H%M%S"),
                     "last_pric": str(price if price is not None else (1000 if symbol == SYMBOLS[0] else 100)),
                     "exec_qty": str(quantity), "cum_trd_qty": str(cumulative)}}


def quote(symbol, when, *, price=None):
    price = price if price is not None else (1000 if symbol == SYMBOLS[0] else 100)
    return {"header": {"action_code": "KB", "action_sym": symbol},
            "body": {"sym": symbol, "exch_tm": when.strftime("%H%M%S"), "seq_no": "",
                     "bid_pric_1": str(price - 0.001), "ask_pric_1": str(price + 0.001),
                     "bid_qty_1": "100", "ask_qty_1": "100"}}


class NormalizationTests(unittest.TestCase):
    def test_numeric_strings_and_best_level_depth_are_normalized(self):
        event = normalize_message(trade(SYMBOLS[0], at()), at(), SYMBOLS)
        self.assertEqual((event["kind"], event["quantity"], event["cumulative_quantity"]), ("trade", 1, 1))
        message = quote(SYMBOLS[0], at())
        message["body"]["bid_qty"] = "999999"  # 전체 호가 잔량을 최우선 잔량으로 쓰지 않는다.
        event = normalize_message(message, at(), SYMBOLS)
        self.assertEqual(event["bid_qty"], 100)
        self.assertEqual(event["event_time"], at())

    def test_non_trade_ticks_and_control_messages_do_not_form_bars(self):
        message = trade(SYMBOLS[0], at())
        message["body"]["tick_div"] = "0"
        self.assertIsNone(normalize_message(message, at(), SYMBOLS))
        self.assertIsNone(normalize_message({"code": "pingpong"}, at(), SYMBOLS))

    def test_symbol_conflict_future_and_delayed_messages_are_rejected(self):
        wrong = trade(SYMBOLS[0], at())
        wrong["body"]["sym"] = SYMBOLS[1]
        cases = [(wrong, at(), "stream_symbol_mismatch"),
                 (trade(SYMBOLS[0], at(second=12)), at(), "future_stream_message"),
                 (trade(SYMBOLS[0], at()), at(second=13), "delayed_stream_message")]
        for message, received, reason in cases:
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                normalize_message(message, received, SYMBOLS)


class StreamTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.stream = StreamOpportunity(config(beta_window=3, baseline_window=3), self.events.append,
                                        data_kind="synthetic", source="synthetic:ws_unit_test")

    def feed_both(self, when, cumulative, *, quantity=1):
        for symbol in SYMBOLS:
            self.stream.feed(trade(symbol, when, cumulative=cumulative, quantity=quantity), when)

    def quotes_both(self, when):
        for symbol in SYMBOLS:
            self.stream.feed(quote(symbol, when), when)

    def one_complete_bar(self):
        self.feed_both(at(), 1)
        self.stream.advance(at(1, 2))
        self.feed_both(at(1), 2)
        self.feed_both(at(1), 3)
        self.quotes_both(at(2, 0))
        self.stream.advance(at(2, 2))

    def test_first_partial_minute_is_discarded_and_complete_pair_is_delayed(self):
        self.feed_both(at(), 1)
        self.stream.advance(at(1, 2))
        self.assertEqual(len(self.stream.engine.history), 0)
        self.feed_both(at(1), 2)
        self.quotes_both(at(2, 0))
        self.stream.advance(at(2, 1))
        self.assertEqual(len(self.stream.engine.history), 0)
        self.stream.advance(at(2, 2))
        self.assertEqual(len(self.stream.engine.history), 1)
        row = self.stream.engine.history[0]
        self.assertEqual(row.naver.bar_end, at(2, 0))
        self.assertEqual(row.index.bar_end, at(2, 0))
        self.assertEqual(row.data_kind, "synthetic")

    def test_distinct_same_second_trades_are_counted_but_same_cumulative_is_not(self):
        self.one_complete_bar()
        row = self.stream.engine.history[0]
        self.assertEqual(row.naver.volume, 2)
        self.assertEqual(row.index.volume, 2)
        # 새 분의 동일 누적량 반복은 거래량을 늘리지 않는다.
        self.feed_both(at(2, 10), 4)
        self.feed_both(at(2, 10), 4)
        self.quotes_both(at(3, 0))
        self.stream.advance(at(3, 2))
        self.assertEqual(self.stream.engine.history[-1].naver.volume, 1)
        self.assertTrue(any(e.get("status") == "duplicate_trade" for e in self.events))

    def test_quote_messages_refresh_latest_prices_without_adding_statistics_samples(self):
        self.one_complete_bar()
        length = len(self.stream.engine.history)
        self.quotes_both(at(2, 3))
        self.assertEqual(len(self.stream.engine.history), length)
        self.assertEqual(self.stream.engine.latest.naver.quote_time, at(2, 3))
        self.assertTrue(any(e.get("type") == "engine" and e["result"]["status"] == "quote_refreshed"
                            for e in self.events))

    def test_missing_one_leg_is_not_forward_filled_into_a_pair(self):
        self.feed_both(at(), 1)
        self.stream.advance(at(1, 2))
        self.stream.feed(trade(SYMBOLS[0], at(1), cumulative=2), at(1))
        self.stream.advance(at(2, 2))
        self.assertEqual(self.stream.engine.history, [])
        self.assertTrue(any(e.get("status") == "discarded_bar" for e in self.events))

    def test_cumulative_volume_gap_discards_contaminated_minute(self):
        self.one_complete_bar()
        self.feed_both(at(2, 10), 6, quantity=1)  # 누적량은 3 증가, 받은 체결량은 1.
        self.stream.advance(at(3, 2))
        self.assertEqual(len(self.stream.engine.history), 1)
        self.assertIsNone(self.stream.engine.latest)
        self.assertTrue(any(e.get("reason") == "missing_trade_ticks" for e in self.events))

    def test_disconnect_invalidates_pending_candidate_and_quote_cache(self):
        engine = OpportunityEngine(config())
        rows, _ = warm_engine(engine)
        row = shock(rows)
        self.assertEqual(engine.update(row)["status"], "candidate")
        self.stream.engine = engine
        self.stream.quotes[SYMBOLS[0]] = {"dummy": True}
        self.stream.reset(row.observed_at + timedelta(seconds=1), "test_disconnect")
        self.assertIsNone(engine.pending_candidate)
        self.assertIsNone(engine.latest)
        self.assertEqual(self.stream.quotes, {})
        self.assertGreater(len(engine.history), 0)

    def test_invalid_frame_clears_cache_and_records_reason_without_credentials(self):
        self.one_complete_bar()
        message = quote(SYMBOLS[0], at(2, 3))
        message["header"]["session_token"] = "private-secret"
        message["body"]["ask_pric_1"] = "invalid"
        self.stream.feed(message, at(2, 3))
        self.assertIsNone(self.stream.engine.latest)
        self.assertEqual(self.stream.quotes, {})
        self.assertNotIn("private-secret", str(self.events))
        self.assertTrue(any(e.get("status") == "invalid_stream_record" for e in self.events))


if __name__ == "__main__":
    unittest.main()
