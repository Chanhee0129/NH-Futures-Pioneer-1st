"""GDELT Global Frontpage Graph (GFG) collector — point-in-time US financial headlines per Korean trading day.

For Korean trading day t the snapshot is the GFG hourly crawl at 22:00 UTC on calendar day t-1 (= 07:00 KST on t),
i.e. what US financial frontpages showed after the US close. available_at = HTTP Last-Modified of the snapshot file
(GDELT's actual publication time). A snapshot is only used if available_at < 08:30 KST on t. Fallback hours: 21, 23 UTC.

Raw files (~250 MB gz, ~9M links) are streamed and filtered on the fly; only links from the fixed frontpage list are
kept in data_local/news/gfg/<YYYYMMDD>.parquet (git-ignored: headline text belongs to publishers).

python -m event_to_alpha.data.gdelt_gfg plan            # write the pre-registered day samples (return-blind)
python -m event_to_alpha.data.gdelt_gfg collect pilot30  # or sample120 / sample240 / all
"""
from __future__ import annotations

import json
import re
import sys
import time
import zlib
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import numpy as np
import pandas as pd
import requests

from event_to_alpha import config as C

BASE = "https://data.gdeltproject.org/gdeltv3/gfg/alpha/{ts}.LINKS.TXT.gz"
NEWS = C.DATA / "news" / "gfg"
LOG = C.DATA / "news" / "gfg_log.jsonl"
PLAN = C.CONFIGS / "news_day_samples.json"
MAX_BYTES_PER_SEC = 20_000_000   # throttle: leave bandwidth for other sessions' live NH streams
FRONT = set(C.GFG_FRONTPAGES)


def kr_days() -> list[pd.Timestamp]:
    p = pd.read_parquet(C.DATA / "MARKET_PANEL.parquet", columns=["date", "asset"])
    return sorted(pd.to_datetime(p[p.asset.isin(C.ASSETS)].date.unique()))


def plan() -> dict:
    """Systematic, return-blind samples over all Korean trading days (fixed before any news is read)."""
    days = kr_days()
    n = len(days)
    def pick(k):
        return [str(days[i].date()) for i in sorted(set(np.round(np.linspace(0, n - 1, k)).astype(int)))]
    out = {"created_at": datetime.now(timezone.utc).isoformat(), "rule": "np.linspace(0, N-1, k) over all KR trading days "
           "2020-01-03..2026-11-26 (N=%d); chosen by calendar position only, before any return or news inspection" % n,
           "pilot30": pick(30), "sample120": pick(120), "sample240": pick(240), "all": [str(d.date()) for d in days]}
    C.write_json(PLAN, out)
    return {k: len(v) for k, v in out.items() if isinstance(v, list)}


def _decode(b: bytes) -> str:
    try:
        return b.decode("utf-8")
    except UnicodeDecodeError:
        return b.decode("cp1252", "replace")


def _head(ts: str) -> tuple[int, datetime | None]:
    r = requests.head(BASE.format(ts=ts), timeout=60, allow_redirects=True)
    size = int(r.headers.get("x-goog-stored-content-length") or r.headers.get("Content-Length") or 0)
    lm = r.headers.get("Last-Modified")
    return (size if r.status_code == 200 else 0), (parsedate_to_datetime(lm) if lm else None)


def fetch_snapshot(ts: str) -> tuple[pd.DataFrame, dict]:
    url = BASE.format(ts=ts)
    t0 = time.time()
    r = requests.get(url, stream=True, timeout=120)
    r.raise_for_status()
    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    buf = b""
    n_lines = 0
    nbytes = 0
    keep = []
    tstart = time.time()
    for chunk in r.iter_content(1 << 20):
        nbytes += len(chunk)
        buf += d.decompress(chunk)
        *lines, buf = buf.split(b"\n")
        for ln in lines:
            n_lines += 1
            # cheap prefilter on bytes before decoding
            if b"https://www." not in ln[:60] and b"https://seekingalpha" not in ln[:60] and b"https://fortune" not in ln[:60] \
                    and b"https://finance.yahoo" not in ln[:60] and b"https://apnews" not in ln[:60]:
                continue
            p = _decode(ln).split("\t")
            if len(p) < 6 or p[1] not in FRONT:
                continue
            keep.append((p[0], p[1], int(p[2]), float(p[3] or 0), p[4], p[5].strip()))
        # throttle
        el = time.time() - tstart
        if nbytes / MAX_BYTES_PER_SEC > el:
            time.sleep(nbytes / MAX_BYTES_PER_SEC - el)
    df = pd.DataFrame(keep, columns=["snapshot", "frontpage", "link_id", "link_perc", "to_url", "link_text"])
    meta = {"url": url, "bytes": nbytes, "lines": n_lines, "kept": len(df), "secs": round(time.time() - t0, 1)}
    return df, meta


def clean(df: pd.DataFrame) -> pd.DataFrame:
    """Headline candidates: link text >= 25 chars with >= 4 words, de-duplicated within a frontpage."""
    df = df.copy()
    df["link_text"] = df.link_text.str.replace(r"\s+", " ", regex=True).str.strip()
    df = df[(df.link_text.str.len() >= 25) & (df.link_text.str.count(" ") >= 3)]
    df = df[~df.link_text.str.contains(r"^(?:Sign in|Subscribe|Log in|Skip to|Advertisement|Cookie)", case=False, regex=True)]
    df = df.sort_values("link_perc").drop_duplicates(["frontpage", "link_text"])
    return df


def collect_day(kr_date: str) -> dict:
    t = pd.Timestamp(kr_date)
    cutoff = pd.Timestamp(f"{kr_date} {C.INFO_CUTOFF_KST}", tz="Asia/Seoul").tz_convert("UTC")
    prev = t - pd.Timedelta(days=1)
    out = NEWS / f"{t:%Y%m%d}.parquet"
    rec = {"kr_date": kr_date, "cutoff_utc": cutoff.isoformat()}
    if out.exists():
        rec["status"] = "CACHED"
        return rec
    for h in [C.GFG_SNAPSHOT_HOUR_UTC] + C.GFG_FALLBACK_HOURS_UTC:
        ts = f"{prev:%Y%m%d}{h:02d}0000"
        try:
            size, lm = _head(ts)
        except Exception as e:  # network
            rec.setdefault("errors", []).append(f"{ts}: HEAD {type(e).__name__}")
            continue
        if size < 1_000_000:
            rec.setdefault("missing", []).append({"ts": ts, "bytes": size})
            continue
        if lm is None or pd.Timestamp(lm) >= cutoff:
            rec.setdefault("too_late", []).append({"ts": ts, "last_modified": str(lm)})
            continue
        try:
            df, meta = fetch_snapshot(ts)
        except Exception as e:
            rec.setdefault("errors", []).append(f"{ts}: GET {type(e).__name__}")
            continue
        df = clean(df)
        df["kr_date"] = kr_date
        df["first_seen_at"] = pd.Timestamp(datetime.strptime(ts, "%Y%m%d%H%M%S"), tz="UTC")
        df["available_at"] = pd.Timestamp(lm).tz_convert("UTC")
        out.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(out, index=False)
        rec.update({"status": "OK", "snapshot": ts, "last_modified": str(lm), "headlines": len(df),
                    "frontpages": int(df.frontpage.nunique()), **{k: meta[k] for k in ("bytes", "lines", "kept", "secs")}})
        return rec
    rec["status"] = "UNAVAILABLE"
    return rec


def collect(sample: str, reverse: bool = False) -> None:
    days = json.loads(PLAN.read_text(encoding="utf-8"))[sample]
    if reverse:  # second worker walks the same pre-registered list from the end (no change to the sample)
        days = days[::-1]
    LOG.parent.mkdir(parents=True, exist_ok=True)
    for i, d in enumerate(days):
        rec = collect_day(d)
        rec["sample"] = sample
        rec["logged_at"] = datetime.now(timezone.utc).isoformat()
        if rec.get("status") != "CACHED":
            with LOG.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        print(i + 1, len(days), d, rec.get("status"), rec.get("headlines"), rec.get("secs"), flush=True)


if __name__ == "__main__":
    if sys.argv[1] == "plan":
        print(plan())
    elif sys.argv[1] == "collect":
        collect(sys.argv[2], reverse=len(sys.argv) > 3 and sys.argv[3] == "reverse")
