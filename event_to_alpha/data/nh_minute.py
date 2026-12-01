"""NH domestic 1-minute history: probe the real retention range, then collect what exists (READ-ONLY path).

Uses the v1 read-only client (futures_alpha_graph NHReadOnly, no order path). Request = week02/run.py format:
  {"sym", "nght_tp":"1" (day), "dcnt":"1", "inq_strt_dt", "inq_ed_dt", "strt_tm", "ed_tm", "req_qty":"9999",
   "cidx_yn":"0", "fut_cidx_exp_mod":"0", "nxt_key":"99999999"}
Each probe records requested date/contract vs returned dates/times/contract and classifies the outcome:
  OK · EMPTY (200, 0 rows) · DATE_IGNORED (rows, but not on the requested date) · EXPIRED_OR_UNKNOWN_SYMBOL (4xx code) ·
  AUTH_ERROR (401/403) · ERROR. A single empty answer is reported for that (date, contract) only.

python -m event_to_alpha.data.nh_minute probe       # KTB10 at ~1w/1m/3m/1y + 4 products
python -m event_to_alpha.data.nh_minute collect     # all KR trading days back to the oldest OK date, 4 products
"""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timedelta, timezone

import pandas as pd

from event_to_alpha import config as C

KST = timezone(timedelta(hours=9))
RAW = C.DATA / "nh_minute"
MONTH = {1: "1", 2: "2", 3: "3", 4: "4", 5: "5", 6: "6", 7: "7", 8: "8", 9: "9", 10: "A", 11: "B", 12: "C"}
PCODE = {"MINI_KOSPI200": "05", "KTB3": "65", "KTB10": "67", "USDKRW": "75"}


def nh_symbol(asset: str, expiry_ym: str) -> str:
    """NH/KRX standard short code: A + product(2) + year digit + month code + 000 (e.g. KTB10 2026-12 -> A676C000)."""
    y, m = int(expiry_ym[:4]), int(expiry_ym[4:6])
    return f"A{PCODE[asset]}{y % 10}{MONTH[m]}000"


def client():
    from event_to_alpha.nh.readiness import _env
    _env()
    from futures_alpha_graph.connectors.nh_readonly import NHReadOnly
    c = NHReadOnly("domestic", cache=False, min_interval=0.35)
    c.authenticate()
    return c


def fetch(c, sym: str, day: str, strt="084500", ed="154500") -> tuple[str, dict, list[dict]]:
    body = {"sym": sym, "nght_tp": "1", "dcnt": "1", "inq_strt_dt": day, "inq_ed_dt": day, "strt_tm": strt, "ed_tm": ed,
            "req_qty": "9999", "cidx_yn": "0", "fut_cidx_exp_mod": "0", "nxt_key": "99999999"}
    try:
        d = c.call("chart-minute", body, use_cache=False)
    except Exception as e:  # noqa: BLE001
        msg = str(e)
        kind = "AUTH_ERROR" if ("HTTP 401" in msg or "HTTP 403" in msg) else ("EXPIRED_OR_UNKNOWN_SYMBOL" if "HTTP 400" in msg else "ERROR")
        return kind, {"error": msg[:160], "request": body}, []
    rows = c.rows(d)
    (RAW / "raw").mkdir(parents=True, exist_ok=True)
    (RAW / "raw" / f"{sym}_{day}_{strt}_{ed}.json").write_text(json.dumps({"request": body, "response": d, "collected_at": datetime.now(KST).isoformat()},
                                                                      ensure_ascii=False), encoding="utf-8")
    return "OK" if rows else "EMPTY", {"sym_returned": d.get("sym"), "nxt_key": d.get("nxt_key"), "request": body}, rows


def bars(rows: list[dict]) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame()
    f = pd.DataFrame([{"date": r.get("occurs1_ref_dt"), "time": str(r.get("occurs1_exch_tm") or "").zfill(6)[:6],
                       "open": r.get("occurs1_open_pric"), "high": r.get("occurs1_high_pric"), "low": r.get("occurs1_low_pric"),
                       "close": r.get("occurs1_close_pric"), "cum_volume": r.get("occurs1_cum_trd_qty")} for r in rows])
    for k in ("open", "high", "low", "close", "cum_volume"):
        f[k] = pd.to_numeric(f[k], errors="coerce")
    return f.sort_values(["date", "time"]).reset_index(drop=True)


def classify(kind, meta, b: pd.DataFrame, sym, day) -> dict:
    rec = {"requested_date": day, "requested_symbol": sym, "outcome": kind, **{k: meta.get(k) for k in ("sym_returned", "error")}}
    if not b.empty:
        dates = sorted(b.date.astype(str).unique())
        rec.update({"rows": len(b), "returned_dates": dates, "first_time": b.time.iloc[0], "last_time": b.time.iloc[-1],
                    "has_0904_0907": bool(b[(b.date.astype(str) == day) & b.time.between("090400", "090700")].shape[0] > 0),
                    "has_1538_1542": bool(b[(b.date.astype(str) == day) & b.time.between("153800", "154200")].shape[0] > 0),
                    "symbol_matches": (meta.get("sym_returned") in (None, "", sym))})
        if day not in dates:
            rec["outcome"] = "DATE_IGNORED"
    return rec


def probe() -> dict:
    p = pd.read_parquet(C.DATA / "MARKET_PANEL.parquet")
    c = client()
    out = []
    today = datetime.now(KST)
    for asset in ["KTB10", "KTB3", "MINI_KOSPI200", "USDKRW"]:
        k = p[p.asset == asset].set_index("date")
        targets = [("1w", 7), ("1m", 30), ("3m", 91), ("1y", 365)] if asset == "KTB10" else [("1w", 7), ("3m", 91), ("1y", 365)]
        for lab, back in targets:
            d = k.index[k.index <= pd.Timestamp((today - timedelta(days=back)).date())].max()
            r = k.loc[d]
            syms = [nh_symbol(asset, r.expiry_ym)]
            if str(r.contract_id) not in syms:
                syms.append(str(r.contract_id))
            for s in syms:
                kind, meta, rows = fetch(c, s, d.strftime("%Y%m%d"))
                rec = classify(kind, meta, bars(rows), s, d.strftime("%Y%m%d"))
                rec.update({"asset": asset, "horizon": lab, "panel_contract": r.contract_id, "expiry_ym": r.expiry_ym})
                out.append(rec)
                print(asset, lab, d.date(), s, rec["outcome"], rec.get("rows"), rec.get("returned_dates"), rec.get("first_time"), rec.get("last_time"), flush=True)
    res = {"probed_at": today.isoformat(timespec="seconds"), "request_format": "week02/run.py domestic chart-minute (dcnt=1, nght_tp=1)",
           "probes": out, "calls": [c_.__dict__ for c_ in c.calls]}
    C.write_json(RAW / "probe.json", res)
    pd.DataFrame(out).to_csv(C.OUT / "NH_MINUTE_RANGE_PROBE.csv", index=False)
    return res


def collect(since: str, assets=None) -> dict:
    """Every KR trading day from `since` with the panel's MAIN contract of that day (as traded then)."""
    p = pd.read_parquet(C.DATA / "MARKET_PANEL.parquet")
    c = client()
    log = []
    for asset in (assets or ["KTB10", "KTB3", "MINI_KOSPI200", "USDKRW"]):
        k = p[(p.asset == asset) & (p.date >= since)]
        for _, r in k.iterrows():
            day = r.date.strftime("%Y%m%d")
            sym = nh_symbol(asset, r.expiry_ym)
            out = RAW / "bars" / asset / f"{day}.parquet"
            if out.exists():
                continue
            kind, meta, rows = fetch(c, sym, day)
            b = bars(rows)
            if not b.empty:
                b = b[b.date.astype(str) == day]
                b["symbol"] = sym
                b["asset"] = asset
                out.parent.mkdir(parents=True, exist_ok=True)
                b.to_parquet(out, index=False)
            log.append({"asset": asset, "date": day, "symbol": sym, "outcome": kind if not (not b.empty and day not in set(b.date.astype(str))) else "DATE_IGNORED",
                        "rows": len(b)})
    C.write_json(RAW / "collect_log.json", log)
    return {"requests": len(log), "ok": sum(1 for x in log if x["rows"] > 0)}


if __name__ == "__main__":
    if sys.argv[1] == "probe":
        probe()
    else:
        print(collect(sys.argv[2] if len(sys.argv) > 2 else "2026-09-01"))
