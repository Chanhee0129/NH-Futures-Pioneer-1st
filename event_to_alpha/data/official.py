"""Official US macro releases 2020-2026: exact release days + first-print values (point-in-time), FOMC statements/minutes.

Sources (public, no key, no login):
  * ALFRED vintage list  https://alfred.stlouisfed.org/series/downloaddata?seid=<ID>   (<option> list of vintage dates)
  * ALFRED first prints  https://alfred.stlouisfed.org/graph/alfredgraph.csv?id=<ID>&vintage_date=<D>
  * Fed FOMC calendar    https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm (+ fomchistorical2020.htm)
  * Fed statement pages  monetaryYYYYMMDD[a|b].htm  ("For release at 2:00 p.m.")
A release event = an ALFRED vintage on which a NEW observation period first appears (revision-only vintages are dropped).
Release clock times: BLS CPI/PPI/Employment, DOL claims, BEA GDP = 08:30 ET (standing practice; WMM 2002-2020 confirms);
BEA Personal Income & Outlays (PCE) = 08:30 ET before 2025, 10:00 ET from 2025 (BEA schedule). Every release time is before
the US close, so for the daily design it maps to the next Korean decision (08:30 KST) after the release.

No consensus/expectation data exist in any free source we found -> "surprise" is NOT computed. We report
(a) change vs the previous release's first print and (b) the US 2Y-yield move over the release session (market reaction).

python -m event_to_alpha.data.official build
"""
from __future__ import annotations

import io
import re
import sys
import time

import pandas as pd
import requests

from event_to_alpha import config as C

UA = {"User-Agent": "curl/8.4.0"}
RAW = C.DATA / "official"
SERIES = {  # id -> (event_type, shock_type, transform)
    "CPIAUCSL": ("CPI", "INFLATION", "pct_mom"),
    "PPIFIS": ("PPI", "INFLATION", "pct_mom"),
    "PCEPI": ("PCE", "INFLATION", "pct_mom"),
    "PAYEMS": ("NFP", "GROWTH", "diff"),
    "ICSA": ("JOBLESS_CLAIMS", "GROWTH", "level"),
    "GDPC1": ("GDP", "GROWTH", "pct_qoq_ann"),
}
START, END = "2019-12-01", "2026-11-30"


def _get(url: str, tries: int = 4) -> str:
    for i in range(tries):
        try:
            r = requests.get(url, headers=UA, timeout=60)
            if r.status_code == 200:
                return r.text
        except requests.RequestException:
            pass
        time.sleep(2 * (i + 1))
    raise RuntimeError(f"failed: {url}")


def vintage_dates(sid: str) -> list[str]:
    html = _get(f"https://alfred.stlouisfed.org/series/downloaddata?seid={sid}")
    ds = sorted(set(re.findall(r'<option value="(\d{4}-\d{2}-\d{2})"', html)))
    return [d for d in ds if START <= d <= END]


def vintage(sid: str, d: str) -> pd.Series:
    cache = RAW / "alfred" / f"{sid}_{d}.csv"
    if cache.exists():
        txt = cache.read_text(encoding="utf-8")
    else:
        txt = _get(f"https://alfred.stlouisfed.org/graph/alfredgraph.csv?id={sid}&vintage_date={d}")
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(txt, encoding="utf-8")
        time.sleep(0.4)
    f = pd.read_csv(io.StringIO(txt))
    f.columns = ["obs", "v"]
    f["v"] = pd.to_numeric(f.v, errors="coerce")
    return f.dropna().set_index("obs")["v"]


def releases(sid: str) -> list[dict]:
    et, shock, tr = SERIES[sid]
    out, last_obs = [], None
    for d in vintage_dates(sid):
        s = vintage(sid, d)
        if len(s) < 3:
            continue
        obs = s.index[-1]
        if last_obs is not None and obs <= last_obs:
            continue  # revision-only vintage
        last_obs = obs
        v, v1, v2 = s.iloc[-1], s.iloc[-2], s.iloc[-3]
        if tr == "pct_mom":
            val, prev = 100 * (v / v1 - 1), 100 * (v1 / v2 - 1)
            unit = "% m/m"
        elif tr == "diff":
            val, prev = v - v1, v1 - v2
            unit = "thousand jobs m/m"
        elif tr == "pct_qoq_ann":
            val, prev = 100 * ((v / v1) ** 4 - 1), 100 * ((v1 / v2) ** 4 - 1)
            unit = "% q/q saar"
        else:
            val, prev = v, v1
            unit = "claims (level)"
        hhmm = "08:30" if not (sid == "PCEPI" and d >= "2025-01-01") else "10:00"
        out.append({"event_type": et, "shock_type": shock, "series_id": sid, "release_date": d, "release_time_et": hhmm,
                    "obs_period": obs, "first_print": float(v), "value": round(float(val), 4), "prev_value_same_vintage": round(float(prev), 4),
                    "change_vs_prev": round(float(val - prev), 4), "unit": unit,
                    "source_url": f"https://alfred.stlouisfed.org/graph/alfredgraph.csv?id={sid}&vintage_date={d}",
                    "consensus": None, "surprise_note": "NO_CONSENSUS_DATA: change_vs_prev is not a surprise"})
    return out


def fomc() -> list[dict]:
    pages = ["https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm",
             "https://www.federalreserve.gov/monetarypolicy/fomchistorical2020.htm"]
    links, minutes = set(), set()
    for u in pages:
        html = _get(u)
        links |= set(re.findall(r"/newsevents/pressreleases/(monetary(20\d{6})([a-z]))\.htm", html))
        # minutes: "fomcminutesYYYYMMDD.htm" is the MEETING date; release date text "Released Month D, YYYY"
        for m in re.finditer(r"fomcminutes(20\d{6})\.htm.{0,400}?Released ([A-Z][a-z]+ \d{1,2}, \d{4})", html, re.S):
            minutes.add((m.group(1), m.group(2)))
        time.sleep(0.5)
    out = []
    for page, ymd, suf in sorted(links):
        if not (START.replace("-", "") <= ymd <= END.replace("-", "")):
            continue
        url = f"https://www.federalreserve.gov/newsevents/pressreleases/{page}.htm"
        cache = RAW / "fed" / f"{page}.html"
        if cache.exists():
            html = cache.read_text(encoding="utf-8")
        else:
            html = _get(url)
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(html, encoding="utf-8")
            time.sleep(0.5)
        m = re.search(r"For release at (\d{1,2}):(\d{2}) ([ap])\.m\.", html)
        hhmm = None
        if m:
            h = int(m.group(1)) % 12 + (12 if m.group(3) == "p" else 0)
            hhmm = f"{h:02d}:{m.group(2)}"
        title = re.search(r"<title>(.*?)</title>", html, re.S)
        title = re.sub(r"\s+", " ", title.group(1)).strip().replace("&quot;", '"').replace("&#39;", "'") if title else ""
        body = re.sub(r"<[^>]+>", " ", html)
        is_policy = bool(re.search(r"Federal Open Market Committee|FOMC statement|federal funds rate", body[:20000], re.I))
        if not is_policy:
            continue
        rate = re.search(r"target range for the federal funds rate (?:at|to) ([\d\s/\-–to]+?) percent", body)
        et = "FOMC_STATEMENT" if "issues FOMC statement" in title else "FED_OTHER_POLICY_RELEASE"
        out.append({"event_type": et, "shock_type": "MONETARY_POLICY", "series_id": page,
                    "release_date": f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:]}", "release_time_et": hhmm or "14:00",
                    "time_source": "statement page" if hhmm else "ASSUMED 14:00", "title": title,
                    "fed_funds_target_text": rate.group(1).strip() if rate else None, "source_url": url,
                    "consensus": None, "surprise_note": "NO_CONSENSUS_DATA"})
    for meet, rel in sorted(minutes):
        d = pd.Timestamp(rel)
        if not (START <= str(d.date()) <= END):
            continue
        out.append({"event_type": "FOMC_MINUTES", "shock_type": "MONETARY_POLICY", "series_id": f"fomcminutes{meet}",
                    "release_date": str(d.date()), "release_time_et": "14:00", "time_source": "Fed practice (WMM 147/149 at 14:00)",
                    "source_url": f"https://www.federalreserve.gov/monetarypolicy/fomcminutes{meet}.htm",
                    "consensus": None, "surprise_note": "NO_CONSENSUS_DATA"})
    return out


def map_to_kr(ev: pd.DataFrame, kr_days: pd.DatetimeIndex) -> pd.DataFrame:
    ts = [pd.Timestamp(f"{d} {t}", tz="America/New_York").tz_convert("UTC") for d, t in zip(ev.release_date, ev.release_time_et)]
    ev = ev.copy()
    ev["released_at_utc"] = ts
    cut = pd.Series([pd.Timestamp(f"{d.date()} {C.INFO_CUTOFF_KST}", tz="Asia/Seoul").tz_convert("UTC") for d in kr_days], index=kr_days).sort_index()
    kd = []
    for t in ev.released_at_utc:
        nxt = cut[cut > t]
        kd.append(nxt.index[0] if len(nxt) else pd.NaT)
    ev["kr_date"] = kd
    ev["available_at_utc"] = ev.released_at_utc
    return ev


def build() -> dict:
    rows = []
    for sid in SERIES:
        r = releases(sid)
        print(sid, len(r), flush=True)
        rows += r
    f = fomc()
    print("FOMC", len(f), flush=True)
    rows += f
    ev = pd.DataFrame(rows)
    panel = pd.read_parquet(C.DATA / "MARKET_PANEL.parquet", columns=["date", "asset"])
    kr_days = pd.DatetimeIndex(sorted(panel[panel.asset.isin(C.ASSETS)].date.unique()))
    ev = map_to_kr(ev, kr_days)
    ev["official_event_id"] = ev.event_type + ":" + ev.release_date
    ev.to_parquet(C.DATA / "official_events.parquet", index=False)
    summ = ev.groupby("event_type").agg(n=("release_date", "size"), first=("release_date", "min"), last=("release_date", "max")).reset_index()
    return {"n": len(ev), "by_type": summ.to_dict("records"), "unmapped": int(ev.kr_date.isna().sum())}


if __name__ == "__main__":
    import json
    print(json.dumps(build(), indent=1, default=str))
