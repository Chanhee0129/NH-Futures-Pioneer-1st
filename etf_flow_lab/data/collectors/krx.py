"""Phase 2 — collect KRX Open API (primary) or data.go.kr (fallback) daily data. Read-only; needs the user's key.

  python -m etf_flow_lab.data.collectors.krx --what etf     --start 20260527 --end 20261127
  python -m etf_flow_lab.data.collectors.krx --what futures --start 20100104 --end 20261127   # H2 roll history
  python -m etf_flow_lab.data.collectors.krx --what stocks  --start 20251201 --end 20261127
  python -m etf_flow_lab.data.collectors.krx --what etf --source datagokr --start 20260527 --end 20261128

KRX: one call per date and service (≤ 10,000/day/key); rows are filtered to the study's codes and cached per date in
artifacts/data/krx/<service>/<YYYYMMDD>.json (git-ignored: KRX terms forbid redistribution). Weekends are skipped;
holidays return an empty OutBlock_1 and are cached as empty so they are not re-requested.
"""
from __future__ import annotations

import argparse
import json
from datetime import date, timedelta

from etf_flow_lab.data.collectors.nh_controls import ALL as FUT_STOCKS
from etf_flow_lab.settings import ARTIFACTS, CONFIGS, now_kst_iso, read_json, write_json

OUT = ARTIFACTS / "data" / "krx"
ETF_CODES = {e["code"] for e in read_json(CONFIGS / "etf_universe_seed.json")["etfs"]}
FUT_NAMES = {name for _, (_, name) in FUT_STOCKS.items()}
STOCK_CODES = set(FUT_STOCKS)


def weekdays(start: str, end: str):
    d, e = date(int(start[:4]), int(start[4:6]), int(start[6:])), date(int(end[:4]), int(end[4:6]), int(end[6:]))
    while d <= e:
        if d.weekday() < 5:
            yield d.strftime("%Y%m%d")
        d += timedelta(days=1)


def keep(service: str, row: dict) -> bool:
    if service == "etf_bydd_trd":
        return str(row.get("ISU_CD", "")).strip() in ETF_CODES
    if service == "stk_bydd_trd":
        return str(row.get("ISU_CD", "")).strip() in STOCK_CODES
    if service == "eqsfu_stk_bydd_trd":
        nm = str(row.get("ISU_NM", "")).replace(" ", "")
        return any(n.replace(" ", "") in nm for n in FUT_NAMES)
    return False


def collect_krx(what: str, start: str, end: str) -> dict:
    from etf_flow_lab.connectors.krx_openapi import KRXOpenAPI
    service = {"etf": "etf_bydd_trd", "futures": "eqsfu_stk_bydd_trd", "stocks": "stk_bydd_trd"}[what]
    c = KRXOpenAPI()
    folder = OUT / service
    folder.mkdir(parents=True, exist_ok=True)
    stats = {"service": service, "dates": 0, "cached": 0, "empty": 0, "rows": 0}
    for d in weekdays(start, end):
        f = folder / f"{d}.json"
        stats["dates"] += 1
        if f.exists():
            stats["cached"] += 1
            continue
        rows = [r for r in c.get(service, d) if keep(service, r)]
        f.write_text(json.dumps({"basDd": d, "source": "KRX Open API", "OutBlock_1": rows}, ensure_ascii=False),
                     encoding="utf-8")
        stats["rows"] += len(rows)
        stats["empty"] += int(not rows)
    stats["calls"] = c.calls
    return stats


def collect_datagokr_etf(start: str, end: str) -> dict:
    from etf_flow_lab.connectors.datagokr import DataGoKr
    c = DataGoKr()
    folder = OUT / "datagokr_etf"
    folder.mkdir(parents=True, exist_ok=True)
    stats = {"service": "datagokr getETFPriceInfo_V2", "rows": 0}
    for code in sorted(ETF_CODES):
        rows = c.etf(code, start, end)
        (folder / f"{code}.json").write_text(json.dumps({"source": "data.go.kr", "items": rows}, ensure_ascii=False),
                                             encoding="utf-8")
        stats["rows"] += len(rows)
    stats["calls"] = c.calls
    return stats


# data.go.kr futures names: base name before " F " / " SP ". Old names before renames are queried too.
FUT_QUERY = {"005930": ["삼성전자"], "000660": ["SK하이닉스"], "005490": ["POSCO"], "005380": ["현대차"],
             "055550": ["신한지주"], "000270": ["기아"], "006400": ["삼성SDI"], "105560": ["KB금융"],
             "035420": ["NAVER"], "373220": ["LG에너지"]}
# itmsNm truncates long names (verified 2026-11-29: 'POSCO 홀딩 F 202612', 'LG에너지솔 F 202612'); prdCtg keeps the
# full name ('파생 선물 POSCO 홀딩스'), so both truncated and full forms are listed.
FUT_ALIASES = {"005930": {"삼성전자"}, "000660": {"SK하이닉스"}, "005490": {"POSCO홀딩스", "POSCO홀딩", "POSCO"},
               "005380": {"현대차"}, "055550": {"신한지주"}, "000270": {"기아", "기아차"}, "006400": {"삼성SDI"},
               "105560": {"KB금융"}, "035420": {"NAVER"}, "373220": {"LG에너지솔루션", "LG에너지솔"}}


def futures_base_name(itms_nm: str) -> str:
    """'삼성전자   F 202612 (  10)' -> '삼성전자'; 'SK하이닉스 SP 2611-2612 (  10)' -> 'SK하이닉스'."""
    import re
    m = re.match(r"\s*(.*?)\s+(F|SP)\s+\d", str(itms_nm))
    return m.group(1).replace(" ", "") if m else ""


def collect_datagokr_futures(start: str, end: str) -> dict:
    """One query per stock name and calendar year (paginated, 1,000 rows/page). Files per stock-year in
    artifacts/data/krx/datagokr_futures/; completed past years are cached, the current year is refreshed."""
    from etf_flow_lab.connectors.datagokr import DataGoKr
    c = DataGoKr()
    folder = OUT / "datagokr_futures"
    folder.mkdir(parents=True, exist_ok=True)
    stats = {"service": "datagokr getStockFuturesPriceInfo_V2", "rows_kept": 0, "rows_seen": 0, "files": 0,
             "cached": 0}
    this_year = int(end[:4])
    for stock, queries in FUT_QUERY.items():
        for y in range(int(start[:4]), this_year + 1):
            f = folder / f"{stock}_{y}.json"
            if f.exists() and y < this_year:
                stats["cached"] += 1
                continue
            end_excl = (date(int(end[:4]), int(end[4:6]), int(end[6:])) + timedelta(days=1)).strftime("%Y%m%d")
            b, e = max(start, f"{y}0101"), min(end_excl, f"{y + 1}0101")
            seen = [r for q in queries for r in c.stock_futures_range(q, b, e)]
            rows = [r for r in seen if futures_base_name(r.get("itmsNm", "")) in FUT_ALIASES[stock]]
            f.write_text(json.dumps({"source": "data.go.kr", "stock": stock, "year": y, "begin": b,
                                     "end_exclusive": e, "items": rows}, ensure_ascii=False), encoding="utf-8")
            stats["rows_seen"] += len(seen)
            stats["rows_kept"] += len(rows)
            stats["files"] += 1
    stats["calls"] = c.calls
    return stats


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--what", choices=["etf", "futures", "stocks"], required=True)
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--source", choices=["krx", "datagokr"], default="krx")
    a = ap.parse_args()
    if a.source == "datagokr":
        if a.what == "stocks":
            raise SystemExit("data.go.kr route covers ETF and stock futures only")
        stats = (collect_datagokr_etf(a.start, a.end) if a.what == "etf"
                 else collect_datagokr_futures(a.start, a.end))
    else:
        stats = collect_krx(a.what, a.start, a.end)
    meta_p = OUT / "collection_meta.json"
    meta = read_json(meta_p) if meta_p.exists() else {"runs": []}
    meta["runs"].append({"at": now_kst_iso(), "what": a.what, "source": a.source, "start": a.start, "end": a.end,
                         **stats})
    write_json(meta_p, meta)
    print(stats)


if __name__ == "__main__":
    main()
