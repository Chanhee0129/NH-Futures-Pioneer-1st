"""Phase 4.2 statistical tools (training data only). Statistical association is not causation."""
from __future__ import annotations

import warnings

import numpy as np
import pandas as pd
import statsmodels.api as sm
from statsmodels.tsa.stattools import adfuller, coint

warnings.filterwarnings("ignore", category=RuntimeWarning)


def sample_every(s: pd.Series, k: int) -> pd.Series:
    return s.iloc[::k] if k > 1 else s


def cointegration(log_a: pd.Series, log_b: pd.Series, *, step: int = 6) -> dict:
    """Engle-Granger on 30-minute samples (step=6 five-minute bars) + ADF on the OLS spread + half-life."""
    d = pd.concat([log_a, log_b], axis=1).dropna()
    d = sample_every(d, step)
    if len(d) < 200:
        return {"n": int(len(d)), "eg_pvalue": None, "adf_pvalue": None, "hedge_ratio": None, "half_life_bars": None}
    y, x = d.iloc[:, 0], d.iloc[:, 1]
    try:
        eg_t, eg_p, _ = coint(y, x)
    except Exception:
        eg_p = None
    X = sm.add_constant(x)
    beta = sm.OLS(y, X).fit().params
    spread = y - (beta.iloc[0] + beta.iloc[1] * x)
    try:
        adf_p = float(adfuller(spread, autolag="AIC")[1])
    except Exception:
        adf_p = None
    lag = spread.shift(1)
    dd = (spread - lag).dropna()
    hl_fit = sm.OLS(dd, sm.add_constant(lag.loc[dd.index])).fit()
    phi = hl_fit.params.iloc[1]
    half_life = float(-np.log(2) / np.log(1 + phi) * step) if -1 < phi < 0 else None
    return {"n": int(len(d)), "eg_pvalue": None if eg_p is None else float(eg_p), "adf_pvalue": adf_p,
            "hedge_ratio": float(beta.iloc[1]), "half_life_bars": half_life}


def kalman_hedge(y: pd.Series, x: pd.Series, delta: float = 1e-5, r: float = 1e-3) -> pd.Series:
    """Random-walk state-space hedge ratio y_t = a_t + b_t x_t + e_t (filtered, causal). Optional tool (P03)."""
    d = pd.concat([y, x], axis=1).dropna()
    theta = np.zeros(2)
    P = np.eye(2)
    Q = delta / (1 - delta) * np.eye(2)
    out = np.empty(len(d))
    for i, (yy, xx) in enumerate(d.to_numpy()):
        H = np.array([1.0, xx])
        P = P + Q
        e = yy - H @ theta
        S = H @ P @ H + r
        K = P @ H / S
        theta = theta + K * e
        P = P - np.outer(K, H) @ P
        out[i] = theta[1]
    return pd.Series(out, index=d.index)


def lead_lag(src_ret: pd.Series, tgt_ret: pd.Series, mkt_ret: pd.Series | None, *, k: int = 3, h: int = 3) -> dict:
    """Forward h-bar target return on past k-bar source return, controlling target's own past k-bar return and a
    market factor. Non-overlapping sampling every h bars; Newey-West (HAC) t-stats."""
    # missing bars inside a session = no trade -> zero return; windows with no observation stay NaN
    def rs(x, n):
        return x.fillna(0).rolling(n).sum().where(x.notna().rolling(n).sum() > 0)
    fwd = rs(tgt_ret, h).shift(-h)
    cols = {"fwd": fwd, "src": rs(src_ret, k), "own": rs(tgt_ret, k)}
    if mkt_ret is not None:
        cols["mkt"] = rs(mkt_ret, k)
    d = pd.DataFrame(cols).dropna()
    d = sample_every(d, h)
    if len(d) < 200:
        return {"n": int(len(d)), "beta_src": None, "t_src": None}
    X = sm.add_constant(d.drop(columns=["fwd"]))
    fit = sm.OLS(d["fwd"], X).fit(cov_type="HAC", cov_kwds={"maxlags": 5})
    return {"n": int(len(d)), "beta_src": float(fit.params["src"]), "t_src": float(fit.tvalues["src"]),
            "r2": float(fit.rsquared)}


def ic_nonoverlap(signal: pd.Series, fwd: pd.Series, mask: np.ndarray, h: int) -> dict:
    d = pd.DataFrame({"s": signal, "f": fwd})[mask].dropna()
    d = sample_every(d, max(h, 1))
    if len(d) < 50:
        return {"ic": None, "rank_ic": None, "ic_t": None, "n": int(len(d))}
    ic = float(d["s"].corr(d["f"]))
    ric = float(d["s"].rank().corr(d["f"].rank()))
    t = ic * np.sqrt(len(d) - 2) / np.sqrt(max(1 - ic * ic, 1e-12))
    return {"ic": ic, "rank_ic": ric, "ic_t": float(t), "n": int(len(d))}
