"""Deterministic technical summaries computed in Python, identical for every agent.

The LLM never computes prices or indicators itself; it only sees these numbers. All inputs are COMPLETED bars whose
end time is <= the decision time (enforced by the snapshot builders, tested in tests/test_replay.py).
"""
from __future__ import annotations

import math

import pandas as pd

INDICATOR_DEFS = {
    "ret_5m_pct": "close-to-close return of the last completed 5-minute bar, %",
    "ret_30m_pct": "return over the last 6 completed bars, %",
    "ret_3h_pct": "return over the last 36 completed bars, %",
    "vol_30m_pct": "std of 5-minute returns over the last 6 bars, %",
    "vol_3h_pct": "std of 5-minute returns over the last 36 bars, %",
    "atr14": "average true range of the last 14 bars, price units",
    "atr14_ticks": "ATR14 / tick size",
    "sma12": "simple moving average of the last 12 closes (1 hour)",
    "sma36": "simple moving average of the last 36 closes (3 hours)",
    "rsi14": "Wilder RSI over 14 bars (0-100)",
    "range_3h_pos": "position of the last close inside the 3-hour high-low range (0 = low, 1 = high)",
    "vol_ratio": "last 6 bars volume / mean 6-bar volume over the lookback",
}


def _r(x, n=4):
    return None if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))) else round(float(x), n)


def compute(bars: pd.DataFrame, tick_size: float) -> dict:
    """`bars`: completed bars sorted by time with open/high/low/close/volume."""
    n = len(bars)
    if n < 2:
        return {k: None for k in INDICATOR_DEFS}
    c = bars["close"].astype(float)
    h, l = bars["high"].astype(float), bars["low"].astype(float)
    rets = c.pct_change() * 100

    def ret(k):
        return (c.iloc[-1] / c.iloc[-1 - k] - 1) * 100 if n > k else None

    prev = c.shift(1)
    tr = pd.concat([h - l, (h - prev).abs(), (l - prev).abs()], axis=1).max(axis=1)
    atr = tr.tail(14).mean()
    delta = c.diff()
    gain = delta.clip(lower=0).tail(14).mean()
    loss = (-delta.clip(upper=0)).tail(14).mean()
    rsi = 100.0 if loss == 0 and gain > 0 else (50.0 if loss == 0 else 100 - 100 / (1 + gain / loss))
    hi3, lo3 = h.tail(36).max(), l.tail(36).min()
    v = bars["volume"].astype(float)
    blocks = [v.iloc[max(0, i - 6):i].sum() for i in range(6, n + 1, 6)]
    vol_ratio = v.tail(6).sum() / (sum(blocks) / len(blocks)) if blocks and sum(blocks) > 0 else None
    return {
        "ret_5m_pct": _r(ret(1)), "ret_30m_pct": _r(ret(6)), "ret_3h_pct": _r(ret(min(36, n - 1))),
        "vol_30m_pct": _r(rets.tail(6).std()), "vol_3h_pct": _r(rets.tail(36).std()),
        "atr14": _r(atr, 6), "atr14_ticks": _r(atr / tick_size, 2),
        "sma12": _r(c.tail(12).mean(), 6), "sma36": _r(c.tail(36).mean(), 6), "rsi14": _r(rsi, 2),
        "range_3h_pos": _r((c.iloc[-1] - lo3) / (hi3 - lo3), 3) if hi3 > lo3 else None,
        "vol_ratio": _r(vol_ratio, 3),
    }
