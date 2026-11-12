"""Mean-reversion diagnostics for a spread on the gap-aware minute grid.

Applications of the cited methods, not reproductions:
- Stuebinger & Endres (2018): rank pairs by the mean-reversion and jump behaviour of the
  spread itself instead of by return correlation;
- Leung & Li (2015): entry / exit / stop levels for an OU spread with transaction
  costs. Here the levels come from a deterministic discrete-time simulation of the fitted
  OU process (exact one-minute transition, fixed seed), not from the paper's
  continuous-time free-boundary solution.

Only consecutive present minutes form a transition, so gaps never enter an estimate.
A half-life is reported only when the AR(1) slope is inside (0, 1) and significant.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from . import factor_dsl as dsl

ADF_LAGS = 5
ADF_CRITICAL = {"1%": -3.44, "5%": -2.87, "10%": -2.57}     # constant, no trend, n ~ 400
JUMP_THRESHOLD = 4.0                                         # robust sigmas of a one-minute change
HORIZONS = (10, 15, 30, 45, 60)


def _transitions(frame):
    """(s[t-1], s[t]) for consecutive present minutes of one session."""
    s = frame["spread"].to_numpy()
    ok = np.isfinite(s[1:]) & np.isfinite(s[:-1])
    return s[:-1][ok], s[1:][ok]


def ar1(previous, current):
    """OLS of s[t] on s[t-1] with intercept. Returns slope, intercept, residual std, t-stat of (slope-1)."""
    n = len(previous)
    if n < 30 or np.std(previous) <= 1e-15:
        return None
    x = np.column_stack([np.ones(n), previous])
    coef, *_ = np.linalg.lstsq(x, current, rcond=None)
    resid = current - x @ coef
    sigma2 = float(resid @ resid) / (n - 2)
    cov = sigma2 * np.linalg.inv(x.T @ x)
    return {"n": n, "intercept": float(coef[0]), "slope": float(coef[1]), "resid_std": math.sqrt(sigma2),
            "t_unit_root": float((coef[1] - 1) / math.sqrt(cov[1, 1]))}


def ou_parameters(fit):
    """OU parameters per minute from an AR(1) fit; None when there is no valid mean reversion."""
    if fit is None or not 0.0 < fit["slope"] < 1.0:
        return None
    kappa = -math.log(fit["slope"])
    return {"kappa_per_minute": kappa, "mu": fit["intercept"] / (1 - fit["slope"]),
            "sigma_equilibrium": fit["resid_std"] / math.sqrt(1 - fit["slope"] ** 2),
            "sigma_per_sqrt_minute": fit["resid_std"] * math.sqrt(2 * kappa / (1 - fit["slope"] ** 2)),
            "half_life_minutes": math.log(2) / kappa}


def adf_statistic(series, lags=ADF_LAGS):
    """Augmented Dickey-Fuller t-statistic (constant, fixed lags) on gap-free stretches."""
    s = np.asarray(series, dtype="float64")
    rows, targets = [], []
    for t in range(lags + 1, len(s)):
        window = s[t - lags - 1:t + 1]
        if not np.all(np.isfinite(window)):
            continue
        diffs = np.diff(window)
        rows.append([1.0, window[-2], *diffs[-2::-1][:lags]])
        targets.append(diffs[-1])
    if len(rows) < 60:
        return None
    x, y = np.array(rows), np.array(targets)
    coef, *_ = np.linalg.lstsq(x, y, rcond=None)
    resid = y - x @ coef
    sigma2 = float(resid @ resid) / (len(y) - x.shape[1])
    try:
        cov = sigma2 * np.linalg.inv(x.T @ x)
    except np.linalg.LinAlgError:
        return None
    if cov[1, 1] <= 0:
        return None
    return float(coef[1] / math.sqrt(cov[1, 1]))


def reversion_events(panel, *, entry_z=2.0, exit_z=0.5, window=60, coverage=0.75):
    """For every bar entering the band |Z| >= entry_z: minutes until the frozen target
    (mean -/+ exit_z * std at the signal) is reached and the worst move before it."""
    z = dsl.evaluate(dsl.parse(f"rolling_zscore(spread, {window})"), panel, coverage=coverage)
    mean = dsl.evaluate(dsl.parse(f"rolling_mean(spread, {window})"), panel, coverage=coverage)
    std = dsl.evaluate(dsl.parse(f"rolling_std(spread, {window})"), panel, coverage=coverage)
    rows = []
    for _, frame in panel.groupby("date", sort=False):
        s = frame["spread"].to_numpy()
        zs, ms, sd = z.loc[frame.index].to_numpy(), mean.loc[frame.index].to_numpy(), std.loc[frame.index].to_numpy()
        armed = True
        for i in range(len(s)):
            if not np.isfinite(zs[i]):
                continue
            if abs(zs[i]) <= 1.0:
                armed = True
            if not armed or abs(zs[i]) < entry_z:
                continue
            armed = False
            side = -np.sign(zs[i])
            target = ms[i] + np.sign(zs[i]) * exit_z * sd[i]     # frozen at the signal, as the engine does
            needed = side * (target - s[i])
            reached, worst = None, 0.0
            for j in range(i + 1, min(len(s), i + 1 + max(HORIZONS))):
                if not np.isfinite(s[j]):
                    continue
                move = side * (s[j] - s[i])
                worst = min(worst, move)
                if move >= needed:
                    reached = j - i
                    break
            rows.append({"needed": needed, "minutes_to_target": reached, "worst_move": worst, "sigma": sd[i]})
    return pd.DataFrame(rows)


def diagnose(panel):
    """One record of mean-reversion evidence for a pair's panel (a set of sessions)."""
    sessions = [frame for _, frame in panel.groupby("date", sort=False)]
    previous, current, adf, half_lives, lag1, jumps, changes = [], [], [], [], [], 0, 0
    half_shift = []
    for frame in sessions:
        p, c = _transitions(frame)
        centre = np.nanmean(frame["spread"].to_numpy())
        previous.append(p - centre)
        current.append(c - centre)
        stat = adf_statistic(frame["spread"].to_numpy())
        if stat is not None:
            adf.append(stat)
        params = ou_parameters(ar1(p, c))
        if params:
            half_lives.append(params["half_life_minutes"])
        delta = c - p
        if len(delta) > 50:
            scale = 1.4826 * np.median(np.abs(delta - np.median(delta)))
            if scale > 0:
                jumps += int((np.abs(delta - np.median(delta)) > JUMP_THRESHOLD * scale).sum())
            changes += len(delta)
            if np.std(delta[:-1]) > 0:
                lag1.append(float(np.corrcoef(delta[:-1], delta[1:])[0, 1]))
            s = frame["spread"].dropna().to_numpy()
            half = len(s) // 2
            if half > 30 and np.std(s) > 0:
                half_shift.append(abs(s[:half].mean() - s[half:].mean()) / np.std(s))
    pooled = ar1(np.concatenate(previous), np.concatenate(current)) if previous else None
    params = ou_parameters(pooled)
    significant = pooled is not None and pooled["t_unit_root"] < ADF_CRITICAL["5%"]
    events = reversion_events(panel)
    betas = panel.groupby("date", sort=False)["beta"].first().to_numpy()
    out = {
        "sessions": len(sessions), "transitions": None if pooled is None else pooled["n"],
        "ar1_slope_pooled": None if pooled is None else pooled["slope"],
        "ar1_t_vs_unit_root": None if pooled is None else pooled["t_unit_root"],
        "mean_reversion_valid": bool(params is not None and significant),
        "kappa_per_minute": params["kappa_per_minute"] if params and significant else None,
        "half_life_minutes": params["half_life_minutes"] if params and significant else None,
        "ou_sigma_equilibrium_bps": params["sigma_equilibrium"] * 1e4 if params and significant else None,
        "session_half_life_median": float(np.median(half_lives)) if half_lives else None,
        "adf_sessions": len(adf), "adf_median": float(np.median(adf)) if adf else None,
        "adf_reject_5pct_share": float(np.mean([a < ADF_CRITICAL["5%"] for a in adf])) if adf else None,
        "lag1_autocorr_of_changes": float(np.mean(lag1)) if lag1 else None,
        "jump_share_per_minute": jumps / changes if changes else None,
        "jumps_per_session": jumps / len(sessions) if sessions else None,
        "beta_mean": float(np.mean(betas)), "beta_cv": float(np.std(betas) / np.mean(betas)),
        "session_half_mean_shift_sigma": float(np.median(half_shift)) if half_shift else None,
        "entry_band_events": int(len(events)),
    }
    for horizon in HORIZONS:
        if len(events):
            hit = events["minutes_to_target"].notna() & (events["minutes_to_target"] <= horizon)
            out[f"reversion_prob_{horizon}m"] = float(hit.mean())
        else:
            out[f"reversion_prob_{horizon}m"] = None
    reached = events["minutes_to_target"].dropna() if len(events) else pd.Series(dtype=float)
    out["minutes_to_target_median"] = float(reached.median()) if len(reached) else None
    out["target_move_bps_median"] = float(events["needed"].median() * 1e4) if len(events) else None
    out["worst_move_before_exit_bps_median"] = float(events["worst_move"].median() * 1e4) if len(events) else None
    return out


def optimal_boundaries(kappa, sigma_eq, cost, *, horizons=HORIZONS, entries=None, exits=(0.0, 0.25, 0.5),
                       stops=(1.0, 1.5, 2.0), paths=20000, seed=20261112):
    """Expected net profit (spread units) of entering an OU spread `d` equilibrium sigmas
    from its mean, taking profit `b` sigmas from the mean, stopping `L` sigmas further out,
    within `T` minutes, after paying `cost` (spread units) per round trip.

    Deterministic: fixed seed, exact one-minute OU transition. Returns a list of rows and
    the best row per horizon (highest expected net, None when no level is profitable).
    """
    entries = entries if entries is not None else tuple(np.arange(1.0, 4.01, 0.25))
    rng = np.random.default_rng(seed)
    decay = math.exp(-kappa)
    shock = math.sqrt(1 - decay ** 2)
    noise = rng.standard_normal((max(horizons), paths))
    rows = []
    for d in entries:
        for b in exits:
            if b >= d:
                continue
            for extra in stops:
                x = np.full(paths, -float(d))
                alive = np.ones(paths, dtype=bool)
                exit_value = np.full(paths, np.nan)
                snapshots = {}
                for t in range(1, max(horizons) + 1):
                    x = np.where(alive, x * decay + shock * noise[t - 1], x)
                    hit_target, hit_stop = alive & (x >= -b), alive & (x <= -(d + extra))
                    exit_value[hit_target | hit_stop] = x[hit_target | hit_stop]
                    alive &= ~(hit_target | hit_stop)
                    if t in horizons:
                        value = np.where(alive, x, exit_value)
                        gain = (value + d) * sigma_eq - cost
                        snapshots[t] = (float(gain.mean()), float((gain > 0).mean()), float(1 - alive.mean()))
                visit = math.erfc(float(d) / math.sqrt(2))      # stationary P(|deviation| >= d sigma)
                for horizon, (mean, win, closed) in snapshots.items():
                    rows.append({"entry_sigma": float(d), "exit_sigma": float(b), "stop_sigma": float(d + extra),
                                 "horizon_minutes": horizon, "expected_net_spread": mean,
                                 "win_probability": win, "closed_by_barrier_share": closed,
                                 "visit_probability": visit, "value_rate": mean * visit})
    # A far entry earns more per trade but is almost never reached. As in the optimal-entry
    # problem, the level is chosen by expected net profit weighted by how often the spread
    # gets there; levels with a negative expectation are never eligible.
    best = {}
    for horizon in horizons:
        candidates = [r for r in rows if r["horizon_minutes"] == horizon and r["expected_net_spread"] > 0]
        best[horizon] = max(candidates, key=lambda r: r["value_rate"]) if candidates else None
    return rows, best
