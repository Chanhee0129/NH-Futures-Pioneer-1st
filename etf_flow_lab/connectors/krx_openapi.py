"""KRX Open API (openapi.krx.co.kr) read-only client — Phase 2.

Facts from the public service pages / FAQ / 이용약관 (checked 2026-11-29, see reports/KRX_DATA_ACCESS.md):
  * GET https://data-dbg.krx.co.kr/svc/apis/<cat>/<svc>.json, header AUTH_KEY, one parameter basDd=YYYYMMDD.
  * One date per call; 10,000 calls per key per day (429 = exceeded); data from 2010-01-04; T+1 08:00 update.
  * Each service needs its own "API 이용신청" approval; non-commercial research use; no redistribution; data may not
    be used after the key's term ends. Raw responses therefore stay in git-ignored artifacts/data/krx/.
The key is read from the file named by EFL_KRX_ENV (KRX_AUTH_KEY=...) into memory only and never logged.
"""
from __future__ import annotations

import time

import requests

from etf_flow_lab.settings import credential_file, parse_env_file

BASE = "https://data-dbg.krx.co.kr/svc/apis"
SERVICES = {
    "etf_bydd_trd": "etp/etf_bydd_trd",            # 증권상품 > ETF 일별매매정보 (NAV, 순자산총액, 상장좌수)
    "eqsfu_stk_bydd_trd": "drv/eqsfu_stk_bydd_trd",  # 파생상품 > 주식선물(유가) 일별매매정보 (all listed months)
    "stk_bydd_trd": "sto/stk_bydd_trd",            # 주식 > 유가증권 일별매매정보
}
DAILY_LIMIT = 10_000


class KRXError(RuntimeError):
    pass


def load_key() -> str | None:
    p = credential_file("EFL_KRX_ENV")
    if not p or not p.exists():
        return None
    v = parse_env_file(p).get("KRX_AUTH_KEY", "").strip()
    return v or None


class KRXOpenAPI:
    def __init__(self, key: str | None = None, min_interval: float = 0.25):
        self._key = key or load_key()
        if not self._key:
            raise KRXError("KRX_AUTH_KEY missing — see reports/KRX_DATA_ACCESS.md for how to apply")
        self.s = requests.Session()
        self.min_interval = min_interval
        self._last = 0.0
        self.calls = 0

    def get(self, service: str, bas_dd: str) -> list[dict]:
        if service not in SERVICES:
            raise KRXError(f"unknown service {service}")
        if self.calls >= DAILY_LIMIT - 100:
            raise KRXError("daily call budget nearly exhausted; stopping")
        wait = self.min_interval - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()
        self.calls += 1
        r = self.s.get(f"{BASE}/{SERVICES[service]}.json", params={"basDd": bas_dd},
                       headers={"AUTH_KEY": self._key}, timeout=(5, 60))
        if r.status_code == 429:
            raise KRXError("HTTP 429 — daily limit reached for this key")
        if r.status_code in (401, 403):
            # Observed 2026-11-29: an invalid key gets respMsg "Unauthorized Key"; a valid key whose service
            # approval is still pending gets "Unauthorized API Call". Neither body contains the key.
            try:
                msg = str((r.json() or {}).get("respMsg", ""))[:80]
            except ValueError:
                msg = ""
            if msg == "Unauthorized Key":
                raise KRXError(f"HTTP {r.status_code} — KRX rejected the key itself (check KRX_AUTH_KEY)")
            raise KRXError(f"HTTP {r.status_code} — key valid but not (yet) approved for {service}: "
                           f"apply/wait for '{service}' approval ({msg or 'no message'})")
        r.raise_for_status()
        body = r.json()
        if "OutBlock_1" not in body:
            # error bodies carry a message but never the key; keep only a short excerpt
            raise KRXError(f"unexpected response for {service} {bas_dd}: {str(body)[:200]}")
        return body["OutBlock_1"]
