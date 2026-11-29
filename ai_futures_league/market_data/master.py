"""NH public symbol master (no credentials): https://apidev.futures.co.kr/guide/master/<file>.gz

Adapted from futures_alpha_graph/connectors/nh_master.py (column layout from NH's header document).
Downloaded files are stored under market_data/raw/master/<YYYYMMDD>/ (git-ignored).
"""
from __future__ import annotations

import gzip
from pathlib import Path

import requests

from ..settings import MARKET_RAW, now_kst, sha256_bytes

URL = "https://apidev.futures.co.kr/guide/master/{name}.gz"
FIELDS = ("code", "VenderCode", "ExchName", "enam", "name", "exch", "type", "sect", "pind", "trdf", "tsiz", "adjv",
          "lmon", "lmon_my", "comd", "yymm", "yymm1", "prev", "tval", "subExch")
FILES = ("cme_fut.mst", "etc_fut.mst")


def download(day: str | None = None) -> dict:
    day = day or now_kst().strftime("%Y%m%d")
    out = MARKET_RAW / "master" / day
    out.mkdir(parents=True, exist_ok=True)
    result = {}
    for name in FILES:
        target = out / name
        if not (target.exists() and target.stat().st_size > 0):
            r = requests.get(URL.format(name=name), timeout=(5, 60))
            r.raise_for_status()
            target.write_bytes(gzip.decompress(r.content))
        data = target.read_bytes()
        result[name] = {"path": str(target.relative_to(MARKET_RAW.parent.parent)), "sha256": sha256_bytes(data),
                        "bytes": len(data)}
    return {"day": day, "files": result}


def _decode(raw: bytes) -> str:
    for enc in ("cp949", "utf-8"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass
    return raw.decode("cp949", errors="replace")


def load(day: str | None = None) -> dict[str, dict]:
    """Return {contract_code: row} for overseas futures listed in the master of `day`."""
    day = day or now_kst().strftime("%Y%m%d")
    rows: dict[str, dict] = {}
    for name in FILES:
        path = MARKET_RAW / "master" / day / name
        if not path.exists():
            continue
        for line in _decode(path.read_bytes()).splitlines():
            if not line.strip():
                continue
            parts = line.rstrip("\r\n").split(";")
            parts += [""] * (len(FIELDS) - len(parts))
            row = {k: parts[i].strip() for i, k in enumerate(FIELDS)}
            if row["code"]:
                rows[row["code"]] = row
    return rows
