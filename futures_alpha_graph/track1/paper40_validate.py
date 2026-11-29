"""Track 1 Paper-40 — technical validation of the frozen definitions (no returns used).

  python -m futures_alpha_graph.track1.paper40_validate

Per factor: DSL parse, missing rate and daily coverage inside the eligible KR_PAPER universe, prefix-invariance
look-ahead test (recompute on data truncated at 60% of the dates; values up to the cut must not change), and the
largest cross-sectional rank correlation with the 50 existing factors (B0, B1, B1R, B2) and with the other Paper-40
definitions. Writes reports/track1_dataset_audit/PAPER40_RECLASSIFICATION.csv (the full 40-row audit table).
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from futures_alpha_graph.factors import dsl, paper_factors
from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, read_json, write_json
from futures_alpha_graph.track1 import kr_eval, kr_factorsets, paper40
from futures_alpha_graph.track1.paper40_eval import check_freeze

REP = PKG / "reports" / "track1_dataset_audit"
OUT = ARTIFACTS / "track1_dataset" / "paper40"
SRC = read_json(PKG / "research" / "literature" / "paper01_factors_b1.json")


def main():
    cfg = check_freeze()
    frames, idx, R, Roo, CK, notional, U = kr_eval.load()
    M = U["KR_PAPER"]
    ev = dsl.Evaluator(frames, idx)
    cut = idx[int(len(idx) * 0.6)]
    trunc = {c: f[f.start_utc <= cut] for c, f in frames.items()}
    ev2 = dsl.Evaluator(trunc, idx[idx <= cut])
    sample = idx[::3]                                        # rank-correlation on every 3rd date (speed)
    exist = {}
    for arm, f in kr_eval.factor_sets(["B0", "B1", "B2"]) + [("B1R", f) for f in kr_factorsets.b1r()]:
        s = pd.DataFrame({c: ev.eval(dsl.parse(paper_factors.instantiate(f["expr"], c))) for c in frames}).where(M)
        exist[f["factor_id"]] = s.reindex(sample).rank(axis=1, pct=True).stack()
    desc = {r["row"]: r for r in SRC["table_b1"]}
    b1 = {f["row"]: f for f in paper_factors.b1_audit()}
    rows, mine = [], {}
    for f in cfg["factors"]:
        d = desc[f["row"]]
        old = b1.get(f["row"], {})
        rec = {"row": f["row"], "abbr": f["abbr"], "full_name": d.get("full_name"), "paper_description_paraphrase": d.get("description"),
               "paper_inputs": "; ".join(d.get("inputs") or []), "class": f["class"],
               "class_label": {"A": "EXPLICIT", "B": "APPROX_MINOR", "C": "APPROX_MAJOR", "D": "NOT_REPRODUCIBLE"}[f["class"]],
               "implemented_expr": f["expr"], "assumptions": f["assumptions"], "vs_existing": f["vs_existing"],
               "existing_B1_status": old.get("status"), "existing_B1_expr": old.get("expr"),
               "text_factor_number_evidence": d.get("mapping_source"), "code": "futures_alpha_graph/track1/paper40.py P40 row " + str(f["row"])}
        if not f["expr"]:
            rows.append(rec | {"computable": False, "validation": "NOT_IMPLEMENTED (core definition missing)"})
            continue
        sc = pd.DataFrame({c: ev.eval(paper40.parse(paper_factors.instantiate(f["expr"], c))) for c in frames})
        v = sc.where(M)
        per = v.notna().sum(axis=1)
        sc2 = pd.DataFrame({c: ev2.eval(paper40.parse(paper_factors.instantiate(f["expr"], c))) for c in frames if not trunc[c].empty})
        a = sc.loc[sc2.index, sc2.columns]
        leak = bool((((a - sc2).abs() > 1e-9 * (1 + a.abs())) & a.notna() & sc2.notna()).any().any())
        rk = v.reindex(sample).rank(axis=1, pct=True).stack()
        best, bc = None, 0.0
        for fid, o in exist.items():
            j = pd.concat([rk, o], axis=1, join="inner").dropna()
            if len(j) > 500:
                c = abs(float(j.iloc[:, 0].corr(j.iloc[:, 1])))
                if c > bc:
                    best, bc = fid, c
        mine[f["factor_id"]] = rk
        rec |= {"computable": True, "missing_rate_eligible": round(float(1 - v.notna().sum().sum() / max(M.sum().sum(), 1)), 4),
                "coverage_median_series": float(per[per > 0].median()) if (per > 0).any() else 0.0,
                "inf_or_nan_only": bool(v.notna().sum().sum() == 0), "lookahead_prefix_test": "FAIL" if leak else "PASS",
                "max_abs_rank_corr_existing": round(bc, 3), "most_similar_existing": best}
        rows.append(rec)
        print(f["factor_id"], rec["lookahead_prefix_test"], rec["missing_rate_eligible"], round(bc, 2), best, flush=True)
    df = pd.DataFrame(rows)
    # duplicates among the Paper-40 definitions themselves
    sim = []
    for r in df.itertuples():
        fid = f"P40-{r.row:02d}-{r.abbr}"
        if fid not in mine:
            sim.append((None, None))
            continue
        best, bc = None, 0.0
        for g, o in mine.items():
            if g == fid:
                continue
            j = pd.concat([mine[fid], o], axis=1, join="inner").dropna()
            c = abs(float(j.iloc[:, 0].corr(j.iloc[:, 1]))) if len(j) > 500 else 0.0
            if c > bc:
                best, bc = g, c
        sim.append((round(bc, 3), best))
    df["max_abs_rank_corr_paper40"] = [s[0] for s in sim]
    df["most_similar_paper40"] = [s[1] for s in sim]
    df["validation"] = np.where(df.computable & (df.get("lookahead_prefix_test") == "PASS") & (df.get("missing_rate_eligible", 1) < 0.5),
                                "TECHNICALLY_VALID", df.get("validation"))
    df.to_csv(REP / "PAPER40_RECLASSIFICATION.csv", index=False, encoding="utf-8")
    write_json(OUT / "validation.json", {"generated_at": now_kst_iso(), "class_counts": df["class"].value_counts().to_dict(),
                                         "technically_valid": int((df.validation == "TECHNICALLY_VALID").sum()),
                                         "lookahead_fail": int((df.get("lookahead_prefix_test") == "FAIL").sum()), "llm_calls": 0})
    print(df[["row", "abbr", "class", "validation", "max_abs_rank_corr_existing", "max_abs_rank_corr_paper40"]].to_string())


if __name__ == "__main__":
    main()
