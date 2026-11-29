"""Polite HTTP fetcher for public, no-login official pages (asset-manager ETF pages, index.krx.co.kr).

* TLS verification is always on; a site with a broken certificate is recorded as FAILED, never bypassed.
* One request at a time with a minimum interval per host; no retries on 4xx; 429 stops that host for the run.
* Every response body is cached under data/raw/http/<host>/<sha>.bin with a JSON sidecar (url, params, status,
  fetched_at, sha256) so collection is reproducible without re-hitting the source.
* Downloaded content is untrusted data: it is parsed, never executed.
"""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from urllib.parse import urlparse

import requests

from etf_flow_lab.settings import RAW, now_kst_iso

USER_AGENT = "etf-flow-lab-research/0.1 (academic research; low request rate)"


@dataclass
class FetchResult:
    url: str
    status: int | str
    content: bytes
    content_type: str
    cached: bool
    path: str


@dataclass
class PoliteFetcher:
    min_interval: float = 1.2
    timeout: tuple = (8, 40)
    use_cache: bool = True
    blocked_hosts: set = field(default_factory=set)
    log: list = field(default_factory=list)

    def __post_init__(self):
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json, text/html, application/pdf, */*"})
        self._last: dict[str, float] = {}

    def _key(self, method, url, params, data):
        return hashlib.sha256(json.dumps([method, url, params, data], sort_keys=True, default=str).encode()).hexdigest()[:24]

    def fetch(self, url: str, *, method="GET", params=None, data=None, headers=None, use_cache=None) -> FetchResult:
        host = urlparse(url).netloc
        key = self._key(method, url, params, data)
        base = RAW / "http" / host
        body_p, meta_p = base / f"{key}.bin", base / f"{key}.json"
        use_cache = self.use_cache if use_cache is None else use_cache
        if use_cache and body_p.exists() and meta_p.exists():
            meta = json.loads(meta_p.read_text(encoding="utf-8"))
            return FetchResult(url, meta["status"], body_p.read_bytes(), meta.get("content_type", ""), True, str(body_p))
        if host in self.blocked_hosts:
            return FetchResult(url, "HOST_BLOCKED_THIS_RUN", b"", "", False, "")
        wait = self.min_interval - (time.monotonic() - self._last.get(host, 0))
        if wait > 0:
            time.sleep(wait)
        self._last[host] = time.monotonic()
        try:
            r = self.s.request(method, url, params=params, data=data, headers=headers, timeout=self.timeout)
        except requests.exceptions.SSLError:
            self.log.append({"url": url, "status": "TLS_ERROR", "at": now_kst_iso()})
            return FetchResult(url, "TLS_ERROR", b"", "", False, "")
        except requests.RequestException as e:
            self.log.append({"url": url, "status": f"ERR:{type(e).__name__}", "at": now_kst_iso()})
            return FetchResult(url, f"ERR:{type(e).__name__}", b"", "", False, "")
        if r.status_code == 429:
            self.blocked_hosts.add(host)
        ct = r.headers.get("content-type", "")
        self.log.append({"url": url, "status": r.status_code, "bytes": len(r.content), "at": now_kst_iso()})
        if r.status_code == 200 and r.content:
            base.mkdir(parents=True, exist_ok=True)
            body_p.write_bytes(r.content)
            meta_p.write_text(json.dumps({"url": url, "method": method, "params": params, "data": data,
                                          "status": r.status_code, "content_type": ct, "fetched_at": now_kst_iso(),
                                          "sha256": hashlib.sha256(r.content).hexdigest()},
                                         ensure_ascii=False, default=str), encoding="utf-8")
        return FetchResult(url, r.status_code, r.content, ct, False, str(body_p) if r.status_code == 200 else "")

    def json(self, url, **kw):
        res = self.fetch(url, **kw)
        if res.status != 200:
            return res, None
        try:
            return res, json.loads(res.content.decode("utf-8-sig"))
        except (UnicodeDecodeError, ValueError):
            return res, None
