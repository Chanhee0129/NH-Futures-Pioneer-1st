"""Operator approval for DEMO trading of one frozen strategy (state OOS_PASSED -> DEMO_APPROVED).

The operator writes futures_alpha_graph/configs/demo_approval.json by hand:
{
  "strategy_id": "STR-...", "spec_sha256": "<from artifacts/backtest/strategies.json>",
  "approved_by": "<name>", "approved_at": "2026-12-01T14:30:00+09:00", "expires_at": "2026-12-01T18:30:00+09:00",
  "symbols": ["MGCG27"], "max_contracts_per_leg": 1, "note": "one-day DEMO run"
}
Nothing in this repository creates that file automatically.
"""
from __future__ import annotations

from datetime import datetime

from futures_alpha_graph.settings import ARTIFACTS, CONFIGS, read_json

APPROVAL_FILE = CONFIGS / "demo_approval.json"


def load(now: datetime) -> dict:
    a = read_json(APPROVAL_FILE)
    if not a:
        return {"valid": False, "reason": "no approval file (configs/demo_approval.json)"}
    strategies = {s["strategy_id"]: s for s in read_json(ARTIFACTS / "backtest" / "strategies.json", [])}
    s = strategies.get(a.get("strategy_id"))
    if s is None:
        return {"valid": False, "reason": "approved strategy id not found among frozen strategies"}
    if s.get("spec_sha256") != a.get("spec_sha256"):
        return {"valid": False, "reason": "spec hash mismatch: strategy changed after approval"}
    if s.get("state") != "OOS_PASSED":
        return {"valid": False, "reason": f"strategy state is {s.get('state')}, DEMO requires OOS_PASSED"}
    try:
        start, end = datetime.fromisoformat(a["approved_at"]), datetime.fromisoformat(a["expires_at"])
    except (KeyError, ValueError):
        return {"valid": False, "reason": "approval timestamps invalid"}
    if not (start <= now <= end):
        return {"valid": False, "reason": "approval not active at this time"}
    if not a.get("approved_by") or not a.get("symbols"):
        return {"valid": False, "reason": "approval must name the operator and the contract symbols"}
    return {"valid": True, **a, "strategy": s}
