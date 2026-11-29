"""LLM providers with a hard cost policy.

* OllamaProvider  - local Qwen3-8B (default). Cost 0 USD; tokens and latency are still recorded.
* OpenAIProvider  - present for completeness but BLOCKED unless configs/llm_policy.json sets paid_calls_allowed=true
                    with a budget; every call reserves its worst-case cost first and refuses if the reservation
                    would exceed the remaining budget. No call is made in the default configuration.
* ScriptedProvider - deterministic offline provider for tests and the Offline Test mode (never used for results).

Every call goes through CostLedger (database/llm_cost_ledger.jsonl): request hash (duplicate protection), purpose,
agent, generation, round, attempt, tokens, latency, status, reserved and actual cost.
"""
from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import requests

from ..settings import CONFIGS, DATABASE, canonical_json, iso, load_json, local_paths, sha256_text


class LLMError(RuntimeError):
    pass


class BudgetBlocked(LLMError):
    pass


def policy() -> dict:
    return load_json(CONFIGS / "llm_policy.json")


class CostLedger:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else DATABASE / "llm_cost_ledger.jsonl"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def entries(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(x) for x in self.path.read_text(encoding="utf-8").splitlines() if x.strip()]

    def spent_usd(self, provider: str | None = None) -> float:
        return round(sum(e.get("actual_cost_usd") or 0 for e in self.entries()
                         if provider is None or e.get("provider") == provider), 6)

    def append(self, rec: dict) -> None:
        with self._lock:
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def summary(self) -> dict:
        es = self.entries()
        by = {}
        for e in es:
            k = (e.get("provider"), e.get("model"), e.get("purpose"))
            b = by.setdefault(k, {"provider": k[0], "model": k[1], "purpose": k[2], "calls": 0, "ok": 0,
                                  "prompt_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "latency_s": 0.0})
            b["calls"] += 1
            b["ok"] += 1 if e.get("status") == "OK" else 0
            b["prompt_tokens"] += e.get("prompt_tokens") or 0
            b["output_tokens"] += e.get("output_tokens") or 0
            b["cost_usd"] += e.get("actual_cost_usd") or 0
            b["latency_s"] += e.get("latency_s") or 0
        return {"calls": len(es), "total_cost_usd": self.spent_usd(), "groups": list(by.values())}


@dataclass
class LLMResult:
    text: str
    prompt_tokens: int | None
    output_tokens: int | None
    latency_s: float
    raw_meta: dict


class OllamaProvider:
    name = "ollama"

    def __init__(self, model_cfg: dict, base_url: str | None = None, session: requests.Session | None = None):
        self.cfg = model_cfg
        self.model = model_cfg["name"]
        self.base = (base_url or local_paths().get("ollama_base_url") or "http://127.0.0.1:11436").rstrip("/")
        self.s = session or requests.Session()

    def chat(self, system: str, user: str, *, max_tokens: int, seed: int, json_mode: bool,
             schema: dict | None = None) -> LLMResult:
        body = {"model": self.model, "stream": False, "think": False, "keep_alive": "120m",
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                "options": {"temperature": self.cfg["temperature"], "top_p": self.cfg["top_p"],
                            "num_ctx": self.cfg["num_ctx"], "num_predict": int(max_tokens), "seed": int(seed)}}
        if json_mode:
            body["format"] = schema or "json"
        t0 = time.monotonic()
        try:
            r = self.s.post(self.base + "/api/chat", json=body, timeout=self.cfg.get("timeout_seconds", 180))
        except requests.RequestException as e:
            raise LLMError(f"ollama transport: {type(e).__name__}") from None
        dt = time.monotonic() - t0
        if r.status_code != 200:
            raise LLMError(f"ollama HTTP {r.status_code}: {r.text[:120]}")
        data = r.json()
        meta = {k: data.get(k) for k in ("done_reason", "load_duration", "prompt_eval_duration", "eval_duration")}
        return LLMResult(text=(data.get("message") or {}).get("content") or "",
                         prompt_tokens=data.get("prompt_eval_count"), output_tokens=data.get("eval_count"),
                         latency_s=round(dt, 3), raw_meta=meta)

    def health(self) -> bool:
        try:
            r = self.s.get(self.base + "/api/tags", timeout=5)
            return r.status_code == 200 and any(m.get("name") == self.model for m in r.json().get("models", []))
        except Exception:
            return False

    def count_tokens(self, text: str) -> int | None:
        """Exact token count of `text` with the model tokenizer (raw prompt, 1 generated token)."""
        try:
            r = self.s.post(self.base + "/api/generate", json={
                "model": self.model, "prompt": text, "raw": True, "stream": False, "keep_alive": "120m",
                "options": {"num_predict": 1, "num_ctx": self.cfg["num_ctx"], "temperature": 0}}, timeout=60)
            if r.status_code == 200:
                return int(r.json().get("prompt_eval_count") or 0)
        except Exception:
            pass
        return None


class OpenAIProvider:
    """Blocked unless policy allows paid calls; reserves worst-case cost before every call."""
    name = "openai"

    def __init__(self, model_cfg: dict, ledger: CostLedger, session: requests.Session | None = None):
        self.cfg, self.ledger = model_cfg, ledger
        self.model = model_cfg["name"]
        self.s = session or requests.Session()

    def worst_case_cost(self, prompt_chars: int, max_tokens: int) -> float:
        p = policy()
        price = p["price_table_usd_per_1m"].get(self.model)
        if not price:
            raise BudgetBlocked(f"no verified price for {self.model}")
        est_in = prompt_chars / 2.0          # conservative: 2 chars per token
        return round(est_in / 1e6 * price["input"] + max_tokens / 1e6 * price["output"], 6)

    def chat(self, system: str, user: str, *, max_tokens: int, seed: int, json_mode: bool, schema=None):
        p = policy()
        if not p.get("paid_calls_allowed"):
            raise BudgetBlocked("paid LLM calls are disabled by configs/llm_policy.json")
        reserve = self.worst_case_cost(len(system) + len(user), max_tokens)
        if self.ledger.spent_usd("openai") + reserve > float(p["project_budget_usd"]):
            raise BudgetBlocked("reservation would exceed the approved project budget")
        raise BudgetBlocked("paid provider not wired for this experiment (local model selected)")


class ScriptedProvider:
    """Offline deterministic provider. `script(system, user, seed)` returns text."""
    name = "scripted"

    def __init__(self, script, model="scripted-offline"):
        self.script, self.model = script, model

    def chat(self, system, user, *, max_tokens, seed, json_mode, schema=None):
        t0 = time.monotonic()
        text = self.script(system, user, seed)
        return LLMResult(text=text, prompt_tokens=len(user) // 3, output_tokens=len(text) // 3,
                         latency_s=round(time.monotonic() - t0, 4), raw_meta={})

    def count_tokens(self, text):
        return None


def make_provider(model_cfg: dict, ledger: CostLedger):
    if model_cfg["provider"] == "ollama":
        return OllamaProvider(model_cfg)
    if model_cfg["provider"] == "openai":
        return OpenAIProvider(model_cfg, ledger)
    raise LLMError("unknown provider")


class CallGate:
    """Per-day call counters + duplicate-request protection + ledger writes."""

    def __init__(self, provider, ledger: CostLedger, budget: dict, run_id: str):
        self.p, self.ledger, self.budget, self.run_id = provider, ledger, budget, run_id
        self.counts = {"decision": 0, "memory": 0, "retries": 0}
        self.seen: dict[str, LLMResult] = {}
        self._lock = threading.Lock()

    def call(self, *, purpose: str, agent: str, generation: int, round_id: str, attempt: int, system: str,
             user: str, max_tokens: int, seed: int, json_mode: bool, schema=None) -> LLMResult:
        req_hash = sha256_text(canonical_json([self.p.model, system, user, max_tokens, seed]))
        with self._lock:
            if req_hash in self.seen:                        # identical request => reuse, never pay twice
                return self.seen[req_hash]
            key = "decision" if purpose == "decision" else "memory"
            limit = self.budget["max_decision_calls_per_day"] if key == "decision" else self.budget["max_memory_calls_per_day"]
            if attempt == 0 and self.counts[key] >= limit:
                raise BudgetBlocked(f"{key} call limit reached ({limit})")
            if attempt > 0:
                if attempt > self.budget["max_retries_per_call"] or self.counts["retries"] >= self.budget["max_total_retries_per_day"]:
                    raise BudgetBlocked("retry limit reached")
                self.counts["retries"] += 1
            else:
                self.counts[key] += 1
        rec = {"at": iso(), "run_id": self.run_id, "provider": self.p.name, "model": self.p.model, "purpose": purpose,
               "agent": agent, "generation": generation, "round": round_id, "attempt": attempt, "seed": seed,
               "request_sha256": req_hash, "max_output_tokens": max_tokens, "reserved_cost_usd": 0.0}
        try:
            res = self.p.chat(system, user, max_tokens=max_tokens, seed=seed, json_mode=json_mode, schema=schema)
        except Exception as e:
            rec.update(status="ERROR", error=str(e)[:200], actual_cost_usd=0.0)
            self.ledger.append(rec)
            raise
        rec.update(status="OK", prompt_tokens=res.prompt_tokens, output_tokens=res.output_tokens,
                   latency_s=res.latency_s, actual_cost_usd=0.0 if self.p.name in ("ollama", "scripted") else None,
                   done_reason=res.raw_meta.get("done_reason"))
        self.ledger.append(rec)
        with self._lock:
            self.seen[req_hash] = res
        return res
