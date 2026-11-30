"""Cost-aware factors — LLM factor generation for B2 / B3 / B4 (local model, $0).

  python -m futures_alpha_graph.research.cost_aware_factors.generate pilot   (2 factors per arm, structure check only)
  python -m futures_alpha_graph.research.cost_aware_factors.generate main    (refuses unless the protocol is frozen)

Every request and raw response is stored (artifacts/cost_aware_factors/llm/, git-ignored copy of the prompts also
committed through reports). The LLM only proposes formulas; it never sees returns and never trades.
Generation order interleaves the arms (class -> batch -> arm) so model/server state drifts equally across arms;
the seed depends only on (class, batch), identical for the three arms.
"""
from __future__ import annotations

import hashlib
import json
import sys
import time

import requests

from futures_alpha_graph.research.cost_aware_factors import prompts, protocol
from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso

OUT = ARTIFACTS / "cost_aware_factors" / "llm"
REP = PKG / "reports" / "cost_aware_factors"


def server_info(base: str, model: str) -> dict:
    tags = requests.get(f"{base}/api/tags", timeout=10).json().get("models", [])
    m = next((t for t in tags if t["name"] == model), None)
    return {"base_url": base, "model": model, "digest": m and m["digest"], "details": m and m.get("details")}


def call(base: str, gen: dict, messages: list[dict], seed: int) -> dict:
    body = {"model": gen["model"], "messages": messages, "stream": False, "format": "json", "think": gen["think"],
            "options": {"temperature": gen["temperature"], "top_p": gen["top_p"], "seed": seed,
                        "num_predict": gen["num_predict"], "num_ctx": gen["num_ctx"]}}
    t = time.time()
    r = requests.post(f"{base}/api/chat", json=body, timeout=900)
    j = r.json()
    return {"http": r.status_code, "seconds": round(time.time() - t, 1), "content": (j.get("message") or {}).get("content", ""),
            "prompt_tokens": j.get("prompt_eval_count"), "output_tokens": j.get("eval_count"), "done_reason": j.get("done_reason"),
            "error": j.get("error")}


def parse(content: str) -> tuple[list[dict], str | None]:
    try:
        obj = json.loads(content)
    except json.JSONDecodeError as e:
        return [], f"JSON_DECODE_ERROR: {e.msg}"
    facs = obj.get("factors") if isinstance(obj, dict) else None
    if not isinstance(facs, list):
        return [], "NO_FACTORS_LIST"
    return [f for f in facs if isinstance(f, dict)], None


def run(mode: str):
    cfg = protocol.load(require_frozen=(mode == "main"))
    gen = cfg["generation"]
    base = gen["base_url"]
    info = server_info(base, gen["model"])
    if info["digest"] != gen["model_digest"]:
        raise SystemExit(f"model digest mismatch: {info['digest']} != {gen['model_digest']}")
    out = OUT / mode
    out.mkdir(parents=True, exist_ok=True)
    plan = []
    classes = ["D"] if mode == "pilot" else list(prompts.CLASSES)
    batches = [gen["pilot_factors_per_arm"]] if mode == "pilot" else [gen["factors_per_call"]] * gen["calls_per_arm_class"]
    for gi, g in enumerate(classes):
        for b, n in enumerate(batches):
            for arm in gen["arms"]:
                plan.append((g, b, n, arm, gen["seed_base"] + 10 * "ABCD".index(g) + b))
    produced = {(g, arm): [] for g in classes for arm in gen["arms"]}
    ledger = []
    for k, (g, b, n, arm, seed) in enumerate(plan):
        prev = [{"factor_name": f.get("factor_name", ""), "formula_dsl": f.get("formula_dsl", "")} for f in produced[(g, arm)]]
        msgs = prompts.build(arm, g, n, prev)
        attempts = []
        for attempt in range(1 + gen["retries_on_unparsable"]):
            res = call(base, gen, msgs, seed + 1000 * attempt)
            facs, err = parse(res["content"])
            attempts.append(res | {"parse_error": err, "n_parsed": len(facs)})
            if err is None and len(facs) >= 1:
                break
        facs = facs[:n]
        for j, f in enumerate(facs):
            f["factor_id"] = f"{arm}-{g}-{len(produced[(g, arm)]) + 1:02d}"
            f["experiment_group"], f["asset_class"] = arm, prompts.CLASSES[g]
            f["generation"] = {"call_index": k, "batch": b, "position_in_response": j, "seed": seed,
                               "attempts": len(attempts), "model": gen["model"], "model_digest": info["digest"]}
            f["llm_claims_are_hypotheses"] = True
            produced[(g, arm)].append(f)
        rec = {"call_index": k, "class": g, "batch": b, "arm": arm, "requested": n, "returned": len(facs), "seed": seed,
               "messages": msgs, "prompt_sha256": hashlib.sha256(json.dumps(msgs, ensure_ascii=False).encode()).hexdigest(),
               "attempts": attempts, "at": now_kst_iso()}
        (out / f"call_{k:02d}_{arm}_{g}_{b}.json").write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
        ledger.append({k2: rec[k2] for k2 in ("call_index", "class", "batch", "arm", "requested", "returned", "seed", "prompt_sha256", "at")}
                      | {"attempts": len(attempts), "prompt_tokens": sum(a["prompt_tokens"] or 0 for a in attempts),
                         "output_tokens": sum(a["output_tokens"] or 0 for a in attempts),
                         "seconds": sum(a["seconds"] for a in attempts), "cost_usd": 0.0,
                         "parse_errors": [a["parse_error"] for a in attempts if a["parse_error"]]})
        print(k, arm, g, b, "returned", len(facs), "tokens", ledger[-1]["prompt_tokens"], ledger[-1]["output_tokens"], ledger[-1]["seconds"], "s", flush=True)
    by_arm = {arm: [f for (g, a), fs in produced.items() if a == arm for f in fs] for arm in gen["arms"]}
    (out / "factors.json").write_text(json.dumps({"generated_at": now_kst_iso(), "server": info, "factors": by_arm},
                                                 ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "ledger.json").write_text(json.dumps(ledger, ensure_ascii=False, indent=1), encoding="utf-8")
    print({arm: len(v) for arm, v in by_arm.items()})


if __name__ == "__main__":
    run(sys.argv[1])
