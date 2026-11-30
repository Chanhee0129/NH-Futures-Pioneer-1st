"""Quantitative edges for the Cross-Market Graph, estimated on data (never from LLM confidence).

OBSERVED_ASSOCIATION (US variable -> KR asset, target gap_ret): HAC-OLS slope per 1 sd of the US variable with 95% CI,
  estimated on the training window (days before the walk-forward evaluation start). This is the price reaction that is
  already in the opening price.
VALIDATED_PREDICTIVE_RELATION (target oc_ret): univariate expanding-window forecast; status VALIDATED only if OOS R2 > 0
  and Clark-West one-sided p < 0.05 after Holm across all tested edges. Otherwise the edge stays OBSERVED/REJECTED.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import statsmodels.api as sm

from event_to_alpha.graph import cross_market as G
from event_to_alpha.research import engine as E
from event_to_alpha.research.event_study import holm

L3_TO_L4 = [e for e in G.EDGES if e["target_node"] in G.ASSETS]
VAR = {n["id"]: n.get("variable") for n in G.NODES}


def estimate(design: pd.DataFrame, train_end: str) -> list[dict]:
    out = []
    pred_rows = []
    for e in L3_TO_L4:
        v, a = VAR[e["source_node"]], e["target_node"]
        g = design[(design.asset == a) & design.valid_gap].dropna(subset=[v, "gap_ret", "oc_ret"]).sort_values("date")
        tr = g[g.date < train_end]
        sd = tr[v].std()
        res = sm.OLS((tr.gap_ret * 1e4).values, sm.add_constant(tr[v].values / sd)).fit(cov_type="HAC", cov_kwds={"maxlags": 5})
        b, se = float(res.params[1]), float(res.bse[1])
        hyp = 1 if e["hypothesized_direction"] == "+" else -1
        rec = {**{k: e[k] for k in ("source_node", "target_node", "economic_mechanism", "paper_references")},
               "edge_id": f"OBS:{e['source_node']}->{a}", "relation_type": "OBSERVED_ASSOCIATION",
               "hypothesized_direction": e["hypothesized_direction"], "estimated_coefficient": round(b, 3),
               "coefficient_unit": "bp of KR gap_ret per 1 sd of US variable (HAC-OLS, training window)",
               "confidence_interval": [round(b - 1.96 * se, 3), round(b + 1.96 * se, 3)],
               "standardized_coefficient": round(b / float((tr.gap_ret * 1e4).std()), 4),
               "standardized_note": "slope per 1 sd of the US variable divided by sd of the KR gap (correlation scale)", "holding_horizon": "prev close -> open (already priced)",
               "n_obs": int(len(tr)), "train_window": [str(tr.date.min().date()), str(tr.date.max().date())],
               "sign_consistent_with_hypothesis": bool(np.sign(b) == hyp),
               "validation_status": "OBSERVED_SIGNIFICANT" if abs(b / se) > 1.96 else "OBSERVED_NOT_SIGNIFICANT",
               "source_evidence_ids": [], "counter_evidence_ids": [], "available_at": f"estimated with data < {train_end}"}
        out.append(rec)
        # predictive test on oc_ret (univariate walk-forward on all days)
        d1 = design[design.asset == a].copy()
        fc = E.walk_forward(d1, [v], min_train=250, refit=21)
        st = E.forecast_stats(fc)
        zero = fc.assign(forecast=0.0)
        cw = E.clark_west(zero, fc)
        pred_rows.append({"edge": e, "a": a, "v": v, "stats": st, "cw": cw})
    ps = np.array([r["cw"]["p_one_sided"] for r in pred_rows])
    ph = holm(np.nan_to_num(ps, nan=1.0))
    for r, p_h in zip(pred_rows, ph):
        e, st, cw = r["edge"], r["stats"], r["cw"]
        ok = st["oos_r2_vs_zero"] > 0 and p_h < 0.05
        out.append({"edge_id": f"PRED:{e['source_node']}->{r['a']}", "source_node": e["source_node"], "target_node": r["a"],
                    "relation_type": "VALIDATED_PREDICTIVE_RELATION" if ok else "PREDICTIVE_TEST_FAILED",
                    "economic_mechanism": e["economic_mechanism"], "hypothesized_direction": "two-sided (continuation/reversal)",
                    "estimated_coefficient": None, "confidence_interval": None, "holding_horizon": "open -> close (tradeable)",
                    "oos_r2": round(st["oos_r2_vs_zero"], 5), "oos_corr": round(st["corr"], 4), "hit_rate": round(st["hit_rate"], 4),
                    "clark_west_t": round(cw["cw_t"], 2), "p_one_sided": cw["p_one_sided"], "p_holm": float(p_h), "n_oos": st["n"],
                    "paper_references": e["paper_references"], "validation_status": "VALIDATED" if ok else "NOT_VALIDATED",
                    "source_evidence_ids": [], "counter_evidence_ids": [], "available_at": "walk-forward, expanding window"})
    return out
