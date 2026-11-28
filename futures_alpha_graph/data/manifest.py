"""Data manifest for files that are NOT committed (raw NH responses, NH bar caches, the static website snapshot).

NH market data is not redistributed in the repository. This manifest records what the research used (file, rows,
date range, SHA-256) so a re-collected copy can be checked against it.

  python -m futures_alpha_graph.data.manifest        -> futures_alpha_graph/DATA_MANIFEST.json
"""
from __future__ import annotations

import hashlib
import json

import pandas as pd

from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso

RECOLLECT = {
    "artifacts/data/min5": "python -m futures_alpha_graph.data.collect --since 2026-07-01   (5-minute bars, read-only, ~25 min)",
    "artifacts/data/daily": "python -m futures_alpha_graph.data.collect --since 2026-07-01   (front-contract daily)",
    "artifacts/data/daily_all": "python -m futures_alpha_graph.data.daily_panel --collect   (every listed overseas contract, daily)",
    "artifacts/data/daily_research": "python -m futures_alpha_graph.data.daily_panel --collect",
    "artifacts/data/daily_kr": "python -m futures_alpha_graph.data.daily_universe --collect   (domestic connected daily, cidx_yn=1)",
    "artifacts/raw": "re-created automatically as the read-only NH response cache by the commands above",
    "site": "python -m futures_alpha_graph.reports.build_static_site   (static website snapshot incl. data.js)",
}


def sha(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def parquet_info(p) -> dict:
    try:
        d = pd.read_parquet(p)
    except Exception as e:      # recorded, not hidden
        return {"error": str(e)[:80]}
    out = {"rows": int(len(d))}
    for col in ("start_utc", "date"):
        if col in d.columns and len(d):
            out["first"], out["last"] = str(pd.to_datetime(d[col]).min())[:19], str(pd.to_datetime(d[col]).max())[:19]
            break
    return out


def build() -> dict:
    files = []
    for f in sorted((ARTIFACTS / "data").rglob("*")):
        if f.is_file():
            rec = {"path": f.relative_to(PKG).as_posix(), "bytes": f.stat().st_size, "sha256": sha(f)}
            if f.suffix == ".parquet":
                rec |= parquet_info(f)
            files.append(rec)
    raw = [f for f in (ARTIFACTS / "raw").rglob("*") if f.is_file()] if (ARTIFACTS / "raw").exists() else []
    site = [f for f in (PKG / "site").rglob("*") if f.is_file()] if (PKG / "site").exists() else []
    out = {"generated_at": now_kst_iso(),
           "why_not_committed": "NH market data (bars, raw API responses, the static site's data.js) is not redistributed; "
                                "sizes and hashes are listed so a re-collected copy can be verified.",
           "recollect": RECOLLECT,
           "artifacts_data": {"n_files": len(files), "bytes": sum(x["bytes"] for x in files), "files": files},
           "artifacts_raw": {"n_files": len(raw), "bytes": sum(f.stat().st_size for f in raw)},
           "site_snapshot": {"n_files": len(site), "bytes": sum(f.stat().st_size for f in site),
                             "data_js_sha256": sha(PKG / "site" / "data.js") if (PKG / "site" / "data.js").exists() else None}}
    (PKG / "DATA_MANIFEST.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


if __name__ == "__main__":
    o = build()
    print(o["artifacts_data"]["n_files"], o["artifacts_data"]["bytes"], o["artifacts_raw"], o["site_snapshot"]["bytes"])
