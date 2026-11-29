"""Read-only NH Futures REST client for research (DEMO host only).

Reused from futures_alpha_graph/connectors/nh_readonly.py (branch feature/futures-alpha-graph-beta 420976e),
with ETF Flow Lab paths. No order, modify or cancel endpoint exists in this module.

Design rules
------------
* Only the NH DEMO host is reachable; the credential file must say NH_ENV=DEMO.
* The path allowlist contains market-data endpoints and (separately, opt-in) account *read* endpoints.
  There is no order, modify or cancel path in this module, so nothing here can place an order.
* App key, secret and access token are kept in memory only and are redacted from every error message.
* Raw market-data responses are cached under artifacts/raw/nh/<api>/<sha>.json for reproducibility.
  Account read responses are never cached.

Endpoint paths follow the NH Open API catalog (`/trade/v1/<market>/<api>`) and request fields follow
NHFutures/Rest-Api-SDK docs/API.md.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import requests

from etf_flow_lab.settings import RAW, ConfigError, credential_file, parse_env_file, now_kst_iso

DEMO_HOST = "https://apidemo.futures.co.kr"
TOKEN_PATH = "/auth-service/v1/token"

MARKET_APIS = {
    "overseas": {"price", "bid-price", "chart-daily", "chart-minute", "product-detail",
                 "market-operations", "product-expiry"},
    "domestic": {"price", "price-bid", "chart-daily", "chart-minute", "price-all-futures",
                 "product-detail", "price-night"},
}
ACCOUNT_READ_APIS = {
    "overseas": {"open-interest", "order-history", "deposit", "orderable-quantity", "order-error"},
    "domestic": {"open-interest", "order-history", "deposit", "orderable-quantity", "order-error"},
}
CRED_KEYS = {
    "overseas": ("EFL_NH_OVERSEAS_ENV", "NH_DEMO_OVERSEAS_APP_KEY", "NH_DEMO_OVERSEAS_APP_SECRET"),
    "domestic": ("EFL_NH_DOMESTIC_ENV", "NH_APP_KEY", "NH_APP_SECRET"),
}


class NHError(RuntimeError):
    """Error without credential material."""


@dataclass
class CallLog:
    api: str
    market: str
    status: int | str
    code: str
    rows: int
    at: str
    cached: bool = False


@dataclass
class NHReadOnly:
    market: str                         # "overseas" | "domestic"
    allow_account_reads: bool = False
    min_interval: float = 0.25          # NH quote limit is 10/s; stay well below it
    cache: bool = True
    session: requests.Session | None = None
    calls: list[CallLog] = field(default_factory=list)

    def __post_init__(self):
        if self.market not in MARKET_APIS:
            raise ConfigError("market must be overseas or domestic")
        env_name, key_name, secret_name = CRED_KEYS[self.market]
        path = credential_file(env_name)
        if path is None or not path.exists():
            raise ConfigError(f"{env_name} is not set or the file does not exist")
        values = parse_env_file(path)
        if values.get("NH_ENV", "DEMO").strip().upper() != "DEMO":
            raise ConfigError("only NH_ENV=DEMO credential files are accepted")
        for k, v in values.items():
            if k.startswith("NH_") and (k.endswith("URL") or k.endswith("HOST")) and v.strip():
                if not v.strip().rstrip("/").startswith(("https://apidemo.futures.co.kr", "wss://apidemo.futures.co.kr")):
                    raise ConfigError("non-DEMO host configured in credential file")
        self._key = values.get(key_name, "").strip()
        self._secret = values.get(secret_name, "").strip()
        if not self._key or not self._secret:
            raise ConfigError(f"{self.market} DEMO app key/secret missing")
        self.account_tag = hashlib.sha256(self._key.encode()).hexdigest()[:12]
        self._token: str | None = None
        self._lock = threading.RLock()
        self._last = 0.0
        self._session = self.session or requests.Session()

    # ------------------------------------------------------------------ transport
    def _redact(self, text: str) -> str:
        for s in (self._key, self._secret, self._token):
            if s:
                text = text.replace(s, "<redacted>")
        return text

    def _post(self, path: str, body: dict, *, form=False) -> tuple[int, dict | None]:
        with self._lock:
            wait = self.min_interval - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            headers = {"Accept": "application/json"}
            if self._token:
                headers["Authorization"] = "Bearer " + self._token
            kw = {"headers": headers, "timeout": (5, 20), "allow_redirects": False}
            if form:
                kw["data"] = body
            else:
                kw["json"] = body
            try:
                r = self._session.post(DEMO_HOST + path, **kw)
            except requests.RequestException as e:
                raise NHError(self._redact(f"transport error on {path}: {type(e).__name__}")) from None
            raw = r.content
            data = None
            for enc in ("utf-8", "cp949"):
                try:
                    data = json.loads(raw.decode(enc))
                    break
                except (UnicodeDecodeError, ValueError):
                    continue
            return r.status_code, data if isinstance(data, dict) else None

    def authenticate(self):
        status, data = self._post(TOKEN_PATH, {"grant_type": "client_credentials", "appkey": self._key,
                                               "appsecret": self._secret}, form=True)
        token = (data or {}).get("access_token")
        if status != 200 or not isinstance(token, str) or not token:
            raise NHError(f"DEMO token request failed (HTTP {status})")
        self._token = token

    @staticmethod
    def _codes(data: dict) -> list[str]:
        return [str(data.get(k) or "").strip() for k in ("errorCode", "msg_cd", "err_cd")]

    @staticmethod
    def _ok_code(code: str) -> bool:
        return code in ("", "EGW002") or (code.isdecimal() and int(code) == 0)

    def call(self, api: str, body: dict, *, use_cache: bool | None = None) -> dict:
        """One read-only request. Returns the parsed JSON dict or raises NHError."""
        account = api in ACCOUNT_READ_APIS[self.market]
        if api not in MARKET_APIS[self.market] and not (account and self.allow_account_reads):
            raise NHError(f"endpoint not allowed for read-only research client: {self.market}/{api}")
        use_cache = (self.cache if use_cache is None else use_cache) and not account
        path = f"/trade/v1/{self.market}/{api}"
        digest = hashlib.sha256(json.dumps([path, body], sort_keys=True).encode()).hexdigest()[:24]
        cache_file = RAW / "nh" / self.market / api / f"{digest}.json"
        if use_cache and cache_file.exists():
            rec = json.loads(cache_file.read_text(encoding="utf-8"))
            self.calls.append(CallLog(api, self.market, rec.get("http_status", 200), "CACHE", _nrows(rec["response"]),
                                      now_kst_iso(), True))
            return rec["response"]
        if not self._token:
            self.authenticate()
        status, data = self._post(path, body)
        if status == 401:
            self.authenticate()
            status, data = self._post(path, body)
        codes = self._codes(data or {})
        bad = next((c for c in codes if not self._ok_code(c)), "")
        self.calls.append(CallLog(api, self.market, status, bad or "OK", _nrows(data or {}), now_kst_iso()))
        if status != 200 or data is None or bad:
            msg = (data or {}).get("msg") or (data or {}).get("err_msg") or ""
            raise NHError(self._redact(f"{self.market}/{api} HTTP {status} code={bad or '-'} {str(msg)[:80]}"))
        if use_cache:
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(json.dumps({"path": path, "request": body, "http_status": status,
                                              "collected_at": now_kst_iso(), "response": data},
                                             ensure_ascii=False), encoding="utf-8")
        return data

    # ------------------------------------------------------------------ helpers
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

    def paged(self, api: str, body: dict, *, cursor_field="nxt_key", first_cursor="", max_pages=50,
              use_cache=None) -> list[dict]:
        out, seen, cur = [], set(), first_cursor
        for _ in range(max_pages):
            data = self.call(api, {**body, cursor_field: cur}, use_cache=use_cache)
            page = self.rows(data)
            out.extend(page)
            nxt = self.cursor(data)
            if not nxt or not page or nxt in seen or nxt == cur:
                return out
            seen.add(nxt)
            cur = nxt
        return out

    def call_summary(self) -> dict:
        live = [c for c in self.calls if not c.cached]
        return {"market": self.market, "live_calls": len(live), "cached_calls": len(self.calls) - len(live),
                "errors": [c.__dict__ for c in live if c.code not in ("OK",)][:50]}


def _nrows(data: dict) -> int:
    rows = data.get("Occurs1") if isinstance(data, dict) else None
    return len(rows) if isinstance(rows, list) else 0
