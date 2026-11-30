"""LLM Event Intelligence (local Qwen3-8B via own Ollama on 11437). The LLM structures evidence; it never outputs
returns, probabilities, coefficients or contract quantities. Python validates every field and evidence ID.

python -m event_to_alpha.events.llm run pilot30      # extract + validate + cache
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import time
from datetime import datetime, timezone

import requests

from event_to_alpha import config as C

SHOCKS = ["INFLATION", "GROWTH", "MONETARY_POLICY", "OTHER"]
DIRS = ["UP", "DOWN", "MIXED", "NONE"]
LEVELS = ["LOW", "MEDIUM", "HIGH"]
MECH = ["RATE_EXPECTATIONS", "INFLATION_PRESSURE", "GROWTH_OUTLOOK", "RISK_AVERSION", "DOLLAR_LIQUIDITY"]
CACHE = C.DATA / "llm" / "cache"

SCHEMA = {
    "type": "object",
    "properties": {
        "observed_facts": {"type": "array", "maxItems": 6, "items": {"type": "object", "properties": {
            "fact": {"type": "string"}, "evidence_ids": {"type": "array", "maxItems": 4, "items": {"type": "string"}}},
            "required": ["fact", "evidence_ids"]}},
        "shocks": {"type": "array", "maxItems": 4, "items": {"type": "object", "properties": {
            "shock_type": {"type": "string", "enum": SHOCKS},
            "direction": {"type": "string", "enum": DIRS},
            "intensity": {"type": "string", "enum": LEVELS},
            "mechanism": {"type": "string", "enum": MECH},
            "evidence_ids": {"type": "array", "maxItems": 5, "items": {"type": "string"}}},
            "required": ["shock_type", "direction", "intensity", "mechanism", "evidence_ids"]}},
        "primary_shock": {"type": "string", "enum": SHOCKS + ["UNKNOWN"]},
        "risk_sentiment": {"type": "string", "enum": ["RISK_OFF", "RISK_ON", "NEUTRAL"]},
        "contradicting_evidence": {"type": "array", "maxItems": 3, "items": {"type": "object", "properties": {
            "note": {"type": "string"}, "evidence_ids": {"type": "array", "maxItems": 4, "items": {"type": "string"}}},
            "required": ["note", "evidence_ids"]}},
        "alternative_explanations": {"type": "array", "maxItems": 3, "items": {"type": "string"}},
        "invalidation_conditions": {"type": "array", "maxItems": 3, "items": {"type": "string"}},
        "missing_information": {"type": "array", "maxItems": 3, "items": {"type": "string"}},
        "uncertainty": {"type": "string", "enum": LEVELS},
        "analysis_status": {"type": "string", "enum": ["OK", "INSUFFICIENT_EVIDENCE"]},
    },
    "required": ["observed_facts", "shocks", "primary_shock", "risk_sentiment", "contradicting_evidence",
                 "alternative_explanations", "invalidation_conditions", "missing_information", "uncertainty", "analysis_status"],
}

SYSTEM = """You are a macro research analyst. You receive evidence items about the US financial day that just ended:
H# = news headlines seen on US financial front pages (headline text only), M# = measured US market moves,
O# = official US data releases (first prints; no consensus is available, so do not call anything a 'surprise').
Task: structure the evidence into economic shocks. Rules:
- Use ONLY the evidence given. Every fact and every shock must cite evidence IDs that exist in the input.
- shock_type: INFLATION (price pressure news/data), GROWTH (jobs, activity, earnings-driven economy news),
  MONETARY_POLICY (Fed decisions, Fed speakers, rate-path expectations), OTHER (geopolitics, fiscal, oil supply, banking stress...).
- direction: INFLATION UP = more inflation pressure; GROWTH UP = stronger economy; MONETARY_POLICY UP = more hawkish
  (higher expected policy rate); OTHER: UP = market-supportive, DOWN = market-negative. MIXED when evidence conflicts. NONE if unclear.
- Several shocks can coexist. Keep conflicting evidence in contradicting_evidence; do not resolve it artificially.
- Causes are hypotheses, not proven causality. Do not output returns, probabilities, coefficients, trade sizes or price targets.
- Copy numbers exactly as written in the evidence. Keep each text field under 25 words.
- If fewer than two items relate to the US economy or Fed, set analysis_status INSUFFICIENT_EVIDENCE and primary_shock UNKNOWN."""

FEWSHOT_USER = """DEMONSTRATION (synthetic example, not real data)
[H1] Consumer prices rise more than expected as energy costs climb
[H2] Treasury yields jump as traders bet Fed will hold rates higher
[H3] Retailer shares slide after weak holiday outlook
[M1] S&P 500 moved -0.90% over the latest US session(s).
[M2] US 2-year Treasury yield changed +12 bp to 4.80%.
[O1] CPI for 2099-01-01 released 2099-02-12 08:30 ET: first print +0.50 % m/m vs previous +0.20 (change +0.30; no consensus available)."""

FEWSHOT_ASSISTANT = {
    "observed_facts": [{"fact": "CPI first print +0.50% m/m vs previous +0.20%", "evidence_ids": ["O1", "H1"]},
                       {"fact": "2-year yield rose 12 bp", "evidence_ids": ["M2", "H2"]},
                       {"fact": "S&P 500 fell 0.90%", "evidence_ids": ["M1"]}],
    "shocks": [{"shock_type": "INFLATION", "direction": "UP", "intensity": "HIGH", "mechanism": "INFLATION_PRESSURE", "evidence_ids": ["O1", "H1"]},
               {"shock_type": "MONETARY_POLICY", "direction": "UP", "intensity": "MEDIUM", "mechanism": "RATE_EXPECTATIONS", "evidence_ids": ["H2", "M2"]},
               {"shock_type": "GROWTH", "direction": "DOWN", "intensity": "LOW", "mechanism": "GROWTH_OUTLOOK", "evidence_ids": ["H3"]}],
    "primary_shock": "INFLATION", "risk_sentiment": "RISK_OFF",
    "contradicting_evidence": [{"note": "Equity weakness may reflect one retailer outlook, not inflation", "evidence_ids": ["H3"]}],
    "alternative_explanations": ["Energy-driven price jump may be transitory"],
    "invalidation_conditions": ["Core inflation details show broad easing"],
    "missing_information": ["Market consensus for CPI", "Core CPI breakdown"],
    "uncertainty": "MEDIUM", "analysis_status": "OK"}


def evidence_block(ev: list[dict]) -> str:
    return "\n".join(f"[{e['evidence_id']}] {e['text']}" for e in ev)


def _call(messages: list[dict]) -> tuple[str, dict]:
    body = {"model": C.OLLAMA_MODEL, "messages": messages, "stream": False, "format": SCHEMA, "think": False,
            "options": {"temperature": 0, "seed": 7, "num_ctx": 8192, "num_predict": 1400}}
    t = time.time()
    r = requests.post(C.OLLAMA_URL + "/api/chat", json=body, timeout=600)
    r.raise_for_status()
    j = r.json()
    return j["message"]["content"], {"secs": round(time.time() - t, 1), "prompt_tokens": j.get("prompt_eval_count"),
                                     "output_tokens": j.get("eval_count")}


NUM = re.compile(r"[-+]?\d[\d,]*\.?\d*")


def validate(out: dict, ids: set[str], ev_text: dict[str, str]) -> dict:
    """Returns validation report; out is modified in place to drop invalid evidence IDs (recorded)."""
    issues, n_ids, n_bad = [], 0, 0
    def chk(lst, where):
        nonlocal n_ids, n_bad
        good = []
        for i in lst:
            n_ids += 1
            if i in ids:
                good.append(i)
            else:
                n_bad += 1
                issues.append(f"NONEXISTENT_EVIDENCE {i} in {where}")
        return good
    for k in SCHEMA["required"]:
        if k not in out:
            issues.append(f"MISSING_FIELD {k}")
    n_num, n_num_ok = 0, 0
    for f in out.get("observed_facts", []):
        f["evidence_ids"] = chk(f.get("evidence_ids", []), "observed_facts")
        cited = " ".join(ev_text.get(i, "") for i in f["evidence_ids"]).replace(",", "")
        for m in NUM.findall(f.get("fact", "")):
            core = m.replace(",", "").lstrip("+-").rstrip(".")
            if not core or core in ("0",):
                continue
            n_num += 1
            if core in cited:
                n_num_ok += 1
            else:
                issues.append(f"UNGROUNDED_NUMBER {m} in fact")
    for s in out.get("shocks", []):
        s["evidence_ids"] = chk(s.get("evidence_ids", []), "shocks")
        if s.get("shock_type") not in SHOCKS or s.get("direction") not in DIRS:
            issues.append("BAD_ENUM shock")
        if not s["evidence_ids"]:
            issues.append(f"SHOCK_WITHOUT_EVIDENCE {s.get('shock_type')}")
    for c in out.get("contradicting_evidence", []):
        c["evidence_ids"] = chk(c.get("evidence_ids", []), "contradicting_evidence")
    blob = json.dumps(out)
    forbidden = re.search(r"\b(probability|expected return|sharpe|coefficient|contracts? to (buy|sell))\b", blob, re.I)
    if forbidden:
        issues.append(f"FORBIDDEN_CONTENT {forbidden.group(0)}")
    return {"schema_ok": not any(i.startswith(("MISSING_FIELD", "BAD_ENUM")) for i in issues), "n_evidence_refs": n_ids,
            "n_invalid_refs": n_bad, "n_numbers": n_num, "n_numbers_grounded": n_num_ok, "issues": issues}


def extract(kr_date: str, evidence: list[dict]) -> dict:
    ids = {e["evidence_id"] for e in evidence}
    ev_text = {e["evidence_id"]: e["text"] for e in evidence}
    user = f"Korean trading day {kr_date}. Evidence available before 08:30 KST:\n{evidence_block(evidence)}"
    key = hashlib.sha256((C.LLM_PROMPT_VERSION + C.OLLAMA_MODEL + SYSTEM + user).encode()).hexdigest()[:24]
    cp = CACHE / f"{kr_date}_{key}.json"
    if cp.exists():
        return json.loads(cp.read_text(encoding="utf-8"))
    msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": FEWSHOT_USER},
            {"role": "assistant", "content": json.dumps(FEWSHOT_ASSISTANT)}, {"role": "user", "content": user}]
    attempts = []
    out, rep = None, None
    for attempt in range(2):  # at most one repair
        raw, meta = _call(msgs)
        try:
            out = json.loads(raw)
            rep = validate(out, ids, ev_text)
        except json.JSONDecodeError as e:
            out, rep = None, {"schema_ok": False, "issues": [f"JSON_ERROR {e}"]}
        attempts.append({"meta": meta, "schema_ok": rep["schema_ok"], "issues": rep["issues"][:10]})
        if rep["schema_ok"] and rep.get("n_invalid_refs", 0) == 0:
            break
        msgs = msgs + [{"role": "assistant", "content": raw},
                       {"role": "user", "content": "Fix these problems and return the full JSON again: " + "; ".join(rep["issues"][:8])
                        + ". Valid evidence IDs: " + ", ".join(sorted(ids))}]
    rec = {"kr_date": kr_date, "model": C.OLLAMA_MODEL, "prompt_version": C.LLM_PROMPT_VERSION, "cache_key": key,
           "created_at": datetime.now(timezone.utc).isoformat(), "output": out, "validation": rep, "attempts": attempts,
           "n_evidence": len(evidence)}
    cp.parent.mkdir(parents=True, exist_ok=True)
    cp.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    return rec


W = {"LOW": 0.5, "MEDIUM": 1.0, "HIGH": 1.5}
D = {"UP": 1, "DOWN": -1, "MIXED": 0, "NONE": 0}


def features(out: dict | None) -> dict:
    """Numeric B3 features from a validated record (0 when absent/insufficient)."""
    f = {"llm_infl_dir": 0.0, "llm_growth_dir": 0.0, "llm_policy_dir": 0.0, "llm_other_dir": 0.0, "llm_risk_off": 0.0,
         "llm_conflict": 0.0, "llm_uncertainty": 1.0, "llm_ok": 0.0}
    if not out or out.get("analysis_status") != "OK":
        return f
    f["llm_ok"] = 1.0
    key = {"INFLATION": "llm_infl_dir", "GROWTH": "llm_growth_dir", "MONETARY_POLICY": "llm_policy_dir", "OTHER": "llm_other_dir"}
    for s in out.get("shocks", []):
        if s.get("evidence_ids") and s.get("shock_type") in key:
            f[key[s["shock_type"]]] += D.get(s.get("direction"), 0) * W.get(s.get("intensity"), 1.0)
            if s.get("direction") == "MIXED":
                f["llm_conflict"] = 1.0
    f["llm_risk_off"] = {"RISK_OFF": 1.0, "RISK_ON": -1.0}.get(out.get("risk_sentiment"), 0.0)
    if out.get("contradicting_evidence"):
        f["llm_conflict"] = 1.0
    f["llm_uncertainty"] = {"LOW": 0.0, "MEDIUM": 1.0, "HIGH": 2.0}.get(out.get("uncertainty"), 1.0)
    return f
