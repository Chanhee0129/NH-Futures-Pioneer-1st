"""Track 1 domestic — paper-protocol GPT factor generation (pilot) and technical validation.

  python -m futures_alpha_graph.track1.kr_llm generate --n 5      (live OpenAI calls, cost-guarded, cap $1)
  python -m futures_alpha_graph.track1.kr_llm validate             (offline)

Protocol (configs/track1_kr_protocol.json, frozen before the first call): one conversation with gpt-4o-2024-11-20;
turn 1 = role + paper schema (KRX) + factor DSL + output format + "Please generate a factor."; later turns =
"Please generate another factor.". The model never receives prices, returns, backtest results or factor performance.
Output per turn (strict JSON): name, economic meaning, formula, Python code (documentation only, never executed),
columns used, and ONE DSL expression that our own interpreter evaluates.
Key: file named by FAG_OPENAI_ENV in futures_alpha_graph/.env (git-ignored; the Track 2 key file is reused, nothing
copied). The key is never printed or stored; errors are redacted. Ledger: artifacts/llm/openai_calls.jsonl.
"""
from __future__ import annotations

import argparse
import json
import re
import time

import numpy as np
import pandas as pd

from futures_alpha_graph.factors import dsl, paper_factors
from futures_alpha_graph.settings import ARTIFACTS, PKG, credential_file, now_kst_iso, parse_env_file, read_json, write_json

P = read_json(PKG / "configs" / "track1_kr_protocol.json")
OUTD = ARTIFACTS / "track1_dataset" / "kr_llm"
LEDGER = ARTIFACTS / "llm" / "openai_calls.jsonl"
MODEL = P["llm"]["model"]
PRICES = {"gpt-4o-2024-11-20": (2.50, 1.25, 10.00)}          # USD / 1M tokens: input, cached input, output (list price)
TRACK2_GPT_SPEND = 0.026868                                  # etf_flow_lab LLM_COST_LEDGER.json (2026-11-29), shared $50 cap
PROJECT_CAP, PILOT_CAP = 50.0, P["llm"]["pilot"]["cost_cap_usd"]

SYSTEM = ("You are a futures fund manager. You create original quantitative factors for cross-sectional futures "
          "selection. You are given only column names and their meanings, never any data.")
SCHEMA_DEFAULT = """Data columns (one row per futures series per trading day; Korea Exchange futures: stock, index, bond, FX, ETF futures;
leading and secondary contracts are separate series):
  futuresname : futures series identifier
  date        : trading day
  open, high, low, close : daily prices of the futures contract
  volume      : contracts traded
  amount      : traded value (KRW)
  spot        : price of the underlying asset on the same day
  basis       : spot - futures
  futures_premium_discount : (futures - spot) / spot
  return      : daily log return of the futures contract"""
SCHEMA_EXTENDED_ADD = """  open_interest : open interest of the contract
  second_close  : close of the next (secondary) contract of the same underlying"""
DSL_DOC = """Write factor_calculation as ONE expression of this restricted DSL, using the literal series code "X" (the factor is
computed for every series separately and the series are then ranked cross-sectionally each day):
  cl("X") close, op("X") open, hi("X") high, lo("X") low, vol("X") volume, amt("X") amount, ret("X") return,
  rng("X") log(high/low), spot("X") spot, basis("X") basis, prem("X") futures_premium_discount{ext}
  lag(x,n) diff(x,n) ts_mean(x,n) ts_std(x,n) ts_sum(x,n) zscore(x,n) ts_max(x,n) ts_min(x,n) ewm(x,n) ts_rank(x,n)
  ts_corr(x,y,n) ts_beta(y,x,n) resid(y,x,n) cumret("X",n) log abs sign sqrt tanh clip(x,lo,hi) where(c,a,b) gt lt
  max2 min2, + - * /, numeric constants. Windows are integer literals >= 1 (only past data)."""
OUT_FMT = """For the factor give: factor_name, economic_meaning, mathematical_formula (LaTeX), python_code (a pandas function
that computes it from a DataFrame with the columns above; it is kept as documentation), columns_used, and
factor_calculation (the DSL expression). The factor must use at least two of the columns above. Originality matters most."""
FACTOR_SCHEMA = {"type": "object", "additionalProperties": False,
                 "required": ["factor_name", "economic_meaning", "mathematical_formula", "python_code", "columns_used", "factor_calculation"],
                 "properties": {"factor_name": {"type": "string"}, "economic_meaning": {"type": "string"},
                                "mathematical_formula": {"type": "string"}, "python_code": {"type": "string"},
                                "columns_used": {"type": "array", "items": {"type": "string"}},
                                "factor_calculation": {"type": "string"}}}
FORBIDDEN_PY = ("import os", "subprocess", "open(", "requests", "urllib", "socket", "eval(", "exec(", "__import__")


def first_user(extended: bool = False) -> str:
    schema = SCHEMA_DEFAULT + ("\n" + SCHEMA_EXTENDED_ADD if extended else "")
    ext = ', oi("X") open_interest, cl2("X") second_close' if extended else ""
    return f"{schema}\n\n{DSL_DOC.format(ext=ext)}\n\n{OUT_FMT}\n\nPlease generate a factor."


# ------------------------------------------------------------------------------------------------ budget
def spent() -> dict:
    from futures_alpha_graph.research import llm
    claude = llm.budget_status()["spent_usd"]
    gpt = 0.0
    if LEDGER.exists():
        gpt = sum(json.loads(line).get("cost_usd", 0) for line in LEDGER.read_text(encoding="utf-8").splitlines() if line.strip())
    return {"claude_usd": round(claude, 6), "track2_gpt_usd": TRACK2_GPT_SPEND, "track1_gpt_usd": round(gpt, 6),
            "project_total_usd": round(claude + TRACK2_GPT_SPEND + gpt, 6)}


def cost(model: str, inp: int, out: int, cached: int = 0) -> float:
    pin, pc, pout = PRICES[model]
    return ((inp - cached) * pin + cached * pc + out * pout) / 1e6


# ------------------------------------------------------------------------------------------------ generation
def _client():
    p = credential_file("FAG_OPENAI_ENV")
    if p is None or not p.exists():
        raise RuntimeError("FAG_OPENAI_ENV not set in futures_alpha_graph/.env")
    v = parse_env_file(p)
    key = v.get("OPENAI_API_KEY", "").strip()
    if not key:
        raise RuntimeError("OPENAI_API_KEY missing in the credential file")
    extra = {k2: v[k1].strip() for k1, k2 in (("OPENAI_PROJECT", "project"), ("OPENAI_ORG", "organization")) if v.get(k1, "").strip()}
    from openai import OpenAI
    return OpenAI(api_key=key, timeout=180, max_retries=0, **extra), key


def generate(n: int, extended: bool = False, max_out: int = 2500) -> dict:
    tag = "G1X" if extended else "G1"
    client, key = _client()
    msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": first_user(extended)}]
    run = {"started_at": now_kst_iso(), "model": MODEL, "arm": tag, "protocol": P["version"], "turns": [], "budget_before": spent()}
    pilot_spent = 0.0
    for i in range(n):
        upper_in = sum(len(m["content"]) for m in msgs) // 2 + 500          # chars/2 >= tokens for this English text
        worst = cost(MODEL, upper_in, max_out)
        b = spent()
        if pilot_spent + worst > PILOT_CAP or b["project_total_usd"] + worst > PROJECT_CAP:
            run["stopped"] = f"cost guard: pilot {pilot_spent:.4f} + worst {worst:.4f} vs cap {PILOT_CAP}"
            break
        t0 = time.monotonic()
        err, text, usage = None, None, {}
        try:
            resp = client.responses.create(model=MODEL, input=msgs, max_output_tokens=max_out,
                                           text={"format": {"type": "json_schema", "name": "factor", "schema": FACTOR_SCHEMA, "strict": True}})
            u = resp.usage
            usage = {"input_tokens": u.input_tokens, "output_tokens": u.output_tokens,
                     "cached_tokens": getattr(getattr(u, "input_tokens_details", None), "cached_tokens", 0) or 0}
            text = resp.output_text
        except Exception as e:
            err = f"{type(e).__name__}: {str(e).replace(key, '<redacted>')[:300]}"
        c = cost(MODEL, usage.get("input_tokens", 0), usage.get("output_tokens", 0), usage.get("cached_tokens", 0))
        pilot_spent += c
        rec = {"at": now_kst_iso(), "model": MODEL, "purpose": f"kr_{tag}_pilot_turn_{i + 1}", **usage, "cost_usd": round(c, 6),
               "latency_s": round(time.monotonic() - t0, 2), "ok": err is None, "error": err}
        LEDGER.parent.mkdir(parents=True, exist_ok=True)
        with open(LEDGER, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        run["turns"].append({"user": msgs[-1]["content"], "response_text": text, **rec})
        print(i + 1, rec["ok"], usage, round(c, 5), flush=True)
        if err:
            run["stopped"] = err
            break
        msgs.append({"role": "assistant", "content": text})
        msgs.append({"role": "user", "content": "Please generate another factor."})
    run["system"], run["first_user"] = SYSTEM, first_user(extended)
    run["pilot_cost_usd"] = round(pilot_spent, 6)
    run["budget_after"] = spent()
    run["finished_at"] = now_kst_iso()
    OUTD.mkdir(parents=True, exist_ok=True)
    write_json(OUTD / f"pilot_raw_{tag}.json", run)
    return run


# ------------------------------------------------------------------------------------------------ validation
def validate(tag: str = "G1") -> dict:
    from futures_alpha_graph.track1 import kr_eval, kr_factorsets
    run = read_json(OUTD / f"pilot_raw_{tag}.json")
    data = kr_eval.load()
    frames, idx, R, Roo, CK, notional, U = data
    M = U["KR_PAPER"]
    ev = dsl.Evaluator(frames, idx)
    cut = idx[int(len(idx) * 0.6)]
    trunc = {c: f[f.start_utc <= cut] for c, f in frames.items()}
    ev2 = dsl.Evaluator(trunc, idx[idx <= cut])
    # existing factors for duplication checks (cross-sectional rank correlation, pooled over dates)
    exist = [(arm, f) for arm, f in kr_eval.factor_sets(["B0", "B1", "B2"])] + [("B1R", f) for f in kr_factorsets.b1r()]
    ranks = {}
    for arm, f in exist:
        try:
            s = pd.DataFrame({c: ev.eval(dsl.parse(paper_factors.instantiate(f["expr"], c))) for c in frames}).where(M)
            ranks[f["factor_id"]] = s.rank(axis=1, pct=True).stack()
        except Exception:
            pass
    facs = []
    for i, t in enumerate(run["turns"]):
        rec = {"factor_id": f"{tag}-F{i + 1:02d}", "turn": i + 1, "llm_model": run["model"], "ok": t["ok"]}
        try:
            g = json.loads(t["response_text"])
        except (TypeError, ValueError):
            facs.append(rec | {"dsl_valid": False, "issue": "unparseable response"})
            continue
        rec |= {k: g.get(k) for k in FACTOR_SCHEMA["properties"]}
        rec["expr"] = g.get("factor_calculation", "")
        try:
            parsed = dsl.parse(paper_factors.instantiate(rec["expr"], "K000"))
            rec["dsl_valid"], rec["max_window"] = True, parsed.max_window
        except Exception as e:
            facs.append(rec | {"dsl_valid": False, "issue": f"DSL: {str(e)[:120]}"})
            continue
        used = set(re.findall(r"\b(cl|op|hi|lo|vol|amt|ret|rng|spot|basis|prem|oi|cl2|px|cumret)\(", rec["expr"]))
        rec["dsl_accessors_used"] = sorted(used)
        rec["uses_two_columns"] = len(used - {"px"}) >= 2
        rec["python_code_flags"] = [k for k in FORBIDDEN_PY if k in (g.get("python_code") or "")]
        sc = pd.DataFrame({c: ev.eval(dsl.parse(paper_factors.instantiate(rec["expr"], c))) for c in frames})
        v = sc.where(M)
        per = v.notna().sum(axis=1)
        rec["missing_rate_eligible"] = round(float(1 - v.notna().sum().sum() / max(M.sum().sum(), 1)), 4)
        rec["coverage_median_series"] = float(per[per > 0].median()) if (per > 0).any() else 0.0
        rec["inf_values"] = int(np.isinf(sc.to_numpy(float)).sum())
        try:
            sc2 = pd.DataFrame({c: ev2.eval(dsl.parse(paper_factors.instantiate(rec["expr"], c))) for c in frames if not trunc[c].empty})
            a = sc.loc[sc2.index, sc2.columns]
            leak = bool((((a - sc2).abs() > 1e-9 * (1 + a.abs())) & a.notna() & sc2.notna()).any().any())
            rec["lookahead_prefix_test"] = "FAIL" if leak else "PASS"
        except Exception as e:
            rec["lookahead_prefix_test"] = f"ERROR {str(e)[:60]}"
        rk = v.rank(axis=1, pct=True).stack()
        best, bestc = None, 0.0
        for fid, other in ranks.items():
            j = pd.concat([rk, other], axis=1, join="inner").dropna()
            if len(j) > 500:
                cc = abs(j.iloc[:, 0].corr(j.iloc[:, 1]))
                if cc > bestc:
                    best, bestc = fid, cc
        rec["max_abs_rank_corr_existing"], rec["most_similar_existing"] = round(float(bestc), 3), best
        rec["duplicate_of_existing"] = bool(bestc > 0.95)
        ranks[rec["factor_id"]] = rk
        facs.append(rec)
    # duplicates among the pilot factors themselves
    for f in facs:
        if not f.get("dsl_valid"):
            continue
        sims = []
        for g in facs:
            if g is f or not g.get("dsl_valid") or g["factor_id"] not in ranks:
                continue
            j = pd.concat([ranks[f["factor_id"]], ranks[g["factor_id"]]], axis=1, join="inner").dropna()
            if len(j) > 500:
                sims.append((round(abs(float(j.iloc[:, 0].corr(j.iloc[:, 1]))), 3), g["factor_id"]))
        f["max_abs_rank_corr_pilot"] = max(sims)[0] if sims else None
        f["technically_valid"] = bool(f["dsl_valid"] and f["uses_two_columns"] and f["lookahead_prefix_test"] == "PASS"
                                      and not f["python_code_flags"] and f["missing_rate_eligible"] < 0.5 and not f["duplicate_of_existing"])
    out = {"generated_at": now_kst_iso(), "arm": tag, "model": run["model"], "pilot_cost_usd": run["pilot_cost_usd"],
           "budget_after": run["budget_after"], "n_turns": len(run["turns"]), "factors": facs,
           "selection_note": "no factor was selected or dropped on returns; the prompt was not changed after any result"}
    write_json(OUTD / "pilot_factors.json", out)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["generate", "validate", "budget"])
    ap.add_argument("--n", type=int, default=5)
    ap.add_argument("--extended", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "budget":
        print(spent())
    elif a.cmd == "generate":
        r = generate(a.n, a.extended)
        print({k: r[k] for k in ("pilot_cost_usd", "budget_after")}, r.get("stopped"))
    else:
        v = validate()
        for f in v["factors"]:
            print({k: f.get(k) for k in ("factor_id", "factor_name", "dsl_valid", "technically_valid", "missing_rate_eligible",
                                         "coverage_median_series", "lookahead_prefix_test", "max_abs_rank_corr_existing", "most_similar_existing")})


if __name__ == "__main__":
    main()
