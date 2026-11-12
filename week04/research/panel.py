"""Gap-aware research panel (v2).

Differences from data.py (kept for reproducing the 2026-11-12 morning results):
- every session sits on the full 1-minute grid 09:00..15:34; a minute without a bar
  for either leg is a row with NaN prices and `present == False`, so a 30-minute
  outage is 30 missing rows, never two neighbouring bars;
- the contract used on each session is explicit (front month by a stated roll date)
  and reported next to the contract that would be ordered;
- the hedge beta comes from the estimators shared with the live engine
  (opportunity/hedge_beta.py), always from data before the session;
- the spread is the engine's formula: a/ref_a - 1 - beta * (b/ref_b - 1).
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import sys

import numpy as np
import pandas as pd

WEEK04 = Path(__file__).resolve().parents[1]
ENGINE = WEEK04 / "Opportunity Engine"
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from opportunity import hedge_beta  # noqa: E402

MINUTE_DIR = WEEK04 / "data" / "research" / "minute_bars"
DAILY_DIR = WEEK04 / "data" / "research" / "daily_bars"
SESSION_START, SESSION_MINUTES = "09:00", 395          # 09:00 .. 15:34
PRICE_COLUMNS = ("open", "high", "low", "close")
BETA_ESTIMATORS = ("daily_ols_20", "m5_ols_5d", "m5_huber_5d", "m5_ewma_10d")
ENGINE_ESTIMATOR = "daily_ols_20"                       # what the live engine computes today


@dataclass(frozen=True)
class LegSpec:
    """One leg: contracts in roll order. `(symbol, last_session)`; None = no end."""
    name: str
    contracts: tuple
    order_symbol: str            # contract that would be ordered on the next session

    def contract_on(self, day):
        for symbol, last in self.contracts:
            if last is None or day <= last:
                return symbol
        return None


def load_minute(symbol, day, directory=MINUTE_DIR):
    path = Path(directory) / f"{symbol}_{day}.csv"
    if not path.exists():
        return None
    frame = pd.read_csv(path, dtype={"date": str, "time": str})
    if frame.empty:
        return None
    frame["ts"] = pd.to_datetime(frame["date"] + " " + frame["time"])
    duplicates = int(frame.duplicated("ts").sum())
    frame = frame.drop_duplicates("ts").sort_values("ts").set_index("ts")
    frame = frame[list(PRICE_COLUMNS) + ["volume"]].astype("float64")
    frame.attrs["duplicates"] = duplicates
    return frame


def session_grid(day):
    return pd.date_range(f"{day} {SESSION_START}", periods=SESSION_MINUTES, freq="1min")


def quality(symbol, day, frame):
    """Per symbol-session data quality on the real-time grid."""
    grid = session_grid(day)
    if frame is None:
        return {"symbol": symbol, "date": day, "status": "missing_file", "bars": 0,
                "missing_minutes": SESSION_MINUTES, "gap_count": None, "max_gap_minutes": None}
    present = frame.index.intersection(grid)
    mask = pd.Series(grid.isin(present), index=grid)
    runs = (mask != mask.shift()).cumsum()[~mask]
    gaps = runs.value_counts()
    return {"symbol": symbol, "date": day, "status": "ok", "bars": int(len(present)),
            "missing_minutes": int((~mask).sum()), "gap_count": int(len(gaps)),
            "max_gap_minutes": int(gaps.max()) if len(gaps) else 0,
            "gaps_10min_or_more": int((gaps >= 10).sum()),
            "first_bar": frame.index.min().strftime("%H:%M"), "last_bar": frame.index.max().strftime("%H:%M"),
            "outside_grid_bars": int(len(frame) - len(present)), "duplicate_bars": frame.attrs.get("duplicates", 0),
            "zero_volume_bars": int((frame.loc[present, "volume"] <= 0).sum()),
            "volume": float(frame.loc[present, "volume"].sum())}


def load_daily(symbol, directory=DAILY_DIR):
    path = Path(directory) / f"{symbol}.csv"
    if not path.exists():
        return {}
    frame = pd.read_csv(path, dtype={"date": str})
    return {row.date: float(row.close) for row in frame.itertuples() if row.volume > 0 and row.close > 0}


# ---------------------------------------------------------------- beta from prior data only

def _five_minute_returns(sessions):
    xs, ys = [], []
    for frame in sessions:
        sampled = frame.iloc[::5]
        a, b = sampled["a_close"].to_numpy(), sampled["b_close"].to_numpy()
        for i in range(1, len(sampled)):
            if np.isfinite(a[i]) and np.isfinite(a[i - 1]) and np.isfinite(b[i]) and np.isfinite(b[i - 1]):
                ys.append(a[i] / a[i - 1] - 1)
                xs.append(b[i] / b[i - 1] - 1)
    return xs, ys


def estimate_beta(name, *, day, prior_sessions, daily_a, daily_b):
    """Returns the fit dict of hedge_beta (ready False when the data is not there).

    prior_sessions: earlier session frames of the same pair (oldest first).
    daily_a / daily_b: {date: close} of the contracts used on `day`.
    """
    if name == "daily_ols_20":
        days = sorted(d for d in set(daily_a) & set(daily_b) if d < day)[-21:]
        if len(days) < 21:
            return {"ready": False, "reason": "insufficient_daily_closes", "samples": max(0, len(days) - 1)}
        xs = hedge_beta.simple_returns([daily_b[d] for d in days])
        ys = hedge_beta.simple_returns([daily_a[d] for d in days])
        return {**hedge_beta.ols_fit(xs, ys), "samples": 20, "window": [days[0], days[-1]]}
    sessions = prior_sessions[-(10 if name == "m5_ewma_10d" else 5):]
    xs, ys = _five_minute_returns(sessions)
    if len(xs) < 60:
        return {"ready": False, "reason": "insufficient_intraday_returns", "samples": len(xs)}
    if name == "m5_ols_5d":
        fit = hedge_beta.ols_fit(xs, ys)
    elif name == "m5_huber_5d":
        fit = hedge_beta.huber_fit(xs, ys)
    elif name == "m5_ewma_10d":
        fit = hedge_beta.ewma_fit(xs, ys, halflife=78.0)      # one session of 5-minute returns
    else:
        raise ValueError(f"unknown beta estimator: {name}")
    return {**fit, "samples": len(xs), "window": [sessions[0]["date"].iloc[0], sessions[-1]["date"].iloc[0]]}


# ---------------------------------------------------------------- panel

def build(leg_a, leg_b, *, days, minute_dir=MINUTE_DIR, daily_dir=DAILY_DIR, min_present=200):
    """Returns (sessions, report).

    sessions: list of per-day frames on the full minute grid with a_*/b_* columns,
    `present`, `minute`, `tod`, `hhmm`, `date`, and one `beta_<estimator>` column per
    estimator (NaN when not estimable from prior data). `spread` is added by `with_spread`.
    report: {"quality": [...], "contract_map": [...], "sessions": [...]}.
    """
    sessions, quality_rows, contract_map, session_rows = [], [], [], []
    daily_cache = {}
    for day in sorted(days):
        symbol_a, symbol_b = leg_a.contract_on(day), leg_b.contract_on(day)
        raw_a = load_minute(symbol_a, day, minute_dir) if symbol_a else None
        raw_b = load_minute(symbol_b, day, minute_dir) if symbol_b else None
        quality_rows.append({"leg": "a", **quality(symbol_a, day, raw_a)})
        quality_rows.append({"leg": "b", **quality(symbol_b, day, raw_b)})
        contract_map.append({"date": day, "research_contract_a": symbol_a, "research_contract_b": symbol_b,
                             "order_contract_a": leg_a.order_symbol, "order_contract_b": leg_b.order_symbol,
                             "same_as_order_contract": (symbol_a, symbol_b) == (leg_a.order_symbol, leg_b.order_symbol)})
        if raw_a is None or raw_b is None:
            session_rows.append({"date": day, "status": "skipped", "reason": "missing_leg_file"})
            continue
        grid = session_grid(day)
        frame = pd.concat([raw_a.reindex(grid).add_prefix("a_"), raw_b.reindex(grid).add_prefix("b_")], axis=1)
        frame["present"] = frame["a_close"].notna() & frame["b_close"].notna()
        for column in frame.columns:           # a minute counts only when both legs have it
            if column != "present":
                frame.loc[~frame["present"], column] = np.nan
        frame = frame.reset_index(names="ts")
        frame["date"], frame["minute"] = day, np.arange(SESSION_MINUTES)
        frame["tod"] = frame["minute"] / SESSION_MINUTES
        frame["hhmm"] = frame["ts"].dt.strftime("%H:%M")
        frame["a_symbol"], frame["b_symbol"] = symbol_a, symbol_b
        present = int(frame["present"].sum())
        for symbol in (symbol_a, symbol_b):
            if symbol not in daily_cache:
                daily_cache[symbol] = load_daily(symbol, daily_dir)
        fits = {}
        for name in BETA_ESTIMATORS:
            fit = estimate_beta(name, day=day, prior_sessions=sessions,
                                daily_a=daily_cache[symbol_a], daily_b=daily_cache[symbol_b])
            fits[name] = fit
            frame[f"beta_{name}"] = fit["beta"] if fit.get("ready") and fit["beta"] > 0 else np.nan
        status = "ok" if present >= min_present else "thin"
        session_rows.append({"date": day, "status": status, "present_minutes": present,
                             "missing_minutes": SESSION_MINUTES - present, "a_symbol": symbol_a, "b_symbol": symbol_b,
                             **{f"beta_{name}": (round(fit["beta"], 6) if fit.get("ready") else None)
                                for name, fit in fits.items()},
                             **{f"r2_{name}": (round(fit["r_squared"], 4) if fit.get("ready") else None)
                                for name, fit in fits.items()}})
        sessions.append(frame)       # thin sessions still feed later intraday betas
    return sessions, {"quality": quality_rows, "contract_map": contract_map, "sessions": session_rows}


def with_spread(sessions, estimator, *, min_present=200):
    """Concatenate tradable sessions and attach `beta` and the engine-formula spread."""
    frames = []
    for frame in sessions:
        beta = frame[f"beta_{estimator}"].iloc[0]
        if not np.isfinite(beta) or frame["present"].sum() < min_present:
            continue
        frame = frame.copy()
        first = frame.index[frame["present"]][0]
        ref_a, ref_b = frame.at[first, "a_close"], frame.at[first, "b_close"]
        frame["beta"], frame["ref_a"], frame["ref_b"] = beta, ref_a, ref_b
        frame["spread"] = frame["a_close"] / ref_a - 1 - beta * (frame["b_close"] / ref_b - 1)
        frames.append(frame)
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def choose_estimator(sessions, train_days, *, tolerance=0.02):
    """Pick the beta estimator on TRAIN only, by hedge quality, not by PnL.

    Criterion: pooled variance of the next-session hedged 5-minute return
    r_a - beta * r_b, where beta was fitted on earlier data. Sessions where any estimator
    is unavailable are left out so all are compared on the same days. The engine's own
    estimator is kept unless another one lowers the residual std by more than `tolerance`.
    """
    train = [frame for frame in sessions if frame["date"].iloc[0] in set(train_days)]
    common = [frame for frame in train if all(np.isfinite(frame[f"beta_{n}"].iloc[0]) for n in BETA_ESTIMATORS)]
    scores = {}
    for name in BETA_ESTIMATORS:
        residuals = []
        for frame in common:
            xs, ys = _five_minute_returns([frame])
            beta = frame[f"beta_{name}"].iloc[0]
            residuals.extend(y - beta * x for x, y in zip(xs, ys))
        scores[name] = float(np.std(residuals)) if len(residuals) >= 100 else None
    available = {name: value for name, value in scores.items() if value is not None}
    if not available:
        return ENGINE_ESTIMATOR, {"scores": scores, "common_train_sessions": len(common),
                                  "rule": "no estimator comparable on train; engine estimator kept"}
    best = min(available, key=available.get)
    engine = available.get(ENGINE_ESTIMATOR)
    chosen = best
    if engine is not None and engine <= available[best] * (1 + tolerance):
        chosen = ENGINE_ESTIMATOR
    return chosen, {"scores_residual_std_5min": scores, "common_train_sessions": len(common), "best": best,
                    "chosen": chosen, "tolerance": tolerance,
                    "rule": "minimum next-session hedged 5-min residual std on train; engine estimator kept within tolerance"}
