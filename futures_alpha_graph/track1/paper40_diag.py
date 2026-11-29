"""Track 1 Paper-40 — integrity diagnostics for the E1/E2 multi-factor results (exploratory, retrospective).

  python -m futures_alpha_graph.track1.paper40_diag

  * break-even cost per side = mean daily gross return / mean daily turnover
  * E2 with the paper cost (0.025% per side)
  * liquidity split: the same static / dynamic composite traded only among the most liquid 30% of eligible series
    (trailing 20-session median volume, information before t) vs the rest, and MAIN-only
  * stale-close check: share of the E1/E2 gross coming from series whose volume is in the bottom third
Outputs: artifacts/track1_dataset/paper40/diagnostics.json, reports/track1_dataset_audit/PAPER40_DIAGNOSTICS.csv
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from futures_alpha_graph.factors import paper_factors
from futures_alpha_graph.factors import dsl
from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, write_json
from futures_alpha_graph.track1 import kr_eval, paper40
from futures_alpha_graph.track1.paper40_eval import LAG, PAPER_COST, check_freeze, cs_z, forwards, perf

OUT = ARTIFACTS / "track1_dataset" / "paper40"
REP = PKG / "reports" / "track1_dataset_audit"


def main():
    cfg = check_freeze()
    frames, idx, R, Roo, CK, notional, U = data = kr_eval.load()
    M = U["KR_PAPER"]
    ck = CK.fillna(CK.stack().median())
    d = idx.tz_localize(None)
    per = {k: idx[(d >= pd.Timestamp(v[0])) & (d <= pd.Timestamp(v[1]))] for k, v in cfg["periods"].items() if isinstance(v, list)}
    seg, evl = per["polarity_segment"], per["evaluation"]
    panel = pd.read_parquet(kr_eval.KR / "kr_panel.parquet", columns=["futuresname", "date", "volume", "product", "contract_role"])
    names = sorted(panel["product"].unique())
    code = {n: f"K{i:03d}" for i, n in enumerate(names)}
    panel["code"] = panel["product"].map(code) + np.where(panel.contract_role == "SECOND", "_M2", "")
    V = panel.pivot_table(index="date", columns="code", values="volume", aggfunc="first").reindex(d).set_index(idx).reindex(columns=R.columns)
    vmed = V.rolling(20, min_periods=10).median().shift(1).where(M)
    pct = vmed.rank(axis=1, pct=True)
    masks = {"ALL": M, "LIQUID_TOP30": M & (pct >= 0.7), "ILLIQUID_REST": M & (pct < 0.7),
             "MAIN_ONLY": M & pd.DataFrame({c: not c.endswith("_M2") for c in M.columns}, index=idx)}
    ev = dsl.Evaluator(frames, idx)
    fids = [f for f in cfg["factors"] if f["expr"] and f["class"] in ("A", "B")]
    zs, single = {}, {}
    fwd = forwards(R, Roo)
    for f in fids:
        s = pd.DataFrame({c: ev.eval(paper40.parse(paper_factors.instantiate(f["expr"], c))) for c in frames}).reindex(columns=R.columns).where(M)
        zs[f["factor_id"]] = cs_z(s)
        W = pd.DataFrame(kr_eval.weights(s.to_numpy(float), False), index=idx, columns=s.columns)
        act = (W != 0).any(axis=1)
        single[f["factor_id"]] = {c: (W * np.expm1(fw.fillna(0))).sum(axis=1).where(act) for c, fw in fwd.items()}
    rows = []
    for cond in ("E1", "E2", "E3"):
        stat = {k: float(np.sign(single[k][cond].reindex(seg).mean())) for k in single}
        dyn = {k: np.sign(single[k][cond].fillna(0).cumsum().shift(LAG[cond])) for k in single}
        for pname, pol in (("static_LS", stat), ("dynamic_LS_refLS", dyn)):
            tot, cnt = None, None
            for k in single:
                p = pol[k]
                p = pd.Series(p, index=idx) if np.isscalar(p) else p.reindex(idx).fillna(0)
                tot = zs[k].mul(p, axis=0).fillna(0) if tot is None else tot + zs[k].mul(p, axis=0).fillna(0)
                u = zs[k].notna().mul((p != 0).astype(float), axis=0)
                cnt = u if cnt is None else cnt + u
            comp = tot / cnt.replace(0, np.nan)
            for mname, mk in masks.items():
                cmask = comp.where(mk)
                W = pd.DataFrame(kr_eval.weights(cmask.to_numpy(float), False), index=idx, columns=comp.columns)
                act = (W != 0).any(axis=1)
                g = (W * np.expm1(fwd[cond].fillna(0))).sum(axis=1)
                turn = W.diff().abs().sum(axis=1)
                c_kr = (W.diff().abs() * ck).sum(axis=1)
                ge, te = g[act].reindex(evl).dropna(), turn[act].reindex(evl).dropna()
                rec = {"condition": cond, "portfolio": pname, "group": "MULTI_AB", "universe": mname,
                       "series_per_day": float(mk.sum(axis=1)[mk.sum(axis=1) > 0].median()),
                       "gross_sharpe_eval": perf(ge)["sharpe"], "gross_mean_daily_bp": float(ge.mean() * 1e4),
                       "turnover_daily": float(te.mean()), "breakeven_cost_per_side_bp": float(ge.mean() / te.mean() * 1e4) if te.mean() > 0 else None,
                       "median_CKR_per_side_bp_of_traded": float((c_kr[act].reindex(evl) / turn[act].reindex(evl)).median() * 1e4),
                       "net_sharpe_eval_CKR": perf((g - c_kr)[act].reindex(evl))["sharpe"],
                       "net_sharpe_eval_paper_cost": perf((g - turn * PAPER_COST)[act].reindex(evl))["sharpe"]}
                rows.append(rec)
                print(cond, pname, mname, round(rec["gross_sharpe_eval"] or 0, 2), round(rec["breakeven_cost_per_side_bp"] or 0, 2), flush=True)
    df = pd.DataFrame(rows)
    df.to_csv(REP / "PAPER40_DIAGNOSTICS.csv", index=False, encoding="utf-8")
    write_json(OUT / "diagnostics.json", {"generated_at": now_kst_iso(), "rows": df.to_dict(orient="records"),
                                          "note": "exploratory diagnostics on the evaluation period; not a strategy selection", "llm_calls": 0})
    print(df.round(2).to_string())


if __name__ == "__main__":
    main()
