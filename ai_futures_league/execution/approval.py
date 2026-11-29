"""Server-side DEMO execution approval.

NH DEMO orders are disabled by default. They become possible only when ALL of these hold:
  1. runtime/approvals/demo_approval_<YYYYMMDD>.json exists, written by the CLI command
     `league_manager.py approve-demo ...` with the exact confirmation phrase typed by the user.
     The web server has no endpoint that writes this file, and LLM agents have no tool access at all.
  2. The approval's date equals today's KST date, its account tag equals the connected credential's tag,
     its config hash equals the frozen configs/league.json hash, and the requested agent is the approved agent.
  3. The current KST time is inside the approved window (entries additionally stop at the no-new-entry time).
  4. No STOP / KILL flag exists in runtime/.
  5. The environment reported by the client is DEMO.
A satisfied gate issues a single-use OrderPermit that expires after 3 seconds and is bound to symbol/side/qty.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime, time as dtime
from pathlib import Path

from ..settings import KST, RUNTIME, config_hash, iso, league_config, load_json, now_kst, write_json

APPROVAL_DIR = RUNTIME / "approvals"
STOP_FILE = RUNTIME / "STOP"            # stop new entries (all modes)
KILL_FILE = RUNTIME / "KILL"            # stop all agents and the loop
CONFIRM_TEMPLATE = "I APPROVE NH DEMO ORDERS FOR {date} AGENT {agent}"


class ApprovalError(RuntimeError):
    pass


def approval_path(day: str) -> Path:
    return APPROVAL_DIR / f"demo_approval_{day.replace('-', '')}.json"


def write_approval(*, date: str, account_tag: str, agent: str, max_contracts: int, daily_loss_usd: float,
                   window: str, no_new_entry: str, flatten: str, confirm: str, cfg: dict | None = None) -> Path:
    cfg = cfg or league_config()
    expected = CONFIRM_TEMPLATE.format(date=date, agent=agent)
    if confirm.strip() != expected:
        raise ApprovalError(f"confirmation phrase mismatch; type exactly: {expected}")
    risk = cfg["risk"]
    if max_contracts < 1 or max_contracts > risk["max_position_contracts"]:
        raise ApprovalError("max_contracts exceeds the frozen risk limit")
    if daily_loss_usd <= 0 or daily_loss_usd > risk["daily_loss_limit_usd"]:
        raise ApprovalError("daily loss limit exceeds the frozen risk limit")
    if agent not in [a["id"] for a in cfg["agents"]]:
        raise ApprovalError("unknown agent")
    if agent != cfg["nh_demo"]["designated_agent"]:
        raise ApprovalError("agent differs from the pre-registered designated DEMO agent")
    start, end = window.split("-")
    for t in (start, end, no_new_entry, flatten):
        datetime.strptime(t, "%H:%M")
    rec = {"date": date, "account_tag": account_tag, "agent": agent, "max_contracts": int(max_contracts),
           "daily_loss_usd": float(daily_loss_usd), "window": window, "no_new_entry": no_new_entry,
           "flatten": flatten, "config_hash": config_hash(cfg), "environment": "DEMO",
           "created_at": iso(), "created_via": "league_manager approve-demo (CLI, typed confirmation)"}
    path = approval_path(date)
    write_json(path, rec)
    return path


def _hm(value: str) -> dtime:
    return datetime.strptime(value, "%H:%M").time()


@dataclass
class OrderPermit:
    account_tag: str
    symbol: str
    side: str
    qty: int
    closing: bool
    issued: float = field(default_factory=time.monotonic)
    used: bool = False
    ttl: float = 3.0

    def valid_for(self, account_tag, symbol, side, qty, closing) -> bool:
        return (not self.used and time.monotonic() - self.issued <= self.ttl and account_tag == self.account_tag
                and symbol == self.symbol and side == self.side and qty == self.qty and closing == self.closing)

    def consume(self):
        self.used = True


class ApprovalGate:
    def __init__(self, account_tag: str, agent: str, *, environment: str, cfg: dict | None = None,
                 clock=now_kst):
        self.account_tag, self.agent, self.environment = account_tag, agent, environment
        self.cfg = cfg or league_config()
        self.clock = clock

    def status(self) -> dict:
        try:
            rec = self._check(entry=False)
            return {"armed": True, "approval": rec}
        except ApprovalError as e:
            return {"armed": False, "reason": str(e)}

    def _check(self, *, entry: bool) -> dict:
        now = self.clock().astimezone(KST)
        day = now.strftime("%Y-%m-%d")
        if self.environment != "DEMO":
            raise ApprovalError("ENVIRONMENT_NOT_DEMO")
        if KILL_FILE.exists():
            raise ApprovalError("KILL_FLAG")
        if entry and STOP_FILE.exists():
            raise ApprovalError("STOP_FLAG")
        path = approval_path(day)
        if not path.exists():
            raise ApprovalError("NO_APPROVAL_FOR_TODAY")
        rec = load_json(path)
        if rec.get("date") != day:
            raise ApprovalError("APPROVAL_DATE_MISMATCH")
        if rec.get("environment") != "DEMO":
            raise ApprovalError("APPROVAL_ENV_MISMATCH")
        if rec.get("account_tag") != self.account_tag:
            raise ApprovalError("APPROVAL_ACCOUNT_MISMATCH")
        if rec.get("config_hash") != config_hash(self.cfg):
            raise ApprovalError("APPROVAL_CONFIG_HASH_MISMATCH")
        if rec.get("agent") != self.agent:
            raise ApprovalError("APPROVAL_AGENT_MISMATCH")
        start, end = (_hm(x) for x in rec["window"].split("-"))
        if not start <= now.time() <= end:
            raise ApprovalError("OUTSIDE_APPROVED_WINDOW")
        if entry and now.time() >= _hm(rec["no_new_entry"]):
            raise ApprovalError("NO_NEW_ENTRY_TIME")
        return rec

    def permit(self, *, symbol: str, side: str, qty: int, closing: bool) -> OrderPermit:
        rec = self._check(entry=not closing)
        if qty > int(rec["max_contracts"]):
            raise ApprovalError("QTY_ABOVE_APPROVED_MAX")
        return OrderPermit(self.account_tag, symbol, side, qty, closing)
