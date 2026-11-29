"""Track 1 Phase 3 — real sample downloads from free / already-authorised external sources (no payment, no NH keys).

  python -m futures_alpha_graph.track1.external_samples

Sources tried:
  * FRED fredgraph CSV (no key): daily spot / reference series that map to NH futures.
  * Massive Futures Basic (the user's existing $0 key, file named by FAG_MASSIVE_KEY_FILE): expired CME contracts,
    contract master with expiry dates, session aggregates. Personal-use licence -> stored only in the git-ignored raw area.
  * Nasdaq Data Link legacy continuous futures (CHRIS) without a key, to document whether it is still served.
Raw responses: artifacts/track1_dataset/raw/external/ (git-ignored). Summary: artifacts/track1_dataset/quality/external_samples.json
"""
from __future__ import annotations

import io
import json
import time
from pathlib import Path

import pandas as pd
import requests
import urllib3.util.connection as _uc

_uc.HAS_IPV6 = False          # IPv6 routes to FRED hang from this network; IPv4 works (measured 2026-11-29)

from futures_alpha_graph.settings import ARTIFACTS, credential_file, now_kst_iso

RAW = ARTIFACTS / "track1_dataset" / "raw" / "external"
OUT = ARTIFACTS / "track1_dataset" / "quality" / "external_samples.json"
UA = {}   # requests default client UA; FRED stalls unknown custom agents (measured)

# FRED series id -> (NH product it would serve, meaning)
FRED = {
    "DCOILWTICO": ("CL", "WTI Cushing spot (EIA), USD/bbl"),
    "DCOILBRENTEU": ("BZ/BRN", "Brent spot (EIA), USD/bbl"),
    "DHHNGSP": ("NG", "Henry Hub natural gas spot (EIA), USD/MMBtu"),
    "DEXUSEU": ("6E / KR EUR", "USD per EUR, noon NY (H.10)"),
    "DEXJPUS": ("6J / KR JPY", "JPY per USD (H.10)"),
    "DEXKOUS": ("KR USD", "KRW per USD (H.10)"),
    "DEXUSAL": ("6A", "USD per AUD (H.10)"),
    "DEXCAUS": ("6C", "CAD per USD (H.10)"),
    "DGS10": ("ZN (no single deliverable spot)", "10y Treasury constant-maturity yield, %"),
    "SP500": ("ES/MES", "S&P 500 index level (S&P licence, ~10y window on FRED)"),
    "NASDAQ100": ("NQ/MNQ", "NASDAQ-100 index level"),
    "GOLDAMGBD228NLBM": ("GC/MGC", "LBMA gold AM fix (expected removed from FRED)"),
    "PCOPPUSDM": ("HG", "copper, monthly IMF (not daily)"),
    "PMAIZMTUSDM": ("ZC", "maize, monthly IMF (not daily)"),
}
MASSIVE = "https://api.massive.com"
MASSIVE_PRODUCTS = {"CL": "2025-03-14", "GC": "2025-03-14", "ES": "2025-03-14", "ZN": "2025-03-14", "6E": "2025-03-14"}


def fred(series: str) -> dict:
    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}"
    try:
        r = requests.get(url, timeout=60, headers=UA)
    except requests.RequestException as e:
        return {"series": series, "status": "ERROR", "error": type(e).__name__}
    if r.status_code != 200 or not r.text.lower().startswith(("observation_date", "date")):
        return {"series": series, "status": f"HTTP_{r.status_code}", "error": r.text[:120]}
    (RAW / "fred").mkdir(parents=True, exist_ok=True)
    (RAW / "fred" / f"{series}.csv").write_text(r.text, encoding="utf-8")
    df = pd.read_csv(io.StringIO(r.text))
    df.columns = ["date", "value"]
    v = pd.to_numeric(df["value"], errors="coerce")
    ok = df[v.notna()]
    return {"series": series, "status": "OK", "rows": int(len(df)), "valid_rows": int(v.notna().sum()),
            "first": str(ok["date"].min()), "last": str(ok["date"].max()),
            "frequency_guess": "daily" if len(ok) > 2000 and (pd.to_datetime(ok["date"]).diff().dt.days.median() <= 3) else "lower",
            "licence": "FRED terms; third-party series keep the original owner's copyright (e.g. S&P, LBMA)"}


def massive_key() -> str | None:
    p = credential_file("FAG_MASSIVE_KEY_FILE")
    if p and Path(p).exists():
        v = Path(p).read_text(encoding="utf-8-sig").strip()
        return v or None
    return None


class Massive:
    def __init__(self, key: str):
        self.key, self.s, self.recent, self.calls = key, requests.Session(), [], 0

    def get(self, path: str, params: dict) -> tuple[int, dict]:
        while len(self.recent) >= 5 and time.time() - self.recent[-5] < 61:      # Basic plan: 5 requests / minute
            time.sleep(61 - (time.time() - self.recent[-5]) + 0.5)
        self.recent.append(time.time())
        self.calls += 1
        r = self.s.get(MASSIVE + path, params=params, headers={"Authorization": f"Bearer {self.key}"}, timeout=60)
        try:
            body = r.json()
        except ValueError:
            body = {"text": r.text[:200]}
        return r.status_code, body


def massive_samples() -> dict:
    key = massive_key()
    if not key:
        return {"status": "BLOCKED_NO_KEY"}
    m = Massive(key)
    out = {"status": "OK", "products": {}}
    (RAW / "massive").mkdir(parents=True, exist_ok=True)
    for prod, day in MASSIVE_PRODUCTS.items():
        st, body = m.get("/futures/v1/contracts", {"product_code": prod, "date": day, "type": "single", "limit": 200})
        (RAW / "massive" / f"contracts_{prod}_{day}.json").write_text(json.dumps(body)[:2_000_000], encoding="utf-8")
        res = body.get("results") or []
        outr = [c for c in res if c.get("type") in (None, "single") and "-" not in c.get("ticker", "") and ":" not in c.get("ticker", "")]
        outr.sort(key=lambda c: c.get("last_trade_date") or "")
        rec = {"contracts_status": st, "n_contracts_on_date": len(outr), "contract_fields": sorted(outr[0].keys()) if outr else [],
               "sample_contracts": [{k: c.get(k) for k in ("ticker", "first_trade_date", "last_trade_date", "settlement_date")} for c in outr[:4]]}
        if st != 200:
            rec["error"] = str(body)[:200]
        if outr:
            tick = outr[0]["ticker"]                           # nearest expiry on `day` -> expired today
            st2, b2 = m.get(f"/futures/v1/aggs/{tick}", {"resolution": "1session", "window_start.gte": "2024-12-01",
                                                          "window_start.lt": "2025-12-31", "limit": 50000})
            (RAW / "massive" / f"aggs_{tick}.json").write_text(json.dumps(b2)[:5_000_000], encoding="utf-8")
            ag = b2.get("results") or []
            rec |= {"agg_ticker": tick, "agg_status": st2, "agg_rows": len(ag), "agg_fields": sorted(ag[0].keys()) if ag else [],
                    "agg_first": ag[0].get("session_end_date") if ag else None, "agg_last": ag[-1].get("session_end_date") if ag else None,
                    "agg_error": None if st2 == 200 else str(b2)[:200]}
        out["products"][prod] = rec
        print("massive", prod, rec.get("contracts_status"), rec.get("n_contracts_on_date"), rec.get("agg_ticker"), rec.get("agg_rows"))
    # history depth probe: an old contract (outside a 2-year Basic window if that limit applies)
    st, body = m.get("/futures/v1/contracts", {"product_code": "CL", "date": "2019-06-03", "type": "single", "limit": 50})
    out["old_contracts_2019"] = {"status": st, "n": len(body.get("results") or []), "error": None if st == 200 else str(body)[:200]}
    if body.get("results"):
        t = sorted(body["results"], key=lambda c: c.get("last_trade_date") or "")[0]["ticker"]
        st2, b2 = m.get(f"/futures/v1/aggs/{t}", {"resolution": "1session", "window_start.gte": "2019-01-01",
                                                  "window_start.lt": "2019-12-31", "limit": 50000})
        out["old_contracts_2019"] |= {"agg_ticker": t, "agg_status": st2, "agg_rows": len(b2.get("results") or []),
                                      "agg_error": None if st2 == 200 else str(b2)[:200]}
    out["calls"] = m.calls
    out["licence"] = "Massive Futures Basic ($0): personal use; historical depth per plan; no redistribution"
    return out


def nasdaq_chris() -> dict:
    url = "https://data.nasdaq.com/api/v3/datasets/CHRIS/CME_CL1.json?rows=5"
    try:
        r = requests.get(url, timeout=60, headers=UA)
        return {"status": f"HTTP_{r.status_code}", "body": r.text[:200]}
    except requests.RequestException as e:
        return {"status": "ERROR", "error": type(e).__name__}


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", choices=["fred", "massive"])
    a = ap.parse_args(argv)
    RAW.mkdir(parents=True, exist_ok=True)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    prev = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    fr = prev.get("fred", {})
    if a.only in (None, "fred"):
        for s, (prod, meaning) in FRED.items():
            fr[s] = {"nh_product": prod, "meaning": meaning, **fred(s)}
            print("fred", s, fr[s]["status"], fr[s].get("first"), fr[s].get("last"), fr[s].get("valid_rows"))
    ms = massive_samples() if a.only in (None, "massive") else prev.get("massive", {})
    out = {"generated_at": now_kst_iso(), "fred": fr, "nasdaq_chris": nasdaq_chris(), "massive": ms,
           "payments": 0, "nh_credentials_sent": False}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("nasdaq", out["nasdaq_chris"]["status"], "massive", out["massive"].get("status"), out["massive"].get("old_contracts_2019"))


if __name__ == "__main__":
    main()
