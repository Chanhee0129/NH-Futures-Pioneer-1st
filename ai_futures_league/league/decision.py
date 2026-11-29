"""Structured decision schema, parsing and deterministic risk validation.

The LLM only proposes. This module (not the LLM, not the memory) decides whether a proposal may execute.
Risk rules come from configs/league.json and cannot be changed by any agent output.
"""
from __future__ import annotations

import json
import math
import re
from datetime import datetime

from ..market_data.specs import Spec
from .accounts import VirtualAccount

ACTIONS = ("LONG", "SHORT", "HOLD", "CLOSE", "NO_TRADE")
FIELDS = ("agent_id", "generation", "decision_timestamp", "action", "product", "contract", "quantity", "entry_type",
          "entry_price", "stop_loss", "take_profit", "confidence", "reason_summary", "evidence_ids",
          "used_memory_ids", "reservation_request", "message_to_league")

_NUM = {"type": ["number", "null"]}
_STR = {"type": ["string", "null"]}
DECISION_SCHEMA = {
    "type": "object",
    "properties": {
        "agent_id": _STR, "generation": {"type": ["integer", "null"]}, "decision_timestamp": _STR,
        "action": {"type": "string", "enum": list(ACTIONS)},
        "product": _STR, "contract": _STR, "quantity": {"type": "integer"},
        "entry_type": {"type": ["string", "null"], "enum": ["MARKET", "LIMIT", None]},
        "entry_price": _NUM, "stop_loss": _NUM, "take_profit": _NUM, "confidence": _NUM,
        "reason_summary": {"type": "string"},
        "evidence_ids": {"type": "array", "items": {"type": "string"}},
        "used_memory_ids": {"type": "array", "items": {"type": "string"}},
        "reservation_request": _STR, "message_to_league": _STR,
    },
    "required": list(FIELDS),
}


class DecisionFormatError(ValueError):
    pass


def parse(text: str) -> dict:
    """Parse model text into a decision dict. Raises DecisionFormatError on any structural problem."""
    t = (text or "").strip()
    t = re.sub(r"^<think>.*?</think>", "", t, flags=re.S).strip()
    if t.startswith("```"):
        t = re.sub(r"^```(?:json)?|```$", "", t, flags=re.M).strip()
    try:
        d = json.loads(t)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", t, flags=re.S)
        if not m:
            raise DecisionFormatError("NOT_JSON")
        try:
            d = json.loads(m.group(0))
        except json.JSONDecodeError:
            raise DecisionFormatError("NOT_JSON") from None
    if not isinstance(d, dict):
        raise DecisionFormatError("NOT_OBJECT")
    missing = [f for f in ("action",) if f not in d]
    if missing:
        raise DecisionFormatError("MISSING_ACTION")
    out = {f: d.get(f) for f in FIELDS}
    a = str(out["action"] or "").strip().upper()
    if a not in ACTIONS:
        raise DecisionFormatError("INVALID_ACTION")
    out["action"] = a
    for f in ("evidence_ids", "used_memory_ids"):
        v = out[f]
        out[f] = [str(x)[:60] for x in v][:20] if isinstance(v, list) else []
    for f in ("entry_price", "stop_loss", "take_profit", "confidence"):
        v = out[f]
        if v is not None:
            try:
                v = float(v)
                out[f] = v if math.isfinite(v) else None
            except (TypeError, ValueError):
                raise DecisionFormatError(f"BAD_NUMBER_{f.upper()}") from None
    q = out["quantity"]
    if q is None:
        out["quantity"] = 0
    elif isinstance(q, bool) or (isinstance(q, float) and not q.is_integer()):
        raise DecisionFormatError("BAD_QUANTITY")
    else:
        try:
            out["quantity"] = int(q)
        except (TypeError, ValueError):
            raise DecisionFormatError("BAD_QUANTITY") from None
    for f in ("product", "contract", "entry_type", "reservation_request"):
        v = out[f]
        out[f] = str(v).strip().upper() if v not in (None, "", "null", "NULL") else None
    out["reason_summary"] = str(out.get("reason_summary") or "")[:600]
    msg = out.get("message_to_league")
    out["message_to_league"] = str(msg)[:400] if msg not in (None, "", "null") else None
    return out


def no_trade(agent: str, generation: int, ts: str, reason: str) -> dict:
    d = {f: None for f in FIELDS}
    d.update(agent_id=agent, generation=generation, decision_timestamp=ts, action="NO_TRADE", quantity=0,
             reason_summary=reason, evidence_ids=[], used_memory_ids=[])
    return d


def validate(d: dict, *, account: VirtualAccount, snapshot: dict, specs: dict[str, Spec], cfg: dict,
             now_kst: datetime, day_loss_limit: float) -> tuple[bool, list[str], dict]:
    """Return (approved, reasons, intent). `intent` is the normalized executable action.

    Reservation conflicts are resolved afterwards by ReservationBook (needs all agents' decisions)."""
    risk, sess = cfg["risk"], cfg["session"]
    reasons: list[str] = []
    a = d["action"]
    pos = account.position
    intent = {"action": a}
    if a in ("HOLD", "NO_TRADE"):
        intent["action"] = "HOLD" if pos else "NO_TRADE"
        if a == "NO_TRADE" and pos:
            intent["note"] = "NO_TRADE while holding is treated as HOLD (existing position kept under its stop)"
        return True, [], intent
    if a == "CLOSE":
        if not pos:
            return False, ["NO_POSITION_TO_CLOSE"], intent
        if d.get("product") and d["product"] not in (pos.product, pos.contract):
            return False, ["CLOSE_PRODUCT_MISMATCH"], intent
        intent.update(product=pos.product, contract=pos.contract, side=pos.side)
        return True, [], intent
    # ---- entries (LONG / SHORT)
    side = a
    prod = d.get("product")
    if prod and prod not in specs:
        # accept a contract code in the product field (e.g. MGCG27) when it is the live contract
        match = [r for r, v in snapshot["products"].items() if v.get("contract") == prod]
        prod = match[0] if match else prod
    if not prod or prod not in specs or prod not in snapshot["products"]:
        return False, ["UNKNOWN_PRODUCT"], intent
    view = snapshot["products"][prod]
    spec = specs[prod]
    contract = d.get("contract")
    if contract and contract != view["contract"]:
        reasons.append("CONTRACT_NOT_TRADABLE")
    if d.get("quantity") != 1:
        reasons.append("QUANTITY_MUST_BE_1")
    if now_kst.strftime("%H:%M") >= sess["no_new_entry"]:
        reasons.append("NO_NEW_ENTRY_WINDOW")
    if pos is not None:
        reasons.append("POSITION_ALREADY_OPEN")
    if any(p.purpose == "ENTRY" for p in account.pending):
        reasons.append("ENTRY_ORDER_PENDING")
    if account.entries_today >= risk["max_new_entries_per_day"]:
        reasons.append("MAX_ENTRIES_REACHED")
    if account.realized_net_usd <= -day_loss_limit:
        reasons.append("DAILY_LOSS_LIMIT_REACHED")
    if not view.get("tradable"):
        reasons.append("NOT_TRADABLE:" + str(view.get("tradable_reason")))
    ref = view.get("ask") if side == "LONG" else view.get("bid")
    ref = ref if ref else view.get("last")
    etype = d.get("entry_type") or "MARKET"
    if etype not in ("MARKET", "LIMIT"):
        reasons.append("BAD_ENTRY_TYPE")
    limit = None
    if etype == "LIMIT":
        limit = d.get("entry_price")
        if limit is None or limit <= 0:
            reasons.append("LIMIT_PRICE_MISSING")
        else:
            limit = spec.round_to_tick(limit)
            if ref and abs(limit / ref - 1) > 0.01:
                reasons.append("LIMIT_PRICE_TOO_FAR")
            if ref and ((side == "LONG" and limit > ref) or (side == "SHORT" and limit < ref)):
                etype, limit = "MARKET", None          # marketable limit behaves like market; record it
                intent["note"] = "marketable LIMIT converted to MARKET"
            else:
                ref = limit
    stop = d.get("stop_loss")
    tp = d.get("take_profit")
    if stop is None:
        reasons.append("STOP_LOSS_REQUIRED")
    elif ref:
        stop = spec.round_to_tick(stop)
        if (side == "LONG" and stop >= ref) or (side == "SHORT" and stop <= ref):
            reasons.append("STOP_WRONG_SIDE")
        else:
            dist_ticks = abs(ref - stop) / spec.tick_size
            slip = cfg["costs"]["replay_slippage_ticks_per_side"] if snapshot["mode"] == "REPLAY" else cfg["costs"]["live_slippage_ticks_per_side"]
            spread = view.get("spread_ticks") if view.get("spread_ticks") is not None else cfg["costs"]["replay_spread_ticks"]
            worst = (dist_ticks + 2 * slip + spread) * spec.tick_value + 2 * cfg["costs"]["commission_usd_per_side"]
            intent["planned_max_loss_usd"] = round(worst, 2)
            if dist_ticks < risk["min_stop_distance_ticks"]:
                reasons.append("STOP_TOO_CLOSE")
            if dist_ticks > risk["max_stop_distance_ticks"]:
                reasons.append("STOP_TOO_FAR")
            if worst > risk["max_trade_loss_usd"]:
                reasons.append("TRADE_RISK_ABOVE_LIMIT")
    if tp is not None and ref:
        tp = spec.round_to_tick(tp)
        if (side == "LONG" and tp <= ref) or (side == "SHORT" and tp >= ref):
            reasons.append("TAKE_PROFIT_WRONG_SIDE")
    intent.update(product=prod, contract=view["contract"], side=side, qty=1, entry_type=etype, limit_price=limit,
                  stop_loss=stop, take_profit=tp, reference_price=ref)
    return (not reasons), reasons, intent


def day_loss_limit(cfg: dict, equity: float) -> float:
    return round(min(cfg["risk"]["daily_loss_limit_usd"], 0.005 * equity), 2)
