"""China replication — mechanical evaluation of the frozen Stage-2 gates R and E (configs/china_replication.json).

  python -m futures_alpha_graph.research.china_replication.gates

Reads only the output CSVs / JSON of panel, evaluate and robustness; writes artifacts/china_replication/gates.json.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats

from futures_alpha_graph.research.china_replication import protocol
from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, read_json, write_json

OUT = ARTIFACTS / "china_replication"
REP = PKG / "reports" / "china_replication"
PRIMARY = ("static_LS", "dynamic_LS_refLS")


def _m(multi, **kw):
    q = multi
    for k, v in kw.items():
        q = q[q[k] == v]
    return q.iloc[0] if len(q) else None


def gate_r(cfg) -> dict:
    cov = pd.read_csv(REP / "CHINA_UNIVERSE.csv")
    is_ok = (cov.share_days_paper_is >= 0.8).mean()
    oos_ok = (cov.share_days_strict_oos >= 0.9).mean()
    r1 = bool(is_ok >= 0.8 and oos_ok >= 0.8)
    val = pd.read_csv(REP / "CHINA_FACTOR_VALIDATION.csv")
    rob = read_json(OUT / "robustness.json")
    n_comp = int(val[val.universe == "CN-FULL"].computable.sum())
    r2 = bool(n_comp >= 30 and rob["leak_test"]["pass"] and rob["known_answer"]["pass"])
    single = pd.read_csv(REP / "CHINA_SINGLE_FACTOR_RESULTS.csv")
    paper = pd.read_csv(REP / "PAPER_REFERENCE_TABLES.csv")
    ps = paper[(paper.table == 2) & (paper.metric == "sharpe")].set_index("factor").value
    ours = single[(single.timing == "T1") & (single.period == "PAPER_IS")].set_index("row").LS_C0_sharpe
    j = pd.concat([ours.rename("ours"), ps.rename("paper")], axis=1).dropna()
    rho, p2 = stats.spearmanr(j.ours, j.paper)
    p1 = p2 / 2 if rho > 0 else 1 - p2 / 2
    multi = pd.read_csv(REP / "CHINA_MULTI_FACTOR_RESULTS.csv")
    prim = {}
    for pn in PRIMARY:
        a = _m(multi, universe="CN-FULL", group="F-AB", portfolio=pn, timing="T1", period="PAPER_IS")
        b = _m(multi, universe="CN-FULL", group="F-AB", portfolio=pn, timing="T1", period="STRICT_OOS")
        prim[pn] = {"is_sharpe": a.C0_sharpe, "is_t": a.C0_t_nw, "strict_oos_sharpe": b.C0_sharpe,
                    "ok": bool(a.C0_sharpe > 0 and (a.C0_t_nw or 0) > 2 and b.C0_sharpe > 0)}
    r3 = bool(rho > 0 and p1 < 0.05 and all(v["ok"] for v in prim.values()))
    return {"R1_data": {"pass": r1, "share_products_80pct_is_days": float(is_ok), "share_products_90pct_oos_days": float(oos_ok)},
            "R2_implementation": {"pass": r2, "computable_factors": n_comp, "leak_test": rob["leak_test"]["pass"], "known_answer": rob["known_answer"]["pass"]},
            "R3_direction": {"pass": r3, "spearman_vs_table2": float(rho), "p_one_sided": float(p1), "n_factors": int(len(j)), "primary": prim},
            "pass": bool(r1 and r2 and r3), "data_limited": not r1}


def gate_e(cfg, r_pass: bool) -> dict:
    multi = pd.read_csv(REP / "CHINA_MULTI_FACTOR_RESULTS.csv")
    rob = pd.read_csv(REP / "CHINA_ROBUSTNESS.csv")
    res = {}
    for pn in PRIMARY:
        g = lambda tm, pk: _m(multi, universe="CN-FULL", group="F-AB", portfolio=pn, timing=tm, period=pk)
        is2, oos2, post2 = g("T2", "PAPER_IS"), g("T2", "STRICT_OOS"), g("T2", "POST")
        e1 = bool(is2.C0_sharpe > 0 and (is2.C0_t_nw or 0) > 2.24 and oos2.C0_sharpe > 0 and post2.C0_sharpe > 0)
        e2 = bool(all(x.C1a_sharpe > 0 for x in (is2, oos2, post2)))
        liq = _m(multi, universe="CN-LIQ", group="F-AB", portfolio=pn, timing="T2", period="PAPER_IS")
        rb = rob[(rob.timing == "T2") & (rob.period == "PAPER_IS") & (rob.portfolio == pn)]
        drop_days = rb[(rb.variant == "drop_top1pct_abs_days") & (rb.cost == "C1a")].sharpe
        loo = rb[rb.variant.str.startswith("drop_") & (rb.variant != "drop_top1pct_abs_days") & (rb.cost == "C1a")].sharpe
        share = rb[(rb.variant == "base") & (rb.cost == "C0")].max_asset_class_pnl_share
        e3 = bool(liq is not None and liq.C1a_sharpe > 0 and len(drop_days) and drop_days.iloc[0] > 0 and len(loo) and (loo > 0).all()
                  and len(share) and share.iloc[0] <= 0.6)
        comb = rob[(rob.timing == "T2") & (rob.period == "STRICT_OOS+POST") & (rob.portfolio == pn) & (rob.cost == "C3")].sharpe
        e4 = bool(len(comb) and comb.iloc[0] > 0)
        res[pn] = {"E1": e1, "E2": e2, "E3": e3, "E4": e4,
                   "T2_C0_sharpe": {"IS": is2.C0_sharpe, "STRICT_OOS": oos2.C0_sharpe, "POST": post2.C0_sharpe, "IS_t": is2.C0_t_nw},
                   "T2_C1a_sharpe": {"IS": is2.C1a_sharpe, "STRICT_OOS": oos2.C1a_sharpe, "POST": post2.C1a_sharpe},
                   "T2_C3_sharpe": {"STRICT_OOS": oos2.C3_sharpe, "POST": post2.C3_sharpe, "combined": float(comb.iloc[0]) if len(comb) else None},
                   "CN_LIQ_T2_C1a_IS": None if liq is None else liq.C1a_sharpe,
                   "drop_top1pct_T2_C1a_IS": float(drop_days.iloc[0]) if len(drop_days) else None,
                   "leave_one_class_out_T2_C1a_IS_min": float(loo.min()) if len(loo) else None,
                   "max_asset_class_share": float(share.iloc[0]) if len(share) else None}
    best = [pn for pn, v in res.items() if v["E1"] and v["E2"] and v["E3"] and v["E4"]]
    return {"by_portfolio": res, "pass": bool(r_pass and best), "passing_portfolios": best}


def verdict(r: dict, e: dict, multi: pd.DataFrame) -> str:
    """Brief's categories: DIAGNOSTIC REPLICATION ONLY = the paper-like (T1) replication holds (Gate R) but the executable test fails.
    Correction made after the first gate run (2026-11-30, documented in CHINA_REPLICATION_VERDICT.md): the first draft also called it
    DIAGNOSTIC when both T1 primary Sharpes were merely positive, which does not meet the brief's definition; the rule is now stricter."""
    if r["data_limited"]:
        return "DATA LIMITED"
    if r["pass"] and e["pass"]:
        return "REPLICATION SUPPORTED / TRANSFER PENDING"   # transfer verdict set only after Stage 2 runs
    if r["pass"]:
        return "DIAGNOSTIC REPLICATION ONLY"
    return "REPLICATION NOT SUPPORTED"


def main():
    cfg = protocol.check()
    r = gate_r(cfg)
    e = gate_e(cfg, r["pass"])
    multi = pd.read_csv(REP / "CHINA_MULTI_FACTOR_RESULTS.csv")
    out = {"generated_at": now_kst_iso(), "config_version": cfg["version"], "R": r, "E": e, "china_verdict": verdict(r, e, multi),
           "stage2_us_transfer": "RUN" if (r["pass"] and e["pass"]) else "NOT RUN (gate failed) — only US data feasibility and product mapping prepared"}
    write_json(OUT / "gates.json", out)
    print(out)


if __name__ == "__main__":
    main()
