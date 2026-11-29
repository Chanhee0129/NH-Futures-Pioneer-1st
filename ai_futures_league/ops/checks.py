"""Environment / readiness checks (read-only; never sends an order)."""
from __future__ import annotations

import ctypes
import json
import shutil
import socket
import subprocess
from datetime import datetime

import requests

from ..settings import CONFIGS, KST, REPORTS, ROOT, RUNTIME, config_hash, credential_file, iso, league_config, \
    load_json, local_paths, now_kst, write_json


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) != 0


def clock_offset() -> dict:
    """Offset vs an NTP server via w32tm (no admin needed). Positive = local clock ahead."""
    try:
        out = subprocess.run(["w32tm", "/stripchart", "/computer:time.windows.com", "/samples:2", "/dataonly"],
                             capture_output=True, text=True, encoding="mbcs", errors="replace", timeout=25).stdout
        vals = []
        for line in out.splitlines():
            if "," in line and line.strip()[:2].isdigit():
                v = line.split(",")[-1].strip().rstrip("s")
                try:
                    vals.append(float(v))
                except ValueError:
                    pass
        if vals:
            off = -vals[-1]       # w32tm prints remote - local
            return {"ok": abs(off) < 1.0, "offset_s": round(off, 3), "source": "w32tm time.windows.com"}
        return {"ok": None, "raw": out[-200:]}
    except Exception as e:
        return {"ok": None, "error": type(e).__name__}


def other_executors() -> list[str]:
    """Other processes that could send orders to the same NH account (command-line match)."""
    pats = ["--demo-orders", "competition_day", "launch_dual", "week06/run.py --trade", "week06\\run.py --trade",
            "-Orders", "portfolio_runner", "event.runner", "league_manager live"]
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command",
                              "Get-CimInstance Win32_Process | Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress"],
                             capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30).stdout
        procs = json.loads(out or "[]")
    except Exception:
        return ["CHECK_FAILED"]
    hits = []
    import os
    me = os.getpid()
    for p in procs if isinstance(procs, list) else [procs]:
        cl = p.get("CommandLine") or ""
        if p.get("ProcessId") == me or "Get-CimInstance" in cl or "bash.exe" in cl or "--rehearsal" in cl:
            continue
        if "league_manager live" in cl and "--demo" not in cl:
            continue                                   # virtual-only live runs never send orders
        if any(x in cl for x in pats):
            hits.append(f"pid {p.get('ProcessId')}: {cl[:140]}")
    return hits


def power_status() -> dict:
    class SPS(ctypes.Structure):
        _fields_ = [("ACLineStatus", ctypes.c_byte), ("BatteryFlag", ctypes.c_byte), ("BatteryLifePercent", ctypes.c_byte),
                    ("SystemStatusFlag", ctypes.c_byte), ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]
    s = SPS()
    ok = ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s))
    sleep_ac = None
    try:
        out = subprocess.run(["powercfg", "/getactivescheme"], capture_output=True, text=True, encoding="mbcs", errors="replace", timeout=10).stdout.strip()
        sleep_ac = out[-80:]
    except Exception:
        pass
    return {"ac_power": bool(ok) and s.ACLineStatus == 1, "active_scheme": sleep_ac,
            "note": "the live runner calls SetThreadExecutionState(ES_SYSTEM_REQUIRED) to keep the PC awake while it runs"}


def full_check(*, nh: bool = True, llm: bool = True) -> dict:
    cfg = league_config()
    res = {"checked_at": iso(), "config_hash": config_hash(cfg), "items": {}}
    it = res["items"]
    it["config"] = {"ok": True, "experiment": cfg["experiment_id"], "agents": len(cfg["agents"])}
    cred = credential_file("nh_overseas_demo")
    it["nh_credential_path"] = {"ok": bool(cred and cred.exists()), "configured": bool(cred)}
    it["disk"] = {d: round(shutil.disk_usage(d).free / 2**30, 1) for d in ("C:\\", "D:\\")}
    it["disk"]["ok"] = it["disk"]["C:\\"] > 3 and it["disk"]["D:\\"] > 3
    it["web_port_8793_free"] = {"ok": _port_free(8793)}
    it["clock"] = clock_offset()
    it["power"] = power_status()
    it["stop_flags"] = {"STOP": (RUNTIME / "STOP").exists(), "KILL": (RUNTIME / "KILL").exists()}
    it["other_executors"] = {"hits": other_executors()}
    it["other_executors"]["ok"] = not it["other_executors"]["hits"]
    from ..league_manager import generations_index
    idx = generations_index(ROOT)
    it["generations"] = {"ok": bool(idx), "completed": idx}
    from ..league.memory import MemoryStore
    nxt = (max(x["generation"] for x in idx) + 1) if idx else 1
    missing = []
    for a in cfg["agents"]:
        st = MemoryStore(ROOT, a["id"], a["league"], cfg)
        if st.inherit and nxt > 1 and not st.path(nxt - 1).exists():
            missing.append(a["id"])
    it["memory_inheritance"] = {"ok": not missing, "next_generation": nxt, "missing_parent_memory": missing}
    if llm:
        try:
            base = (local_paths().get("ollama_base_url") or "http://127.0.0.1:11436").rstrip("/")
            tags = requests.get(base + "/api/tags", timeout=5).json()
            names = [m["name"] for m in tags.get("models", [])]
            ps = requests.get(base + "/api/ps", timeout=5).json()
            it["llm"] = {"ok": cfg["model"]["name"] in names, "base": base, "model_listed": cfg["model"]["name"] in names,
                         "loaded": [(m["name"], m.get("context_length")) for m in ps.get("models", [])]}
        except Exception as e:
            it["llm"] = {"ok": False, "error": type(e).__name__}
    if nh:
        try:
            from ..execution.readonly_check import run_check
            from ..market_data.specs import verify_against_check
            chk = run_check()
            spec = verify_against_check(chk, cfg)
            contracts = load_json(CONFIGS / "contracts.json")["contracts"]
            listed = {r: (chk["roots"].get(r) or {}).get("contract") for r in contracts}
            it["nh"] = {"ok": chk.get("auth") == "OK" and (chk.get("account") or {}).get("flat") is True
                        and all(v == "OK" for v in spec.values()) and listed == contracts,
                        "auth": chk.get("auth"), "account_flat": (chk.get("account") or {}).get("flat"),
                        "deposit": (chk.get("account") or {}).get("deposit"), "spec_check": spec,
                        "contracts_now": listed, "contracts_frozen": contracts, "report": chk.get("_saved_to"),
                        "books": {r: (chk["roots"].get(r) or {}).get("book") for r in contracts}}
        except Exception as e:
            it["nh"] = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}
    today = now_kst().strftime("%Y-%m-%d")
    from ..execution.approval import approval_path
    it["demo_approval_today"] = {"exists": approval_path(today).exists(), "date": today,
                                 "note": "required only for NH DEMO orders; virtual live trading needs no approval"}
    hard = ["config", "nh_credential_path", "disk", "memory_inheritance", "generations"] + (["llm"] if llm else [])
    ok_hard = all(it[k].get("ok") for k in hard if k in it)
    demo_ok = ok_hard and (not nh or it.get("nh", {}).get("ok")) and it["other_executors"]["ok"] and \
        it["demo_approval_today"]["exists"] and it["clock"].get("ok") is not False
    res["overall"] = "READY" if demo_ok else ("READY_VIRTUAL_ONLY" if ok_hard else "NOT_READY")
    res["demo_orders_possible"] = bool(demo_ok)
    write_json(REPORTS / "env_check_latest.json", res)
    return res


def status(*, nh: bool = True) -> dict:
    from ..execution.approval import KILL_FILE, STOP_FILE, approval_path
    today = now_kst().strftime("%Y-%m-%d")
    out = {"now_kst": iso(), "stop": STOP_FILE.exists(), "kill": KILL_FILE.exists(),
           "approval_today": approval_path(today).exists(), "risk": league_config()["risk"]}
    led = RUNTIME / "nh_demo" / "orders.jsonl"
    if led.exists():
        lines = [json.loads(x) for x in led.read_text(encoding="utf-8").splitlines() if x.strip()]
        out["nh_demo_ledger_tail"] = lines[-10:]
    if nh:
        from ..execution.nh_client import NHDemoClient
        c = NHDemoClient()
        c.authenticate()
        out["nh_account"] = {"deposit": c.deposit_view(),
                             "positions": [p for p in c.positions() if p["qty"]],
                             "pending": [{k: o[k] for k in ("symbol", "side", "qty", "remaining", "status")}
                                         for o in c.orders(pending_only=True) if o["remaining"]],
                             "orders_today": len(c.orders())}
    return out
