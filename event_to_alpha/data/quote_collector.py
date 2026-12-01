"""Read-only NH domestic quote collector (no order path). One JSONL row per product per poll.

Fields: local_received_at (KST, ms), exchange_time (null: NH domestic REST price/price-all-futures expose none),
symbol (front = max open interest), expiry_month, bid, ask, bid_qty, ask_qty, last, cum_volume, spread_ticks,
fresh (volume or quote changed since the previous poll of that product), age_s_since_last_change.

python -m event_to_alpha.data.quote_collector --minutes 15 --every 10
Writes data_local/quotes/<YYYYMMDD>.jsonl. Not scheduled by this project; run it explicitly.
"""
from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timedelta, timezone

from event_to_alpha import config as C

KST = timezone(timedelta(hours=9))
PRD = {"MINI_KOSPI200": "05", "KTB3": "65", "KTB10": "67", "USDKRW": "75"}


def snapshot_row(asset: str, r: dict, prev: dict | None, now: datetime) -> dict:
    tick = C.UNIVERSE[asset]["tick"]
    bid, ask = float(r.get("occurs1_bid_pric") or 0), float(r.get("occurs1_ask_pric") or 0)
    vol = float(r.get("occurs1_trd_qty") or 0)
    key = (bid, ask, vol, float(r.get("occurs1_bid_qty") or 0), float(r.get("occurs1_ask_qty") or 0))
    changed = prev is None or prev["key"] != key
    last_change = now if changed else prev["last_change"]
    return {"local_received_at": now.isoformat(timespec="milliseconds"), "exchange_time": None, "asset": asset,
            "symbol": str(r.get("occurs1_sym_exch", "")).strip(), "expiry_month": r.get("occurs1_exp_mon"), "bid": bid, "ask": ask,
            "bid_qty": key[3], "ask_qty": key[4], "last": float(r.get("occurs1_last_pric") or 0), "cum_volume": vol,
            "spread_ticks": round((ask - bid) / tick, 2) if bid > 0 and ask > 0 else None, "fresh": changed and prev is not None,
            "age_s_since_last_change": round((now - last_change).total_seconds(), 1), "_key": key, "_last_change": last_change}


def run(minutes: float, every: float) -> str:
    from event_to_alpha.nh.readiness import _env
    _env()
    from futures_alpha_graph.connectors.nh_readonly import NHReadOnly
    c = NHReadOnly("domestic", cache=False, min_interval=0.3)
    c.authenticate()
    out = C.DATA / "quotes" / f"{datetime.now(KST):%Y%m%d}.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    prev: dict = {}
    t_end = time.monotonic() + minutes * 60
    with out.open("a", encoding="utf-8") as f:
        while time.monotonic() < t_end:
            for a, prd in PRD.items():
                try:
                    rows = [x for x in c.rows(c.call("price-all-futures", {"prd": prd}, use_cache=False))
                            if x.get("occurs1_exp_mon") and "SP" not in (x.get("occurs1_sym_nm") or "")]
                    r = max(rows, key=lambda x: float(x.get("occurs1_opint") or 0))
                    now = datetime.now(KST)
                    row = snapshot_row(a, r, prev.get(a), now)
                    prev[a] = {"key": row.pop("_key"), "last_change": row.pop("_last_change")}
                except Exception as e:  # noqa: BLE001
                    row = {"local_received_at": datetime.now(KST).isoformat(timespec="milliseconds"), "asset": a, "error": str(e)[:120]}
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
                f.flush()
            time.sleep(every)
    return str(out)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=15)
    ap.add_argument("--every", type=float, default=10)
    a = ap.parse_args()
    print(run(a.minutes, a.every))
