"""H1-H3 event studies: does the US move on official-release days relate to Korean gap (price reaction, priced before
entry) and open->close (tradeable part) returns? OLS with event-day interaction, Newey-West HAC(5), Holm over 24 tests."""
from __future__ import annotations

import numpy as np
import pandas as pd
import statsmodels.api as sm

SPEC = {  # hypothesis -> (event dummy, US driver, expected gap sign per asset for an UP driver)
    "H1_INFLATION": ("ev_inflation", "us_dy2_bp", {"KTB3": -1, "KTB10": -1, "USDKRW": +1, "MINI_KOSPI200": -1}),
    "H2_GROWTH": ("ev_growth", "us_spx_ret", {"MINI_KOSPI200": +1, "KTB3": -1, "KTB10": -1, "USDKRW": -1}),
    "H3_MONETARY": ("ev_fomc", "us_dy2_bp", {"KTB3": -1, "KTB10": -1, "USDKRW": +1, "MINI_KOSPI200": -1}),
}


def holm(p: np.ndarray) -> np.ndarray:
    order = np.argsort(p)
    m = len(p)
    adj = np.empty(m)
    run = 0.0
    for k, i in enumerate(order):
        run = max(run, min(1.0, (m - k) * p[i]))
        adj[i] = run
    return adj


def run(design: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for h, (dummy, drv, signs) in SPEC.items():
        for a, exp in signs.items():
            g = design[(design.asset == a) & design.valid_gap].dropna(subset=[drv, "gap_ret", "oc_ret"])
            for target in ["gap_ret", "oc_ret"]:
                X = pd.DataFrame({"const": 1.0, "drv": g[drv], "ev": g[dummy], "drv_x_ev": g[drv] * g[dummy]})
                y = g[target] * 1e4  # bp
                res = sm.OLS(y.values, X.values).fit(cov_type="HAC", cov_kwds={"maxlags": 5})
                b = res.params
                V = res.cov_params()
                # event-day slope = drv + drv_x_ev
                w = np.array([0, 1, 0, 1.0])
                slope = float(w @ b)
                se = float(np.sqrt(w @ V @ w))
                t = slope / se if se > 0 else np.nan
                from scipy.stats import norm
                p = float(2 * (1 - norm.cdf(abs(t))))
                ev_days = int(g[dummy].sum())
                sd_drv = float(g.loc[g[dummy] == 1, drv].std())
                rows.append({"hypothesis": h, "asset": a, "target": target, "driver": drv, "event_days": ev_days, "n_days": len(g),
                             "slope_event_bp_per_unit": round(slope, 4), "se": round(se, 4), "t": round(t, 2), "p": p,
                             "slope_nonevent_bp_per_unit": round(float(b[1]), 4), "interaction": round(float(b[3]), 4),
                             "interaction_p": float(res.pvalues[3]),
                             "effect_per_1sd_driver_bp": round(slope * sd_drv, 2),
                             "expected_sign": ("+" if exp > 0 else "-") if target == "gap_ret" else "two-sided",
                             "sign_matches": (np.sign(slope) == exp) if target == "gap_ret" else None,
                             "r2": round(float(res.rsquared), 4)})
    df = pd.DataFrame(rows)
    df["p_holm"] = holm(df.p.values)
    df["significant_holm_5pct"] = df.p_holm < 0.05
    df["interpretation"] = np.where(df.target == "gap_ret", "price reaction before entry (not tradeable at the open)",
                                    np.where(df.slope_event_bp_per_unit > 0, "continuation after the open", "reversal after the open"))
    return df


def regime_split(design: pd.DataFrame, cut: str) -> pd.DataFrame:
    """Same regression for oc_ret pre/post the KRX night market (no event interaction: all days)."""
    rows = []
    for h, (dummy, drv, signs) in SPEC.items():
        for a in signs:
            for lab, m in [("pre", design.date < cut), ("post", design.date >= cut)]:
                g = design[(design.asset == a) & m & design.valid_gap].dropna(subset=[drv, "oc_ret", "gap_ret"])
                for target in ["gap_ret", "oc_ret"]:
                    X = sm.add_constant(g[[drv]].values)
                    res = sm.OLS((g[target] * 1e4).values, X).fit(cov_type="HAC", cov_kwds={"maxlags": 5})
                    rows.append({"driver_set": h, "asset": a, "period": lab, "target": target, "driver": drv, "n": len(g),
                                 "slope": round(float(res.params[1]), 4), "t": round(float(res.tvalues[1]), 2), "r2": round(float(res.rsquared), 4)})
    return pd.DataFrame(rows).drop_duplicates(["asset", "period", "target", "driver"])
