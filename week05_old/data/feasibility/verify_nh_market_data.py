"""Week05 DEMO market-data probes; no order routes, no token cache."""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from datetime import date, datetime, timedelta, timezone
import gzip
import json
import logging
from pathlib import Path
import statistics
import time
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import requests

from .common import RESULTS, DemoClient, csv_write, digest, dump, now, redact, response_rows, response_status

P = "/trade/v1/overseas/"
PRODUCTS = ("M6B", "6B", "MGC")
MASTER_URL = "https://apidev.futures.co.kr/guide/master/cme_fut.mst.gz"
INSTRUMENT_FIELDS = ["product", "symbol", "exchange", "name", "month", "front_flag", "tick_size", "tick_value",
                     "master_status", "quote_status", "last", "quote_biz_date", "quote_time", "volume",
                     "bid_status", "bid", "ask", "orderable_status", "new_buy_qty", "new_sell_qty", "evidence"]


def master(out):
    rec = {"url": MASTER_URL, "captured_at": now()}
    rows = []
    try:
        r = requests.get(MASTER_URL, timeout=(6, 20), allow_redirects=False)
        rec["http_status"] = r.status_code
        if r.status_code == 200:
            raw = gzip.decompress(r.content)
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                text = raw.decode("cp949")
            rec["sha256"] = digest(text)
            rec["total_rows"] = len(text.splitlines())
            for line in text.splitlines():
                p = [v.strip() for v in line.split(";")]
                if len(p) > 18 and p[14] in PRODUCTS:
                    rows.append(dict(product=p[14], symbol=p[0], exchange=p[2], name=p[3], month=p[15],
                                     front_flag=p[12], tick_size=p[10], tick_value=p[18], master_status="PASS",
                                     raw_fields=p))
    except (requests.RequestException, OSError, UnicodeError) as e:
        rec["error_type"] = type(e).__name__
    rec["matched_rows"] = rows
    dump(out / "master_evidence.json", rec)
    return rows


def reference(client, name, group):
    rows, key = [], ""
    for page in range(3):
        body = dict(nxt_key=key, fut_opt_div_cd="F", prd_grp_cd=group, exch_cd="CME", cur_cd="", prd_cd="", prd_nm="")
        if name == "product-detail":
            body["sett_cd"] = ""
        d, _ = client.call(P + name, body, label=f"{name}:{group}:{page}")
        rows.extend(response_rows(d))
        new = str(d.get("nxt_key") or "").strip()
        if not new or new == key or set(new) == {"9"}:
            break
        key = new
    return rows


def instruments(client):
    rows = master(client.out)
    refs = {}
    for name in ("product-detail", "market-operations"):
        refs[name] = reference(client, name, "FG2") + reference(client, name, "FG4")
    dump(client.out / "product_reference.json", refs)
    picks = []
    for product in PRODUCTS:
        candidates = [r for r in rows if r["product"] == product]
        if not candidates:
            picks.append({"product": product, "master_status": "NOT_FOUND"})
            continue
        front = next((r for r in candidates if r["front_flag"] == "1"), min(candidates, key=lambda r: r["month"]))
        row = {k: v for k, v in front.items() if k != "raw_fields"}
        sym, exch = row["symbol"], row["exchange"]
        d, rec = client.call(P + "price", {"Iccurs1": [{"iccurs1_exch_cd": exch, "iccurs1_sym": sym}]}, label=f"quote:{sym}")
        q = (response_rows(d) or [{}])[0]
        row.update(quote_status=response_status(d, rec), last=q.get("occurs1_last_pric"),
                   quote_biz_date=q.get("occurs1_biz_dt"), quote_time=q.get("occurs1_trd_tm"), volume=q.get("occurs1_cum_trd_qty"))
        b, br = client.call(P + "bid-price", {"exch_cd": exch, "sym": sym}, label=f"bid:{sym}")
        row.update(bid_status="PASS" if br["http_status"] == 200 and not b.get("errorCode") else "API_ERROR",
                   bid=b.get("bid_pric_1"), ask=b.get("ask_pric_1"))
        d, rec = client.call(P + "orderable-quantity", {"sym": sym, "glb_ord_tp_cd": "1", "ord_pric": "0", "stop_pric": ""}, label=f"orderable_query_only:{sym}")
        row.update(orderable_status="PASS" if rec["http_status"] == 200 and not d.get("errorCode") else "API_ERROR",
                   new_buy_qty=d.get("new_buy_ord_psb_qty"), new_sell_qty=d.get("new_sel_ord_psb_qty"), evidence="nh_api_probe.json")
        picks.append(row)
    csv_write(client.out / "instruments.csv", picks, INSTRUMENT_FIELDS)
    dump(client.out / "selected_instruments.json", picks)
    return picks


def chart_body(sym, exch, day, *, qty=12, start="150000", end="180000", key="99999999", continuous="0"):
    return dict(exch_cd=exch, sym=sym, inq_strt_dt=day.strftime("%Y%m%d"), inq_ed_dt=day.strftime("%Y%m%d"),
                strt_tm=start, ed_tm=end, req_qty=str(qty), dcnt="1", cidx_yn=continuous, nxt_key=key)


def candidate_contract(product, day):
    """A query candidate, NOT evidence of historical listing or active liquidity."""
    months = [2, 4, 6, 8, 10, 12] if product == "MGC" else [3, 6, 9, 12]
    m = next((m for m in months if m > day.month or (m == day.month and day.day < 10)), None)
    year = day.year if m else day.year + 1
    m = m or months[0]
    return f"{product}{'FGHJKMNQUVXZ'[m-1]}{year % 100:02d}"


BAR_FIELDS = ["probe_id", "product", "symbol", "series_type", "requested_date", "raw_date", "raw_time", "business_date",
              "timestamp_utc", "timezone_status", "bar_label_status", "open", "high", "low", "close", "volume", "captured_at"]
COVER_FIELDS = ["probe_id", "product", "symbol", "symbol_basis", "series_type", "lookback_days", "requested_date",
                "requested_start", "requested_end", "requested_count", "received_count", "status", "first_raw", "last_raw",
                "nxt_key", "elapsed_ms", "duplicates", "invalid_ohlc", "zero_volume", "raw_sha256", "repeat_matches", "http_status"]


def parse_bar(r, meta, captured):
    raw_date, raw_time = str(r.get("occurs1_ref_dt", "")), str(r.get("occurs1_exch_tm", "")).zfill(6)
    try:
        dt = datetime.strptime(raw_date + raw_time, "%Y%m%d%H%M%S").replace(tzinfo=ZoneInfo("Asia/Seoul"))
        utc = dt.astimezone(timezone.utc).isoformat()
    except ValueError:
        utc = ""
    out = {**meta, "raw_date": raw_date, "raw_time": raw_time, "business_date": r.get("occurs1_glb_biz_dt", ""),
           "timestamp_utc": utc, "timezone_status": "KST_HYPOTHESIS_REQUIRES_LIVE_CHECK", "bar_label_status": "NOT_VERIFIED",
           "captured_at": captured}
    for f in ("open", "high", "low", "close"):
        try:
            out[f] = float(r.get(f"occurs1_{f}_pric"))
        except (TypeError, ValueError):
            out[f] = None
    try:
        out["volume"] = float(r.get("occurs1_cum_trd_qty"))
    except (TypeError, ValueError):
        out["volume"] = None
    return out


def valid_ohlc(b):
    import math
    ps = [b.get(k) for k in ("open", "high", "low", "close")]
    return all(isinstance(p, (float, int)) and math.isfinite(p) and p > 0 for p in ps) and b["low"] <= min(b["open"], b["close"]) <= max(b["open"], b["close"]) <= b["high"]


def historical(client, picks, as_of):
    coverage, bars = [], []

    def probe(product, sym, day, label, basis, *, qty=12, start="150000", end="180000", key="99999999", continuous="0"):
        body = chart_body(sym, "FCME", day, qty=qty, start=start, end=end, key=key, continuous=continuous)
        d, rec = client.call(P + "chart-minute", body, label=label)
        rows = response_rows(d)
        series = "continuous_requested_unverified" if continuous == "1" else "contract"
        bs = [parse_bar(r, {"probe_id": rec["id"], "product": product, "symbol": sym, "series_type": series,
                           "requested_date": day.isoformat()}, rec["received_at"]) for r in rows]
        times = sorted(b["raw_date"] + b["raw_time"] for b in bs)
        c = dict(probe_id=rec["id"], product=product, symbol=sym, symbol_basis=basis, series_type=series,
                 lookback_days=(as_of - day).days, requested_date=day.isoformat(), requested_start=start, requested_end=end,
                 requested_count=qty, received_count=len(rows), status=response_status(d, rec), first_raw=times[0] if times else "",
                 last_raw=times[-1] if times else "", nxt_key=d.get("nxt_key"), elapsed_ms=rec["elapsed_ms"],
                 duplicates=len(times)-len(set(times)), invalid_ohlc=sum(not valid_ohlc(b) for b in bs),
                 zero_volume=sum(b["volume"] == 0 for b in bs), raw_sha256=digest(rows), http_status=rec["http_status"])
        coverage.append(c)
        bars.extend(bs)
        csv_write(client.out / "historical_coverage.csv", coverage, COVER_FIELDS)
        csv_write(client.out / "sample_1min.csv", bars, BAR_FIELDS)
        return d, c

    for pick in picks:
        if not pick.get("symbol"):
            continue
        product, active = pick["product"], pick["symbol"]
        for days in (1, 7, 30, 90, 180, 365, 730):
            day = as_of - timedelta(days=days)
            while day.weekday() >= 5:
                day -= timedelta(days=1)
            probe(product, active, day, f"history:{active}:{days}d", "current_master")
            old = candidate_contract(product, day)
            if old != active:
                probe(product, old, day, f"history_expired_candidate:{old}:{days}d", "calendar_candidate_not_active_proof")
        day = as_of - timedelta(days=1)
        while day.weekday() >= 5:
            day -= timedelta(days=1)
        d, original = probe(product, active, day, f"repeat_1:{active}", "current_master", qty=20)
        _, repeated = probe(product, active, day, f"repeat_2:{active}", "current_master", qty=20)
        repeated["repeat_matches"] = original["raw_sha256"] == repeated["raw_sha256"]
        key = str(d.get("nxt_key") or "")
        if key and set(key) != {"9"}:
            probe(product, active, day, f"pagination:{active}", "current_master", qty=20, key=key)
        probe(product, active, day, f"page_limit:{active}", "current_master", qty=9999, start="000000", end="235959")
    if picks:
        active = next((x for x in picks if x["product"] == "6B" and x.get("symbol")), None)
        if active:
            probe("6B", active["symbol"], as_of-timedelta(days=7), "continuous_flag_probe", "current_master", continuous="1")
    csv_write(client.out / "historical_coverage.csv", coverage, COVER_FIELDS)


def bounded_backfill(client, picks, as_of, max_pages):
    """Follow server cursors only. A cap is not a provider retention limit."""
    summaries = []
    for pick in picks:
        if not pick.get("symbol"):
            continue
        sym, product = pick["symbol"], pick["product"]
        key, seen, total = "99999999", set(), 0
        target = "20261021140000" if product == "M6B" else "20261116140000"
        limit = max_pages if product == "M6B" else min(max_pages, 8)
        status, oldest = "PAGE_BUDGET_REACHED", ""
        for page in range(limit):
            d, rec = client.call(P + "chart-minute", chart_body(sym, pick["exchange"], date(2024, 11, 15),
                                 qty=20, start="000000", end="235959", key=key), label=f"backfill:{sym}:{page}")
            rows = response_rows(d)
            total += len(rows)
            if rows:
                oldest = min(str(r.get("occurs1_ref_dt", "")) + str(r.get("occurs1_exch_tm", "")) for r in rows)
            new = str(d.get("nxt_key") or "").strip()
            if not rows:
                status = response_status(d, rec)
                break
            if oldest <= target:
                status = "TARGET_REACHED"
                break
            if not new or set(new) == {"9"}:
                status = "SERVER_CURSOR_END"
                break
            if new in seen or new == key:
                status = "REPEATING_CURSOR"
                break
            seen.add(new)
            key = new
        summaries.append({"product": product, "symbol": sym, "pages": page + 1, "rows": total,
                          "oldest_raw": oldest, "stop_reason": status, "target_raw": target,
                          "max_retention": "NOT_VERIFIED"})
        dump(client.out / "backfill_summary.json", summaries)


async def live(client, picks, seconds, reconnect):
    import websockets
    logger = logging.Logger("week05_old.private_ws", level=logging.CRITICAL + 1)
    logger.addHandler(logging.NullHandler())
    logger.propagate = False
    observations, controls, sessions = [], [], []
    cycles = 2 if reconnect else 1
    for cycle in range(cycles):
        d, rec = client.call("/permission/v1/web-socket-key", method="GET", label=f"ws_key:{cycle}")
        if not d.get("access_key"):
            sessions.append({"cycle": cycle, "status": "KEY_FAILED"})
            break
        start, mono = now(), time.monotonic()
        session = {"cycle": cycle, "started_at": start}
        try:
            uri = "wss://apidemo.futures.co.kr/trade/ws-stream?" + urlencode({"access_key": d["access_key"]})
            # Existing backend/realtime/link.py: NH uses JSON pingpong, closes on RFC ping frames.
            async with websockets.connect(uri, open_timeout=10, close_timeout=3, logger=logger, max_size=1048576,
                                          ping_interval=None, ping_timeout=None) as ws:
                session["connected_at"] = now()
                await ws.send(json.dumps({"header": {"api_ver": "1", "action": "0"}, "body": {"action_code": "session_init", "session_token": client.token}}))
                subscribed = False
                deadline = time.monotonic() + seconds / cycles
                while time.monotonic() < deadline:
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=min(2.0, max(0.01, deadline - time.monotonic())))
                    except asyncio.TimeoutError:
                        continue
                    received = now()
                    try:
                        message = json.loads(raw)
                    except (ValueError, TypeError):
                        controls.append({"received_at": received, "parse_error": True})
                        continue
                    if message.get("code") == "pingpong":
                        await ws.send(json.dumps(message))
                        continue
                    code = (message.get("header") or {}).get("action_code")
                    if code in ("FA", "FB"):
                        observations.append({"received_at": received, "cycle": cycle, "message": redact(message, client.secrets)})
                        session.setdefault("first_market_at", received)
                        session.setdefault("first_market_delay_ms", round((time.monotonic()-mono)*1000, 2))
                    else:
                        controls.append({"received_at": received, "cycle": cycle, "message": redact(message, client.secrets)})
                    if not subscribed and message.get('code')=='INIT' and message.get('msg')=='INIT_SUCCESS':
                        # Same session-init protocol as Week04. Controls are retained to prove authentication.
                        for pick in picks:
                            if pick.get("symbol"):
                                for channel in ("FA", "FB"):
                                    await ws.send(json.dumps({"header": {"api_ver": "1", "action": "A"}, "body": {"action_code": channel, "action_sym": pick["symbol"]}}))
                                    await asyncio.sleep(0.15)
                        subscribed = True
                session["status"] = "MARKET_RECEIVED" if session.get("first_market_at") else "CONNECTED_NO_MARKET_DATA"
        except Exception as e:
            session.update(status="CONNECTION_FAILED", error_type=type(e).__name__)
        session["ended_at"] = now()
        sessions.append(session)
        dump(client.out / "websocket_sessions.json", {"sessions": sessions, "controls": controls,
             "event_1600_test": "PENDING_LIVE_TEST", "reconnect_type": "controlled_disconnect_resubscribe" if reconnect else "NOT_TESTED"})
        with (client.out / "websocket_market.jsonl").open("w", encoding="utf-8") as f:
            for row in observations:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
    for pick in picks:
        if pick.get("symbol"):
            client.call(P + "price", {"Iccurs1": [{"iccurs1_exch_cd": pick["exchange"], "iccurs1_sym": pick["symbol"]}]}, label=f"post_ws_quote:{pick['symbol']}")
            client.call(P + "chart-minute", chart_body(pick["symbol"], pick["exchange"], datetime.now(ZoneInfo("Asia/Seoul")).date(),
                        start="000000", end="235959", qty=5), label=f"post_ws_bar_alignment:{pick['symbol']}")
    print("WS observations:", len(observations), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=["instruments", "history", "live", "backfill"], default="instruments")
    parser.add_argument("--out", type=Path, default=RESULTS)
    parser.add_argument("--budget", type=int, default=120)
    parser.add_argument("--as-of", type=date.fromisoformat, default=date(2026, 11, 17))
    parser.add_argument("--seconds", type=float, default=130)
    parser.add_argument("--reconnect", action="store_true")
    parser.add_argument("--max-pages", type=int, default=20)
    args = parser.parse_args()
    client = DemoClient(args.out, budget=args.budget)
    auth = client.authenticate()
    if auth != "PASS":
        dump(args.out / "nh_status.json", {"status": auth, "checked_at": now()})
        print(auth)
        return
    if args.phase == "instruments":
        instruments(client)
    else:
        picks = json.loads((args.out / "selected_instruments.json").read_text(encoding="utf-8"))
        if args.phase == "history":
            historical(client, picks, args.as_of)
        elif args.phase == "backfill":
            if not 1 <= args.max_pages <= 30:
                parser.error("--max-pages must be between 1 and 30")
            bounded_backfill(client, picks, args.as_of, args.max_pages)
        elif args.phase == "live":
            if not 5 <= args.seconds <= 7200:
                parser.error("--seconds must be between 5 and 7200")
            asyncio.run(live(client, picks, args.seconds, args.reconnect))


if __name__ == "__main__":
    main()
