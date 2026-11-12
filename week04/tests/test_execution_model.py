"""Execution-cost study (market vs passive limit). Synthetic event streams only, no I/O
except a temporary folder, no network."""
import csv
import json
import math

import pytest

from week04.research import execution_model as em

A, B = em.LEG_A.symbol, em.LEG_B.symbol


def book(quotes, trades=()):
    return em.make_events("X", quotes, trades)


def flat_book(trades=(), extra_quotes=()):
    """bid 100 / ask 101 from t=0, still quoted at t=100."""
    return book([(0, 100.0, 101.0, 500, 500), *extra_quotes, (100, 100.0, 101.0, 500, 500)], trades)


# ------------------------------------------------------------------ single order

def test_market_fills_immediately_at_opposite_best_quote_never_at_mid():
    ev = flat_book()
    buy = em.simulate_order(ev, em.BUY, 0, em.MARKET)
    sell = em.simulate_order(ev, em.SELL, 0, em.MARKET)
    assert (buy.filled, buy.fill_price, buy.fill_time) == (True, 101.0, 0.0)
    assert (sell.filled, sell.fill_price) == (True, 100.0)
    assert em.leg_sample(ev, buy)["cost"] == pytest.approx(0.5)
    assert em.leg_sample(ev, sell)["cost"] == pytest.approx(0.5)
    assert buy.fill_price != buy.mid0 and sell.fill_price != sell.mid0


def test_passive_buy_with_prints_only_at_the_bid_fills_only_under_optimistic_rule():
    ev = flat_book(trades=[(3, 100.0, 50), (4, 100.0, 50)])
    results = {rule: em.simulate_order(ev, em.BUY, 0, em.CANCEL, 10, rule, size=17)
               for rule in em.FILL_RULES}
    assert not results[em.CONSERVATIVE].filled
    assert not results[em.STRICT].filled
    assert results[em.OPTIMISTIC].filled
    assert results[em.OPTIMISTIC].fill_price == 100.0
    assert results[em.OPTIMISTIC].fill_time == 3.0
    assert results[em.OPTIMISTIC].at_price_volume == 100.0


def test_trade_through_fills_under_every_rule_at_the_limit_price():
    ev = flat_book(trades=[(4, 99.5, 20)])
    for rule in em.FILL_RULES:
        out = em.simulate_order(ev, em.BUY, 0, em.CANCEL, 10, rule, size=17)
        assert out.filled and out.fill_price == 100.0 and out.fill_time == 4.0
        assert out.trigger == "trade" and not out.crossed


def test_strict_rule_needs_through_volume_of_our_own_size():
    ev = flat_book(trades=[(4, 99.5, 5), (6, 99.5, 12)])
    assert em.simulate_order(ev, em.BUY, 0, em.CANCEL, 10, em.CONSERVATIVE, size=17).fill_time == 4.0
    assert em.simulate_order(ev, em.BUY, 0, em.CANCEL, 10, em.STRICT, size=17).fill_time == 6.0
    assert not em.simulate_order(ev, em.BUY, 0, em.CANCEL, 5, em.STRICT, size=17).filled


def test_opposite_quote_reaching_the_limit_is_a_conservative_but_not_a_strict_fill():
    ev = flat_book(extra_quotes=[(5, 99.0, 100.0, 500, 40)])
    cons = em.simulate_order(ev, em.BUY, 0, em.CANCEL, 10, em.CONSERVATIVE)
    assert cons.filled and cons.fill_time == 5.0 and cons.fill_price == 100.0
    assert cons.trigger == "quote"
    assert not em.simulate_order(ev, em.BUY, 0, em.CANCEL, 10, em.STRICT).filled


def test_passive_sell_is_the_mirror_image():
    at_ask = flat_book(trades=[(2, 101.0, 30)])
    assert not em.simulate_order(at_ask, em.SELL, 0, em.CANCEL, 10, em.CONSERVATIVE).filled
    assert em.simulate_order(at_ask, em.SELL, 0, em.CANCEL, 10, em.OPTIMISTIC).fill_price == 101.0
    through = flat_book(trades=[(2, 101.5, 30)])
    out = em.simulate_order(through, em.SELL, 0, em.CANCEL, 10, em.CONSERVATIVE)
    assert out.filled and out.fill_price == 101.0
    assert em.leg_sample(through, out)["cost"] == pytest.approx(-0.5)


def test_events_in_the_placement_second_or_after_the_window_never_fill():
    same_second = flat_book(trades=[(0, 99.0, 100)])
    assert not em.simulate_order(same_second, em.BUY, 0, em.CANCEL, 10, em.OPTIMISTIC).filled
    too_late = flat_book(trades=[(11, 99.0, 100)])
    assert not em.simulate_order(too_late, em.BUY, 0, em.CANCEL, 10, em.OPTIMISTIC).filled
    assert em.simulate_order(too_late, em.BUY, 0, em.CANCEL, 30, em.CONSERVATIVE).fill_time == 11.0


def test_timeout_cancels_or_crosses_at_the_then_current_opposite_quote():
    ev = flat_book(extra_quotes=[(8, 100.5, 101.5, 500, 500)])
    cancel = em.simulate_order(ev, em.BUY, 0, em.CANCEL, 10, em.CONSERVATIVE)
    cross = em.simulate_order(ev, em.BUY, 0, em.CROSS, 10, em.CONSERVATIVE)
    assert not cancel.filled and cancel.fill_price is None
    assert cross.filled and cross.crossed and cross.trigger == "timeout_cross"
    assert (cross.fill_price, cross.fill_time) == (101.5, 10.0)
    assert em.leg_sample(ev, cross)["cost"] == pytest.approx(1.0)       # 101.5 - mid 100.5
    assert em.leg_sample(ev, cancel)["missed_drift"] == pytest.approx(0.5)  # mid ran away
    assert math.isnan(em.leg_sample(ev, cancel)["cost"])
    # A passive fill before the timeout wins over the cross.
    filled = flat_book(trades=[(3, 99.5, 20)], extra_quotes=[(8, 100.5, 101.5, 500, 500)])
    assert em.simulate_order(filled, em.BUY, 0, em.CROSS, 10, em.CONSERVATIVE).fill_price == 100.0


def test_adverse_selection_is_positive_when_the_mid_moves_against_the_new_position():
    quotes = [(0, 100.0, 101.0, 500, 500), (3, 99.0, 100.0, 500, 500), (20, 98.0, 99.0, 500, 500),
              (100, 98.0, 99.0, 500, 500)]
    ev = book(quotes, [(3, 99.5, 30)])
    sample = em.leg_sample(ev, em.simulate_order(ev, em.BUY, 0, em.CANCEL, 10, em.CONSERVATIVE), 30.0)
    assert sample["cost"] == pytest.approx(-0.5)
    assert sample["adverse_place_to_fill"] == pytest.approx(1.0)
    assert sample["adverse_fill_to_30s"] == pytest.approx(1.0)
    assert sample["markout"] == pytest.approx(1.5)
    assert sample["markout"] == pytest.approx(
        sample["cost"] + sample["adverse_place_to_fill"] + sample["adverse_fill_to_30s"])
    # Mirror for a sell: the mid rising after we sold is adverse and also positive.
    up = book([(0, 100.0, 101.0, 500, 500), (3, 101.0, 102.0, 500, 500), (20, 102.0, 103.0, 500, 500),
               (100, 102.0, 103.0, 500, 500)], [(3, 101.5, 30)])
    sell = em.leg_sample(up, em.simulate_order(up, em.SELL, 0, em.CANCEL, 10, em.CONSERVATIVE), 30.0)
    assert sell["adverse_place_to_fill"] == pytest.approx(1.0)
    assert sell["adverse_fill_to_30s"] == pytest.approx(1.0)


def test_krw_uses_real_multipliers_and_reference_contracts_with_fees_separate():
    ev_a = book([(0, 211_500.0, 212_000.0, 3000, 3000), (100, 211_500.0, 212_000.0, 3000, 3000)])
    out = em.simulate_order(ev_a, em.BUY, 0, em.MARKET)
    row = em.summarise_leg([em.leg_sample(ev_a, out)], em.LEG_A)
    assert row["cost_ticks"] == pytest.approx(0.5)
    assert row["cost_krw"] == pytest.approx(250 * 10 * 17)                    # 42,500
    assert row["cost_bp"] == pytest.approx(250 / 211_750 * 1e4)
    assert row["fees_krw"] == pytest.approx(212_000 * 10 * 17 * 0.000085)
    ev_b = book([(0, 845.00, 845.10, 2, 2), (100, 845.00, 845.10, 2, 2)])
    row_b = em.summarise_leg([em.leg_sample(ev_b, em.simulate_order(ev_b, em.SELL, 0, em.MARKET))], em.LEG_B)
    assert row_b["cost_krw"] == pytest.approx(0.05 * 50_000 * 1)              # 2,500
    assert row_b["cost_ticks"] == pytest.approx(2.5)


# ------------------------------------------------------------------ two legs

def test_two_leg_hedges_b_only_after_a_fills_and_charges_b_drift():
    ev_a = book([(0, 211_500.0, 212_000.0, 3000, 3000), (100, 211_500.0, 212_000.0, 3000, 3000)],
                [(6, 211_000.0, 40)])                       # trade through the buy limit at t=6
    ev_b = book([(0, 845.00, 845.10, 2, 2), (5, 844.60, 844.70, 2, 2), (100, 844.60, 844.70, 2, 2)])
    sample = em.simulate_two_leg(ev_a, ev_b, em.BUY_A_SELL_B, 0, em.CANCEL, 10, em.CONSERVATIVE)
    assert sample["filled"] and sample["wait"] == 6.0
    assert sample["a_cost"] == pytest.approx(-250 * 170)                      # bought at the bid
    # B is sold at the bid quoted 2 s after A's fill: 844.60 against the placement mid 845.05.
    assert sample["b_cost"] == pytest.approx(0.45 * 50_000)
    assert sample["hedge_drift"] == pytest.approx(0.40 * 50_000)              # B mid fell 0.40
    assert sample["cost"] == pytest.approx(sample["a_cost"] + sample["b_cost"])
    market = em.simulate_two_leg(ev_a, ev_b, em.BUY_A_SELL_B, 0, em.MARKET)
    assert market["a_cost"] == pytest.approx(250 * 170) and market["hedge_drift"] == 0.0
    assert market["b_cost"] == pytest.approx(0.05 * 50_000)
    # No fill on A -> no trade on B at all.
    quiet_a = book([(0, 211_500.0, 212_000.0, 3000, 3000), (100, 211_500.0, 212_000.0, 3000, 3000)])
    missed = em.simulate_two_leg(quiet_a, ev_b, em.BUY_A_SELL_B, 0, em.CANCEL, 10, em.CONSERVATIVE)
    assert not missed["filled"] and math.isnan(missed["cost"]) and math.isnan(missed["b_cost"])
    assert missed["missed_drift"] == pytest.approx(-(-0.40) * 50_000)         # short B would have gained


def test_round_trip_adds_entry_and_exit_and_keeps_fill_probability_visible():
    entry = em.summarise_two_leg([
        {"filled": True, "crossed": False, "trigger": "trade", "wait": 4.0, "cost": -20_000.0,
         "a_cost": -42_500.0, "b_cost": 22_500.0, "hedge_drift": 20_000.0, "markout": 30_000.0,
         "missed_drift": em.NAN, "fees": 3_600.0, "a_notional": 36_000_000.0},
        {"filled": False, "crossed": False, "trigger": "none", "wait": em.NAN, "cost": em.NAN,
         "a_cost": em.NAN, "b_cost": em.NAN, "hedge_drift": em.NAN, "markout": em.NAN,
         "missed_drift": 10_000.0, "fees": em.NAN, "a_notional": 36_000_000.0}])
    exit_ = em.summarise_two_leg([
        {"filled": True, "crossed": True, "trigger": "market", "wait": 0.0, "cost": 45_000.0,
         "a_cost": 42_500.0, "b_cost": 2_500.0, "hedge_drift": 0.0, "markout": 45_000.0,
         "missed_drift": em.NAN, "fees": 3_600.0, "a_notional": 36_000_000.0}] * 2)
    trip = em.summarise_round_trip(entry, exit_)
    assert trip["fill_prob"] == pytest.approx(0.5)
    assert trip["cost_krw"] == pytest.approx(25_000.0)
    assert trip["fees_krw"] == pytest.approx(7_200.0)
    assert trip["cost_incl_fees_krw"] == pytest.approx(32_200.0)
    assert trip["cost_bp_of_leg_a_notional"] == pytest.approx(25_000 / 36_000_000 * 1e4)


# ------------------------------------------------------------------ loader

def hms(second):
    return f"{second // 3600:02d}{second % 3600 // 60:02d}{second % 60:02d}"


def ws_line(second, code, symbol, delay=0.3, **body):
    rx = second + delay
    stamp = f"2026-11-12T{int(rx) // 3600:02d}:{int(rx) % 3600 // 60:02d}:{rx % 60:09.6f}+09:00"
    return json.dumps({"received_at": stamp, "message": {
        "header": {"action_code": code, "action_sym": symbol},
        "body": {"sym": symbol, "exch_tm": hms(second), **body}}})


def quote(second, symbol, bid, ask, bid_qty=100, ask_qty=100, **kw):
    return ws_line(second, "KB", symbol, bid_pric_1=str(bid), ask_pric_1=str(ask),
                   bid_qty_1=str(bid_qty), ask_qty_1=str(ask_qty), **kw)


def trade(second, symbol, price, qty, cum, tick_div="1", **kw):
    return ws_line(second, "KA", symbol, tick_div=tick_div, last_pric=str(price),
                   exec_qty=str(qty), cum_trd_qty=str(cum), **kw)


T0 = 9 * 3600


def test_loader_drops_duplicates_skips_noise_and_tolerates_a_truncated_last_line():
    lines = [
        '{"event":"history_seed","received_at":"2026-11-12T09:00:00+09:00","rows":[]}',
        quote(T0, A, 211500, 212000),
        quote(T0, A, 211500, 212000),                    # consecutive identical quote
        trade(T0 + 1, A, 211500, 3, 103),
        trade(T0 + 1, A, 211500, 3, 103),                # exact duplicate trade
        trade(T0 + 1, A, 211500, 0, 103, tick_div="0"),  # indicative snapshot
        trade(T0 + 2, A, 212000, 2, 110),                # cumulative volume jumped by 7, qty 2
        quote(T0 + 3, A, 212000, 212000),                # locked quote
        '{"event":"idle","received_at":"2026-11-12T09:00:04+09:00"}',
        quote(T0 + 4, A, 211500, 212000, bid_qty=90),
        quote(T0 + 4, A, 211500, 212000)[:60],           # truncated while being written
    ]
    segments = em.parse_ws_lines(lines, run="r")
    assert len(segments) == 1
    ev, stats = segments[0].events[A], segments[0].stats
    assert segments[0].date == "2026-11-12" and segments[0].run == "r"
    assert ev.quote_t.tolist() == [T0, T0 + 4]
    assert ev.trade_price.tolist() == [211500.0, 212000.0]
    assert stats["bad_lines"] == 1 and stats["non_market_lines"] == 2
    assert stats["indicative_trades"] == 1
    sym = stats["symbols"][A]
    assert (sym["dup_quotes"], sym["dup_trades"], sym["bad_quotes"]) == (1, 1, 1)
    assert (sym["missing_volume"], sym["volume_span"], sym["cum_jumps"]) == (5, 7, 1)


def test_loader_sorts_by_exchange_time_and_drops_badly_delayed_messages():
    lines = [quote(T0, A, 100, 101), trade(T0 + 3, A, 101, 1, 12, delay=0.1),
             trade(T0 + 2, A, 100, 1, 11, delay=1.5),          # arrives after the later trade
             quote(T0 + 4, A, 100, 101, bid_qty=5, delay=30.0)]  # 30 s late -> unusable clock
    segment = em.parse_ws_lines(lines)[0]
    assert segment.events[A].trade_t.tolist() == [T0 + 2, T0 + 3]
    assert segment.stats["bad_time"] == 1 and len(segment.events[A].quote_t) == 1


def test_feed_gap_starts_a_new_segment_and_segments_are_never_joined():
    def stretch(start, seconds):
        lines = []
        for s in range(start, start + seconds):
            lines.append(quote(s, A, 211500, 212000, bid_qty=1000 + s % 7))
            lines.append(quote(s, B, "845.00", "845.10", bid_qty=1 + s % 3))
        return lines

    # Two 80 s stretches separated by 15 s of silence: each is shorter than the 93 s horizon.
    lines = stretch(T0, 80) + stretch(T0 + 95, 80)
    segments = em.parse_ws_lines(lines, gap_s=10.0)
    assert [s.index for s in segments] == [0, 1]
    assert segments[0].span((A, B)) == (T0, T0 + 79)
    assert segments[1].span((A, B)) == (T0 + 95, T0 + 174)
    assert em.run_study(segments)["placements"] == 0
    # The same ticks read as ONE stretch (gap tolerated) would have produced placements.
    joined = em.parse_ws_lines(lines, gap_s=60.0)
    assert len(joined) == 1 and em.run_study(joined)["placements"] > 0
    # Placement times stay inside their own segment, horizon included.
    assert em.placement_times(segments[0], (A, B), 30, 40) == [T0 + 30]
    assert em.placement_times(segments[1], (A, B), 30, 40) == [T0 + 120]


def test_placement_needs_a_fresh_quote_on_both_legs():
    lines = [quote(T0, A, 211500, 212000), quote(T0, B, "845.00", "845.10")]
    lines += [quote(s, A, 211500, 212000, bid_qty=s) for s in range(T0 + 1, T0 + 200, 3)]
    lines += [quote(T0 + 199, B, "845.00", "845.10", bid_qty=9)]   # B silent for 199 s
    segment = em.parse_ws_lines(sorted(lines, key=lambda l: json.loads(l)["received_at"]), gap_s=10)[0]
    assert em.placement_times(segment, (A, B), 30, 40, fresh_s=5.0) == []


# ------------------------------------------------------------------ verdict

GOOD = dict(placements=400, fill_prob_conservative=0.8, cost_conservative=60_000.0,
            cost_optimistic=30_000.0, market_cost=90_000.0, se_conservative=2_000.0, se_market=500.0,
            markout_conservative=65_000.0, markout_market=90_000.0, cost_strict=70_000.0,
            se_strict=2_000.0)


def test_verdict_is_verified_only_when_every_condition_holds():
    assert em.decide_verdict(**GOOD)[0] == em.VERIFIED


@pytest.mark.parametrize("change, reason", [
    (dict(placements=50), "too_few_samples"),
    (dict(fill_prob_conservative=0.3), "fill_probability_below_50pct"),
    (dict(cost_conservative=95_000.0), "only_optimistic_bound_helps"),
    (dict(cost_conservative=95_000.0, cost_optimistic=91_000.0), "no_saving_in_either_bound"),
    (dict(cost_conservative=em.NAN), "no_conservative_fills"),
    (dict(cost_conservative=88_000.0), "saving_within_noise"),
    (dict(markout_conservative=92_000.0), "adverse_selection"),
    (dict(cost_strict=89_900.0), "saving_relies_on_quote_only_fills"),
])
def test_verdict_is_not_verified_with_the_reason(change, reason):
    verdict, why = em.decide_verdict(**{**GOOD, **change})
    assert verdict == em.NOT_VERIFIED and reason in why


def test_overlapping_wait_windows_count_as_fewer_independent_placements():
    assert em.independent_placements(240, 30, 60) == 120
    assert em.independent_placements(240, 30, 10) == 240


# ------------------------------------------------------------------ end to end

def synthetic_session(seconds=420):
    """Deterministic two-symbol tape: leg A flips one tick every 40 s, B drifts slowly."""
    lines, cum_a, cum_b = [], 1000, 100
    for i in range(seconds):
        s = T0 + i
        bid_a = 211_500 + 500 * ((i // 40) % 2)
        lines.append(quote(s, A, bid_a, bid_a + 500, bid_qty=2000 + i % 13, ask_qty=1800 + i % 11))
        bid_b = 845.00 + 0.02 * ((i // 25) % 5)
        lines.append(quote(s, B, f"{bid_b:.2f}", f"{bid_b + 0.10:.2f}", bid_qty=1 + i % 3, ask_qty=1 + i % 2))
        cum_a += 20
        lines.append(trade(s, A, bid_a if i % 2 else bid_a + 500, 20, cum_a))
        if i % 3 == 0:
            cum_b += 1
            lines.append(trade(s, B, f"{bid_b:.2f}", 1, cum_b))
    return lines


def test_study_writes_csv_and_short_korean_report(tmp_path):
    segments = em.parse_ws_lines(synthetic_session(), run="synthetic")
    result = em.run_study(segments)
    assert result["placements"] > 0 and result["segments"] == 1
    csv_path, md_path = em.write_outputs(result, tmp_path)
    with open(csv_path, encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    for column in ("data_date", "segments", "placements", "sample_warning", "pnl_basis", "verdict",
                   "fill_rule", "fill_prob", "cost_krw", "fees_krw"):
        assert column in rows[0]
    assert {r["row_type"] for r in rows} == {"single_leg", "two_leg_entry", "round_trip",
                                             "observed_real_round_trip"}
    simulated = [r for r in rows if r["row_type"] != "observed_real_round_trip"]
    assert all(r["pnl_basis"] == em.PNL_BASIS and r["data_date"] == "2026-11-12" for r in simulated)
    assert {r["fill_rule"] for r in simulated} == {"n/a", *em.FILL_RULES}
    # A handful of placements can never be called a verified saving.
    passive = [r for r in simulated if r["tactic"] != em.MARKET and r["symbol"] != B]
    assert passive and all(r["verdict"] == em.NOT_VERIFIED for r in passive)
    assert all("too_few_samples" in r["verdict_reason"] for r in passive)
    assert all("independent_placements<200" in r["sample_warning"] for r in passive)
    market = next(r for r in rows if r["row_type"] == "single_leg" and r["symbol"] == A
                  and r["side"] == "both" and r["tactic"] == em.MARKET)
    assert float(market["cost_krw"]) == pytest.approx(42_500.0)       # half a 500 KRW tick x 170
    assert float(market["fill_prob"]) == 1.0
    # The optimistic bound never fills less often than the conservative one, nor that than strict.
    def prob(rule):
        return float(next(r for r in rows if r["row_type"] == "single_leg" and r["symbol"] == A
                          and r["side"] == "both" and r["tactic"] == em.CANCEL
                          and r["wait_s"] == "30" and r["fill_rule"] == rule)["fill_prob"])
    assert prob(em.STRICT) <= prob(em.CONSERVATIVE) <= prob(em.OPTIMISTIC)
    observed = next(r for r in rows if r["row_type"] == "observed_real_round_trip")
    assert float(observed["cost_incl_fees_krw"]) == pytest.approx(113_981.0)
    text = md_path.read_text(encoding="utf-8")
    assert len(text.splitlines()) <= 60
    assert "not_verified" in text and "한계" in text and "verified_saving: 없음" in text
