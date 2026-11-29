"""Rebuild machine-generated report artifacts from logs (idempotent).

Writes:
  reports/metrics.json                  all programmatic metrics (evaluation.metrics.compute)
  reports/GENERATED_TABLES.md           tables used by REPLAY_REPORT / AGENT_COMPARISON_REPORT
  LLM_COST_LEDGER.json                  summary of database/llm_cost_ledger.jsonl (+ dev smoke ledger)
  DATA_MANIFEST.json                    data sources, hashes, re-collection commands (no raw data in git)
"""
from __future__ import annotations

import json

from ..settings import CONFIGS, MARKET_RAW, REPORTS, ROOT, iso, league_config, load_json, write_json
from ..llm.provider import CostLedger
from .metrics import compute


def _fmt(x, n=2):
    return "-" if x is None else (f"{x:,.{n}f}" if isinstance(x, (int, float)) else str(x))


def tables(m: dict) -> str:
    out = ["# Generated tables (do not edit; `python -m ai_futures_league.league_manager report`)", "",
           f"Generated: {iso()}", "", "## Per generation x league", "",
           "| Gen | Day | Mode | League | Net PnL | Gross | Fees | Trades | Win rate | Max DD (agent max) | Decisions | NO_TRADE/HOLD share | Rejection rate | Entry rejection | Fallbacks | Reservation success | Competitor-msg cite rate | Memory-cite rate | Strategy entropy |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for g in m["per_generation"]:
        out.append(f"| {g['generation']} | {g['day']} | {g['mode']} | {g['league']} | {_fmt(g['net_pnl'])} | {_fmt(g['gross_pnl'])} | "
                   f"{_fmt(g['fees'])} | {g['trades']} | {_fmt(g['win_rate'], 3)} | {_fmt(g['max_drawdown'])} | {g['decisions']} | "
                   f"{_fmt(g['no_trade_share'], 3)} | {_fmt(g['rejection_rate'], 3)} | {_fmt(g['entry_rejection_rate'], 3)} | "
                   f"{g['fallbacks']} | {_fmt(g['reservation_success_rate'], 3)} | {_fmt(g['competitor_info_use_rate'], 3)} | "
                   f"{_fmt(g['memory_use_rate'], 3)} | {_fmt(g['strategy_entropy_bits'], 3)} |")
    out += ["", "## Per agent per generation", "",
            "| Gen | Agent | League | Net PnL | Gross | Fees | Trades | Entries | Rejected | Fallbacks | Messages | Memory refs used | Actions |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for g in m["per_generation"]:
        for a, s in g["agents"].items():
            out.append(f"| {g['generation']} | {a} | {s['league']} | {_fmt(s['net_pnl'])} | {_fmt(s['gross_pnl'])} | {_fmt(s['fees'])} | "
                       f"{s['trades']} | {s['entries']} | {s['rejected']} | {s['fallbacks']} | {s['messages']} | "
                       f"{s['used_memory_refs']} | {json.dumps(s['actions'])} |")
    out += ["", "## League totals", "", "| Mode | League | Generations | Net PnL | Gross | Fees | Trades |", "|---|---|---|---|---|---|---|"]
    for t in m["league_totals"]:
        out.append(f"| {t['mode']} | {t['league']} | {t['generations']} | {_fmt(t['net_pnl'])} | {_fmt(t['gross_pnl'])} | {_fmt(t['fees'])} | {t['trades']} |")
    out += ["", "## Memory League minus No-Memory League (net PnL, per generation)", "", "| Gen | Day | Mode | M - N | Comparable | Note |", "|---|---|---|---|---|---|"]
    for d in m["m_minus_n"]:
        out.append(f"| {d['generation']} | {d['day']} | {d['mode']} | {_fmt(d['m_minus_n_net'])} | {d['comparable']} | {d['note']} |")
    out += ["", "## Repeated mistakes (across generations)", "", "| Agent | League | Repeat losing setup / entries | Repeat rejection reason / rejections |", "|---|---|---|---|"]
    for a, r in m["repeats"].items():
        out.append(f"| {a} | {r['league']} | {r['repeat_losing_setup']}/{r['entries']} ({_fmt(r['repeat_loss_rate'], 3)}) | "
                   f"{r['repeat_rejection']}/{r['rejections']} ({_fmt(r['repeat_rejection_rate'], 3)}) |")
    out += ["", "## Memory versions", "", "| Agent | Gen | Status | Tokens | Items | Added | Modified | Deleted | Kept | Refs (valid/total) | Outcome claims consistent/checked | Absolute phrasing | Flags |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for a, ms in m["memory"].items():
        for v in ms["versions"]:
            fc = v["fact_check"]
            out.append(f"| {a} | {v['generation']} | {v['status']} | {v['tokens']} | {v['items']} | {_fmt(v['added'], 0)} | "
                       f"{_fmt(v['modified'], 0)} | {_fmt(v['deleted'], 0)} | {_fmt(v['kept'], 0)} | {fc['valid_references']}/{fc['references']} | "
                       f"{fc['outcome_claims_consistent']}/{fc['outcome_claims_checked']} | {v['absolute_rule_phrasing']} | "
                       f"{'; '.join(v['flags'] or [])[:80]} |")
    out += ["", m["statistics_note"], ""]
    return "\n".join(out)


def data_manifest() -> dict:
    cfg = league_config()
    rep = MARKET_RAW / "replay" / "_manifest.json"
    checks = sorted((REPORTS / "nh_checks").glob("*.json"))
    return {
        "generated_at": iso(),
        "policy": "Raw NH market data and NH DEMO order ledgers are NOT committed (git-ignored under market_data/raw/ and runtime/). "
                  "Derived research logs (agent decisions, virtual trades, snapshots used as model input) are committed.",
        "replay_bars": load_json(rep) if rep.exists() else "missing",
        "replay_days": cfg["replay"]["days"], "replay_date_rule": cfg["replay"]["date_rule"],
        "recollect": {
            "replay_bars": "NH DEMO REST /trade/v1/overseas/chart-minute (dcnt=5, cidx_yn=0) for MGCG27, MCLF27, MESZ26, MNQZ26, "
                           "MYMZ26, M2KZ26, paging back with nxt_key from the latest bar; or copy from the Futures Alpha Graph "
                           "worktree artifacts/data/min5/<symbol>.parquet (hashes above)",
            "master": "https://apidev.futures.co.kr/guide/master/cme_fut.mst.gz (public)",
            "nh_check": "python -m ai_futures_league.league_manager check",
        },
        "contracts": load_json(CONFIGS / "contracts.json"),
        "nh_readonly_checks": [c.name for c in checks],
        "live_data": "Live generation snapshots are stored in database/runs/live-*/market.jsonl (model inputs, derived).",
    }


def replicate_summary() -> dict:
    """Replay results of every replicate (r1 = main folder, r2.. = replicates/rN), same days/model/rules, other seeds."""
    bases = [("r1", ROOT)] + [(d.name, d) for d in sorted((ROOT / "replicates").glob("r*")) if d.is_dir()]
    rows, per = [], {}
    for name, b in bases:
        m = compute(b)
        per[name] = m
        for g in m["per_generation"]:
            if g["mode"] != "REPLAY":
                continue
            rows.append({"replicate": name, "generation": g["generation"], "day": g["day"], "league": g["league"],
                         "net_pnl": g["net_pnl"], "trades": g["trades"], "rejection_rate": g["rejection_rate"],
                         "no_trade_share": g["no_trade_share"], "memory_use_rate": g["memory_use_rate"],
                         "entry_rejection_rate": g["entry_rejection_rate"], "win_rate": g["win_rate"]})
    diffs = []
    for name in per:
        for gen in sorted({r["generation"] for r in rows if r["replicate"] == name}):
            m_ = next((r for r in rows if r["replicate"] == name and r["generation"] == gen and r["league"] == "M"), None)
            n_ = next((r for r in rows if r["replicate"] == name and r["generation"] == gen and r["league"] == "N"), None)
            if m_ and n_:
                diffs.append({"replicate": name, "generation": gen, "m_minus_n": round(m_["net_pnl"] - n_["net_pnl"], 2),
                              "m_trades": m_["trades"], "n_trades": n_["trades"],
                              "m_entry_rej": m_["entry_rejection_rate"], "n_entry_rej": n_["entry_rejection_rate"]})
    comparable = [d for d in diffs if d["generation"] >= 2]
    return {"rows": rows, "m_minus_n": diffs,
            "comparable_cells": len(comparable),
            "m_better_cells": sum(1 for d in comparable if d["m_minus_n"] > 0),
            "n_better_cells": sum(1 for d in comparable if d["m_minus_n"] < 0),
            "tied_cells": sum(1 for d in comparable if d["m_minus_n"] == 0),
            "note": "cells = (replicate, generation >= 2). Descriptive count only; not a significance test."}


def replicate_tables(rs: dict) -> str:
    out = ["", "## Replay replicates (r1 main, r2/r3 independent seeds)", "",
           "| Replicate | Gen | Day | League | Net PnL | Trades | Win rate | Entry rejection | NO_TRADE/HOLD share | Memory-cite rate |",
           "|---|---|---|---|---|---|---|---|---|---|"]
    for r in rs["rows"]:
        out.append(f"| {r['replicate']} | {r['generation']} | {r['day']} | {r['league']} | {_fmt(r['net_pnl'])} | {r['trades']} | "
                   f"{_fmt(r['win_rate'], 3)} | {_fmt(r['entry_rejection_rate'], 3)} | {_fmt(r['no_trade_share'], 3)} | {_fmt(r['memory_use_rate'], 3)} |")
    out += ["", "| Replicate | Gen | M − N net | M trades | N trades | M entry rej. | N entry rej. |", "|---|---|---|---|---|---|---|"]
    for d in rs["m_minus_n"]:
        out.append(f"| {d['replicate']} | {d['generation']} | {_fmt(d['m_minus_n'])} | {d['m_trades']} | {d['n_trades']} | "
                   f"{_fmt(d['m_entry_rej'], 3)} | {_fmt(d['n_entry_rej'], 3)} |")
    out += ["", f"Comparable cells (generation ≥ 2): {rs['comparable_cells']} — M better {rs['m_better_cells']}, "
                f"N better {rs['n_better_cells']}, tied {rs['tied_cells']}. {rs['note']}", ""]
    return "\n".join(out)


def build_all() -> dict:
    m = compute(ROOT)
    write_json(REPORTS / "metrics.json", m)
    rs = replicate_summary()
    write_json(REPORTS / "replicates.json", rs)
    (REPORTS / "GENERATED_TABLES.md").write_text(tables(m) + replicate_tables(rs), encoding="utf-8")
    led = CostLedger(ROOT / "database" / "llm_cost_ledger.jsonl")
    reps = {d.name: CostLedger(d / "database" / "llm_cost_ledger.jsonl").summary()
            for d in sorted((ROOT / "replicates").glob("r*")) if d.is_dir()}
    devs = {f.name: CostLedger(f).summary() for f in sorted((ROOT / "database" / "dev").glob("*ledger*.jsonl"))}
    policy = load_json(CONFIGS / "llm_policy.json")
    ledger = {"generated_at": iso(), "policy": policy, "experiment_calls": led.summary(),
              "replicate_calls": reps, "development_and_discarded_calls": devs,
              "external_paid_api_cost_usd": 0.0,
              "note": "All project LLM calls used the local Qwen3-8B (Ollama). Claude Code development usage is not "
                      "part of this ledger. Raw per-call records: database/llm_cost_ledger.jsonl."}
    write_json(ROOT / "LLM_COST_LEDGER.json", ledger)
    write_json(ROOT / "DATA_MANIFEST.json", data_manifest())
    return {"metrics": "reports/metrics.json", "tables": "reports/GENERATED_TABLES.md",
            "ledger_calls": ledger["experiment_calls"]["calls"], "generations": len({g["generation"] for g in m["per_generation"]})}
