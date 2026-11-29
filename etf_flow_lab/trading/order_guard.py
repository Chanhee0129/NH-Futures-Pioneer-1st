"""Server-side order guard. Every order request is refused in this project.

* REAL orders: never (no REAL host or order path exists anywhere in etf_flow_lab).
* DEMO orders: blocked until (a) a strategy passes Gate 4 AND (b) the user writes a separate, explicit approval.
  Neither holds (Gate 4 failed for every arm on 2026-11-29), so `check()` always returns BLOCKED.
* The guard does not import any NH client and has no code path that could send an order; the website's order
  endpoint calls it and returns HTTP 403 regardless of the request body. Disabling a UI button is not the protection.
Every refused attempt is appended to artifacts/trading/blocked_orders.jsonl.
"""
from __future__ import annotations

import json

from etf_flow_lab.settings import ARTIFACTS, now_kst_iso, read_json

LOG = ARTIFACTS / "trading" / "blocked_orders.jsonl"
H1 = ARTIFACTS / "research" / "h1_results.json"
APPROVAL_FILE = ARTIFACTS / "trading" / "USER_DEMO_APPROVAL.json"   # does not exist; would need to be written by the user


def gate4_passed() -> bool:
    r = read_json(H1, {}) or {}
    return any(v.get("passed") for v in (r.get("gate4") or {}).values())


def check(request: dict | None = None) -> dict:
    reasons = ["REAL orders are never allowed in this project"]
    if not gate4_passed():
        reasons.append("no strategy passed Gate 4 (NO-GO)")
    if not APPROVAL_FILE.exists():
        reasons.append("no separate user approval for NH DEMO orders")
    reasons.append("ETF Flow Lab has no order path; DEMO orders stay blocked by project policy")
    decision = {"decision": "BLOCKED", "reasons": reasons, "at": now_kst_iso()}
    LOG.parent.mkdir(parents=True, exist_ok=True)
    safe_req = {k: request.get(k) for k in ("symbol", "side", "qty", "env") if isinstance(request, dict) and k in request}
    with open(LOG, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({**decision, "request": safe_req}, ensure_ascii=False) + "\n")
    return decision
