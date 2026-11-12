"""Deterministic synthetic two-leg panels for research tests. No market data, no network."""
from __future__ import annotations

import numpy as np
import pandas as pd

from week04.research import data


def synthetic_panel(days=6, bars=200, *, seed=11, beta=1.2, reversion=0.08, noise=0.0004,
                    a_price=180_000.0, b_price=800.0, with_beta=True):
    rng = np.random.default_rng(seed)
    frames = []
    for d in range(days):
        day = f"2026-10-{d + 1:02d}"
        market = np.cumsum(rng.normal(0, 0.0005, bars))
        residual = np.zeros(bars)
        for i in range(1, bars):
            residual[i] = (1 - reversion) * residual[i - 1] + rng.normal(0, noise)
        b = b_price * np.exp(market)
        a = a_price * np.exp(beta * market + residual)
        ts = pd.date_range(f"{day} 09:00", periods=bars, freq="1min")
        frame = pd.DataFrame({
            "ts": ts, "a_open": np.roll(a, 1), "a_high": a * 1.0002, "a_low": a * 0.9998, "a_close": a,
            "a_volume": rng.integers(50, 500, bars).astype(float),
            "b_open": np.roll(b, 1), "b_high": b * 1.0001, "b_low": b * 0.9999, "b_close": b,
            "b_volume": rng.integers(5, 50, bars).astype(float)})
        frame.loc[0, ["a_open", "b_open"]] = [a[0], b[0]]
        frame["date"] = day
        frame["bar"] = np.arange(bars)
        frame["tod"] = np.arange(bars) / data.SESSION_MINUTES
        frame["hhmm"] = frame["ts"].dt.strftime("%H:%M")
        frame["a_symbol"], frame["b_symbol"] = "SYN_A", "SYN_B"
        frame["stale"] = False
        frame["beta"] = beta if with_beta else np.nan
        frame["spread"] = np.log(frame["a_close"] / a[0]) - beta * np.log(frame["b_close"] / b[0])
        frames.append(frame)
    return pd.concat(frames, ignore_index=True)
