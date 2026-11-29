"""H2 — contract-roll demand and calendar-spread arithmetic.

Roll windows are parameterised from extracted index rules (verified or not); the default schedule below is the
rule published on the KIWOOM single-stock futures leverage product pages (4 trading days: LTD-3 .. LTD), with
EQUAL daily weights as an UNVERIFIED placeholder until the index methodology confirms the weights.

Long-futures funds sell the near month and buy the next month; inverse funds (short futures) do the reverse.
Roll demand is computed on the fund's *disclosed* futures position and is kept separate from daily-reset demand
(the reset adjustment is applied to total exposure; the roll only moves an existing position between months),
so the two are never double counted.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from etf_flow_lab.quant.contracts import MULTIPLIER, add_trading_days, last_trading_day, trading_days_between


@dataclass(frozen=True)
class RollRule:
    start_offset: int = -3          # trading days relative to LTD
    end_offset: int = 0
    weights: tuple[float, ...] | None = None   # None -> equal weights (UNVERIFIED placeholder)
    target: str = "NEXT_MONTH"
    verified: bool = False
    source: str = ""


def roll_window(year: int, month: int, rule: RollRule) -> list[date]:
    ltd = last_trading_day(year, month)
    start = add_trading_days(ltd, rule.start_offset) if rule.start_offset else ltd
    end = add_trading_days(ltd, rule.end_offset) if rule.end_offset else ltd
    return trading_days_between(start, end)


def roll_weights(rule: RollRule, n_days: int) -> list[float]:
    if rule.weights is not None:
        if len(rule.weights) != n_days:
            raise ValueError("weights length does not match roll window")
        s = sum(rule.weights)
        return [w / s for w in rule.weights]
    return [1.0 / n_days] * n_days


def roll_schedule(near_position: float, year: int, month: int, rule: RollRule) -> list[dict]:
    """Daily contracts moved from near to next month. near_position signed (negative = short futures fund).

    Returns rows {date, near_trade, far_trade}: near_trade = -moved (closing), far_trade = +moved (opening).
    """
    days = roll_window(year, month, rule)
    w = roll_weights(rule, len(days))
    rows = []
    for d, wi in zip(days, w):
        moved = near_position * wi
        rows.append({"date": d, "near_trade": -moved, "far_trade": moved, "weight": wi})
    return rows


def spread(far_price: float, near_price: float) -> float:
    """Calendar spread = F_far - F_near (actual contract prices, never an adjusted continuous series)."""
    return far_price - near_price


def spread_pnl(entry_far: float, entry_near: float, exit_far: float, exit_near: float, qty: int) -> float:
    """P&L in KRW of a spread position: +qty = long far / short near (qty contracts each leg)."""
    if int(qty) != qty:
        raise ValueError("contract quantity must be an integer")
    return qty * MULTIPLIER * ((exit_far - entry_far) - (exit_near - entry_near))
