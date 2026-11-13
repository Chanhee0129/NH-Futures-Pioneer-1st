"""KA/KB 가상 메시지로 분봉 집계와 엔진 연결을 검증한다."""
from datetime import datetime, timedelta
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from opportunity.engine import OpportunityEngine
from opportunity.models import KST
from opportunity.streaming import MinuteBar, StreamOpportunity, normalize_message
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

    def test_clock_lead_preserves_exchange_time_and_bounds_effective_time(self):
        exchange = at()
        for lead in (0.31, 1.000723, 2.0):
            received = exchange - timedelta(seconds=lead)
            for message in (trade(SYMBOLS[0], exchange), quote(SYMBOLS[0], exchange)):
                with self.subTest(lead=lead, channel=message["header"]["action_code"]):
                    event = normalize_message(message, received, SYMBOLS)
                    self.assertEqual(event["event_time"], exchange)
                    self.assertEqual(event["effective_time"], received)
        with self.assertRaisesRegex(ValueError, "future_stream_message"):
            normalize_message(quote(SYMBOLS[0], exchange),
                              exchange - timedelta(seconds=2.000001), SYMBOLS)

    def test_symbol_conflict_future_and_delayed_messages_are_rejected(self):
        wrong = trade(SYMBOLS[0], at())
        wrong["body"]["sym"] = SYMBOLS[1]
        cases = [(wrong, at(), "stream_symbol_mismatch"),
                 (trade(SYMBOLS[0], at(second=13)), at(), "future_stream_message"),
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
        self.finish_minute(2, 4)

    def finish_minute(self, minute, cumulative):
        self.feed_both(at(minute, 0), cumulative)
        self.quotes_both(at(minute, 0))
        self.stream.advance(at(minute, 2.000001))

    def test_first_partial_minute_is_discarded_and_complete_pair_is_delayed(self):
        self.feed_both(at(), 1)
        self.stream.advance(at(1, 2))
        self.assertEqual(len(self.stream.engine.history), 0)
        self.feed_both(at(1), 2)
        self.feed_both(at(2, 0), 3)
        self.quotes_both(at(2, 0))
        self.stream.advance(at(2, 1))
        self.assertEqual(len(self.stream.engine.history), 0)
        self.stream.advance(at(2, 2))
        self.assertEqual(len(self.stream.engine.history), 0)
        self.stream.advance(at(2, 2.000001))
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
        self.feed_both(at(2, 10), 5)
        self.feed_both(at(2, 10), 5)
        self.finish_minute(3, 6)
        self.assertEqual(self.stream.engine.history[-1].naver.volume, 2)
        self.assertTrue(any(e.get("status") == "duplicate_trade" for e in self.events))

    def test_quote_messages_refresh_latest_prices_without_adding_statistics_samples(self):
        self.one_complete_bar()
        length = len(self.stream.engine.history)
        self.quotes_both(at(2, 3))
        self.assertEqual(len(self.stream.engine.history), length)
        self.assertEqual(self.stream.engine.latest.naver.quote_time, at(2, 3))
        self.assertTrue(any(e.get("type") == "engine" and e["result"]["status"] == "quote_refreshed"
                            for e in self.events))

    def test_small_quote_clock_lead_refreshes_engine_without_future_quote_or_reset(self):
        self.one_complete_bar()
        received = at(2, 3) - timedelta(seconds=0.31)
        for symbol in SYMBOLS:
            self.stream.feed(quote(symbol, at(2, 3)), received)
        self.assertEqual(self.stream.engine.latest.naver.quote_time, received)
        self.assertEqual(self.stream.engine.latest.index.quote_time, received)
        self.assertFalse(any(e.get("status") == "stream_reset" for e in self.events))
        self.assertEqual(self.stream.engine._quote_problem(self.stream.engine.latest, received), None)

    def test_live_clock_lead_keeps_completed_history_and_updates_quotes(self):
        self.one_complete_bar()
        history_length = len(self.stream.engine.history)
        exchange = at(2, 5)
        received = exchange - timedelta(seconds=1.000723)
        for symbol in SYMBOLS:
            self.stream.feed(trade(symbol, exchange, cumulative=5), received)
            self.stream.feed(quote(symbol, exchange), received)
        self.assertEqual(len(self.stream.engine.history), history_length)
        self.assertEqual(self.stream.engine.latest.naver.quote_time, received)
        self.assertEqual(self.stream.engine.latest.index.quote_time, received)
        self.assertTrue(all(event["event_time"] == exchange
                            for trades in self.stream.pending_trades.values() for event in trades))
        self.assertFalse(any(e.get("status") in {"stream_reset", "invalid_stream_record"}
                             for e in self.events))

    def test_real_one_second_quote_reversal_ignores_old_price_and_keeps_raw_record(self):
        received = START.replace(hour=10, minute=18, second=9, microsecond=763261)
        self.stream.feed(quote(SYMBOLS[0], received.replace(second=10), price=1000), received)
        latest = dict(self.stream.quotes[SYMBOLS[0]])
        self.stream.feed(quote(SYMBOLS[0], received.replace(microsecond=0), price=900), received)
        self.assertEqual(self.stream.quotes[SYMBOLS[0]], latest)
        ignored = [e for e in self.events if e.get("status") == "out_of_order_quote"]
        self.assertEqual(len(ignored), 1)
        self.assertEqual(ignored[0]["reason"], "older_quote_ignored")
        self.assertEqual(ignored[0]["lag_seconds"], 1.0)
        self.assertEqual(ignored[0]["latest_effective_time"], received.isoformat())
        self.assertEqual(len([e for e in self.events if e.get("type") == "ws_message"]), 2)
        self.assertFalse(any(e.get("status") == "stream_reset" for e in self.events))

    def test_ignored_quote_advances_trade_buffer_and_preserves_next_complete_bar(self):
        self.one_complete_bar()
        self.feed_both(at(2, 10), 5)
        self.quotes_both(at(2, 12))
        previous_pair = self.stream.latest_closed
        self.assertTrue(self.stream.pending_trades[SYMBOLS[0]])
        self.stream.feed(quote(SYMBOLS[0], at(2, 11), price=900), at(2, 12.000001))
        self.assertFalse(self.stream.pending_trades[SYMBOLS[0]])
        self.assertEqual(self.stream.last_trade[SYMBOLS[0]]["cumulative_quantity"], 5)
        self.assertIs(self.stream.latest_closed, previous_pair)
        self.assertEqual(len(self.stream.engine.history), 1)
        self.finish_minute(3, 6)
        self.assertEqual(len(self.stream.engine.history), 2)
        self.assertEqual(self.stream.engine.history[-1].naver.volume, 2)
        self.assertEqual(self.stream.quotes[SYMBOLS[0]]["event_time"], at(3, 0))
        self.assertFalse(any(e.get("status") == "stream_reset" for e in self.events))

    def test_ignored_quote_does_not_refresh_snapshot_or_extend_quote_freshness(self):
        self.one_complete_bar()
        self.quotes_both(at(2, 3))
        original = self.stream.engine.latest
        snapshots = sum(e.get("type") == "snapshot" for e in self.events)
        self.stream.feed(quote(SYMBOLS[0], at(2, 2), price=900), at(2, 4))
        self.assertIs(self.stream.engine.latest, original)
        self.assertEqual(self.stream.quotes[SYMBOLS[0]]["effective_time"], at(2, 3))
        self.assertEqual(sum(e.get("type") == "snapshot" for e in self.events), snapshots)
        expired = at(2, 3) + timedelta(seconds=self.stream.config.max_quote_age_seconds, microseconds=1)
        self.assertEqual(self.stream.engine._quote_problem(self.stream.engine.latest, expired), "stale_quote")

    def test_valid_old_quote_keeps_pending_candidate_and_confirmed_history(self):
        engine = OpportunityEngine(config())
        rows, _ = warm_engine(engine)
        row = shock(rows)
        event = engine.update(row)
        self.assertEqual(event["status"], "candidate")
        self.stream.engine = engine
        self.stream.latest_closed = tuple(MinuteBar(leg.bar_end, leg.close, int(leg.volume))
                                          for leg in (row.naver, row.index))
        for leg in (row.naver, row.index):
            message = quote(leg.symbol, row.observed_at)
            message["body"].update(bid_pric_1=str(leg.bid), ask_pric_1=str(leg.ask))
            self.stream.feed(message, row.observed_at)
        pending = engine.pending_candidate
        original = engine.latest
        length = len(engine.history)
        old = quote(SYMBOLS[0], row.observed_at - timedelta(seconds=1), price=900)
        self.stream.feed(old, row.observed_at + timedelta(microseconds=1))
        self.assertIs(engine.pending_candidate, pending)
        self.assertEqual(engine.pending_candidate["candidate_id"], event["candidate"]["candidate_id"])
        self.assertIs(engine.latest, original)
        self.assertEqual(len(engine.history), length)
        self.assertFalse(any(e.get("status") == "stream_reset" for e in self.events))

    def test_large_quote_reversal_still_resets_even_if_each_message_is_valid(self):
        received = at(2, 10)
        self.stream.feed(quote(SYMBOLS[0], at(2, 11)), received)
        self.stream.feed(quote(SYMBOLS[0], at(2, 8)), received)
        self.assertEqual(self.stream.quotes, {})
        self.assertTrue(any(e.get("status") == "stream_reset" and
                            e.get("reason") == "quote_time_reversed" for e in self.events))
        self.assertFalse(any(e.get("status") == "out_of_order_quote" for e in self.events))

    def test_malformed_old_quote_is_rejected_before_reordering_is_considered(self):
        self.one_complete_bar()
        self.quotes_both(at(2, 3))
        invalid = quote(SYMBOLS[0], at(2, 2))
        invalid["body"]["ask_pric_1"] = "invalid"
        self.stream.feed(invalid, at(2, 3))
        self.assertEqual(self.stream.quotes, {})
        self.assertIsNone(self.stream.engine.latest)
        self.assertTrue(any(e.get("status") == "invalid_stream_record" and
                            e.get("reason") == "invalid_best_ask" for e in self.events))
        self.assertFalse(any(e.get("status") == "out_of_order_quote" for e in self.events))

    def test_small_clock_lead_does_not_finalize_future_bar(self):
        self.feed_both(at(), 1)
        self.stream.advance(at(1, 2))
        received = at(2, 0) - timedelta(seconds=1.000723)
        for symbol in SYMBOLS:
            self.stream.feed(trade(symbol, at(2, 0), cumulative=2), received)
        self.assertEqual(self.stream.engine.history, [])
        self.stream.advance(at(2, 2.000001))
        self.assertIn(at(3, 0), self.stream.bars[SYMBOLS[0]])

    def test_same_second_trades_are_reordered_before_volume_and_close_are_aggregated(self):
        self.one_complete_bar()
        exchange = at(2, 10)
        for cumulative, offset in ((4, 0), (6, 0.002), (5, 0.005)):
            for symbol in SYMBOLS:
                self.stream.feed(trade(symbol, exchange, cumulative=cumulative,
                                       price=100 + cumulative),
                                 exchange + timedelta(seconds=offset))
        self.finish_minute(3, 7)
        row = self.stream.engine.history[-1]
        self.assertEqual(row.naver.volume, 3)
        self.assertEqual(row.index.volume, 3)
        self.assertEqual(row.naver.close, 106)
        self.assertFalse(any(e.get("reason") in ("trade_sequence_reversed", "missing_trade_ticks")
                             for e in self.events))

    def test_internal_gap_recovers_only_volume_from_cumulative_quantity(self):
        self.one_complete_bar()
        exchange = at(2, 10)
        for cumulative in (7, 5):  # 누적량 6 체결은 받지 못했지만 같은 분 내부다.
            for symbol in SYMBOLS:
                self.stream.feed(trade(symbol, exchange, cumulative=cumulative,
                                       price=100 + cumulative), exchange)
        self.finish_minute(3, 8)
        row = self.stream.engine.history[-1]
        self.assertEqual(len(self.stream.engine.history), 2)
        self.assertEqual(row.naver.volume, 4)
        self.assertEqual(row.index.volume, 4)
        self.assertEqual(row.naver.close, 107)
        recovered = [e for e in self.events if e.get("status") == "volume_recovered"]
        self.assertEqual(len(recovered), 2)
        self.assertEqual({e["symbol"] for e in recovered}, set(SYMBOLS))
        for event in recovered:
            self.assertEqual((event["delta"], event["reported_quantity"], event["recovered_quantity"]), (2, 1, 1))
            self.assertEqual(event["bar_end"], at(3, 0).isoformat())
        self.assertFalse(any(e.get("reason") == "missing_trade_ticks" for e in self.events))

    def test_disconnect_discards_buffered_trades(self):
        self.feed_both(at(), 1)
        self.stream.reset(at(second=11), "test_disconnect")
        self.stream.advance(at(1, 2))
        self.assertEqual(self.stream.last_trade, {})
        self.assertTrue(all(not events for events in self.stream.pending_trades.values()))

    def test_missing_one_leg_is_not_forward_filled_into_a_pair(self):
        self.feed_both(at(), 1)
        self.stream.advance(at(1, 2))
        self.stream.feed(trade(SYMBOLS[0], at(1), cumulative=2), at(1))
        self.stream.advance(at(2, 2))
        self.assertEqual(self.stream.engine.history, [])
        self.assertTrue(any(e.get("status") == "discarded_bar" for e in self.events))

    def test_boundary_gap_discards_both_affected_minutes_and_preserves_history(self):
        self.one_complete_bar()
        self.finish_minute(3, 6)  # 분 경계에서 누적량 5의 소속 분을 알 수 없다.
        self.assertEqual(len(self.stream.engine.history), 1)
        self.assertIsNone(self.stream.engine.latest)
        self.assertTrue(any(e.get("reason") == "missing_trade_ticks" for e in self.events))
        self.finish_minute(4, 7)
        self.assertEqual(len(self.stream.engine.history), 1)
        self.finish_minute(5, 8)
        self.assertEqual(len(self.stream.engine.history), 2)
        self.assertEqual(self.stream.engine.history[-1].naver.bar_end, at(5, 0))

    def test_missing_last_trade_is_detected_before_previous_bar_is_published(self):
        self.one_complete_bar()
        self.feed_both(at(2, 59), 5)
        self.stream.advance(at(3, 3))
        self.assertEqual(len(self.stream.engine.history), 1)
        # 09:02:59의 누적량 6이 없었을 가능성을 다음 분 체결로 확인한다.
        self.feed_both(at(3, 10), 7)
        self.stream.advance(at(3, 12.000001))
        self.assertEqual(len(self.stream.engine.history), 1)
        self.assertFalse(any(e.get("type") == "snapshot" and
                             e["snapshot"]["naver"]["bar_end"] == at(3, 0).isoformat()
                             for e in self.events))

    def test_both_legs_must_confirm_boundary_before_publishing(self):
        self.one_complete_bar()
        self.stream.feed(trade(SYMBOLS[0], at(3, 0), cumulative=5), at(3, 0))
        self.stream.advance(at(3, 2.000001))
        self.assertEqual(len(self.stream.engine.history), 1)
        self.assertTrue(self.stream.bars[SYMBOLS[0]][at(3, 0)].boundary_confirmed)
        self.assertFalse(self.stream.bars[SYMBOLS[1]][at(3, 0)].boundary_confirmed)
        self.stream.feed(trade(SYMBOLS[1], at(3, 3), cumulative=5), at(3, 3))
        self.quotes_both(at(3, 5))
        self.stream.advance(at(3, 5.000001))
        self.assertEqual(len(self.stream.engine.history), 2)

    def test_unconfirmed_boundary_expires_without_waiting_forever(self):
        self.one_complete_bar()
        self.stream.advance(at(3, 3))
        self.assertIn(at(3, 0), self.stream.bars[SYMBOLS[0]])
        expiry = at(3, 0) + timedelta(seconds=self.stream.config.max_bar_age_seconds)
        self.stream.advance(expiry)
        self.assertIn(at(3, 0), self.stream.bars[SYMBOLS[0]])
        self.stream.advance(expiry + timedelta(microseconds=1))
        self.assertNotIn(at(3, 0), self.stream.bars[SYMBOLS[0]])
        self.assertEqual(len(self.stream.engine.history), 1)
        self.assertTrue(any(e.get("reason") == "stale_completed_bar" for e in self.events))

    def test_delay_limit_includes_last_arrival_before_same_second_is_sorted(self):
        self.one_complete_bar()
        exchange = at(2, 10)
        for symbol in SYMBOLS:
            self.stream.feed(trade(symbol, exchange, cumulative=6, price=106), exchange)
        self.stream.advance(exchange + timedelta(seconds=2))
        for symbol in SYMBOLS:
            self.stream.feed(trade(symbol, exchange, cumulative=5, price=105),
                             exchange + timedelta(seconds=2))
        self.stream.advance(exchange + timedelta(seconds=2, microseconds=1))
        self.finish_minute(3, 7)
        row = self.stream.engine.history[-1]
        self.assertEqual((row.naver.volume, row.naver.close), (3, 106))
        self.assertFalse(any(e.get("status") in ("stream_reset", "volume_recovered") for e in self.events))

    def test_delta_smaller_than_execution_quantity_is_not_recovered(self):
        self.one_complete_bar()
        self.feed_both(at(2, 10), 5, quantity=2)
        self.finish_minute(3, 6)
        self.assertEqual(len(self.stream.engine.history), 1)
        self.assertTrue(any(e.get("reason") == "missing_trade_ticks" for e in self.events))
        self.assertFalse(any(e.get("status") == "volume_recovered" for e in self.events))

    def test_recovered_volume_does_not_make_first_partial_minute_complete(self):
        self.feed_both(at(), 1)
        self.feed_both(at(second=20), 4)
        self.finish_minute(1, 5)
        self.assertEqual(self.stream.engine.history, [])
        self.assertTrue(any(e.get("status") == "volume_recovered" for e in self.events))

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
