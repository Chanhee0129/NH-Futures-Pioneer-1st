"""LLM extraction evaluation -> outputs/LLM_EXTRACTION_EVALUATION.csv + LLM_EXTRACTION_SUMMARY.json

Checks (no human gold labels exist):
  1. structural: schema valid, evidence-ID validity, numeric grounding (numbers in facts appear in cited evidence)
  2. silver labels from the official calendar: on CPI/PPI/PCE days INFLATION should be detected, NFP/GDP -> GROWTH,
     FOMC statement/minutes -> MONETARY_POLICY (recall); detection rates on days without that release are reported too
  3. market consistency: INFLATION/MONETARY_POLICY direction vs sign of the US 2Y move; GROWTH vs S&P 500 sign
     (the model sees these M facts, so agreement partly measures reading, not insight)
  4. reference annotation (independent AI annotator, blind to the model output; NOT human gold): per-type detection
     precision/recall and direction agreement
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from event_to_alpha import config as C

TYPES = ["INFLATION", "GROWTH", "MONETARY_POLICY", "OTHER"]
SILVER = {"INFLATION": {"CPI", "PPI", "PCE"}, "GROWTH": {"NFP", "GDP"}, "MONETARY_POLICY": {"FOMC_STATEMENT", "FOMC_MINUTES"}}


def shock_map(shocks):
    m = {}
    for s in shocks or []:
        if s.get("evidence_ids"):
            m.setdefault(s["shock_type"], set()).add(s.get("direction"))
    return {k: (next(iter(v)) if len(v) == 1 else "MIXED") for k, v in m.items()}


def run(reference: str | None = None) -> dict:
    ev = [json.loads(l) for l in (C.DATA / "events.jsonl").read_text(encoding="utf-8").splitlines()]
    us = pd.read_parquet(C.DATA / "us_aligned.parquet")
    ref = {}
    if reference and Path(reference).exists():
        for r in json.loads(Path(reference).read_text(encoding="utf-8")):
            ref[r["kr_date"]] = r
    rows = []
    for r in ev:
        if r["analysis_status"] not in ("OK", "INSUFFICIENT_EVIDENCE"):
            continue
        v = r.get("validation") or {}
        sm = shock_map(r.get("shocks"))
        types = {x.split(":")[0] for x in r.get("official_event_ids", [])}
        t = pd.Timestamp(r["kr_date"])
        u = us.loc[t] if t in us.index else None
        row = {"kr_date": r["kr_date"], "news_source": r.get("news_source"), "analysis_status": r["analysis_status"],
               "schema_ok": v.get("schema_ok"), "n_evidence_refs": v.get("n_evidence_refs"), "n_invalid_refs": v.get("n_invalid_refs"),
               "n_numbers": v.get("n_numbers"), "n_numbers_grounded": v.get("n_numbers_grounded"), "n_shocks": len(r.get("shocks", [])),
               "n_contradictions": len(r.get("contradicting_evidence", [])), "uncertainty": r.get("uncertainty"),
               "primary_shock": r.get("primary_shock"), "official_types": ",".join(sorted(types))}
        for ty in TYPES:
            row[f"llm_{ty}"] = sm.get(ty, "ABSENT")
        for ty, rel in SILVER.items():
            row[f"silver_{ty}"] = bool(types & rel)
        if u is not None:
            row["us_dy2_bp"] = float(u.us_dy2_bp) if pd.notna(u.us_dy2_bp) else None
            row["us_spx_ret"] = float(u.us_spx_ret) if pd.notna(u.us_spx_ret) else None
        if r["kr_date"] in ref:
            rm = shock_map([{**s, "evidence_ids": s.get("evidence_ids") or ["x"]} for s in ref[r["kr_date"]].get("shocks", [])])
            for ty in TYPES:
                row[f"ref_{ty}"] = rm.get(ty, "ABSENT")
            row["ref_primary"] = ref[r["kr_date"]].get("primary_shock")
        rows.append(row)
    df = pd.DataFrame(rows)
    df.to_csv(C.OUT / "LLM_EXTRACTION_EVALUATION.csv", index=False)
    ok = df[df.analysis_status == "OK"]
    S = {"days_evaluated": int(len(df)), "days_ok": int(len(ok)),
         "schema_valid_rate": float(df.schema_ok.mean()) if len(df) else None,
         "evidence_id_validity": float(1 - df.n_invalid_refs.sum() / max(1, df.n_evidence_refs.sum())),
         "numeric_grounding_rate": float(df.n_numbers_grounded.sum() / max(1, df.n_numbers.sum())),
         "mean_shocks_per_day": float(ok.n_shocks.mean()) if len(ok) else None,
         "detection_rate_by_type": {ty: float((ok[f"llm_{ty}"] != "ABSENT").mean()) for ty in TYPES} if len(ok) else {},
         "by_source": {s: int(n) for s, n in df.news_source.value_counts().items()}}
    sil = {}
    for ty in SILVER:
        on, off = ok[ok[f"silver_{ty}"]], ok[~ok[f"silver_{ty}"]]
        sil[ty] = {"release_days": int(len(on)), "recall_on_release_days": float((on[f"llm_{ty}"] != "ABSENT").mean()) if len(on) else None,
                   "detection_rate_other_days": float((off[f"llm_{ty}"] != "ABSENT").mean()) if len(off) else None}
    S["silver_official_calendar"] = sil
    mk = {}
    for ty, col, sgn in [("INFLATION", "us_dy2_bp", 1), ("MONETARY_POLICY", "us_dy2_bp", 1), ("GROWTH", "us_spx_ret", 1)]:
        x = ok[ok[f"llm_{ty}"].isin(["UP", "DOWN"]) & ok[col].notna() & (ok[col] != 0)]
        agree = ((x[f"llm_{ty}"] == "UP") == (x[col] * sgn > 0))
        mk[ty] = {"n_directional": int(len(x)), "agreement_with_market_sign": float(agree.mean()) if len(x) else None}
    S["market_direction_consistency"] = mk
    if "ref_primary" in df:
        rr = ok[ok.ref_primary.notna()]
        rs = {}
        for ty in TYPES:
            y_ref = rr[f"ref_{ty}"] != "ABSENT"
            y_llm = rr[f"llm_{ty}"] != "ABSENT"
            tp = int((y_ref & y_llm).sum())
            prec = tp / max(1, int(y_llm.sum()))
            rec = tp / max(1, int(y_ref.sum()))
            both = rr[y_ref & y_llm]
            dir_ag = float((both[f"ref_{ty}"] == both[f"llm_{ty}"]).mean()) if len(both) else None
            rs[ty] = {"ref_days": int(y_ref.sum()), "llm_days": int(y_llm.sum()), "precision": round(prec, 3), "recall": round(rec, 3),
                      "f1": round(2 * prec * rec / (prec + rec), 3) if prec + rec > 0 else 0.0, "direction_agreement_when_both": dir_ag}
        S["reference_annotation"] = {"annotator": "independent Claude subagent, blind to Qwen output (AI reference, not human gold)",
                                     "days": int(len(rr)), "by_type": rs,
                                     "primary_shock_agreement": float((rr.ref_primary == rr.primary_shock).mean()) if len(rr) else None}
    proto_gate = (S["schema_valid_rate"] or 0) >= 0.90 and S["evidence_id_validity"] >= 0.95
    S["pilot_gate_pass"] = bool(proto_gate)
    C.write_json(C.OUT / "LLM_EXTRACTION_SUMMARY.json", S)
    return S


if __name__ == "__main__":
    print(json.dumps(run(sys.argv[1] if len(sys.argv) > 1 else None), indent=1))
