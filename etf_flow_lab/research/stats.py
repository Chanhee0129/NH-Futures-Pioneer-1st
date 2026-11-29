"""Statistics helpers: HAC regression, circular block bootstrap, IC, multiple-testing control."""
from __future__ import annotations

import numpy as np
import statsmodels.api as sm
from scipy import stats


def hac_ols(y, x, lags: int = 5) -> dict:
    y, x = np.asarray(y, float), np.asarray(x, float)
    ok = np.isfinite(y) & np.isfinite(x)
    y, x = y[ok], x[ok]
    if len(y) < 8 or np.std(x) == 0:
        return {"n": int(len(y)), "slope": None, "ci95": None, "t": None, "p": None, "r2": None, "note": "too few obs"}
    X = sm.add_constant(x)
    m = sm.OLS(y, X).fit(cov_type="HAC", cov_kwds={"maxlags": lags})
    lo, hi = m.conf_int()[1]
    return {"n": int(len(y)), "intercept": float(m.params[0]), "slope": float(m.params[1]),
            "se": float(m.bse[1]), "t": float(m.tvalues[1]), "p": float(m.pvalues[1]),
            "ci95": [float(lo), float(hi)], "r2": float(m.rsquared)}


def _circ_blocks(n, block, rng):
    starts = rng.integers(0, n, size=int(np.ceil(n / block)))
    idx = np.concatenate([(np.arange(s, s + block) % n) for s in starts])[:n]
    return idx


def block_bootstrap_ci(y, x, block=5, draws=2000, seed=0) -> list:
    y, x = np.asarray(y, float), np.asarray(x, float)
    ok = np.isfinite(y) & np.isfinite(x)
    y, x = y[ok], x[ok]
    rng = np.random.default_rng(seed)
    slopes = []
    for _ in range(draws):
        i = _circ_blocks(len(y), block, rng)
        xx, yy = x[i], y[i]
        v = np.var(xx)
        if v > 0:
            slopes.append(np.cov(xx, yy, bias=True)[0, 1] / v)
    return [float(np.percentile(slopes, 2.5)), float(np.percentile(slopes, 97.5))]


def block_bootstrap_mean_ci(v, block=5, draws=2000, seed=0) -> list:
    v = np.asarray(v, float)
    v = v[np.isfinite(v)]
    if len(v) < 3:
        return [None, None]
    rng = np.random.default_rng(seed)
    means = [v[_circ_blocks(len(v), block, rng)].mean() for _ in range(draws)]
    return [float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))]


def ic(signal, fwd) -> dict:
    s, f = np.asarray(signal, float), np.asarray(fwd, float)
    ok = np.isfinite(s) & np.isfinite(f)
    s, f = s[ok], f[ok]
    if len(s) < 8 or np.std(s) == 0 or np.std(f) == 0:
        return {"n": int(len(s)), "pearson": None, "spearman": None}
    pr = stats.pearsonr(s, f)
    sr = stats.spearmanr(s, f)
    return {"n": int(len(s)), "pearson": float(pr[0]), "pearson_p": float(pr[1]),
            "spearman": float(sr.statistic), "spearman_p": float(sr.pvalue)}


def holm(pvals: dict) -> dict:
    """Holm–Bonferroni adjusted p-values for a family {name: p}."""
    items = sorted([(k, v) for k, v in pvals.items() if v is not None], key=lambda kv: kv[1])
    m = len(items)
    out, running = {}, 0.0
    for i, (k, p) in enumerate(items):
        adj = min(1.0, (m - i) * p)
        running = max(running, adj)
        out[k] = running
    return out
