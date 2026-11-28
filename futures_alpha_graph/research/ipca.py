"""Instrumented PCA (Kelly, Pruitt & Su 2019) — restricted model r_{i,t+1} = z_{i,t}' Gamma f_{t+1} + e.

Own ALS implementation (no external package). Gamma is estimated on the training dates only; out-of-sample
factor returns are cross-sectional regressions of r_{t+1} on Z_t Gamma. Alpha of a strategy = intercept of its
return on the K IPCA factor returns (HAC t-stat). With ~37 futures and ~100 days this is a feasibility benchmark,
not a precise estimate (P01 used ~100 contracts over 13 years).
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import statsmodels.api as sm


def _panel(Z: dict, R: pd.DataFrame, dates):
    out = []
    for t in dates:
        z = Z[t]
        r = R.loc[t]
        ok = z.notna().all(axis=1) & r.notna()
        if ok.sum() >= 8:
            out.append((t, z[ok].to_numpy(float), r[ok].to_numpy(float)))
    return out


def fit(Z: dict, R: pd.DataFrame, train_dates, K: int, n_iter: int = 200, tol: float = 1e-8) -> dict:
    data = _panel(Z, R, train_dates)
    if len(data) < 20:
        return {"ok": False, "reason": f"only {len(data)} usable training dates"}
    L = data[0][1].shape[1]
    if K > L:
        return {"ok": False, "reason": f"K={K} > {L} characteristics"}
    X = np.column_stack([z.T @ r / len(r) for _, z, r in data])           # managed portfolios L x T
    U, _, _ = np.linalg.svd(X, full_matrices=False)
    G = U[:, :K]
    for it in range(n_iter):
        F = [np.linalg.lstsq(z @ G, r, rcond=None)[0] for _, z, r in data]
        A = np.zeros((L * K, L * K))
        b = np.zeros(L * K)
        for (_, z, r), f in zip(data, F):
            ZZ = z.T @ z
            A += np.kron(ZZ, np.outer(f, f))
            b += np.kron(z.T @ r, f)
        Gn = np.linalg.lstsq(A, b, rcond=None)[0].reshape(L, K)
        q, _ = np.linalg.qr(Gn)
        Gn = q[:, :K]
        if np.max(np.abs(Gn - G)) < tol:
            G = Gn
            break
        G = Gn
    resid, tot = 0.0, 0.0
    for _, z, r in data:
        f = np.linalg.lstsq(z @ G, r, rcond=None)[0]
        resid += np.sum((r - z @ G @ f) ** 2)
        tot += np.sum(r ** 2)
    return {"ok": True, "Gamma": G, "K": K, "iterations": it + 1, "train_total_r2": float(1 - resid / tot),
            "n_train_dates": len(data)}


def factor_returns(model: dict, Z: dict, R: pd.DataFrame, dates) -> pd.DataFrame:
    G = model["Gamma"]
    rows = {}
    for t, z, r in _panel(Z, R, dates):
        rows[t] = np.linalg.lstsq(z @ G, r, rcond=None)[0]
    return pd.DataFrame.from_dict(rows, orient="index", columns=[f"ipca{k + 1}" for k in range(G.shape[1])])


def alpha(strategy: pd.Series, fac: pd.DataFrame, periods_per_year: float) -> dict:
    d = pd.concat([strategy.rename("y"), fac], axis=1).dropna()
    if len(d) < 15:
        return {"n": int(len(d)), "alpha_ann": None, "t": None}
    res = sm.OLS(d["y"], sm.add_constant(d.drop(columns="y"))).fit(cov_type="HAC", cov_kwds={"maxlags": 3})
    return {"n": int(len(d)), "alpha_ann": float(res.params["const"] * periods_per_year),
            "t": float(res.tvalues["const"]), "r2": float(res.rsquared)}
