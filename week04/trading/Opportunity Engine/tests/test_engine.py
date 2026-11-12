from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from opportunity.engine import OpportunityEngine
from opportunity.statistics import describe, spread_value
from tests.helpers import config, history, shock, snapshot, warm_engine


def decision(candidate, now, choice="ENTER"):
    return {"candidate_id": candidate["candidate_id"], "decision": choice,
            "reason": "가상 자료의 응답 처리 검증. 실제 실적 판단이 아님.",
            "evidence": [{"source": "synthetic:unit_test",
                          "published_at": (now - timedelta(seconds=2)).isoformat(),
                          "collected_at": (now - timedelta(seconds=1)).isoformat()}]}


class EngineTests(unittest.TestCase):
    def prepared(self, cfg=None):
        engine = OpportunityEngine(cfg or config())
        rows, outputs = warm_engine(engine)
        self.assertFalse(any(x["status"] == "candidate" for x in outputs))
        return engine, rows

    def candidate(self, cfg=None, direction=1):
        engine, rows = self.prepared(cfg)
        row = shock(rows, direction=direction)
        result = engine.update(row)
        self.assertEqual(result["status"], "candidate", result)
        return engine, row, result["candidate"]

    def test_insufficient_history_stays_unready_without_a_beta_default(self):
        engine = OpportunityEngine(config())
        for row in history(20):
            result = engine.update(row)
            self.assertEqual(result["status"], "warming_up")
            self.assertIsNone(engine.model)
            self.assertIsNone(engine.pending_candidate)

    def test_current_shock_does_not_change_fitted_beta_or_enter_its_own_baseline(self):
        engine, rows = self.prepared()
        frozen_model = deepcopy(engine.model)
        row = shock(rows)
        result = engine.update(row)
        self.assertEqual(engine.model, frozen_model)
        baseline = result["metrics"]["baseline"]
        expected = [spread_value(r.naver.close, r.index.close, frozen_model["beta"],
                                 frozen_model["reference_naver"], frozen_model["reference_index"])
                    for r in rows[-config().baseline_window:]]
        mu, sigma = describe(expected)
        self.assertAlmostEqual(baseline["mean"], mu, places=12)
        self.assertAlmostEqual(baseline["std"], sigma, places=12)
        self.assertEqual(baseline["last_bar_end"], rows[-1].naver.bar_end.isoformat())

    def test_market_only_move_has_no_excess_spread_entry(self):
        rows = history(45, beta=1.0, noise=0.0)
        engine = OpportunityEngine(config())
        results = [engine.update(row) for row in rows]
        self.assertFalse(any(r["status"] == "candidate" for r in results))
        self.assertEqual(results[-1]["reason"], "zero_spread_variance")

    def test_positive_and_negative_spreads_produce_opposite_two_leg_plans(self):
        for direction, sides, name in ((1, ["SELL", "BUY"], "SHORT_SPREAD"),
                                       (-1, ["BUY", "SELL"], "LONG_SPREAD")):
            with self.subTest(direction=direction):
                _, _, candidate = self.candidate(direction=direction)
                self.assertEqual([leg["side"] for leg in candidate["legs"]], sides)
                self.assertEqual(candidate["direction"], name)
                self.assertTrue(all(type(leg["quantity"]) is int and leg["quantity"] > 0
                                    for leg in candidate["legs"]))
                self.assertEqual(candidate["execution_mode"], "none")
                self.assertTrue(candidate["trade_estimate"]["profit_is_conditional_not_prediction"])

    def test_quoted_round_trip_cost_can_remove_an_apparent_opportunity(self):
        cfg = config()
        cfg = replace(cfg, naver=replace(cfg.naver, fee_per_contract=10000))
        engine, rows = self.prepared(cfg)
        result = engine.update(shock(rows))
        self.assertEqual(result["reason"], "cost_exceeds_opportunity")
        self.assertIsNone(engine.pending_candidate)

    def test_missing_metadata_and_insufficient_depth_block_candidates(self):
        cfg = config()
        unknown = replace(cfg, naver=replace(cfg.naver, multiplier=None))
        engine, rows = self.prepared(unknown)
        self.assertEqual(engine.update(shock(rows))["reason"], "unverified_instrument_metadata")
        engine, rows = self.prepared()
        row = shock(rows)
        row = replace(row, naver=replace(row.naver, bid_qty=0))
        self.assertEqual(engine.update(row)["reason"], "insufficient_quote_depth")

    def test_stale_future_and_skewed_quotes_are_rejected(self):
        for kind, expected in (("stale", "stale_quote"), ("future", "future_quote"),
                               ("skew", "quote_time_skew")):
            with self.subTest(kind=kind):
                engine, rows = self.prepared()
                row = shock(rows)
                offsets = {"stale": -6, "future": 1, "skew": -3}
                row = replace(row, naver=replace(row.naver,
                              quote_time=row.observed_at + timedelta(seconds=offsets[kind])))
                self.assertEqual(engine.update(row)["reason"], expected)
                self.assertIsNone(engine.pending_candidate)

    def test_invalid_bar_or_wrong_symbol_does_not_contaminate_history(self):
        for kind, expected in (("unfinished", "unfinished_bar"), ("symbol", "symbol_mismatch"),
                               ("unaligned", "unaligned_bars"), ("empty", "no_trades_in_bar")):
            with self.subTest(kind=kind):
                engine, rows = self.prepared()
                row = shock(rows)
                if kind == "unfinished":
                    row = replace(row, observed_at=row.naver.bar_end - timedelta(seconds=1))
                elif kind == "symbol":
                    row = replace(row, naver=replace(row.naver, symbol="WRONG"))
                elif kind == "unaligned":
                    row = replace(row, index=replace(row.index, bar_end=row.index.bar_end - timedelta(minutes=1)))
                else:
                    row = replace(row, naver=replace(row.naver, volume=0))
                length = len(engine.history)
                self.assertEqual(engine.update(row)["reason"], expected)
                self.assertEqual(len(engine.history), length)
                self.assertIsNone(engine.latest)

    def test_duplicate_and_mixed_provenance_rows_are_not_accepted(self):
        engine, rows = self.prepared()
        previous = rows[-1]
        duplicate = replace(previous, observed_at=previous.observed_at + timedelta(seconds=1))
        self.assertEqual(engine.update(duplicate)["reason"], "duplicate_or_out_of_order_bar")
        row = replace(shock(rows), data_kind="live_market", source="different_feed")
        self.assertEqual(engine.update(row)["reason"], "mixed_data_provenance")
        self.assertEqual(len(engine.history), len(rows))

    def test_identical_replay_gives_identical_candidate_and_no_order(self):
        first, row, a = self.candidate()
        second, _, b = self.candidate()
        self.assertEqual(a, b)
        self.assertEqual(first.pending_candidate, second.pending_candidate)
        result = first.update(replace(row, observed_at=row.observed_at + timedelta(seconds=1)))
        self.assertEqual(result["orders_sent"], 0)
        self.assertEqual(result["execution_mode"], "none")

    def test_same_excursion_is_not_reissued_after_rejection(self):
        engine, row, candidate = self.candidate(config(cooldown_seconds=0))
        now = row.observed_at + timedelta(seconds=1)
        result = engine.accept_decision(decision(candidate, now, "REJECT"), now)
        self.assertEqual(result["status"], "rejected")
        repeated = snapshot(36, row.naver.close, row.index.close)
        result = engine.update(repeated)
        self.assertEqual(result["reason"], "excursion_already_reported")
        self.assertIsNone(engine.pending_candidate)

    def test_wait_then_enter_reviews_both_legs_but_never_authorizes_orders(self):
        engine, row, candidate = self.candidate()
        first = row.observed_at + timedelta(seconds=1)
        self.assertEqual(engine.accept_decision(decision(candidate, first, "WAIT"), first)["reason"], "llm_wait")
        now = row.observed_at + timedelta(seconds=2)
        result = engine.accept_decision(decision(candidate, now), now)
        self.assertEqual(result["status"], "reviewed_candidate")
        self.assertEqual(result["candidate"]["legs"], candidate["legs"])
        self.assertFalse(result["candidate"]["execution_allowed"])
        self.assertTrue(result["candidate"]["requires_independent_risk_check"])
        self.assertIsNone(engine.pending_candidate)

    def test_expired_and_unrecognized_decisions_cannot_review_a_candidate(self):
        engine, row, candidate = self.candidate()
        now = row.observed_at + timedelta(seconds=1)
        wrong = decision(candidate, now)
        wrong["candidate_id"] = "not_this_candidate"
        self.assertEqual(engine.accept_decision(wrong, now)["reason"], "unknown_candidate")
        expired = row.observed_at + timedelta(seconds=config().candidate_ttl_seconds)
        self.assertEqual(engine.accept_decision(decision(candidate, expired), expired)["reason"], "candidate_expired")
        self.assertIsNone(engine.pending_candidate)

    def test_invalid_decisions_and_future_evidence_are_blocked(self):
        engine, row, candidate = self.candidate()
        now = row.observed_at + timedelta(seconds=1)
        for change, expected in (({"decision": "BUY"}, "invalid_decision_schema"),
                                 ({"decision": []}, "invalid_decision_schema"),
                                 ({"decision": {}}, "invalid_decision_schema"),
                                 ({"reason": ""}, "invalid_decision_schema"),
                                 ({"evidence": []}, "missing_evidence"),
                                 ({"evidence": "news"}, "invalid_evidence_schema")):
            with self.subTest(change=change):
                response = decision(candidate, now)
                response.update(change)
                self.assertEqual(engine.accept_decision(response, now)["reason"], expected)
        response = decision(candidate, now)
        response["evidence"][0]["collected_at"] = (now + timedelta(seconds=1)).isoformat()
        self.assertEqual(engine.accept_decision(response, now)["reason"], "invalid_or_future_evidence")

    def test_quote_freshness_is_rechecked_when_the_llm_responds(self):
        engine, row, candidate = self.candidate()
        now = row.observed_at + timedelta(seconds=6)
        result = engine.accept_decision(decision(candidate, now), now)
        self.assertEqual(result["status"], "decision_blocked")
        self.assertEqual(result["reason"], "stale_quote")

    def test_active_position_cancels_pending_and_prevents_additional_entry(self):
        engine, row, candidate = self.candidate()
        now = row.observed_at + timedelta(seconds=1)
        engine.set_position_active(True, now)
        self.assertIsNone(engine.pending_candidate)
        self.assertEqual(engine.accept_decision(decision(candidate, now), now)["reason"], "unknown_candidate")
        next_row = snapshot(36, row.naver.close, row.index.close)
        self.assertEqual(engine.update(next_row)["reason"], "position_or_orders_active")

    def test_quote_refresh_keeps_history_and_frozen_target_while_allowing_revalidation(self):
        engine, row, candidate = self.candidate()
        original_history = list(engine.history)
        original_target = deepcopy(candidate["frozen_spread"])
        now = row.observed_at + timedelta(seconds=10)
        refreshed = replace(row, observed_at=now,
                            naver=replace(row.naver, quote_time=now),
                            index=replace(row.index, quote_time=now))
        self.assertEqual(engine.refresh_quotes(refreshed)["status"], "quote_refreshed")
        self.assertEqual(engine.history, original_history)
        result = engine.accept_decision(decision(candidate, now), now)
        self.assertEqual(result["status"], "reviewed_candidate")
        self.assertEqual(result["candidate"]["frozen_spread"], original_target)

    def test_quote_refresh_preserves_bar_and_does_not_retest_entry_z(self):
        engine, row, candidate = self.candidate(config(cost_filter_enabled=False))
        now = row.observed_at + timedelta(seconds=10)
        changed_bar = replace(row, observed_at=now, naver=replace(row.naver, close=row.naver.close + 1))
        self.assertEqual(engine.refresh_quotes(changed_bar)["reason"], "quote_refresh_changed_bar")
        now += timedelta(seconds=1)
        self.assertEqual(engine.accept_decision(decision(candidate, now), now)["reason"], "latest_snapshot_unavailable")
        now += timedelta(seconds=1)
        reference = snapshot(0, engine.history[-2].naver.close, row.index.close)
        moved_quotes = replace(row, observed_at=now,
                              naver=replace(row.naver, bid=reference.naver.bid, ask=reference.naver.ask, quote_time=now),
                              index=replace(row.index, quote_time=now))
        self.assertEqual(engine.refresh_quotes(moved_quotes)["status"], "quote_refreshed")
        reviewed = engine.accept_decision(decision(candidate, now), now)
        self.assertEqual(reviewed["status"], "reviewed_candidate")
        self.assertLess(abs(reviewed["candidate"]["trade_estimate"]["z_score"]), engine.config.entry_z)

    def test_event_clock_cannot_go_backwards_after_a_decision(self):
        engine, row, candidate = self.candidate()
        now = row.observed_at + timedelta(seconds=3)
        engine.accept_decision(decision(candidate, now, "WAIT"), now)
        earlier = replace(row, observed_at=now - timedelta(seconds=1))
        self.assertEqual(engine.refresh_quotes(earlier)["reason"], "nonmonotonic_observation")
        with self.assertRaises(ValueError):
            engine.set_position_active(True, now - timedelta(seconds=1))

    def test_market_data_requires_verified_unexpired_contract_dates(self):
        base = config()
        valid = replace(base,
                        naver=replace(base.naver, contract_month="2026-12", expiry_date="2026-12-10"),
                        index=replace(base.index, contract_month="2026-12", expiry_date="2026-12-10"))
        expired = replace(valid, naver=replace(valid.naver, contract_month="2026-11", expiry_date="2026-11-09"))
        for cfg, expected in ((base, "unverified_contract_expiry"),
                              (expired, "expiry_day_or_expired_contract"),
                              (valid, "spread_excursion")):
            with self.subTest(expected=expected):
                engine = OpportunityEngine(cfg)
                # 단위 테스트에서만 시장 자료 표시의 검사 경로를 재현한다.
                rows = [replace(r, data_kind="recorded_market", source="unit_test_market_label") for r in history()]
                for row in rows:
                    engine.update(row)
                row = replace(shock(rows), data_kind="recorded_market", source="unit_test_market_label")
                self.assertEqual(engine.update(row)["reason"], expected)

    def test_new_session_replaces_model_and_drops_old_pending_candidate(self):
        engine, row, candidate = self.candidate()
        old_id = engine.model["model_id"]
        next_day = replace(row, observed_at=row.observed_at + timedelta(days=1),
                           naver=replace(row.naver, bar_end=row.naver.bar_end + timedelta(days=1),
                                         quote_time=row.naver.quote_time + timedelta(days=1)),
                           index=replace(row.index, bar_end=row.index.bar_end + timedelta(days=1),
                                         quote_time=row.index.quote_time + timedelta(days=1)))
        result = engine.update(next_day)
        self.assertNotEqual(engine.model["model_id"], old_id)
        self.assertEqual(engine.model["session_day"], "2026-11-10")
        self.assertIsNone(engine.pending_candidate)
        self.assertEqual(result["expired_candidate_id"], candidate["candidate_id"])

    def test_repeated_flat_feedback_does_not_start_or_extend_cooldown(self):
        engine = OpportunityEngine(config())
        now = snapshot(0, 1000, 100).observed_at
        engine.set_position_active(False, now)
        engine.set_position_active(False, now + timedelta(seconds=1))
        self.assertIsNone(engine.cooldown_until)
        engine.set_position_active(True, now + timedelta(seconds=2))
        engine.set_position_active(False, now + timedelta(seconds=3))
        expected = now + timedelta(seconds=3 + config().cooldown_seconds)
        self.assertEqual(engine.cooldown_until, expected)
        engine.set_position_active(False, now + timedelta(seconds=4))
        self.assertEqual(engine.cooldown_until, expected)

    def test_recorded_history_can_continue_as_live_only_for_the_same_market_source(self):
        base = config()
        cfg = replace(base,
                      naver=replace(base.naver, contract_month="2026-12", expiry_date="2026-12-10"),
                      index=replace(base.index, contract_month="2026-12", expiry_date="2026-12-10"))
        # 실제 API 자료가 아니라 출처 검증을 위한 가상 입력의 분류 표시다.
        for kind, source, expected in (("live_market", "unit_test_market_feed", "spread_excursion"),
                                       ("live_market", "another_feed", "mixed_data_provenance"),
                                       ("synthetic", "unit_test_market_feed", "mixed_data_provenance")):
            with self.subTest(kind=kind, source=source):
                engine = OpportunityEngine(cfg)
                rows = [replace(r, data_kind="recorded_market", source="unit_test_market_feed") for r in history()]
                for row in rows:
                    engine.update(row)
                previous_model = deepcopy(engine.model)
                row = replace(shock(rows), data_kind=kind, source=source)
                result = engine.update(row)
                self.assertEqual(result["reason"], expected)
                self.assertEqual(engine.model, previous_model)
                self.assertEqual(len(engine.history), len(rows) + (expected == "spread_excursion"))
                if expected == "spread_excursion":
                    self.assertEqual(result["candidate"]["data_kind"], "live_market")


if __name__ == "__main__":
    unittest.main()
