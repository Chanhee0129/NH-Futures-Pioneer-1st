"""Track 1 (domestic) — collect every KRX futures daily row from data.go.kr (FSC derivative price API) and normalise.

  python -m futures_alpha_graph.track1.kr_collect [--max-calls 900]

Monthly windows (beginBasDt <= basDt < endBasDt), 10,000 rows per page, resumable through the response cache.
The first available date is 2020-01-02 (measured with endBasDt searches on 2026-11-29). Raw pages and the normalised
parquet stay in the git-ignored artifacts area (KOGL type 4: no redistribution). No NH calls, no LLM calls.
"""
from __future__ import annotations

import argparse
import json

import pandas as pd

from futures_alpha_graph.settings import ARTIFACTS, now_kst_iso, write_json
from futures_alpha_graph.track1 import datagokr as dg

OP = "getStockFuturesPriceInfo_V2"
OUT = ARTIFACTS / "track1_dataset" / "kr"
NUM = ["clpr", "vs", "mkp", "hipr", "lopr", "sptPrc", "stmPrc", "trqu", "trPrc", "opnint"]


def months(start="2020-01-01", end="2026-12-01"):
    m = pd.date_range(start, end, freq="MS")
    return [(a.strftime("%Y%m%d"), b.strftime("%Y%m%d")) for a, b in zip(m[:-1], m[1:])]


def collect(max_calls: int) -> dict:
    c = dg.Client()
    log = {"started_at": now_kst_iso(), "windows": {}}
    (OUT / "monthly").mkdir(parents=True, exist_ok=True)
    for a, b in months():
        mf = OUT / "monthly" / f"{a[:6]}.parquet"
        page, got, total, rows = 1, 0, None, []
        while True:
            if c.live_calls >= max_calls:
                log["stopped"] = f"max_calls {max_calls} reached"
                break
            r = c.get("derivative", OP, {"beginBasDt": a, "endBasDt": b, "numOfRows": 10000, "pageNo": page})
            h = dg.header(r)
            if h["resultCode"] != "00":
                log["windows"][a] = {"error": h}
                break
            it = dg.items(r)
            total = h["totalCount"]
            rows += it
            got += len(it)
            if not it or got >= (total or 0):
                break
            page += 1
        if rows and got >= (total or 0):
            normalise(rows).to_parquet(mf, index=False)
        log["windows"][a] = {"totalCount": total, "rows": got, "pages": page, "complete": bool(total is not None and got >= total)}
        print(a, total, got, page, "live", c.live_calls, flush=True)
        if "stopped" in log:
            break
    log["live_calls"], log["finished_at"] = c.live_calls, now_kst_iso()
    return {"log": log}


def normalise(rows: list[dict]) -> pd.DataFrame:
    df = pd.DataFrame(rows)
    for k in NUM:
        df[k] = pd.to_numeric(df[k].astype(str).str.replace(",", ""), errors="coerce")
    df["date"] = pd.to_datetime(df["basDt"], format="%Y%m%d")
    df["session"] = df["prdCtg"].str.extract(r"\((주간|야간)\)")[0].map({"주간": "DAY", "야간": "NIGHT"}).fillna("DAY")
    df["product"] = df["prdCtg"].str.replace(r"^파생\s+선물\s+", "", regex=True).str.replace(r"\s*\((주간|야간)\)\s*$", "", regex=True).str.strip()
    nm = df["itmsNm"].str.replace(r"\s+", " ", regex=True).str.strip()
    df["is_spread"] = nm.str.contains(r"\bSP\b|스프레드", regex=True)
    df["expiry_ym"] = nm.str.extract(r"F (\d{6})")[0]
    return df.drop_duplicates(["date", "session", "srtnCd"]).sort_values(["date", "session", "srtnCd"]).reset_index(drop=True)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-calls", type=int, default=900)
    a = ap.parse_args(argv)
    OUT.mkdir(parents=True, exist_ok=True)
    res = collect(a.max_calls)
    df = pd.concat([pd.read_parquet(f) for f in sorted((OUT / "monthly").glob("*.parquet"))], ignore_index=True)
    df.to_parquet(OUT / "kr_futures_all_rows.parquet", index=False)
    res["log"] |= {"rows_normalised": int(len(df)), "first_date": str(df.date.min().date()), "last_date": str(df.date.max().date()),
                   "products": int(df["product"].nunique()), "contracts": int(df["srtnCd"].nunique())}
    write_json(OUT / "collect_log.json", res["log"])
    print(json.dumps({k: v for k, v in res["log"].items() if k != "windows"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
