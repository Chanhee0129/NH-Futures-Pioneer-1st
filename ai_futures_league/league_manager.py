"""AI Futures League command line.

    python -m ai_futures_league.league_manager <command> [options]

Commands
  check          full environment check (config, credentials path, local LLM, NH read-only, clock, disk, ports)
  replay         historical replay generation(s) on real NH bars (virtual accounts only)
  memory-status  list memory versions and validation status per agent
  web            start the website (default http://127.0.0.1:8793)
  live           live-market generation (NH DEMO market data, virtual fills); --demo also mirrors the designated
                 agent to NH DEMO orders IF a valid approval for today exists (see approve-demo)
  approve-demo   write today's DEMO execution approval (typed confirmation phrase required)
  status         risk / approval / NH account status (read-only)
  stop | resume  create / remove runtime/STOP (blocks all new entries)
  kill           create runtime/KILL (stops the live loop; positions are then flattened by the loop or manually)
  report         rebuild evaluation reports from all completed runs
  offline-test   run one generation with the scripted offline provider in a temp folder (no LLM, no NH)
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from .settings import KST, ROOT, RUNTIME, config_hash, iso, league_config, load_json, now_kst, write_json


def _out(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2, default=str))


def _gate(cfg, run_id, provider=None, base: Path | None = None):
    from .llm.provider import CallGate, CostLedger, make_provider
    ledger = CostLedger((base or ROOT) / "database" / "llm_cost_ledger.jsonl")
    p = provider or make_provider(cfg["model"], ledger)
    return CallGate(p, ledger, cfg["budget"], run_id)


def replay_contracts(cfg) -> dict:
    """Contract per root for replay = the contract that the frozen roll rule selects (verified by the NH check)."""
    return load_json(ROOT / "configs" / "contracts.json")["contracts"]


def generations_index(base: Path) -> list[dict]:
    out = []
    runs = base / "database" / "runs"
    if runs.exists():
        for d in sorted(runs.iterdir()):
            s = d / "summary.json"
            if s.exists():
                j = load_json(s)
                out.append({"run_id": j["run_id"], "generation": j["generation"], "day": j["day"], "mode": j["mode"]})
    return sorted(out, key=lambda x: x["generation"])


def next_generation(base: Path) -> int:
    idx = generations_index(base)
    return (max(x["generation"] for x in idx) + 1) if idx else 1


def cmd_replay(args):
    from .league.runner import GenerationRunner
    from .market_data.snapshot import ReplaySource
    cfg = league_config()
    base = Path(args.base) if args.base else ROOT
    seed_tag = None
    if args.replicate and args.replicate > 1:
        base = ROOT / "replicates" / f"r{args.replicate}"
        seed_tag = f"{cfg['experiment_id']}-r{args.replicate}"
    days = [args.day] if args.day else cfg["replay"]["days"]
    market = ReplaySource(replay_contracts(cfg), cfg=cfg)
    results = []
    for day in days:
        avail = market.day_has_window(day)
        if any(v < 30 for v in avail.values()):
            print(f"[replay] {day}: insufficient window bars {avail}; skipped (no synthetic data)")
            continue
        gen = args.generation or next_generation(base)
        run_id = f"replay-g{gen:03d}-{day.replace('-', '')}"
        print(f"[replay] generation {gen} day {day} run {run_id}")
        runner = GenerationRunner(base=base, cfg=cfg, generation=gen, day=day, mode="REPLAY", market=market,
                                  gate=_gate(cfg, run_id, base=base), workers=args.workers, seed_tag=seed_tag)
        s = runner.run(update_memory=not args.skip_memory)
        results.append({"run_id": s["run_id"], "leagues": s["leagues"], "memory": s.get("memory"),
                        "errors": s["errors"], "elapsed_s": s["elapsed_s"]})
        print(json.dumps(results[-1], ensure_ascii=False, default=str)[:1500])
        args.generation = None
    return results


def cmd_offline_test(args):
    from .league.runner import GenerationRunner
    from .llm.provider import ScriptedProvider
    from .market_data.snapshot import ReplaySource
    from .tests_support import scripted_policy
    cfg = league_config()
    tmp = Path(tempfile.mkdtemp(prefix="afl_offline_"))
    market = ReplaySource(replay_contracts(cfg), cfg=cfg)
    out = []
    for g, day in enumerate(cfg["replay"]["days"][:2], start=1):
        run_id = f"replay-g{g:03d}-{day.replace('-', '')}"
        from .llm.provider import CallGate, CostLedger
        gate = CallGate(ScriptedProvider(scripted_policy), CostLedger(tmp / "ledger.jsonl"), cfg["budget"], run_id)
        s = GenerationRunner(base=tmp, cfg=cfg, generation=g, day=day, mode="REPLAY", market=market, gate=gate).run()
        out.append({"run_id": s["run_id"], "leagues": s["leagues"], "memory": s["memory"]})
    _out({"offline_base": str(tmp), "results": out})
    if not args.keep:
        shutil.rmtree(tmp, ignore_errors=True)


def cmd_memory_status(args):
    from .league.memory import MemoryStore
    cfg = league_config()
    rows = []
    for a in cfg["agents"]:
        st = MemoryStore(ROOT, a["id"], a["league"], cfg)
        for v in st.versions():
            m = v["meta"]
            rows.append({"agent": a["id"], "gen": v["generation"], "status": m.get("validation_status"),
                         "tokens": m.get("token_count"), "inherited_next": m.get("inherited_by_next_generation"),
                         "flags": (m.get("validation") or {}).get("flags")})
    _out(rows)


def cmd_web(args):
    import uvicorn
    from .web.server import create_app
    uvicorn.run(create_app(), host="127.0.0.1", port=args.port, log_level="warning")


def cmd_check(args):
    from .ops.checks import full_check
    res = full_check(nh=not args.no_nh, llm=not args.no_llm)
    _out(res)
    return 0 if res["overall"] in ("READY", "READY_VIRTUAL_ONLY") else 1


def cmd_live(args):
    from .ops.live import run_live
    return run_live(date=args.date, demo=args.demo, allow_other_date=args.allow_other_date, workers=args.workers,
                    rehearsal=args.rehearsal)


def cmd_approve(args):
    from .execution.approval import write_approval
    from .execution.nh_client import NHDemoClient
    cfg = league_config()
    tag = NHDemoClient().account_tag
    p = write_approval(date=args.date, account_tag=tag, agent=args.agent, max_contracts=args.max_contracts,
                       daily_loss_usd=args.daily_loss, window=args.window, no_new_entry=args.no_new_entry,
                       flatten=args.flatten, confirm=args.confirm, cfg=cfg)
    _out({"approval_written": str(p.relative_to(ROOT)), "config_hash": config_hash(cfg), "account_tag": tag})


def cmd_status(args):
    from .ops.checks import status
    _out(status(nh=not args.no_nh))


def cmd_flag(args, name, create):
    p = RUNTIME / name
    RUNTIME.mkdir(parents=True, exist_ok=True)
    if create:
        p.write_text(iso() + " " + (args.reason or "manual") + "\n", encoding="utf-8")
    elif p.exists():
        p.unlink()
    _out({name: p.exists(), "path": str(p.relative_to(ROOT))})


def cmd_freeze(args):
    """Record hashes of everything that defines the protocol (config, prompts, code) before a live session."""
    import hashlib
    import subprocess
    from .settings import REPORTS, sha256_bytes
    cfg = league_config()
    files = sorted([*(ROOT / "prompts").glob("*.md"), *(ROOT / "configs").glob("league.json"),
                    *(ROOT / "configs").glob("contracts.json"), *(ROOT / "configs").glob("llm_policy.json"),
                    *[f for f in ROOT.rglob("*.py") if ".venv" not in f.parts and "tests" not in f.parts]])
    rec = {"frozen_at": iso(), "config_sha16": config_hash(cfg), "experiment_id": cfg["experiment_id"],
           "prompt_versions": cfg["prompt_versions"], "model": cfg["model"]["name"],
           "git_head": subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip(),
           "hash_rule": "sha256 of file bytes with CRLF normalized to LF (first 16 hex)",
           "files": {str(f.relative_to(ROOT)).replace("\\", "/"): sha256_bytes(f.read_bytes().replace(b"\r\n", b"\n"))[:16]
                     for f in files}}
    write_json(REPORTS / "protocol_freeze.json", rec)
    _out({k: rec[k] for k in ("frozen_at", "config_sha16", "prompt_versions", "git_head")} | {"files": len(rec["files"])})


def cmd_flatten_demo(args):
    """User-confirmed close of NH DEMO positions in the league universe (recovery after a crash).
    Needs today's approval and the approved window; otherwise close them manually in the NH app."""
    from .execution.approval import ApprovalError, ApprovalGate
    from .execution.nh_client import NHDemoClient
    if args.confirm != "FLATTEN DEMO POSITION":
        _out({"refused": "type exactly: --confirm \"FLATTEN DEMO POSITION\""}); return 2
    cfg = league_config()
    contracts = load_json(ROOT / "configs" / "contracts.json")["contracts"]
    c = NHDemoClient(); c.authenticate()
    gate = ApprovalGate(c.account_tag, cfg["nh_demo"]["designated_agent"], environment=c.environment, cfg=cfg)
    out = []
    for p in c.positions():
        if not p["qty"] or p["symbol"] not in contracts.values():
            if p["qty"]:
                out.append({"symbol": p["symbol"], "skipped": "not a league contract (never touched)"})
            continue
        side = "SHORT" if p["side"] == "LONG" else "LONG"
        try:
            permit = gate.permit(symbol=p["symbol"], side=side, qty=1, closing=True)
        except ApprovalError as e:
            out.append({"symbol": p["symbol"], "refused": str(e), "action": "close manually in the NH app"}); continue
        out.append({"symbol": p["symbol"], "result": c.send_order(permit, sym=p["symbol"], side=side, qty=1, closing=True)})
    _out({"results": out, "note": "ACK is not a fill; run status to confirm FLAT"})


def cmd_report(args):
    from .evaluation.report import build_all
    _out(build_all())


def main(argv=None):
    ap = argparse.ArgumentParser(prog="league_manager")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("check"); s.add_argument("--no-nh", action="store_true"); s.add_argument("--no-llm", action="store_true")
    s = sub.add_parser("replay"); s.add_argument("--day"); s.add_argument("--generation", type=int)
    s.add_argument("--skip-memory", action="store_true"); s.add_argument("--workers", type=int, default=3)
    s.add_argument("--base"); s.add_argument("--replicate", type=int, default=1,
                                             help="2,3,...: independent seed replicate stored under replicates/rN")
    s = sub.add_parser("offline-test"); s.add_argument("--keep", action="store_true")
    sub.add_parser("memory-status")
    s = sub.add_parser("web"); s.add_argument("--port", type=int, default=8793)
    s = sub.add_parser("live"); s.add_argument("--date", required=True); s.add_argument("--demo", action="store_true")
    s.add_argument("--allow-other-date", action="store_true"); s.add_argument("--workers", type=int, default=3)
    s.add_argument("--rehearsal", action="store_true", help="shifted 6x3-minute session in runtime/rehearsal (no DEMO)")
    s = sub.add_parser("approve-demo")
    s.add_argument("--date", required=True); s.add_argument("--agent", required=True)
    s.add_argument("--max-contracts", type=int, default=1); s.add_argument("--daily-loss", type=float, default=100)
    s.add_argument("--window", default="15:00-18:00"); s.add_argument("--no-new-entry", default="17:45")
    s.add_argument("--flatten", default="17:55"); s.add_argument("--confirm", required=True)
    s = sub.add_parser("status"); s.add_argument("--no-nh", action="store_true")
    for name in ("stop", "resume", "kill"):
        s = sub.add_parser(name); s.add_argument("--reason")
    sub.add_parser("report")
    sub.add_parser("freeze")
    s = sub.add_parser("flatten-demo"); s.add_argument("--confirm", required=True)
    args = ap.parse_args(argv)
    if args.cmd == "replay":
        cmd_replay(args)
    elif args.cmd == "offline-test":
        cmd_offline_test(args)
    elif args.cmd == "memory-status":
        cmd_memory_status(args)
    elif args.cmd == "web":
        cmd_web(args)
    elif args.cmd == "check":
        return cmd_check(args)
    elif args.cmd == "live":
        return cmd_live(args)
    elif args.cmd == "approve-demo":
        cmd_approve(args)
    elif args.cmd == "status":
        cmd_status(args)
    elif args.cmd == "stop":
        cmd_flag(args, "STOP", True)
    elif args.cmd == "resume":
        cmd_flag(args, "STOP", False)
    elif args.cmd == "kill":
        cmd_flag(args, "KILL", True)
    elif args.cmd == "report":
        cmd_report(args)
    elif args.cmd == "freeze":
        cmd_freeze(args)
    elif args.cmd == "flatten-demo":
        return cmd_flatten_demo(args)
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
