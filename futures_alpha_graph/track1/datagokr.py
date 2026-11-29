"""data.go.kr (공공데이터포털) client for the FSC derivative / securities-product price APIs (read only).

  금융위원회_파생상품시세정보   https://www.data.go.kr/data/15094802/openapi.do
      base apis.data.go.kr/1160100/GetDerivativeProductInfoService_V2, ops getStockFuturesPriceInfo_V2, getOptionsPriceInfo_V2
  금융위원회_증권상품시세정보   https://www.data.go.kr/data/15094806/openapi.do

Key: secrets/data_go_kr.env (DATA_GO_KR_SERVICE_KEY=..., git-ignored, never printed). A key that is already
percent-encoded (the portal's "Encoding" key) is decoded first, so requests encodes it exactly once.
Every response is cached under artifacts/track1_dataset/raw/datagokr/ (git-ignored; KOGL type 4 licence: attribution,
non-commercial, no derivatives, no redistribution -> raw rows never leave this machine). A call ledger
(raw/datagokr/_calls.jsonl) records every live call so the shared daily quota (10,000 on the development account,
shared with other sessions using the same key) is visible.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import time
from pathlib import Path
from urllib.parse import unquote

import requests
import urllib3.util.connection as _uc

from futures_alpha_graph.settings import ARTIFACTS, REPO, now_kst_iso

_uc.HAS_IPV6 = False
RAW = ARTIFACTS / "track1_dataset" / "raw" / "datagokr"
KEY_FILE = REPO / "secrets" / "data_go_kr.env"
BASES = {
    "derivative": "https://apis.data.go.kr/1160100/GetDerivativeProductInfoService_V2",
    "secproduct": "https://apis.data.go.kr/1160100/GetSecuritiesProductInfoService_V2",
}


def _key() -> str:
    if not KEY_FILE.exists():
        raise RuntimeError(f"key file missing: {KEY_FILE}")
    for line in KEY_FILE.read_text(encoding="utf-8-sig").splitlines():
        if line.strip().startswith("DATA_GO_KR_SERVICE_KEY="):
            v = line.split("=", 1)[1].strip().strip('"').strip("'")
            if not v:
                raise RuntimeError("DATA_GO_KR_SERVICE_KEY is empty")
            return unquote(v) if "%" in v else v
    raise RuntimeError("DATA_GO_KR_SERVICE_KEY line not found")


class Client:
    def __init__(self, min_interval: float = 0.15):
        self._k = _key()
        self.s = requests.Session()
        self.min_interval, self._last, self.live_calls = min_interval, 0.0, 0

    def _redact(self, text: str) -> str:
        out = str(text)
        for form in {self._k, requests.utils.quote(self._k, safe=""), requests.utils.quote(self._k)}:
            out = out.replace(form, "<KEY>")
        return out

    def get(self, api: str, op: str, params: dict, cache: bool = True) -> dict:
        p = {"resultType": "json", **{k: v for k, v in params.items() if v is not None}}
        h = hashlib.sha1(json.dumps([api, op, p], sort_keys=True).encode()).hexdigest()[:20]
        f = RAW / api / op / f"{h}.json.gz"
        if cache and f.exists():
            return json.loads(gzip.decompress(f.read_bytes()).decode("utf-8"))
        wait = self.min_interval - (time.time() - self._last)
        if wait > 0:
            time.sleep(wait)
        url = f"{BASES[api]}/{op}"
        rec = {"api": api, "op": op, "params": p, "at": now_kst_iso()}
        for attempt in range(3):
            try:
                r = self.s.get(url, params={"serviceKey": self._k, **p}, timeout=60)
                self._last = time.time()
                self.live_calls += 1
                rec |= {"http": r.status_code}
                try:
                    body = r.json()
                except ValueError:
                    body = {"non_json": self._redact(r.text[:500])}
                break
            except requests.RequestException as e:
                body = {"exception": type(e).__name__, "detail": self._redact(str(e))[:300]}
                rec |= {"http": None}
                time.sleep(2 * (attempt + 1))
        hdr = (body.get("response") or {}).get("header") or {}
        rec |= {"resultCode": hdr.get("resultCode"), "resultMsg": hdr.get("resultMsg"),
                "totalCount": ((body.get("response") or {}).get("body") or {}).get("totalCount")}
        RAW.mkdir(parents=True, exist_ok=True)
        with open(RAW / "_calls.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        out = {"request": {"api": api, "op": op, "params": p}, "fetched_at": rec["at"], "http": rec["http"], "body": body}
        if rec["http"] == 200 and hdr.get("resultCode") == "00":
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(gzip.compress(json.dumps(out, ensure_ascii=False).encode("utf-8"), 6))
        return out


def items(resp: dict) -> list[dict]:
    b = ((resp.get("body") or {}).get("response") or {}).get("body") or {}
    it = (b.get("items") or {})
    it = it.get("item") if isinstance(it, dict) else it
    if it is None:
        return []
    return it if isinstance(it, list) else [it]


def header(resp: dict) -> dict:
    r = (resp.get("body") or {}).get("response") or {}
    b = r.get("body") or {}
    return {"http": resp.get("http"), "resultCode": (r.get("header") or {}).get("resultCode"),
            "resultMsg": (r.get("header") or {}).get("resultMsg"), "totalCount": b.get("totalCount"),
            "numOfRows": b.get("numOfRows"), "pageNo": b.get("pageNo"),
            "error": resp["body"].get("non_json") or resp["body"].get("exception")}


def calls_today() -> int:
    f = RAW / "_calls.jsonl"
    if not f.exists():
        return 0
    today = now_kst_iso()[:10]
    return sum(1 for line in f.read_text(encoding="utf-8").splitlines() if json.loads(line)["at"][:10] == today)
