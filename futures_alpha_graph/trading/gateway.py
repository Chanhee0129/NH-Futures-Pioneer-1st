"""NH DEMO order gateway — the ONLY module containing an order path.

An order can only leave this process when ALL of the following hold:
  1. the credential file says NH_ENV=DEMO and the host is apidemo.futures.co.kr (REAL is impossible);
  2. the gateway was constructed with enable_orders=True;
  3. environment variable FAG_ENABLE_DEMO_ORDERS == "1";
  4. a valid operator approval (trading/approval.py) matches the frozen strategy spec;
  5. the kill-switch file does not exist;
  6. the risk layer's pre_trade check passed (enforced by the engine).
Send results that are not clearly ACKed are reported as UNKNOWN and are never re-sent automatically.
"""
from __future__ import annotations

import os
import re

from futures_alpha_graph.connectors.nh_readonly import DEMO_HOST, NHError, NHReadOnly
from futures_alpha_graph.risk.limits import kill_switch_on

ORDER_PATH = "/trade/v1/overseas/order"


class OrderBlocked(RuntimeError):
    pass


class DemoGateway:
    def __init__(self, *, enable_orders: bool = False, approval: dict | None = None, reader: NHReadOnly | None = None):
        self.reader = reader or NHReadOnly("overseas", allow_account_reads=True, cache=False)
        self.enable_orders = enable_orders is True
        self.approval = approval
        self.sent: list[dict] = []

    # ------------------------------------------------------------------ gates
    def order_gate(self) -> tuple[bool, str]:
        if not self.enable_orders:
            return False, "gateway constructed with orders disabled (default)"
        if os.environ.get("FAG_ENABLE_DEMO_ORDERS") != "1":
            return False, "FAG_ENABLE_DEMO_ORDERS is not 1"
        if not self.approval or not self.approval.get("valid"):
            return False, "no valid operator approval"
        if kill_switch_on():
            return False, "kill switch present"
        if DEMO_HOST != "https://apidemo.futures.co.kr":
            return False, "host is not the NH DEMO host"
        return True, "ok"

    # ------------------------------------------------------------------ reads
    def positions(self) -> list[dict]:
        rows = self.reader.paged("open-interest", {}, use_cache=False)
        out = []
        for r in rows:
            side = str(r.get("occurs1_trd_tp") or "").strip()
            q = int(float(r.get("occurs1_opint_qty") or 0))
            out.append({"symbol": str(r.get("occurs1_sym") or "").strip(), "qty": q if side == "1" else -q})
        return out

    def orders(self) -> list[dict]:
        rows = self.reader.paged("order-history", {"inq_div": "0", "trd_div_cd": "0", "prd_cd": ""}, use_cache=False)
        out = []
        for r in rows:
            out.append({"order_id": str(r.get("occurs1_ord_no") or "").strip().lstrip("0"),
                        "symbol": str(r.get("occurs1_sym") or "").strip(),
                        "side": {"1": "BUY", "2": "SELL"}.get(str(r.get("occurs1_trd_tp") or "").strip(), "?"),
                        "qty": r.get("occurs1_ord_qty"), "filled": r.get("occurs1_exec_qty"),
                        "remaining": r.get("occurs1_ord_rem_qty"), "avg_price": r.get("occurs1_ord_avg_pric"),
                        "status": r.get("occurs1_ord_sts")})
        return out

    # ------------------------------------------------------------------ write (gated)
    def market_order(self, symbol: str, side: str, qty: int, *, signal_id: str) -> dict:
        ok, why = self.order_gate()
        if not ok:
            raise OrderBlocked(why)
        allowed = set(self.approval.get("symbols", []))
        if symbol not in allowed or qty < 1 or qty > int(self.approval.get("max_contracts_per_leg", 1)):
            raise OrderBlocked("symbol/quantity outside the operator approval")
        if side not in ("BUY", "SELL") or not re.fullmatch(r"[A-Z0-9]{2,12}", symbol):
            raise OrderBlocked("invalid order fields")
        body = {"qt_div_cd": "1", "sym": symbol, "trd_div_cd": "1" if side == "BUY" else "2", "glb_ord_tp_cd": "1",
                "ord_qty": str(qty), "ord_pric": "0", "stop_pric": "", "org_ord_no": "0"}
        r = self.reader
        if not r._token:
            r.authenticate()
        try:
            status, data = r._post(ORDER_PATH, body)      # single attempt, no retry
        except NHError:
            rec = {"signal_id": signal_id, "symbol": symbol, "side": side, "qty": qty, "outcome": "UNKNOWN",
                   "code": "TRANSPORT_ERROR"}
            self.sent.append(rec)
            return rec
        oid = str((data or {}).get("ord_no") or "").strip().lstrip("0")
        code = next((c for c in r._codes(data or {}) if not r._ok_code(c)), "")
        if oid.isdigit() and status == 200:
            outcome = "ACK"
        elif status == 200 and code:
            outcome = "REJECTED"
        else:
            outcome = "UNKNOWN"
        rec = {"signal_id": signal_id, "symbol": symbol, "side": side, "qty": qty, "outcome": outcome,
               "order_id": oid or None, "code": code or ("OK" if status == 200 else f"HTTP_{status}")}
        self.sent.append(rec)
        return rec
