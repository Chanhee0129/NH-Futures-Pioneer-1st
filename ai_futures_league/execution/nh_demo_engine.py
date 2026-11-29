"""NH DEMO Execution Engine (mirror of ONE pre-designated agent).

The designated agent trades its research virtual account like everyone else. Its APPROVED entry/close intents are
additionally sent as 1-contract NH DEMO market orders when (and only when) ApprovalGate issues a permit. DEMO fills
are tracked in their own ledger and never mixed into virtual results.

Order lifecycle states: INTENT_CREATED, VALIDATED, REJECTED, SUBMITTED, PARTIALLY_FILLED, FILLED, CANCELLED,
UNKNOWN, CLOSED. A timeout / unparseable response is UNKNOWN: the same order is NEVER re-sent; order-history and
open-interest are queried first, and new entries stay blocked until the state is reconciled.
"""
from __future__ import annotations

import os
import time
from datetime import datetime
from pathlib import Path

from ..league.logs import EventLog
from ..settings import KST, RUNTIME, iso
from .approval import ApprovalError, ApprovalGate

LEDGER = RUNTIME / "nh_demo" / "orders.jsonl"
LOCK = RUNTIME / "locks" / "nh_demo_account.lock"
FLATTEN_REQUEST = RUNTIME / "FLATTEN_REQUEST"


class AccountLock:
    """Exclusive per-account execution lock (O_EXCL file with PID). Stale locks are reported, never auto-deleted."""

    def __init__(self, path: Path = LOCK):
        self.path = Path(path)
        self.fd = None

    def acquire(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(self.fd, f"{os.getpid()} {iso()}\n".encode())
        except FileExistsError:
            holder = self.path.read_text(encoding="utf-8", errors="replace").strip()
            raise RuntimeError(f"NH DEMO account lock is held ({holder}); another executor may be running. "
                               f"If you are sure none is, delete {self.path} manually.") from None

    def release(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
            try:
                self.path.unlink()
            except FileNotFoundError:
                pass


class NHDemoMirror:
    def __init__(self, *, client, gate: ApprovalGate, agent: str, contracts: dict, specs: dict, cfg: dict,
                 ledger_path: Path = LEDGER, sleep=time.sleep, fill_wait_s: float = 12.0):
        self.client, self.gate, self.agent = client, gate, agent
        self.contracts, self.specs, self.cfg = contracts, specs, cfg
        self.ledger = EventLog(ledger_path)
        self.sleep, self.fill_wait_s = sleep, fill_wait_s
        self.position = None            # {"product","symbol","side","entry","stop","tp","order_id","decision_id"}
        self.entries = 0
        self.realized_gross = 0.0
        self.blocked_reason = None      # sticky block (UNKNOWN order, account not flat, ...)
        self.n = 0
        self.last_error = None

    # ------------------------------------------------------------------ helpers
    def _id(self) -> str:
        self.n += 1
        return f"ORD-D-{datetime.now(KST):%Y%m%d}-{self.agent}-{self.n}"

    def _log(self, internal_id: str, state: str, **kw):
        self.ledger.append({"internal_id": internal_id, "agent": self.agent, "state": state, "venue": "NH_DEMO", **kw})

    def status(self) -> dict:
        return {"enabled": True, "agent": self.agent, "gate": self.gate.status(), "position": self.position,
                "entries": self.entries, "blocked_reason": self.blocked_reason,
                "realized_gross_usd": round(self.realized_gross, 2), "last_error": self.last_error}

    def preflight(self) -> dict:
        """Account must be DEMO, flat, without pending orders. Any failure blocks entries for the session."""
        res = {"environment": self.client.environment}
        try:
            pos = [p for p in self.client.positions() if p["qty"]]
            pend = [o for o in self.client.orders(pending_only=True) if o["remaining"]]
            dep = self.client.deposit_view()
            res.update(open_positions=len(pos), pending_orders=len(pend), orderable_usd=dep.get("ord_psb_amt"))
            own = self._own_open_position()
            if self.client.environment != "DEMO":
                self.blocked_reason = "ENVIRONMENT_NOT_DEMO"
            elif own and not pend and len(pos) == 1 and pos[0]["symbol"] == own["symbol"] and \
                    pos[0]["side"] == own["side"] and pos[0]["qty"] == 1:
                # restart recovery: this engine's own position from earlier today, confirmed by NH -> manage it again
                self.position = own
                self.entries = sum(1 for r in self.ledger.read() if r.get("state") == "POSITION_OPEN"
                                   and str(r.get("logged_at", "")).startswith(datetime.now(KST).strftime("%Y-%m-%d")))
                res["adopted_own_position"] = {k: own[k] for k in ("product", "symbol", "side", "entry", "stop", "tp")}
            elif pos or pend:
                self.blocked_reason = "ACCOUNT_NOT_FLAT_AT_START (existing positions/orders are never touched)"
        except Exception as e:
            self.blocked_reason = f"ACCOUNT_CHECK_FAILED:{type(e).__name__}"
        res["blocked_reason"] = self.blocked_reason
        self._log("PREFLIGHT", "CHECK", **res)
        return res

    def _own_open_position(self) -> dict | None:
        """Last POSITION_OPEN logged today by this engine without a later CLOSED for the same internal id."""
        today = datetime.now(KST).strftime("%Y-%m-%d")
        opened, closed = {}, set()
        for r in self.ledger.read():
            if not str(r.get("logged_at", "")).startswith(today):
                continue
            if r.get("state") == "POSITION_OPEN":
                opened[r["internal_id"]] = r.get("position")
            elif r.get("state") == "CLOSED":
                closed.add(r["internal_id"])
        live = [p for iid, p in opened.items() if iid not in closed and p]
        return dict(live[-1]) if live else None

    def _wait_fill(self, internal_id: str, symbol: str, side: str, order_id: str | None, known: set) -> dict:
        """Poll order-history until the order is FILLED/REJECTED/CANCELLED or the wait expires (=> UNKNOWN).
        Without an order id (UNKNOWN send outcome) only orders that did not exist before the send can match."""
        deadline = time.monotonic() + self.fill_wait_s
        while time.monotonic() < deadline:
            self.sleep(1.5)
            try:
                orders = self.client.orders()
            except Exception as e:
                self.last_error = f"order-history:{type(e).__name__}"
                continue
            cands = [o for o in orders if o["symbol"] == symbol and o["side"] == side and o["order_id"] not in known
                     and (order_id is None or o["order_id"] == order_id)]
            if not cands:
                continue
            o = sorted(cands, key=lambda x: int(x["order_id"]))[-1]
            if o["status"] in ("FILLED", "REJECTED", "CANCELLED") or (o["filled"] and o["filled"] >= o["qty"]):
                st = "FILLED" if o["filled"] and o["filled"] >= o["qty"] else o["status"]
                self._log(internal_id, st, nh_status=o["status"], filled=o["filled"], avg_price=o["avg_price"])
                return {"state": st, "avg_price": o["avg_price"], "order_id": o["order_id"]}
            if o["filled"]:
                self._log(internal_id, "PARTIALLY_FILLED", filled=o["filled"])
        self._log(internal_id, "UNKNOWN", reason="fill not confirmed within wait; NOT re-sent")
        self.blocked_reason = "ORDER_STATE_UNKNOWN (reconcile before any new entry)"
        return {"state": "UNKNOWN"}

    def _send(self, *, product: str, side: str, closing: bool, decision_id: str | None, reason: str) -> dict:
        symbol = self.contracts[product]
        iid = self._id()
        self._log(iid, "INTENT_CREATED", product=product, symbol=symbol, side=side, closing=closing,
                  decision_id=decision_id, reason=reason)
        try:
            permit = self.gate.permit(symbol=symbol, side=side, qty=1, closing=closing)
        except ApprovalError as e:
            self._log(iid, "REJECTED", reason=f"APPROVAL:{e}")
            return {"state": "REJECTED", "reason": str(e)}
        if not closing:
            try:
                oq = self.client.orderable(symbol)
                avail = oq["buy"] if side == "LONG" else oq["sell"]
                if (avail or 0) < 1:
                    self._log(iid, "REJECTED", reason="INSUFFICIENT_ORDERABLE_QTY")
                    return {"state": "REJECTED", "reason": "INSUFFICIENT_ORDERABLE_QTY"}
            except Exception as e:
                self._log(iid, "REJECTED", reason=f"ORDERABLE_CHECK_FAILED:{type(e).__name__}")
                return {"state": "REJECTED", "reason": "ORDERABLE_CHECK_FAILED"}
        try:
            known = {o["order_id"] for o in self.client.orders()}
        except Exception as e:
            self._log(iid, "REJECTED", reason=f"ORDER_HISTORY_UNAVAILABLE:{type(e).__name__}")
            return {"state": "REJECTED", "reason": "ORDER_HISTORY_UNAVAILABLE"}
        self._log(iid, "VALIDATED")
        try:
            permit = self.gate.permit(symbol=symbol, side=side, qty=1, closing=closing)   # fresh 3 s permit
        except ApprovalError as e:
            self._log(iid, "REJECTED", reason=f"APPROVAL:{e}")
            return {"state": "REJECTED", "reason": str(e)}
        res = self.client.send_order(permit, sym=symbol, side=side, qty=1, closing=closing)
        self._log(iid, "SUBMITTED" if res["outcome"] == "ACK" else res["outcome"], code=res["code"],
                  nh_order_id=res.get("order_id"))
        if res["outcome"] == "REJECTED":
            return {"state": "REJECTED", "reason": res["code"]}
        return self._wait_fill(iid, symbol, side, res.get("order_id"), known) | {"internal_id": iid}

    # ------------------------------------------------------------------ hooks called by the runner
    def on_entry(self, intent: dict, decision_id: str):
        if self.blocked_reason:
            self._log("ENTRY-SKIP", "REJECTED", decision_id=decision_id, reason=self.blocked_reason)
            return
        if self.position is not None:
            self._log("ENTRY-SKIP", "REJECTED", decision_id=decision_id, reason="DEMO_POSITION_OPEN")
            return
        if self.entries >= self.cfg["risk"]["max_new_entries_per_day"]:
            self._log("ENTRY-SKIP", "REJECTED", decision_id=decision_id, reason="MAX_ENTRIES_REACHED")
            return
        limit = min(self.cfg["risk"]["daily_loss_limit_usd"], float((self.gate.status().get("approval") or {}).get("daily_loss_usd") or 0) or 1e9)
        fees = 2 * self.cfg["costs"]["commission_usd_per_side"] * self.entries
        if self.realized_gross - fees <= -limit:
            self._log("ENTRY-SKIP", "REJECTED", decision_id=decision_id, reason="DEMO_DAILY_LOSS_LIMIT")
            return
        r = self._send(product=intent["product"], side=intent["side"], closing=False, decision_id=decision_id,
                       reason="AGENT_ENTRY")
        if r["state"] == "FILLED":
            self.entries += 1
            self.position = {"product": intent["product"], "symbol": self.contracts[intent["product"]],
                             "side": intent["side"], "entry": r.get("avg_price"), "stop": intent["stop_loss"],
                             "tp": intent.get("take_profit"), "decision_id": decision_id,
                             "internal_id": r.get("internal_id"), "opened_at": iso()}
            self._log(r.get("internal_id") or "POSITION", "POSITION_OPEN", position=self.position)

    def _close(self, reason: str, decision_id: str | None = None):
        if self.position is None:
            return
        p = self.position
        side = "SHORT" if p["side"] == "LONG" else "LONG"
        r = self._send(product=p["product"], side=side, closing=True, decision_id=decision_id, reason=reason)
        if r["state"] == "FILLED":
            spec = self.specs[p["product"]]
            gross = spec.pnl(p["side"], p["entry"], r["avg_price"]) if p.get("entry") and r.get("avg_price") else None
            if gross is not None:
                self.realized_gross += gross
            self._log(p.get("internal_id") or "POSITION", "CLOSED", reason=reason, exit_price=r.get("avg_price"),
                      entry_price=p.get("entry"), gross_usd=gross)
            self.position = None
        else:
            p["status"] = "EXIT_PENDING"
            self.blocked_reason = self.blocked_reason or f"EXIT_NOT_CONFIRMED:{r['state']}"

    def on_close(self, reason: str, decision_id: str | None):
        self._close(reason, decision_id)

    def on_quotes(self, quotes: dict):
        if FLATTEN_REQUEST.exists():
            self._log("FLATTEN", "CHECK", reason="user flatten request")
            self._close("USER_FLATTEN_REQUEST")
            try:
                FLATTEN_REQUEST.unlink()
            except FileNotFoundError:
                pass
        p = self.position
        if p is None or p.get("status") == "EXIT_PENDING":
            return
        q = quotes.get(p["product"]) or {}
        if not q.get("ok"):
            return
        if p["side"] == "LONG":
            hit = (q["bid"] <= p["stop"] and "STOP") or (p.get("tp") and q["bid"] >= p["tp"] and "TAKE_PROFIT")
        else:
            hit = (q["ask"] >= p["stop"] and "STOP") or (p.get("tp") and q["ask"] <= p["tp"] and "TAKE_PROFIT")
        if hit:
            self._close(hit)

    def flatten(self, reason: str):
        self._close(reason)

    def final_reconcile(self) -> dict:
        try:
            pos = [x for x in self.client.positions() if x["qty"]]
            pend = [o for o in self.client.orders(pending_only=True) if o["remaining"]]
            dep = self.client.deposit_view()
            state = "FLAT" if not pos and not pend else "NOT_FLAT"
            res = {"state": state, "open_positions": len(pos), "pending_orders": len(pend),
                   "deposit_fee": dep.get("fee"), "deposit_cls_pl": dep.get("cls_pl_amt")}
        except Exception as e:
            res = {"state": "UNKNOWN", "error": type(e).__name__}
        self._log("RECONCILE", "CHECK", **{("account_state" if k == "state" else k): v for k, v in res.items()})
        return res
