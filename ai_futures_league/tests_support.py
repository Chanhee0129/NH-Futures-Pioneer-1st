"""Deterministic scripted 'model' for Offline Test mode and unit tests. Never used for research results."""
from __future__ import annotations

import json
import re


def _payload(user: str) -> dict | None:
    i = user.find('{"you"')
    if i < 0:
        return None
    j = user.rfind("}")
    try:
        return json.loads(user[i:j + 1])
    except json.JSONDecodeError:
        return None


def scripted_policy(system: str, user: str, seed: int) -> str:
    if "[이전 메모리" in user:                         # memory update request
        decs = re.findall(r'"decision_id":"(DEC-[^"]+)"', user)
        ref = decs[0] if decs else "none"
        return (f"# Memory\n\n## 관찰된 사실\n- [MEM-001] 첫 판단 기록 {ref} 이 있었다.\n\n"
                f"## 검증되지 않은 가설\n- [MEM-002] 가설: 변동성이 큰 상품은 손절이 넓어야 할 수 있다 (seed {seed % 97}).\n")
    p = _payload(user)
    if not p:
        return "not json"
    you, acct, market = p["you"], p["your_account"], p["market"]
    base = {"agent_id": you["agent_id"], "generation": you["generation"], "decision_timestamp": you["decision_timestamp"],
            "action": "NO_TRADE", "product": None, "contract": None, "quantity": 0, "entry_type": None,
            "entry_price": None, "stop_loss": None, "take_profit": None, "confidence": 0.3,
            "reason_summary": "scripted offline decision", "evidence_ids": [market["snapshot_id"]],
            "used_memory_ids": [], "reservation_request": None, "message_to_league": None}
    if acct["open_position"]:
        if seed % 3 == 0:
            base.update(action="CLOSE", product=acct["open_position"]["product"])
        else:
            base.update(action="HOLD")
        return json.dumps(base)
    roots = sorted(r for r, v in market["products"].items() if not v.get("NOT_TRADABLE"))
    if not roots or seed % 4 == 0:
        base["message_to_league"] = f"{you['agent_id']} waits this round."
        return json.dumps(base)
    root = roots[seed % len(roots)]
    v = market["products"][root]
    tick = v["tick"]
    side = "LONG" if seed % 2 else "SHORT"
    last = v["last"]
    dist = max(4, min(20, int(round((v.get("max_stop_dist") or 20 * tick) / tick)) // 2))
    stop = last - dist * tick if side == "LONG" else last + dist * tick
    tp = last + 2 * dist * tick if side == "LONG" else last - 2 * dist * tick
    base.update(action=side, product=root, contract=v["contract"], quantity=1, entry_type="MARKET",
                stop_loss=round(stop, 6), take_profit=round(tp, 6), confidence=0.55,
                message_to_league=f"{you['agent_id']} looks at {root}.")
    return json.dumps(base)
