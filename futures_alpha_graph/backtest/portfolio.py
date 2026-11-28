"""Cross-sectional factor portfolios (paper-style track, P01 Section 3.2 / 5 adapted).

Per decision date t:  rank the eligible universe by the factor score known at t (higher score = top),
  long-short: +1/k on the top 10%, -1/k on the bottom 10%   (k = max(1, floor(0.1 n)))
  long-only : +1/k on the top 10%
Return of the position decided at t is `fwd[t]` (execution convention chosen by the caller).
Costs: turnover sum_i |w_t,i - w_t-1,i| times the product's one-way cost as a fraction of notional.

Multi-factor (all composites use cross-sectional z-scores of each factor at t):
  static : polarity_f = sign(training-period long-short (or long-only) mean return of factor f), fixed afterwards
  dynamic: polarity_f(t) = sign(cumulative realised return of factor f's single-factor portfolio up to the last
           return that is fully known at decision time t)  -> `realised_lag` periods back, never fwd[t] itself.
  Variants: dynamic_ls (polarity from long-short returns) and dynamic_lo (polarity from long-only returns).
Implementation assumptions not stated in the paper (equal weights inside legs, at least one asset per leg,
cross-sectional z-score standardisation, polarity sign rule for zero returns) are recorded in ASSUMPTIONS.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

ASSUMPTIONS = [
    "equal weight inside the long and the short leg (paper does not state the weighting)",
    "k = max(1, floor(0.1 * n_eligible)); with ~37 products this is 3 long and 3 short",
    "eligible at t = product has a finite factor score at t (decided with information at t only)",
    "composite = average of polarity-signed cross-sectional z-scores; z-scores clipped to [-3, 3]",
    "polarity 0 (no information yet) excludes the factor from the dynamic composite on that date",
    "costs = turnover x (commission + (half spread + slippage) ticks x tick value) / contract notional",
    "a missing forward return (roll day or no bar) contributes 0 return but the position is still counted",
]


def cs_zscore(scores: pd.DataFrame) -> pd.DataFrame:
    m = scores.mean(axis=1)
    s = scores.std(axis=1).replace(0, np.nan)
    return scores.sub(m, axis=0).div(s, axis=0).clip(-3, 3)


def decile_weights(score_row: pd.Series, long_only: bool, q: float = 0.10) -> pd.Series:
    s = score_row.dropna()
    n = len(s)
    w = pd.Series(0.0, index=score_row.index)
    if n < 4:
        return w
    k = max(1, int(np.floor(q * n)))
    order = s.sort_values()
    w[order.index[-k:]] = 1.0 / k
    if not long_only:
        w[order.index[:k]] = -1.0 / k
    return w


def run_portfolio(scores: pd.DataFrame, fwd: pd.DataFrame, cost_rate: pd.DataFrame | pd.Series,
                  long_only: bool, simple: bool = False) -> pd.DataFrame:
    """Returns a frame indexed by decision date with gross, cost, net return and turnover."""
    idx = scores.index
    W = pd.DataFrame([decile_weights(scores.loc[t], long_only) for t in idx], index=idx, columns=scores.columns)
    f = fwd.reindex_like(W).fillna(0.0)
    if simple:                      # fwd given as log returns; portfolio return must aggregate simple returns
        f = np.expm1(f)
    gross = (W * f).sum(axis=1)
    turn = W.diff().abs()
    turn.iloc[0] = W.iloc[0].abs()
    cr = cost_rate.reindex_like(W) if isinstance(cost_rate, pd.DataFrame) else \
        pd.DataFrame({c: cost_rate.get(c, np.nan) for c in W.columns}, index=idx)
    cost = (turn * cr.fillna(cr.stack().median() if cr.stack().size else 0.0)).sum(axis=1)
    return pd.DataFrame({"gross": gross, "cost": cost, "net": gross - cost, "turnover": turn.sum(axis=1),
                         "n_long": (W > 0).sum(axis=1), "n_short": (W < 0).sum(axis=1)}), W


def perf(r: pd.Series, periods_per_year: float) -> dict:
    """Period returns r (simple returns when the caller uses simple=True portfolios).

    ann_return  = arithmetic annualised mean (mean x periods/year) — can be below -100% for short, volatile samples
    cagr        = compounded annual growth (prod(1+r))^(periods/year / n) - 1, bounded below by -100%
    total_compound = prod(1+r) - 1; max_drawdown on the compounded equity curve (fraction of peak equity)
    The v1 paper-track numbers used arithmetic annualisation of log returns, which is why values like -128% appeared."""
    r = r.dropna()
    if len(r) < 3:
        return {"n": int(len(r)), "ann_return": None, "cagr": None, "sharpe": None, "max_drawdown": None,
                "total": None, "total_compound": None}
    eq = (1 + r.clip(lower=-0.999)).cumprod()
    dd = eq / eq.cummax() - 1
    sd = r.std()
    total_c = float(eq.iloc[-1] - 1)
    cagr = float(eq.iloc[-1] ** (periods_per_year / len(r)) - 1) if eq.iloc[-1] > 0 else -1.0
    return {"n": int(len(r)), "total": float(r.sum()), "total_compound": total_c,
            "ann_return": float(r.mean() * periods_per_year), "cagr": cagr,
            "sharpe": float(r.mean() / sd * np.sqrt(periods_per_year)) if sd > 0 else None,
            "max_drawdown": float(dd.min()), "hit_rate": float((r > 0).mean()),
            "daily_sr": float(r.mean() / sd) if sd > 0 else None, "skew": float(r.skew()),
            "kurt": float(r.kurt() + 3)}


def static_polarity(single: dict[str, pd.DataFrame], train_idx, base: str) -> dict[str, int]:
    out = {}
    for f, res in single.items():
        m = res[base]["net"].reindex(train_idx).mean()
        out[f] = int(np.sign(m)) if np.isfinite(m) and m != 0 else 0
    return out


def composite(zs: dict[str, pd.DataFrame], polarity: pd.DataFrame) -> pd.DataFrame:
    """polarity: DataFrame (dates x factors) of -1/0/+1."""
    total, count = None, None
    for f, z in zs.items():
        p = polarity[f].reindex(z.index).fillna(0)
        term = z.mul(p, axis=0)
        used = z.notna().mul((p != 0).astype(float), axis=0)
        total = term.fillna(0) if total is None else total + term.fillna(0)
        count = used if count is None else count + used
    return total / count.replace(0, np.nan)


def dynamic_polarity(single: dict[str, dict], base: str, realised_lag: int) -> pd.DataFrame:
    """sign of cumulative realised net return up to t - realised_lag (inclusive)."""
    cols = {}
    for f, res in single.items():
        cum = res[base]["net"].fillna(0).cumsum().shift(realised_lag)
        cols[f] = np.sign(cum).fillna(0)
    return pd.DataFrame(cols)


def contract_feasibility(weights: pd.Series, prices_usd_notional: pd.Series, margins_usd: pd.Series,
                         capital_usd: float) -> dict:
    """Map research weights to whole contracts at a given capital. Reports rounding error and margin use."""
    target = weights * capital_usd
    n = (target / prices_usd_notional).round()
    achieved = n * prices_usd_notional
    err = (achieved - target).abs().sum() / max(target.abs().sum(), 1e-9)
    margin = (n.abs() * margins_usd).sum()
    zero = [c for c in weights.index if weights[c] != 0 and n[c] == 0]
    return {"contracts": {c: int(v) for c, v in n.items() if np.isfinite(v) and v != 0},
            "relative_weight_error": float(err),
            "margin_usd": float(margin) if np.isfinite(margin) else None, "products_rounded_to_zero": zero}
