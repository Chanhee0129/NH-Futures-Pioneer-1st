"""Phase 2 — paper-track audit: impact of the 60-day normalisation assumption and of the derived 'amount'.

No strategy is changed: this compares the pre-registered v1 run (60-day window) with the labelled post-hoc
sensitivity run (20-day window), and measures what the amount proxy (volume x close x multiplier x FX) turns the
amount-based terms into.

  python -m futures_alpha_graph.research.paper_audit
"""
from __future__ import annotations

import collections
import json

import numpy as np
import pandas as pd

from futures_alpha_graph.research import paper_track as PT
from futures_alpha_graph.research.pipeline import build_context
from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, read_json, write_json

V1 = PKG / "runs" / "v1_20261129_0250" / "artifacts"


def rank_corr(a: pd.DataFrame, b: pd.DataFrame) -> float:
    ra, rb = a.rank(axis=1), b.rank(axis=1)
    j = pd.concat([ra.stack(), rb.stack()], axis=1).dropna()
    return float(j.iloc[:, 0].corr(j.iloc[:, 1])) if len(j) > 30 else float("nan")


def main():
    v1 = read_json(V1 / "paper" / "paper_daily_oo.json")
    s20 = read_json(V1 / "paper_sens_norm20" / "paper_daily_oo.json")
    states = lambda d: dict(collections.Counter((f["arm"], f["state"]) for f in d["factors"]))
    multi = lambda d, arm: {k: {p: d["multi"][arm][k][p].get("ann_return") for p in ("validation", "oos")}
                            for k in ("static_ls_base", "dynamic_ls_ls_base", "dynamic_lo_ls_base")} if arm in d["multi"] else None
    norm = {"v1_60d_states": states(v1), "sensitivity_20d_states": states(s20),
            "b1_valid_v1": sum(1 for f in v1["factors"] if f["arm"] == "B1" and f["state"] == "VALID"),
            "b1_valid_20d": sum(1 for f in s20["factors"] if f["arm"] == "B1" and f["state"] == "VALID"),
            "b1_multi_v1": multi(v1, "B1"), "b1_multi_20d": multi(s20, "B1"),
            "note": "20-day results are a post-hoc sensitivity computed after the holdout was seen; not evidence"}
    # ---- amount proxy
    ctx = build_context()
    frames = PT.daily_frames(ctx)
    idx = pd.DatetimeIndex(sorted(set().union(*[set(d["start_utc"]) for d in frames.values()])))
    lr = PT.score_panel(frames, idx, 'vol("X") / amt("X")')
    inv_notional = PT.score_panel(frames, idx, '1 / (vol("X") * 0 + cl("X"))')
    notional = pd.DataFrame({c: d.set_index("start_utc")["notional_usd"].reindex(idx) for c, d in frames.items()})
    lpai_amt = PT.score_panel(frames, idx, 'diff(amt("X"), 1) / lag(amt("X"), 1)')
    lpai_vol = PT.score_panel(frames, idx, 'diff(vol("X"), 1) / lag(vol("X"), 1)')
    amount = {
        "MMLI_liquidity_term_vs_inverse_contract_notional_rank_corr": rank_corr(lr, 1 / notional),
        "MMLI_liquidity_term_vs_inverse_price_rank_corr": rank_corr(lr, inv_notional),
        "LPAI_amount_change_vs_volume_change_rank_corr": rank_corr(lpai_amt, lpai_vol),
        "interpretation": "with amount = volume x close x multiplier x FX, volume/amount is exactly 1/(contract notional): "
                          "MMLI's 'liquidity ratio' becomes a contract-size term, not liquidity. LPAI's amount momentum "
                          "is almost the same as volume momentum. Both are kept as REPRODUCED_ASSUMED / proxy, never as "
                          "faithful reproductions.",
    }
    b1 = read_json(V1 / "paper" / "b1_audit.json", [])
    cls = dict(collections.Counter(r["status"] for r in b1))
    out = {"generated_at": now_kst_iso(), "b1_classification": cls,
           "faithful_reproduction_claim": "only the 2 REPRODUCED factors (CMDI, LPAI) follow the text exactly; LPAI uses "
                                          "the amount proxy, CMDI ranks raw price-unit values. No factor is reported as "
                                          "a successful reproduction of the paper's results.",
           "normalisation_window": norm, "amount_proxy": amount}
    write_json(ARTIFACTS / "audit" / "paper_audit.json", out)
    print(json.dumps({k: out[k] for k in ("b1_classification", "amount_proxy")}, indent=1, default=str))
    print(json.dumps({k: norm[k] for k in ("b1_valid_v1", "b1_valid_20d", "b1_multi_v1", "b1_multi_20d")}, indent=1))


if __name__ == "__main__":
    main()
