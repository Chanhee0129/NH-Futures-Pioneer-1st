"""Cost-aware factors — robustness of every evaluated factor's historical-evaluation net returns (E4, C3).

  python -m futures_alpha_graph.research.cost_aware_factors.robustness
Regimes (defined from information known at each date, used only to split the evaluation sample):
  year; KOSPI200 20-session return up/down; VKOSPI above/below its 250-session median; 3Y KTB implied yield
  20-session change up/down; removal of the 1% most extreme days of each series.
Cost and timing sensitivity come from FACTOR_BACKTEST_RESULTS.csv (C0-C4, E1-E3).
Outputs: ROBUSTNESS_BY_REGIME.csv (group medians), artifacts/cost_aware_factors/robustness.json
"""
from __future__ import annotations

import pickle

import numpy as np
import pandas as pd

from futures_alpha_graph.research.cost_aware_factors import engine
from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, write_json

OUT = ARTIFACTS / "cost_aware_factors"
REP = PKG / "reports" / "cost_aware_factors"


def sr(r):
    r = r.dropna()
    return float(r.mean() / r.std() * np.sqrt(252)) if len(r) > 40 and r.std() > 0 else np.nan


def run():
    D = engine.Data()
    G = D.globals
    reg = pd.DataFrame(index=D.idx)
    k = G.kospi.set_axis(D.idx)
    reg["mkt"] = np.where(np.log(k / k.shift(20)) > 0, "KOSPI_UP", "KOSPI_DOWN")
    v = G.vkospi.set_axis(D.idx)
    reg["vol"] = np.where(v > v.rolling(250, min_periods=120).median(), "HIGH_VOL", "LOW_VOL")
    y = G.ktb3y.set_axis(D.idx)
    reg["rates"] = np.where(y.diff(20) > 0, "RATES_UP", "RATES_DOWN")
    reg["year"] = [str(d.year) for d in D.dates]
    V = pd.read_csv(REP / "FACTOR_VALIDATION_RESULTS.csv").set_index("factor_id")
    with open(OUT / "eval_daily.pkl", "rb") as fh:
        daily = pickle.load(fh)["daily"]
    rows = []
    for (fid, pol), dd in daily.items():
        if pol not in ("P0", "P2") or "hist" not in dd or not bool(V.valid.get(fid, False)):
            continue
        r = dd["hist"]["C3"].astype(float)
        rg = reg.reindex(r.index)
        rec = {"factor_id": fid, "policy": pol, "group": V.experiment_group[fid], "class": V["class"][fid], "all": sr(r)}
        for col in ("mkt", "vol", "rates", "year"):
            for lab in sorted(rg[col].dropna().unique()):
                rec[lab] = sr(r[rg[col] == lab])
        q = r.abs().quantile(0.99)
        rec["drop_extreme_1pct"] = sr(r[r.abs() <= q])
        rows.append(rec)
    R = pd.DataFrame(rows)
    cols = [c for c in R.columns if c not in ("factor_id", "policy", "group", "class")]
    M = R.groupby(["policy", "group"])[cols].median().round(3).reset_index()
    M.to_csv(REP / "ROBUSTNESS_BY_REGIME.csv", index=False)
    R.to_csv(OUT / "robustness_factor_level.csv", index=False)
    write_json(OUT / "robustness.json", {"generated_at": now_kst_iso(), "medians": M.to_dict("records"),
                                         "share_positive_all_regimes": R.assign(ok=(R[[c for c in cols if c not in ("all",)]] > 0).all(axis=1))
                                         .groupby(["policy", "group"]).ok.mean().round(3).reset_index().to_dict("records")})
    print(M.to_string())


if __name__ == "__main__":
    run()
