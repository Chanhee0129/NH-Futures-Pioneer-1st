"""Read-only live monitor: session state, last observed futures bars, disclosure freshness, current H1/H2 signal state.

Default: reads cached artifacts only (no network). `refresh_quotes()` performs at most one NH `price` market-data
request per contract (read-only, DEMO host, cached client), rate-limited to once per 60 s per process. No LLM call is
ever made here.
"""
from __future__ import annotations

import time
from datetime import datetime, time as dtime

import pandas as pd

from etf_flow_lab.quant.contracts import front_and_next, contract_code, is_trading_day, last_trading_day, tick_size
from etf_flow_lab.quant.costs import MODELS, breakeven_ticks
from etf_flow_lab.quant.roll import RollRule, roll_window
from etf_flow_lab.settings import ARTIFACTS, KST, now_kst, read_json
from etf_flow_lab.trading import order_guard

_last_refresh = {"t": 0.0, "data": None}


def session_state(now: datetime | None = None) -> dict:
    now = now or now_kst()
    d = now.date()
    if not is_trading_day(d):
        return {"state": "CLOSED (non-trading day)", "is_trading_day": False}
    t = now.time()
    (fy, fm), _ = front_and_next(d)
    ltd = last_trading_day(fy, fm)
    end = dtime(15, 20) if d == ltd else dtime(15, 45)
    if t < dtime(8, 30):
        s = "PRE-OPEN"
    elif t < dtime(8, 45):
        s = "OPENING AUCTION"
    elif t < (dtime(15, 20) if d == ltd else dtime(15, 35)):
        s = "CONTINUOUS"
    elif t < end:
        s = "CLOSING AUCTION (no simulated fills)"
    else:
        s = "CLOSED"
    return {"state": s, "is_trading_day": True, "expiry_day": d == ltd}


def snapshot() -> dict:
    now = now_kst()
    (fy, fm), (ny, nm) = front_and_next(now.date())
    out = {"as_of": now.isoformat(timespec="seconds"), "session": session_state(now), "contracts": [],
           "nh_connection": "NOT CHECKED (cached mode)", "llm_calls": "none (monitor never calls an LLM)"}
    for und, pre, name in (("005930", "A11", "삼성전자"), ("000660", "A50", "SK하이닉스")):
        for (y, m), role in (((fy, fm), "front"), ((ny, nm), "next")):
            code = contract_code(pre, y, m)
            rec = {"underlying": und, "name": name, "role": role, "code": code,
                   "expiry": last_trading_day(y, m).isoformat()}
            p = ARTIFACTS / "data" / "nh" / "minute" / f"{code}.parquet"
            if p.exists():
                b = pd.read_parquet(p)
                if len(b):
                    last = b.iloc[-1]
                    rec.update(last_bar=str(last["start_kst"]), last_close=float(last["close"]),
                               last_volume=float(last["volume"]), tick=tick_size(float(last["close"])),
                               breakeven_ticks_C3=round(breakeven_ticks(float(last["close"]), MODELS["C3"]), 2))
            out["contracts"].append(rec)
    exp = pd.read_parquet(ARTIFACTS / "data" / "exposure_panel.parquet")
    latest = exp["pdf_date"].max()
    out["disclosure"] = {"latest_pdf_date": latest, "funds_reporting": int((exp["pdf_date"] == latest).sum()),
                         "stale_days": int((now.date() - pd.Timestamp(latest).date()).days)}
    h1 = read_json(ARTIFACTS / "research" / "h1_results.json", {}) or {}
    h2 = read_json(ARTIFACTS / "research" / "h2_results.json", {}) or {}
    out["signals"] = {"H1": "NO-GO (Gate 4 failed for B0/B1/B2) — signal shown for monitoring only",
                      "H2": f"{h2.get('status', 'UNKNOWN')} — research only",
                      "next_roll_window": [str(d) for d in roll_window(fy, fm, RollRule())]}
    out["approval"] = {"strategy_status": "NO-GO", "orders": order_guard.check({"env": "STATUS_PROBE"})["decision"],
                       "gate4_passed": order_guard.gate4_passed()}
    return out


def refresh_quotes() -> dict:
    """One read-only NH `price` call per front/next contract; at most once per 60 s."""
    if time.monotonic() - _last_refresh["t"] < 60 and _last_refresh["data"]:
        return {**_last_refresh["data"], "rate_limited": True}
    from etf_flow_lab.connectors.nh_readonly import NHError, NHReadOnly
    now = now_kst()
    (fy, fm), (ny, nm) = front_and_next(now.date())
    out = {"as_of": now.isoformat(timespec="seconds"), "quotes": [], "nh_connection": "UNKNOWN"}
    try:
        c = NHReadOnly("domestic", cache=False)
        for pre in ("A11", "A50"):
            for (y, m) in ((fy, fm), (ny, nm)):
                code = contract_code(pre, y, m)
                try:
                    d = c.call("price", {"sym": code}, use_cache=False)
                    keep = {k: v for k, v in d.items() if isinstance(v, (str, int, float)) and k.lower().find("acnt") < 0}
                    out["quotes"].append({"code": code, "fields": dict(list(keep.items())[:25])})
                except NHError as e:
                    out["quotes"].append({"code": code, "error": str(e)[:160]})
        out["nh_connection"] = "OK (read-only market data)"
    except Exception as e:  # credential/config problems are reported without detail
        out["nh_connection"] = f"UNAVAILABLE: {type(e).__name__}"
    _last_refresh.update(t=time.monotonic(), data=out)
    return out
