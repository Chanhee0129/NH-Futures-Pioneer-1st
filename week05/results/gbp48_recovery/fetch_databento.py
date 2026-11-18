"""Acquire real dated-contract 6B/M6B history for the 48 GBP events from Databento.

Modes
-----
plan    (no key needed)  write the exact request list to ``databento_request_plan.json``
cost    (key needed)     sum ``metadata.get_cost`` over every request; downloads nothing
fetch   (key needed)     download only if the summed cost <= --max-cost-usd; raw files
                         go to ``_private/databento`` (gitignored, never pushed)
attach  (offline)        map downloaded bars onto GBP48_EXECUTION_95_V1 windows

Rules kept from the GBP48 contract: windows are [t-30, t+65) one-minute bars; nothing
is interpolated; the traded contract is the outright with the highest volume on the
last full session before the event date (known before the release, so no lookahead);
a minute without a bar counts as ``NO_TRADE_CONFIRMED`` only when the tbbo (trade
+ top-of-book) file has zero trades for that contract in that minute, otherwise it is
``UNEXPLAINED_MISSING`` and the event stays blocked.  The sealed test is not touched
here: this only reports coverage.

The API key is read from the DATABENTO_API_KEY environment variable by the official
client (``pip install databento``); it is never written to disk or logs.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
RAW = HERE / "_private" / "databento"
DATASET = "GLBX.MDP3"
PARENTS = ["6B.FUT", "M6B.FUT"]
FIRST, END = -30, 65                      # GBP48_EXECUTION_95_V1
DAILY_LOOKBACK_DAYS = 7
SCHEMAS_WINDOW = ("ohlcv-1m", "tbbo")


def utc(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(timezone.utc)


def load_events():
    rows = list(csv.DictReader(open(HERE / "event_master.csv", encoding="utf-8-sig")))
    assert len(rows) == 48
    return rows


def request_plan(events):
    reqs = []
    for ev in events:
        t = utc(ev["event_time"])
        w0, w1 = t + timedelta(minutes=FIRST), t + timedelta(minutes=END)
        d1 = datetime(t.year, t.month, t.day, tzinfo=timezone.utc)
        base = {"event_id": ev["event_id"], "partition": ev["partition"], "dataset": DATASET,
                "symbols": PARENTS, "stype_in": "parent"}
        reqs.append({**base, "purpose": "contract_selection_prior_sessions", "schema": "ohlcv-1d",
                     "start": (d1 - timedelta(days=DAILY_LOOKBACK_DAYS)).isoformat(), "end": d1.isoformat()})
        for schema in SCHEMAS_WINDOW:
            reqs.append({**base, "purpose": "event_window_95", "schema": schema,
                         "start": w0.isoformat(), "end": w1.isoformat()})
    return reqs


def _key(r):
    return f'{r["event_id"]}__{r["schema"]}.dbn.zst'


def _client():
    if not os.environ.get("DATABENTO_API_KEY"):
        sys.exit("BLOCKED_NO_CREDENTIAL: set DATABENTO_API_KEY (user-created account) first")
    import databento as db  # official client
    return db.Historical()


def _api_args(r):
    return {k: r[k] for k in ("dataset", "symbols", "stype_in", "schema", "start", "end")}


# ------------------------------------------------------------ pure logic
def is_outright(sym: str) -> bool:
    return bool(sym) and "-" not in sym and ":" not in sym and " " not in sym


def choose_contract(daily_rows, event_time: datetime, root: str):
    """daily_rows: iterable of (session_ts_utc, symbol, volume).

    Use only the latest full session that ended before the event date; pick the
    outright of this root with the highest volume there.
    """
    cutoff = datetime(event_time.year, event_time.month, event_time.day, tzinfo=timezone.utc)
    rows = [(ts, s, v) for ts, s, v in daily_rows
            if ts < cutoff and is_outright(s) and s.startswith(root) and
            (root != "6B" or not s.startswith("M6B"))]
    if not rows:
        return None, {}
    last = max(ts for ts, _, _ in rows)
    vols = {s: v for ts, s, v in rows if ts == last}
    best = max(vols, key=vols.get)
    return best, {"session": last.isoformat(), "volumes": vols}


def classify_window(bar_starts, trade_times, event_time: datetime):
    """bar_starts: set of minute-start datetimes; trade_times: list of trade ts_event."""
    traded = {tt.replace(second=0, microsecond=0) for tt in trade_times}
    present, no_trade, unexplained = [], [], []
    for i in range(FIRST, END):
        m = event_time + timedelta(minutes=i)
        if m in bar_starts:
            present.append(i)
        elif m not in traded:
            no_trade.append(i)
        else:
            unexplained.append(i)
    return {"present": len(present), "required": END - FIRST,
            "no_trade_confirmed_rel": no_trade, "unexplained_missing_rel": unexplained,
            "window_complete": not unexplained}


# ----------------------------------------------------------------- modes
def mode_plan(reqs):
    out = {"generated_at": datetime.now(timezone.utc).isoformat(), "dataset": DATASET,
           "window_contract": "GBP48_EXECUTION_95_V1", "requests": reqs,
           "request_count": len(reqs),
           "selection_rule": "highest-volume outright on last full session before event date"}
    (HERE / "databento_request_plan.json").write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    print(f"plan: {len(reqs)} requests -> databento_request_plan.json")


def mode_cost(reqs):
    c = _client()
    total, per = 0.0, {}
    for r in reqs:
        v = float(c.metadata.get_cost(**_api_args(r)))
        total += v
        per[r["schema"]] = per.get(r["schema"], 0.0) + v
    res = {"checked_at": datetime.now(timezone.utc).isoformat(), "total_usd": total, "by_schema_usd": per,
           "requests": len(reqs), "source": "databento metadata.get_cost (authenticated)"}
    (HERE / "databento_cost.json").write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(res, indent=1))
    return total


def mode_fetch(reqs, max_cost):
    total = mode_cost(reqs)
    if total > max_cost:
        sys.exit(f"ABORT: estimated ${total:.4f} > --max-cost-usd {max_cost}")
    c = _client()
    RAW.mkdir(parents=True, exist_ok=True)
    for r in reqs:
        path = RAW / _key(r)
        if path.exists():
            continue
        c.timeseries.get_range(**_api_args(r), path=str(path))
    print(f"fetched {len(reqs)} requests into {RAW}")


def mode_attach(events):
    import databento as db
    rows, summary = [], {"events": 48, "price_window_complete_6B": 0, "price_window_complete_M6B": 0,
                         "by_partition": {}}
    for ev in events:
        t = utc(ev["event_time"])
        paths = {s: RAW / f'{ev["event_id"]}__{s}.dbn.zst' for s in ("ohlcv-1d", *SCHEMAS_WINDOW)}
        if not all(p.exists() for p in paths.values()):
            rows.append({"event_id": ev["event_id"], "status": "NOT_FETCHED"})
            continue
        d1 = db.DBNStore.from_file(str(paths["ohlcv-1d"])).to_df().reset_index()
        m1 = db.DBNStore.from_file(str(paths["ohlcv-1m"])).to_df().reset_index()
        tb = db.DBNStore.from_file(str(paths["tbbo"])).to_df().reset_index()
        daily = [(ts.to_pydatetime(), s, float(v)) for ts, s, v in zip(d1["ts_event"], d1["symbol"], d1["volume"])]
        for root in ("6B", "M6B"):
            sym, evidence = choose_contract(daily, t, root)
            if sym is None:
                rows.append({"event_id": ev["event_id"], "product": root, "status": "BLOCKED_CONTRACT"})
                continue
            bars = {ts.to_pydatetime() for ts, s in zip(m1["ts_event"], m1["symbol"]) if s == sym}
            trades = [ts.to_pydatetime() for ts, s in zip(tb["ts_event"], tb["symbol"]) if s == sym]
            cls = classify_window(bars, trades, t)
            ok = cls["window_complete"]
            summary[f"price_window_complete_{root}"] += ok
            if ok and root == "6B":
                summary["by_partition"][ev["partition"]] = summary["by_partition"].get(ev["partition"], 0) + 1
            rows.append({"event_id": ev["event_id"], "partition": ev["partition"], "product": root,
                         "selected_contract": sym, "selection_evidence": evidence, **cls,
                         "status": "PRICE_WINDOW_COMPLETE" if ok else "BLOCKED_MISSING_BARS"})
    out = {"generated_at": datetime.now(timezone.utc).isoformat(), "summary": summary, "rows": rows,
           "note": "Coverage only; sealed_test performance not evaluated"}
    (HERE / "databento_window_coverage.json").write_text(json.dumps(out, indent=1, default=str) + "\n",
                                                        encoding="utf-8")
    print(json.dumps(summary, indent=1))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("mode", choices=["plan", "cost", "fetch", "attach"])
    ap.add_argument("--max-cost-usd", type=float, default=5.0)
    a = ap.parse_args(argv)
    events = load_events()
    reqs = request_plan(events)
    {"plan": lambda: mode_plan(reqs), "cost": lambda: mode_cost(reqs),
     "fetch": lambda: mode_fetch(reqs, a.max_cost_usd), "attach": lambda: mode_attach(events)}[a.mode]()


if __name__ == "__main__":
    main()
