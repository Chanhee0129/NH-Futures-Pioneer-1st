"""Universe Integrity checks (amendment items 4-6).

  python -m futures_alpha_graph.data.integrity

(a) Session-boundary duplicates: raw NH chart-minute pages (artifacts/raw cache) are scanned for rows with the same
    bar start but different business date. They are counted by exchange / product / KST time; nothing is dropped by
    timestamp alone. The research panel is built from the first row per start time (nh_bars v1 behaviour); affected
    bars are listed so experiments can exclude them (OV_INTRADAY / TRACK_C contain no affected product).
(b) Window gap classes per product and KST weekday for the 15:00-18:00 window:
      COMPLETE (36 bars) | PARTIAL_THIN (bars missing, median volume per present bar < 5: no-trade likely) |
      PARTIAL_UNVERIFIED (bars missing in an active market) | FULLDAY_HOLIDAY (no bar and no same-exchange peer bar) |
      FULLDAY_UNVERIFIED (no bar while same-exchange peers printed) — unverifiable classes are NOT treated as normal;
      Track C skips product-days flagged *_UNVERIFIED.
(c) Deferred-month liquidity: per product and month, median 15-18 volume per bar of the contract actually used and
    the share of bars with volume < 10, plus the liquidity-tier cost model used instead of a flat 1 tick:
      C3L ticks per side = 1 if bar volume >= 50, 2 if 10-49, 3 if 1-9 (plus commission)
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import datetime

import numpy as np
import pandas as pd

from futures_alpha_graph.backtest.engine import window_mask
from futures_alpha_graph.data import panel
from futures_alpha_graph.settings import ARTIFACTS, KST, RAW, UTC, now_kst_iso, read_json, write_json

OUT = ARTIFACTS / "integrity"
LIQ_TIERS = [(50, 1.0), (10, 2.0), (1, 3.0)]


def liquidity_ticks(volume: float) -> float:
    if volume is None or not np.isfinite(volume) or volume <= 0:
        return 3.0
    for floor, ticks in LIQ_TIERS:
        if volume >= floor:
            return ticks
    return 3.0


def scan_duplicates() -> dict:
    groups = defaultdict(lambda: defaultdict(set))
    files = list((RAW / "nh" / "overseas" / "chart-minute").glob("*.json"))
    for fp in files:
        try:
            rec = json.loads(fp.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        sym = rec.get("request", {}).get("sym")
        exch = rec.get("request", {}).get("exch_cd")
        for r in (rec.get("response") or {}).get("Occurs1") or []:
            start = str(r.get("occurs1_ref_dt", "")) + str(r.get("occurs1_exch_tm", "")).zfill(6)
            biz = str(r.get("occurs1_glb_biz_dt") or "")
            key = (exch, sym, start)
            groups[key]["biz"].add(biz)
            groups[key]["vals"].add((r.get("occurs1_open_pric"), r.get("occurs1_close_pric"), r.get("occurs1_cum_trd_qty")))
    conflicts = [(k, v) for k, v in groups.items() if len(v["biz"]) > 1]
    by_exch, by_sym, by_hour, window = Counter(), Counter(), Counter(), 0
    for (exch, sym, start), v in conflicts:
        by_exch[exch] += 1
        by_sym[sym] += 1
        hh = int(start[8:10]) if len(start) >= 10 else -1
        by_hour[hh] += 1
        if 15 <= hh < 18:
            window += 1
    return {"pages_scanned": len(files), "bar_keys": len(groups), "session_boundary_duplicates": len(conflicts),
            "by_exchange": dict(by_exch), "by_contract": dict(by_sym.most_common(30)),
            "by_kst_hour": dict(sorted(by_hour.items())), "in_15_18_kst_window": window,
            "handling": "not dropped by timestamp alone; panel keeps the first row per start (v1); affected products are "
                        "outside OV_INTRADAY/TRACK_C; v1/v2 relation-book results for HCUS keep this caveat"}


def gap_classes(codes: list[str], products: dict) -> tuple[pd.DataFrame, dict]:
    frames = {c: panel.cached_continuous(c) for c in codes}
    rows = []
    for c, f in frames.items():
        if f.empty:
            continue
        k = f["start_utc"].dt.tz_convert(KST)
        win = window_mask(pd.DatetimeIndex(f["start_utc"]), ("15:00", "18:00"))
        g = f[win].assign(d=k[win].dt.normalize().dt.tz_localize(None)).groupby("d")
        stat = pd.DataFrame({"bars": g.size(), "med_vol": g["volume"].median()})
        stat["code"] = c
        stat["exch"] = products[c]["nh_exch_cd"]
        rows.append(stat.reset_index())
    allr = pd.concat(rows, ignore_index=True)
    days = pd.bdate_range(allr["d"].min(), allr["d"].max())
    full = pd.MultiIndex.from_product([days, codes], names=["d", "code"])
    allr = allr.set_index(["d", "code"]).reindex(full).reset_index()
    allr["exch"] = allr["code"].map(lambda c: products[c]["nh_exch_cd"])
    peer = allr.groupby(["d", "exch"])["bars"].transform(lambda s: s.fillna(0).max())
    cls = np.where(allr["bars"].fillna(0) >= 36, "COMPLETE",
          np.where(allr["bars"].fillna(0) == 0, np.where(peer > 0, "FULLDAY_UNVERIFIED", "FULLDAY_HOLIDAY"),
          np.where(allr["med_vol"] < 5, "PARTIAL_THIN", "PARTIAL_UNVERIFIED")))
    allr["gap_class"] = cls
    summary = {c: allr[allr["code"] == c]["gap_class"].value_counts().to_dict() for c in codes}
    return allr, summary


def deferred_liquidity(codes: list[str]) -> dict:
    out = {}
    for c in codes:
        f = panel.cached_continuous(c)
        if f.empty:
            continue
        win = window_mask(pd.DatetimeIndex(f["start_utc"]), ("15:00", "18:00"))
        w = f[win].assign(m=f.loc[win, "start_utc"].dt.tz_convert(KST).dt.strftime("%Y-%m"))
        months = {}
        for m, g in w.groupby("m"):
            months[m] = {"contracts": sorted(g["symbol"].unique().tolist()), "median_volume_per_bar": float(g["volume"].median()),
                         "share_bars_volume_lt_10": float((g["volume"] < 10).mean()),
                         "mean_ticks_C3L": float(np.mean([liquidity_ticks(v) for v in g["volume"]]))}
        out[c] = months
    return out


def main():
    U = read_json(ARTIFACTS / "universe" / "universe_v2.json")
    products = {p["code"]: p for p in read_json(ARTIFACTS / "universe" / "products.json") if p["market"] == "overseas"}
    dup = scan_duplicates()
    codes = U["OV_INTRADAY"]
    gaps, gsum = gap_classes(codes, products)
    OUT.mkdir(parents=True, exist_ok=True)
    gaps.to_parquet(OUT / "window_gap_classes.parquet", index=False)
    liq = deferred_liquidity(sorted(set(codes) | set(read_json(ARTIFACTS / "graph" / "context.json", {}).get("rep_codes", []))))
    write_json(OUT / "integrity_report.json", {"generated_at": now_kst_iso(), "doc": __doc__.strip(),
                                               "session_boundary_duplicates": dup, "window_gap_summary": gsum,
                                               "deferred_liquidity": liq, "liquidity_tiers": LIQ_TIERS})
    print("dups", {k: dup[k] for k in ("pages_scanned", "session_boundary_duplicates", "in_15_18_kst_window", "by_exchange")})
    print("gap classes", pd.Series(gaps["gap_class"]).value_counts().to_dict())
    for c in ("CL", "ZN", "MES", "6E"):
        if c in liq:
            print(c, {m: (v["median_volume_per_bar"], round(v["share_bars_volume_lt_10"], 2), round(v["mean_ticks_C3L"], 2)) for m, v in liq[c].items()})


if __name__ == "__main__":
    main()
