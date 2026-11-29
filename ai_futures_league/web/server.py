"""AI Futures League website (FastAPI, 127.0.0.1 only).

Reads only append-only .jsonl logs, memory files and summaries (never os.replace()-d state files while a runner
writes them). Live updates: Server-Sent Events tailing the active run's events.jsonl.
Controls that the web UI offers are SAFE-DIRECTION only (stop new entries, kill loop, request flatten with a typed
phrase). There is no endpoint that enables NH DEMO orders or writes an approval.
"""
from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from ..settings import CONFIGS, KST, REPORTS, ROOT, RUNTIME, config_hash, iso, league_config, load_json, now_kst

STATIC = Path(__file__).parent / "static"


def _jsonl(p: Path, limit: int | None = None) -> list[dict]:
    if not p.exists():
        return []
    lines = [x for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]
    if limit:
        lines = lines[-limit:]
    out = []
    for x in lines:
        try:
            out.append(json.loads(x))
        except json.JSONDecodeError:
            pass                                    # a line being written right now
    return out


def _last_line(p: Path) -> dict | None:
    if not p.exists():
        return None
    with p.open("rb") as f:
        f.seek(0, 2)
        size = f.tell()
        f.seek(max(0, size - 400_000))
        lines = [x for x in f.read().splitlines() if x.strip()]
    for raw in reversed(lines):
        try:
            return json.loads(raw.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
    return None


def create_app(base: Path | None = None) -> FastAPI:
    base = Path(base) if base else ROOT
    runs_dir = base / "database" / "runs"
    app = FastAPI(title="AI Futures League", docs_url=None, redoc_url=None)
    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    cfg = league_config()
    agents = [a["id"] for a in cfg["agents"]]
    league_of = {a["id"]: a["league"] for a in cfg["agents"]}

    def run_dirs() -> list[Path]:
        return sorted([d for d in runs_dir.iterdir() if d.is_dir()], key=lambda d: d.name) if runs_dir.exists() else []

    def summaries() -> list[dict]:
        out = []
        for d in run_dirs():
            s = d / "summary.json"
            if s.exists():
                try:
                    out.append(load_json(s))
                except Exception:
                    pass
        return sorted(out, key=lambda x: x["generation"])

    def active_run() -> Path | None:
        ds = [d for d in run_dirs() if (d / "state.jsonl").exists()]
        if not ds:
            return None
        return max(ds, key=lambda d: (d / "state.jsonl").stat().st_mtime)

    def run_path(run_id: str) -> Path:
        p = runs_dir / run_id
        if not p.exists() or not p.is_dir() or p.parent != runs_dir:
            raise HTTPException(404, "run not found")
        return p

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/meta")
    def meta():
        return {"title": cfg["title"], "experiment": cfg["experiment_id"], "model": cfg["model"],
                "agents": cfg["agents"], "leagues": cfg["leagues"], "session": cfg["session"],
                "capital": cfg["capital"], "risk": cfg["risk"], "costs": cfg["costs"], "reservation": cfg["reservation"],
                "universe": cfg["universe"], "nh_demo": cfg["nh_demo"], "config_hash": config_hash(cfg),
                "contracts": load_json(CONFIGS / "contracts.json"), "now_kst": iso()}

    @app.get("/api/runs")
    def runs():
        out = []
        for d in run_dirs():
            st = _last_line(d / "state.jsonl")
            s = (load_json(d / "summary.json") if (d / "summary.json").exists() else None)
            out.append({"run_id": d.name, "complete": s is not None, "phase": (st or {}).get("phase"),
                        "generation": (s or st or {}).get("generation"), "day": (s or st or {}).get("day"),
                        "mode": (s or st or {}).get("mode"), "leagues": (s or {}).get("leagues")})
        act = active_run()
        return {"runs": out, "active": act.name if act else None}

    @app.get("/api/run/{run_id}/state")
    def run_state(run_id: str):
        d = run_path(run_id)
        return {"state": _last_line(d / "state.jsonl"),
                "summary": load_json(d / "summary.json") if (d / "summary.json").exists() else None}

    @app.get("/api/run/{run_id}/events")
    def run_events(run_id: str, after: int = 0, limit: int = 400):
        d = run_path(run_id)
        evs = [e for e in _jsonl(d / "events.jsonl") if e["seq"] > after]
        return {"events": evs[-limit:]}

    @app.get("/api/run/{run_id}/equity")
    def run_equity(run_id: str):
        d = run_path(run_id)
        series = {}
        for st in _jsonl(d / "state.jsonl"):
            t = st["logged_at"]
            for a, v in (st.get("accounts") or {}).items():
                series.setdefault(a, []).append([t, v["equity"], st.get("round_index")])
        return {"series": series}

    @app.get("/api/run/{run_id}/market")
    def run_market(run_id: str):
        d = run_path(run_id)
        snaps = _jsonl(d / "market.jsonl")
        return {"snapshots": [{k: s.get(k) for k in ("snapshot_id", "round", "as_of_kst", "mode", "data_source",
                                                      "content_sha256", "products")} for s in snaps]}

    @app.get("/api/run/{run_id}/bars/{root}")
    def run_bars(run_id: str, root: str):
        d = run_path(run_id)
        s = load_json(d / "summary.json") if (d / "summary.json").exists() else _last_line(d / "state.jsonl") or {}
        day = s.get("day")
        mode = s.get("mode")
        rows = []
        if mode == "REPLAY":
            import pandas as pd
            code = load_json(CONFIGS / "contracts.json")["contracts"].get(root)
            f = base / "market_data" / "raw" / "replay" / f"{code}.parquet"
            if not f.exists():
                f = ROOT / "market_data" / "raw" / "replay" / f"{code}.parquet"
            if f.exists():
                df = pd.read_parquet(f)
                df["start_utc"] = pd.to_datetime(df["start_utc"], utc=True)
                loc = df["start_utc"].dt.tz_convert(KST)
                m = (loc.dt.strftime("%Y-%m-%d") == day) & (loc.dt.hour >= 13) & (loc.dt.hour < 18)
                for r in df[m].itertuples(index=False):
                    rows.append({"time": int(r.start_utc.timestamp()) + 9 * 3600, "open": r.open, "high": r.high,
                                 "low": r.low, "close": r.close, "volume": r.volume})
        else:
            seen = {}
            for snap in _jsonl(d / "market.jsonl"):
                p = (snap.get("products") or {}).get(root) or {}
                for b in (p.get("bars_5m_recent") or {}).get("rows") or []:
                    seen[b[0]] = b
            day_s = day or now_kst().strftime("%Y-%m-%d")
            from datetime import datetime
            for hm, b in sorted(seen.items()):
                t = datetime.strptime(day_s + " " + hm, "%Y-%m-%d %H:%M").replace(tzinfo=KST)
                rows.append({"time": int(t.timestamp()) + 9 * 3600, "open": b[1], "high": b[2], "low": b[3],
                             "close": b[4], "volume": b[5]})
        trades = []
        for a in agents:
            for t in _jsonl(base / "agents" / a / "logs" / "trades.jsonl"):
                if t.get("run_id") == run_id and t.get("product") == root and t.get("type") in ("FILL", "TRADE_CLOSED"):
                    trades.append({k: t.get(k) for k in ("agent", "type", "trade_id", "side", "price", "time",
                                                          "entry_price", "entry_time", "exit_price", "exit_time",
                                                          "exit_reason", "net_usd", "venue")})
        return {"root": root, "bars": rows, "trades": trades,
                "note": "REPLAY bars from local NH copy" if mode == "REPLAY" else "bars observed in live snapshots"}

    @app.get("/api/decisions")
    def decisions(run: str | None = None, agent: str | None = None, limit: int = 2000):
        out = []
        for a in ([agent] if agent else agents):
            if a not in agents:
                raise HTTPException(404)
            for d in _jsonl(base / "agents" / a / "logs" / "decisions.jsonl"):
                if run and d["run_id"] != run:
                    continue
                out.append({k: d.get(k) for k in ("decision_id", "run_id", "generation", "league", "round", "round_time",
                                                  "mode", "market_snapshot_id", "decision", "status", "reject_reasons",
                                                  "intent", "order_id", "reservation", "message_id", "cited_message_ids",
                                                  "used_memory_ids", "memory_source_generation", "llm")})
        out.sort(key=lambda d: (d["generation"], d["round"], d["decision_id"]))
        return {"decisions": out[-limit:]}

    @app.get("/api/trades")
    def trades(run: str | None = None, agent: str | None = None):
        out = []
        for a in ([agent] if agent else agents):
            for t in _jsonl(base / "agents" / a / "logs" / "trades.jsonl"):
                if t.get("type") != "TRADE_CLOSED" or (run and t.get("run_id") != run):
                    continue
                out.append(t)
        demo = _jsonl(base / "database" / "nh_demo" / "orders.jsonl")
        return {"trades": sorted(out, key=lambda t: (t["generation"], t["entry_time"])), "nh_demo_orders": demo}

    @app.get("/api/conversations")
    def conversations(run: str | None = None, league: str | None = None):
        msgs, seen = [], set()
        for a in agents:
            for m in _jsonl(base / "agents" / a / "logs" / "conversations.jsonl"):
                if m["message_id"] in seen or (run and m["run_id"] != run) or (league and m["league"] != league):
                    continue
                seen.add(m["message_id"])
                msgs.append({k: m.get(k) for k in ("message_id", "run_id", "generation", "league", "from", "to", "round",
                                                  "text", "flags", "created_at", "published_at")})
        refs = {}
        for a in agents:
            for d in _jsonl(base / "agents" / a / "logs" / "decisions.jsonl"):
                for mid in d.get("cited_message_ids") or []:
                    refs.setdefault(mid, []).append({"decision_id": d["decision_id"], "agent": a,
                                                     "action": d["decision"]["action"], "status": d["status"]})
        for m in msgs:
            m["referenced_by"] = refs.get(m["message_id"], [])
        return {"messages": sorted(msgs, key=lambda m: (m["generation"], m["round"], m["message_id"])),
                "isolation": "League M and League N never see each other's messages; private memories are never sent to other agents."}

    @app.get("/api/memory/{agent}")
    def memory_versions(agent: str):
        if agent not in agents:
            raise HTTPException(404)
        from ..league.memory import MemoryStore
        st = MemoryStore(base, agent, league_of[agent], cfg)
        return {"agent": agent, "league": league_of[agent], "inherits": st.inherit, "versions": st.versions()}

    @app.get("/api/memory/{agent}/{gen}")
    def memory_detail(agent: str, gen: int):
        if agent not in agents:
            raise HTTPException(404)
        from ..league import memory as mem
        st = mem.MemoryStore(base, agent, league_of[agent], cfg)
        p = st.path(gen)
        if not p.exists():
            raise HTTPException(404)
        text = p.read_text(encoding="utf-8")
        meta = load_json(st.meta_path(gen)) if st.meta_path(gen).exists() else {}
        parent_gen = meta.get("parent_generation")
        parent_text = st.path(parent_gen).read_text(encoding="utf-8") if parent_gen is not None and st.path(parent_gen).exists() else None
        prev_text = st.path(gen - 1).read_text(encoding="utf-8") if gen > 0 and st.path(gen - 1).exists() else None
        d = mem.diff(parent_text if parent_text is not None else (prev_text or ""), text)
        refs = sorted(set(mem.REF_RE.findall(text)))
        resolved = {}
        for a in agents:
            logs = {k: _jsonl(base / "agents" / a / "logs" / f"{k}.jsonl") for k in ("decisions", "trades", "conversations")}
            for r in logs["decisions"]:
                if r["decision_id"] in refs:
                    resolved[r["decision_id"]] = {"kind": "decision", "agent": a, "action": r["decision"]["action"],
                                                  "product": r["decision"].get("product"), "status": r["status"],
                                                  "reason": r["decision"].get("reason_summary")}
                if r.get("market_snapshot_id") in refs:
                    resolved[r["market_snapshot_id"]] = {"kind": "market_snapshot", "run_id": r["run_id"], "round": r["round"]}
            for t in logs["trades"]:
                if t.get("trade_id") in refs and t.get("type") == "TRADE_CLOSED":
                    resolved[t["trade_id"]] = {"kind": "trade", "agent": a, "product": t["product"], "side": t["side"],
                                               "entry": t["entry_price"], "exit": t["exit_price"], "net_usd": t["net_usd"],
                                               "exit_reason": t["exit_reason"]}
            for m in logs["conversations"]:
                if m["message_id"] in refs:
                    resolved[m["message_id"]] = {"kind": "message", "from": m["from"], "text": m["text"]}
        return {"agent": agent, "generation": gen, "text": text, "meta": meta, "diff_base_generation":
                parent_gen if parent_text is not None else gen - 1, "diff": d, "references": refs,
                "resolved": resolved, "unresolved": [r for r in refs if r not in resolved],
                "inherited_next": st.inherit}

    @app.get("/api/experiments")
    def experiments():
        from ..evaluation.metrics import compute
        out = compute(base)
        if base == ROOT:
            from ..evaluation.report import replicate_summary
            out["replicates"] = replicate_summary()
        return out

    @app.get("/api/system")
    def system():
        from ..llm.provider import CostLedger
        from ..execution.approval import KILL_FILE, STOP_FILE, approval_path
        today = now_kst().strftime("%Y-%m-%d")
        checks = sorted((REPORTS / "nh_checks").glob("*.json")) if (REPORTS / "nh_checks").exists() else []
        last_check = load_json(checks[-1]) if checks else None
        if last_check:
            last_check = {k: last_check.get(k) for k in ("checked_at", "environment", "auth", "account", "orders_sent", "roots", "notes")}
        env_check = load_json(REPORTS / "env_check_latest.json") if (REPORTS / "env_check_latest.json").exists() else None
        try:
            git = subprocess.run(["git", "log", "-1", "--format=%h %cI %s"], cwd=ROOT, capture_output=True, text=True,
                                 timeout=5).stdout.strip()
        except Exception:
            git = None
        act = active_run()
        errors = []
        for d in run_dirs():
            errors += [{**e, "run_id": d.name} for e in _jsonl(d / "errors.jsonl", limit=200)]
        tests = load_json(REPORTS / "test_results.json") if (REPORTS / "test_results.json").exists() else None
        ap = approval_path(today)
        live_status = _last_line(RUNTIME / "live_status.jsonl")
        return {"now_kst": iso(), "mode_default": "REPLAY / LIVE_VIRTUAL (NH DEMO orders disabled by default)",
                "active_run": act.name if act else None, "active_state": _last_line(act / "state.jsonl") if act else None,
                "stop_flag": STOP_FILE.exists(), "kill_flag": KILL_FILE.exists(),
                "approval_today": {"exists": ap.exists(), "path": str(ap.relative_to(ROOT)),
                                   "content": load_json(ap) if ap.exists() else None},
                "risk": cfg["risk"], "session": cfg["session"], "model": cfg["model"],
                "llm_policy": load_json(CONFIGS / "llm_policy.json"),
                "llm_ledger": CostLedger(base / "database" / "llm_cost_ledger.jsonl").summary(),
                "nh_check": last_check, "env_check": env_check, "git": git, "tests": tests,
                "errors": errors[-300:], "live_status": live_status,
                "nh_demo_orders": _jsonl(base / "database" / "nh_demo" / "orders.jsonl")[-50:],
                "config_hash": config_hash(cfg)}

    @app.post("/api/control/{action}")
    async def control(action: str, request: Request):
        RUNTIME.mkdir(parents=True, exist_ok=True)
        body = {}
        try:
            body = await request.json()
        except Exception:
            pass
        if action == "stop":
            (RUNTIME / "STOP").write_text(iso() + " web: stop new entries\n", encoding="utf-8")
            return {"ok": True, "stop_flag": True}
        if action == "kill":
            if body.get("confirm") != "STOP ALL AGENTS":
                raise HTTPException(400, "type exactly: STOP ALL AGENTS")
            (RUNTIME / "KILL").write_text(iso() + " web: kill all agents\n", encoding="utf-8")
            return {"ok": True, "kill_flag": True}
        if action == "flatten":
            if body.get("confirm") != "FLATTEN DEMO POSITION":
                raise HTTPException(400, "type exactly: FLATTEN DEMO POSITION")
            (RUNTIME / "FLATTEN_REQUEST").write_text(iso() + " web: user-approved flatten\n", encoding="utf-8")
            return {"ok": True, "flatten_requested": True,
                    "note": "the live loop closes the NH DEMO position and reports FILLED/UNKNOWN; it is not FLAT until confirmed"}
        raise HTTPException(404, "unknown control (orders cannot be enabled from the web)")

    @app.get("/api/stream")
    async def stream(request: Request, run: str | None = None, after: int = 0):
        async def gen():
            nonlocal after
            target = run
            last_ping = 0
            while True:
                if await request.is_disconnected():
                    break
                d = runs_dir / target if target else active_run()
                if d is not None and (d / "events.jsonl").exists():
                    evs = [e for e in _jsonl(d / "events.jsonl", limit=500) if e["seq"] > after]
                    for e in evs:
                        after = e["seq"]
                        yield f"id: {e['seq']}\nevent: league\ndata: {json.dumps(e, ensure_ascii=False, default=str)}\n\n"
                last_ping += 1
                if last_ping % 10 == 0:
                    yield f"event: ping\ndata: {json.dumps({'now': iso()})}\n\n"
                await asyncio.sleep(1.0)
        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    return app
