"""D0 — deterministic rule-based extractor for ETF operating rules (v1.1).

v1.1 (2026-11-29, after reviewing DEV split only): output vocabulary aligned with the label schema
(FUTURES_MAIN, roll_start_offset/roll_end_offset, effective_date = 효력발생일 preferred). v1.0 scores are kept in
artifacts/disclosures/extraction_eval_summary_D0_v1.0.json.

Works on per-page text (PyMuPDF). Every extracted value carries evidence: doc_id, page, a short source span and the
pattern id. Nothing is inferred beyond the matched text; a field that no pattern matches is None.
Document text is untrusted input: it is only matched with regexes, never executed or used as instructions.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

from etf_flow_lab.settings import RAW

TEXT_DIR = RAW / "docs_text"

FIELDS = ("target_leverage", "underlying_id", "benchmark_index", "benchmark_type", "futures_usage_type",
          "reset_timing", "roll_window", "roll_start_offset", "roll_end_offset", "roll_weights",
          "roll_target_contract", "fund_roll_rule", "halt_exception", "creation_unit", "effective_date")


def _norm(t: str) -> str:
    return re.sub(r"\s+", " ", t.replace("　", " "))


def _squash(t: str) -> str:
    """Remove all whitespace (some PDFs, e.g. ACE, have no spaces between Korean words)."""
    return re.sub(r"\s+", "", t)


@dataclass
class Hit:
    value: object
    page: int
    span: str
    pattern: str


def load_pages(doc_id: str) -> list[dict]:
    d = json.loads((TEXT_DIR / f"{doc_id}.json").read_text(encoding="utf-8"))
    return d["pages"]


def _first(pages, regex, *, squash=True, flags=0, window=90):
    rx = re.compile(regex, flags)
    for p in pages:
        t = _squash(p["text"]) if squash else _norm(p["text"])
        m = rx.search(t)
        if m:
            s = max(0, m.start() - window // 3)
            return m, p["page"], t[s:m.end() + window // 3]
    return None, None, None


def extract(doc_id: str) -> dict:
    pages = load_pages(doc_id)
    out: dict[str, dict | None] = {f: None for f in FIELDS}

    def put(field, value, page, span, pid):
        out[field] = {"value": value, "page": page, "span": span[:240], "pattern": pid}

    m, pg, sp = _first(pages, r"일간변동률의(양|음)\(?[陽陰+\-]?\)?의?(\d)배")
    if m:
        put("target_leverage", (1 if m.group(1) == "양" else -1) * int(m.group(2)), pg, sp, "lev_ko")

    m, pg, sp = _first(pages, r"[‘'“\"]?(KRX(?:삼성전자|SK하이닉스)[가-힣A-Za-z0-9()]*?지수(?:\([^)]{1,6}\))?)[’'”\"]?(?:를|을)기초지수")
    if m:
        idx = m.group(1)
        put("benchmark_index", idx, pg, sp, "bench_ko")
        put("benchmark_type", "FUTURES" if "선물" in idx else "SPOT", pg, sp, "bench_type_from_name")
        put("underlying_id", "005930" if "삼성전자" in idx else "000660", pg, sp, "underlying_from_bench")

    # futures usage: explicit statements of what the fund mainly invests in
    m, pg, sp = _first(pages, r"(단일종목현물\(주식\)|현물\(주식\)).{0,40}선물")
    if m:
        put("futures_usage_type", "STOCK_AND_FUTURES", pg, sp, "usage_stock_and_futures")
    else:
        m, pg, sp = _first(pages, r"(주식관련파생상품등에주로투자|장내파생상품을주된투자대상|선물의매도등장내파생상품)")
        if m:
            put("futures_usage_type", "FUTURES_MAIN", pg, sp, "usage_mainly_derivatives")

    m, pg, sp = _first(pages, r"시장마감시점에포트폴리오를?재조정")
    if m:
        put("reset_timing", "MARKET_CLOSE", pg, sp, "reset_close")

    m, pg, sp = _first(pages, r"D-3D-2D-1D그외기간0\.750\.500\.250")
    if m:
        put("roll_window", "LTD-3..LTD (4 trading days)", pg, sp, "roll_table")
        put("roll_weights", [0.25, 0.25, 0.25, 0.25], pg, sp, "roll_table")
        put("roll_start_offset", -3, pg, sp, "roll_table")
        put("roll_end_offset", 0, pg, sp, "roll_table")
    else:
        m, pg, sp = _first(pages, r"최종거래일직전(\d)거래일부터최종거래일까지")
        if m:
            put("roll_window", f"LTD-{m.group(1)}..LTD", pg, sp, "roll_text")
            put("roll_start_offset", -int(m.group(1)), pg, sp, "roll_text")
            put("roll_end_offset", 0, pg, sp, "roll_text")
        else:
            m, pg, sp = _first(pages, r"롤오버는만기(\d)영업일전부터")
            if m:
                put("roll_start_offset", -int(m.group(1)), pg, sp, "fund_roll_start")

    m, pg, sp = _first(pages, r"(차근월물|차월물|차기물|차기\(次期\)선물)")
    if m:
        put("roll_target_contract", "NEXT_MONTH", pg, sp, "roll_target")

    m, pg, sp = _first(pages, r"(주식선물만기도래시근월물.{0,120}|선물의만기시선물을차.{0,80})")
    if m:
        put("fund_roll_rule", m.group(1)[:160], pg, sp, "fund_roll_text")

    m, pg, sp = _first(pages, r"거래정지의?경우.{0,200}교체비중.{0,30}0")
    if m:
        put("halt_exception", "ROLL_WEIGHT_FROZEN_ON_HALT", pg, sp, "halt_roll")

    m, pg, sp = _first(pages, r"(?:설정단위|1CU|CU\)?)[^0-9]{0,15}([\d,]{3,7})좌")
    if m:
        put("creation_unit", int(m.group(1).replace(",", "")), pg, sp, "cu")

    m, pg, sp = _first(pages, r"효력발생일[:：]?(20\d{2})[.년](\d{1,2})[.월](\d{1,2})")
    if m:
        put("effective_date", f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}", pg, sp, "eff_date")
    return out
