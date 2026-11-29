"""Disclosure extraction pilot: D0 rule parser vs D1 gpt-6-luna vs D2 rule+gpt-6-luna on source-verified labels.

Usage:
  python -m etf_flow_lab.disclosures.pilot --methods D0              # offline
  python -m etf_flow_lab.disclosures.pilot --methods D0,D1,D2        # GPT calls under the cost guard (cached)
  python -m etf_flow_lab.disclosures.pilot --escalate gpt-5.6-terra  # same eval cases, only if luna had critical errors
Outputs: reports/RULE_EXTRACTION_EVAL.csv, artifacts/disclosures/DISCLOSURE_EXTRACTIONS.jsonl,
artifacts/disclosures/extraction_eval_summary.json
"""
from __future__ import annotations

import argparse
import csv
import json
import time

from etf_flow_lab.disclosures.evaluation.score import score_case, summarize
from etf_flow_lab.disclosures.extraction import gpt_extract as G
from etf_flow_lab.disclosures.parsers.rule_parser import extract as rule_extract
from etf_flow_lab.llm.cloud_client import structured_call
from etf_flow_lab.llm.cost_guard import BudgetExceeded
from etf_flow_lab.settings import ARTIFACTS, PKG, REPORTS, now_kst_iso, read_json, write_json

LABELS = PKG / "disclosures" / "evaluation" / "reference_labels.json"
OUT = ARTIFACTS / "disclosures"


def _doc_ids() -> dict:
    reg = read_json(ARTIFACTS / "disclosures" / "document_registry.json")
    return {d["doc_id"].rsplit("_", 1)[0]: d["doc_id"] for d in reg["documents"]}


def run_method(method: str, etf: str, doc_id: str, model: str) -> tuple[dict, dict]:
    """Returns (field -> {value,page,quote}, meta)."""
    if method == "D0":
        t0 = time.monotonic()
        ex = rule_extract(doc_id)
        meta = {"latency_s": round(time.monotonic() - t0, 4), "tokens_in": 0, "tokens_out": 0, "usd": 0.0}
        return ({k: ({"value": v["value"], "page": v["page"], "span": v["span"]} if v else None)
                 for k, v in ex.items()}, meta)
    hints = rule_extract(doc_id) if method == "D2" else None
    user = G.build_user(doc_id, etf, rule_hints=hints)
    if model.startswith("local:"):
        from etf_flow_lab.llm.local_client import structured_call as local_call
        rec = local_call(model.split(":", 1)[1], G.SYSTEM, user, G.SCHEMA)
        parsed = rec.get("parsed") or {}
        u = rec.get("usage", {})
        meta = {"latency_s": rec.get("latency_s"), "tokens_in": u.get("input_tokens", 0),
                "tokens_out": u.get("output_tokens", 0), "usd": 0.0, "cached": rec.get("cached"),
                "schema_errors": (G.validate(parsed) if parsed else ["no output"])[:5], "error": rec.get("error"),
                "hypotheses": parsed.get("model_proposed_hypotheses", []),
                "exceptions": parsed.get("exception_conditions", [])}
        return ({k: parsed.get(k) for k in G.SCHEMA["required"] if k not in ("exception_conditions",
                                                                           "model_proposed_hypotheses")}, meta)
    purpose = "disclosure_extraction_pilot" if model == "gpt-6-luna" else "disclosure_extraction_escalation"
    rec = structured_call(model, G.SYSTEM, user, G.SCHEMA, "etf_rules", purpose=purpose)
    parsed = rec.get("parsed") or {}
    errs = G.validate(parsed) if parsed else ["no output"]
    u = rec.get("usage", {})
    from etf_flow_lab.llm.cost_guard import price_cost
    meta = {"latency_s": rec.get("latency_s"), "tokens_in": u.get("input_tokens", 0),
            "tokens_out": u.get("output_tokens", 0), "reasoning_tokens": u.get("reasoning_tokens", 0),
            "usd": round(price_cost(model, u.get("input_tokens", 0), u.get("output_tokens", 0),
                                    u.get("cached_tokens", 0)), 6) if u else 0.0,
            "cached": rec.get("cached"), "schema_errors": errs[:5], "error": rec.get("error"),
            "hypotheses": parsed.get("model_proposed_hypotheses", []),
            "exceptions": parsed.get("exception_conditions", [])}
    return ({k: parsed.get(k) for k in G.SCHEMA["required"] if k not in ("exception_conditions",
                                                                       "model_proposed_hypotheses")}, meta)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--methods", default="D0")
    ap.add_argument("--model", default="gpt-6-luna")
    ap.add_argument("--etfs", default="")
    a = ap.parse_args()
    labels = read_json(LABELS)
    docs = _doc_ids()
    split = {e: s for s, es in labels["_meta"]["splits"].items() for e in es}
    rows, extractions, metas = [], [], {}
    etfs = [e for e in labels["labels"] if not a.etfs or e in a.etfs.split(",")]
    for method in a.methods.split(","):
        mname = method if method == "D0" else f"{method}:{a.model}"
        for etf in etfs:
            lab = labels["labels"][etf]
            doc_id = docs[lab["doc"]]
            try:
                pred, meta = run_method(method, etf, doc_id, a.model)
            except BudgetExceeded as e:
                print("BLOCKED", mname, etf, e)
                continue
            metas[(mname, etf)] = meta
            extractions.append({"method": mname, "etf_code": etf, "doc_id": doc_id, "prompt_version":
                                None if method == "D0" else G.PROMPT_VERSION, "extracted_at": now_kst_iso(),
                                "fields": {k: ({"value": v.get("value"), "page": v.get("page"),
                                                "quote": (v.get("quote") or v.get("span") or "")[:120]} if v else None)
                                           for k, v in pred.items()},
                                "exceptions": meta.get("exceptions", []),
                                "model_proposed_hypotheses": meta.get("hypotheses", []),
                                "verification_status": "SCORED_AGAINST_SOURCE_VERIFIED_REFERENCE",
                                "usage": {k: meta.get(k) for k in ("tokens_in", "tokens_out", "usd", "latency_s")}})
            for field in labels["_meta"]["fields"]:
                ref_v, ref_p = lab[field]
                r = score_case(field, ref_v, ref_p, pred.get(field), doc_id)
                r.update(method=mname, etf_code=etf, split=split.get(etf), doc_id=doc_id)
                rows.append(r)
    OUT.mkdir(parents=True, exist_ok=True)
    # append-merge: keep rows of other methods already evaluated
    old_csv = REPORTS / "RULE_EXTRACTION_EVAL.csv"
    prev = []
    if old_csv.exists():
        with open(old_csv, encoding="utf-8-sig") as fh:
            prev = [r for r in csv.DictReader(fh) if r["method"] not in {x["method"] for x in rows}]
    cols = ["method", "split", "etf_code", "field", "ref", "pred", "outcome", "page_ok", "quote_grounded",
            "critical_error", "doc_id"]
    with open(old_csv, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in prev:
            w.writerow(r)
        for r in rows:
            w.writerow({**r, "ref": json.dumps(r["ref"], ensure_ascii=False), "pred": json.dumps(r["pred"], ensure_ascii=False)})
    ext_path = OUT / "DISCLOSURE_EXTRACTIONS.jsonl"
    keep = []
    if ext_path.exists():
        keep = [json.loads(l) for l in ext_path.read_text(encoding="utf-8").splitlines() if l.strip()]
        keep = [x for x in keep if x["method"] not in {e["method"] for e in extractions}]
    ext_path.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in keep + extractions) + "\n", encoding="utf-8")
    summ = read_json(OUT / "extraction_eval_summary.json", {}) or {}
    for m in {r["method"] for r in rows}:
        mr = [r for r in rows if r["method"] == m]
        ms = [v for (mm, _), v in metas.items() if mm == m]
        summ[m] = {"all": summarize(mr), "eval": summarize([r for r in mr if r["split"] == "eval"]),
                   "dev": summarize([r for r in mr if r["split"] == "dev"]),
                   "tokens_in": sum(x.get("tokens_in", 0) or 0 for x in ms),
                   "tokens_out": sum(x.get("tokens_out", 0) or 0 for x in ms),
                   "usd_list_price": round(sum(x.get("usd", 0) or 0 for x in ms), 6),
                   "mean_latency_s": round(sum(x.get("latency_s", 0) or 0 for x in ms) / max(len(ms), 1), 3),
                   "schema_error_docs": sum(bool(x.get("schema_errors")) for x in ms),
                   "evaluated_at": now_kst_iso()}
        print(m, json.dumps(summ[m]["all"], ensure_ascii=False), "usd", summ[m]["usd_list_price"])
    write_json(OUT / "extraction_eval_summary.json", summ)


if __name__ == "__main__":
    main()
