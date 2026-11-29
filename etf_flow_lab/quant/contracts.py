"""KRX single-stock futures contract arithmetic (multiplier, tick, notional, expiry calendar).

Sources: KRX global spec page GLB0201040401 (multiplier 10 shares, tick table, LTD = 2nd Thursday, moved earlier
on a holiday); NH stk_fut_opt.mst master (field `ctrt_size`=10, expiry dates). See research/sources/SOURCE_NOTES_KRX.md.
"""
from __future__ import annotations

from datetime import date, timedelta

MULTIPLIER = 10  # shares per contract (KRX spec, NH master ctrt_size=10)

# (upper bound exclusive, tick in KRW) — KRX stock futures tick table
_TICKS = ((2_000, 1), (5_000, 5), (20_000, 10), (50_000, 50), (200_000, 100), (500_000, 500), (float("inf"), 1_000))

# KRX non-trading weekdays (2026 from KRX-sourced calendar notes; 2027 partial, UNVERIFIED beyond May)
HOLIDAYS = {
    date(2025, 12, 25), date(2025, 12, 31),
    date(2026, 1, 1), date(2026, 2, 16), date(2026, 2, 17), date(2026, 2, 18), date(2026, 3, 2),
    date(2026, 5, 1), date(2026, 5, 5), date(2026, 5, 25), date(2026, 6, 3), date(2026, 7, 17),
    date(2026, 8, 17), date(2026, 9, 24), date(2026, 9, 25), date(2026, 10, 5), date(2026, 10, 9),
    date(2026, 12, 25), date(2026, 12, 31),
    date(2027, 1, 1), date(2027, 2, 5), date(2027, 2, 8), date(2027, 3, 1), date(2027, 5, 5), date(2027, 5, 13),
}


def tick_size(price: float) -> int:
    if price is None or price <= 0:
        raise ValueError("price must be positive")
    for bound, tick in _TICKS:
        if price < bound:
            return tick
    raise AssertionError("unreachable")


def tick_value(price: float) -> float:
    """KRW value of one tick for one contract."""
    return tick_size(price) * MULTIPLIER


def notional(price: float, contracts: float) -> float:
    return price * MULTIPLIER * contracts


def is_trading_day(d: date) -> bool:
    return d.weekday() < 5 and d not in HOLIDAYS


def add_trading_days(d: date, n: int) -> date:
    step = 1 if n >= 0 else -1
    k = 0
    cur = d
    while k < abs(n):
        cur += timedelta(days=step)
        if is_trading_day(cur):
            k += 1
    return cur


def trading_days_between(a: date, b: date) -> list[date]:
    """Trading days in [a, b] inclusive."""
    out, cur = [], a
    while cur <= b:
        if is_trading_day(cur):
            out.append(cur)
        cur += timedelta(days=1)
    return out


def last_trading_day(year: int, month: int) -> date:
    """2nd Thursday of the month, moved to the previous trading day if it is a holiday."""
    d = date(year, month, 1)
    while d.weekday() != 3:
        d += timedelta(days=1)
    d += timedelta(days=7)
    while not is_trading_day(d):
        d -= timedelta(days=1)
    return d


def contract_code(underlying_prefix: str, year: int, month: int) -> str:
    """NH/KRX short code, e.g. ('A11', 2026, 12) -> 'A116C000'. Month 10/11/12 -> A/B/C."""
    m = "123456789ABC"[month - 1]
    return f"{underlying_prefix}{year % 10}{m}000"


def front_and_next(d: date) -> tuple[tuple[int, int], tuple[int, int]]:
    """(front, next) contract (year, month) on trading date d: the front month rolls after its LTD."""
    y, m = d.year, d.month
    if d > last_trading_day(y, m):
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
    return (y, m), (ny, nm)
