"""Research panel: two legs' 1-minute bars aligned per session, with a strictly
prior-data hedge ratio and the beta-hedged spread.

Everything attached to a session row is known at that bar's close:
- ``beta`` of session d is estimated from sessions before d only;
- ``spread`` uses the session's own first bar as reference.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

WEEK04 = Path(__file__).resolve().parents[1]
BAR_DIR = WEEK04 / "data" / "research" / "minute_bars"
SESSION_MINUTES = 395  # 09:00 .. 15:34 continuous session bars returned by NH chart-minute
BAR_COLUMNS = ("open", "high", "low", "close", "volume")


def load_bars(symbol, day, directory=BAR_DIR):
    path = Path(directory) / f"{symbol}_{day}.csv"
    if not path.exists():
        return None
    frame = pd.read_csv(path, dtype={"date": str, "time": str})
    if frame.empty:
        return None
    frame["ts"] = pd.to_datetime(frame["date"] + " " + frame["time"])
    frame = frame.drop_duplicates("ts").sort_values("ts").set_index("ts")
    return frame[list(BAR_COLUMNS)].astype("float64")


def available_days(symbol, directory=BAR_DIR):
    prefix = f"{symbol}_"
    return sorted(path.stem[len(prefix):] for path in Path(directory).glob(f"{prefix}*.csv"))


def _session(a, b, day, pair):
    joined = a.add_prefix("a_").join(b.add_prefix("b_"), how="inner")
    if joined.empty:
        return None
    joined = joined.reset_index()
    joined["date"] = day
    joined["bar"] = np.arange(len(joined))
    minutes = (joined["ts"].dt.hour - 9) * 60 + joined["ts"].dt.minute
    joined["tod"] = (minutes / SESSION_MINUTES).clip(0.0, 1.0)
    joined["hhmm"] = joined["ts"].dt.strftime("%H:%M")
    joined["a_symbol"], joined["b_symbol"] = pair
    joined["stale"] = (joined["a_volume"] <= 0) | (joined["b_volume"] <= 0)
    return joined


def _prior_beta(sessions, step=5, min_samples=60):
    """OLS slope of leg-A on leg-B non-overlapping `step`-minute log returns."""
    xs, ys = [], []
    for frame in sessions:
        sampled = frame.iloc[::step]
        ra = np.log(sampled["a_close"]).diff().to_numpy()[1:]
        rb = np.log(sampled["b_close"]).diff().to_numpy()[1:]
        keep = np.isfinite(ra) & np.isfinite(rb)
        xs.append(rb[keep])
        ys.append(ra[keep])
    if not xs:
        return np.nan, np.nan, 0
    x, y = np.concatenate(xs), np.concatenate(ys)
    if len(x) < min_samples:
        return np.nan, np.nan, len(x)
    xc, yc = x - x.mean(), y - y.mean()
    sxx, syy = float(xc @ xc), float(yc @ yc)
    if sxx <= 1e-16 or syy <= 1e-16:
        return np.nan, np.nan, len(x)
    sxy = float(xc @ yc)
    return sxy / sxx, min(1.0, max(0.0, sxy * sxy / (sxx * syy))), len(x)


def build_panel(pairs, *, directory=BAR_DIR, beta_days=5, min_bars=300, days=None):
    """pairs: [(a_symbol, b_symbol), ...] in priority order (e.g. front month first).

    Returns (panel, meta). Sessions without a prior-data beta keep NaN ``beta`` and
    ``spread`` so no strategy can trade them; they still feed later sessions' beta.
    """
    candidates = sorted(set().union(*(set(available_days(a, directory)) & set(available_days(b, directory))
                                      for a, b in pairs))) if pairs else []
    if days is not None:
        candidates = [day for day in candidates if day in set(days)]
    sessions, meta = [], []
    for day in candidates:
        chosen = None
        for pair in pairs:
            a, b = load_bars(pair[0], day, directory), load_bars(pair[1], day, directory)
            if a is None or b is None:
                continue
            frame = _session(a, b, day, pair)
            if frame is not None and len(frame) >= min_bars:
                chosen = frame
                break
        if chosen is None:
            meta.append({"date": day, "status": "skipped", "reason": "insufficient_common_bars"})
            continue
        history = sessions[-beta_days:]
        beta, r2, samples = _prior_beta(history)
        chosen["beta"] = beta
        ref_a, ref_b = chosen["a_close"].iloc[0], chosen["b_close"].iloc[0]
        chosen["spread"] = (np.log(chosen["a_close"] / ref_a) - beta * np.log(chosen["b_close"] / ref_b)
                            if np.isfinite(beta) else np.nan)
        sessions.append(chosen)
        meta.append({"date": day, "status": "ok", "bars": int(len(chosen)),
                     "a_symbol": chosen["a_symbol"].iloc[0], "b_symbol": chosen["b_symbol"].iloc[0],
                     "beta": None if not np.isfinite(beta) else float(beta),
                     "beta_r_squared": None if not np.isfinite(r2) else float(r2),
                     "beta_samples": int(samples), "beta_sessions": [s["date"].iloc[0] for s in history],
                     "stale_bars": int(chosen["stale"].sum()),
                     "a_close_first": float(ref_a), "a_close_last": float(chosen["a_close"].iloc[-1]),
                     "b_close_first": float(ref_b), "b_close_last": float(chosen["b_close"].iloc[-1])})
    if not sessions:
        return pd.DataFrame(), meta
    panel = pd.concat(sessions, ignore_index=True)
    return panel, meta


def split_days(days, *, train=0.5, validation=0.25):
    """Chronological split by session. Never shuffled, never overlapping."""
    days = list(days)
    n = len(days)
    n_train = max(1, int(round(n * train)))
    n_val = max(1, int(round(n * validation))) if n >= 3 else 0
    n_train = min(n_train, max(1, n - n_val - (1 if n >= 3 else 0)))
    return {"train": days[:n_train], "validation": days[n_train:n_train + n_val],
            "test": days[n_train + n_val:]}
