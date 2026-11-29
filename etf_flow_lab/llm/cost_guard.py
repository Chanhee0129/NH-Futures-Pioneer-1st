"""External-LLM cost guard and ledger.

* Prices: USD per 1M tokens, Standard tier, from developers.openai.com/api/docs/pricing (read 2026-11-29).
* Every call first RESERVES its worst case (input tokens upper bound + max_output_tokens at output price). The call is
  refused if the reservation would push spend over any cap:
    - pilot cap      : user-approved $0.50 at list price (2026-11-29, free-token status unverified)
    - Track 2 cap    : $5.00 (project brief)
    - project cap    : $50.00 cumulative incl. earlier projects (Futures Alpha Graph ledger $1.9617)
* Free-token status is UNVERIFIED, so every call is costed at list price ("billed_estimate_usd"); the ledger never
  marks a call as free unless `free_tokens_confirmed` is set in configs/llm_routing_policy.json by the user.
* Claude Code development usage is NOT an API cost of this project and is reported separately (not tracked here).
"""
from __future__ import annotations

import threading
from dataclasses import dataclass

from etf_flow_lab.settings import ARTIFACTS, CONFIGS, now_kst_iso, read_json, write_json

LEDGER = ARTIFACTS / "llm" / "LLM_COST_LEDGER.json"
POLICY = CONFIGS / "llm_routing_policy.json"

PRICES = {  # input, cached_input, output  (USD / 1M tokens)
    "gpt-6-luna": (0.10, 0.01, 0.50),
    "gpt-5.4-mini": (0.75, 0.075, 4.50),
    "gpt-5.6-terra": (2.00, 0.20, 12.00),
    "gpt-6.1-sol": (2.00, 0.10, 10.00),
}
PRIOR_PROJECT_SPEND = 1.9617   # futures_alpha_graph artifacts/llm ledger (memory: $1.96 total, calls now blocked)


class BudgetExceeded(RuntimeError):
    pass


def price_cost(model: str, input_tokens: int, output_tokens: int, cached_tokens: int = 0) -> float:
    pin, pcache, pout = PRICES[model]
    fresh = max(input_tokens - cached_tokens, 0)
    return (fresh * pin + cached_tokens * pcache + output_tokens * pout) / 1e6


@dataclass
class Reservation:
    rid: int
    model: str
    usd: float


class CostGuard:
    _lock = threading.Lock()

    def __init__(self):
        self.policy = read_json(POLICY, {})
        self.ledger = read_json(LEDGER, None) or {"created_at": now_kst_iso(), "calls": [], "blocked": [],
                                                  "prior_project_spend_usd": PRIOR_PROJECT_SPEND}
        self._next = len(self.ledger["calls"]) + len(self.ledger["blocked"]) + 1

    # --------------------------------------------------------------- totals
    def spent(self) -> float:
        return sum(c.get("billed_estimate_usd", 0.0) for c in self.ledger["calls"])

    def caps(self) -> dict:
        p = self.policy.get("caps", {})
        return {"pilot": p.get("pilot_usd", 0.50), "track2": p.get("track2_usd", 5.0),
                "project": p.get("project_usd", 50.0)}

    def check_allowed(self, model: str, purpose: str):
        if not self.policy.get("external_calls_enabled", False):
            raise BudgetExceeded("external LLM calls disabled by configs/llm_routing_policy.json")
        allowed = set(self.policy.get("allowed_models", []))
        if model not in allowed:
            raise BudgetExceeded(f"model {model} not in allowed_models")
        if model not in PRICES:
            raise BudgetExceeded(f"no list price recorded for {model}")
        if purpose not in self.policy.get("allowed_purposes", []):
            raise BudgetExceeded(f"purpose {purpose} not allowed")

    def reserve(self, model: str, input_tokens_upper: int, max_output_tokens: int, purpose: str) -> Reservation:
        with self._lock:
            try:
                self.check_allowed(model, purpose)
                worst = price_cost(model, input_tokens_upper, max_output_tokens)
                caps = self.caps()
                spent = self.spent()
                if spent + worst > caps["pilot"]:
                    raise BudgetExceeded(f"pilot cap ${caps['pilot']:.2f}: spent {spent:.4f} + reserve {worst:.4f}")
                if spent + worst > caps["track2"]:
                    raise BudgetExceeded("track2 cap")
                if PRIOR_PROJECT_SPEND + spent + worst > caps["project"]:
                    raise BudgetExceeded("project cap")
            except BudgetExceeded as e:
                self.ledger["blocked"].append({"at": now_kst_iso(), "model": model, "purpose": purpose,
                                               "reason": str(e)})
                write_json(LEDGER, self.ledger)
                raise
            r = Reservation(self._next, model, worst)
            self._next += 1
            return r

    def settle(self, r: Reservation, *, input_tokens: int, output_tokens: int, cached_tokens: int = 0,
               reasoning_tokens: int = 0, latency_s: float, purpose: str, cache_key: str, ok: bool, note: str = ""):
        with self._lock:
            cost = price_cost(r.model, input_tokens, output_tokens, cached_tokens)
            self.ledger["calls"].append({
                "id": r.rid, "at": now_kst_iso(), "model": r.model, "purpose": purpose, "cache_key": cache_key,
                "input_tokens": input_tokens, "cached_tokens": cached_tokens, "output_tokens": output_tokens,
                "reasoning_tokens": reasoning_tokens, "latency_s": round(latency_s, 3),
                "reserved_usd": round(r.usd, 6), "billed_estimate_usd": round(cost, 6),
                "free_tokens_applied": "UNVERIFIED" if not self.policy.get("free_tokens_confirmed") else "CONFIRMED_BY_USER",
                "ok": ok, "note": note})
            self.ledger["updated_at"] = now_kst_iso()
            self.ledger["totals"] = self.totals()
            write_json(LEDGER, self.ledger)

    def totals(self) -> dict:
        calls = self.ledger["calls"]
        by = {}
        for c in calls:
            m = by.setdefault(c["model"], {"calls": 0, "input_tokens": 0, "output_tokens": 0, "usd": 0.0})
            m["calls"] += 1
            m["input_tokens"] += c["input_tokens"]
            m["output_tokens"] += c["output_tokens"]
            m["usd"] = round(m["usd"] + c["billed_estimate_usd"], 6)
        return {"external_calls": len(calls), "blocked_attempts": len(self.ledger["blocked"]),
                "billed_estimate_usd_list_price": round(self.spent(), 6), "by_model": by,
                "prior_project_spend_usd": PRIOR_PROJECT_SPEND,
                "project_cumulative_usd": round(PRIOR_PROJECT_SPEND + self.spent(), 6),
                "caps": self.caps(), "free_tokens_status": "CONFIRMED_BY_USER" if self.policy.get("free_tokens_confirmed")
                else "UNVERIFIED (costed at list price)"}
