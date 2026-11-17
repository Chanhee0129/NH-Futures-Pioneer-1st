"""Evidence-based normalization and exclusion gates; never fill missing candles."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import statistics
from zoneinfo import ZoneInfo

from .common import RESULTS, csv_write, digest, dump, now, response_rows, response_status
from .verify_nh_market_data import BAR_FIELDS, parse_bar, valid_ohlc


def load_csv(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def utc(value):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("Naive timestamps are forbidden")
    return dt.astimezone(timezone.utc)


def quantile(xs, p):
    return sorted(xs)[min(len(xs)-1, int((len(xs)-1)*p))] if xs else None


def ws_time(row):
    b = row["message"].get("body", {})
    receipt = utc(row["received_at"])
    day = b.get("ko_trd_dt") or receipt.astimezone(ZoneInfo("Asia/Seoul")).strftime("%Y%m%d")
    tm = b.get("ko_exec_tm")
    if not tm:
        return None
    try:
        local = datetime.strptime(str(day)+str(tm).zfill(6), "%Y%m%d%H%M%S").replace(tzinfo=ZoneInfo("Asia/Seoul"))
    except ValueError:
        return None
    value = local.astimezone(timezone.utc)
    # Book messages lack a date; infer nearest calendar date around receipt midnight.
    if not b.get("ko_trd_dt"):
        value = min((value+timedelta(days=d) for d in (-1, 0, 1)), key=lambda d: abs((receipt-d).total_seconds()))
    return value


def analyze_live(out, calls, bars):
    path = out / "websocket_market.jsonl"
    if not path.exists():
        return {"status": "NOT_VERIFIED", "products": {}, "bar_alignment": []}
    obs = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    sessions = json.loads((out / "websocket_sessions.json").read_text(encoding="utf-8"))
    by_sym = defaultdict(list)
    for row in obs:
        by_sym[row["message"]["body"].get("sym")].append(row)
    products, alignments = {}, []
    for sym, rows in by_sym.items():
        trades = [r for r in rows if r["message"]["header"]["action_code"] == "FA"]
        books = [r for r in rows if r["message"]["header"]["action_code"] == "FB"]
        prices = [float(r["message"]["body"]["last_pric"]) for r in trades if r["message"]["body"].get("last_pric")]
        delays = [(utc(r["received_at"])-ws_time(r)).total_seconds() for r in rows if ws_time(r)]
        intervals = [(utc(b["received_at"])-utc(a["received_at"])).total_seconds() for a,b in zip(rows, rows[1:]) if a["cycle"] == b["cycle"]]
        spreads = [float(r["message"]["body"]["ask_pric_1"])-float(r["message"]["body"]["bid_pric_1"]) for r in books]
        last_rest = next((c for c in reversed(calls) if c["label"] == f"post_ws_quote:{sym}"), None)
        rest = (response_rows(last_rest["response"]) or [{}])[0] if last_rest else {}
        products[sym] = {"trade_messages": len(trades), "book_messages": len(books), "price_changes": sum(a!=b for a,b in zip(prices, prices[1:])),
                         "distinct_prices": len(set(prices)), "nonpositive_prices": sum(p<=0 for p in prices),
                         "crossed_books": sum(s<0 for s in spreads), "median_spread": statistics.median(spreads) if spreads else None,
                         "first_received_at": rows[0]["received_at"], "last_received_at": rows[-1]["received_at"],
                         "median_interval_seconds": statistics.median(intervals) if intervals else None,
                         "max_interval_seconds_within_session": max(intervals) if intervals else None,
                         "median_receipt_minus_korean_feed_time_seconds": statistics.median(delays) if delays else None,
                         "p95_receipt_minus_korean_feed_time_seconds": quantile(delays,.95),
                         "latency_limit": "Korean timestamp has one-second resolution; host NTP not verified; not exchange-to-client latency",
                         "loss_status": "NOT_VERIFIED; reconnect gaps not replayed; seq_no is not proven globally monotonic",
                         "last_ws_price": prices[-1] if prices else None, "post_ws_rest_price": rest.get("occurs1_last_pric"),
                         "rest_comparison": "ASYNCHRONOUS_SNAPSHOTS_NOT_EXACT_SIMULTANEOUS", "cycles_with_trades": sorted({r["cycle"] for r in trades})}
        groups = defaultdict(list)
        for r in trades:
            t = ws_time(r)
            if t:
                groups[(r["cycle"], t.replace(second=0, microsecond=0))].append(r)
        for (cycle, minute), ts in groups.items():
            session = next(s for s in sessions["sessions"] if s["cycle"] == cycle)
            if not (utc(session["first_market_at"]) < minute and utc(session["ended_at"]) > minute+timedelta(minutes=1)):
                continue
            ps = [float(r["message"]["body"]["last_pric"]) for r in ts]
            # Repeated snapshots must not be counted as proof of complete tick coverage.
            observed = [ps[0], max(ps), min(ps), ps[-1]]
            result = {"symbol": sym, "minute_utc": minute.isoformat(), "cycle": cycle, "trade_messages": len(ts), "ws_ohlc": observed}
            for shift, name in ((0,"start_label"),(1,"end_label")):
                b = next((b for b in bars if b["symbol"]==sym and b["timestamp_utc"] and utc(b["timestamp_utc"]) == minute+timedelta(minutes=shift)), None)
                expected = [b[k] for k in ("open","high","low","close")] if b else None
                result[name+"_ohlc"] = expected
                result[name+"_matches"] = bool(expected and all(abs(a-b)<1e-8 for a,b in zip(observed,expected)))
            alignments.append(result)
        evidence = [r for r in alignments if r["symbol"]==sym and r["start_label_matches"] and not r["end_label_matches"]]
        products[sym]["bar_label_status"] = "EMPIRICAL_START_KST" if len(evidence)>=1 else "NOT_VERIFIED"
        products[sym]["bar_label_independent_full_minutes"] = len(evidence)
    return {"status": "ACTUAL_UPDATES_RECEIVED" if obs else "NO_MARKET_DATA", "market_messages": len(obs),
            "sessions": sessions["sessions"], "products": products, "bar_alignment": alignments,
            "event_1600_test": "PENDING_LIVE_TEST"}


def canonical_bars(calls):
    observations = []
    for c in calls:
        if c["path"] != "/trade/v1/overseas/chart-minute":
            continue
        req = c["request"]
        if str(req.get('dcnt','1'))!='1':
            continue
        sym = req.get("sym", "")
        product = next((p for p in ("M6B","6B","MGC") if sym.startswith(p)), "UNKNOWN")
        for row in response_rows(c.get("response", {})):
            observations.append(parse_bar(row, {"probe_id": c["id"], "product": product, "symbol": sym,
                         "series_type": "continuous_requested_unverified" if req.get("cidx_yn")=="1" else "contract",
                         "requested_date": req.get("inq_strt_dt", "")}, c["received_at"]))
    grouped = defaultdict(list)
    for b in observations:
        if b["series_type"] == "contract":
            grouped[(b["symbol"], b["timestamp_utc"])].append(b)
    canonical, conflicts = [], []
    for key, bs in grouped.items():
        completed = [b for b in bs if b["timestamp_utc"] and utc(b["timestamp_utc"])+timedelta(minutes=1) <= utc(b["captured_at"])]
        versions = {tuple(b[k] for k in ("open","high","low","close","volume")) for b in completed}
        if len(versions)>1:
            conflicts.append({"symbol":key[0], "timestamp_utc":key[1], "versions":len(versions), "probe_ids":[b["probe_id"] for b in completed]})
        b = max(completed or bs, key=lambda b:b["captured_at"]).copy()
        b["closed_at_capture"] = bool(completed)
        b["closed_version_conflict"] = len(versions)>1
        canonical.append(b)
    canonical.sort(key=lambda b:(b["symbol"],b["timestamp_utc"]))
    return observations, canonical, conflicts


def window_coverage(bars, release, label_verified):
    t0 = utc(release)
    expected = [t0 + timedelta(minutes=i) for i in range(-30,60)]
    good = {utc(b["timestamp_utc"]):b for b in bars if b["timestamp_utc"] and valid_ohlc(b) and b.get("closed_at_capture") and not b.get("closed_version_conflict")}
    count = sum(t in good for t in expected)
    result = {"expected_bars":90, "received_bars":count, "coverage_pct":round(count/90*100,4),
              "missing_bars":90-count, "zero_volume_bars":sum(good[t].get("volume")==0 for t in expected if t in good),
              "pre_30m":sum(t0+timedelta(minutes=i) in good for i in range(-30,0)),
              "post_0_3m":sum(t0+timedelta(minutes=i) in good for i in range(0,3)),
              "post_3_10m":sum(t0+timedelta(minutes=i) in good for i in range(3,10)),
              "post_10_30m":sum(t0+timedelta(minutes=i) in good for i in range(10,30)),
              "post_30_60m":sum(t0+timedelta(minutes=i) in good for i in range(30,60)),
              "bar_label_verified":label_verified, "metrics_status":"NOT_COMPUTABLE", "metrics":{}}
    if not label_verified:
        result["exclusion_reason"] = "BAR_LABEL_NOT_VERIFIED"
        return result
    if count/90 < .95:
        result["exclusion_reason"] = "COVERAGE_BELOW_95_PERCENT"
        return result
    # No filling: need every price used by a metric. Feature bars finish before t0.
    required = list(range(-30,3)) + [7,17,29,32,59]
    if any(t0+timedelta(minutes=i) not in good for i in required):
        result["exclusion_reason"] = "MISSING_METRIC_INPUT"
        return result
    b = lambda i: good[t0+timedelta(minutes=i)]
    base, p3 = b(-1)["close"], b(2)["close"]
    shock = p3-base
    pre_returns = [math.log(b(i)["close"]/b(i-1)["close"]) for i in range(-29,0)]
    metrics = {"pre_volatility_log_return_std":statistics.stdev(pre_returns),
               "first_3m_return":p3/base-1, "return_after_3m_for_5m":b(7)["close"]/p3-1,
               "return_after_3m_for_15m":b(17)["close"]/p3-1, "return_after_3m_for_30m":b(32)["close"]/p3-1,
               "initial_3m_max_abs_price_move":max(abs(b(i)[k]-base) for i in range(3) for k in ("high","low")),
               "persistence_at_30m":(b(29)["close"]-base)/shock if shock else None,
               "reversal_at_30m":1-(b(29)["close"]-base)/shock if shock else None}
    result.update(metrics_status="COMPUTABLE", metrics=metrics, exclusion_reason="")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,default=RESULTS)
    args=parser.parse_args()
    out=args.out
    p=out/"nh_api_probe.json"
    calls=json.loads(p.read_text(encoding="utf-8")).get("calls",[]) if p.exists() else []
    observations,bars,conflicts=canonical_bars(calls)
    live=analyze_live(out,calls,bars)
    dump(out/"websocket_analysis.json",live)
    # Never infer M6B bar semantics from MGC or 6B without symbol-specific evidence.
    for b in bars:
        verified=live.get("products",{}).get(b["symbol"],{}).get("bar_label_status")=="EMPIRICAL_START_KST"
        b["timezone_status"]="EMPIRICAL_KST_TO_UTC" if verified else "KST_HYPOTHESIS_REQUIRES_LIVE_CHECK"
        b["bar_label_status"]="START_EMPIRICALLY_VERIFIED" if verified else "NOT_VERIFIED"
    csv_write(out/"sample_observations.csv",observations,BAR_FIELDS)
    csv_write(out/"sample_1min.csv",bars,BAR_FIELDS+["closed_at_capture","closed_version_conflict"])
    dump(out/"closed_bar_conflicts.json",conflicts)
    coverage=[]
    for c in calls:
        if c["path"]!="/trade/v1/overseas/chart-minute":
            continue
        req,d=c["request"],c.get("response",{})
        rows=response_rows(d)
        rawtimes=[str(r.get("occurs1_ref_dt",""))+str(r.get("occurs1_exch_tm","")).zfill(6) for r in rows]
        lo=req["inq_strt_dt"]+req["strt_tm"]; hi=req["inq_ed_dt"]+req["ed_tm"]
        inside=sum(lo<=t<=hi for t in rawtimes)
        status=response_status(d,c)
        if rows and inside!=len(rows):
            status="PARTIAL_OUTSIDE_REQUEST_RANGE" if inside else "OUTSIDE_REQUEST_RANGE"
        coverage.append({"probe_id":c["id"],"label":c["label"],"symbol":req["sym"],"series_type":"contract" if req["cidx_yn"]=="0" else "continuous_requested_unverified",
                         "requested_start":lo,"requested_end":hi,"requested_count":req["req_qty"],"received_count":len(rows),
                         "inside_requested_range":inside,"first_raw":min(rawtimes) if rows else "","last_raw":max(rawtimes) if rows else "",
                         "status":status,"http_status":c.get("http_status"),"error_code":d.get("errorCode",""),"nxt_key":d.get("nxt_key",""),
                         "elapsed_ms":c["elapsed_ms"],"duplicate_count":len(rawtimes)-len(set(rawtimes)),"raw_sha256":digest(rows)})
    if coverage:
        csv_write(out/"historical_coverage.csv",coverage,list(coverage[0]))
    events=load_csv(out/"economic_events.csv") if (out/"economic_events.csv").exists() else []
    event_rows=[]
    for e in events:
        if e["event_type"] not in ("CPI","RETAIL_SALES"):
            continue
        for symbol in sorted({b["symbol"] for b in bars}):
            bs=[b for b in bars if b["symbol"]==symbol]
            label=live.get("products",{}).get(symbol,{}).get("bar_label_status")=="EMPIRICAL_START_KST"
            row={"event_id":e["event_id"],"event_type":e["event_type"],"release_datetime_utc":e["release_datetime_utc"],"symbol":symbol,
                 "simultaneous_release":e["simultaneous_release"],**window_coverage(bs,e["release_datetime_utc"],label)}
            if utc(e["release_datetime_utc"])>utc(now()):
                row["exclusion_reason"]="PENDING_LIVE_TEST"
            row["historical_contract_mapping"]="CURRENT_CONTRACT_ONLY_NOT_PROVEN_ACTIVE_AT_EVENT"
            row["research_eligible"]=False # Historical active/liquid contract selection has not been evidenced.
            row["metrics"]=json.dumps(row["metrics"],sort_keys=True)
            event_rows.append(row)
    fields=list(event_rows[0]) if event_rows else ["event_id","symbol","coverage_pct","exclusion_reason"]
    csv_write(out/"event_window_coverage.csv",event_rows,fields)
    csv_write(out/"excluded_events.csv",[r for r in event_rows if not r["research_eligible"]],fields)
    controls=[]
    event_dates={utc(e["release_datetime_utc"]).astimezone(ZoneInfo("Asia/Seoul")).date() for e in events}
    # Candidate non-target-announcement dates, not proof that all macro calendars were empty.
    for symbol in sorted({b["symbol"] for b in bars}):
        bs=[b for b in bars if b["symbol"]==symbol]
        dates=sorted({utc(b["timestamp_utc"]).astimezone(ZoneInfo("Asia/Seoul")).date() for b in bs if b["timestamp_utc"]})
        for day in dates:
            if day in event_dates or day.weekday()>=5:
                continue
            for hour in (15,16,17,20):
                t=datetime(day.year,day.month,day.day,hour,tzinfo=ZoneInfo("Asia/Seoul"))
                cov=window_coverage(bs,t.isoformat(),live.get("products",{}).get(symbol,{}).get("bar_label_status")=="EMPIRICAL_START_KST")
                controls.append({"symbol":symbol,"kst_date":day.isoformat(),"kst_hour":hour,"coverage_pct":cov["coverage_pct"],"received_bars":cov["received_bars"],
                                 "label_status":cov["bar_label_verified"],"control_status":"CANDIDATE_ONLY_OTHER_EVENTS_AND_HOLIDAYS_NOT_FULLY_SCREENED"})
    csv_write(out/"non_event_coverage.csv",controls,["symbol","kst_date","kst_hour","coverage_pct","received_bars","label_status","control_status"])
    product_quality={}
    for symbol in sorted({b["symbol"] for b in bars}):
        bs=[b for b in bars if b["symbol"]==symbol]
        product_quality[symbol]={"unique_bars":len(bs),"first_utc":min(b["timestamp_utc"] for b in bs),"last_utc":max(b["timestamp_utc"] for b in bs),
                                 "invalid_ohlc":sum(not valid_ohlc(b) for b in bs),"zero_volume":sum(b["volume"]==0 for b in bs),
                                 "missing_volume":sum(b["volume"] is None for b in bs),"closed_version_conflicts":sum(b["closed_version_conflict"] for b in bs),
                                 "incomplete_at_last_capture":sum(not b["closed_at_capture"] for b in bs)}
    status={"generated_at":now(),"research_as_of":"2026-11-17", "execution_may_span_kst_midnight":True,
            "nh_http_calls":len(calls),"nh_http_statuses":dict(Counter(str(c.get("http_status")) for c in calls)),
            "raw_bar_observations":len(observations),"unique_contract_bars":len(bars),"quality_by_symbol":product_quality,
            "historical_request_range_failures":sum(r["status"] in ("OUTSIDE_REQUEST_RANGE","PARTIAL_OUTSIDE_REQUEST_RANGE") for r in coverage),
            "historical_target_events":sum(e["event_type"] in ("CPI","RETAIL_SALES") and utc(e["release_datetime_utc"])<=utc(now()) for e in events),
            "official_actual_values":sum(bool(e.get("actual_value")) for e in events),
            "verified_pre_release_consensus":sum(bool(e.get("consensus_before_release")) for e in events),
            "event_symbol_windows_95pct":sum(float(r["coverage_pct"])>=95 for r in event_rows),
            "independent_events_95pct":len({r["release_datetime_utc"] for r in event_rows if float(r["coverage_pct"])>=95}),
            "research_eligible_independent_events":0,
            "level_1":"PASS" if bars and any(e.get("actual_value") for e in events) and any(v.get("bar_label_status")=="EMPIRICAL_START_KST" for v in live.get("products",{}).values()) else "PARTIAL",
            "level_2":"NOT_MET", "level_3":"NOT_MET", "price_reaction_verdict":"CONDITIONAL_GO_FORWARD_DATA_COLLECTION_ONLY",
            "macro_surprise_verdict":"NO_GO_CURRENT_DATA", "order_execution":"NOT_PERFORMED",
            "future_release_live_test":"PENDING_LIVE_TEST", "provider_retention_maximum":"NOT_VERIFIED"}
    dump(out/"validation_summary.json",status)
    print(json.dumps(status,ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
