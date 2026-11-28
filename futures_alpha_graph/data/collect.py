"""Phase 1.2 — collect NH daily and 5-minute bars (read-only).

Step 1 (daily):   chart-daily for the volume-front contract of every overseas futures product and for the
                  domestic index / rates / FX products (domestic uses NH's connected series, cidx_yn=1).
Step 2 (minute):  5-minute bars for research candidates (liquidity screen on the daily data plus products the
                  economic graph needs), for the front and the next listed outright contract, back to --since.

Run:  python -m futures_alpha_graph.data.collect --since 2026-07-01
"""
from __future__ import annotations

import argparse
import time
from datetime import datetime

import pandas as pd

from futures_alpha_graph.connectors.nh_readonly import NHReadOnly, NHError
from futures_alpha_graph.data import nh_bars
from futures_alpha_graph.settings import ARTIFACTS, UTC, now_kst_iso, read_json, write_json

UNIVERSE = ARTIFACTS / "universe"
DATA = ARTIFACTS / "data"

# Products the economic-graph seed relations refer to; collected even if the volume screen would drop them.
GRAPH_REQUIRED = {"CL", "MCL", "QM", "RB", "HO", "NG", "GC", "MGC", "SI", "MSI", "HG", "MHG", "PL", "PA", "ES",
                  "MES", "NQ", "MNQ", "RTY", "M2K", "YM", "MYM", "ZN", "ZF", "ZB", "ZT", "TN", "UB", "6E", "6J",
                  "6B", "6A", "6C", "6S", "M6E", "ZC", "ZS", "ZW", "ZL", "ZM", "LE", "HE", "GF", "NKD", "VX",
                  "FGBL", "FESX", "FDXM", "HSI", "DX"}
MIN_AVG_DAILY_VOLUME = 2000      # contracts/day over the last 20 sessions with volume


def _listed_outrights(contracts, product_id):
    rows = [c for c in contracts if c["product_id"] == product_id and c["kind"] == "FUTURE"]
    return sorted(rows, key=lambda c: c.get("expiry_date") or c.get("expiry_yyyymm") or "")


def step_daily(products, contracts, log):
    ov, dom = NHReadOnly("overseas"), NHReadOnly("domestic")
    stats = {}
    for p in products:
        if p["market"] == "overseas":
            if p["exchange"] == "LME" or not p["front_contract"]:
                continue
            sym, client, kw = p["front_contract"], ov, {"market": "overseas"}
        else:
            if p["asset_class"] == "SINGLE_STOCK" or not p["front_contract"]:
                continue
            sym, client, kw = p["front_contract"], dom, {"market": "domestic", "continuous": True}
        try:
            df = nh_bars.fetch_daily(client, sym, p["nh_exch_cd"], **kw)
        except NHError as e:
            stats[p["product_id"]] = {"symbol": sym, "error": str(e)[:160]}
            continue
        if df.empty:
            stats[p["product_id"]] = {"symbol": sym, "rows": 0}
            continue
        nh_bars.save_bars(df, "daily", sym)
        traded = df[df["volume"].fillna(0) > 0]
        last20 = traded.tail(20)
        stats[p["product_id"]] = {
            "symbol": sym, "rows": int(len(df)), "first_date": str(df["date"].min().date()),
            "last_date": str(df["date"].max().date()),
            "first_traded_date": str(traded["date"].min().date()) if len(traded) else None,
            "traded_days": int(len(traded)), "avg_volume_20d": float(last20["volume"].mean()) if len(last20) else 0.0,
            "continuous_series": bool(kw.get("continuous")),
        }
    log["daily_calls"] = {"overseas": ov.call_summary(), "domestic": dom.call_summary()}
    write_json(DATA / "daily_stats.json", stats)
    return stats


def choose_minute_targets(products, contracts, daily_stats):
    targets = []
    for p in products:
        if p["market"] != "overseas" or p["exchange"] == "LME" or p["asset_class"] == "SINGLE_STOCK":
            continue
        st = daily_stats.get(p["product_id"], {})
        liquid = st.get("avg_volume_20d", 0) >= MIN_AVG_DAILY_VOLUME
        if not (liquid or p["code"] in GRAPH_REQUIRED):
            continue
        outs = _listed_outrights(contracts, p["product_id"])
        front = p["front_contract"]
        syms = [front] if front else []
        # next outright after the front by expiry (needed for roll stitching and calendar-spread factors)
        later = [c["symbol"] for c in outs if (c.get("expiry_yyyymm") or "") > next(
            (c2.get("expiry_yyyymm") or "" for c2 in outs if c2["symbol"] == front), "")]
        if later:
            syms.append(later[0])
        # the contract before the front if it is still listed (e.g. a December contract after volume roll)
        earlier = [c["symbol"] for c in outs if (c.get("expiry_yyyymm") or "") < next(
            (c2.get("expiry_yyyymm") or "" for c2 in outs if c2["symbol"] == front), "")]
        if earlier:
            syms.insert(0, earlier[-1])
        targets.append({"product_id": p["product_id"], "code": p["code"], "exch": p["nh_exch_cd"],
                        "symbols": syms, "liquid": liquid, "graph_required": p["code"] in GRAPH_REQUIRED,
                        "avg_volume_20d": st.get("avg_volume_20d", 0)})
    return targets


def step_minutes(targets, since: datetime, log, dcnt=5):
    ov = NHReadOnly("overseas")
    meta = {}
    for t in targets:
        for sym in t["symbols"]:
            existing = nh_bars.load_bars(f"min{dcnt}", sym)
            try:
                df, m = nh_bars.fetch_minutes(ov, sym, t["exch"], dcnt=dcnt, since=since, max_pages=160)
            except NHError as e:
                meta[sym] = {"product_id": t["product_id"], "error": str(e)[:160]}
                continue
            if existing is not None and not existing.empty:
                df = (pd.concat([existing, df]).drop_duplicates("start_utc", keep="last")
                      .sort_values("start_utc").reset_index(drop=True))
            if not df.empty:
                nh_bars.save_bars(df, f"min{dcnt}", sym)
            m.update({"product_id": t["product_id"], "rows": int(len(df)),
                      "first": str(df["start_utc"].min()) if len(df) else None,
                      "last": str(df["start_utc"].max()) if len(df) else None})
            meta[sym] = m
            print(f"{sym:10s} rows={m['rows']:6d} pages={m['pages']:3d} {m['stop_reason']} {m.get('first')}",
                  flush=True)
    log["minute_calls"] = ov.call_summary()
    write_json(DATA / f"min{dcnt}_fetch_meta.json", meta)
    return meta


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="2026-07-01")
    ap.add_argument("--skip-daily", action="store_true")
    ap.add_argument("--dcnt", type=int, default=5)
    ap.add_argument("--only", nargs="*", help="limit minute collection to these product codes")
    a = ap.parse_args(argv)
    products = read_json(UNIVERSE / "products.json")
    contracts = read_json(UNIVERSE / "contracts.json")
    log = {"started": now_kst_iso(), "since": a.since}
    t0 = time.time()
    stats = read_json(DATA / "daily_stats.json", {}) if a.skip_daily else step_daily(products, contracts, log)
    targets = choose_minute_targets(products, contracts, stats)
    if a.only:
        targets = [t for t in targets if t["code"] in set(a.only)]
    write_json(DATA / "minute_targets.json", targets)
    print(f"{len(targets)} minute targets, {sum(len(t['symbols']) for t in targets)} contracts", flush=True)
    since = datetime.fromisoformat(a.since).replace(tzinfo=UTC)
    step_minutes(targets, since, log, dcnt=a.dcnt)
    log["finished"] = now_kst_iso()
    log["seconds"] = round(time.time() - t0, 1)
    write_json(DATA / "collect_log.json", log)
    print(log)


if __name__ == "__main__":
    main()
