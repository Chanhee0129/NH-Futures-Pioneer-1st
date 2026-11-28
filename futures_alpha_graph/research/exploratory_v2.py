"""Phase 2 — evaluation of audit-derived research-candidate versions (EXPLORATORY, not part of any arm).

Pre-declared rule (written before this script was first run): the candidates go through exactly the v2 static,
statistical and validation rules. Only the train/validation outcome decides whether a candidate enters the forward
test; the retrospective holdout numbers are reported for transparency and are not used for any decision.

  FAG_NO_LLM=1 FAG_RESEARCH_CONFIG=research_v2.json python -m futures_alpha_graph.research.exploratory_v2
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from futures_alpha_graph.backtest import engine
from futures_alpha_graph.data import panel
from futures_alpha_graph.factors import dsl
from futures_alpha_graph.research import pipeline as P
from futures_alpha_graph.research.hypothesis_audit import V2_CANDIDATES
from futures_alpha_graph.settings import ARTIFACTS, now_kst_iso, write_json
from futures_alpha_graph.validation import static, stats


def main():
    ctx = P.build_context()
    for extra in ("GC",):
        if extra not in ctx["frames"]:
            ctx["frames"][extra] = panel.cached_continuous(extra)
    ev = dsl.Evaluator(ctx["frames"], ctx["index"])
    codes = list(ctx["frames"])
    rets = pd.DataFrame({c: ev.field(c, "ret") for c in codes})
    costs = {k: engine.Costs.from_cfg(v) for k, v in P.CFG["costs"].items()}
    bounds = {k: P.period_bounds(v) for k, v in ctx["days"].items()}
    train_win = ctx["train_mask"] & ctx["window"]
    out = []
    for f in V2_CANDIDATES:
        rec = {"factor_id": f["factor_id"], "parent": f["parent"], "label": "EXPLORATORY_V2 (audit-derived version)",
               "target": f["target"], "factor_calculation": f["factor_calculation"],
               "expected_direction": f["expected_direction"], "version_note": f["version_note"]}
        st = static.validate(dict(f, factor_name=f["factor_id"]), research_codes=set(codes), ev=ev,
                             train_mask=train_win, existing=[], existing_values={}, relation_status={},
                             alignment=None)
        vals = st.pop("values", None)
        rec["static"] = {k: v for k, v in st.items()}
        if st["state"] != "STATIC_PASSED":
            rec["state"] = st["state"]
            out.append(rec)
            continue
        res = P.evaluate_factor(ctx, f, vals, rets, costs)
        h0 = f["prediction_horizon"]
        fwd = engine.forward_return(res["legs"], ctx["index"], h0, res["hedge"])
        z = engine.rolling_z(vals, P.CFG["zscore_lookback_bars"])
        ic_tr = stats.ic_nonoverlap(z, fwd, train_win, h0)
        dir_t = (ic_tr["ic_t"] or 0) * f["expected_direction"]
        la, lb = f["target"]["long_leg"], f["target"]["short_leg"]
        lp = pd.DataFrame({c: np.log(ev.field(c, "px")) for c in (la, lb)})
        coint = stats.cointegration(lp[la][ctx["train_mask"]], lp[lb][ctx["train_mask"]])
        adf = coint.get("adf_pvalue")
        stat_ok = (adf is not None and adf < 0.10) or dir_t > 2 if f["factor_category"] in (
            "RELATIVE_VALUE", "CALENDAR_SPREAD") else dir_t > 0
        rows = []
        for gr in res["grid"]:
            row = {"h": gr["h"], "k": gr["k"]}
            for cm in ("base", "stressed"):
                for per in ("train", "validation", "oos"):
                    row[f"{per}_{cm}"] = P.period_metrics(P.slice_trades(gr["res"][cm].trades, bounds[per]),
                                                          ctx["days"][per])
            rows.append(row)
        best, n_elig = P.select_config(rows, P.CFG["min_trades_for_selection"], True)
        vb, vs = best["validation_base"], best["validation_stressed"]
        if not stat_ok:
            state = "STATISTICAL_REJECTED"
        elif vb["n_trades"] < P.CFG["min_trades_for_selection"]:
            state = "STATISTICAL_REJECTED"
        elif vb["net_pnl"] <= 0 or vb["sharpe"] <= 0:
            state = "COST_REJECTED" if vb["gross_pnl"] > 0 else "STATISTICAL_REJECTED"
        elif vs["net_pnl"] <= 0:
            state = "COST_REJECTED"
        else:
            state = "VALIDATION_PASSED"
        rec.update({"state": state, "ic_train": ic_tr, "direction_adjusted_ic_t": dir_t, "cointegration_train": coint,
                    "selected_config": {"horizon_bars": best["h"], "threshold_z": best["k"]},
                    "eligible_configs": n_elig,
                    "train": best["train_base"], "validation": vb, "validation_stressed": vs,
                    "retrospective_holdout_NOT_USED_FOR_DECISIONS": {"base": best["oos_base"],
                                                                     "adverse_stress": best["oos_stressed"]},
                    "forward_candidate": state == "VALIDATION_PASSED"})
        out.append(rec)
    write_json(ARTIFACTS / "audit" / "exploratory_v2.json", {"generated_at": now_kst_iso(), "candidates": out})
    for r in out:
        print(r["factor_id"], r["state"], {k: r.get(k) for k in ("selected_config", "direction_adjusted_ic_t")},
              "val", {k: round(r["validation"][k], 2) for k in ("n_trades", "gross_pnl", "net_pnl", "sharpe")} if "validation" in r else "")


if __name__ == "__main__":
    main()
