"""Claude client with complete call logging.

Every call is appended to artifacts/llm/calls.jsonl with model, prompt (system + user), raw response text,
token usage, estimated USD cost and timestamps. The LLM never receives price/return series, backtest results
or holdout data — callers pass only schemas, metadata and literature summaries (enforced by `assert_no_data`).
"""
from __future__ import annotations

import hashlib
import json
import time
import uuid

import anthropic

from futures_alpha_graph.settings import ARTIFACTS, CONFIGS, credential_file, now_kst_iso, parse_env_file, read_json

MODEL = "claude-opus-5-5"
PRICE_PER_MTOK = {"claude-opus-5-5": (4.0, 20.0), "claude-opus-4-8": (5.0, 25.0), "claude-sonnet-5-5": (2.0, 10.0)}
LOG = ARTIFACTS / "llm" / "calls.jsonl"
BLOCKED_LOG = ARTIFACTS / "llm" / "blocked_attempts.jsonl"
# Keys our own result artifacts use; a generation prompt containing them would leak results to the LLM.
FORBIDDEN_KEYS = ("net_pnl", "gross_pnl", "holdout", "oos_result", "validation_result", "equity_curve",
                  "returns_series", "price_series", "ic_t", "rank_ic")


BUDGET_USD = 50.0            # project-wide hard cap (user instruction 2026-11-29)
REPORT_AT_USD = 30.0         # report usage + interim results when reached
ESSENTIAL_ONLY_AT_USD = 40.0  # above this only calls marked essential=True are allowed


class LLMError(RuntimeError):
    pass


class BudgetExceeded(LLMError):
    pass


class LLMBlocked(LLMError):
    """Raised when configs/llm_policy.json forbids new calls (recorded as BLOCKED_BY_POLICY, cost 0)."""


def spent_usd() -> float:
    return round(sum(c.get("cost_usd_estimate") or 0.0 for c in call_log()), 4)


def usage_by_model() -> dict:
    out = {}
    for c in call_log():
        m = c.get("model_served") or c.get("model") or "?"
        u = c.get("usage") or {}
        r = out.setdefault(m, {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0})
        r["calls"] += 1
        r["input_tokens"] += (u.get("input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0)
        r["output_tokens"] += u.get("output_tokens") or 0
        r["cost_usd"] = round(r["cost_usd"] + (c.get("cost_usd_estimate") or 0.0), 4)
    return out


def budget_status() -> dict:
    s = spent_usd()
    return {"budget_usd": BUDGET_USD, "spent_usd": s, "remaining_usd": round(BUDGET_USD - s, 4),
            "report_threshold_reached": s >= REPORT_AT_USD, "essential_only": s >= ESSENTIAL_ONLY_AT_USD,
            "by_model": usage_by_model(), "n_calls": len(call_log())}


def estimate_cost(system: str, user: str, max_tokens: int, model: str, expected_output: int | None = None) -> float:
    """Upper-side pre-call estimate: ~3 chars/token input, expected output = min(max_tokens, 24k) tokens
    (adaptive thinking tokens are billed as output)."""
    pin, pout = PRICE_PER_MTOK.get(model, PRICE_PER_MTOK[MODEL])
    in_tok = (len(system) + len(user)) / 3.0
    out_tok = expected_output if expected_output is not None else min(max_tokens, 24000)
    return in_tok / 1e6 * pin + out_tok / 1e6 * pout


def check_budget(est: float, essential: bool):
    s = spent_usd()
    if s + est > BUDGET_USD:
        raise BudgetExceeded(f"call blocked: spent ${s:.2f} + estimate ${est:.2f} would exceed the ${BUDGET_USD:.0f} cap")
    if s >= ESSENTIAL_ONLY_AT_USD and not essential:
        raise BudgetExceeded(f"call blocked: ${s:.2f} spent >= ${ESSENTIAL_ONLY_AT_USD:.0f}; only essential calls allowed")


def assert_no_data(text: str):
    """Guard against leaking results into generation prompts (coarse keyword + numeric-density check)."""
    low = text.lower()
    hits = [k for k in FORBIDDEN_KEYS if k in low]
    if hits:
        raise LLMError(f"prompt contains result-like keys {hits}; generation prompts must not include results")
    digits = sum(ch.isdigit() for ch in text)
    if len(text) > 2000 and digits / len(text) > 0.25:
        raise LLMError("prompt looks like a numeric data dump; refusing")


def _client() -> anthropic.Anthropic:
    path = credential_file("FAG_ANTHROPIC_ENV")
    key = parse_env_file(path).get("ANTHROPIC_API_KEY", "") if path and path.exists() else ""
    return anthropic.Anthropic(api_key=key) if key else anthropic.Anthropic()


def call_json(*, purpose: str, system: str, user: str, schema: dict, effort: str = "high",
              max_tokens: int = 32000, model: str = MODEL, check_data: bool = True, essential: bool = True) -> dict:
    """One structured-output call. Returns {"data": parsed_json, "call_id": ..., "usage": ...}.
    Blocked before sending if the pre-call estimate would push spend over the budget cap."""
    import os
    if os.environ.get("FAG_NO_LLM") == "1":
        raise LLMError(f"LLM calls are disabled (FAG_NO_LLM=1); purpose={purpose}. Re-evaluations must use cached "
                       f"relations and factors.")
    policy = read_json(CONFIGS / "llm_policy.json", {}) or {}
    if policy.get("new_calls_allowed") is False:
        BLOCKED_LOG.parent.mkdir(parents=True, exist_ok=True)
        with BLOCKED_LOG.open("a", encoding="utf-8") as fh:   # separate file: blocked attempts are not API calls
            fh.write(json.dumps({"purpose": purpose, "model": model, "at": now_kst_iso(),
                                 "status": "BLOCKED_BY_POLICY", "cost_usd": 0.0}, ensure_ascii=False) + "\n")
        raise LLMBlocked(f"BLOCKED: new LLM calls are disabled by configs/llm_policy.json ({purpose})")
    if check_data:
        assert_no_data(user)
    est = estimate_cost(system, user, max_tokens, model)
    check_budget(est, essential)
    client = _client()
    call_id = uuid.uuid4().hex[:16]
    started = now_kst_iso()
    t0 = time.time()
    kwargs = dict(model=model, max_tokens=max_tokens, system=system,
                  messages=[{"role": "user", "content": user}],
                  output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}})
    try:
        with client.beta.messages.stream(betas=["server-side-fallback-2026-07-01"], fallbacks="default",
                                         **kwargs) as stream:
            msg = stream.get_final_message()
    except anthropic.APIStatusError as e:
        _log({"call_id": call_id, "purpose": purpose, "model": model, "started": started, "status": "API_ERROR",
              "http_status": e.status_code, "error": str(e)[:300], "system": system, "user": user})
        raise LLMError(f"API error {e.status_code}") from None
    text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
    usage = msg.usage
    pin, pout = PRICE_PER_MTOK.get(msg.model, PRICE_PER_MTOK[MODEL])
    in_tok = (usage.input_tokens or 0) + (getattr(usage, "cache_creation_input_tokens", 0) or 0)
    cost = in_tok / 1e6 * pin + (getattr(usage, "cache_read_input_tokens", 0) or 0) / 1e6 * pin * 0.1 \
        + (usage.output_tokens or 0) / 1e6 * pout
    rec = {"call_id": call_id, "purpose": purpose, "model_requested": model, "model_served": msg.model,
           "started": started, "finished": now_kst_iso(), "seconds": round(time.time() - t0, 1),
           "stop_reason": msg.stop_reason, "effort": effort,
           "usage": {"input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens,
                     "cache_read_input_tokens": getattr(usage, "cache_read_input_tokens", 0),
                     "cache_creation_input_tokens": getattr(usage, "cache_creation_input_tokens", 0)},
           "cost_usd_estimate": round(cost, 4), "precall_estimate_usd": round(est, 4),
           "system": system, "user": user, "response_text": text,
           "prompt_sha256": hashlib.sha256((system + "\n" + user).encode()).hexdigest()}
    if msg.stop_reason == "refusal":
        rec["status"] = "REFUSAL"
        _log(rec)
        raise LLMError("model refused")
    try:
        data = json.loads(text)
        rec["status"] = "OK"
    except json.JSONDecodeError:
        rec["status"] = "INVALID_JSON"
        _log(rec)
        raise LLMError(f"invalid JSON (stop_reason={msg.stop_reason})") from None
    _log(rec)
    return {"data": data, "call_id": call_id, "usage": rec["usage"], "cost_usd": rec["cost_usd_estimate"],
            "model": msg.model}


def _log(rec: dict):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def call_log() -> list[dict]:
    if not LOG.exists():
        return []
    return [json.loads(line) for line in LOG.read_text(encoding="utf-8").splitlines() if line.strip()]
