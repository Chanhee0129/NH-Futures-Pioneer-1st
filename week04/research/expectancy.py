"""Conditional, cost-deducted expected PnL of a spread trade: E[NetPnL | x] in KRW.

For every candidate signal the label is what the simulator would have realised with the
real integer contracts, fills and fees (sim.label_events: target / stop / time barriers).
Features x are computed from data up to the signal bar only. Future prices appear in
labels and nowhere else.

    E[Net | x] = P(win | x) * E[gross gain | win] - P(loss | x) * E[gross loss | loss] - E[cost]

Costs are counted once: gross = frictionless PnL (unadjusted opens), cost = frictionless - net.

Estimators are deliberately simple and are fitted on the train window only:
- bucket : shrunk empirical mean of net PnL in |Z| x (cost / sigma) cells;
- logit  : ridge logistic P(win | x) with train means of gross gain / loss and cost;
- ridge  : ridge regression of net PnL on standardised features.
A decision needs the point estimate above a profit buffer AND a conservative bound above
zero; the bound is the 5th percentile over refits on day-block bootstrap samples.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from . import factor_dsl as dsl

COVERAGE = 0.75
FEATURES = {   # name -> DSL formula (dimensionless, causal)
    # Same definition as the live engine: the bar is compared with the mean and standard
    # deviation of the 60 minutes BEFORE it (the current bar is not part of its own baseline).
    "z60": "(spread - lag(rolling_mean(spread, 60), 1)) / lag(rolling_std(spread, 60), 1)",
    "mom10": "rolling_zscore(delta(spread, 10), 60)",
    "sigma60": "lag(rolling_std(spread, 60), 1)",
    "sigma_expansion": "log(rolling_std(spread, 10) / rolling_std(spread, 60))",
    "volume_shock": "log(rolling_sum(a_volume, 5) / rolling_sum(a_volume, 30))",
    "vol_ratio": "log(rolling_std(log_return(a_close, 1), 30) / rolling_std(log_return(b_close, 1), 30))",
    "reversion_slope": "rolling_beta(delta(spread, 1), lag(spread, 1) - rolling_mean(lag(spread, 1), 60), 120)",
    "tod": "tod",
}
MODEL_FEATURES = ("abs_signal", "against_momentum", "sigma60_bps", "cost_over_sigma", "sigma_expansion",
                  "volume_shock", "vol_ratio", "reversion_slope", "tod", "remaining")
Z_BINS = (1.0, 1.5, 2.0, 2.5, 3.0, np.inf)
SHRINKAGE = 30.0
MIN_TRAIN_EVENTS = 80
BOOTSTRAP = 100


def features(panel, extra=None):
    """Causal feature table aligned with the panel. `extra`: {name: formula} of validated factors."""
    table = pd.DataFrame(index=panel.index)
    for name, formula in {**FEATURES, **(extra or {})}.items():
        table[name] = dsl.evaluate(dsl.parse(formula), panel, coverage=COVERAGE) if name != "tod" else panel["tod"]
    return table


def events(panel, table, family, *, z_min=1.0, mom_min=1.5):
    """Candidate signals and their direction. family: 'reversion' or 'momentum'."""
    if family == "reversion":
        signal = table["z60"]
        active = signal.abs() >= z_min
        side = -np.sign(signal)
    elif family == "momentum":
        signal = table["mom10"]
        active = signal.abs() >= mom_min
        side = np.sign(signal)
    else:
        raise ValueError("family must be 'reversion' or 'momentum'")
    active &= panel["present"] & table["sigma60"].notna() & (table["sigma60"] > 0)
    out = pd.DataFrame({"side": side[active], "signal": signal[active], "sigma": table["sigma60"][active]})
    out["date"] = panel.loc[out.index, "date"]
    return out


def design(event_table, table, labels, extra=()):
    """Model matrix for labelled events. Everything here is known at the signal bar."""
    rows = table.loc[labels.index]
    x = pd.DataFrame(index=labels.index)
    x["abs_signal"] = event_table.loc[labels.index, "signal"].abs()
    x["against_momentum"] = -event_table.loc[labels.index, "side"] * rows["mom10"]
    x["sigma60_bps"] = rows["sigma60"] * 1e4
    cost_bps = labels["estimated_cost"] / labels["notional_a"] * 1e4
    x["cost_over_sigma"] = cost_bps / x["sigma60_bps"]
    for name in ("sigma_expansion", "volume_shock", "vol_ratio", "reversion_slope", "tod"):
        x[name] = rows[name]
    x["remaining"] = 1 - rows["tod"]
    for name in extra:                      # validated LLM factors, signed by the trade direction
        x[name] = event_table.loc[labels.index, "side"] * rows[name]
    return x.replace([np.inf, -np.inf], np.nan)


class _Scaler:
    def __init__(self, x):
        self.mean, self.std = x.mean(), x.std().replace(0, 1.0).fillna(1.0)
        self.fill = x.median().fillna(0.0)

    def __call__(self, x):
        return ((x.fillna(self.fill) - self.mean) / self.std).clip(-5, 5).to_numpy(dtype="float64")


class Bucket:
    name = "bucket"

    def fit(self, x, y):
        self.global_mean = float(y["net"].mean())
        self.edges = np.quantile(x["cost_over_sigma"].dropna(), [1 / 3, 2 / 3]) if x["cost_over_sigma"].notna().any() else [0, 0]
        cells = self._cells(x)
        grouped = y["net"].groupby(cells)
        self.table = ((grouped.sum() + SHRINKAGE * self.global_mean) / (grouped.count() + SHRINKAGE)).to_dict()
        return self

    def _cells(self, x):
        z = np.digitize(x["abs_signal"].to_numpy(), Z_BINS)
        c = np.digitize(x["cost_over_sigma"].fillna(np.inf).to_numpy(), self.edges)
        return pd.Series(z * 10 + c, index=x.index)

    def predict(self, x):
        return self._cells(x).map(self.table).fillna(self.global_mean).to_numpy(dtype="float64")


class Ridge:
    name = "ridge"

    def __init__(self, penalty=10.0):
        self.penalty = penalty

    def fit(self, x, y):
        self.scaler = _Scaler(x)
        a = np.column_stack([np.ones(len(x)), self.scaler(x)])
        reg = self.penalty * np.eye(a.shape[1])
        reg[0, 0] = 0.0
        self.coef = np.linalg.solve(a.T @ a + reg, a.T @ y["net"].to_numpy())
        return self

    def predict(self, x):
        return np.column_stack([np.ones(len(x)), self.scaler(x)]) @ self.coef


class Logit:
    """P(win | x) by ridge logistic regression (Newton steps), then the brief's formula."""
    name = "logit"

    def __init__(self, penalty=1.0, steps=25):
        self.penalty, self.steps = penalty, steps

    def fit(self, x, y):
        self.scaler = _Scaler(x)
        a = np.column_stack([np.ones(len(x)), self.scaler(x)])
        win = (y["frictionless"] > 0).to_numpy(dtype="float64")
        w = np.zeros(a.shape[1])
        reg = self.penalty * np.eye(a.shape[1])
        reg[0, 0] = 0.0
        for _ in range(self.steps):
            p = 1 / (1 + np.exp(-np.clip(a @ w, -30, 30)))
            gradient = a.T @ (p - win) + reg @ w
            hessian = (a * (p * (1 - p))[:, None]).T @ a + reg + 1e-8 * np.eye(a.shape[1])
            step = np.linalg.solve(hessian, gradient)
            w -= step
            if np.abs(step).max() < 1e-8:
                break
        self.w = w
        gains = y.loc[y["frictionless"] > 0, "frictionless"]
        losses = -y.loc[y["frictionless"] <= 0, "frictionless"]
        self.gain = float(gains.mean()) if len(gains) else 0.0
        self.loss = float(losses.mean()) if len(losses) else 0.0
        self.cost = float(y["cost"].mean())
        return self

    def win_probability(self, x):
        a = np.column_stack([np.ones(len(x)), self.scaler(x)])
        return 1 / (1 + np.exp(-np.clip(a @ self.w, -30, 30)))

    def predict(self, x):
        p = self.win_probability(x)
        return p * self.gain - (1 - p) * self.loss - self.cost


ESTIMATORS = {"bucket": Bucket, "ridge": Ridge, "logit": Logit}


def score(prediction, realised):
    """Out-of-sample agreement of a model with realised net PnL."""
    frame = pd.DataFrame({"p": prediction, "y": realised}).dropna()
    if len(frame) < 30 or frame["p"].std() <= 1e-12:
        return {"events": int(len(frame)), "rank_corr": None, "rmse": None, "top_quintile_mean": None}
    top = frame[frame["p"] >= frame["p"].quantile(0.8)]
    return {"events": int(len(frame)), "rank_corr": float(frame["p"].rank().corr(frame["y"].rank())),
            "rmse": float(np.sqrt(((frame["p"] - frame["y"]) ** 2).mean())),
            "top_quintile_mean": float(top["y"].mean()), "top_quintile_events": int(len(top)),
            "mean_realised": float(frame["y"].mean())}


def choose_estimator(x, y, train_days, validation_days):
    """Fit each estimator on train; pick by validation rank correlation (not by PnL)."""
    train = y["date"].isin(train_days)
    validation = y["date"].isin(validation_days)
    if train.sum() < MIN_TRAIN_EVENTS:
        return None, {"reason": f"학습 사건 {int(train.sum())}건 < {MIN_TRAIN_EVENTS}건"}
    report, best, best_score = {}, None, -np.inf
    for name, cls in ESTIMATORS.items():
        model = cls().fit(x[train], y[train])
        result = score(model.predict(x[validation]), y.loc[validation, "net"]) if validation.any() else {"rank_corr": None}
        result["train"] = score(model.predict(x[train]), y.loc[train, "net"])
        report[name] = result
        value = result["rank_corr"] if result.get("rank_corr") is not None else -np.inf
        if value > best_score:
            best, best_score = name, value
    return best, {"candidates": report, "chosen": best, "rule": "highest validation rank correlation of predicted vs realised net PnL"}


def fit_with_bound(name, x, y, fit_days, *, seed=20261112, samples=BOOTSTRAP):
    """Fit on `fit_days` and return (model, bound_fn). bound_fn(x) is the 5th percentile of
    predictions over refits on bootstrap samples of whole sessions (day blocks)."""
    mask = y["date"].isin(fit_days)
    model = ESTIMATORS[name]().fit(x[mask], y[mask])
    rng = np.random.default_rng(seed)
    days = sorted(set(y.loc[mask, "date"]))
    by_day = {day: np.flatnonzero((y["date"] == day).to_numpy() & mask.to_numpy()) for day in days}
    refits = []
    for _ in range(samples):
        picked = rng.choice(len(days), size=len(days), replace=True)
        rows = np.concatenate([by_day[days[i]] for i in picked])
        if len(rows) < MIN_TRAIN_EVENTS // 2:
            continue
        refits.append(ESTIMATORS[name]().fit(x.iloc[rows], y.iloc[rows]))

    def bound(new_x):
        if not refits:
            return np.full(len(new_x), -np.inf)
        return np.percentile(np.vstack([m.predict(new_x) for m in refits]), 5, axis=0)

    return model, bound, len(refits)


def conditional_table(x, y, prediction, lower):
    """Expectancy by |signal| bin: what the brief's formula evaluates to, cell by cell."""
    frame = pd.DataFrame({"abs_signal": x["abs_signal"], "net": y["net"], "gross": y["frictionless"],
                          "cost": y["cost"], "pred": prediction, "lower": lower})
    frame["bin"] = pd.cut(frame["abs_signal"], [0, 1.5, 2.0, 2.5, 3.0, np.inf], right=False)
    rows = []
    for label, part in frame.groupby("bin", observed=True):
        wins, losses = part[part["gross"] > 0], part[part["gross"] <= 0]
        p = len(wins) / len(part)
        gain = float(wins["gross"].mean()) if len(wins) else 0.0
        loss = float(-losses["gross"].mean()) if len(losses) else 0.0
        cost = float(part["cost"].mean())
        rows.append({"signal_bin": str(label), "events": int(len(part)), "p_win": p, "avg_gross_gain": gain,
                     "avg_gross_loss": loss, "avg_cost": cost,
                     "expected_net_formula": p * gain - (1 - p) * loss - cost,
                     "realised_mean_net": float(part["net"].mean()),
                     "model_expected_net_mean": float(part["pred"].mean()),
                     "model_lower_bound_mean": float(part["lower"].mean()),
                     "standard_error": float(part["net"].std(ddof=1) / math.sqrt(len(part))) if len(part) > 1 else None})
    return rows
