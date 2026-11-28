"""Daily and intraday bars from NH REST (read-only).

Timestamps: NH chart-minute `occurs1_ref_dt` + `occurs1_exch_tm` is the bar START in KST (verified in earlier
project audits: completed bars equal live observations 17,662/17,662). Bars are stored with `start_utc`.
No-trade minutes have no bar. The in-progress bar is dropped (`completed_only`).
"""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

from futures_alpha_graph.connectors.nh_readonly import NHReadOnly, NHError
from futures_alpha_graph.settings import ARTIFACTS, KST, UTC

DATA = ARTIFACTS / "data"
BAR_COLS = ["start_utc", "symbol", "open", "high", "low", "close", "volume", "open_interest", "business_date",
            "source"]


def _f(v):
    try:
        s = str(v).strip().replace(",", "")
        return float(s) if s not in ("", "-") else None
    except (TypeError, ValueError):
        return None


def parse_minute_rows(rows: list[dict], symbol: str, source: str) -> pd.DataFrame:
    recs = []
    for r in rows:
        day, clock = str(r.get("occurs1_ref_dt") or "").strip(), str(r.get("occurs1_exch_tm") or "").strip().zfill(6)
        try:
            start = datetime.strptime(day + clock, "%Y%m%d%H%M%S").replace(tzinfo=KST).astimezone(UTC)
        except ValueError:
            continue
        o, h, l, c = (_f(r.get(f"occurs1_{k}_pric")) for k in ("open", "high", "low", "close"))
        recs.append({"start_utc": start, "symbol": symbol, "open": o, "high": h, "low": l, "close": c,
                     "volume": _f(r.get("occurs1_cum_trd_qty")), "open_interest": _f(r.get("occurs1_opint")),
                     "business_date": (r.get("occurs1_glb_biz_dt") or r.get("occurs1_ref_dt") or "").strip() or None,
                     "source": source})
    df = pd.DataFrame(recs, columns=BAR_COLS)
    if not df.empty:
        df["start_utc"] = pd.to_datetime(df["start_utc"], utc=True)
    return df


def parse_daily_rows(rows: list[dict], symbol: str, source: str) -> pd.DataFrame:
    recs = []
    for r in rows:
        d = str(r.get("occurs1_ref_dt") or r.get("occurs1_biz_dt") or "").strip()
        if len(d) != 8:
            continue
        recs.append({"date": pd.Timestamp(d), "symbol": symbol,
                     **{k: _f(r.get(f"occurs1_{k}_pric")) for k in ("open", "high", "low", "close")},
                     "volume": _f(r.get("occurs1_cum_trd_qty")), "open_interest": _f(r.get("occurs1_opint")),
                     "source": source})
    df = pd.DataFrame(recs)
    if not df.empty:
        df = df.drop_duplicates("date", keep="first").sort_values("date").reset_index(drop=True)
    return df


def fetch_daily(client: NHReadOnly, symbol: str, exch_cd: str, *, market="overseas", night=False,
                continuous=False) -> pd.DataFrame:
    if market == "overseas":
        body = {"exch_cd": exch_cd, "sym": symbol, "inq_strt_dt": "00000000", "inq_ed_dt": "99999999",
                "req_qty": "9999", "cidx_yn": "0"}
    else:
        body = {"nght_tp": "2" if night else "1", "sym": symbol, "inq_strt_dt": "00000000",
                "inq_ed_dt": "99999999", "req_qty": "9999", "cidx_yn": "1" if continuous else "0",
                "fut_cidx_exp_mod": "0"}
    rows = client.paged("chart-daily", body, first_cursor="99999999", max_pages=5)
    return parse_daily_rows(rows, symbol, f"NH chart-daily {market}{' continuous' if continuous else ''}")


def fetch_minutes(client: NHReadOnly, symbol: str, exch_cd: str, *, market="overseas", dcnt=5,
                  since: datetime | None = None, max_pages=120, now: datetime | None = None,
                  continuous=False) -> tuple[pd.DataFrame, dict]:
    """Page back from the latest bar until `since` (UTC) or no more data. Returns (bars, fetch_meta)."""
    now = now or datetime.now(UTC)
    if market == "overseas":
        body = {"exch_cd": exch_cd, "sym": symbol, "inq_strt_dt": "00000000", "strt_tm": "000000",
                "inq_ed_dt": "99999999", "ed_tm": "235959", "req_qty": "9999", "dcnt": str(dcnt), "cidx_yn": "0"}
    else:
        body = {"nght_tp": "1", "sym": symbol, "inq_strt_dt": "00000000", "strt_tm": "000000",
                "inq_ed_dt": "99999999", "ed_tm": "235959", "req_qty": "9999", "dcnt": str(dcnt),
                "cidx_yn": "1" if continuous else "0", "fut_cidx_exp_mod": "0"}
    frames, cursor, seen, pages, stop = [], "99999999", set(), 0, "end_of_data"
    for _ in range(max_pages):
        data = client.call("chart-minute", {**body, "nxt_key": cursor})
        pages += 1
        page = parse_minute_rows(client.rows(data), symbol, f"NH chart-minute {market} dcnt={dcnt}")
        if page.empty:
            break
        frames.append(page)
        if since is not None and page["start_utc"].min() <= pd.Timestamp(since):
            stop = "reached_since"
            break
        nxt = client.cursor(data)
        if not nxt or nxt in seen or nxt == cursor:
            break
        seen.add(nxt)
        cursor = nxt
    else:
        stop = "max_pages"
    df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=BAR_COLS)
    meta = {"symbol": symbol, "pages": pages, "stop_reason": stop, "raw_rows": int(len(df))}
    if not df.empty:
        dup_conflict = int(df.duplicated("start_utc", keep=False).sum() - df.duplicated(keep=False).sum())
        df = df.drop_duplicates("start_utc", keep="first").sort_values("start_utc").reset_index(drop=True)
        cutoff = pd.Timestamp(now) - pd.Timedelta(minutes=dcnt)
        meta["dropped_incomplete"] = int((df["start_utc"] > cutoff).sum())
        df = df[df["start_utc"] <= cutoff].reset_index(drop=True)
        meta["duplicate_conflicts"] = max(dup_conflict, 0)
        if since is not None:
            df = df[df["start_utc"] >= pd.Timestamp(since)].reset_index(drop=True)
    return df, meta


def save_bars(df: pd.DataFrame, kind: str, symbol: str) -> Path:
    path = DATA / kind / f"{symbol}.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(path, index=False)
    return path


def load_bars(kind: str, symbol: str) -> pd.DataFrame | None:
    path = DATA / kind / f"{symbol}.parquet"
    return pd.read_parquet(path) if path.exists() else None
