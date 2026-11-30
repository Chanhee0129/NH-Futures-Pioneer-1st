"""Walk-forward ridge forecasts, common trading policy, integer-contract backtest, costs, metrics, inference."""
from __future__ import annotations

import json
import math

import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge

from event_to_alpha import config as C

PROTO = json.loads((C.CONFIGS / "RESEARCH_PROTOCOL.json").read_text(encoding="utf-8"))
ALPHA = PROTO["model"]["alpha"]
MARGIN = json.loads(C.MARGIN_FILE.read_text(encoding="utf-8"))["rates"]


# ----------------------------------------------------------------------------- forecasts
def walk_forward(df: pd.DataFrame, feats: list[str], target: str = "oc_ret", min_train: int = 250, refit: int = 21,
                 days: pd.DatetimeIndex | None = None) -> pd.DataFrame:
    """Per-asset expanding-window ridge. `days` restricts BOTH training and testing to those dates (NEWS_COMMON).
    A model fitted at refit date r uses only rows with date < r (targets of earlier days are known by r's open)."""
    out = []
    for a, g in df.groupby("asset"):
        g = g.sort_values("date")
        if days is not None:
            g = g[g.date.isin(days)]
        g = g[g.valid_oc & g[target].notna()]
        dates = g.date.values
        n = len(g)
        model = None
        mu = sd = None
        resid_sd = np.nan
        for i in range(min_train, n):
            if model is None or (i - min_train) % refit == 0:
                tr = g.iloc[:i]
                X = tr[feats].astype(float)
                mu, sd = X.mean(), X.std().replace(0, 1).fillna(1)
                Xs = ((X - mu) / sd).fillna(0.0)
                y = tr[target].values
                model = Ridge(alpha=ALPHA, fit_intercept=True).fit(Xs.values, y)
                resid_sd = float(np.std(y - model.predict(Xs.values), ddof=1))
                fit_date = dates[i]
            row = g.iloc[[i]]
            xs = ((row[feats].astype(float) - mu) / sd).fillna(0.0)
            out.append({"date": row.date.iloc[0], "asset": a, "forecast": float(model.predict(xs.values)[0]),
                        "forecast_sd": resid_sd, "y": float(row[target].iloc[0]), "fit_date": fit_date, "n_train": i})
    return pd.DataFrame(out)


def coefs_last(df, feats, target="oc_ret", days=None) -> dict:
    res = {}
    for a, g in df.groupby("asset"):
        if days is not None:
            g = g[g.date.isin(days)]
        g = g[g.valid_oc & g[target].notna()]
        X = g[feats].astype(float)
        Xs = ((X - X.mean()) / X.std().replace(0, 1).fillna(1)).fillna(0.0)
        m = Ridge(alpha=ALPHA).fit(Xs.values, g[target].values)
        res[a] = dict(zip(feats, np.round(m.coef_ * 1e4, 3)))  # bp per 1 sd
    return res


# ----------------------------------------------------------------------------- costs
def per_side_cost(open_px: pd.Series, tick: pd.Series, scenario: str) -> pd.Series:
    if scenario == "C0":
        return pd.Series(0.0, index=open_px.index)
    return C.COMMISSION_RATE + C.COST_MODELS[scenario] * tick / open_px


# ----------------------------------------------------------------------------- backtest
def backtest(fc: pd.DataFrame, design: pd.DataFrame, scenario: str = "C3", capital: float = C.BASE_CAPITAL,
             gate: pd.Series | None = None, decision_scenario: str | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Common policy: trade if |forecast| > round-trip cost; integer contracts by risk budget; leverage & margin caps.
    Returns (trades, daily). gate: boolean Series aligned to fc rows (B4 graph candidacy)."""
    ds = decision_scenario or scenario
    m = fc.merge(design[["date", "asset", "open", "close", "tick", "tick_value", "multiplier", "oc_vol20_prev", "post_night_market"]],
                 on=["date", "asset"], how="left")
    m["cost_side"] = per_side_cost(m.open, m.tick, scenario)
    m["hurdle"] = 2 * per_side_cost(m.open, m.tick, ds)
    m["signal"] = np.where(m.forecast.abs() > m.hurdle, np.sign(m.forecast), 0.0)
    if gate is not None:
        m["graph_gate"] = gate.values
        m.loc[~m.graph_gate, "signal"] = 0.0
    m["notional_1"] = m.open * m.multiplier
    vol = m.oc_vol20_prev.fillna(m.groupby("asset").oc_vol20_prev.transform("median"))
    m["contracts_raw"] = np.floor(C.RISK_BUDGET_PER_TRADE * capital / (vol * m.notional_1)).clip(lower=0)
    m["contracts"] = np.where(m.signal != 0, m.contracts_raw, 0.0)
    # portfolio caps per day (scale down proportionally, integer floor)
    m["margin_rate"] = m.asset.map(lambda a: MARGIN[a]["consignment"])
    for d, idx in m.groupby("date").groups.items():
        g = m.loc[idx]
        gross = (g.contracts * g.notional_1).sum()
        marg = (g.contracts * g.notional_1 * g.margin_rate).sum()
        s = min(1.0, C.MAX_GROSS_LEVERAGE * capital / gross if gross > 0 else 1.0,
                C.MAX_MARGIN_UTIL * capital / marg if marg > 0 else 1.0)
        if s < 1.0:
            m.loc[idx, "contracts"] = np.floor(g.contracts * s)
    m["position"] = m.signal * m.contracts
    m["gross_pnl"] = m.position * (m.close - m.open) * m.multiplier
    m["traded_notional"] = 2 * m.contracts * m.notional_1          # entry + exit
    m["cost"] = m.traded_notional * m.cost_side
    m["net_pnl"] = m.gross_pnl - m.cost
    m["margin_used"] = m.contracts * m.notional_1 * m.margin_rate
    trades = m[m.contracts > 0].copy()
    days = sorted(fc.date.unique())
    daily = m.groupby("date").agg(gross_pnl=("gross_pnl", "sum"), cost=("cost", "sum"), net_pnl=("net_pnl", "sum"),
                                  traded_notional=("traded_notional", "sum"), n_trades=("contracts", lambda s: int((s > 0).sum())),
                                  margin_used=("margin_used", "sum"), signals=("signal", lambda s: int((s != 0).sum())))
    daily = daily.reindex(days).fillna(0.0)
    daily["ret"] = daily.net_pnl / capital
    daily["gross_ret"] = daily.gross_pnl / capital
    return trades, daily


def metrics(daily: pd.DataFrame, capital: float = C.BASE_CAPITAL) -> dict:
    r = daily.ret
    n = len(r)
    sh = float(r.mean() / r.std(ddof=1) * math.sqrt(252)) if n > 2 and r.std() > 0 else float("nan")
    gsh = float(daily.gross_ret.mean() / daily.gross_ret.std(ddof=1) * math.sqrt(252)) if n > 2 and daily.gross_ret.std() > 0 else float("nan")
    eq = (1 + r).cumprod()
    mdd = float((eq / eq.cummax() - 1).min()) if n else float("nan")
    tn = daily.traded_notional.sum()
    be = float(daily.gross_pnl.sum() / tn * 1e4) if tn > 0 else float("nan")  # bp per side (traded_notional counts both sides)
    return {"days": n, "trades": int(daily.n_trades.sum()), "no_trade_ratio": float((daily.n_trades == 0).mean()) if n else float("nan"),
            "net_return": float(r.sum()), "gross_return": float(daily.gross_ret.sum()), "net_sharpe": sh, "gross_sharpe": gsh,
            "max_drawdown": mdd, "turnover_per_day": float(tn / capital / max(n, 1)), "break_even_bp_per_side": be,
            "cost_krw": float(daily.cost.sum()), "net_pnl_krw": float(daily.net_pnl.sum()),
            "avg_margin_util": float((daily.margin_used / capital).mean()) if n else float("nan")}


def stationary_bootstrap(x: np.ndarray, stat, n_boot: int = 2000, block: int = 10, seed: int = 7) -> np.ndarray:
    rng = np.random.default_rng(seed)
    n = len(x)
    p = 1.0 / block
    out = np.empty(n_boot)
    for b in range(n_boot):
        idx = np.empty(n, dtype=int)
        i = rng.integers(n)
        for t in range(n):
            if t > 0 and rng.random() < p:
                i = rng.integers(n)
            idx[t] = i
            i = (i + 1) % n
        out[b] = stat(x[idx])
    return out


def sharpe_fn(x):
    s = x.std(ddof=1)
    return x.mean() / s * math.sqrt(252) if s > 0 else 0.0


def sharpe_ci(r: pd.Series, level=0.90) -> tuple[float, float]:
    x = r.values
    if len(x) < 20 or x.std() == 0:
        return (float("nan"), float("nan"))
    bs = stationary_bootstrap(x, sharpe_fn)
    return (float(np.quantile(bs, (1 - level) / 2)), float(np.quantile(bs, 1 - (1 - level) / 2)))


def sharpe_diff_ci(ra: pd.Series, rb: pd.Series, level=0.90) -> tuple[float, float, float]:
    x = np.column_stack([ra.values, rb.values])
    if len(x) < 20:
        return (float("nan"),) * 3
    rng = np.random.default_rng(11)
    n = len(x)
    diffs = []
    for _ in range(2000):
        idx = np.empty(n, dtype=int)
        i = rng.integers(n)
        for t in range(n):
            if t > 0 and rng.random() < 0.1:
                i = rng.integers(n)
            idx[t] = i
            i = (i + 1) % n
        diffs.append(sharpe_fn(x[idx, 0]) - sharpe_fn(x[idx, 1]))
    diffs = np.array(diffs)
    return (float(sharpe_fn(x[:, 0]) - sharpe_fn(x[:, 1])), float(np.quantile(diffs, (1 - level) / 2)),
            float(np.quantile(diffs, 1 - (1 - level) / 2)))


def forecast_stats(fc: pd.DataFrame) -> dict:
    e = fc.y - fc.forecast
    r2 = 1 - (e ** 2).sum() / (fc.y ** 2).sum()
    hit = float((np.sign(fc.forecast) == np.sign(fc.y)).mean())
    return {"n": len(fc), "oos_r2_vs_zero": float(r2), "hit_rate": hit, "corr": float(np.corrcoef(fc.forecast, fc.y)[0, 1]) if len(fc) > 2 else float("nan")}


def clark_west(fc_small: pd.DataFrame, fc_big: pd.DataFrame, lags: int = 5) -> dict:
    """H0: nested larger model adds nothing. One-sided t on f_t = e1^2 - (e2^2 - (yhat1 - yhat2)^2), Newey-West SE."""
    m = fc_small.merge(fc_big, on=["date", "asset"], suffixes=("_1", "_2"))
    if len(m) < 30:
        return {"n": len(m), "cw_t": float("nan"), "p_one_sided": float("nan")}
    f = (m.y_1 - m.forecast_1) ** 2 - ((m.y_1 - m.forecast_2) ** 2 - (m.forecast_1 - m.forecast_2) ** 2)
    f = f.values * 1e8
    n = len(f)
    u = f - f.mean()
    s = (u @ u) / n
    for L in range(1, lags + 1):
        s += 2 * (1 - L / (lags + 1)) * (u[L:] @ u[:-L]) / n
    t = f.mean() / math.sqrt(s / n) if s > 0 else float("nan")
    from scipy.stats import norm
    return {"n": n, "cw_t": float(t), "p_one_sided": float(1 - norm.cdf(t))}
