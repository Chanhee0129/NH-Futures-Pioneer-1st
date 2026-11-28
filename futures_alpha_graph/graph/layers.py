"""Phase 2.4 — Statistical and Predictive graph layers (training split only), stored apart from the Economic layer.

Statistical: 5-minute return correlation, Engle-Granger p-value / ADF / half-life of the log-price spread.
Predictive: lead-lag regression (HAC t) controlling own lags and the US equity factor, plus per-target Lasso and
Elastic Net on all sources' lagged returns (fit on training, R^2 measured on validation) — P05-style baselines.
"""
from __future__ import annotations

import itertools

import numpy as np
import pandas as pd
from sklearn.linear_model import ElasticNetCV, LassoCV

from futures_alpha_graph.validation import stats


def statistical_layer(rets: pd.DataFrame, logpx: pd.DataFrame, train_mask: np.ndarray) -> list[dict]:
    out = []
    tr = rets[train_mask]
    corr = tr.corr(min_periods=500)
    for a, b in itertools.combinations(rets.columns, 2):
        c = corr.at[a, b]
        rec = {"source": a, "target": b, "layer": "statistical", "corr_ret_5m": None if pd.isna(c) else float(c)}
        if rec["corr_ret_5m"] is not None and abs(rec["corr_ret_5m"]) >= 0.2:
            rec.update(stats.cointegration(logpx[a][train_mask], logpx[b][train_mask]))
        out.append(rec)
    return out


def predictive_layer(rets: pd.DataFrame, train_mask: np.ndarray, val_mask: np.ndarray, market: str | None,
                     pairs: list[tuple[str, str]], *, k: int = 3, h: int = 3) -> dict:
    edges = []
    mkt = rets[market] if market in rets else None
    for s, t in pairs:
        if s not in rets or t not in rets or s == t:
            continue
        m = mkt if market not in (s, t) else None
        res = stats.lead_lag(rets[s].where(train_mask), rets[t].where(train_mask),
                             None if m is None else m.where(train_mask), k=k, h=h)
        edges.append({"source": s, "target": t, "layer": "predictive", "k": k, "h": h, **res})
    # Lasso / Elastic Net per target with all products' lagged k-bar returns
    models = []
    X_all = rets.fillna(0).rolling(k).sum()
    for t in rets.columns:
        y = rets[t].fillna(0).rolling(h).sum().shift(-h).where(rets[t].notna().rolling(h).sum().shift(-h) > 0)
        d = pd.concat([y.rename("_y"), X_all.add_prefix("x_")], axis=1)
        d = d.iloc[::h]
        tr = d[train_mask[::h]].dropna()
        va = d[val_mask[::h]].dropna()
        if len(tr) < 500 or len(va) < 100:
            continue
        Xtr, ytr = tr.drop(columns="_y"), tr["_y"]
        mu, sd = Xtr.mean(), Xtr.std().replace(0, 1)
        rec = {"target": t, "n_train": int(len(tr)), "n_val": int(len(va))}
        for name, est in (("lasso", LassoCV(cv=5, n_alphas=30, max_iter=5000)),
                          ("elastic_net", ElasticNetCV(cv=5, l1_ratio=[0.2, 0.5, 0.8], n_alphas=30, max_iter=5000))):
            est.fit((Xtr - mu) / sd, ytr)
            pred = est.predict((va.drop(columns="_y") - mu) / sd)
            yv = va["_y"].to_numpy()
            r2_oos = 1 - np.sum((yv - pred) ** 2) / np.sum((yv - 0.0) ** 2)   # benchmark: zero forecast
            coefs = {c[2:]: float(v) for c, v in zip(Xtr.columns, est.coef_) if abs(v) > 1e-12}
            rec[name] = {"r2_val_vs_zero": float(r2_oos), "nonzero": coefs, "alpha": float(est.alpha_)}
        models.append(rec)
    return {"edges": edges, "regularised_models": models}
