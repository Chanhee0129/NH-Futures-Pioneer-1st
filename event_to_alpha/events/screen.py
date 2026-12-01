"""Arm C: LLM screen of B's candidates along the Cross-Market Graph (local Qwen3-8B, cached, validated).

Input per (day, asset, B direction): the day's evidence (H/M/O, available before 08:30 KST) and the enumerated graph paths
Event -> Mechanism -> US variable -> asset (each with its hypothesised sign for an UP shock).
The LLM returns verdict, shock_type, shock_direction, path_id, evidence_ids, counter_explanation. Python then computes the
implied asset direction = sign(shock_direction) x path_sign; SUPPORTED requires: LLM verdict SUPPORTED, valid path id,
>= 1 valid evidence id, and implied direction == B's direction. The LLM never sets sizes, returns or confidence.
"""
from __future__ import annotations

import hashlib
import json
import time

import requests

from event_to_alpha import config as C
from event_to_alpha.graph import cross_market as G

PROMPT_VERSION = "c-screen-2.0"
CACHE = C.DATA / "llm" / "screen_cache"
SCHEMA = {"type": "object", "properties": {
    "verdict": {"type": "string", "enum": ["SUPPORTED", "OPPOSED", "UNCLEAR"]},
    "shock_type": {"type": "string", "enum": ["INFLATION", "GROWTH", "MONETARY_POLICY", "OTHER", "NONE"]},
    "shock_direction": {"type": "string", "enum": ["UP", "DOWN", "NONE"]},
    "path_id": {"type": "string"},
    "evidence_ids": {"type": "array", "maxItems": 5, "items": {"type": "string"}},
    "reasoning": {"type": "string"},
    "counter_explanation": {"type": "string"}},
    "required": ["verdict", "shock_type", "shock_direction", "path_id", "evidence_ids", "reasoning", "counter_explanation"]}
SYSTEM = """You review ONE proposed trade in a Korean futures contract against US news that was public before 08:30 KST.
Decide whether the evidence supports an economic transmission path from a US shock to this contract.
- shock_type/shock_direction: INFLATION UP = more inflation pressure; GROWTH UP = stronger US economy; MONETARY_POLICY UP = more
  hawkish; OTHER UP = market-supportive. Pick the shock the evidence actually shows; NONE if none.
- path_id: one of the listed path ids whose first node matches that shock type, or "NONE".
- evidence_ids: ids from the evidence list that show the shock (headlines H#, market facts M#, official releases O#).
- verdict: SUPPORTED if the evidence clearly shows that shock today; OPPOSED if the evidence points the other way; UNCLEAR otherwise.
- counter_explanation: the best alternative explanation or reason the trade could fail (under 25 words).
Do not compute the trade direction yourself; do not output returns, probabilities or sizes. Keep reasoning under 30 words."""


def asset_paths(asset: str) -> list[dict]:
    out = []
    for st, node in G.SHOCK_NODE.items():
        for p in G.paths_from(node):
            if p[-1]["target_node"] == asset:
                out.append({"shock_type": st, "nodes": [p[0]["source_node"]] + [e["target_node"] for e in p], "sign": G.path_sign(p)})
    for i, p in enumerate(out):
        p["path_id"] = f"P{i + 1}"
    return out


def _call(messages):
    body = {"model": C.OLLAMA_MODEL, "messages": messages, "stream": False, "format": SCHEMA, "think": False,
            "options": {"temperature": 0, "seed": 7, "num_ctx": 8192, "num_predict": 500}}
    r = requests.post(C.OLLAMA_URL + "/api/chat", json=body, timeout=300)
    r.raise_for_status()
    return r.json()["message"]["content"]


def screen(kr_date: str, evidence: list[dict], asset: str, b_direction: str) -> dict:
    paths = asset_paths(asset)
    ev_ids = {e["evidence_id"] for e in evidence}
    user = (f"Korean trading day {kr_date}. Proposed trade: {b_direction} 1 contract of {C.UNIVERSE[asset]['label']} ({asset}).\n"
            "Graph paths ending at this contract (sign = price direction for an UP shock):\n"
            + "\n".join(f"[{p['path_id']}] {' -> '.join(p['nodes'])} (sign {'+' if p['sign'] > 0 else '-'})" for p in paths)
            + "\nEvidence:\n" + "\n".join(f"[{e['evidence_id']}] {e['text']}" for e in evidence))
    key = hashlib.sha256((PROMPT_VERSION + C.OLLAMA_MODEL + SYSTEM + user).encode()).hexdigest()[:24]
    cp = CACHE / f"{kr_date}_{asset}_{b_direction}_{key}.json"
    if cp.exists():
        return json.loads(cp.read_text(encoding="utf-8"))
    t0 = time.time()
    try:
        raw = _call([{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}])
        out = json.loads(raw)
        err = None
    except Exception as e:  # noqa: BLE001
        out, err = {}, f"{type(e).__name__}: {e}"[:160]
    pmap = {p["path_id"]: p for p in paths}
    p = pmap.get(out.get("path_id"))
    valid_ev = [i for i in out.get("evidence_ids", []) if i in ev_ids]
    shock_sign = {"UP": 1, "DOWN": -1}.get(out.get("shock_direction"), 0)
    implied = None
    if p and shock_sign and p["shock_type"] == out.get("shock_type"):
        implied = "LONG" if shock_sign * p["sign"] > 0 else "SHORT"
    supported = out.get("verdict") == "SUPPORTED" and implied == b_direction and bool(valid_ev)
    rec = {"kr_date": kr_date, "asset": asset, "b_direction": b_direction, "llm": out, "error": err, "valid_evidence_ids": valid_ev,
           "invalid_evidence_ids": [i for i in out.get("evidence_ids", []) if i not in ev_ids], "path": p, "implied_direction": implied,
           "supported": supported, "secs": round(time.time() - t0, 1), "prompt_version": PROMPT_VERSION, "model": C.OLLAMA_MODEL}
    CACHE.mkdir(parents=True, exist_ok=True)
    cp.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    return rec
