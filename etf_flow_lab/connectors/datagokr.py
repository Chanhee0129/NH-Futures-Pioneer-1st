"""공공데이터포털 (data.go.kr) FSC APIs — read-only fallback for ETF NAV / 순자산총액 / 상장좌수 (Phase 2).

Facts from the dataset pages' embedded Swagger (checked 2026-11-29):
  * 금융위원회_증권상품시세정보 (15094806): https://apis.data.go.kr/1160100/GetSecuritiesProductInfoService_V2
    /getETFPriceInfo_V2 -> basDt, srtnCd, isinCd, itmsNm, clpr, nav, nPptTotAmt (순자산총액), stLstgCnt (상장좌수), ...
  * 금융위원회_파생상품시세정보 (15094802): .../GetDerivativeProductInfoService_V2 /getStockFuturesPriceInfo_V2 ->
    basDt, prdCtg, srtnCd, itmsNm, clpr, stmPrc (정산가격), opnint (미결제약정), ... (single-stock coverage UNVERIFIED)
  * Auto-approval, 10,000 calls/day (dev), T+1 business day after 13:00, 공공누리 4유형 (no redistribution).
The service key is sent as the `serviceKey` query parameter because that is the API's only authentication method;
it is read from EFL_KRX_ENV (DATA_GO_KR_SERVICE_KEY=...) into memory and never logged or written to disk.
"""
from __future__ import annotations

import time

import requests

from etf_flow_lab.settings import credential_file, parse_env_file

ETF_URL = "https://apis.data.go.kr/1160100/GetSecuritiesProductInfoService_V2/getETFPriceInfo_V2"
FUT_URL = "https://apis.data.go.kr/1160100/GetDerivativeProductInfoService_V2/getStockFuturesPriceInfo_V2"


class DataGoKrError(RuntimeError):
    pass


def load_key() -> str | None:
    p = credential_file("EFL_KRX_ENV")
    if not p or not p.exists():
        return None
    v = parse_env_file(p).get("DATA_GO_KR_SERVICE_KEY", "").strip()
    return v or None


class DataGoKr:
    def __init__(self, key: str | None = None, min_interval: float = 0.3):
        self._key = key or load_key()
        if not self._key:
            raise DataGoKrError("DATA_GO_KR_SERVICE_KEY missing — see reports/KRX_DATA_ACCESS.md")
        self.s = requests.Session()
        self.min_interval, self._last, self.calls = min_interval, 0.0, 0

    def _get(self, url: str, params: dict) -> list[dict]:
        rows, page = [], 1
        while True:
            wait = self.min_interval - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            self.calls += 1
            r = self.s.get(url, params={**params, "serviceKey": self._key, "resultType": "json",
                                        "numOfRows": 1000, "pageNo": page}, timeout=(5, 60))
            if r.status_code != 200:
                raise DataGoKrError(f"HTTP {r.status_code}")   # never echo the URL (it holds the key)
            try:
                body = r.json()["response"]
            except (ValueError, KeyError):
                raise DataGoKrError("non-JSON response (key not yet active, or service not approved)") from None
            if body.get("header", {}).get("resultCode") not in ("00", "0"):
                raise DataGoKrError(f"resultCode {body.get('header')}")
            b = body.get("body", {})
            items = (b.get("items") or {}).get("item") or []
            items = [items] if isinstance(items, dict) else items
            rows += items
            if page * 1000 >= int(b.get("totalCount", 0)) or not items:
                return rows
            page += 1

    def etf(self, srtn_cd: str, begin: str, end_exclusive: str) -> list[dict]:
        return self._get(ETF_URL, {"likeSrtnCd": srtn_cd, "beginBasDt": begin, "endBasDt": end_exclusive})

    def stock_futures_range(self, like_name: str, begin: str, end_exclusive: str) -> list[dict]:
        """Every futures row whose itmsNm contains `like_name`, for begin <= basDt < end_exclusive (all listed
        months, spread rows included; filter locally). Verified 2026-11-29: likeItmsNm + beginBasDt/endBasDt work;
        exact itmsNm does not (names carry padding such as '삼성전자   F 202612 (  10)')."""
        return self._get(FUT_URL, {"likeItmsNm": like_name, "beginBasDt": begin, "endBasDt": end_exclusive})

    def stock_futures(self, bas_dt: str) -> list[dict]:
        """All futures rows for one date (filter locally; only documented parameters are sent)."""
        return self._get(FUT_URL, {"basDt": bas_dt})
