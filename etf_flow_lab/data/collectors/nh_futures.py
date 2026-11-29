"""NH REST (DEMO host, read-only) collection of Samsung / SK hynix single-stock futures.

What NH serves (probed 2026-11-29): live contracts only (expired months return 0 rows); Dec-26 daily from 2025-12-12
and 1-min from 2026-01-12; the continuous front-month series (cidx_yn=1) has daily data back to 2021 and 1-min back
to 2025-12. Timestamps: occurs1_ref_dt + occurs1_exch_tm = bar START in KST (earlier project audit).
Server read timeouts are frequent on chart-minute; calls are retried with backoff (max 6 tries), sequentially, at
most 4 calls/s. No order endpoint exists in the client.

Output: artifacts/data/nh/{daily,minute}/<symbol>.parquet and artifacts/data/nh/collection_meta.json
"""
from __future__ import annotations

import argparse
import time
from datetime import datetime

import pandas as pd

from etf_flow_lab.connectors.nh_readonly import NHError, NHReadOnly
from etf_flow_lab.settings import ARTIFACTS, KST, UTC, now_kst_iso, write_json

OUT = ARTIFACTS / "data" / "nh"
UNDERLYINGS = {"005930": "A11", "000660": "A50"}
LIVE_MONTHS = ["6C", "71", "72", "73", "76", "79"]   # Dec-26, Jan-27, Feb-27, Mar-27, Jun-27, Sep-27


def _f(v):
    try:
        s = str(v).strip().replace(",", "")
        return float(s) if s not in ("", "-") else None
    except (TypeError, ValueError):
        return None


def call_retry(c: NHReadOnly, api: str, body: dict, tries: int = 6) -> dict:
    for k in range(tries):
        try:
            return c.call(api, body)
        except NHError as e:
            if "transport error" not in str(e) or k == tries - 1:
                raise
            time.sleep(3 + 3 * k)
    raise AssertionError


def daily(c: NHReadOnly, sym: str, continuous: bool, exp_mod: str = "0") -> pd.DataFrame:
    body = {"nght_tp": "1", "sym": sym, "inq_strt_dt": "00000000", "inq_ed_dt": "99999999", "req_qty": "9999",
            "cidx_yn": "1" if continuous else "0", "fut_cidx_exp_mod": exp_mod}
    rows, cur, seen = [], "99999999", set()
    for _ in range(30):
        d = call_retry(c, "chart-daily", {**body, "nxt_key": cur})
        page = c.rows(d)
        rows += page
        nxt = c.cursor(d)
        if not page or not nxt or nxt in seen or nxt == cur:
            break
        seen.add(nxt)
        cur = nxt
    recs = []
    for r in rows:
        dt = str(r.get("occurs1_ref_dt") or "").strip()
        if len(dt) != 8:
            continue
        recs.append({"date": dt, "open": _f(r.get("occurs1_open_pric")), "high": _f(r.get("occurs1_high_pric")),
                     "low": _f(r.get("occurs1_low_pric")), "close": _f(r.get("occurs1_close_pric")),
                     "volume": _f(r.get("occurs1_cum_trd_qty")), "open_interest": _f(r.get("occurs1_opint"))})
    df = pd.DataFrame(recs)
    if not df.empty:
        df = df.drop_duplicates("date").sort_values("date").reset_index(drop=True)
    return df


def minutes(c: NHReadOnly, sym: str, continuous: bool, since: str, exp_mod: str = "0") -> tuple[pd.DataFrame, dict]:
    body = {"nght_tp": "1", "sym": sym, "inq_strt_dt": "00000000", "strt_tm": "000000", "inq_ed_dt": "99999999",
            "ed_tm": "235959", "req_qty": "9999", "dcnt": "1", "cidx_yn": "1" if continuous else "0",
            "fut_cidx_exp_mod": exp_mod}
    rows, cur, seen, pages, stop = [], "99999999", set(), 0, "end_of_data"
    for _ in range(120):
        d = call_retry(c, "chart-minute", {**body, "nxt_key": cur})
        pages += 1
        page = c.rows(d)
        rows += page
        if page and min(str(r.get("occurs1_ref_dt")) for r in page) < since:
            stop = "reached_since"
            break
        nxt = c.cursor(d)
        if not page or not nxt or nxt in seen or nxt == cur:
            break
        seen.add(nxt)
        cur = nxt
    recs = []
    for r in rows:
        day, clock = str(r.get("occurs1_ref_dt") or "").strip(), str(r.get("occurs1_exch_tm") or "").strip().zfill(6)
        try:
            start = datetime.strptime(day + clock, "%Y%m%d%H%M%S").replace(tzinfo=KST)
        except ValueError:
            continue
        recs.append({"start_kst": start, "date": day, "hhmm": clock[:4], "open": _f(r.get("occurs1_open_pric")),
                     "high": _f(r.get("occurs1_high_pric")), "low": _f(r.get("occurs1_low_pric")),
                     "close": _f(r.get("occurs1_close_pric")), "volume": _f(r.get("occurs1_cum_trd_qty")),
                     "open_interest": _f(r.get("occurs1_opint"))})
    df = pd.DataFrame(recs)
    meta = {"pages": pages, "stop": stop, "raw_rows": len(df)}
    if not df.empty:
        df = df.drop_duplicates("start_kst").sort_values("start_kst").reset_index(drop=True)
        df = df[df["date"] >= since].reset_index(drop=True)
        now = datetime.now(KST)
        df = df[df["start_kst"] <= pd.Timestamp(now) - pd.Timedelta(minutes=1)].reset_index(drop=True)
        meta.update(rows=len(df), first=str(df["start_kst"].min()), last=str(df["start_kst"].max()),
                    days=int(df["date"].nunique()))
    return df, meta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="20260501")
    ap.add_argument("--contract-minute-since", default="20261001")
    a = ap.parse_args()
    c = NHReadOnly("domestic")
    meta = {"collected_at": now_kst_iso(), "host": "NH DEMO (read-only market data)", "series": {}}
    for und, pre in UNDERLYINGS.items():
        front = f"{pre}6C000"
        for name, sym, cont in [(f"{und}_CONT", front, True)] + [(f"{pre}{m}000", f"{pre}{m}000", False)
                                                                 for m in LIVE_MONTHS]:
            df = daily(c, sym, cont)
            p = OUT / "daily" / f"{name}.parquet"
            p.parent.mkdir(parents=True, exist_ok=True)
            df.to_parquet(p, index=False)
            meta["series"][f"daily:{name}"] = {"rows": len(df), "first": df["date"].min() if len(df) else None,
                                               "last": df["date"].max() if len(df) else None}
            print("daily", name, len(df), flush=True)
        for name, sym, cont, since in [(f"{und}_CONT", front, True, a.since),
                                       (front, front, False, a.contract_minute_since),
                                       (f"{pre}71000", f"{pre}71000", False, a.contract_minute_since)]:
            df, m = minutes(c, sym, cont, since)
            p = OUT / "minute" / f"{name}.parquet"
            p.parent.mkdir(parents=True, exist_ok=True)
            df.to_parquet(p, index=False)
            meta["series"][f"minute:{name}"] = m
            print("minute", name, m, flush=True)
    meta["calls"] = c.call_summary()
    write_json(OUT / "collection_meta.json", meta)


if __name__ == "__main__":
    main()
