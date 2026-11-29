"""Phase 2 — NH REST (DEMO host, read-only) continuous front-month series for H3's difference-in-differences.

Treated: Samsung Electronics (A11) and SK hynix (A50), the only stocks with single-stock leveraged/inverse ETFs
(listed 2026-05-27). Controls: eight large-cap KRX stock futures without such ETFs (codes from NH's public master
stk_fut_opt.mst, 2026-11-29). Continuous 1-minute history reaches back to 2025-12 (pre-listing ≈ 110 trading days);
continuous daily is used only where it is not stale (DEMO serves flat 0-volume bars from 2025-12-12 onwards).

Writes to artifacts/data/nh_controls/ — the frozen Phase 1 inputs in artifacts/data/nh/ are not touched.
No order endpoint exists in the client.
"""
from __future__ import annotations

import argparse

from etf_flow_lab.connectors.nh_readonly import NHReadOnly
from etf_flow_lab.data.collectors.nh_futures import daily, minutes
from etf_flow_lab.settings import ARTIFACTS, now_kst_iso, write_json

OUT = ARTIFACTS / "data" / "nh_controls"
TREATED = {"005930": ("A11", "삼성전자"), "000660": ("A50", "SK하이닉스")}
CONTROLS = {"005490": ("A13", "POSCO홀딩스"), "005380": ("A16", "현대차"), "055550": ("A18", "신한지주"),
            "000270": ("A19", "기아"), "006400": ("A22", "삼성SDI"), "105560": ("A46", "KB금융"),
            "035420": ("A56", "NAVER"), "373220": ("AF5", "LG에너지솔루션")}
ALL = {**TREATED, **CONTROLS}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="20251201")
    ap.add_argument("--only", default="")
    a = ap.parse_args()
    c = NHReadOnly("domestic")
    meta_path = OUT / "collection_meta.json"
    meta = {"collected_at": now_kst_iso(), "host": "NH DEMO (read-only market data)", "since": a.since,
            "treated": TREATED, "controls": CONTROLS, "series": {}}
    for stock, (pre, name) in ALL.items():
        if a.only and stock not in a.only.split(","):
            continue
        front = f"{pre}6C000"
        d = daily(c, front, True)
        (OUT / "daily").mkdir(parents=True, exist_ok=True)
        d.to_parquet(OUT / "daily" / f"{stock}_CONT.parquet", index=False)
        m, mm = minutes(c, front, True, a.since)
        (OUT / "minute").mkdir(parents=True, exist_ok=True)
        m.to_parquet(OUT / "minute" / f"{stock}_CONT.parquet", index=False)
        meta["series"][stock] = {"name": name, "nh_prefix": pre, "daily_rows": len(d), "minute": mm}
        print(stock, name, len(d), mm, flush=True)
    meta["calls"] = c.call_summary()
    write_json(meta_path, meta)


if __name__ == "__main__":
    main()
