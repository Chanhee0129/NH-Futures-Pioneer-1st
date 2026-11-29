"""Local LLM client (Ollama, OpenAI-free). Used for the local-model benchmark only.

Runtime found on this machine (2026-11-29): portable Ollama with GPU on 127.0.0.1:11435 (models: qwen3:8b-q4_K_M);
system Ollama 11434 is CPU-only (qwen3:8b, qwen2.5:7b-instruct). GPU: RTX 5080 16 GB.
Structured output via Ollama `format` = JSON schema. Responses cached by content hash (artifacts/llm/raw_local).
"""
from __future__ import annotations

import hashlib
import json
import time

import requests

from etf_flow_lab.settings import ARTIFACTS, now_kst_iso

CACHE = ARTIFACTS / "llm" / "raw_local"
HOST = "http://127.0.0.1:11435"


def structured_call(model: str, system: str, user: str, schema: dict, *, num_ctx: int = 24576, host: str = HOST,
                    think: bool = False) -> dict:
    key = hashlib.sha256(json.dumps([model, system, user, schema, num_ctx, think], ensure_ascii=False,
                                    sort_keys=True).encode()).hexdigest()[:32]
    path = CACHE / f"{key}.json"
    if path.exists():
        rec = json.loads(path.read_text(encoding="utf-8"))
        rec["cached"] = True
        return rec
    body = {"model": model, "stream": False, "format": schema, "think": think,
            "options": {"temperature": 0, "num_ctx": num_ctx, "num_predict": 4096},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    t0 = time.monotonic()
    err, parsed, usage = None, None, {}
    try:
        r = requests.post(host + "/api/chat", json=body, timeout=900)
        r.raise_for_status()
        js = r.json()
        usage = {"input_tokens": js.get("prompt_eval_count", 0), "output_tokens": js.get("eval_count", 0)}
        parsed = json.loads(js["message"]["content"])
    except Exception as e:  # recorded, not hidden
        err = f"{type(e).__name__}: {str(e)[:200]}"
    rec = {"model": model, "parsed": parsed, "usage": usage, "latency_s": round(time.monotonic() - t0, 2),
           "cached": False, "error": err, "at": now_kst_iso(), "cost_usd": 0.0}
    if err is None:
        CACHE.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    return rec
