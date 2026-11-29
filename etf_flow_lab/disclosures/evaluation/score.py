"""Score extractions against source-verified reference labels.

Outcome per (method, ETF, field): CORRECT | WRONG | OMITTED (ref non-null, pred null) | UNSUPPORTED (ref null, pred
non-null = generation without document support). Evidence: page match and whether the quote is found verbatim
(whitespace-insensitive) on the cited page.
"""
from __future__ import annotations

import re

from etf_flow_lab.disclosures.parsers.rule_parser import load_pages

NUMERIC = {"target_leverage", "creation_unit", "roll_start_offset", "roll_end_offset", "roll_weights"}
DATE_COND = {"effective_date", "roll_start_offset", "roll_end_offset", "roll_weights", "roll_target_contract",
             "reset_timing"}
CRITICAL = {"target_leverage", "underlying_id", "benchmark_type", "roll_target_contract", "roll_start_offset",
            "roll_end_offset", "roll_weights"}


def norm(field, v):
    if v is None:
        return None
    if field == "benchmark_index":
        s = re.sub(r"\s+", "", str(v)).strip("‘’'\"“”")
        return re.sub(r"\([^)]*\)$", "", s)
    if field == "roll_weights":
        return tuple(round(float(x), 4) for x in v) if v else None
    if field in ("target_leverage", "creation_unit", "roll_start_offset", "roll_end_offset"):
        try:
            return int(v)
        except (TypeError, ValueError):
            return v
    return str(v).strip()


def quote_on_page(doc_id: str, page: int | None, quote: str | None) -> bool | None:
    if not quote or not page:
        return None
    pages = {p["page"]: p["text"] for p in load_pages(doc_id)}
    q = re.sub(r"\s+", "", quote)
    if len(q) < 4:
        return None
    return q[:60] in re.sub(r"\s+", "", pages.get(page, ""))


def score_case(field, ref_value, ref_page, pred: dict | None, doc_id: str) -> dict:
    pv = None if pred is None else pred.get("value")
    r, p = norm(field, ref_value), norm(field, pv)
    if r is None and p is None:
        outcome = "CORRECT"
    elif r is None:
        outcome = "UNSUPPORTED"
    elif p is None:
        outcome = "OMITTED"
    else:
        outcome = "CORRECT" if r == p else "WRONG"
    page = None if pred is None else pred.get("page")
    rec = {"field": field, "ref": ref_value, "pred": pv, "outcome": outcome,
           "page_ok": (page == ref_page) if (ref_page and outcome == "CORRECT" and pv is not None) else None,
           "quote_grounded": quote_on_page(doc_id, page, (pred or {}).get("quote") or (pred or {}).get("span")),
           "critical_error": field in CRITICAL and outcome in ("WRONG", "UNSUPPORTED")}
    return rec


def summarize(rows: list[dict]) -> dict:
    n = len(rows)
    if not n:
        return {}

    def rate(pred):
        sel = [r for r in rows if pred(r)]
        return sel

    corr = sum(r["outcome"] == "CORRECT" for r in rows)
    numeric = [r for r in rows if r["field"] in NUMERIC]
    datec = [r for r in rows if r["field"] in DATE_COND]
    ref_nonnull = [r for r in rows if r["ref"] is not None]
    ref_null = [r for r in rows if r["ref"] is None]
    pages = [r for r in rows if r["page_ok"] is not None]
    quotes = [r for r in rows if r["quote_grounded"] is not None]
    return {
        "cases": n, "field_accuracy": round(corr / n, 4),
        "numeric_accuracy": round(sum(r["outcome"] == "CORRECT" for r in numeric) / len(numeric), 4) if numeric else None,
        "date_condition_accuracy": round(sum(r["outcome"] == "CORRECT" for r in datec) / len(datec), 4) if datec else None,
        "evidence_page_accuracy": round(sum(r["page_ok"] for r in pages) / len(pages), 4) if pages else None,
        "quote_grounding_rate": round(sum(r["quote_grounded"] for r in quotes) / len(quotes), 4) if quotes else None,
        "omission_rate": round(sum(r["outcome"] == "OMITTED" for r in ref_nonnull) / len(ref_nonnull), 4) if ref_nonnull else None,
        "unsupported_generation_rate": round(sum(r["outcome"] == "UNSUPPORTED" for r in ref_null) / len(ref_null), 4) if ref_null else None,
        "critical_rule_errors": sum(r["critical_error"] for r in rows),
    }
