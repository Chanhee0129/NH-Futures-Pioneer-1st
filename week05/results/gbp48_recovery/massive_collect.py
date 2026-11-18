"""Recover dated 6B/M6B one-minute history for the GBP48 events from Massive Futures Basic ($0).

Steps (run from the repository root)::

    python -B -X utf8 -m week05.results.gbp48_recovery.massive_collect probe
    python -B -X utf8 -m week05.results.gbp48_recovery.massive_collect collect [--product M6B]
    python -B -X utf8 -m week05.results.gbp48_recovery.massive_collect attach
    python -B -X utf8 -m week05.results.gbp48_recovery.massive_collect backtest

* Key: ``MASSIVE_API_KEY`` (or ``POLYGON_API_KEY``) from the environment only; sent as a
  Bearer header, never written to URLs that are logged or cached, never committed.
* Rate: at most 5 requests per rolling 61 s, persisted across restarts. 429/5xx retry with
  Retry-After or exponential backoff. ``next_url`` pagination. Every page is cached under
  ``_private/massive`` (gitignored), so an interrupted run resumes from the cache.
* Contracts come from ``/futures/v1/contracts`` for each event date. NH codes are not reused.
  The traded contract is the outright with the highest volume in the last completed session
  before the release (``1session`` aggregates), so selection uses no post-release data.
* Window: GBP48_EXECUTION_95_V1 = [t-30, t+65) one-minute bars. Missing minutes are never
  generated. Massive emits no bar for a minute without trades; a gap is classified
  NO_TRADE_CONSISTENT only if the event session's 1-minute volumes sum exactly to its
  1session volume, otherwise UNEXPLAINED. The existing engine still needs every bar, so any
  gap keeps the event out of the backtest.
* Backtest: frozen Week05 engine (experiment.paired_experiment). sealed_test is skipped by
  the engine and never evaluated here.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import random
import sys
import time
from collections import deque
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode, urlsplit, parse_qsl, urlunsplit

HERE = Path(__file__).resolve().parent
PRIVATE = HERE / "_private" / "massive"
PAGES = PRIVATE / "pages"
STATE = PRIVATE / "rate_state.json"
BASE = "https://api.massive.com"
FIRST, END = -30, 65
RATE_N, RATE_WINDOW = 5, 61.0
UTC = timezone.utc
SPECS = {"6B": dict(tick=0.0001, tick_value=6.25, multiplier=62500),
         "M6B": dict(tick=0.0001, tick_value=0.625, multiplier=6250)}


class AccessBlocked(RuntimeError):
    pass


def utc(s) -> datetime:
    if isinstance(s, datetime):
        return s.astimezone(UTC)
    return datetime.fromisoformat(str(s).replace("Z", "+00:00")).astimezone(UTC)


def ns(dt: datetime) -> int:
    return int(dt.timestamp()) * 1_000_000_000


def from_ns(v: int) -> datetime:
    return datetime.fromtimestamp(v / 1e9, tz=UTC)


def load_events():
    rows = list(csv.DictReader(open(HERE / "event_master.csv", encoding="utf-8-sig")))
    assert len(rows) == 48
    return rows


# ------------------------------------------------------------------ HTTP layer
KEY_FILE = PRIVATE / "key.txt"   # gitignored (_private/); optional alternative to the env var


def _valid_key(v):
    v = (v or "").strip().lstrip("﻿")
    return v if len(v) >= 16 and all(33 <= ord(ch) <= 126 for ch in v) else None


def load_key():
    for name in ("MASSIVE_API_KEY", "POLYGON_API_KEY"):
        v = _valid_key(os.environ.get(name))
        if v:
            return v
    if KEY_FILE.exists():
        return _valid_key(KEY_FILE.read_text(encoding="utf-8-sig", errors="replace"))
    return None


class Client:
    def __init__(self, key=None, session=None, sleep=time.sleep, clock=time.time):
        self.key = key if key is not None else load_key()
        if not self.key:
            raise AccessBlocked("BLOCKED_NO_KEY")
        if session is None:
            import requests
            session = requests.Session()
        self.s, self.sleep, self.clock = session, sleep, clock
        self.calls = 0
        PAGES.mkdir(parents=True, exist_ok=True)
        try:
            self.recent = deque(json.loads(STATE.read_text())["recent"], maxlen=RATE_N)
        except Exception:
            self.recent = deque(maxlen=RATE_N)

    def _throttle(self):
        if len(self.recent) == RATE_N:
            wait = self.recent[0] + RATE_WINDOW - self.clock()
            if wait > 0:
                self.sleep(wait)
        self.recent.append(self.clock())
        STATE.write_text(json.dumps({"recent": list(self.recent)}))

    @staticmethod
    def _strip_key(url):
        p = urlsplit(url)
        q = [(k, v) for k, v in parse_qsl(p.query) if k.lower() != "apikey"]
        return urlunsplit((p.scheme, p.netloc, p.path, urlencode(q), ""))

    def get(self, url):
        """One page, cached by key-free URL; returns (body, cache_record)."""
        clean = self._strip_key(url)
        path = PAGES / (hashlib.sha1(clean.encode()).hexdigest() + ".json")
        if path.exists():
            rec = json.loads(path.read_text(encoding="utf-8"))
            return rec["body"], rec
        delay = 15.0
        for attempt in range(7):
            self._throttle()
            self.calls += 1
            r = self.s.get(clean, headers={"Authorization": f"Bearer {self.key}"}, timeout=60)
            if r.status_code == 200:
                text = r.text
                rec = {"url": clean, "received_at": datetime.now(UTC).isoformat(),
                       "sha256": hashlib.sha256(text.encode()).hexdigest(), "body": json.loads(text)}
                path.write_text(json.dumps(rec), encoding="utf-8")
                return rec["body"], rec
            if r.status_code in (401, 403):
                msg = (r.text or "")[:300]
                raise AccessBlocked(f"HTTP_{r.status_code}: {msg}")
            if r.status_code == 429 or r.status_code >= 500:
                ra = r.headers.get("Retry-After")
                wait = float(ra) if ra and ra.replace(".", "", 1).isdigit() else delay + random.uniform(0, 3)
                self.sleep(wait)
                delay = min(delay * 2, 240)
                continue
            raise RuntimeError(f"HTTP_{r.status_code} for {clean}: {(r.text or '')[:300]}")
        raise RuntimeError(f"RETRIES_EXHAUSTED for {clean}")

    def get_all(self, path, params):
        url = f"{BASE}{path}?{urlencode(params)}"
        results, records = [], []
        while url:
            body, rec = self.get(url)
            results.extend(body.get("results") or [])
            records.append({"url": rec["url"], "sha256": rec["sha256"], "received_at": rec["received_at"]})
            url = body.get("next_url")
        return results, records


# --------------------------------------------------------------- pure logic
def outright(c) -> bool:
    return c.get("type") in (None, "single") and "-" not in c["ticker"] and ":" not in c["ticker"]


def candidates(contracts, event_day: date, product: str, n=8):
    live = [c for c in contracts if outright(c) and c.get("product_code") == product
            and c.get("last_trade_date") and date.fromisoformat(c["last_trade_date"]) >= event_day
            and (not c.get("first_trade_date") or date.fromisoformat(c["first_trade_date"]) <= event_day)]
    live.sort(key=lambda c: c["last_trade_date"])
    return live[:n]


def select_contract(session_bars: dict, event_day: date):
    """session_bars: {ticker: [aggs]}; choose max volume in the latest session ending before event_day."""
    prior = {t: [b for b in bars if date.fromisoformat(b["session_end_date"]) < event_day]
             for t, bars in session_bars.items()}
    ends = [b["session_end_date"] for bars in prior.values() for b in bars]
    if not ends:
        return None, {}
    last = max(ends)
    vols = {t: next((b["volume"] for b in bars if b["session_end_date"] == last), 0) for t, bars in prior.items()}
    best = max(vols, key=vols.get)
    if vols[best] <= 0:
        return None, {"session_end_date": last, "volumes": vols}
    return best, {"session_end_date": last, "volumes": vols}


def classify(minute_bars, event_time: datetime, session_volume, session_end_date: str):
    by_start = {from_ns(b["window_start"]): b for b in minute_bars}
    sess = [b for b in minute_bars if b.get("session_end_date") == session_end_date]
    minute_sum = sum(b["volume"] for b in sess)
    reconciled = session_volume is not None and abs(minute_sum - session_volume) < 1e-9
    present, gaps, bad = [], [], []
    for i in range(FIRST, END):
        b = by_start.get(event_time + timedelta(minutes=i))
        if b is None:
            gaps.append(i)
        elif not (0 < b["low"] <= min(b["open"], b["close"]) <= max(b["open"], b["close"]) <= b["high"]) or b["volume"] <= 0:
            bad.append(i)
        else:
            present.append(i)
    return {"present": len(present), "required": END - FIRST, "gaps_rel": gaps, "bad_ohlcv_rel": bad,
            "gap_class": "NONE" if not gaps else ("NO_TRADE_CONSISTENT" if reconciled else "UNEXPLAINED"),
            "session_volume": session_volume, "session_minute_volume_sum": minute_sum,
            "session_volume_reconciled": reconciled,
            "complete_95": not gaps and not bad}


# ------------------------------------------------------------------- steps
def contracts_for(c, product, day: date):
    res, rec = c.get_all("/futures/v1/contracts", {"product_code": product, "date": day.isoformat(),
                                                  "active": "true", "limit": 1000})
    return res, rec


SESSION_SPAN = (date(2024, 10, 1), date(2026, 11, 1))
_SESSION_MEMO: dict = {}


def sessions_for(c, ticker, start: date = None, end: date = None):
    """Whole-span 1session bars per ticker, fetched once and reused by every event."""
    if ticker not in _SESSION_MEMO:
        _SESSION_MEMO[ticker] = _sessions_raw(c, ticker, *SESSION_SPAN)
    return _SESSION_MEMO[ticker]


def _sessions_raw(c, ticker, start: date, end: date):
    return c.get_all(f"/futures/v1/aggs/{ticker}", {"resolution": "1session", "window_start.gte": start.isoformat(),
                                                    "window_start.lt": end.isoformat(), "limit": 50000,
                                                    "sort": "window_start.asc"})


def minutes_for(c, ticker, t: datetime):
    return c.get_all(f"/futures/v1/aggs/{ticker}", {"resolution": "1min", "window_start.gte": ns(t - timedelta(hours=14)),
                                                    "window_start.lt": ns(t + timedelta(hours=17)), "limit": 50000,
                                                    "sort": "window_start.asc"})


def recover_event(c, ev, product):
    t = utc(ev["event_time"])
    day = t.date()
    out = {"event_id": ev["event_id"], "partition": ev["partition"], "event_time": t.isoformat(), "product": product}
    cons, crec = contracts_for(c, product, day)
    cands = candidates(cons, day, product)
    out["contracts_returned"] = len(cons)
    out["candidates"] = [{k: x.get(k) for k in ("ticker", "first_trade_date", "last_trade_date", "settlement_date")} for x in cands]
    if not cands:
        out["status"] = "BLOCKED_CONTRACT_NOT_LISTED"
        out["sources"] = crec
        return out
    sess, srec = {}, []
    for x in cands:
        bars, r = sessions_for(c, x["ticker"])
        sess[x["ticker"]], srec = bars, srec + r
    sel, evidence = select_contract(sess, day)
    out["selection"] = evidence
    if sel is None:
        out["status"] = "BLOCKED_CONTRACT_NO_PRIOR_SESSION_VOLUME"
        out["sources"] = crec + srec
        return out
    mins, mrec = minutes_for(c, sel, t)
    sel_meta = next(x for x in cands if x["ticker"] == sel)
    event_session = next((b for b in sess[sel] if b["session_end_date"] == day.isoformat()), None)
    cls = classify(mins, t, event_session["volume"] if event_session else None, day.isoformat())
    win = [b for b in mins if t + timedelta(minutes=FIRST) <= from_ns(b["window_start"]) < t + timedelta(minutes=END)]
    out.update(selected=sel, last_trade_date=sel_meta.get("last_trade_date"),
               settlement_date=sel_meta.get("settlement_date"), **cls,
               bars=[{k: b[k] for k in ("window_start", "open", "high", "low", "close", "volume", "transactions",
                                        "session_end_date", "ticker") if k in b} for b in win],
               sources=crec + srec + mrec,
               status="PRICE_WINDOW_COMPLETE" if cls["complete_95"] else "BLOCKED_MISSING_BARS")
    return out


def cmd_probe(c):
    picks = ["consumerpriceinflationukoctober2024", "consumerpriceinflationukaugust2026"]
    evs = {e["event_id"]: e for e in load_events()}
    res = []
    for eid in picks:
        try:
            r = recover_event(c, evs[eid], "6B")
        except (AccessBlocked, RuntimeError) as e:
            r = {"event_id": eid, "status": str(e)[:400]}
        r.pop("bars", None)
        # licence: committed summaries carry no vendor volumes/prices
        r.pop("session_volume", None); r.pop("session_minute_volume_sum", None)
        if r.get("selection"):
            r["selection"] = {"session_end_date": r["selection"].get("session_end_date"),
                              "volume_lead_x": _lead(r["selection"].get("volumes", {}))}
        res.append(r)
    write("massive_probe.json", {"checked_at": datetime.now(UTC).isoformat(), "api_calls": c.calls, "events": res})
    print(json.dumps([{k: r.get(k) for k in ("event_id", "status", "selected", "present", "gaps_rel", "gap_class")}
                      for r in res], indent=1))


def cmd_collect(c, product):
    PRIVATE.mkdir(parents=True, exist_ok=True)
    out_path = PRIVATE / f"recovered_{product}.json"
    done = json.loads(out_path.read_text(encoding="utf-8")) if out_path.exists() else {}
    for ev in load_events():
        if ev["event_id"] in done and not str(done[ev["event_id"]].get("status", "")).startswith("ERROR"):
            continue
        try:
            done[ev["event_id"]] = recover_event(c, ev, product)
        except AccessBlocked as e:
            done[ev["event_id"]] = {"event_id": ev["event_id"], "status": str(e)}
            out_path.write_text(json.dumps(done), encoding="utf-8")
            raise
        except Exception as e:  # keep going; recorded and retried on resume
            done[ev["event_id"]] = {"event_id": ev["event_id"], "status": f"ERROR_{type(e).__name__}: {e}"[:300]}
        out_path.write_text(json.dumps(done), encoding="utf-8")
        print(ev["event_id"], done[ev["event_id"]]["status"], f"calls={c.calls}", flush=True)


def _lead(vols):
    v = sorted((x for x in vols.values() if x is not None), reverse=True)
    if not v:
        return ""
    return "inf" if len(v) == 1 or v[1] == 0 else round(v[0] / v[1], 1)


def nh_overlap(rec):
    """Compare Massive bars with NH 6BZ26/M6BZ26 bars on overlapping minutes."""
    from .zip_crosscheck import DEFAULT_CAPTURES, load_bars
    nh, _ = load_bars([p for p in DEFAULT_CAPTURES if Path(p).exists()])
    out = []
    for r in rec.values():
        sel = r.get("selected") or ""
        if sel.endswith("Z26"):
            nh_sym = sel
        elif sel.endswith("Z6"):
            nh_sym = sel[:-1] + "26"      # Massive one-digit year -> NH two-digit year
        else:
            continue
        n = nh.get(nh_sym, {})
        cmp_ = {"event_id": r["event_id"], "massive": sel, "nh": nh_sym, "overlap": 0, "ohlc_equal": 0,
                "volume_equal": 0, "massive_only": [], "nh_only": []}
        t = utc(r["event_time"])
        mb = {from_ns(b["window_start"]): b for b in r.get("bars", [])}
        for i in range(FIRST, END):
            m = t + timedelta(minutes=i)
            a, b = mb.get(m), n.get(m)
            if a and b:
                cmp_["overlap"] += 1
                cmp_["ohlc_equal"] += all(abs(a[k] - v) < 1e-9 for k, v in zip(("open", "high", "low", "close"), b[:4]))
                cmp_["volume_equal"] += abs(a["volume"] - b[4]) < 1e-9
            elif a:
                cmp_["massive_only"].append(i)
            elif b:
                cmp_["nh_only"].append(i)
        out.append(cmp_)
    return out


def cmd_attach(product):
    rec = json.loads((PRIVATE / f"recovered_{product}.json").read_text(encoding="utf-8"))
    rows, by_part = [], {}
    for ev in load_events():
        r = rec.get(ev["event_id"], {"status": "NOT_COLLECTED"})
        ok = r.get("status") == "PRICE_WINDOW_COMPLETE"
        only_no_trade = (not ok and r.get("gap_class") == "NO_TRADE_CONSISTENT" and not r.get("bad_ohlcv_rel"))
        p = ev["partition"]
        by_part.setdefault(p, {"target": 0, "eligible": 0, "gaps_only_proven_no_trade": 0})
        by_part[p]["target"] += 1
        by_part[p]["eligible"] += ok
        by_part[p]["gaps_only_proven_no_trade"] += only_no_trade
        rows.append({"event_id": ev["event_id"], "partition": p, "event_time": ev["event_time"], "product": product,
                     "selected_contract": r.get("selected", ""), "last_trade_date": r.get("last_trade_date", ""),
                     "selection_session": (r.get("selection") or {}).get("session_end_date", ""),
                     "selection_volume_lead_x": _lead((r.get("selection") or {}).get("volumes", {})),
                     "present": r.get("present", 0), "required": END - FIRST,
                     "gaps_rel": json.dumps(r.get("gaps_rel", [])), "gap_class": r.get("gap_class", ""),
                     "session_volume_reconciled": r.get("session_volume_reconciled", ""),
                     "source_pages": len(r.get("sources", [])), "status": r.get("status")})
    with open(HERE / f"massive_window_coverage_{product}.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    bars = [b for r in rec.values() for b in r.get("bars", [])]
    summary = {"generated_at": datetime.now(UTC).isoformat(), "product": product, "source": "Massive Futures REST v1",
               "plan_cost_usd": 0, "events_eligible": sum(v["eligible"] for v in by_part.values()),
               "by_partition": by_part,
               "status_counts": {s: sum(1 for x in rows if x["status"] == s) for s in {x["status"] for x in rows}},
               "data_period_utc": [min(map(lambda b: from_ns(b["window_start"]), bars)).isoformat(),
                                   max(map(lambda b: from_ns(b["window_start"]), bars)).isoformat()] if bars else None,
               "bars_recovered": len(bars),
               "nh_overlap_check": nh_overlap(rec) if product in ("6B", "M6B") else [],
               "timezone_basis": "window_start nanoseconds UTC (vendor); NH bars converted from KST labels",
               "gap_policy": "no bar generated; NO_TRADE_CONSISTENT only when session minute volume sum == 1session volume"}
    write(f"massive_recovery_{product}.json", summary)
    print(json.dumps({k: summary[k] for k in ("events_eligible", "by_partition", "status_counts", "data_period_utc")}, indent=1))


def cmd_backtest(product):
    from week05.models import Bar, Event, Instrument
    from .experiment import COSTS, STRATEGIES, paired_experiment
    rec = json.loads((PRIVATE / f"recovered_{product}.json").read_text(encoding="utf-8"))
    cases = []
    for ev in load_events():
        r = rec.get(ev["event_id"])
        if not r or r.get("status") != "PRICE_WINDOW_COMPLETE":
            continue
        t = utc(ev["event_time"])
        sel = r["selected"]
        inst = Instrument(sel, product, **SPECS[product], expiry=r.get("last_trade_date"))
        bars = []
        for b in r["bars"]:
            s = from_ns(b["window_start"])
            # Replay assumption: bar known at its close. Real download time is in the source record.
            bars.append(Bar(sel, s, float(b["open"]), float(b["high"]), float(b["low"]), float(b["close"]),
                            float(b["volume"]), s + timedelta(minutes=1), s + timedelta(minutes=1), "MASSIVE"))
        sel_end = date.fromisoformat(r["selection"]["session_end_date"])
        evidence = {"contract_verified": True, "pre_event_liquidity_verified": True, "expiry_verified": True,
                    "symbol": sel, "source_sha256": hashlib.sha256(json.dumps(r["sources"]).encode()).hexdigest(),
                    "selected_at": datetime(sel_end.year, sel_end.month, sel_end.day, 23, 0, tzinfo=UTC)}
        event = Event(ev["event_id"], ev["event_type"], t, None, None, None, "ONS calendar",
                      schedule_available_at=t - timedelta(days=7))
        cases.append({"event": event, "instrument": inst, "bars": bars, "contract_evidence": evidence,
                      "partition": ev["partition"]})
    res = paired_experiment(cases)
    perf = {}
    for s in STRATEGIES:
        for label in COSTS:
            for part in ("train", "validation"):
                rows = [x for x in res["results"][s][label] if x["partition"] == part]
                trades = [x for x in rows if x["trade"]]
                nets = [x["net_usd"] for x in rows]
                cum, peak, mdd = 0.0, 0.0, 0.0
                for v in nets:
                    cum += v
                    peak = max(peak, cum)
                    mdd = max(mdd, peak - cum)
                perf.setdefault(s, {}).setdefault(label, {})[part] = {
                    "events": len(rows), "trades": len(trades), "net_usd": round(sum(nets), 2),
                    "gross_usd": round(sum(x["trade"]["gross_usd"] for x in trades), 2),
                    "mean_net_per_event_usd": round(sum(nets) / len(rows), 2) if rows else None,
                    "win_rate": round(sum(x["net_usd"] > 0 for x in trades) / len(trades), 3) if trades else None,
                    "max_drawdown_usd": round(mdd, 2),
                    "ambiguous_stop_first": sum(x["trade"]["exit_reason"] == "STOP_FIRST_AMBIGUOUS" for x in trades)}
    split = {p: sum(a["partition"] == p for a in res["accepted"]) for p in ("train", "validation")}
    gate = split["train"] >= 12 and split["validation"] >= 12
    report = {"generated_at": datetime.now(UTC).isoformat(), "product": product, "source": "Massive Futures Basic",
              "mode": "post_announcement_price_only", "macro_surprise_reported": False,
              "accepted_events": split, "excluded": res["excluded"],
              "sealed_test_skipped": len(res["sealed_test_event_ids"]), "test_evaluated": res["test_evaluated"],
              "oos_gate_train12_validation12": "PASS_COUNTS_ONLY" if gate else "NOT_MET",
              "verdict": "EXPLORATORY_NO_GO" if not gate else "VALIDATION_REVIEW_REQUIRED",
              "performance": perf,
              "cost_assumptions": {k: {"commission_per_side_usd": v.commission_per_side, "spread_ticks": v.spread_ticks,
                                       "slippage_ticks_per_side": v.slippage_ticks_per_side,
                                       "round_trip_usd": v.round_trip(Instrument(f"{product}Z4", product, **SPECS[product]))}
                                   for k, v in COSTS.items()},
              "cost_status": "ASSUMPTION_NOT_NH_ACCOUNT_FEE",
              "execution_uncertainty": ["No bid/ask on Basic: spread is an assumed tick cost, bounce unmeasured",
                                        "Entry at next 1-minute open after signal; actual first fill time unknown",
                                        "OHLC stop/target conflict resolved stop-first (pessimistic)",
                                        "Replay assumes each bar is known at its close; vendor receipt times unavailable",
                                        "ONS schedule assumed known 7 days ahead (release calendar pre-announced)"],
              "orders_sent": 0, "real_model_calls": 0, "parameter_trials": 0}
    write(f"massive_backtest_{product}.json", report)
    print(json.dumps({"accepted_events": split, "oos_gate": report["oos_gate_train12_validation12"],
                      "base_net_usd": {s: perf[s]["base"] for s in STRATEGIES}}, indent=1, default=str))


def write(name, value):
    (HERE / name).write_text(json.dumps(value, indent=1, default=str) + "\n", encoding="utf-8")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("step", choices=["probe", "collect", "attach", "backtest"])
    ap.add_argument("--product", default="6B", choices=["6B", "M6B"])
    a = ap.parse_args(argv)
    if a.step in ("attach", "backtest"):
        return {"attach": cmd_attach, "backtest": cmd_backtest}[a.step](a.product)
    try:
        c = Client()
    except AccessBlocked as e:
        write("massive_probe.json", {"checked_at": datetime.now(UTC).isoformat(), "status": str(e), "api_calls": 0})
        print(str(e))
        return 3
    if a.step == "probe":
        return cmd_probe(c)
    return cmd_collect(c, a.product)


if __name__ == "__main__":
    sys.exit(main())
