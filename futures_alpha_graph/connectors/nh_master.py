"""NH public symbol master files (https://apidev.futures.co.kr/guide/master/<name>.mst.gz).

These are public downloads (no credentials). Column layouts follow NH's header document as transcribed in the
NH Open API desktop project (backend/*/master/__init__.py).
"""
from __future__ import annotations

import gzip
from datetime import datetime
from pathlib import Path

import requests

from futures_alpha_graph.settings import RAW, KST, sha256_bytes

MASTER_URL = "https://apidev.futures.co.kr/guide/master/{name}.gz"

OVERSEAS_FUTURES_FIELDS = (
    "code", "VenderCode", "ExchName", "enam", "name", "exch", "type", "sect", "pind", "trdf", "tsiz", "adjv",
    "lmon", "lmon_my", "comd", "yymm", "yymm1", "prev", "tval", "subExch",
)
DOMESTIC_FIELDS = (
    "mrkt_tp", "fo_tp", "opt_tp", "under_name", "exp_ym", "cme_tp", "class", "kospi_key", "series", "rank_serie",
    "name_kor", "name_eng", "upper_p_lv1", "lower_p_lv1", "strike_p", "inst_grp_cd", "p_dec", "ctrt_size",
    "rem_cnt", "dynmc_yn", "dynmc_up_p", "dynmc_dn_p", "real_Code", "kofex_Code", "mrkt_code", "trd_code",
)
FILES = {
    "cme_fut.mst": ("overseas", OVERSEAS_FUTURES_FIELDS),
    "etc_fut.mst": ("overseas", OVERSEAS_FUTURES_FIELDS),
    "lme_fut.mst": ("overseas", OVERSEAS_FUTURES_FIELDS),
    "fut_opt.mst": ("domestic", DOMESTIC_FIELDS),
    "idx_fut_opt.mst": ("domestic", DOMESTIC_FIELDS),
    "stk_fut_opt.mst": ("domestic", DOMESTIC_FIELDS),
}
SECT_NAMES = {"10": "FX", "20": "RATES", "30": "EQUITY_INDEX", "40": "AGRICULTURE", "50": "METALS",
              "60": "ENERGY", "70": "SOFTS"}


def _decode(raw: bytes) -> str:
    for enc in ("cp949", "utf-8"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("cp949", errors="replace")


def download_all(day: str | None = None, *, session: requests.Session | None = None) -> dict:
    """Download every master file once per KST day. Returns {file: {path, sha256, bytes, status}}."""
    day = day or datetime.now(KST).strftime("%Y%m%d")
    out_dir = RAW / "master" / day
    out_dir.mkdir(parents=True, exist_ok=True)
    s = session or requests.Session()
    result = {}
    for name in FILES:
        target = out_dir / name
        if target.exists() and target.stat().st_size > 0:
            data = target.read_bytes()
            result[name] = {"path": str(target), "sha256": sha256_bytes(data), "bytes": len(data), "status": "CACHED"}
            continue
        try:
            r = s.get(MASTER_URL.format(name=name), timeout=(5, 60))
            r.raise_for_status()
            data = gzip.decompress(r.content)
            target.write_bytes(data)
            result[name] = {"path": str(target), "sha256": sha256_bytes(data), "bytes": len(data),
                            "status": "DOWNLOADED"}
        except Exception as e:  # network or gzip failure is recorded, not hidden
            result[name] = {"path": None, "status": f"FAILED:{type(e).__name__}"}
    return {"day": day, "files": result}


def parse(path: Path, fields: tuple[str, ...]) -> list[dict]:
    rows = []
    for line in _decode(Path(path).read_bytes()).splitlines():
        if not line.strip():
            continue
        parts = line.rstrip("\r\n").split(";")
        if parts and parts[-1] == "":
            parts = parts[:-1]
        if len(parts) < len(fields):
            parts += [""] * (len(fields) - len(parts))
        rows.append({k: parts[i].strip() for i, k in enumerate(fields)})
    return rows
