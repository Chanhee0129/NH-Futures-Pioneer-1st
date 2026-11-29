"""OpenAI Responses API client with Structured Outputs, cost guard and content-hash cache.

The API key is read from the file named by EFL_OPENAI_ENV (etf_flow_lab/.env) into memory only; it is never logged,
cached or written. Responses are cached under artifacts/llm/raw/<key>.json (git-ignored) so the same document +
prompt + schema + model is never sent twice. The live monitor never imports this module.
"""
from __future__ import annotations

import hashlib
import json
import time

from etf_flow_lab.llm.cost_guard import CostGuard
from etf_flow_lab.settings import ARTIFACTS, ConfigError, credential_file, now_kst_iso, parse_env_file

CACHE = ARTIFACTS / "llm" / "raw"


def _api_key() -> tuple[str, dict]:
    path = credential_file("EFL_OPENAI_ENV")
    if path is None or not path.exists():
        raise ConfigError("EFL_OPENAI_ENV not set")
    v = parse_env_file(path)
    key = v.get("OPENAI_API_KEY", "").strip()
    if not key:
        raise ConfigError("OPENAI_API_KEY missing in credential file")
    extra = {}
    if v.get("OPENAI_PROJECT", "").strip():
        extra["project"] = v["OPENAI_PROJECT"].strip()
    if v.get("OPENAI_ORG", "").strip():
        extra["organization"] = v["OPENAI_ORG"].strip()
    return key, extra


def cache_key(model: str, system: str, user: str, schema: dict) -> str:
    blob = json.dumps([model, system, user, schema], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:32]


def structured_call(model: str, system: str, user: str, schema: dict, schema_name: str, *, purpose: str,
                    max_output_tokens: int = 6000, reasoning_effort: str | None = "low") -> dict:
    """Returns {"parsed": dict|None, "usage": {...}, "latency_s": float, "cached": bool, "cache_key": str, "error": str|None}"""
    key = cache_key(model, system, user, schema)
    path = CACHE / f"{key}.json"
    if path.exists():
        rec = json.loads(path.read_text(encoding="utf-8"))
        rec["cached"] = True
        return rec
    guard = CostGuard()
    upper_in = len(system) + len(user) + len(json.dumps(schema)) + 200   # >= tokens for Korean/English text
    res = guard.reserve(model, upper_in, max_output_tokens, purpose)
    from openai import OpenAI  # imported lazily so offline code paths never need the SDK
    api_key, extra = _api_key()
    client = OpenAI(api_key=api_key, timeout=180, max_retries=0, **extra)
    kwargs = dict(model=model, input=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                  text={"format": {"type": "json_schema", "name": schema_name, "schema": schema, "strict": True}},
                  max_output_tokens=max_output_tokens)
    if reasoning_effort:
        kwargs["reasoning"] = {"effort": reasoning_effort}
    t0 = time.monotonic()
    err, parsed, usage = None, None, {}
    try:
        try:
            resp = client.responses.create(**kwargs)
        except Exception as e:  # some models reject the reasoning parameter; retry once without it
            if reasoning_effort and "reasoning" in str(e).lower():
                kwargs.pop("reasoning", None)
                resp = client.responses.create(**kwargs)
            else:
                raise
        u = resp.usage
        usage = {"input_tokens": getattr(u, "input_tokens", 0) or 0, "output_tokens": getattr(u, "output_tokens", 0) or 0,
                 "cached_tokens": getattr(getattr(u, "input_tokens_details", None), "cached_tokens", 0) or 0,
                 "reasoning_tokens": getattr(getattr(u, "output_tokens_details", None), "reasoning_tokens", 0) or 0}
        try:
            parsed = json.loads(resp.output_text)
        except (ValueError, TypeError):
            err = f"unparseable output (status={getattr(resp, 'status', '?')})"
    except Exception as e:
        msg = str(e).replace(api_key, "<redacted>")
        err = f"{type(e).__name__}: {msg[:300]}"
    latency = time.monotonic() - t0
    guard.settle(res, input_tokens=usage.get("input_tokens", 0), output_tokens=usage.get("output_tokens", 0),
                 cached_tokens=usage.get("cached_tokens", 0), reasoning_tokens=usage.get("reasoning_tokens", 0),
                 latency_s=latency, purpose=purpose, cache_key=key, ok=err is None, note=err or "")
    rec = {"model": model, "parsed": parsed, "usage": usage, "latency_s": round(latency, 3), "cached": False,
           "cache_key": key, "error": err, "at": now_kst_iso()}
    if err is None:
        CACHE.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    return rec
