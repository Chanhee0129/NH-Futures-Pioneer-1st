"""Phase 2 — v1 vs v2 comparison (retrospective audit), failure-cause distribution, gross vs net, budget-matched
arm comparison by resampling, and hypothesis-chain pass rates.

  python -m futures_alpha_graph.research.phase2_compare
"""
from __future__ import annotations

import collections
import json

import numpy as np

from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, read_json, write_json

V1 = PKG / "runs" / "v1_20261129_0250" / "artifacts"
CAUSE = {  # map states/reasons to causes
    "FORMULA_INVALID": "data/formula (sparse source or NaN)", "DUPLICATE": "duplicate",
    "DATA_UNAVAILABLE": "data unavailable", "ECONOMIC_EVIDENCE_INSUFFICIENT": "economic evidence",
    "COST_REJECTED": "costs (gross>0, net<=0) or stressed net<=0", "OOS_REJECTED": "holdout (retrospective) negative",
    "OOS_PASSED": "passed", "VALIDATION_PASSED": "passed validation",
}


def cause_of(f) -> str:
    s, r = f["state"], " ".join(f.get("reasons") or [])
    if s == "STATISTICAL_REJECTED":
        if "validation trades" in r:
            return "too few validation trades"
        if "IC t=" in r and "best validation config" not in r:
            return "no training predictive power (IC sign/ADF)"
        return "validation backtest negative"
    return CAUSE.get(s, s)


def arm_rows(reg, g):
    return [f for f in reg if f["group"] == g]


def pnl(f, per, kind="base", key="net_pnl"):
    return (((f.get(per) or {}).get(kind) or {}).get(key))


def resample(reg, m=11, draws=2000, seed=11) -> dict:
    rng = np.random.default_rng(seed)
    out = {}
    for g in sorted({f["group"] for f in reg}):
        rows = arm_rows(reg, g)
        n = len(rows)
        vp, val_net, oos_net, best_oos = [], [], [], []
        for _ in range(draws if n > m else 1):
            sub = [rows[i] for i in (rng.choice(n, m, replace=False) if n > m else range(n))]
            passed = [f for f in sub if f.get("strategy")]
            vp.append(len(passed))
            val_net.append(sum(pnl(f, "validation") or 0 for f in passed))
            oos_net.append(sum(pnl(f, "oos") or 0 for f in passed))
            if passed:
                b = max(passed, key=lambda f: pnl(f, "validation", key="sharpe") or -99)
                best_oos.append(pnl(b, "oos") or 0)
        oos = np.array(oos_net)
        out[g] = {"candidates": n, "subset_size": min(m, n), "draws": len(vp),
                  "mean_validation_passed": float(np.mean(vp)), "p_any_validation_pass": float(np.mean(np.array(vp) > 0)),
                  "mean_val_net": float(np.mean(val_net)), "mean_retro_oos_net": float(oos.mean()),
                  "p_retro_oos_net_positive": float((oos > 0).mean()), "retro_oos_net_p10_p90": [float(np.percentile(oos, 10)), float(np.percentile(oos, 90))],
                  "mean_best_validated_retro_oos": float(np.mean(best_oos)) if best_oos else None}
    return out


def gross_net(reg) -> dict:
    out = {}
    for g in sorted({f["group"] for f in reg}):
        rows = [f for f in arm_rows(reg, g) if f.get("validation")]
        for book in ("pair", "single"):
            sub = [f for f in rows if (f["target"] or {}).get("type") == book]
            if not sub:
                continue
            vg = sum(pnl(f, "validation", key="gross_pnl") or 0 for f in sub)
            vn = sum(pnl(f, "validation") or 0 for f in sub)
            out[f"{g}|{book}"] = {"factors_backtested": len(sub), "val_gross_sum_selected_configs": vg,
                                  "val_net_sum_selected_configs": vn,
                                  "gross_positive": sum(1 for f in sub if (pnl(f, "validation", key="gross_pnl") or 0) > 0),
                                  "net_positive": sum(1 for f in sub if (pnl(f, "validation") or 0) > 0)}
    return out


def main():
    r1 = read_json(V1 / "factors" / "registry.json", [])
    r2 = read_json(ARTIFACTS / "factors" / "registry.json", [])
    s1 = read_json(V1 / "backtest" / "experiment_summary.json", {})
    s2 = read_json(ARTIFACTS / "backtest" / "experiment_summary.json", {})
    hyp = read_json(ARTIFACTS / "audit" / "hypothesis_audit.json", {})
    m1 = {f["factor_id"]: f for f in r1}
    recovered = {}
    evaluated = {}
    for g in sorted({f["group"] for f in r2}):
        a1, a2 = arm_rows(r1, g), arm_rows(r2, g)
        bug1 = [f for f in a1 if f["state"] in ("FORMULA_INVALID", "DUPLICATE")]
        rec_ = [f["factor_id"] for f in a2 if m1.get(f["factor_id"], {}).get("state") in ("FORMULA_INVALID", "DUPLICATE")
                and f["state"] not in ("FORMULA_INVALID", "DUPLICATE")]
        recovered[g] = {"v1_removed_by_validator": len(bug1), "recovered_in_v2": len(rec_), "ids": rec_}
        evaluated[g] = {"v1_backtested": sum(1 for f in a1 if f.get("grid")),
                        "v2_backtested": sum(1 for f in a2 if f.get("grid")),
                        "v1_trials": s1["groups"].get(g, {}).get("n_trials"), "v2_trials": s2["groups"][g]["n_trials"]}
    causes = {g: dict(collections.Counter(cause_of(f) for f in arm_rows(r2, g))) for g in sorted({f["group"] for f in r2})}
    chain = {g: {"n": v["n"], "consistent": v["consistent"], "rate": v["consistent"] / v["n"] if v["n"] else None,
                 "verdicts": v["verdicts"]} for g, v in (hyp.get("by_group") or {}).items()}
    out = {"generated_at": now_kst_iso(), "label": "RETROSPECTIVE AUDIT on the already-opened holdout; not new evidence",
           "recovered_by_fixes": recovered, "evaluated": evaluated, "failure_causes_v2": causes,
           "hypothesis_chain_pass": chain, "gross_vs_net_validation_v2": gross_net(r2),
           "budget_matched_resampling_v2": resample(r2),
           "arms_v1_v2": {g: {"v1": {k: s1["groups"].get(g, {}).get(k) for k in ("validation_pass", "oos_pass")},
                              "v2": {k: s2["groups"][g].get(k) for k in ("validation_pass", "oos_pass")},
                              "v1_portfolio_oos": s1["groups"].get(g, {}).get("portfolio", {}).get("oos", {}).get("net_pnl"),
                              "v2_portfolio_oos": s2["groups"][g]["portfolio"]["oos"]["net_pnl"]} for g in s2["groups"]}}
    write_json(ARTIFACTS / "audit" / "phase2_compare.json", out)
    print(json.dumps({k: out[k] for k in ("recovered_by_fixes", "evaluated", "failure_causes_v2", "hypothesis_chain_pass",
                                          "budget_matched_resampling_v2")}, indent=1, default=str)[:6000])


if __name__ == "__main__":
    main()
