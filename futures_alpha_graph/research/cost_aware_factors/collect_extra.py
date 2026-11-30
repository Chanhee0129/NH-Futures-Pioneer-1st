"""Cost-aware factors — extra free official data (read only, no credentials sent anywhere).

  python -m futures_alpha_graph.research.cost_aware_factors.collect_extra fred|bok|probe_stock

Sources
  FRED (St. Louis Fed) public CSV endpoint fredgraph.csv (no key). Raw CSVs are git-ignored.
  Bank of Korea base-rate history page (bok.or.kr, public HTML table).
  data.go.kr stock price API (GetStockSecuritiesInfoService) is probed only: the project key is not registered for it
  (HTTP 403 SERVICE_KEY_IS_NOT_REGISTERED_ERROR on 2026-11-30), so single-stock underlying volume / value / market cap
  are DATA LIMITED until the user applies for that API on data.go.kr.
"""
from __future__ import annotations

import json
import re
import sys
import time

import pandas as pd
import requests

from futures_alpha_graph.settings import ARTIFACTS, now_kst_iso

OUT = ARTIFACTS / "cost_aware_factors" / "raw"
UA = {"User-Agent": "curl/8.0"}

# id -> (description, release timing used for point-in-time availability)
FRED = {
    "DGS3MO": ("US Treasury 3M constant maturity yield, %", "H.15 daily; obs t usable for KR date >= t+2 calendar days"),
    "DGS2": ("US Treasury 2Y constant maturity yield, %", "H.15 daily; t+2"),
    "DGS10": ("US Treasury 10Y constant maturity yield, %", "H.15 daily; t+2"),
    "DFF": ("Effective federal funds rate, %", "published next business day; t+2"),
    "SOFR": ("Secured overnight financing rate, %", "published next business day 08:00 ET; t+2"),
    "VIXCLS": ("CBOE VIX close", "same day after US close; t+2"),
    "DTWEXBGS": ("Nominal broad US dollar index (H.10)", "H.10 weekly release on Mondays; obs t usable t+10 calendar days"),
    "DEXKOUS": ("KRW per USD noon NY buying rate (H.10)", "H.10 weekly; t+10"),
    "DEXJPUS": ("JPY per USD (H.10)", "H.10 weekly; t+10"),
    "DEXUSEU": ("USD per EUR (H.10)", "H.10 weekly; t+10"),
}
LAG_DAYS = {k: (10 if "H.10" in v[1] else 2) for k, v in FRED.items()}


def fred():
    d = OUT / "fred"
    d.mkdir(parents=True, exist_ok=True)
    log = {}
    for sid in FRED:
        url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}"
        for attempt in range(3):
            try:
                r = requests.get(url, headers=UA, timeout=60)
                if r.status_code == 200 and r.text.startswith("observation_date"):
                    (d / f"{sid}.csv").write_text(r.text, encoding="utf-8")
                    df = pd.read_csv(d / f"{sid}.csv")
                    log[sid] = {"rows": len(df), "first": df.iloc[0, 0], "last": df.iloc[-1, 0], "fetched_at": now_kst_iso()}
                    break
                log[sid] = {"http": r.status_code}
            except requests.RequestException as e:
                log[sid] = {"error": type(e).__name__}
            time.sleep(2)
        print(sid, log[sid])
    (d / "_log.json").write_text(json.dumps(log, indent=1), encoding="utf-8")


def bok():
    d = OUT / "bok"
    d.mkdir(parents=True, exist_ok=True)
    url = "https://www.bok.or.kr/portal/singl/baseRate/list.do?dataSeCd=01&menuNo=200643"
    html = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=60).text
    cells = re.findall(r"<td[^>]*>\s*([^<]{1,20}?)\s*</td>", html)
    rows = []
    for i in range(0, len(cells) - 2, 3):
        y, md, rate = cells[i], cells[i + 1], cells[i + 2]
        m = re.match(r"(\d{2})월\s*(\d{2})일", md)
        if y.isdigit() and m:
            rows.append({"date": f"{y}-{m.group(1)}-{m.group(2)}", "base_rate_pct": float(rate)})
    df = pd.DataFrame(rows).sort_values("date").drop_duplicates("date")
    df.to_csv(d / "bok_base_rate.csv", index=False)
    print(len(df), df.tail(8).to_string())


def probe_stock():
    from futures_alpha_graph.track1 import datagokr
    datagokr.BASES["stock"] = "https://apis.data.go.kr/1160100/service/GetStockSecuritiesInfoService"
    r = datagokr.Client().get("stock", "getStockPriceInfo", {"basDt": "20240102", "numOfRows": 5, "pageNo": 1}, cache=False)
    body = json.dumps(r["body"], ensure_ascii=False)[:300]
    rec = {"probed_at": now_kst_iso(), "http": r["http"], "registered": "NOT_REGISTERED" not in body, "body_head": body}
    (OUT / "stock_api_probe.json").parent.mkdir(parents=True, exist_ok=True)
    (OUT / "stock_api_probe.json").write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    print(rec)


if __name__ == "__main__":
    {"fred": fred, "bok": bok, "probe_stock": probe_stock}[sys.argv[1]]()
