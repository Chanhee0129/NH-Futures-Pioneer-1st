"""NH Futures overseas REST client for AI Futures League (DEMO host only).

Adapted from two reviewed clients in this repository:
  * futures_alpha_graph/connectors/nh_readonly.py  (read-only allowlist, redaction)
  * week06/trading/nh.py                           (order body, no POST retry, ACK != fill)

Safety properties (tested in tests/test_nh_client.py):
  * Host is fixed to https://apidemo.futures.co.kr. The credential file must say NH_ENV=DEMO and may not point at
    any other host. There is no REAL host string anywhere in this package.
  * Read endpoints are allowlisted. The order endpoint is reachable only through `send_order(permit, ...)`, where
    `permit` must be issued by execution.approval.ApprovalGate for today's date, this account tag and the frozen
    config hash. `orders_enabled` is False unless the caller explicitly arms it with such a permit source.
  * An order POST is never retried. Timeout / unparseable response => outcome UNKNOWN; the caller must reconcile via
    order-history before doing anything else.
  * App key, secret and token are kept in memory only and redacted from error text. Account numbers are never
    returned by helper methods (deposit_view keeps numeric balance fields only).
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import requests

from ..settings import KST, ConfigError, credential_file, parse_env_file, iso

DEMO_HOST = "https://apidemo.futures.co.kr"
TOKEN_PATH = "/auth-service/v1/token"
ORDER_PATH = "/trade/v1/overseas/order"
MARKET_APIS = {"price", "bid-price", "chart-minute", "chart-daily", "product-detail", "market-operations",
               "product-expiry"}
ACCOUNT_APIS = {"open-interest", "order-history", "deposit", "orderable-quantity"}
KEY_NAME = "NH_DEMO_OVERSEAS_APP_KEY"
SECRET_NAME = "NH_DEMO_OVERSEAS_APP_SECRET"
DEPOSIT_NUMERIC = ("dps_aset_amt", "ord_psb_amt", "cls_pl_amt", "fee", "etc_fee", "ref_exrt",
                   "tot_acc_aset_wth_amt", "evl_pl_amt", "opt_evl_amt", "wth_psb_amt")


class NHError(RuntimeError):
    """Error text never contains credentials."""


@dataclass
class CallRecord:
    api: str
    status: int | str
    code: str
    rows: int
    at: str
    ms: int


def ok_code(code: str) -> bool:
    code = str(code or "").strip()
    return code in ("", "EGW002") or (code.isdecimal() and int(code) == 0)


def codes(data: dict) -> list[str]:
    return [str(data.get(k) or "").strip() for k in ("errorCode", "msg_cd", "err_cd")]


def num(value) -> float | None:
    try:
        if value is None or isinstance(value, bool):
            return None
        s = str(value).strip().replace(",", "")
        return float(s) if s not in ("", "-") else None
    except ValueError:
        return None


def order_id(value) -> str | None:
    v = str(value or "").strip()
    return str(int(v)) if re.fullmatch(r"\d{1,30}", v) and int(v) > 0 else None


@dataclass
class NHDemoClient:
    min_interval: float = 0.3                    # NH guidance ~10 req/s; we stay far below
    session: requests.Session | None = None
    env_file: Path | None = None
    calls: list[CallRecord] = field(default_factory=list)

    def __post_init__(self):
        path = self.env_file or credential_file("nh_overseas_demo")
        if path is None or not Path(path).exists():
            raise ConfigError("NH overseas DEMO credential path is not configured (configs/local.json)")
        values = parse_env_file(Path(path))
        if values.get("NH_ENV", "").strip().upper() != "DEMO":
            raise ConfigError("credential file must declare NH_ENV=DEMO")
        for k, v in values.items():
            if k.startswith("NH_") and (k.endswith("URL") or k.endswith("HOST")) and v.strip():
                if not v.strip().rstrip("/").startswith(("https://apidemo.futures.co.kr",
                                                         "wss://apidemo.futures.co.kr")):
                    raise ConfigError("non-DEMO host configured in credential file")
        self._key = values.get(KEY_NAME, "").strip()
        self._secret = values.get(SECRET_NAME, "").strip()
        if not self._key or not self._secret:
            raise ConfigError("overseas DEMO app key/secret missing")
        # Non-reversible tag that binds approvals to this credential without revealing it.
        self.account_tag = hashlib.sha256(("afl:" + self._key).encode()).hexdigest()[:12]
        self._token: str | None = None
        self._lock = threading.RLock()
        self._last = 0.0
        self._session = self.session or requests.Session()
        self._session.mount("https://", requests.adapters.HTTPAdapter(max_retries=0))
        self.environment = "DEMO"
        self.last_received: datetime | None = None

    # ------------------------------------------------------------------ transport
    def _redact(self, text: str) -> str:
        for s in (self._key, self._secret, self._token):
            if s:
                text = text.replace(s, "<redacted>")
        return text

    def _post(self, path: str, body: dict, *, form=False, timeout=(5, 15)) -> tuple[int, dict | None]:
        allowed = {TOKEN_PATH, ORDER_PATH} | {"/trade/v1/overseas/" + a for a in MARKET_APIS | ACCOUNT_APIS}
        if path not in allowed:
            raise NHError("path not in allowlist")
        with self._lock:
            wait = self.min_interval - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            headers = {"Accept": "application/json"}
            if self._token:
                headers["Authorization"] = "Bearer " + self._token
            kw = {"headers": headers, "timeout": timeout, "allow_redirects": False}
            kw["data" if form else "json"] = body
            t0 = time.monotonic()
            try:
                r = self._session.post(DEMO_HOST + path, **kw)
            except requests.RequestException as e:
                self.calls.append(CallRecord(path.rsplit("/", 1)[-1], "TRANSPORT", type(e).__name__, 0, iso(),
                                             int((time.monotonic() - t0) * 1000)))
                raise NHError(self._redact(f"transport error on {path.rsplit('/', 1)[-1]}: {type(e).__name__}")) from None
            self.last_received = datetime.now(KST)
            data = None
            for enc in ("utf-8", "cp949"):
                try:
                    data = json.loads(r.content.decode(enc))
                    break
                except (UnicodeDecodeError, ValueError):
                    continue
            data = data if isinstance(data, dict) else None
            bad = next((c for c in codes(data or {}) if not ok_code(c)), "")
            rows = data.get("Occurs1") if data else None
            self.calls.append(CallRecord(path.rsplit("/", 1)[-1], r.status_code, bad or "OK",
                                         len(rows) if isinstance(rows, list) else 0, iso(),
                                         int((time.monotonic() - t0) * 1000)))
            return r.status_code, data

    def authenticate(self) -> None:
        status, data = self._post(TOKEN_PATH, {"grant_type": "client_credentials", "appkey": self._key,
                                               "appsecret": self._secret}, form=True)
        token = (data or {}).get("access_token")
        if status != 200 or not isinstance(token, str) or not token or any(c.isspace() for c in token):
            raise NHError(f"DEMO token request failed (HTTP {status})")
        if str((data or {}).get("token_type", "Bearer")).lower() != "bearer":
            raise NHError("unexpected token type")
        self._token = token

    @property
    def authenticated(self) -> bool:
        return bool(self._token)

    def read(self, api: str, body: dict) -> dict:
        if api not in MARKET_APIS | ACCOUNT_APIS:
            raise NHError(f"endpoint not allowed: {api}")
        if not self._token:
            self.authenticate()
        path = "/trade/v1/overseas/" + api
        status, data = self._post(path, body)
        if status == 401:
            self.authenticate()
            status, data = self._post(path, body)
        bad = next((c for c in codes(data or {}) if not ok_code(c)), "")
        if status != 200 or data is None or bad:
            msg = (data or {}).get("msg") or (data or {}).get("err_msg") or ""
            raise NHError(self._redact(f"{api} HTTP {status} code={bad or '-'} {str(msg)[:60]}"))
        return data

    @staticmethod
    def rows(data: dict) -> list[dict]:
        rows = data.get("Occurs1")
        if rows is None:
            return []
        if not isinstance(rows, list):
            raise NHError("unexpected Occurs1 shape")
        return [r for r in rows if isinstance(r, dict)]

    @staticmethod
    def cursor(data: dict) -> str:
        v = str(data.get("nxt_key") or "").strip()
        return "" if not v or set(v) <= {"0"} or set(v) <= {"9"} else v

    def paged(self, api: str, body: dict, *, max_pages=20) -> list[dict]:
        out, seen, cur = [], set(), body.get("nxt_key", "")
        for _ in range(max_pages):
            data = self.read(api, {**body, "nxt_key": cur})
            page = self.rows(data)
            out.extend(page)
            nxt = self.cursor(data)
            if not nxt or not page or nxt in seen or nxt == cur:
                return out
            seen.add(nxt)
            cur = nxt
        raise NHError(f"{api}: page limit reached without end of list")

    # ------------------------------------------------------------------ typed reads
    def book(self, exch: str, sym: str) -> dict:
        raw = self.read("bid-price", {"exch_cd": exch, "sym": sym})
        if str(raw.get("sym") or "").strip() != sym:
            raise NHError("BOOK_IDENTITY_MISMATCH")
        bid, ask = num(raw.get("bid_pric_1")), num(raw.get("ask_pric_1"))
        return {"symbol": sym, "bid": bid, "ask": ask, "bid_qty": num(raw.get("bid_qty_1")),
                "ask_qty": num(raw.get("ask_qty_1")), "quote_time_kst": str(raw.get("qt_rcv_tm") or ""),
                "biz_dt": str(raw.get("biz_dt") or ""), "received_at": iso(self.last_received)}

    def minute_bars(self, exch: str, sym: str, *, minutes: int = 5, pages: int = 1) -> list[dict]:
        now = datetime.now(KST)
        # NH honours inq_strt_dt here; the first page holds the LATEST 495 bars (newest first), so a 10-day window
        # with one page always contains the most recent bars (verified 2026-11-30: today-only returned 1 row).
        start = (now - timedelta(days=10)).strftime("%Y%m%d")
        body = {"exch_cd": exch, "sym": sym, "inq_strt_dt": start, "strt_tm": "000000",
                "inq_ed_dt": now.strftime("%Y%m%d"), "ed_tm": now.strftime("%H%M%S"), "req_qty": "495",
                "dcnt": str(minutes), "cidx_yn": "0", "nxt_key": "99999999"}
        rows: list[dict] = []
        for _ in range(pages):
            data = self.read("chart-minute", body)
            rows.extend(self.rows(data))
            nxt = self.cursor(data)
            if not nxt:
                break
            body = {**body, "nxt_key": nxt}
        return rows

    def expiry(self, sym: str) -> dict | None:
        rows = self.paged("product-expiry", {"nxt_key": "", "fut_opt_div_cd": "F", "rem_dy": "999", "sym": sym},
                          max_pages=3)
        match = [r for r in rows if str(r.get("occurs1_sym") or "").strip() == sym]
        return match[0] if len(match) == 1 else None

    def deposit_view(self) -> dict:
        dep = self.read("deposit", {"cur_cd": "USD", "cvs_div": "1"})
        out = {"cur_cd": dep.get("cur_cd"), "biz_dt": dep.get("biz_dt")}
        for k in DEPOSIT_NUMERIC:
            if k in dep:
                out[k] = num(dep.get(k))
        return out

    def positions(self) -> list[dict]:
        out = []
        for r in self.paged("open-interest", {"nxt_key": ""}):
            side = {"1": "LONG", "2": "SHORT"}.get(str(r.get("occurs1_trd_tp") or "").strip(), "UNKNOWN")
            out.append({"symbol": str(r.get("occurs1_sym") or "").strip(), "side": side,
                        "qty": num(r.get("occurs1_opint_qty")) or 0,
                        "avg_price": num(r.get("occurs1_avg_pric") or r.get("occurs1_opint_avg_pric"))})
        return out

    def orders(self, *, pending_only=False) -> list[dict]:
        args = {"nxt_key": "", "inq_div": "3" if pending_only else "0", "trd_div_cd": "0", "prd_cd": ""}
        out = []
        for r in self.paged("order-history", args):
            oid = order_id(r.get("occurs1_ord_no"))
            if oid is None:
                continue
            side = {"1": "LONG", "2": "SHORT"}.get(str(r.get("occurs1_trd_tp") or r.get("occurs1_trd_div_cd") or "").strip(),
                                                   "UNKNOWN")
            status = {"1": "ACCEPTED", "3": "ACCEPTED", "4": "PARTIALLY_FILLED", "6": "FILLED", "8": "CANCELLED",
                      "9": "REJECTED"}.get(str(r.get("occurs1_ord_sts") or "").strip(), "UNKNOWN")
            out.append({"order_id": oid, "symbol": str(r.get("occurs1_sym") or "").strip(), "side": side,
                        "qty": num(r.get("occurs1_ord_qty")) or 0, "filled": num(r.get("occurs1_exec_qty")) or 0,
                        "remaining": num(r.get("occurs1_ord_rem_qty")) or 0, "status": status,
                        "avg_price": num(r.get("occurs1_ord_avg_pric"))})
        return out

    def orderable(self, sym: str, price: float | None = None) -> dict:
        data = self.read("orderable-quantity", {"sym": sym, "glb_ord_tp_cd": "2" if price else "1",
                                                "ord_pric": str(price) if price else "0", "stop_pric": ""})
        return {"buy": num(data.get("new_buy_ord_psb_qty")), "sell": num(data.get("new_sel_ord_psb_qty")),
                "cur_cd": data.get("cur_cd")}

    # ------------------------------------------------------------------ order path
    def send_order(self, permit, *, sym: str, side: str, qty: int, closing: bool,
                   limit_price: float | None = None, cancel_order_id: str | None = None) -> dict:
        """Submit ONE order to NH DEMO. `permit` must be a fresh execution.approval.OrderPermit.

        Returns {"outcome": ACK|REJECTED|UNKNOWN, "order_id", "code"}; ACK means accepted, not filled.
        """
        from .approval import OrderPermit  # local import keeps this module importable for read-only use
        if not isinstance(permit, OrderPermit) or not permit.valid_for(self.account_tag, sym, side, qty, closing):
            raise NHError("order refused: no valid DEMO permit")
        if side not in ("LONG", "SHORT") or type(qty) is not int or qty != 1:
            raise NHError("order refused: only 1-contract LONG/SHORT orders are allowed")
        if not self._token:
            raise NHError("order refused: not authenticated")
        body = {"qt_div_cd": "3" if cancel_order_id else "1", "sym": sym,
                "trd_div_cd": "1" if side == "LONG" else "2",
                "glb_ord_tp_cd": "2" if limit_price else "1", "ord_qty": str(qty),
                "ord_pric": str(limit_price) if limit_price else "0", "stop_pric": "",
                "org_ord_no": cancel_order_id or "0"}
        permit.consume()
        try:
            status, data = self._post(ORDER_PATH, body, timeout=(5, 10))   # never retried
        except NHError:
            return {"outcome": "UNKNOWN", "order_id": None, "code": "TRANSPORT_ERROR"}
        oid = order_id((data or {}).get("ord_no"))
        bad = next((c for c in codes(data or {}) if not ok_code(c)), "")
        if oid is not None and not bad:
            return {"outcome": "ACK", "order_id": oid, "code": "OK"}
        if status == 200 and bad:
            return {"outcome": "REJECTED", "order_id": None, "code": re.sub(r"[^A-Za-z0-9_-]", "", bad)[:20]}
        return {"outcome": "UNKNOWN", "order_id": oid, "code": "RESPONSE_UNVERIFIED"}

    def call_summary(self) -> dict:
        return {"calls": len(self.calls), "errors": [c.__dict__ for c in self.calls if c.code != "OK"][:30],
                "endpoints": sorted({c.api for c in self.calls})}
