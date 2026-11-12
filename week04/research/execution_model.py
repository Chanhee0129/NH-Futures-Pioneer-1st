"""Offline execution-cost study: market vs passive limit orders (RESEARCH ONLY).

Replays recorded NH domestic DEMO websocket ticks (``ws_messages.jsonl``) and compares
entry tactics by realised cost including non-fills, in the spirit of Raudys et al. (2017)
"Atomic Order Execution Tactics in Futures Markets" (idea applied, paper not reproduced).
Nothing here talks to the network, a broker or the order engine; no order is ever sent.

Conventions
-----------
* Clock: exchange time ``exch_tm`` (1 s resolution, seconds since midnight). An order placed
  at ``T`` sees the last quote stamped ``<= T``; only events stamped ``> T`` may fill it.
* Sides: ``buy`` / ``sell``. ``sign`` is +1 for a buy and -1 for a sell.
* Cost is always POSITIVE = WORSE for us and is measured against the mid at placement:
  ``cost = sign * (fill_price - mid_at_placement)``. A market order costs about +half a
  spread, a passive fill about -half a spread. A fill is never assumed at the mid.
* KRW = price difference x multiplier x reference contracts. Leg A (A116C000, Samsung
  Electronics stock future): multiplier 10, tick 500 KRW, 17 contracts. Leg B (A056C000,
  mini KOSPI200 future): multiplier 50,000, tick 0.02, 1 contract.
* Fees are NOT part of ``cost``. They are a separate column (``fees_krw``; A 0.0085 %,
  B 0.00145 % of notional per fill) and ``cost_incl_fees_krw`` is the explicit sum.
* Adverse selection (positive = the mid moved against the position we now hold):
  ``adverse_place_to_fill = sign * (mid_placement - mid_fill)`` and
  ``adverse_fill_to_30s = sign * (mid_fill - mid_fill+30s)``.
  ``markout30 = sign * (fill_price - mid_fill+30s)`` is the cost against the later mid.
* Missed-trade drift of a cancelled order: ``sign * (mid_T+W - mid_placement)``; positive
  means the price ran away from the order that was not filled.
* Fill rules for a passive limit joined at the own-side best quote, all reported:
  ``conservative`` = a later trade prints strictly THROUGH the limit, or the opposite best
  quote moves to or through it;
  ``optimistic`` = additionally a later trade prints AT the limit. It ignores queue
  position and size, so it is an upper bound;
  ``strict`` = extra lower bound: the volume printed strictly through the limit reaches our
  own size; a quote move alone does not count. It exists because the large-tick leg A book
  flickers by one tick and back, and a quote-only "fill" during such a flicker is not
  certain for a resting order. A saving must survive this rule to be called verified.
* ``placements`` counts placement times; ``orders`` counts simulated orders (two per
  placement when both sides / directions are pooled). ``independent_placements`` discounts
  placements whose wait windows overlap (step / max(step, W)).
* Each recorded run is a separate segment, and a run is split again wherever the feed is
  silent for more than ``gap_s`` seconds. No order, wait window or markout crosses a gap.
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
import math
import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import numpy as np

BUY, SELL = "buy", "sell"
MARKET = "market"
CANCEL = "passive_join_cancel"
CROSS = "passive_join_then_cross"
STRICT, CONSERVATIVE, OPTIMISTIC = "strict", "conservative", "optimistic"
FILL_RULES = (STRICT, CONSERVATIVE, OPTIMISTIC)
SELL_A_BUY_B, BUY_A_SELL_B, BOTH = "sell_A_buy_B", "buy_A_sell_B", "both"
DIRECTIONS = (SELL_A_BUY_B, BUY_A_SELL_B)
DEFAULT_WAITS = (5, 10, 30, 60)
PNL_BASIS = "quote/trade prices, cost measured against mid at placement; fees added separately"
VERIFIED, NOT_VERIFIED = "verified_saving", "not_verified"
MIN_PLACEMENTS, MIN_FILL_PROB = 200, 0.5
EPS = 1e-9
NAN = float("nan")


@dataclass(frozen=True)
class Instrument:
    symbol: str
    multiplier: float
    tick: float
    ref_contracts: int
    fee_rate: float

    @property
    def krw_per_price_unit(self) -> float:
        return self.multiplier * self.ref_contracts


LEG_A = Instrument("A116C000", 10.0, 500.0, 17, 0.0085 / 100)
LEG_B = Instrument("A056C000", 50_000.0, 0.02, 1, 0.00145 / 100)

# The one real DEMO market round trip (2026-11-12 09:57), 16 contracts of A and 1 of B.
OBSERVED_ROUND_TRIP = {
    "contracts_a": 16, "leg_a_krw": 80_000.0, "leg_b_krw": 27_000.0, "fees_krw": 6_981.0,
    "net_krw": -113_981.0, "a_mid": 211_750.0,
}


# --------------------------------------------------------------------------- events

@dataclass
class SymbolEvents:
    """Quotes and trades of one symbol inside one segment, sorted by exchange time."""
    symbol: str
    quote_t: np.ndarray
    bid: np.ndarray
    ask: np.ndarray
    bid_qty: np.ndarray
    ask_qty: np.ndarray
    trade_t: np.ndarray
    trade_price: np.ndarray
    trade_qty: np.ndarray

    def quote_index(self, t: float) -> int:
        """Index of the last quote stamped at or before ``t`` (-1 if none)."""
        return int(np.searchsorted(self.quote_t, t, side="right")) - 1

    def mid_at(self, t: float) -> float:
        i = self.quote_index(t)
        if i < 0:
            raise ValueError("no quote at or before the requested time")
        return (float(self.bid[i]) + float(self.ask[i])) / 2.0


def make_events(symbol: str, quotes=(), trades=()) -> SymbolEvents:
    """Build a stream from ``quotes=[(t, bid, ask, bid_qty, ask_qty)]`` and
    ``trades=[(t, price, qty)]``. Input order is kept inside one exchange second."""
    q = sorted(quotes, key=lambda row: row[0])
    tr = sorted(trades, key=lambda row: row[0])

    def col(rows, i):
        return np.array([float(row[i]) for row in rows], dtype=float)

    return SymbolEvents(symbol, col(q, 0), col(q, 1), col(q, 2), col(q, 3), col(q, 4),
                        col(tr, 0), col(tr, 1), col(tr, 2))


@dataclass
class Segment:
    run: str
    index: int
    date: str
    events: dict
    stats: dict = field(default_factory=dict)

    def span(self, symbols) -> tuple[float, float] | None:
        """Common quoted interval of ``symbols`` or None when a symbol has no quote."""
        starts, ends = [], []
        for symbol in symbols:
            ev = self.events.get(symbol)
            if ev is None or len(ev.quote_t) == 0:
                return None
            starts.append(float(ev.quote_t[0]))
            ends.append(float(ev.quote_t[-1]))
        return max(starts), min(ends)


def _seconds(value) -> int | None:
    if not isinstance(value, str) or len(value) != 6 or not value.isdigit():
        return None
    h, m, s = int(value[:2]), int(value[2:4]), int(value[4:])
    if h > 23 or m > 59 or s > 59:
        return None
    return h * 3600 + m * 60 + s


def _new_symbol_buffer() -> dict:
    return {"quotes": [], "trades": [], "last_quote": None, "seen_trades": set(),
            "dup_quotes": 0, "dup_trades": 0, "bad_quotes": 0, "delays": []}


def _new_counters() -> dict:
    return {"bad_lines": 0, "non_market_lines": 0, "bad_time": 0, "indicative_trades": 0}


def _finish_segment(run: str, index: int, date: str, buffers: dict, extra: dict) -> Segment | None:
    events, stats = {}, {"symbols": {}}
    stats.update(extra)
    for symbol, buf in buffers.items():
        if not buf["quotes"] and not buf["trades"]:
            continue
        trades = buf["trades"]
        # Missing-trade check in true exchange order (cumulative volume is monotone).
        by_cum = sorted(trades, key=lambda row: row[3])
        missing_volume = jumps = 0
        for prev, cur in zip(by_cum, by_cum[1:]):
            step = cur[3] - prev[3]
            if step > cur[2]:
                missing_volume += step - cur[2]
                jumps += 1
        volume_span = by_cum[-1][3] - by_cum[0][3] if len(by_cum) > 1 else 0
        trades_sorted = sorted(trades, key=lambda row: (row[0], row[3]))
        ev = make_events(symbol, buf["quotes"], [(t, p, q) for t, p, q, _ in trades_sorted])
        events[symbol] = ev
        firsts = ev.quote_t[:1].tolist() + ev.trade_t[:1].tolist()
        lasts = ev.quote_t[-1:].tolist() + ev.trade_t[-1:].tolist()
        stats["symbols"][symbol] = {
            "quotes": len(buf["quotes"]), "trades": len(trades),
            "dup_quotes": buf["dup_quotes"], "dup_trades": buf["dup_trades"],
            "bad_quotes": buf["bad_quotes"], "missing_volume": missing_volume,
            "volume_span": volume_span, "cum_jumps": jumps,
            "first_t": min(firsts), "last_t": max(lasts), "delays": buf["delays"],
        }
    if not events:
        return None
    return Segment(run, index, date, events, stats)


def parse_ws_lines(lines, run: str = "", *, gap_s: float = 10.0, max_delay_s: float = 10.0,
                   max_ahead_s: float = 5.0) -> list[Segment]:
    """Turn raw ``ws_messages.jsonl`` lines into segments of per-symbol event streams.

    Unparseable lines (for example a truncated last line of a file that is still being
    written) are counted and skipped. Trades with ``tick_div != "1"`` are indicative
    snapshots and are skipped, as the engine does. Exact duplicate trades and consecutive
    identical quotes are dropped. A new segment starts whenever the arrival clock jumps by
    more than ``gap_s`` seconds, goes backwards, or the date changes.
    """
    segments: list[Segment] = []
    state = {"buffers": {}, "extra": _new_counters(), "index": 0}
    prev_rx, date = None, ""

    def flush():
        segment = _finish_segment(run, state["index"], date, state["buffers"], state["extra"])
        if segment is not None:
            segments.append(segment)
            state["index"] += 1
            state["extra"] = _new_counters()
        state["buffers"] = {}

    for raw in lines:
        raw = raw.strip()
        if not raw:
            continue
        try:
            record = json.loads(raw)
        except ValueError:
            state["extra"]["bad_lines"] += 1
            continue
        message = record.get("message") if isinstance(record, dict) else None
        header = message.get("header") if isinstance(message, dict) else None
        body = message.get("body") if isinstance(message, dict) else None
        if not isinstance(header, dict) or not isinstance(body, dict) \
                or header.get("action_code") not in ("KA", "KB"):
            state["extra"]["non_market_lines"] += 1
            continue
        symbol, ts = body.get("sym"), _seconds(body.get("exch_tm"))
        try:
            received = datetime.fromisoformat(record["received_at"])
        except (KeyError, TypeError, ValueError):
            state["extra"]["bad_lines"] += 1
            continue
        if not isinstance(symbol, str) or ts is None:
            state["extra"]["bad_lines"] += 1
            continue
        rx = received.hour * 3600 + received.minute * 60 + received.second + received.microsecond / 1e6
        rx_date = received.date().isoformat()
        if prev_rx is not None and (rx - prev_rx > gap_s or rx < prev_rx - 1.0 or rx_date != date):
            flush()
        prev_rx, date = rx, rx_date
        extra = state["extra"]
        delay = rx - ts
        if delay > max_delay_s or delay < -max_ahead_s:
            extra["bad_time"] += 1
            continue
        buf = state["buffers"].setdefault(symbol, _new_symbol_buffer())
        try:
            if header["action_code"] == "KB":
                bid, ask = float(body["bid_pric_1"]), float(body["ask_pric_1"])
                row = (ts, bid, ask, float(body["bid_qty_1"]), float(body["ask_qty_1"]))
                if not 0 < bid < ask:
                    buf["bad_quotes"] += 1
                    continue
                if row == buf["last_quote"]:
                    buf["dup_quotes"] += 1
                    continue
                buf["last_quote"] = row
                buf["quotes"].append(row)
            else:
                if str(body.get("tick_div")) != "1":
                    extra["indicative_trades"] += 1
                    continue
                row = (ts, float(body["last_pric"]), int(body["exec_qty"]), int(body["cum_trd_qty"]))
                if row[1] <= 0 or row[2] <= 0:
                    extra["bad_lines"] += 1
                    continue
                if row in buf["seen_trades"]:
                    buf["dup_trades"] += 1
                    continue
                buf["seen_trades"].add(row)
                buf["trades"].append(row)
        except (KeyError, TypeError, ValueError):
            extra["bad_lines"] += 1
            continue
        buf["delays"].append(delay)
    flush()
    if segments:
        # Lines skipped after the last usable tick still belong to this file's counts.
        for key, value in state["extra"].items():
            segments[-1].stats[key] += value
    return segments


def load_ws_file(path, **kwargs) -> list[Segment]:
    """Read one ``ws_messages.jsonl`` (read-only). The run name is the parent folder."""
    path = Path(path)
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        return parse_ws_lines(handle, run=path.parent.name, **kwargs)


def resolve_runs(results_dir, patterns) -> list[Path]:
    """Folders under ``results_dir`` matching the glob patterns that hold a non-empty ws file."""
    found = {}
    for pattern in patterns:
        for folder in glob.glob(os.path.join(str(results_dir), pattern)):
            ws = Path(folder) / "ws_messages.jsonl"
            if ws.is_file() and ws.stat().st_size > 0:
                found[str(ws)] = ws
    return [found[key] for key in sorted(found)]


# --------------------------------------------------------------------------- one order

@dataclass(frozen=True)
class Outcome:
    side: str
    tactic: str
    wait_s: float
    fill_rule: str
    t_place: float
    bid0: float
    ask0: float
    limit_price: float | None
    filled: bool
    fill_time: float | None
    fill_price: float | None
    crossed: bool               # True when the fill took the opposite quote
    trigger: str                # market | trade | quote | timeout_cross | none
    queue_ahead: float          # own-side displayed size at placement
    opposite_qty: float         # opposite-side displayed size at placement
    at_price_volume: float      # volume printed exactly at the limit during the wait

    @property
    def mid0(self) -> float:
        return (self.bid0 + self.ask0) / 2.0


def sign_of(side: str) -> int:
    if side == BUY:
        return 1
    if side == SELL:
        return -1
    raise ValueError(f"unknown side: {side}")


def passive_fill(ev: SymbolEvents, side: str, limit: float, t_place: float, wait_s: float,
                 fill_rule: str, size: float = 1.0) -> tuple[float, str] | None:
    """First exchange time in ``(t_place, t_place + wait_s]`` at which a limit resting at
    ``limit`` is deemed filled under ``fill_rule``, with what triggered it (``trade`` or
    ``quote``); None when it is not filled. ``size`` (contracts) matters for ``strict``."""
    if fill_rule not in FILL_RULES:
        raise ValueError(f"unknown fill rule: {fill_rule}")
    lo = int(np.searchsorted(ev.trade_t, t_place, side="right"))
    hi = int(np.searchsorted(ev.trade_t, t_place + wait_s, side="right"))
    prices = ev.trade_price[lo:hi]
    through = prices < limit - EPS if side == BUY else prices > limit + EPS
    if fill_rule == STRICT:
        done = np.cumsum(np.where(through, ev.trade_qty[lo:hi], 0.0)) >= size - EPS
        return (float(ev.trade_t[lo + int(np.argmax(done))]), "trade") if done.any() else None
    if fill_rule == OPTIMISTIC:
        hit = prices <= limit + EPS if side == BUY else prices >= limit - EPS
    else:
        hit = through
    t_trade = float(ev.trade_t[lo + int(np.argmax(hit))]) if hit.any() else None
    qlo = int(np.searchsorted(ev.quote_t, t_place, side="right"))
    qhi = int(np.searchsorted(ev.quote_t, t_place + wait_s, side="right"))
    # The opposite best quote reaching our price means our whole level was removed.
    moved = ev.ask[qlo:qhi] <= limit + EPS if side == BUY else ev.bid[qlo:qhi] >= limit - EPS
    t_quote = float(ev.quote_t[qlo + int(np.argmax(moved))]) if moved.any() else None
    if t_trade is not None and (t_quote is None or t_trade <= t_quote):
        return t_trade, "trade"
    if t_quote is not None:
        return t_quote, "quote"
    return None


def simulate_order(ev: SymbolEvents, side: str, t_place: float, tactic: str, wait_s: float = 0.0,
                   fill_rule: str = CONSERVATIVE, size: float = 1.0) -> Outcome:
    """Simulate one order of one leg. Fills happen only at the limit or at a quoted price."""
    sign_of(side)
    i = ev.quote_index(t_place)
    if i < 0:
        raise ValueError("no quote at or before placement")
    bid0, ask0 = float(ev.bid[i]), float(ev.ask[i])
    own, opp = (ev.bid_qty[i], ev.ask_qty[i]) if side == BUY else (ev.ask_qty[i], ev.bid_qty[i])
    base = dict(side=side, tactic=tactic, wait_s=float(wait_s), fill_rule=fill_rule,
                t_place=float(t_place), bid0=bid0, ask0=ask0, queue_ahead=float(own),
                opposite_qty=float(opp))
    if tactic == MARKET:
        return Outcome(limit_price=None, filled=True, fill_time=float(t_place),
                       fill_price=ask0 if side == BUY else bid0, crossed=True, trigger="market",
                       at_price_volume=0.0, **base)
    if tactic not in (CANCEL, CROSS):
        raise ValueError(f"unknown tactic: {tactic}")
    limit = bid0 if side == BUY else ask0
    lo = int(np.searchsorted(ev.trade_t, t_place, side="right"))
    hi = int(np.searchsorted(ev.trade_t, t_place + wait_s, side="right"))
    base["at_price_volume"] = float(
        ev.trade_qty[lo:hi][np.abs(ev.trade_price[lo:hi] - limit) <= EPS].sum())
    fill = passive_fill(ev, side, limit, t_place, wait_s, fill_rule, size)
    if fill is not None:
        return Outcome(limit_price=limit, filled=True, fill_time=fill[0], fill_price=limit,
                       crossed=False, trigger=fill[1], **base)
    if tactic == CROSS:
        j = ev.quote_index(t_place + wait_s)
        price = float(ev.ask[j]) if side == BUY else float(ev.bid[j])
        return Outcome(limit_price=limit, filled=True, fill_time=float(t_place + wait_s),
                       fill_price=price, crossed=True, trigger="timeout_cross", **base)
    return Outcome(limit_price=limit, filled=False, fill_time=None, fill_price=None,
                   crossed=False, trigger="none", **base)


def leg_sample(ev: SymbolEvents, outcome: Outcome, markout_s: float = 30.0) -> dict:
    """Per-order measurements in PRICE units (see the module docstring for signs)."""
    sign, mid0 = sign_of(outcome.side), outcome.mid0
    sample = {"filled": outcome.filled, "crossed": outcome.crossed, "trigger": outcome.trigger,
              "mid0": mid0, "queue_ahead": outcome.queue_ahead, "opposite_qty": outcome.opposite_qty,
              "at_price_volume": outcome.at_price_volume, "wait": NAN, "cost": NAN,
              "fill_price": NAN, "adverse_place_to_fill": NAN, "adverse_fill_to_30s": NAN,
              "markout": NAN, "missed_drift": NAN}
    if outcome.filled:
        mid_fill = ev.mid_at(outcome.fill_time)
        mid_later = ev.mid_at(outcome.fill_time + markout_s)
        sample.update(
            wait=outcome.fill_time - outcome.t_place, fill_price=outcome.fill_price,
            cost=sign * (outcome.fill_price - mid0),
            adverse_place_to_fill=sign * (mid0 - mid_fill),
            adverse_fill_to_30s=sign * (mid_fill - mid_later),
            markout=sign * (outcome.fill_price - mid_later))
    else:
        sample["missed_drift"] = sign * (ev.mid_at(outcome.t_place + outcome.wait_s) - mid0)
    return sample


# --------------------------------------------------------------------------- two legs

def direction_sides(direction: str) -> tuple[str, str]:
    if direction == SELL_A_BUY_B:
        return SELL, BUY
    if direction == BUY_A_SELL_B:
        return BUY, SELL
    raise ValueError(f"unknown direction: {direction}")


def opposite_direction(direction: str) -> str:
    return {SELL_A_BUY_B: BUY_A_SELL_B, BUY_A_SELL_B: SELL_A_BUY_B, BOTH: BOTH}[direction]


def simulate_two_leg(ev_a: SymbolEvents, ev_b: SymbolEvents, direction: str, t_place: float,
                     tactic: str, wait_s: float = 0.0, fill_rule: str = CONSERVATIVE, *,
                     hedge_delay_s: float = 2.0, markout_s: float = 30.0,
                     leg_a: Instrument = LEG_A, leg_b: Instrument = LEG_B) -> dict:
    """Leg A is worked with ``tactic``; leg B is sent at market ``hedge_delay_s`` after A
    fills (never before). All figures are KRW for the reference contract counts and are
    measured against both mids at placement, so B's drift during A's wait is included."""
    side_a, side_b = direction_sides(direction)
    sa, sb = sign_of(side_a), sign_of(side_b)
    ka, kb = leg_a.krw_per_price_unit, leg_b.krw_per_price_unit
    out_a = simulate_order(ev_a, side_a, t_place, tactic, wait_s, fill_rule, leg_a.ref_contracts)
    mid_a0, mid_b0 = out_a.mid0, ev_b.mid_at(t_place)
    sample = {"filled": out_a.filled, "crossed": out_a.crossed, "trigger": out_a.trigger,
              "wait": NAN, "cost": NAN, "a_cost": NAN, "b_cost": NAN, "hedge_drift": NAN,
              "markout": NAN, "missed_drift": NAN, "fees": NAN, "a_notional": mid_a0 * ka}
    if not out_a.filled:
        end = t_place + wait_s
        sample["missed_drift"] = (sa * (ev_a.mid_at(end) - mid_a0) * ka
                                  + sb * (ev_b.mid_at(end) - mid_b0) * kb)
        return sample
    t_fill = out_a.fill_time
    j = ev_b.quote_index(t_fill + hedge_delay_s)
    price_b = float(ev_b.ask[j]) if side_b == BUY else float(ev_b.bid[j])
    later = t_fill + markout_s
    a_cost = sa * (out_a.fill_price - mid_a0) * ka
    b_cost = sb * (price_b - mid_b0) * kb
    sample.update(
        wait=t_fill - t_place, a_cost=a_cost, b_cost=b_cost, cost=a_cost + b_cost,
        hedge_drift=sb * (ev_b.mid_at(t_fill) - mid_b0) * kb,
        markout=(sa * (out_a.fill_price - ev_a.mid_at(later)) * ka
                 + sb * (price_b - ev_b.mid_at(later)) * kb),
        fees=out_a.fill_price * ka * leg_a.fee_rate + price_b * kb * leg_b.fee_rate)
    return sample


# --------------------------------------------------------------------------- aggregation

def _values(samples, key) -> np.ndarray:
    values = np.array([s[key] for s in samples], dtype=float)
    return values[~np.isnan(values)]


def _mean(values) -> float:
    return float(np.mean(values)) if len(values) else NAN


def _median(values) -> float:
    return float(np.median(values)) if len(values) else NAN


def _se(values) -> float:
    return float(np.std(values, ddof=1) / math.sqrt(len(values))) if len(values) > 1 else NAN


def _counts(samples: list, pooled: int) -> dict:
    n = len(samples)
    fills = [s for s in samples if s["filled"]]
    passive = [s for s in fills if not s["crossed"]]
    return {
        "placements": n // pooled, "orders": n, "fills": len(fills),
        "fill_prob": len(fills) / n if n else NAN,
        "passive_fill_share": len(passive) / n if n else NAN,
        # Passive fills first triggered by the opposite quote reaching our price, not a print.
        "quote_first_fill_share": (sum(1 for s in passive if s["trigger"] == "quote") / len(passive)
                                   if passive else NAN),
        "wait_mean_s": _mean(_values(fills, "wait")), "wait_median_s": _median(_values(fills, "wait")),
    }


def summarise_leg(samples: list, inst: Instrument, pooled: int = 1) -> dict:
    """Aggregate single-leg samples into ticks, bp and KRW for the reference size.
    ``pooled`` is the number of orders simulated per placement time (2 when both sides)."""
    n = len(samples)
    fills = [s for s in samples if s["filled"]]
    krw, tick = inst.krw_per_price_unit, inst.tick
    cost = _values(fills, "cost")
    bp = np.array([s["cost"] / s["mid0"] * 1e4 for s in fills], dtype=float)
    markout = _values(fills, "markout")
    missed = _values(samples, "missed_drift")
    fees = np.array([s["fill_price"] * krw * inst.fee_rate for s in fills], dtype=float)
    return {
        **_counts(samples, pooled),
        "cost_ticks": _mean(cost) / tick, "cost_bp": _mean(bp), "cost_krw": _mean(cost) * krw,
        "cost_krw_se": _se(cost) * krw,
        "adverse_place_to_fill_ticks": _mean(_values(fills, "adverse_place_to_fill")) / tick,
        "adverse_fill_to_30s_ticks": _mean(_values(fills, "adverse_fill_to_30s")) / tick,
        "markout30_cost_ticks": _mean(markout) / tick, "markout30_cost_krw": _mean(markout) * krw,
        "missed_drift_ticks": _mean(missed) / tick, "missed_drift_krw": _mean(missed) * krw,
        "fees_krw": _mean(fees),
        "depth_short_share": (sum(1 for s in samples if s["opposite_qty"] < inst.ref_contracts) / n
                              if n else NAN),
        "queue_ahead_median": _median(_values(samples, "queue_ahead")),
        "at_price_volume_median": _median(_values(samples, "at_price_volume")),
    }


def summarise_two_leg(samples: list, pooled: int = 1) -> dict:
    """Aggregate two-leg entry samples (KRW for the reference contract counts)."""
    fills = [s for s in samples if s["filled"]]
    cost, drift = _values(fills, "cost"), _values(fills, "hedge_drift")
    return {
        **_counts(samples, pooled),
        "cost_krw": _mean(cost), "cost_krw_se": _se(cost),
        "leg_a_cost_krw": _mean(_values(fills, "a_cost")),
        "leg_b_cost_krw": _mean(_values(fills, "b_cost")),
        "hedge_drift_krw_mean": _mean(drift),
        "hedge_abs_drift_krw_mean": _mean(np.abs(drift)),
        "hedge_abs_drift_krw_p95": float(np.percentile(np.abs(drift), 95)) if len(drift) else NAN,
        "markout30_cost_krw": _mean(_values(fills, "markout")),
        "missed_drift_krw": _mean(_values(samples, "missed_drift")),
        "fees_krw": _mean(_values(fills, "fees")),
        "a_notional_krw": _mean(_values(samples, "a_notional")),
    }


def summarise_round_trip(entry: dict, exit_: dict) -> dict:
    """Entry two-leg summary + exit two-leg summary (the exit must always complete).

    ``fill_prob`` is the probability that the round trip happens at all. ``cost_krw`` is
    the expected cost of a round trip that does happen. Entry and exit samples come from
    different placements, so their means are added and their standard errors combined as
    if independent."""
    se = math.sqrt(entry["cost_krw_se"] ** 2 + exit_["cost_krw_se"] ** 2)  # NaN propagates
    cost = entry["cost_krw"] + exit_["cost_krw"]
    fees = entry["fees_krw"] + exit_["fees_krw"]
    notional = entry["a_notional_krw"]
    return {
        "placements": min(entry["placements"], exit_["placements"]),
        "orders": min(entry["orders"], exit_["orders"]),
        "fills": min(entry["fills"], exit_["fills"]),
        "fill_prob": entry["fill_prob"] * exit_["fill_prob"],
        "passive_fill_share": entry["passive_fill_share"],
        "quote_first_fill_share": entry["quote_first_fill_share"],
        "wait_mean_s": entry["wait_mean_s"], "wait_median_s": entry["wait_median_s"],
        "cost_krw": cost, "cost_krw_se": se,
        "leg_a_cost_krw": entry["leg_a_cost_krw"] + exit_["leg_a_cost_krw"],
        "leg_b_cost_krw": entry["leg_b_cost_krw"] + exit_["leg_b_cost_krw"],
        "markout30_cost_krw": entry["markout30_cost_krw"] + exit_["markout30_cost_krw"],
        "missed_drift_krw": entry["missed_drift_krw"],
        "hedge_drift_krw_mean": entry["hedge_drift_krw_mean"] + exit_["hedge_drift_krw_mean"],
        "fees_krw": fees, "cost_incl_fees_krw": cost + fees,
        "cost_bp_of_leg_a_notional": cost / notional * 1e4 if notional else NAN,
        "a_notional_krw": notional,
    }


def independent_placements(placements: int, step_s: float, wait_s: float) -> int:
    """Placements discounted for overlapping wait windows."""
    return int(placements * step_s / max(step_s, wait_s)) if step_s > 0 else placements


def _isnan(value) -> bool:
    return value is None or (isinstance(value, float) and math.isnan(value))


def decide_verdict(*, placements: int, fill_prob_conservative: float, cost_conservative: float,
                   cost_optimistic: float, market_cost: float, se_conservative: float = 0.0,
                   se_market: float = 0.0, markout_conservative: float | None = None,
                   markout_market: float | None = None, cost_strict: float | None = None,
                   se_strict: float = 0.0, min_placements: int = MIN_PLACEMENTS,
                   min_fill_prob: float = MIN_FILL_PROB) -> tuple[str, str]:
    """``verified_saving`` only when the CONSERVATIVE bound is cheaper than market with
    enough (independent) placements and fill probability, the saving exceeds two standard
    errors, it survives the 30 s post-fill markout basis and, when ``cost_strict`` is given,
    the strict trade-through bound confirms it. Otherwise ``not_verified`` + every reason."""
    def noise(se):
        return 2.0 * math.sqrt((0.0 if _isnan(se) else se) ** 2
                               + (0.0 if _isnan(se_market) else se_market) ** 2)

    reasons = []
    if placements < min_placements:
        reasons.append(f"too_few_samples(independent_placements={placements}<{min_placements})")
    if _isnan(fill_prob_conservative) or fill_prob_conservative < min_fill_prob:
        reasons.append(f"fill_probability_below_{int(min_fill_prob * 100)}pct"
                       f"(conservative={fill_prob_conservative:.2f})")
    if _isnan(cost_conservative):
        reasons.append("no_conservative_fills")
    elif not cost_conservative < market_cost:
        if not _isnan(cost_optimistic) and cost_optimistic < market_cost:
            reasons.append("only_optimistic_bound_helps")
        else:
            reasons.append("no_saving_in_either_bound")
    else:
        if _isnan(se_conservative) or market_cost - cost_conservative <= noise(se_conservative):
            reasons.append("saving_within_noise(2se)")
        if markout_conservative is not None and markout_market is not None \
                and not markout_conservative < markout_market:
            reasons.append("adverse_selection(no_saving_on_30s_post_fill_markout)")
        if cost_strict is not None and (
                _isnan(cost_strict) or market_cost - cost_strict <= noise(se_strict)):
            reasons.append("saving_relies_on_quote_only_fills(not_confirmed_by_strict_trade_through)")
    if reasons:
        return NOT_VERIFIED, ";".join(reasons)
    return VERIFIED, "conservative_bound_cheaper_than_market"


# --------------------------------------------------------------------------- study

def placement_times(segment: Segment, symbols, step_s: float, horizon_s: float,
                    fresh_s: float = 5.0) -> list[float]:
    """Clock-aligned placement times inside one segment where every symbol has a quote no
    older than ``fresh_s`` and ``horizon_s`` seconds of data still follow in the segment."""
    span = segment.span(symbols)
    if span is None:
        return []
    start, end = span
    times = []
    t = (math.floor(start / step_s) + 1) * step_s
    while t + horizon_s <= end:
        if all(t - segment.events[s].quote_t[segment.events[s].quote_index(t)] <= fresh_s
               for s in symbols):
            times.append(float(t))
        t += step_s
    return times


def tactic_grid(waits) -> list[tuple[str, float]]:
    return [(MARKET, 0.0)] + [(CANCEL, float(w)) for w in waits] + [(CROSS, float(w)) for w in waits]


def _coverage(segments, symbols) -> dict:
    out = {}
    for symbol in symbols:
        agg = {"minutes": 0.0, "quotes": 0, "trades": 0, "dup_dropped": 0, "missing_volume": 0,
               "volume_span": 0, "cum_jumps": 0, "segments": 0}
        delays = []
        for segment in segments:
            st = segment.stats.get("symbols", {}).get(symbol)
            if not st:
                continue
            agg["segments"] += 1
            agg["minutes"] += (st["last_t"] - st["first_t"]) / 60.0
            agg["quotes"] += st["quotes"]
            agg["trades"] += st["trades"]
            agg["dup_dropped"] += st["dup_quotes"] + st["dup_trades"]
            agg["missing_volume"] += st["missing_volume"]
            agg["volume_span"] += st["volume_span"]
            agg["cum_jumps"] += st["cum_jumps"]
            delays.extend(st["delays"])
        agg["missing_volume_share"] = (agg["missing_volume"] / agg["volume_span"]
                                       if agg["volume_span"] else NAN)
        agg["missing_event_share"] = (agg["cum_jumps"] / (agg["trades"] + agg["cum_jumps"])
                                      if agg["trades"] else NAN)
        if delays:
            agg["delay_p50_s"], agg["delay_p99_s"] = (float(np.percentile(delays, p)) for p in (50, 99))
            agg["delay_max_s"] = float(max(delays))
        else:
            agg["delay_p50_s"] = agg["delay_p99_s"] = agg["delay_max_s"] = NAN
        out[symbol] = agg
    return out


def _warning(independent: int, fills: int, wait_s: float, step_s: float) -> str:
    notes = ["single_session_demo_feed"]
    if independent < MIN_PLACEMENTS:
        notes.append(f"independent_placements<{MIN_PLACEMENTS}")
    if fills < 30:
        notes.append("fills<30")
    if wait_s > step_s:
        notes.append("overlapping_wait_windows")
    return ";".join(notes)


def run_study(segments: list, *, step_s: float = 30.0, waits=DEFAULT_WAITS,
              hedge_delay_s: float = 2.0, markout_s: float = 30.0, fresh_s: float = 5.0,
              leg_a: Instrument = LEG_A, leg_b: Instrument = LEG_B,
              min_placements: int = MIN_PLACEMENTS, min_fill_prob: float = MIN_FILL_PROB) -> dict:
    """Simulate every tactic at every placement time and build the comparison rows."""
    waits = tuple(float(w) for w in waits)
    instruments = {leg_a.symbol: leg_a, leg_b.symbol: leg_b}
    symbols = (leg_a.symbol, leg_b.symbol)
    grid = tactic_grid(waits)
    horizon = max(waits) + hedge_delay_s + markout_s + 1.0
    leg_samples: dict = {}
    pair_samples: dict = {}
    covered_until: dict = {}
    placements = segments_used = 0
    for segment in sorted(segments, key=lambda s: (s.date, s.span(symbols) or (math.inf, 0))):
        # A time already covered by an earlier segment is never used twice.
        times = [t for t in placement_times(segment, symbols, step_s, horizon, fresh_s)
                 if t > covered_until.get(segment.date, -math.inf)]
        if not times:
            continue
        segments_used += 1
        placements += len(times)
        covered_until[segment.date] = segment.span(symbols)[1]
        ev_a, ev_b = segment.events[leg_a.symbol], segment.events[leg_b.symbol]
        for t in times:
            for tactic, wait in grid:
                for rule in FILL_RULES:
                    for symbol in symbols:
                        ev, inst = segment.events[symbol], instruments[symbol]
                        for side in (BUY, SELL):
                            outcome = simulate_order(ev, side, t, tactic, wait, rule, inst.ref_contracts)
                            leg_samples.setdefault((symbol, side, tactic, wait, rule), []).append(
                                leg_sample(ev, outcome, markout_s))
                    for direction in DIRECTIONS:
                        pair_samples.setdefault((direction, tactic, wait, rule), []).append(
                            simulate_two_leg(ev_a, ev_b, direction, t, tactic, wait, rule,
                                             hedge_delay_s=hedge_delay_s, markout_s=markout_s,
                                             leg_a=leg_a, leg_b=leg_b))

    dates = sorted({s.date for s in segments})
    common = {"data_date": ",".join(dates), "segments": len(segments), "pnl_basis": PNL_BASIS}

    def legs(symbol, side, tactic, wait, rule):
        sides = (BUY, SELL) if side == BOTH else (side,)
        return [s for sd in sides for s in leg_samples.get((symbol, sd, tactic, wait, rule), [])]

    def pairs(direction, tactic, wait, rule):
        dirs = DIRECTIONS if direction == BOTH else (direction,)
        return [s for d in dirs for s in pair_samples.get((d, tactic, wait, rule), [])]

    def pooled(side_or_direction):
        return 2 if side_or_direction == BOTH else 1

    # ---- round trips first: they define the verdict of each tactic
    exits = [(MARKET, 0.0)] + [(CROSS, w) for w in waits]
    round_trips: dict = {}
    for direction in DIRECTIONS + (BOTH,):
        for entry_tactic, entry_wait in grid:
            for exit_tactic, exit_wait in exits:
                for rule in FILL_RULES:
                    entry = summarise_two_leg(pairs(direction, entry_tactic, entry_wait, rule),
                                              pooled(direction))
                    exit_ = summarise_two_leg(pairs(opposite_direction(direction), exit_tactic,
                                                    exit_wait, rule), pooled(direction))
                    summary = summarise_round_trip(entry, exit_)
                    summary["independent_placements"] = independent_placements(
                        summary["placements"], step_s, max(entry_wait, exit_wait))
                    round_trips[(direction, entry_tactic, entry_wait, exit_tactic, exit_wait, rule)] = summary

    def round_trip_verdict(direction, entry_tactic, entry_wait, exit_tactic, exit_wait):
        if entry_tactic == MARKET and exit_tactic == MARKET:
            return "baseline", "all_market_reference"
        key = (direction, entry_tactic, entry_wait, exit_tactic, exit_wait)
        strict, cons, opt = (round_trips[key + (rule,)] for rule in FILL_RULES)
        market = round_trips[(direction, MARKET, 0.0, MARKET, 0.0, CONSERVATIVE)]
        return decide_verdict(
            placements=cons["independent_placements"], fill_prob_conservative=cons["fill_prob"],
            cost_conservative=cons["cost_krw"], cost_optimistic=opt["cost_krw"],
            market_cost=market["cost_krw"], se_conservative=cons["cost_krw_se"],
            se_market=market["cost_krw_se"], markout_conservative=cons["markout30_cost_krw"],
            markout_market=market["markout30_cost_krw"], cost_strict=strict["cost_krw"],
            se_strict=strict["cost_krw_se"], min_placements=min_placements,
            min_fill_prob=min_fill_prob)

    tactic_verdicts = {(tactic, wait): round_trip_verdict(BOTH, tactic, wait, MARKET, 0.0)
                       for tactic, wait in grid}

    rows = []
    for symbol in symbols:
        inst = instruments[symbol]
        for side in (BUY, SELL, BOTH):
            market = summarise_leg(legs(symbol, side, MARKET, 0.0, CONSERVATIVE), inst, pooled(side))
            for tactic, wait in grid:
                for rule in FILL_RULES:
                    if tactic == MARKET and rule != CONSERVATIVE:
                        continue
                    summary = summarise_leg(legs(symbol, side, tactic, wait, rule), inst, pooled(side))
                    if tactic == MARKET:
                        verdict = ("baseline", "market_reference")
                    elif symbol == leg_a.symbol:
                        verdict = tactic_verdicts[(tactic, wait)]
                    else:
                        verdict = ("not_evaluated", "leg_B_is_always_sent_at_market_in_the_two_leg_design")
                    independent = independent_placements(summary["placements"], step_s, wait)
                    rows.append({
                        **common, **summary, "row_type": "single_leg", "symbol": symbol,
                        "side": side, "tactic": tactic, "wait_s": wait,
                        "fill_rule": "n/a" if tactic == MARKET else rule,
                        "independent_placements": independent,
                        "ref_contracts": inst.ref_contracts, "multiplier": inst.multiplier,
                        "cost_incl_fees_krw": summary["cost_krw"] + summary["fees_krw"],
                        "market_cost_krw": market["cost_krw"],
                        "saving_vs_market_krw": market["cost_krw"] - summary["cost_krw"],
                        "verdict": verdict[0], "verdict_reason": verdict[1],
                        "sample_warning": _warning(independent, summary["fills"], wait, step_s),
                    })
    pair_label = f"{leg_a.symbol}+{leg_b.symbol}"
    pair_size = f"{leg_a.ref_contracts}+{leg_b.ref_contracts}"
    for direction in DIRECTIONS + (BOTH,):
        market = summarise_two_leg(pairs(direction, MARKET, 0.0, CONSERVATIVE), pooled(direction))
        for tactic, wait in grid:
            for rule in FILL_RULES:
                if tactic == MARKET and rule != CONSERVATIVE:
                    continue
                summary = summarise_two_leg(pairs(direction, tactic, wait, rule), pooled(direction))
                verdict = ("baseline", "all_market_reference") if tactic == MARKET \
                    else tactic_verdicts[(tactic, wait)]
                notional = summary["a_notional_krw"]
                independent = independent_placements(summary["placements"], step_s, wait)
                rows.append({
                    **common, **summary, "row_type": "two_leg_entry", "symbol": pair_label,
                    "side": direction, "tactic": tactic, "wait_s": wait,
                    "fill_rule": "n/a" if tactic == MARKET else rule,
                    "independent_placements": independent, "ref_contracts": pair_size,
                    "cost_incl_fees_krw": summary["cost_krw"] + summary["fees_krw"],
                    "cost_bp_of_leg_a_notional": summary["cost_krw"] / notional * 1e4 if notional else NAN,
                    "market_cost_krw": market["cost_krw"],
                    "saving_vs_market_krw": market["cost_krw"] - summary["cost_krw"],
                    "verdict": verdict[0], "verdict_reason": verdict[1],
                    "sample_warning": _warning(independent, summary["fills"], wait, step_s),
                })
    for (direction, e_tactic, e_wait, x_tactic, x_wait, rule), summary in round_trips.items():
        all_market = e_tactic == MARKET and x_tactic == MARKET
        if all_market and rule != CONSERVATIVE:
            continue
        market = round_trips[(direction, MARKET, 0.0, MARKET, 0.0, CONSERVATIVE)]
        verdict = round_trip_verdict(direction, e_tactic, e_wait, x_tactic, x_wait)
        rows.append({
            **common, **summary, "row_type": "round_trip", "symbol": pair_label, "side": direction,
            "tactic": e_tactic, "wait_s": e_wait, "exit_tactic": x_tactic, "exit_wait_s": x_wait,
            "fill_rule": "n/a" if all_market else rule, "ref_contracts": pair_size,
            "market_cost_krw": market["cost_krw"],
            "saving_vs_market_krw": market["cost_krw"] - summary["cost_krw"],
            "verdict": verdict[0], "verdict_reason": verdict[1],
            "sample_warning": _warning(summary["independent_placements"], summary["fills"],
                                       max(e_wait, x_wait), step_s),
        })
    obs = OBSERVED_ROUND_TRIP
    obs_cost = obs["leg_a_krw"] + obs["leg_b_krw"]
    rows.append({
        **common, "row_type": "observed_real_round_trip", "symbol": pair_label, "side": SELL_A_BUY_B,
        "tactic": MARKET, "wait_s": 0.0, "exit_tactic": MARKET, "exit_wait_s": 0.0, "fill_rule": "n/a",
        "placements": 1, "independent_placements": 1, "orders": 1, "fills": 1, "fill_prob": 1.0,
        "cost_krw": obs_cost, "leg_a_cost_krw": obs["leg_a_krw"], "leg_b_cost_krw": obs["leg_b_krw"],
        "fees_krw": obs["fees_krw"], "cost_incl_fees_krw": obs_cost + obs["fees_krw"],
        "cost_bp_of_leg_a_notional": obs_cost / (obs["a_mid"] * leg_a.multiplier * obs["contracts_a"]) * 1e4,
        "ref_contracts": f"{obs['contracts_a']}+1", "verdict": "observed",
        "verdict_reason": "real DEMO fills, not simulated",
        "sample_warning": "one real round trip with 16 contracts of A; leg B figure includes "
                          "the mid move while the position was held",
        "pnl_basis": "real fill prices, entry vs exit; fees separate",
    })
    return {
        "rows": rows, "coverage": _coverage(segments, symbols), "placements": placements,
        "segments": len(segments), "segments_used": segments_used, "dates": dates,
        "runs": sorted({s.run for s in segments}),
        "bad_lines": sum(s.stats.get("bad_lines", 0) for s in segments),
        "bad_time": sum(s.stats.get("bad_time", 0) for s in segments),
        "tactic_verdicts": tactic_verdicts, "round_trips": round_trips,
        "params": {"step_s": step_s, "waits": waits, "hedge_delay_s": hedge_delay_s,
                   "markout_s": markout_s, "fresh_s": fresh_s, "min_placements": min_placements,
                   "min_fill_prob": min_fill_prob},
        "instruments": (leg_a, leg_b),
    }


# --------------------------------------------------------------------------- output

COLUMNS = [
    "row_type", "data_date", "segments", "symbol", "side", "tactic", "wait_s", "exit_tactic",
    "exit_wait_s", "fill_rule", "placements", "independent_placements", "orders", "fills",
    "fill_prob", "passive_fill_share", "quote_first_fill_share", "wait_mean_s", "wait_median_s",
    "cost_ticks", "cost_bp", "cost_krw", "cost_krw_se", "leg_a_cost_krw", "leg_b_cost_krw",
    "adverse_place_to_fill_ticks", "adverse_fill_to_30s_ticks", "markout30_cost_ticks",
    "markout30_cost_krw", "missed_drift_ticks", "missed_drift_krw", "hedge_drift_krw_mean",
    "hedge_abs_drift_krw_mean", "hedge_abs_drift_krw_p95", "fees_krw", "cost_incl_fees_krw",
    "cost_bp_of_leg_a_notional", "market_cost_krw", "saving_vs_market_krw", "depth_short_share",
    "queue_ahead_median", "at_price_volume_median", "ref_contracts", "multiplier", "verdict",
    "verdict_reason", "sample_warning", "pnl_basis",
]


def _cell(value):
    if value is None:
        return ""
    if isinstance(value, (float, np.floating)):
        value = float(value)
        if math.isnan(value):
            return ""
        return str(int(value)) if value == int(value) else f"{value:.4f}".rstrip("0").rstrip(".")
    return value


def write_csv(result: dict, path) -> None:
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for row in result["rows"]:
            writer.writerow({key: _cell(row.get(key)) for key in COLUMNS})


def _find(rows, **match):
    for row in rows:
        if all(row.get(key) == value for key, value in match.items()):
            return row
    return None


def _num(value, digits=0, signed=False) -> str:
    if _isnan(value):
        return "-"
    return f"{value:{'+' if signed else ''},.{digits}f}"


def _cells(rows, digits, key, signed=False, **match) -> str:
    """'strict / conservative / optimistic' cell for one metric."""
    out = []
    for rule in FILL_RULES:
        row = _find(rows, fill_rule=rule, **match)
        out.append(_num(row.get(key, NAN) if row else NAN, digits, signed))
    return " / ".join(out)


def _label(tactic, wait) -> str:
    short = {MARKET: "market", CANCEL: "join_cancel", CROSS: "join_then_cross"}[tactic]
    return short if tactic == MARKET else f"{short}({int(wait)}s)"


def _short_reason(reason: str) -> str:
    return ";".join(part.split("(")[0] for part in reason.split(";"))


def render_markdown(result: dict) -> str:
    """Korean plain-fact report, at most 60 lines."""
    rows, params = result["rows"], result["params"]
    leg_a, leg_b = result["instruments"]
    waits = params["waits"]
    show = sorted({waits[min(1, len(waits) - 1)], waits[-1]})
    cov = result["coverage"]
    lines = [
        "# 실행비용 연구: 시장가 vs 패시브 지정가 (오프라인 재생, 주문 없음)",
        f"- 자료: {', '.join(result['dates'])} NH 국내 DEMO 웹소켓, run {len(result['runs'])}개 → 구간 "
        f"{result['segments']}개(배치가 가능한 길이의 구간 {result['segments_used']}개), 배치 {result['placements']}회"
        f"({int(params['step_s'])}초 간격, 두 종목 호가가 {int(params['fresh_s'])}초 이내일 때만). "
        f"파싱 실패 줄 {result['bad_lines']}개, 시각 불량 메시지 {result['bad_time']}개 제외.",
        f"- 단위: 비용은 배치 시점 mid 대비(+가 손해), KRW는 A {leg_a.ref_contracts}계약×{int(leg_a.multiplier)}, "
        f"B {leg_b.ref_contracts}계약×{int(leg_b.multiplier):,}, 수수료 별도. 셀은 `엄격 / 보수적 / 낙관적` 체결규칙 순서"
        "(엄격=지정가를 뚫은 체결량이 내 수량 이상, 보수적=뚫는 체결 또는 반대호가 도달, 낙관적=내 가격 체결도 포함).",
        "## 자료 범위",
        "| 종목 | 사용 분 | 호가 | 체결 | 누적거래량 누락(수량 비중) | 누락 점프 | 중복 제거 | 수신지연 p50/p99/최대(s) |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for inst in (leg_a, leg_b):
        c = cov[inst.symbol]
        lines.append(
            f"| {inst.symbol} | {c['minutes']:.1f} | {c['quotes']:,} | {c['trades']:,} | "
            f"{_num(c['missing_volume_share'] * 100, 2)}% | {c['cum_jumps']:,}회 | {c['dup_dropped']:,} | "
            f"{_num(c['delay_p50_s'], 2)}/{_num(c['delay_p99_s'], 2)}/{_num(c['delay_max_s'], 2)} |")
    lines += [
        f"## 단일 레그 A({leg_a.symbol}, 매수·매도 합산)",
        "| 전술 | 체결확률 | 대기 중앙값(s) | 비용(틱) | 비용(KRW) | 30초 마크아웃 비용(KRW) | 미체결 시 mid 이탈(틱) |",
        "|---|---|---|---|---|---|---|",
    ]
    for tactic, wait in [(MARKET, 0.0)] + [(CANCEL, w) for w in show] + [(CROSS, w) for w in show]:
        m = dict(row_type="single_leg", symbol=leg_a.symbol, side=BOTH, tactic=tactic, wait_s=wait)
        if tactic == MARKET:
            r = _find(rows, **m)
            lines.append(f"| market | 1.00 | 0 | {_num(r['cost_ticks'], 2, True)} | {_num(r['cost_krw'], 0, True)} | "
                         f"{_num(r['markout30_cost_krw'], 0, True)} | - |")
        else:
            lines.append(
                f"| {_label(tactic, wait)} | {_cells(rows, 2, 'fill_prob', **m)} | {_cells(rows, 0, 'wait_median_s', **m)} | "
                f"{_cells(rows, 2, 'cost_ticks', True, **m)} | {_cells(rows, 0, 'cost_krw', True, **m)} | "
                f"{_cells(rows, 0, 'markout30_cost_krw', True, **m)} | {_cells(rows, 2, 'missed_drift_ticks', True, **m)} |")
    lines += [
        f"## 2-레그 진입 (A 패시브 → A 체결 {params['hedge_delay_s']:g}초 뒤 B 시장가, 양방향 합산)",
        "| A 전술 | 체결확률 | 진입비용(KRW) | 그중 B 레그(KRW) | A 대기 중 B mid 이동 abs 평균/p95(KRW, 보수적) | 시장가 대비 절감(KRW) |",
        "|---|---|---|---|---|---|",
    ]
    for tactic, wait in tactic_grid(waits):
        m = dict(row_type="two_leg_entry", side=BOTH, tactic=tactic, wait_s=wait)
        if tactic == MARKET:
            r = _find(rows, **m)
            lines.append(f"| market | 1.00 | {_num(r['cost_krw'], 0, True)} | {_num(r['leg_b_cost_krw'], 0, True)} | "
                         f"{_num(r['hedge_abs_drift_krw_mean'])}/{_num(r['hedge_abs_drift_krw_p95'])} | 0 |")
        else:
            cons = _find(rows, fill_rule=CONSERVATIVE, **m)
            lines.append(
                f"| {_label(tactic, wait)} | {_cells(rows, 2, 'fill_prob', **m)} | {_cells(rows, 0, 'cost_krw', True, **m)} | "
                f"{_cells(rows, 0, 'leg_b_cost_krw', True, **m)} | {_num(cons['hedge_abs_drift_krw_mean'])}/"
                f"{_num(cons['hedge_abs_drift_krw_p95'])} | {_cells(rows, 0, 'saving_vs_market_krw', True, **m)} |")
    lines += [
        "## 왕복 (진입 → 청산, 양방향 합산; 손절 청산은 시장가만 가능, 비용은 성사된 왕복 기준)",
        "| 진입 → 청산 | 왕복 성사확률 | 왕복비용(KRW) | A 명목 대비(bp) | 수수료 포함(KRW) | 판정 |",
        "|---|---|---|---|---|---|",
    ]
    combos = [(t, w, MARKET, 0.0) for t, w in tactic_grid(waits)] + [(CROSS, w, CROSS, w) for w in show]
    for e_tactic, e_wait, x_tactic, x_wait in combos:
        m = dict(row_type="round_trip", side=BOTH, tactic=e_tactic, wait_s=e_wait,
                 exit_tactic=x_tactic, exit_wait_s=x_wait)
        name = f"{_label(e_tactic, e_wait)} → {_label(x_tactic, x_wait)}"
        if e_tactic == MARKET:
            r = _find(rows, **m)
            lines.append(f"| {name} | 1.00 | {_num(r['cost_krw'], 0, True)} (se {_num(r['cost_krw_se'])}) | "
                         f"{_num(r['cost_bp_of_leg_a_notional'], 1)} | {_num(r['cost_incl_fees_krw'], 0, True)} | 기준 |")
        else:
            r = _find(rows, fill_rule=CONSERVATIVE, **m)
            lines.append(
                f"| {name} | {_cells(rows, 2, 'fill_prob', **m)} | {_cells(rows, 0, 'cost_krw', True, **m)} | "
                f"{_cells(rows, 1, 'cost_bp_of_leg_a_notional', **m)} | {_cells(rows, 0, 'cost_incl_fees_krw', True, **m)} | "
                f"{r['verdict']} |")
    obs = _find(rows, row_type="observed_real_round_trip")
    lines.append(
        f"- 실제 DEMO 시장가 왕복 1건(A 16계약): 비용 {_num(obs['cost_krw'])} (A {_num(obs['leg_a_cost_krw'])}, "
        f"B {_num(obs['leg_b_cost_krw'])}) + 수수료 {_num(obs['fees_krw'])} = {_num(obs['cost_incl_fees_krw'])} KRW. "
        "B 금액에는 보유 중 mid 이동이 섞여 있어 모형의 순수 실행비용과 직접 같지 않다.")
    verified = [_label(t, w) for (t, w), v in result["tactic_verdicts"].items() if v[0] == VERIFIED]
    verified_rt = sum(1 for r in rows if r["row_type"] == "round_trip" and r["verdict"] == VERIFIED
                      and r["fill_rule"] == CONSERVATIVE)
    grouped: dict = {}
    for (tactic, wait), (verdict, reason) in result["tactic_verdicts"].items():
        if verdict == NOT_VERIFIED:
            grouped.setdefault(_short_reason(reason), []).append(_label(tactic, wait))
    reason_lines = [f"- not_verified [{reason}]: {', '.join(names)}" for reason, names in grouped.items()]
    queue = _find(rows, row_type="single_leg", symbol=leg_a.symbol, side=BOTH, tactic=CANCEL,
                  wait_s=waits[-1], fill_rule=OPTIMISTIC)
    tail = [
        f"- 기준: 보수적 규칙에서 시장가보다 싸고(2 표준오차 초과) 체결확률 ≥ {int(params['min_fill_prob'] * 100)}%, "
        f"겹치지 않는 배치 ≥ {params['min_placements']}회, 체결 30초 뒤 mid 기준으로도 싸고, 엄격 규칙에서도 절감이 확인될 때만 verified_saving.",
        "## 한계",
        "- 하루치 한 세션의 DEMO 피드뿐이다. 다른 날·실계좌 호가에서 같은 값이 나온다는 근거가 없다.",
        f"- 대기열 순번을 모른다. A는 배치 시 내 쪽 최우선 잔량 중앙값 {_num(queue['queue_ahead_median'])}계약, 그 뒤 {int(waits[-1])}초 동안 "
        f"내 가격에서 체결된 수량 중앙값 {_num(queue['at_price_volume_median'])}계약이라, 순번·수량을 무시한 낙관적 규칙은 도달하기 어려운 상한이다. "
        "A 호가는 1틱 밀렸다 되돌아오는 일이 잦아 보수적 규칙의 '반대호가 도달' 체결도 실제 체결이 보장되지 않는다(엄격 규칙이 하한).",
        "- 실제 지정가 주문 체결은 한 건도 관측하지 않았다. 엔진은 시장가(`ord_tp_cd 2`)만 지원한다.",
        "- 피드 결함: 체결 누락(위 표), 2–5초 지연 메시지, 거래소 시각 1초 해상도(같은 초 안의 순서 불명 → 배치 초의 사건은 체결로 치지 않음).",
        f"- 배치가 {int(params['step_s'])}초 간격이라 W가 더 길면 표본이 겹친다. 표준오차는 독립 가정이라 실제보다 작다.",
        "- 주문 전송 지연과 호가 잔량 초과분의 미끄러짐은 모형에 없다(시장가는 배치 시점 최우선 호가 전량 체결 가정). join_cancel 비용은 체결된 경우만의 조건부 값이다.",
    ]
    head = [
        "## 판정 (전술별: 진입=해당 전술, 청산=시장가 왕복 기준)",
        f"- verified_saving: {', '.join(verified) if verified else '없음'}. "
        f"패시브 청산 조합을 포함한 왕복 {sum(1 for r in rows if r['row_type'] == 'round_trip' and r['fill_rule'] == CONSERVATIVE)}"
        f"개 조합 중 verified_saving {verified_rt}개.",
    ]
    if len(lines) + len(head) + len(reason_lines) + len(tail) > 60:
        reason_lines = ["- not_verified: " + " / ".join(f"[{reason}] {', '.join(names)}"
                                                        for reason, names in grouped.items())]
    lines += head + reason_lines + tail
    if len(lines) > 60:
        raise ValueError(f"report has {len(lines)} lines, limit is 60")
    return "\n".join(lines) + "\n"


def write_outputs(result: dict, out_dir) -> tuple[Path, Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    csv_path, md_path = out / "execution_cost_comparison.csv", out / "execution_study.md"
    write_csv(result, csv_path)
    md_path.write_text(render_markdown(result), encoding="utf-8")
    return csv_path, md_path


def main(argv=None) -> int:
    default_results = Path(__file__).resolve().parents[1] / "Opportunity Engine" / "results"
    parser = argparse.ArgumentParser(description="Offline market-vs-limit execution cost study.")
    parser.add_argument("--runs", nargs="+", required=True, help="run folder glob patterns")
    parser.add_argument("--results-dir", default=str(default_results))
    parser.add_argument("--out", required=True)
    parser.add_argument("--step", type=float, default=30.0, help="seconds between placements")
    parser.add_argument("--waits", type=float, nargs="+", default=list(DEFAULT_WAITS))
    parser.add_argument("--gap", type=float, default=10.0, help="feed silence that splits a segment")
    args = parser.parse_args(argv)
    paths = resolve_runs(args.results_dir, args.runs)
    if not paths:
        parser.error("no run folder with a non-empty ws_messages.jsonl matched")
    segments = []
    for path in paths:
        segments.extend(load_ws_file(path, gap_s=args.gap))
    result = run_study(segments, step_s=args.step, waits=args.waits)
    csv_path, md_path = write_outputs(result, args.out)
    print(f"runs={len(paths)} segments={result['segments']} placements={result['placements']}")
    for (tactic, wait), (verdict, reason) in result["tactic_verdicts"].items():
        print(f"{_label(tactic, wait)}: {verdict} [{reason}]")
    print(f"wrote {csv_path} and {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
