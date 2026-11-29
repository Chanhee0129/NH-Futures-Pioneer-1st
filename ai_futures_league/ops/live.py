"""Live session launcher: Live Market Virtual Trading, optionally + NH DEMO mirror of the designated agent.

Guards: today's KST date must equal --date (a DEMO run can never override this); the session must not be over;
one live runner at a time (runtime/locks/live.lock); KILL flag stops the loop; the PC is kept awake while running.
"""
from __future__ import annotations

import ctypes
import json
import os
from datetime import datetime

from ..settings import CONFIGS, KST, ROOT, RUNTIME, iso, league_config, load_json, now_kst
from ..league.logs import EventLog


class KillSwitch(RuntimeError):
    pass


def _keep_awake(on: bool):
    try:
        ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0))
    except Exception:
        pass


def rehearsal_config(cfg: dict, start, step_min: int = 3) -> dict:
    """Same rules, shifted short session: 6 rounds every `step_min` minutes starting at `start`."""
    import copy
    from datetime import timedelta
    c = copy.deepcopy(cfg)
    rounds = [(start + timedelta(minutes=step_min * i)).strftime("%H:%M") for i in range(6)]
    last = start + timedelta(minutes=step_min * 5)
    c["session"] = {**c["session"], "start": rounds[0], "rounds": rounds,
                    "no_new_entry": (last + timedelta(minutes=2)).strftime("%H:%M"),
                    "flatten": (last + timedelta(minutes=3)).strftime("%H:%M"),
                    "end": (last + timedelta(minutes=4)).strftime("%H:%M")}
    c["experiment_id"] = cfg["experiment_id"] + "-rehearsal"
    return c


def run_live(*, date: str, demo: bool, allow_other_date: bool = False, workers: int = 3,
             rehearsal: bool = False) -> int:
    from ..execution.approval import KILL_FILE, ApprovalGate
    from ..execution.nh_client import NHDemoClient
    from ..execution.nh_demo_engine import AccountLock, NHDemoMirror
    from ..league.runner import GenerationRunner
    from ..league_manager import _gate, next_generation
    from ..market_data import master
    from ..market_data.live import LiveMarket
    from ..market_data.specs import specs as load_specs
    from .checks import other_executors

    cfg = league_config()
    status = EventLog(RUNTIME / "live_status.jsonl")
    today = now_kst().strftime("%Y-%m-%d")
    base = ROOT
    if rehearsal:
        from datetime import timedelta
        if demo:
            print("REFUSED: rehearsal never sends NH DEMO orders")
            return 2
        st = (now_kst() + timedelta(minutes=2)).replace(second=0, microsecond=0)
        cfg = rehearsal_config(cfg, st)
        base = RUNTIME / "rehearsal" / now_kst().strftime("%Y%m%dT%H%M%S")
        date, allow_other_date = today, True
        status = EventLog(base / "live_status.jsonl")

    def say(msg, **kw):
        print(f"[{datetime.now(KST):%H:%M:%S}] {msg}", flush=True)
        status.append({"msg": msg, **kw})

    if today != date:
        if demo or not allow_other_date:
            say(f"REFUSED: today is {today}, requested {date}. NH DEMO runs never override the date guard.")
            return 2
        say(f"WARNING: virtual-only live run on {today} although --date {date} (allowed by --allow-other-date)")
    end = datetime.strptime(today + " " + cfg["session"]["end"], "%Y-%m-%d %H:%M").replace(tzinfo=KST)
    if now_kst() >= end:
        say("REFUSED: session already ended for today")
        return 2
    if KILL_FILE.exists():
        say("REFUSED: runtime/KILL exists (remove it deliberately to start)")
        return 2
    lock_path = RUNTIME / "locks" / ("rehearsal.lock" if rehearsal else "live.lock")
    live_lock = AccountLock(lock_path)
    try:
        live_lock.acquire()
    except RuntimeError as e:
        say(f"REFUSED: {e}")
        return 2
    acct_lock = None
    _keep_awake(True)
    try:
        client = NHDemoClient()
        client.authenticate()
        contracts = load_json(CONFIGS / "contracts.json")["contracts"]
        rows = master.load(master.download()["day"])
        exch = {r: rows[c]["ExchName"] for r, c in contracts.items() if c in rows}
        missing = [r for r in contracts if r not in exch]
        if missing:
            say(f"contracts missing from today's master: {missing}; they are dropped from the universe")
            contracts = {r: c for r, c in contracts.items() if r in exch}
        market = LiveMarket(client, contracts, exch, cfg)
        say(f"session rounds: {cfg['session']['rounds']} (no new entry {cfg['session']['no_new_entry']}, flatten {cfg['session']['flatten']})")
        gen = next_generation(base)
        run_id = f"live-g{gen:03d}-{today.replace('-', '')}"
        mirror = None
        if demo:
            agent = cfg["nh_demo"]["designated_agent"]
            gate = ApprovalGate(client.account_tag, agent, environment=client.environment, cfg=cfg)
            st = gate.status()
            if not st["armed"] and st["reason"] not in ("OUTSIDE_APPROVED_WINDOW",):
                say(f"REFUSED --demo: approval gate not satisfiable ({st['reason']}). Run without --demo for virtual-only.")
                return 3
            others = other_executors()
            if others:
                say(f"REFUSED --demo: other possible executors running: {others}")
                return 3
            acct_lock = AccountLock()
            acct_lock.acquire()
            mirror = NHDemoMirror(client=client, gate=gate, agent=agent, contracts=contracts, specs=load_specs(cfg), cfg=cfg)
            pf = mirror.preflight()
            say("NH DEMO preflight", preflight=pf)
            if pf.get("blocked_reason"):
                say(f"NH DEMO entries BLOCKED for this session: {pf['blocked_reason']} (virtual trading continues)")
        say(f"starting {run_id} (generation {gen}, demo={'ARMED-IF-APPROVED' if demo else 'OFF'})")

        def stop_check():
            if KILL_FILE.exists():
                raise KillSwitch("KILL flag")

        runner = GenerationRunner(base=base, cfg=cfg, generation=gen, day=today, mode="LIVE", market=market,
                                  gate=_gate(cfg, run_id, base=base), demo_mirror=mirror, poll_seconds=10,
                                  stop_check=stop_check, workers=workers)
        try:
            summary = runner.run(update_memory=True)
            say("session complete", leagues=summary["leagues"], memory=summary.get("memory"))
        except KillSwitch:
            say("KILL received: stopping agents; flattening own DEMO position (approved closing rule) and virtual positions")
            if mirror:
                mirror.flatten("KILL_SWITCH")
                say("DEMO reconcile after KILL", reconcile=mirror.final_reconcile())
            return 4
        if not rehearsal:
            from ..evaluation.report import build_all
            build_all()
        else:
            say(f"rehearsal folder: {base}")
        return 0
    finally:
        _keep_awake(False)
        if acct_lock:
            acct_lock.release()
        live_lock.release()
