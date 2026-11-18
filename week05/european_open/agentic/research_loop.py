"""AlphaTrend-style multi-round research loop on real, verified Train data.

HYPOTHESIS -> CANDIDATE_SCHEMA -> SIGNAL_VALIDATION -> TRAIN_BACKTEST -> CRITIQUE
(-> next HYPOTHESIS round with Train-only feedback) -> VALIDATION_VETO -> SYNTHESIS
-> HOLDOUT_ONCE.

* The model only ever sees Train statistics (``build_train_context``) and Train
  backtest feedback on its own earlier candidates. Validation/Test returns, dates
  and prices are never in a prompt.
* The model proposes; the Quant engine decides. Selection is Train-only, the
  Validation split can only veto, and Test is opened at most once per dataset hash
  across ALL output folders (append-only registry, not per-folder ledger).
* The fixed pre-registered cohort and the LLM cohort get the same candidate budget
  and are scored on identical sessions, costs and fill rules.
* ``model_fn`` is injectable: production uses ``research_agent.call_model`` (real
  provider call); tests use a fake that is labelled as such in the registry.

No orders, no NH calls.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import statistics
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from week05.european_open.core import BASELINE, Costs, read_bars, read_sessions, run_proposal
from week05.european_open.research_agent import call_model, preregistered
from week05.european_open.run_research import build_train_context, screened_sessions, split, summary
from week05.european_open.market_data.qualify import atomic_write_text, sha256_file

UTC = timezone.utc
NODES = ("HYPOTHESIS", "CANDIDATE_SCHEMA", "SIGNAL_VALIDATION", "TRAIN_BACKTEST", "CRITIQUE",
         "VALIDATION_VETO", "SYNTHESIS", "HOLDOUT_ONCE")
MIN_TRAIN_SESSIONS_FOR_MODEL = 30
FINAL_MINIMUMS = (60, 30, 30)
MIN_TRAIN_TRADES = 5
MAX_DAILY_CORRELATION = 0.9
BASE_COSTS = Costs(1.0, 2.0, 1.0)
STRESS_COSTS = Costs(2.0, 4.0, 2.0)


def _sha(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


class Registry:
    """Append-only JSONL experiment registry shared by every run on this machine."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def entries(self):
        if not self.path.exists():
            return []
        return [json.loads(x) for x in self.path.read_text(encoding="utf-8").splitlines() if x.strip()]

    def record(self, run_id, node, payload):
        if node not in NODES and node not in ("RUN_START", "RUN_END", "GATE"):
            raise ValueError("UNKNOWN_NODE")
        entry = {"ts": datetime.now(UTC).isoformat(), "run_id": run_id, "node": node,
                 "payload_sha256": _sha(payload), "payload": payload}
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
            f.flush()
            os.fsync(f.fileno())
        return entry

    def holdout_consumed(self, data_sha):
        return any(e["node"] == "HOLDOUT_ONCE" and e["payload"].get("consumed")
                   and e["payload"].get("data_sha256") == data_sha for e in self.entries())


def correlation(a, b):
    days = sorted(set(a) & set(b))
    x = [a[d] for d in days]
    y = [b[d] for d in days]
    if len(days) < 5 or statistics.pstdev(x) == 0 or statistics.pstdev(y) == 0:
        return 0.0
    mx, my = statistics.mean(x), statistics.mean(y)
    cov = sum((i - mx) * (j - my) for i, j in zip(x, y)) / len(days)
    return cov / (statistics.pstdev(x) * statistics.pstdev(y))


def train_feedback(p, tr, tr_stress, verdict):
    """Train-only digest shown to the model in the next round."""
    return {"candidate_id": p.id(), "params": {k: v for k, v in asdict(p).items() if k not in ("hypothesis", "falsifier")},
            "train_trades": tr["trade_count"], "train_net_usd_base_cost": tr["net_usd"],
            "train_net_usd_2x_cost": tr_stress["net_usd"], "train_win_rate": tr["win_rate"],
            "train_paired_delta_vs_baseline_usd": tr["paired_baseline_delta_usd"], "quant_verdict": verdict}


def validation_veto(va, va_stress, tr):
    reasons = []
    if tr["net_usd"] <= 0:
        reasons.append("TRAIN_NET_NOT_POSITIVE_AFTER_COST")
    if va["trade_count"] < 10:
        reasons.append("VALIDATION_TRADES_LT_10")
    if va["paired_baseline_delta_usd"] <= 0:
        reasons.append("VALIDATION_NOT_BETTER_THAN_B1")
    ci = va["paired_delta_mean_95ci"]
    if ci is None or ci[0] <= 0:
        reasons.append("VALIDATION_CI_INCLUDES_ZERO")
    if va["net_usd"] <= 0:
        reasons.append("VALIDATION_NET_NOT_POSITIVE")
    if va_stress["net_usd"] <= 0:
        reasons.append("VALIDATION_2X_COST_NOT_POSITIVE")
    return (not reasons), reasons


def run_loop(bars, sessions, model_fn, *, model_label, registry, data_sha, rounds=2,
             consume_test=False, run_id=None):
    run_id = run_id or datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    idx, eligible, rejected = screened_sessions(bars, sessions)
    registry.record(run_id, "RUN_START", {"data_sha256": data_sha, "model": model_label,
                                          "eligible": len(eligible), "rounds": rounds})
    if len(eligible) < 5:
        return {"status": "BLOCKED_NO_ELIGIBLE_DATA", "llm_calls": 0, "orders_sent": 0}
    sets = split(eligible)
    counts = {k: len(v) for k, v in sets.items()}
    if counts["train"] < MIN_TRAIN_SESSIONS_FOR_MODEL:
        registry.record(run_id, "GATE", {"blocked": "TRAIN_LT_30", "counts": counts})
        return {"status": "BLOCKED_TRAIN_LT_30_NO_MODEL_CALLS", "split_counts": counts, "llm_calls": 0, "orders_sent": 0}
    context = build_train_context(idx, sets["train"], BASE_COSTS)
    btrain = run_proposal(sets["train"], idx, BASELINE, BASE_COSTS)
    btrain_s = run_proposal(sets["train"], idx, BASELINE, STRESS_COSTS)
    fixed = preregistered()
    seen = {BASELINE.id()} | {p.id() for p in fixed}
    pool, rejected_c, feedback, audits = [], [], [], []
    reproposed_rejected = 0
    for r in range(rounds):
        ctx = dict(context)
        if feedback:
            ctx["prior_rounds_train_only_feedback"] = feedback
            ctx["instruction"] = ("Quant verdicts above are TRAIN-ONLY. Candidates rejected by Quant must not be "
                                  "re-proposed; propose structurally different variants or fewer candidates.")
        proposals, audit = model_fn(ctx, r)
        audits.append(audit)
        registry.record(run_id, "HYPOTHESIS", {"round": r, "request_sha256": audit.get("request_sha256"),
                                               "response_sha256": audit.get("response_sha256"),
                                               "provider": audit.get("provider"), "model": audit.get("model"),
                                               "usage": audit.get("usage"),
                                               "hypotheses": [p.hypothesis for p in proposals]})
        registry.record(run_id, "CANDIDATE_SCHEMA", {"round": r, "ids": [p.id() for p in proposals],
                                                     "proposals": [asdict(p) for p in proposals]})
        for p in proposals:
            if p.id() in {x["candidate_id"] for x in rejected_c}:
                reproposed_rejected += 1
            if p.id() in seen:
                registry.record(run_id, "SIGNAL_VALIDATION", {"id": p.id(), "verdict": "DUPLICATE_OR_PREREGISTERED"})
                continue
            seen.add(p.id())
            tr_res = run_proposal(sets["train"], idx, p, BASE_COSTS)
            tr_s_res = run_proposal(sets["train"], idx, p, STRESS_COSTS)
            tr = summary(tr_res, btrain)
            tr_s = summary(tr_s_res, btrain_s)
            verdict = "KEEP"
            if tr["trade_count"] < MIN_TRAIN_TRADES:
                verdict = "REJECT_TOO_FEW_TRAIN_SIGNALS"
            else:
                for q in pool:
                    if correlation(tr_res["daily_net_usd"], q["train_daily"]) > MAX_DAILY_CORRELATION:
                        verdict = "REJECT_REDUNDANT_WITH_" + q["proposal"].id()
                        break
            registry.record(run_id, "SIGNAL_VALIDATION", {"id": p.id(), "verdict": verdict})
            registry.record(run_id, "TRAIN_BACKTEST", {"id": p.id(), "train_base": {k: tr[k] for k in ("trade_count", "net_usd", "win_rate", "paired_baseline_delta_usd", "mdd_usd")},
                                                       "train_2x": {k: tr_s[k] for k in ("trade_count", "net_usd")}})
            if verdict == "KEEP" and tr["net_usd"] <= 0:
                verdict = "KEEP_FOR_BUDGET_BUT_TRAIN_NEGATIVE"
            fb = train_feedback(p, tr, tr_s, verdict)
            feedback.append(fb)
            registry.record(run_id, "CRITIQUE", fb)
            if verdict.startswith("REJECT"):
                rejected_c.append(fb)
                continue
            pool.append({"proposal": p, "train": tr, "train_daily": tr_res["daily_net_usd"], "round": r})
    if not pool:
        out = {"status": "NO_GO_NO_VIABLE_LLM_CANDIDATES", "split_counts": counts, "llm_calls": len(audits),
               "rejected": rejected_c, "orders_sent": 0, "oos_consumed": False}
        registry.record(run_id, "SYNTHESIS", out)
        return out
    budget = min(4, len(pool), len(fixed))
    cohorts = {"PREREGISTERED_FIXED": fixed[:budget], "ACTUAL_LLM_PROPOSED": [c["proposal"] for c in pool[:budget]]}
    bval = run_proposal(sets["validation"], idx, BASELINE, BASE_COSTS)
    bval_s = run_proposal(sets["validation"], idx, BASELINE, STRESS_COSTS)
    cohort_reports = {}
    for name, props in cohorts.items():
        scored = []
        for p in props:
            tr = summary(run_proposal(sets["train"], idx, p, BASE_COSTS), btrain)
            scored.append((tr["paired_baseline_delta_usd"], p.id(), p, tr))
        scored.sort(key=lambda x: (-x[0], x[1]))
        _, pid, champ, tr = scored[0]   # TRAIN-ONLY selection; runner-ups never promoted by validation
        va = summary(run_proposal(sets["validation"], idx, champ, BASE_COSTS), bval)
        va_s = summary(run_proposal(sets["validation"], idx, champ, STRESS_COSTS), bval_s)
        ok, why = validation_veto(va, va_s, tr)
        cohort_reports[name] = {
            "candidate_ids": [x[1] for x in scored], "train_selected_id": pid,
            "train_selected_params": asdict(champ),
            "train": {k: tr[k] for k in ("eligible_sessions", "trade_count", "net_usd", "mean_session_usd", "win_rate", "mdd_usd", "paired_baseline_delta_usd")},
            "validation": {k: va[k] for k in ("eligible_sessions", "trade_count", "net_usd", "mean_session_usd", "win_rate", "mdd_usd", "paired_baseline_delta_usd", "paired_delta_mean_95ci")},
            "validation_2x_cost_net_usd": va_s["net_usd"],
            "validation_pass": ok, "veto_reasons": why}
        registry.record(run_id, "VALIDATION_VETO", {"cohort": name, "id": pid, "pass": ok, "reasons": why})
    final_ok = (counts["train"] >= FINAL_MINIMUMS[0] and counts["validation"] >= FINAL_MINIMUMS[1]
                and counts["test"] >= FINAL_MINIMUMS[2])
    any_pass = any(c["validation_pass"] for c in cohort_reports.values())
    synthesis = {
        "status": "NO_GO_VALIDATION_VETO" if not any_pass else ("RESEARCH_CANDIDATE_TEST_SEALED" if final_ok else "NO_GO_SAMPLE_BELOW_60_30_30"),
        "split_counts": counts, "matched_candidate_budget": budget,
        "cohorts": cohort_reports, "llm_calls": len(audits), "model": model_label,
        "rounds": rounds, "reproposed_rejected_candidates": reproposed_rejected,
        "rejected_in_signal_validation": rejected_c,
        "comparison_note": "Same validation sessions, costs, fill rule and candidate budget; validation is the only OOS scored. "
                           "Budget parity does not equalise prior knowledge or search cost.",
        "orders_sent": 0, "oos_consumed": False, "holdout": "SEALED"}
    registry.record(run_id, "SYNTHESIS", {k: v for k, v in synthesis.items() if k != "cohorts"})
    holdout = {"consumed": False, "data_sha256": data_sha, "reason": None}
    if not consume_test:
        holdout["reason"] = "NOT_REQUESTED"
    elif not final_ok:
        holdout["reason"] = "DENIED_SAMPLE_BELOW_60_30_30"
    elif not any_pass:
        holdout["reason"] = "DENIED_VALIDATION_VETO"
    elif registry.holdout_consumed(data_sha):
        holdout["reason"] = "DENIED_ALREADY_CONSUMED_FOR_THIS_DATA_SHA"
    else:
        # Only the validation-passing, train-selected champions; computed exactly once.
        holdout.update(consumed=True, reason="CONSUMED_ONCE")
        registry.record(run_id, "HOLDOUT_ONCE", dict(holdout, ids=[c["train_selected_id"] for c in cohort_reports.values() if c["validation_pass"]]))
        btest = run_proposal(sets["test"], idx, BASELINE, BASE_COSTS)
        for name, c in cohort_reports.items():
            if c["validation_pass"]:
                champ = next(p for p in cohorts[name] if p.id() == c["train_selected_id"])
                c["test_once"] = summary(run_proposal(sets["test"], idx, champ, BASE_COSTS), btest)
        synthesis["oos_consumed"] = True
        synthesis["holdout"] = "CONSUMED_ONCE"
    if not holdout["consumed"]:
        registry.record(run_id, "HOLDOUT_ONCE", holdout)
    synthesis["holdout_decision"] = holdout
    synthesis["model_audit"] = audits
    registry.record(run_id, "RUN_END", {"status": synthesis["status"]})
    return synthesis


def anthropic_model_fn(model):
    def fn(ctx, r):
        return call_model("anthropic", ctx, r, model)
    return fn


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--bars", type=Path, required=True)
    p.add_argument("--sessions", type=Path, required=True)
    p.add_argument("--provider", choices=("anthropic", "openai"), required=True)
    p.add_argument("--model")
    p.add_argument("--rounds", type=int, default=2)
    p.add_argument("--registry", type=Path, default=Path("week05/european_open/runtime/experiment_registry.jsonl"))
    p.add_argument("--out", type=Path, default=Path("week05/european_open/results/research_loop"))
    p.add_argument("--consume-test-once", action="store_true")
    args = p.parse_args(argv)
    if not 1 <= args.rounds <= 3:
        raise ValueError("ROUNDS_1_TO_3")
    data_sha = _sha([sha256_file(args.bars), sha256_file(args.sessions)])
    model = args.model or os.environ.get(args.provider.upper() + "_MODEL")
    fn = (lambda ctx, r: call_model(args.provider, ctx, r, model))
    result = run_loop(read_bars(args.bars), read_sessions(args.sessions), fn, model_label=f"{args.provider}:{model}",
                      registry=Registry(args.registry), data_sha=data_sha, rounds=args.rounds,
                      consume_test=args.consume_test_once)
    result["inputs"] = {"bars_sha256": sha256_file(args.bars), "sessions_sha256": sha256_file(args.sessions),
                        "registry": str(args.registry)}
    atomic_write_text(args.out / "research_loop_report.json", json.dumps(result, indent=2, ensure_ascii=False, default=str))
    print(json.dumps({"status": result["status"], "llm_calls": result.get("llm_calls"), "orders_sent": 0}))
    return result


if __name__ == "__main__":
    main()
