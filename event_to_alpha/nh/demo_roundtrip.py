"""NH domestic DEMO connection-check round trip — ONE entry of 1 contract and the full exit of what was filled.

Separate from the v1 read-only client (event_to_alpha.nh.readiness / futures_alpha_graph NHReadOnly stay order-free).
Scope fixed by the user's 2026-12-01 v2 instruction: DEMO host only, domestic only, quantity 1, one entry per run id,
cancel of our own unfilled orders and closing of our own residual position. REAL / overseas / repeated entries refused.

Request formats are the ones week04 (shared/account_parser.py) used for filled DEMO smoke orders on 2026-11-11:
  order          {"sym","trd_div":1 BUY|2 SELL,"ord_tp_cd":"2","ord_qty","ord_pric":"0","exec_cnd_cd":"1"}  (market)
  cancel         {"sym","trd_div","ord_qty","org_ord_no"}
  order-history  {"trd_div":"0","exec_div":"0","trd_tm_div_cd":"1","ord_div_cd":"0","nxt_key":""}
  open-interest  {"nxt_key":""}

python -m event_to_alpha.nh.demo_roundtrip preflight                    # read-only: account, quotes, choice
python -m event_to_alpha.nh.demo_roundtrip run --run-id RT-20261201-01  # live (needs E2A_DEMO_ROUNDTRIP_DATE=today)
python -m event_to_alpha.nh.demo_roundtrip status --run-id RT-20261201-01
Re-running `run` with the same run id resumes from the saved state (never sends a second entry).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from event_to_alpha import config as C

KST = timezone(timedelta(hours=9))
DEMO_HOST = "https://apidemo.futures.co.kr"
TOKEN_PATH = "/auth-service/v1/token"
ALLOWED = {"order", "cancel", "order-history", "open-interest", "orderable-quantity", "deposit", "price", "price-all-futures"}
MUTATING = {"order", "cancel"}
MAX_QTY = 1
SIDE = {"BUY": "1", "SELL": "2"}
PRD = {"MINI_KOSPI200": "05", "KTB3": "65", "KTB10": "67", "USDKRW": "75"}
CODE_ORDER = ["KTB10", "KTB3", "MINI_KOSPI200", "USDKRW"]   # tie-break: product code order (prd 05 < 65 < 67 < 75 below)
RUNS = C.DATA / "demo_runs"
LOCK = C.DATA / "locks" / "nh_domestic_demo.lock"
CONTINUOUS_END = {"MINI_KOSPI200": "15:35", "KTB3": "15:35", "KTB10": "15:35", "USDKRW": "15:35"}  # closing auction 15:35-15:45
MIN_REMAINING_MIN = 20


class OrderBlockedError(RuntimeError):
    pass


class UnknownOutcome(RuntimeError):
    """The order request may or may not have reached the exchange (timeout / lost response)."""


def now_kst() -> datetime:
    return datetime.now(KST)


# ----------------------------------------------------------------------------- transport
class Transport:
    def post(self, api: str, body: dict) -> dict:  # pragma: no cover - interface
        raise NotImplementedError


class NHDemoTransport(Transport):
    """Real DEMO transport. Credentials from the FAG domestic DEMO env file; host fixed to the DEMO host."""

    def __init__(self, timeout: float = 8.0, min_interval: float = 0.3):
        import requests
        from event_to_alpha.nh.readiness import _env
        from futures_alpha_graph.settings import credential_file, parse_env_file
        _env()
        path = credential_file("FAG_NH_DOMESTIC_ENV")
        vals = parse_env_file(path)
        if vals.get("NH_ENV", "DEMO").strip().upper() != "DEMO":
            raise OrderBlockedError("credential file is not NH_ENV=DEMO")
        for k, v in vals.items():
            if k.startswith("NH_") and (k.endswith("URL") or k.endswith("HOST")) and v.strip() and not v.strip().startswith(("https://apidemo.futures.co.kr", "wss://apidemo.futures.co.kr")):
                raise OrderBlockedError("non-DEMO host in credential file")
        self._key, self._secret = vals.get("NH_APP_KEY", "").strip(), vals.get("NH_APP_SECRET", "").strip()
        if not self._key or not self._secret:
            raise OrderBlockedError("domestic DEMO key missing")
        self._s = requests.Session()
        self._token = None
        self.timeout, self.min_interval, self._last = timeout, min_interval, 0.0
        self.calls: list[dict] = []

    def _redact(self, t: str) -> str:
        for s in (self._key, self._secret, self._token):
            if s:
                t = t.replace(s, "<redacted>")
        return t

    def _auth(self):
        r = self._s.post(DEMO_HOST + TOKEN_PATH, data={"grant_type": "client_credentials", "appkey": self._key, "appsecret": self._secret},
                         timeout=self.timeout, allow_redirects=False)
        tok = (r.json() if r.content else {}).get("access_token")
        if r.status_code != 200 or not tok:
            raise OrderBlockedError(f"DEMO token failed HTTP {r.status_code}")
        self._token = tok

    def post(self, api: str, body: dict) -> dict:
        import requests
        if api not in ALLOWED:
            raise OrderBlockedError(f"api not allowed: {api}")
        if api == "order" and int(body.get("ord_qty", "0")) > MAX_QTY:
            raise OrderBlockedError("quantity above 1")
        wait = self.min_interval - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        if not self._token:
            self._auth()
        self._last = time.monotonic()
        t0 = now_kst().isoformat(timespec="milliseconds")
        try:
            r = self._s.post(f"{DEMO_HOST}/trade/v1/domestic/{api}", json=body, timeout=self.timeout, allow_redirects=False,
                             headers={"Authorization": "Bearer " + self._token, "Accept": "application/json"})
        except (requests.Timeout, requests.ConnectionError) as e:
            self.calls.append({"api": api, "at": t0, "status": "TRANSPORT_" + type(e).__name__})
            if api in MUTATING:
                raise UnknownOutcome(f"{api}: {type(e).__name__}") from None
            raise
        data = {}
        for enc in ("utf-8", "cp949"):
            try:
                data = json.loads(r.content.decode(enc)) if r.content else {}
                break
            except (UnicodeDecodeError, ValueError):
                continue
        code = next((str(data.get(k) or "").strip() for k in ("errorCode", "msg_cd", "err_cd") if str(data.get(k) or "").strip() not in ("", "0", "00000", "EGW002")), "")
        self.calls.append({"api": api, "at": t0, "status": r.status_code, "code": code or "OK"})
        if r.status_code == 401:
            self._token = None
            return self.post(api, body)
        if r.status_code != 200 or code:
            msg = self._redact(str(data.get("msg") or data.get("err_msg") or "")[:120])
            if api in MUTATING and r.status_code >= 500:
                raise UnknownOutcome(f"{api} HTTP {r.status_code} {code} {msg}")
            raise RuntimeError(f"{api} HTTP {r.status_code} code={code} {msg}")
        return data


# ----------------------------------------------------------------------------- account view
def rows(d: dict) -> list[dict]:
    r = d.get("Occurs1") or []
    return [x for x in r if isinstance(x, dict)]


class Account:
    def __init__(self, t: Transport):
        self.t = t

    def paged(self, api, body):
        out, cur, seen = [], "", set()
        for _ in range(20):
            d = self.t.post(api, {**body, "nxt_key": cur})
            out += rows(d)
            cur = str(d.get("nxt_key") or "").strip()
            if not cur or cur in seen:
                return out
            seen.add(cur)
        return out

    def positions(self) -> list[dict]:
        res = []
        for r in self.paged("open-interest", {}):
            q = int(float(r.get("occurs1_opint_qty") or 0))
            if q == 0:
                continue
            res.append({"symbol": str(r.get("occurs1_sym", "")).strip(), "side": {"1": "BUY", "2": "SELL"}.get(str(r.get("occurs1_trd_div", "")).strip(), "?"),
                        "quantity": q, "closable": int(float(r.get("occurs1_cls_psb_qty") or 0)), "avg_price": r.get("occurs1_avg_pric")})
        return res

    def orders(self) -> list[dict]:
        res = []
        for r in self.paged("order-history", {"trd_div": "0", "exec_div": "0", "trd_tm_div_cd": "1", "ord_div_cd": "0"}):
            res.append({"id": str(r.get("occurs1_ord_no", "")).strip().lstrip("0") or "0", "symbol": str(r.get("occurs1_sym", "")).strip(),
                        "side": {"1": "BUY", "2": "SELL"}.get(str(r.get("occurs1_trd_div", "")).strip(), "?"),
                        "kind": str(r.get("occurs1_ord_div_cd", "")).strip(), "status": str(r.get("occurs1_ord_sts", "")).strip(),
                        "quantity": int(float(r.get("occurs1_ord_qty") or 0)), "filled": int(float(r.get("occurs1_exec_qty") or 0)),
                        "remaining": int(float(r.get("occurs1_rem_ord_qty") or 0)), "cancelled": int(float(r.get("occurs1_cxl_qty") or 0)),
                        "exec_price": r.get("occurs1_exec_pric"), "exch_exec_time": r.get("occurs1_exch_exec_tm"),
                        "original_id": str(r.get("occurs1_org_ord_no", "")).strip().lstrip("0") or None})
        return res

    def open_orders(self) -> list[dict]:
        return [o for o in self.orders() if o["remaining"] > 0 and o["kind"] in ("1", "")]


# ----------------------------------------------------------------------------- state
@dataclass
class RunState:
    run_id: str
    created_at: str = field(default_factory=lambda: now_kst().isoformat(timespec="seconds"))
    phase: str = "NEW"
    product: str | None = None
    symbol: str | None = None
    choice_reason: str | None = None
    entry: dict = field(default_factory=dict)
    exit: dict = field(default_factory=dict)
    verify: dict = field(default_factory=dict)
    events: list = field(default_factory=list)
    alerts: list = field(default_factory=list)
    excluded_from_strategy_stats: bool = True


class Store:
    def __init__(self, root: Path = RUNS):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)

    def path(self, run_id):
        return self.root / f"{run_id}.json"

    def load(self, run_id) -> RunState | None:
        p = self.path(run_id)
        return RunState(**json.loads(p.read_text(encoding="utf-8"))) if p.exists() else None

    def save(self, st: RunState):
        p = self.path(st.run_id)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(st.__dict__, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        os.replace(tmp, p)

    def ledger_entries(self, day: str) -> list[str]:
        out = []
        for p in self.root.glob("*.json"):
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
            except ValueError:
                continue
            if d.get("entry", {}).get("sent_at", "").startswith(day) or d.get("entry", {}).get("intent_at", "").startswith(day):
                out.append(d["run_id"])
        return out


class AccountLock:
    def __init__(self, run_id: str, path: Path = LOCK):
        self.run_id, self.path = run_id, path

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, json.dumps({"run_id": self.run_id, "pid": os.getpid(), "at": now_kst().isoformat()}).encode())
            os.close(fd)
        except FileExistsError:
            held = json.loads(self.path.read_text(encoding="utf-8") or "{}")
            if held.get("run_id") != self.run_id:
                raise OrderBlockedError(f"account lock held by another run: {held.get('run_id')}") from None
            # same run id: a previous process of this run died -> resume is allowed
        return self

    def __exit__(self, *a):
        try:
            held = json.loads(self.path.read_text(encoding="utf-8") or "{}")
            if held.get("run_id") == self.run_id:
                self.path.unlink()
        except FileNotFoundError:
            pass


# ----------------------------------------------------------------------------- runner
@dataclass
class Params:
    entry_fill_timeout_s: float = 15.0
    exit_fill_timeout_s: float = 20.0
    poll_s: float = 1.5
    max_exit_attempts: int = 3
    find_unknown_polls: int = 6
    verify_delay_s: float = 5.0


class RoundTrip:
    def __init__(self, t: Transport, store: Store, params: Params = Params(), sleep=time.sleep, clock=now_kst, mono=time.monotonic):
        self.t, self.acct, self.store, self.p, self.sleep, self.clock, self.mono = t, Account(t), store, params, sleep, clock, mono

    def log(self, st: RunState, kind: str, **kw):
        st.events.append({"at": self.clock().isoformat(timespec="milliseconds"), "event": kind, **kw})
        self.store.save(st)

    # -- order helpers
    def _send(self, st, leg: str, symbol: str, side: str, qty: int) -> None:
        if qty < 1 or qty > MAX_QTY:
            raise OrderBlockedError(f"quantity {qty} outside 1..{MAX_QTY}")
        rec = getattr(st, leg)
        rec["pre_ids"] = sorted({o["id"] for o in self.acct.orders()})
        rec.update({"intent": {"symbol": symbol, "side": side, "qty": qty, "type": "MARKET"}, "intent_at": self.clock().isoformat(timespec="milliseconds"),
                    "status": "INTENT_SAVED"})
        self.log(st, f"{leg}_intent_saved", symbol=symbol, side=side, qty=qty)
        try:
            ack = self.t.post("order", {"sym": symbol, "trd_div": SIDE[side], "ord_tp_cd": "2", "ord_qty": str(qty), "ord_pric": "0", "exec_cnd_cd": "1"})
            rec["order_id"] = str(ack.get("ord_no", "")).strip().lstrip("0") or None
            rec["status"] = "SENT" if rec["order_id"] else "SENT_NO_ID"
        except UnknownOutcome as e:
            rec["status"] = "SENT_UNKNOWN"
            rec["unknown_reason"] = str(e)
        rec["sent_at"] = self.clock().isoformat(timespec="milliseconds")
        self.log(st, f"{leg}_sent", status=rec["status"], order_id=rec.get("order_id"))

    def _find(self, st, leg: str) -> dict | None:
        rec = getattr(st, leg)
        intent = rec["intent"]
        for _ in range(self.p.find_unknown_polls):
            orders = self.acct.orders()
            if rec.get("order_id"):
                hit = [o for o in orders if o["id"] == rec["order_id"]]
            else:
                pre = set(rec.get("pre_ids", []))
                hit = [o for o in orders if o["id"] not in pre and o["symbol"] == intent["symbol"] and o["side"] == intent["side"]
                       and o["quantity"] == intent["qty"] and o["kind"] in ("1", "")]
            if len(hit) == 1:
                if not rec.get("order_id"):
                    rec["order_id"] = hit[0]["id"]
                    self.log(st, f"{leg}_order_identified_by_history", order_id=hit[0]["id"])
                return hit[0]
            if len(hit) > 1:
                rec["status"] = "AMBIGUOUS"
                self.log(st, f"{leg}_ambiguous", ids=[h["id"] for h in hit])
                return None
            self.sleep(self.p.poll_s)
        return None

    def _wait_fill(self, st, leg: str, timeout: float) -> dict | None:
        t_end = self.mono() + timeout
        o = None
        while True:
            o = self._find(st, leg)
            if o and o["filled"] >= o["quantity"]:
                return o
            if self.mono() >= t_end:
                return o
            self.sleep(self.p.poll_s)

    def _cancel(self, st, leg: str, o: dict) -> dict | None:
        self.log(st, f"{leg}_cancel_sent", order_id=o["id"], remaining=o["remaining"])
        try:
            self.t.post("cancel", {"sym": o["symbol"], "trd_div": SIDE[o["side"]], "ord_qty": str(o["remaining"]), "org_ord_no": o["id"].zfill(10)})
        except UnknownOutcome as e:
            self.log(st, f"{leg}_cancel_unknown", reason=str(e))
        for _ in range(self.p.find_unknown_polls):
            self.sleep(self.p.poll_s)
            cur = [x for x in self.acct.orders() if x["id"] == o["id"]]
            if cur and cur[0]["remaining"] == 0:
                self.log(st, f"{leg}_cancel_confirmed", filled=cur[0]["filled"], cancelled=cur[0]["cancelled"])
                return cur[0]
        return None

    def held(self, symbol: str) -> dict | None:
        p = [x for x in self.acct.positions() if x["symbol"] == symbol]
        return p[0] if p else None

    # -- main
    def run(self, run_id: str, product: str, symbol: str, choice_reason: str, *, preflight_ok: bool) -> RunState:
        st = self.store.load(run_id) or RunState(run_id=run_id)
        if st.phase in ("SUCCESS", "ENTRY_NOT_FILLED_DONE", "ABORTED_PREFLIGHT"):
            self.log(st, "noop_already_terminal", phase=st.phase)
            return st
        with AccountLock(run_id):
            if st.phase == "NEW":
                if not preflight_ok:
                    st.phase = "ABORTED_PREFLIGHT"
                    self.log(st, "preflight_failed")
                    return st
                day = self.clock().strftime("%Y-%m-%d")
                others = [r for r in self.store.ledger_entries(day) if r != run_id]
                if others:
                    raise OrderBlockedError(f"another run already sent an entry today: {others}")
                if self.acct.positions() or self.acct.open_orders():
                    st.phase = "ABORTED_PREFLIGHT"
                    self.log(st, "account_not_clear")
                    return st
                st.product, st.symbol, st.choice_reason = product, symbol, choice_reason
                st.phase = "ENTRY"
                self._send(st, "entry", symbol, "BUY", 1)
            if st.phase == "ENTRY":
                o = self._wait_fill(st, "entry", self.p.entry_fill_timeout_s)
                if o is None:
                    h = self.held(st.symbol)
                    if h and h["side"] == "BUY":
                        st.entry["status"] = "FILLED_ORDER_UNIDENTIFIED"
                        st.entry["filled"] = h["quantity"]
                        self.log(st, "entry_position_without_order_record", qty=h["quantity"])
                    elif st.entry.get("status") == "AMBIGUOUS":
                        st.phase = "BLOCKED_TRACKING"
                        st.alerts.append("several matching entry orders")
                        self.log(st, "blocked_entry_ambiguous")
                        return st
                    else:
                        st.entry["status"] = "NOT_FOUND"
                        st.phase = "VERIFY"
                        self.log(st, "entry_not_found_assume_not_sent")
                elif o["filled"] < o["quantity"]:
                    c = self._cancel(st, "entry", o)
                    if c is None:
                        st.phase = "BLOCKED_TRACKING"
                        st.alerts.append("entry cancel not confirmed")
                        self.log(st, "blocked_entry_cancel_unconfirmed")
                        return st
                    st.entry.update({"status": "PARTIAL_OR_UNFILLED_CANCELLED", "filled": c["filled"]})
                else:
                    st.entry.update({"status": "FILLED", "filled": o["filled"], "fill_price": o.get("exec_price"), "exch_exec_time": o.get("exch_exec_time")})
                    self.log(st, "entry_filled", price=o.get("exec_price"))
                if st.phase == "ENTRY":
                    st.phase = "EXIT" if st.entry.get("filled", 0) > 0 else "VERIFY"
                    self.store.save(st)
            if st.phase == "EXIT":
                for attempt in range(1, self.p.max_exit_attempts + 1):
                    h = self.held(st.symbol)
                    open_mine = [o for o in self.acct.open_orders() if o["symbol"] == st.symbol]
                    if open_mine:
                        for o in open_mine:
                            if self._cancel(st, "exit", o) is None:
                                st.phase = "BLOCKED_TRACKING"
                                st.alerts.append("open order on symbol could not be cancelled")
                                self.log(st, "blocked_open_order")
                                return st
                        h = self.held(st.symbol)
                    if not h:
                        self.log(st, "exit_nothing_held", attempt=attempt)
                        break
                    qty = h["closable"] or h["quantity"]
                    side = "SELL" if h["side"] == "BUY" else "BUY"
                    st.exit = {"attempt": attempt, "history": st.exit.get("history", []) + ([dict(st.exit)] if st.exit.get("intent") else [])}
                    self._send(st, "exit", st.symbol, side, qty)
                    o = self._wait_fill(st, "exit", self.p.exit_fill_timeout_s)
                    if o and o["filled"] >= o["quantity"]:
                        st.exit.update({"status": "FILLED", "filled": o["filled"], "fill_price": o.get("exec_price"), "exch_exec_time": o.get("exch_exec_time")})
                        self.log(st, "exit_filled", price=o.get("exec_price"))
                        break
                    if o and o["remaining"] > 0:
                        self._cancel(st, "exit", o)
                    self.log(st, "exit_retry", attempt=attempt)
                st.phase = "VERIFY"
                self.store.save(st)
            if st.phase in ("VERIFY",):
                self.sleep(self.p.verify_delay_s)   # second look after a delay: late fills / late history rows
                pos = [x for x in self.acct.positions() if x["symbol"] == st.symbol] if st.symbol else self.acct.positions()
                opn = [o for o in self.acct.open_orders() if o["symbol"] == st.symbol] if st.symbol else self.acct.open_orders()
                st.verify = {"at": self.clock().isoformat(timespec="seconds"), "positions_on_symbol": pos, "open_orders_on_symbol": opn,
                             "account_positions_total": len(self.acct.positions()), "account_open_orders_total": len(self.acct.open_orders())}
                if not pos and not opn:
                    st.phase = "SUCCESS" if st.entry.get("filled", 0) > 0 else "ENTRY_NOT_FILLED_DONE"
                else:
                    st.phase = "UNRESOLVED"
                    st.alerts.append(f"residual position/order on {st.symbol}: {pos} {opn}")
                self.log(st, "verified", phase=st.phase)
        return st


# ----------------------------------------------------------------------------- preflight (read-only)
def hhmm(t: datetime) -> str:
    return t.strftime("%H:%M")


def preflight(t: Transport, clock=now_kst, snap_gap_s: float = 6.0, sleep=time.sleep) -> dict:
    acct = Account(t)
    now = clock()
    out = {"checked_at": now.isoformat(timespec="seconds"), "host": DEMO_HOST, "checks": [], "candidates": [], "choice": None}
    def chk(item, ok, detail):
        out["checks"].append({"item": item, "status": "PASS" if ok else "FAIL", "detail": detail})
        return ok
    pos, opn = acct.positions(), acct.open_orders()
    chk("account positions = 0 (whole account)", not pos, f"{len(pos)} positions")
    chk("account open orders = 0 (whole account)", not opn, f"{len(opn)} open orders")
    weekday = now.weekday() < 5
    chk("weekday", weekday, now.strftime("%a"))
    dep = {}
    try:
        d = t.post("deposit", {"biz_dt": now.strftime("%Y%m%d")})
        dep = {"ord_psb_tot_amt": float(d.get("ord_psb_tot_amt") or 0)}
        chk("deposit read", True, f"orderable cash ~{round(dep['ord_psb_tot_amt'] / 1e7) * 1e7:,.0f} KRW")
    except Exception as e:  # noqa: BLE001
        chk("deposit read", False, str(e)[:120])
    first = {}
    for a, prd in PRD.items():
        try:
            rs = [r for r in rows(t.post("price-all-futures", {"prd": prd})) if r.get("occurs1_exp_mon") and "SP" not in (r.get("occurs1_sym_nm") or "")]
            fr = max(rs, key=lambda r: float(r.get("occurs1_opint") or 0))
            first[a] = {"sym": fr["occurs1_sym_exch"].strip(), "trd_qty": float(fr.get("occurs1_trd_qty") or 0), "at": clock().isoformat(timespec="milliseconds"),
                        "bid": float(fr.get("occurs1_bid_pric") or 0), "ask": float(fr.get("occurs1_ask_pric") or 0),
                        "bid_qty": float(fr.get("occurs1_bid_qty") or 0), "ask_qty": float(fr.get("occurs1_ask_qty") or 0), "lst_trd_dt": fr.get("occurs1_lst_trd_dt")}
        except Exception as e:  # noqa: BLE001
            first[a] = {"error": str(e)[:120]}
    sleep(snap_gap_s)
    for a, prd in PRD.items():
        f = first.get(a, {})
        cand = {"product": a, **{k: f.get(k) for k in ("sym", "bid", "ask", "bid_qty", "ask_qty", "lst_trd_dt")}, "reasons": []}
        if "error" in f:
            cand["reasons"].append("quote error: " + f["error"])
            out["candidates"].append(cand)
            continue
        try:
            d = t.post("price", {"sym": f["sym"]})
            trd2 = float(d.get("trd_qty") or 0)
            bid2, ask2 = float(d.get("bid_pric") or 0), float(d.get("ask_pric") or 0)
        except Exception as e:  # noqa: BLE001
            cand["reasons"].append("price error: " + str(e)[:80])
            out["candidates"].append(cand)
            continue
        tick = C.UNIVERSE[a]["tick"]
        cand.update({"bid2": bid2, "ask2": ask2, "trd_qty_1": f["trd_qty"], "trd_qty_2": trd2, "snap2_at": clock().isoformat(timespec="milliseconds"),
                     "spread_ticks": round((ask2 - bid2) / tick, 2) if bid2 > 0 and ask2 > 0 else None,
                     "depth_min": min(f["bid_qty"], f["ask_qty"])})
        fresh = trd2 > f["trd_qty"] or (bid2, ask2) != (f["bid"], f["ask"])
        two_sided = bid2 > 0 and ask2 > bid2 and f["bid_qty"] > 0 and f["ask_qty"] > 0
        end = datetime.strptime(now.strftime("%Y-%m-%d ") + CONTINUOUS_END[a], "%Y-%m-%d %H:%M").replace(tzinfo=KST)
        remaining = (end - clock()).total_seconds() / 60
        expiry_today = str(f.get("lst_trd_dt")) == now.strftime("%Y%m%d")
        try:
            oq = t.post("orderable-quantity", {"ord_sts": "1", "rt_tp": "2", "sym": f["sym"], "trd_div": "1", "ord_pric": f"{ask2:.2f}"})
            oq_buy = int(float(oq.get("ord_psb_qty") or 0))
        except Exception as e:  # noqa: BLE001
            oq_buy = 0
            cand["reasons"].append("orderable error: " + str(e)[:80])
        notional = ask2 * C.UNIVERSE[a]["multiplier"]
        margin = notional * json.loads(C.MARGIN_FILE.read_text(encoding="utf-8"))["rates"][a]["consignment"]
        cand.update({"fresh": fresh, "two_sided": two_sided, "continuous_minutes_left": round(remaining, 1), "expiry_today": expiry_today,
                     "orderable_buy": oq_buy, "notional_krw": notional, "margin_krw_est": margin,
                     "risk_note": "connection check: 1 contract held seconds; loss bound ~ spread + a few ticks"})
        if not fresh:
            cand["reasons"].append("quote not observed updating within the gap")
        if not two_sided:
            cand["reasons"].append("not two-sided")
        if remaining < MIN_REMAINING_MIN:
            cand["reasons"].append(f"continuous trading left {remaining:.0f} min < {MIN_REMAINING_MIN}")
        if expiry_today:
            cand["reasons"].append("expiry day")
        if oq_buy < 1:
            cand["reasons"].append("orderable buy < 1")
        if dep and margin > 0.5 * dep.get("ord_psb_tot_amt", 0):
            cand["reasons"].append("margin > 50% of orderable cash")
        cand["eligible"] = not cand["reasons"]
        out["candidates"].append(cand)
    el = [c for c in out["candidates"] if c.get("eligible")]
    if el:
        el.sort(key=lambda c: (c["spread_ticks"], -c["depth_min"], PRD[c["product"]]))
        ch = el[0]
        out["choice"] = {"product": ch["product"], "symbol": ch["sym"], "side": "BUY", "qty": 1,
                         "reason": f"no natural signal (v1 RESEARCH_ONLY) -> test BUY 1 on narrowest spread {ch['spread_ticks']} ticks, depth {ch['depth_min']:.0f}"}
    out["all_pass"] = all(c["status"] == "PASS" for c in out["checks"]) and out["choice"] is not None
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["preflight", "run", "status"])
    ap.add_argument("--run-id")
    a = ap.parse_args(argv)
    store = Store()
    if a.cmd == "status":
        print(json.dumps(store.load(a.run_id).__dict__, ensure_ascii=False, indent=1, default=str))
        return 0
    t = NHDemoTransport()
    pf = preflight(t)
    day = now_kst().strftime("%Y%m%d")
    C.write_json(C.DATA / "demo_runs" / f"preflight_{now_kst():%Y%m%d_%H%M%S}.json", pf)
    print(json.dumps({k: pf[k] for k in ("checks", "choice", "all_pass")}, ensure_ascii=False, indent=1))
    if a.cmd == "preflight":
        return 0
    if os.environ.get("E2A_DEMO_ROUNDTRIP_DATE") != day:
        print("refused: set E2A_DEMO_ROUNDTRIP_DATE to today's date (YYYYMMDD) for the single authorised round trip")
        return 2
    existing = store.load(a.run_id)
    if existing is None and not pf["all_pass"]:
        st = RunState(run_id=a.run_id, phase="ABORTED_PREFLIGHT")
        st.events.append({"event": "preflight_failed", "preflight": pf})
        store.save(st)
        print("preflight failed: no order sent")
        return 3
    ch = pf["choice"] or {}
    rt = RoundTrip(t, store)
    st = rt.run(a.run_id, (existing.product if existing else ch.get("product")), (existing.symbol if existing else ch.get("symbol")),
                (existing.choice_reason if existing else ch.get("reason")), preflight_ok=pf["all_pass"] or existing is not None)
    st_d = dict(st.__dict__)
    st_d["transport_calls"] = t.calls
    store.save(st)
    C.write_json(C.DATA / "demo_runs" / f"{a.run_id}_calls.json", t.calls)
    print(json.dumps({k: st_d[k] for k in ("run_id", "phase", "product", "symbol", "entry", "exit", "verify", "alerts")}, ensure_ascii=False, indent=1, default=str))
    return 0 if st.phase in ("SUCCESS", "ENTRY_NOT_FILLED_DONE") else 1


if __name__ == "__main__":
    sys.exit(main())
