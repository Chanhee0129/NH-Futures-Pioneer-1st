"""Cost-aware factors — NH execution feasibility with the real DEMO capital and whole contracts (no NH call, no order).

  python -m futures_alpha_graph.research.cost_aware_factors.nh_feasibility
For the final-fold selected strategies (or, if none was selected, the best evaluated factor per class by historical
P2 net Sharpe, marked DIAGNOSTIC), positions are re-sized to 100M KRW of capital in whole contracts:
n = round(w x capital / notional). The integer-contract portfolio is re-priced over the historical evaluation.
NH facts (data fields, timing, DEMO capital) are reused from the Track 1 low-cost read-only audit.
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from futures_alpha_graph.research.cost_aware_factors import engine, evaluate, protocol, select
from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, read_json, write_json

OUT = ARTIFACTS / "cost_aware_factors"
REP = PKG / "reports" / "cost_aware_factors"
CAPITAL = 100_000_000
MINI = {"코스피200": "미니코스피200"}


def run():
    cfg = protocol.load(require_frozen=True)
    D = engine.Data()
    meta = {f["factor_id"]: f for f in evaluate.factor_sets(cfg)}
    sel = json.loads((REP / "SELECTED_FACTORS.json").read_text(encoding="utf-8"))
    picks = [(f["factor_id"], f["policy"], "SELECTED") for f in sel["factors"]]
    if not picks:
        BT = pd.read_csv(REP / "FACTOR_BACKTEST_RESULTS.csv")
        V = pd.read_csv(REP / "FACTOR_VALIDATION_RESULTS.csv").set_index("factor_id")
        ok = V[V.valid.astype(bool) & ~V.nh_computability.fillna("").str.startswith("NOT_NH")].index
        b = BT[BT.is_E4 & (BT.policy == "P2") & BT.factor_id.isin(ok) & BT.group.isin(["B0", "B1", "B2", "B3", "B4"])]
        for c in "ABCD":
            top = b[b["class"] == c].sort_values("sharpe_C3", ascending=False).head(1)
            picks += [(r.factor_id, "P2", "DIAGNOSTIC_BEST_HISTORICAL (not a selection; uses test data)") for r in top.itertuples()]
    inv = {v: k for k, v in D.meta["code"].items()}
    cd = pd.read_parquet(ARTIFACTS / "track1_dataset" / "lowcost" / "cost_daily.parquet")
    cd = cd[cd.contract_role == "MAIN"]
    notional = cd.pivot_table(index="date", columns="product", values="notional_krw", aggfunc="first").reindex(D.dates).ffill()
    rows, last = [], []
    hist = [r for fo in cfg["folds"] for r in evaluate.slice_rows(D, *fo["test"])]
    for fid, pol, why in picks:
        f = meta[fid]
        series_int, series_frac, ncon = [], [], []
        for fo in cfg["folds"]:
            o = select.strategy(D, f, pol, fo, cfg["embargo_sessions"])
            W = o["W"]
            trows = evaluate.slice_rows(D, *fo["test"])
            nt = pd.DataFrame({c: notional[MINI.get(inv[c], inv[c])].to_numpy() if MINI.get(inv[c], inv[c]) in notional else np.nan
                               for c in W.columns}, index=W.index)
            N = (W * CAPITAL / nt).round().fillna(0.0)
            Wi = N * nt / CAPITAL
            Wi = Wi.fillna(0.0)
            oi = engine.pnl(D, Wi, o["timing"])
            series_int.append(oi["C3"].loc[trows])
            series_frac.append(o["C3"].loc[trows])
            ncon.append(N.loc[trows].abs().sum(axis=1))
            if fo is cfg["folds"][-1]:
                lw = W.iloc[-1]
                for c in lw[lw != 0].index:
                    prod = inv[c]
                    exe = MINI.get(prod, prod)
                    last.append({"factor_id": fid, "policy": pol, "instrument": prod, "execution_contract": exe, "weight": float(lw[c]),
                                 "notional_krw": float(nt[c].iloc[-1]) if np.isfinite(nt[c].iloc[-1]) else None,
                                 "fractional_contracts": float(lw[c] * CAPITAL / nt[c].iloc[-1]) if np.isfinite(nt[c].iloc[-1]) else None,
                                 "integer_contracts": float(N[c].iloc[-1])})
        si, sf, nc = pd.concat(series_int), pd.concat(series_frac), pd.concat(ncon)
        pi, pf = engine.perf(si), engine.perf(sf)
        rows.append({"factor_id": fid, "class": f["g"], "group": f["experiment_group"], "policy": pol, "basis": why,
                     "nh_computability": engine.nh_class(f["formula_dsl"]), "timing": engine.timing_of(f["formula_dsl"]),
                     "net_sharpe_C3_fractional_1bn_scale": pf["sharpe"], "net_sharpe_C3_integer_100M": pi["sharpe"],
                     "net_ann_C3_integer_100M": pi["ann_return"], "days_with_zero_contracts_share": float((nc == 0).mean()),
                     "median_contracts_held": float(nc.median()), "max_contracts_held": float(nc.max())})
    R = pd.DataFrame(rows)
    R.to_csv(REP / "NH_INTEGER_CONTRACT_CHECK.csv", index=False, encoding="utf-8")
    pd.DataFrame(last).to_csv(REP / "NH_LAST_SESSION_SIGNALS.csv", index=False, encoding="utf-8")
    lc = read_json(ARTIFACTS / "track1_dataset" / "lowcost" / "nh_feasibility.json", {})
    write_json(OUT / "nh_feasibility.json", {"generated_at": now_kst_iso(), "capital_krw": CAPITAL, "picks": rows, "last_session": last,
                                             "nh_sources": lc.get("nh_sources"), "timing": lc.get("timing"), "demo_capital": lc.get("demo_capital"),
                                             "nh_calls_this_study": 0, "orders": 0})
    print(R.to_string())


if __name__ == "__main__":
    run()
