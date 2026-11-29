"""Track 1 Phase 2 — Databento GLBX.MDP3 cost estimate without an account (no key, no download, no payment).

  python -m futures_alpha_graph.track1.databento_quote

Source of every number: Databento's public price-estimate request used by https://databento.com/pricing
(POST https://api.databento.com/v0/batch/quote_job, the same estimate the website shows to anonymous visitors), plus
the public unit-price list (https://databento.com/api/v0/dataset/schema/GLBX.MDP3?slim=true&unit_price=true) and the
plan list (https://databento.com/api/v0/dataset/service_offerings/cme), all read on 2026-11-29.
The authoritative figure is Historical.metadata.get_cost() with the user's own API key; the website estimate is the
same request without the key. Responses are cached in artifacts/track1_dataset/raw/external/databento/ (git-ignored).
"""
from __future__ import annotations

import hashlib
import json
import time

import pandas as pd
import requests
import urllib3.util.connection as _uc

from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, write_json

_uc.HAS_IPV6 = False
RAW = ARTIFACTS / "track1_dataset" / "raw" / "external" / "databento"
REP = PKG / "reports" / "track1_dataset_audit"
URL = "https://api.databento.com/v0/batch/quote_job"
PERIODS = {"2021-2026": ("2021-01-01T00:00:00", "2026-11-29T00:00:00"),
           "2011-2026": ("2011-01-01T00:00:00", "2026-11-29T00:00:00")}
SCHEMAS = ("ohlcv-1d", "statistics", "definition")
# Read from the public endpoints on 2026-11-29 (USD per GB of uncompressed DBN; plans per month)
UNIT_PRICE_USD_PER_GB = {"ohlcv-1d": 190.0, "statistics": 1.0, "definition": 1.7, "trades": 28.0, "mbp-10": 0.5}
PLANS = {"Standard": {"usd_per_month": 199, "commitment_months": 1, "self_service": True,
                      "history": "16+ years of L0 (OHLCV-1s/1m/1h/1d, definitions, statistics, status) from 2010-06-06; 1 year L1; 1 month L2/L3"},
         "Plus": {"usd_per_month": 1750, "commitment_months": 12, "self_service": False},
         "Unlimited": {"usd_per_month": 4500, "commitment_months": 12, "self_service": False}}
FREE_CREDIT = {"usd": 125, "terms": "new users; historical data or the first month of a subscription plan; expires after 6 months; one set per team"}
GLBX_HISTORY_FROM = "2010-06-06"

# NH overseas code -> CME Globex root (Databento parent symbol ROOT.FUT). Differences from the NH code are noted.
NH_TO_GLOBEX = {
    "KW": "KE",      # KC HRW wheat trades on Globex as KE
    "DA": "DC",      # Class III milk trades on Globex as DC
    "FF": "ZQ",      # 30-day fed funds trades on Globex as ZQ
    "MSI": "SIL",    # Micro silver (1,000 oz) trades on Globex as SIL
}
NH_CME = ["KW", "ZC", "ZL", "ZM", "ZO", "ZR", "ZS", "ZW", "CL", "HO", "MCL", "NG", "QG", "QM", "RB", "EMD", "ES", "M2K",
          "MES", "MNQ", "MYM", "NIY", "NKD", "NQ", "RTY", "YM", "6A", "6B", "6C", "6E", "6J", "6L", "6M", "6N", "6S", "6Z",
          "E7", "J7", "M6A", "M6B", "M6E", "MCD", "MSF", "RP", "RY", "HG", "MHG", "GC", "MGC", "MSI", "PA", "PL", "SI",
          "DA", "GF", "HE", "LE", "FF", "SR1", "SR3", "TN", "UB", "Z3N", "ZB", "ZF", "ZN", "ZT"]
NH_CME_NOT_SERVED = ["N2K", "NDOW", "NES", "NNQ", "NOK", "SEK", "DHB", "DHY", "HYB", "IQB"]   # NH connected = ERROR
COMMODITY_CLASSES = {"ENERGY", "PRECIOUS_METALS", "INDUSTRIAL_METALS", "AGRICULTURE", "LIVESTOCK"}
# CME Group commodity roots outside the NH list, for a paper-like (commodity-centred) universe. Each is kept only if
# the quote returns data; none of them can be traded through NH.
EXTRA_COMMODITY = {"BZ": "Brent crude last-day financial (NYMEX)", "ALI": "Aluminum (COMEX)",
                   "HRC": "US Midwest hot-rolled coil steel (COMEX)", "LBR": "Lumber (CME)", "CSC": "Cheese (CME)",
                   "UX": "Uranium (COMEX, illiquid)"}
# Checked and left out: HH (same Henry Hub exposure as NG), XC/XK/XW (mini corn/soy/wheat duplicate ZC/ZS/ZW),
# QO (e-mini Brent duplicates BZ), TFM / TWN / KOS (no data under these roots in GLBX.MDP3).


def _key(p: dict) -> str:
    return hashlib.sha1(json.dumps(p, sort_keys=True).encode()).hexdigest()[:16]


def quote(params: dict, sleep: float = 0.4) -> dict:
    p = {"dataset": "GLBX.MDP3", "encoding": "dbn", **params}
    f = RAW / f"q_{_key(p)}.json"
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))["response"]
    for i in range(4):
        r = requests.post(URL, params=p, timeout=90)
        if r.status_code == 429:
            time.sleep(10 * (i + 1))
            continue
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {"raw": r.text[:200]}
        body["status"] = r.status_code
        RAW.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"request": p, "response": body, "at": now_kst_iso()}), encoding="utf-8")
        time.sleep(sleep)
        return body
    return {"status": 429}


def import_browser_results(path) -> int:
    """Store results collected in the browser pane (same endpoint, same parameters) in the cache."""
    n = 0
    for r in json.loads(open(path, encoding="utf-8").read()):
        p = {"dataset": "GLBX.MDP3", "encoding": "dbn", "symbols": r["symbols"], "schema": r["schema"],
             "stype_in": r["stype_in"], "start": r["start"], "end": r["end"]}
        f = RAW / f"q_{_key(p)}.json"
        if not f.exists():
            RAW.mkdir(parents=True, exist_ok=True)
            body = {k: r.get(k) for k in ("estimated_size", "estimated_cost_usd", "net_estimated_cost_usd",
                                          "standard_plan_cost_usd", "estimated_file_count", "warnings", "errors")}
            body["status"] = r.get("status")
            f.write_text(json.dumps({"request": p, "response": body, "at": "2026-11-29 (browser pane)"}), encoding="utf-8")
            n += 1
    return n


def universes() -> dict[str, list[str]]:
    cat = pd.read_parquet(ARTIFACTS / "track1_dataset" / "contract_master" / "nh_product_catalog.parquet")
    cat = cat[cat.market == "overseas"].set_index("code")
    roots = {c: NH_TO_GLOBEX.get(c, c) for c in NH_CME}
    com = [c for c in NH_CME if cat.loc[c, "asset_class"] in COMMODITY_CLASSES]

    def dedup(codes):        # one contract per exposure family: the standard size (largest notional)
        keep = {}
        for c in codes:
            fam = cat.loc[c, "underlying_id"]
            if fam not in keep or cat.loc[c, "size_class"] == "STANDARD":
                keep[fam] = c
        return sorted(keep.values())
    return {"NH_CME_ALL": [roots[c] for c in NH_CME], "NH_CME_ALL_FAMILY": [roots[c] for c in dedup(NH_CME)],
            "NH_CME_COMMODITY": [roots[c] for c in com], "NH_CME_COMMODITY_FAMILY": [roots[c] for c in dedup(com)],
            "PAPER_LIKE_COMMODITY": [roots[c] for c in dedup(com)] + list(EXTRA_COMMODITY)}


def main():
    U = universes()
    roots = sorted(set().union(*U.values()))
    rows = []
    for r in roots:
        for pk, (s, e) in PERIODS.items():
            for sc in SCHEMAS:
                q = quote({"symbols": f"{r}.FUT", "schema": sc, "stype_in": "parent", "start": s, "end": e})
                rows.append({"root": r, "period": pk, "schema": sc, "symbology": "parent (all outrights + exchange spreads)",
                             "bytes": q.get("estimated_size"), "usd": q.get("estimated_cost_usd"),
                             "standard_plan_usd": q.get("standard_plan_cost_usd"), "status": q.get("status")})
        print(r, flush=True)
    per_root = pd.DataFrame(rows)
    served = set(per_root.loc[(per_root.schema == "ohlcv-1d") & (per_root.bytes.fillna(0) > 0), "root"])
    U = {k: [r for r in v if r in served] for k, v in U.items()}
    cont = []
    for uk, rs in U.items():
        for rule in ("v", "n", "c"):
            syms = ",".join(f"{r}.{rule}.{i}" for r in rs for i in (0, 1))
            for pk, (s, e) in PERIODS.items():
                for sc in SCHEMAS:
                    q = quote({"symbols": syms, "schema": sc, "stype_in": "continuous", "start": s, "end": e})
                    cont.append({"universe": uk, "rule": rule, "ranks": "0,1", "period": pk, "schema": sc,
                                 "n_roots": len(rs), "bytes": q.get("estimated_size"), "usd": q.get("estimated_cost_usd"),
                                 "standard_plan_usd": q.get("standard_plan_cost_usd"), "status": q.get("status")})
    cont = pd.DataFrame(cont)
    agg = []
    for uk, rs in U.items():
        for pk in PERIODS:
            g = per_root[(per_root.root.isin(rs)) & (per_root.period == pk)]
            by = g.groupby("schema")[["bytes", "usd"]].sum()
            c = cont[(cont.universe == uk) & (cont.period == pk)]
            rec = {"universe": uk, "n_roots": len(rs), "period": pk,
                   **{f"all_contracts_{sc}_usd": float(by.loc[sc, "usd"]) if sc in by.index else None for sc in SCHEMAS},
                   **{f"all_contracts_{sc}_mb": float(by.loc[sc, "bytes"]) / 1e6 if sc in by.index else None for sc in SCHEMAS}}
            rec["all_contracts_total_usd"] = sum(v for k, v in rec.items() if k.startswith("all_contracts_") and k.endswith("_usd") and v)
            for rule in ("v", "n", "c"):
                cc = c[c.rule == rule].set_index("schema")
                for sc in SCHEMAS:
                    rec[f"cont_{rule}01_{sc}_usd"] = float(cc.loc[sc, "usd"]) if sc in cc.index and cc.loc[sc, "usd"] is not None else None
                rec[f"cont_{rule}01_total_usd"] = sum(rec[f"cont_{rule}01_{sc}_usd"] or 0 for sc in SCHEMAS)
            agg.append(rec)
    agg = pd.DataFrame(agg)
    REP.mkdir(parents=True, exist_ok=True)
    per_root.to_csv(REP / "DATABENTO_COST_BY_ROOT.csv", index=False, encoding="utf-8")
    cont.to_csv(REP / "DATABENTO_COST_CONTINUOUS.csv", index=False, encoding="utf-8")
    agg.to_csv(REP / "DATABENTO_COST_ESTIMATE.csv", index=False, encoding="utf-8")
    write_json(ARTIFACTS / "track1_dataset" / "quality" / "databento_quote.json", {
        "generated_at": now_kst_iso(), "source": "public website estimate (POST " + URL + "), no API key",
        "unit_price_usd_per_gb": UNIT_PRICE_USD_PER_GB, "plans": PLANS, "free_credit": FREE_CREDIT,
        "glbx_history_from": GLBX_HISTORY_FROM, "universes": U, "not_served_roots": sorted(set(roots) - served),
        "nh_mapping_differences": NH_TO_GLOBEX, "nh_cme_not_served_by_nh": NH_CME_NOT_SERVED,
        "aggregate": agg.to_dict(orient="records"),
        "standard_plan_cost_all_requests_usd": float(pd.concat([per_root.standard_plan_usd, cont.standard_plan_usd]).fillna(0).sum()),
        "caveats": ["website estimate equals metadata.get_cost without a key; confirm with get_cost after the user creates a key",
                    "parent symbology includes exchange calendar spreads (more bytes than outrights only)",
                    "statistics includes intraday statistics messages; the daily settlement / open interest subset is smaller after filtering but billing is on what is requested",
                    "costs exclude taxes; usage-based historical has no subscription fee"]})
    print(agg[["universe", "period", "n_roots", "all_contracts_total_usd", "cont_v01_total_usd", "cont_n01_total_usd", "cont_c01_total_usd"]].to_string())


if __name__ == "__main__":
    main()
