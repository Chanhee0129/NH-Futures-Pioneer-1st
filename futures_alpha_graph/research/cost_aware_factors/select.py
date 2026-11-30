"""Cost-aware factors — pre-registered walk-forward selection, combined portfolios and candidate check.

  python -m futures_alpha_graph.research.cost_aware_factors.select
For test fold k only validation segments 1..k are used. Outputs: SELECTED_FACTORS.json, FINAL_PORTFOLIO_CONFIG.json,
reports/cost_aware_factors/SELECTION_RESULTS.csv, artifacts/cost_aware_factors/selection.json (+ portfolio curves).
"""
from __future__ import annotations

import json
import math

import numpy as np
import pandas as pd

from futures_alpha_graph.research.cost_aware_factors import engine, evaluate, protocol, stats
from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, write_json

OUT = ARTIFACTS / "cost_aware_factors"
REP = PKG / "reports" / "cost_aware_factors"


def strategy(D, f, policy, fold, emb):
    """Recompute one factor-policy for one fold (direction and slope from that fold's train)."""
    g = f["g"]
    sc = D.score(f["formula_dsl"], g)
    E = D.elig[g].reindex(columns=sc.columns).fillna(False)
    z = engine.ts_z(sc) if g in engine.TS_GROUPS else engine.cs_z(sc, E)
    h = engine.snap_h(f.get("prediction_horizon_days"))
    T = engine.timing_of(f["formula_dsl"])
    fw = engine.fwd_h(D, T, h)
    trr = evaluate.slice_rows(D, *fold["train"], drop_tail=emb)
    st = engine.ic_stats(z, fw, E, trr, g)
    d = (float(np.sign(st["ic"])) if st["ic"] else 1.0) or 1.0
    s = z * d
    a, b = s.where(E).loc[trr].stack(), fw.where(E).loc[trr].stack()
    j = pd.concat([a, b], axis=1, join="inner").dropna()
    beta = float((j.iloc[:, 0] * j.iloc[:, 1]).sum() / (j.iloc[:, 0] ** 2).sum()) if len(j) > 50 else 0.0
    W = engine.positions(D, g, s, policy, beta=beta, h=h, ts_signal=(engine.ts_z(sc) * d) if g == "D" else None)
    o = engine.pnl(D, W, T)
    o["W"], o["z_train"], o["timing"], o["direction"], o["beta"] = W, s.where(E).loc[trr].stack(), T, d, beta
    o["inst_pnl"] = W * D.fwd[T].reindex(columns=W.columns).fillna(0.0)
    return o


def run():
    cfg = protocol.load(require_frozen=True)
    D = engine.Data()
    folds, emb = cfg["folds"], cfg["embargo_sessions"]
    V = pd.read_csv(REP / "FACTOR_VALIDATION_RESULTS.csv").set_index("factor_id")
    WF = pd.read_csv(REP / "WALK_FORWARD_RESULTS.csv")
    meta = {f["factor_id"]: f for f in evaluate.factor_sets(cfg)}
    nh_ok = ~V.nh_computability.fillna("").str.startswith("NOT_NH")
    pool = V[V.valid.astype(bool) & nh_ok & V.experiment_group.isin(["B0", "B1", "B2", "B3", "B4"])].index
    wf = WF[WF.is_E4 & WF.factor_id.isin(pool)]
    sel_rows, port, cls_series, n_configs = [], {}, {}, len(pool) * len(engine.POLICIES)
    final_selection = None
    for k, fo in enumerate(folds):
        past = [f["fold"] for f in folds[: k + 1]]
        v = wf[wf.fold.isin(past)].groupby(["factor_id", "class", "policy"]).val_sharpe_C3.mean().reset_index()
        v = v[v.val_sharpe_C3 >= 0.5]
        best = v.sort_values("val_sharpe_C3", ascending=False).drop_duplicates("factor_id")
        chosen = {}
        for c in "ABCD":
            picks = []
            for r in best[best["class"] == c].itertuples():
                o = strategy(D, meta[r.factor_id], r.policy, fo, emb)
                ok = True
                for p in picks:
                    jj = pd.concat([o["z_train"], p[2]["z_train"]], axis=1, join="inner").dropna()
                    if len(jj) > 100 and abs(jj.iloc[:, 0].rank().corr(jj.iloc[:, 1].rank())) >= 0.5:
                        ok = False
                        break
                if ok:
                    picks.append((r.factor_id, r.policy, o, r.val_sharpe_C3))
                if len(picks) == 3:
                    break
            chosen[c] = picks
        trows = evaluate.slice_rows(D, *fo["test"])
        trr = evaluate.slice_rows(D, *fo["train"])
        fold_cls = {}
        for c, picks in chosen.items():
            for fid, pol, o, vs in picks:
                sel_rows.append({"test_fold": fo["fold"], "class": c, "factor_id": fid, "group": meta[fid]["experiment_group"], "policy": pol,
                                 "mean_val_net_sharpe_C3": vs, "timing": o["timing"], "direction": o["direction"],
                                 "test_net_sharpe_C3": engine.perf(o["C3"].loc[trows])["sharpe"], "formula_dsl": meta[fid]["formula_dsl"]})
            if picks:
                fold_cls[c] = {kk: sum(p[2][kk] for p in picks) / len(picks) for kk in ("gross", "C0", "C1", "C2", "C3", "C4", "turnover", "trade_units")}
                fold_cls[c]["inst"] = sum(p[2]["inst_pnl"] for p in picks) / len(picks)
        if fold_cls:
            vol = {c: max(float(s["C3"].loc[trr].std()), 1e-6) for c, s in fold_cls.items()}
            wts = {c: (1 / vol[c]) / sum(1 / x for x in vol.values()) for c in vol}
            tot = {kk: sum(wts[c] * fold_cls[c][kk] for c in fold_cls) for kk in ("gross", "C0", "C1", "C2", "C3", "C4", "turnover", "trade_units")}
            port[fo["fold"]] = {kk: v_.loc[trows] for kk, v_ in tot.items()}
            port[fo["fold"]]["inst"] = pd.concat([wts[c] * fold_cls[c]["inst"].loc[trows].sum() for c in fold_cls]).groupby(level=0).sum()
            for c in fold_cls:
                cls_series.setdefault(c, {})[fo["fold"]] = {kk: fold_cls[c][kk].loc[trows] for kk in ("gross", "C3", "C4", "turnover")} | \
                                                          {"inst": fold_cls[c]["inst"].loc[trows].sum()}
            if k == len(folds) - 1:
                final_selection = {"class_weights_inverse_train_vol": wts, "chosen": {c: [(p[0], p[1]) for p in picks] for c, picks in chosen.items()}}
        print(fo["fold"], {c: [(p[0], p[1]) for p in picks] for c, picks in chosen.items()}, flush=True)
    S = pd.DataFrame(sel_rows)
    S.to_csv(REP / "SELECTION_RESULTS.csv", index=False)

    def assess(series_by_fold: dict) -> dict:
        if not series_by_fold:
            return {"status": "NO_SELECTION"}
        cat = {kk: pd.concat([series_by_fold[f][kk] for f in series_by_fold]) for kk in ("gross", "C3", "C4")}
        p3, p4, pg = engine.perf(cat["C3"]), engine.perf(cat["C4"]), engine.perf(cat["gross"])
        pos = [float(series_by_fold[f]["C3"].sum() > 0) for f in ("F1", "F2", "F3") if f in series_by_fold]
        inst = pd.concat([series_by_fold[f]["inst"] for f in series_by_fold]).groupby(level=0).sum()
        share = float(inst.abs().max() / inst.abs().sum()) if inst.abs().sum() > 0 else None
        r = cat["C3"].dropna()
        dsr = stats.deflated_sharpe(p3["sharpe"] or 0.0, len(r), n_configs, float(r.skew()), float(r.kurt() + 3)) if len(r) > 40 else None
        crit = {"net_sharpe_ge_0.5": (p3["sharpe"] or -9) >= 0.5, "positive_in_2_of_3_folds": sum(pos) >= 2,
                "no_instrument_gt_50pct": share is not None and share <= 0.5, "C4_positive": (p4["sharpe"] or -9) > 0}
        return {"days": int(len(r)), "folds_with_selection": list(series_by_fold), "gross_sharpe": pg["sharpe"], "net_sharpe_C3": p3["sharpe"],
                "net_ann_C3": p3["ann_return"], "mdd_C3": p3["mdd"], "net_sharpe_C4": p4["sharpe"], "folds_positive_F1_F3": int(sum(pos)),
                "max_instrument_pnl_share": share, "deflated_sharpe": dsr, "n_trials_for_dsr": n_configs,
                "criteria": crit, "candidate": all(crit.values()), "nw_t_C3": engine.nw_t(cat["C3"])}
    res = {"generated_at": now_kst_iso(), "pool_size": int(len(pool)), "configs_in_validation": n_configs,
           "portfolio": assess(port), "by_class": {c: assess(v_) for c, v_ in cls_series.items()},
           "selection_counts_by_group": S.groupby("group").size().to_dict() if len(S) else {},
           "final_fold_selection": final_selection}
    curves = {f: {kk: [round(float(x), 6) for x in port[f][kk].fillna(0).cumsum()] for kk in ("gross", "C3")} | {"dates": [str(d.date()) for d in port[f]["C3"].index.tz_localize(None)]}
              for f in port}
    write_json(OUT / "selection.json", res | {"curves": curves})
    sel_final = []
    if final_selection:
        for c, lst in final_selection["chosen"].items():
            for fid, pol in lst:
                f = meta[fid]
                sel_final.append({"factor_id": fid, "class": c, "group": f["experiment_group"], "policy": pol, "formula_dsl": f["formula_dsl"],
                                  "economic_hypothesis": f.get("economic_hypothesis"), "horizon": engine.snap_h(f.get("prediction_horizon_days")),
                                  "timing": engine.timing_of(f["formula_dsl"]), "nh_computability": engine.nh_class(f["formula_dsl"])})
    (REP / "SELECTED_FACTORS.json").write_text(json.dumps({"generated_at": now_kst_iso(), "rule": cfg["selection"]["walk_forward"],
                                                            "selection_used_validation_through": "2025-12-31 (fold F4)",
                                                            "candidate_status": res["portfolio"].get("candidate"),
                                                            "factors": sel_final}, ensure_ascii=False, indent=1), encoding="utf-8")
    (REP / "FINAL_PORTFOLIO_CONFIG.json").write_text(json.dumps({
        "generated_at": now_kst_iso(), "status": "CANDIDATE" if res["portfolio"].get("candidate") else "NOT A CANDIDATE (criteria not met) - research configuration only",
        "factors": sel_final, "class_weights": final_selection and final_selection["class_weights_inverse_train_vol"],
        "within_class": "equal weight of factor-policy strategies", "timing": "E4 (next open; next close for amt factors)",
        "sizing": cfg["policies"]["sizing"], "cost_model": "C3", "historical_evaluation": res["portfolio"]}, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps(res, indent=1, default=str)[:4000])


if __name__ == "__main__":
    run()
