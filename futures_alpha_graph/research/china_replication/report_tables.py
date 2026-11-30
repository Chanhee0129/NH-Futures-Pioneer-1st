"""China replication — derived tables: timing sensitivity, cost sensitivity (incl. a 0-15bp sweep), paper-vs-replication comparison.

  python -m futures_alpha_graph.research.china_replication.report_tables      (after evaluate.py, robustness.py, cn_ipca.py)

Outputs: reports/china_replication/CHINA_TIMING_SENSITIVITY.csv, CHINA_COST_SENSITIVITY.csv, PAPER_REPLICATION_COMPARISON.csv,
artifacts/china_replication/summary.json
"""
from __future__ import annotations

import pickle

import numpy as np
import pandas as pd

from futures_alpha_graph.research.china_replication import evaluate, protocol
from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, read_json, write_json

OUT = ARTIFACTS / "china_replication"
REP = PKG / "reports" / "china_replication"


def main():
    cfg = protocol.check()
    single = pd.read_csv(REP / "CHINA_SINGLE_FACTOR_RESULTS.csv")
    multi = pd.read_csv(REP / "CHINA_MULTI_FACTOR_RESULTS.csv")
    paper = pd.read_csv(REP / "PAPER_REFERENCE_TABLES.csv")
    # ---------------------------------------------------------------- timing sensitivity
    rows = []
    for (tm, pk, cls), g in single.groupby(["timing", "period", "class"]):
        rows.append({"level": "single", "group": f"class {cls}", "timing": tm, "period": pk, "n": len(g), "median_sharpe_LS_C0": g.LS_C0_sharpe.median(),
                     "positive_LS_C0": int((g.LS_C0_sharpe > 0).sum()), "t_gt_2": int((g.LS_C0_t_nw > 2).sum()), "t_lt_m2": int((g.LS_C0_t_nw < -2).sum()),
                     "median_sharpe_LS_pol_C0": g.LS_pol_C0_sharpe.median(), "median_IC": g.IC.median(), "median_turnover": g.turnover_ls.median()})
    for (tm, pk), g in single.groupby(["timing", "period"]):
        rows.append({"level": "single", "group": "all 39", "timing": tm, "period": pk, "n": len(g), "median_sharpe_LS_C0": g.LS_C0_sharpe.median(),
                     "positive_LS_C0": int((g.LS_C0_sharpe > 0).sum()), "t_gt_2": int((g.LS_C0_t_nw > 2).sum()), "t_lt_m2": int((g.LS_C0_t_nw < -2).sum()),
                     "median_sharpe_LS_pol_C0": g.LS_pol_C0_sharpe.median(), "median_IC": g.IC.median(), "median_turnover": g.turnover_ls.median()})
    m = multi[multi.universe == "CN-FULL"]
    for _, r in m.iterrows():
        rows.append({"level": "multi", "group": r.group, "portfolio": r.portfolio, "timing": r.timing, "period": r.period, "sharpe_C0": r.C0_sharpe,
                     "ann_geo_C0": r.C0_ann_geo, "t_nw_C0": r.C0_t_nw, "turnover": r.turnover, "breakeven_bp_per_side": r.breakeven_bp_per_side})
    pd.DataFrame(rows).to_csv(REP / "CHINA_TIMING_SENSITIVITY.csv", index=False, encoding="utf-8")
    # ---------------------------------------------------------------- cost sensitivity
    with open(OUT / "eval_cache.pkl", "rb") as fh:
        store = pickle.load(fh)
    D_idx = None
    crow = []
    for (tag, pname, tm, pk), v in store.items():
        ev = None
        net0 = v["net"]["C0"]
        if D_idx is None:
            D_idx = net0.index
        ev = evaluate.window(D_idx, *cfg["periods"][pk]["eval"])
        g = net0.reindex(ev).fillna(0)
        tr = v["turnover"].reindex(ev).fillna(0)
        rec = {"group": "F-AB", "universe": "CN-FULL", "portfolio": pname, "timing": tm, "period": pk, "turnover": float(tr.mean())}
        for ck, r in v["net"].items():
            rec[f"{ck}_sharpe"] = evaluate.perf(r.reindex(ev).fillna(0))["sharpe"]
        for bp in (0, 1, 2, 2.5, 3, 4, 5, 6, 8, 10, 12.5, 15):
            rec[f"sweep_{bp}bp_sharpe"] = evaluate.perf(g - tr * bp / 1e4)["sharpe"]
        rec["breakeven_bp_per_side"] = float(g.mean() / tr.mean() * 1e4) if tr.mean() > 0 else None
        crow.append(rec)
    cs = pd.DataFrame(crow)
    cs.to_csv(REP / "CHINA_COST_SENSITIVITY.csv", index=False, encoding="utf-8")
    # ---------------------------------------------------------------- paper vs replication
    ps = paper[(paper.metric == "sharpe")]
    t2, t7 = ps[ps.table == 2].set_index("factor").value, ps[ps.table == 7].set_index("factor").value
    pic = paper[(paper.table == 1) & (paper.metric == "ic_mean")].set_index("factor").value
    pir = paper[(paper.table == 1) & (paper.metric == "ir")].set_index("factor").value
    kr = read_json(ARTIFACTS / "track1_dataset" / "paper40" / "summary.json", {})
    krm = {(x["portfolio"], x["condition"]): x for x in kr.get("multi", []) if x.get("group") == "MULTI_AB"}

    def mrow(pn, tm, pk, col="C0_sharpe"):
        q = m[(m.group == "F-AB") & (m.portfolio == pn) & (m.timing == tm) & (m.period == pk)]
        return float(q[col].iloc[0]) if len(q) and q[col].iloc[0] == q[col].iloc[0] else None

    def prow(table, port, metric="sharpe"):
        q = paper[(paper.table == table) & (paper.portfolio == port) & (paper.metric == metric)]
        return float(q.value.iloc[0]) if len(q) else None
    s_is = single[(single.period == "PAPER_IS")]
    comp = []
    for period, ptab_single, ptab_multi in (("PAPER_IS", 2, 5), ("STRICT_OOS", 7, 10)):
        s1 = s_is if period == "PAPER_IS" else single[single.period == "STRICT_OOS"]
        a, b = s1[s1.timing == "T1"], s1[s1.timing == "T2"]
        pser = t2 if ptab_single == 2 else t7
        comp.append({"period": period, "metric": "single-factor LS Sharpe median", "paper": float(pser.median()), "cn_T1": a.LS_C0_sharpe.median(),
                     "cn_T2": b.LS_C0_sharpe.median(), "cn_T2_C3": None, "korea_E2": (kr.get("by_condition", {}).get("E2", {}) or {}).get("median_sharpe_LS_eval")})
        comp.append({"period": period, "metric": "positive single-factor Sharpe (count)", "paper": int((pser > 0).sum()), "cn_T1": int((a.LS_C0_sharpe > 0).sum()),
                     "cn_T2": int((b.LS_C0_sharpe > 0).sum())})
        comp.append({"period": period, "metric": "single-factor IC median", "paper": float(pic.median()) if period == "PAPER_IS" else None,
                     "cn_T1": a.IC.median(), "cn_T2": b.IC.median()})
        comp.append({"period": period, "metric": "single-factor IR median", "paper": float(pir.median()) if period == "PAPER_IS" else None,
                     "cn_T1": a.IR.median(), "cn_T2": b.IR.median()})
        for pn, pport in (("static_LS", "multi_static_long_short"), ("dynamic_LS_refLS", "multi_dynamic_refLS_long_short"),
                          ("static_LO", "multi_static_long_only"), ("dynamic_LO_refLS", "multi_dynamic_refLS_long_only")):
            comp.append({"period": period, "metric": f"{pn} Sharpe", "paper": prow(ptab_multi, pport), "paper_net": prow(ptab_multi, pport, "sharpe_net"),
                         "cn_T1": mrow(pn, "T1", period), "cn_T1_C1P": mrow(pn, "T1", period, "C1P_sharpe"), "cn_T2": mrow(pn, "T2", period),
                         "cn_T2_C3": mrow(pn, "T2", period, "C3_sharpe"),
                         "korea_E2": (krm.get((pn, "E2")) or {}).get("evaluation_sharpe"), "korea_E1": (krm.get((pn, "E1")) or {}).get("evaluation_sharpe")})
        for pn, pport in (("static_LS", "multi_static_long_short"), ("dynamic_LS_refLS", "multi_dynamic_refLS_long_short")):
            comp.append({"period": period, "metric": f"{pn} annual return (geometric)", "paper": prow(ptab_multi, pport, "ann_return"),
                         "cn_T1": mrow(pn, "T1", period, "C0_ann_geo"), "cn_T2": mrow(pn, "T2", period, "C0_ann_geo"), "cn_T2_C3": mrow(pn, "T2", period, "C3_ann_geo")})
            comp.append({"period": period, "metric": f"{pn} max drawdown", "paper": prow(ptab_multi, pport, "max_drawdown"),
                         "cn_T1": mrow(pn, "T1", period, "C0_mdd"), "cn_T2": mrow(pn, "T2", period, "C0_mdd")})
            comp.append({"period": period, "metric": f"{pn} turnover (sum |dW| per day)", "cn_T1": mrow(pn, "T1", period, "turnover"), "cn_T2": mrow(pn, "T2", period, "turnover"),
                         "korea_E2": (krm.get((pn, "E2")) or {}).get("turnover")})
            comp.append({"period": period, "metric": f"{pn} break-even cost (bp per side)", "cn_T1": mrow(pn, "T1", period, "breakeven_bp_per_side"),
                         "cn_T2": mrow(pn, "T2", period, "breakeven_bp_per_side")})
    pc = pd.DataFrame(comp)
    pc.to_csv(REP / "PAPER_REPLICATION_COMPARISON.csv", index=False, encoding="utf-8")
    # one-to-one factor comparison (default mapping)
    j = single[(single.period == "PAPER_IS") & (single.timing == "T1")].set_index("row")[["abbr", "class", "LS_C0_sharpe", "IC"]]
    j["paper_sharpe_T2"] = t2.reindex(j.index).to_numpy()
    j["paper_ic"] = pic.reindex(j.index).to_numpy()
    j["numbering_conflict"] = j.index.isin([4, 7, 25, 34])
    j.reset_index().to_csv(REP / "PAPER_FACTOR_ONE_TO_ONE.csv", index=False, encoding="utf-8")
    # which of our timings does the paper's Table 2 resemble? (same-day T0 relation would indicate look-ahead in the paper's backtest)
    sim = {}
    for tm in ("T0", "T1", "T2", "T3", "T4_5", "T4_20"):
        x = single[(single.period == "PAPER_IS") & (single.timing == tm)].set_index("row")
        sim[tm] = {"spearman_sharpe": float(x.LS_C0_sharpe.corr(t2.reindex(x.index), method="spearman")),
                   "spearman_ic": float(x.IC.corr(pic.reindex(x.index), method="spearman")),
                   "spearman_sharpe_oos_table7": float(single[(single.period == "STRICT_OOS") & (single.timing == tm)].set_index("row").LS_C0_sharpe.corr(t7, method="spearman")),
                   "median_abs_sharpe": float(x.LS_C0_sharpe.abs().median()), "n_abs_sharpe_gt_4": int((x.LS_C0_sharpe.abs() > 4).sum())}
    sim["paper_table2"] = {"median_abs_sharpe": float(t2.abs().median()), "n_abs_sharpe_gt_4": int((t2.abs() > 4).sum())}
    big = t2[t2.abs() > 4].index                                         # the paper's extreme single-factor results
    for tm in ("T0", "T1", "T2"):
        x = single[(single.period == "PAPER_IS") & (single.timing == tm)].set_index("row").LS_C0_sharpe.reindex(big)
        sim[tm]["sign_agree_on_paper_abs_sr_gt_4"] = f"{int((np.sign(x) == np.sign(t2.reindex(big))).sum())}/{len(big)}"
        sim[tm]["median_abs_sr_on_those"] = float(x.abs().median())
    j0 = single[(single.period == "PAPER_IS") & (single.timing == "T0")].set_index("row").LS_C0_sharpe
    j["T0_sharpe"] = j0.reindex(j.index).to_numpy()
    j.reset_index().to_csv(REP / "PAPER_FACTOR_ONE_TO_ONE.csv", index=False, encoding="utf-8")
    write_json(OUT / "summary.json", {"generated_at": now_kst_iso(), "comparison": pc.to_dict(orient="records"),
                                      "spearman_sharpe_T1_vs_paper": float(j.LS_C0_sharpe.corr(j.paper_sharpe_T2, method="spearman")),
                                      "spearman_ic_T1_vs_paper": float(j.IC.corr(j.paper_ic, method="spearman")), "paper_similarity_by_timing": sim})
    print(sim)
    print(pc.round(3).to_string())


if __name__ == "__main__":
    main()
