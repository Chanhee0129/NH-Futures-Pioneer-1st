"""GDELT 2.0 GKG fallback (page titles) for Korean days where the Frontpage Graph is empty/degraded (2025+).

GFG (pre-registered primary) went from ~9M links/hour to 41k (2025-09) and 45-byte empty files (late 2025 onward).
For those days we read GKG 15-minute files labelled 12:00..23:00 UTC on the previous calendar day, keep financial-news
domains, and take <PAGE_TITLE> as the headline. first_seen_at = file label; available_at = file Last-Modified (< cutoff).
Saved to data_local/news/gkg/<YYYYMMDD>.parquet with the same columns as GFG rows (frontpage = source domain).

python -m event_to_alpha.data.gdelt_gkg collect since 2025-01-01      # union of pre-registered samples from that date
python -m event_to_alpha.data.gdelt_gkg day 2026-11-30                 # one day (e.g. latest live day)
"""
from __future__ import annotations

import io
import json
import re
import sys
import time
import zipfile
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import pandas as pd
import requests

from event_to_alpha import config as C

BASE = "https://data.gdeltproject.org/gdeltv2/{ts}.gkg.csv.zip"
OUT = C.DATA / "news" / "gkg"
LOG = C.DATA / "news" / "gkg_log.jsonl"
DOMAINS = {"cnbc.com", "marketwatch.com", "wsj.com", "foxbusiness.com", "reuters.com", "apnews.com", "bloomberg.com", "ft.com",
           "nytimes.com", "yahoo.com", "investing.com", "fortune.com", "businessinsider.com", "barrons.com", "cnn.com",
           "washingtonpost.com", "seekingalpha.com", "morningstar.com", "kiplinger.com", "axios.com"}
TITLE = re.compile(r"<PAGE_TITLE>(.*?)</PAGE_TITLE>")
MAX_BYTES_PER_SEC = 5_000_000


def collect_day(kr_date: str) -> dict:
    t = pd.Timestamp(kr_date)
    out = OUT / f"{t:%Y%m%d}.parquet"
    if out.exists():
        return {"kr_date": kr_date, "status": "CACHED"}
    cutoff = pd.Timestamp(f"{kr_date} {C.INFO_CUTOFF_KST}", tz="Asia/Seoul").tz_convert("UTC")
    prev = t - pd.Timedelta(days=1)
    rows, files, missing, nbytes = [], 0, [], 0
    t0 = time.time()
    for h in range(12, 23 + 1):
        for m in (0, 15, 30, 45):
            if h == 23 and m > 0:
                continue
            ts = f"{prev:%Y%m%d}{h:02d}{m:02d}00"
            try:
                r = requests.get(BASE.format(ts=ts), timeout=60)
            except requests.RequestException:
                missing.append(ts)
                continue
            if r.status_code != 200 or len(r.content) < 1000:
                missing.append(ts)
                continue
            lm = r.headers.get("Last-Modified")
            lm = pd.Timestamp(parsedate_to_datetime(lm)) if lm else None
            if lm is None or lm >= cutoff:
                missing.append(ts + ":too_late")
                continue
            nbytes += len(r.content)
            files += 1
            z = zipfile.ZipFile(io.BytesIO(r.content))
            for ln in z.read(z.namelist()[0]).split(b"\n"):
                q = ln.decode("utf-8", "replace").split("\t")
                if len(q) < 27 or q[3] not in DOMAINS:
                    continue
                m_ = TITLE.search(q[26])
                if not m_:
                    continue
                title = re.sub(r"\s+", " ", m_.group(1)).strip()
                title = re.sub(r"\s*[|\-–]\s*(Reuters|CNBC|AP News|Fox Business|MarketWatch|Bloomberg|WSJ|Yahoo Finance|Fortune|CNN Business|Barron's)$", "", title)
                rows.append((ts, q[3], 0, 50.0, q[4], title, pd.Timestamp(datetime.strptime(ts, "%Y%m%d%H%M%S"), tz="UTC"), lm))
            el = time.time() - t0
            if nbytes / MAX_BYTES_PER_SEC > el:
                time.sleep(nbytes / MAX_BYTES_PER_SEC - el)
    df = pd.DataFrame(rows, columns=["snapshot", "frontpage", "link_id", "link_perc", "to_url", "link_text", "first_seen_at", "available_at"])
    df = df[(df.link_text.str.len() >= 25)].drop_duplicates(["frontpage", "link_text"])
    df["kr_date"] = kr_date
    df["news_source"] = "GDELT_GKG_FALLBACK"
    OUT.mkdir(parents=True, exist_ok=True)
    if len(df):
        df.to_parquet(out, index=False)
    rec = {"kr_date": kr_date, "status": "OK" if len(df) else "EMPTY", "files": files, "missing_files": len(missing), "bytes": nbytes,
           "titles": len(df), "domains": int(df.frontpage.nunique()) if len(df) else 0, "secs": round(time.time() - t0, 1),
           "logged_at": datetime.now(timezone.utc).isoformat()}
    with LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec) + "\n")
    return rec


if __name__ == "__main__":
    if sys.argv[1] == "day":
        print(collect_day(sys.argv[2]))
    elif sys.argv[1] == "collect":
        since = sys.argv[3] if len(sys.argv) > 3 else "2025-01-01"
        plan = json.loads((C.CONFIGS / "news_day_samples.json").read_text(encoding="utf-8"))
        days = sorted(d for d in set(plan["pilot30"]) | set(plan["sample240"]) if d >= since)
        for i, d in enumerate(days):
            r = collect_day(d)
            print(i + 1, len(days), d, r.get("status"), r.get("titles"), r.get("files"), r.get("secs"), flush=True)
