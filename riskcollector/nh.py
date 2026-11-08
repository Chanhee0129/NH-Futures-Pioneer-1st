"""Strictly read-only domestic DEMO adapter using the existing NH authentication."""
from __future__ import annotations

import time
from datetime import datetime, timedelta
from week02 import run
from .budget import Budget, scope_for
from .store import instant, timestamp, stable_id
from .normalize import KST, ingest_bars, ingest_quote, number

ALLOWED = frozenset({"price", "price-bid", "chart-minute", "chart-daily", "product-detail", "price-all-futures"})


class BudgetYield(Exception):
    pass


class QuietLog:
    def __init__(self, store):
        self.store, self.secrets = store, ()

    def emit(self, event, **values):
        self.store.secrets = tuple(dict.fromkeys((*self.store.secrets, *self.secrets)))
        self.store.put("nh_status", {"event": event, **values})


class ReadOnlyNH:
    def __init__(self, store, *, transport=None):
        self.store, self.budget = store, Budget(store)
        self.post = transport or run.post
        self.log = QuietLog(store)
        self.broker = run.DemoBroker(self.log, transport=self._auth_only)

    def _auth_only(self, path, payload, authorization=None):
        if path != run.TOKEN_PATH:
            raise ValueError("Collector authentication adapter rejects non-authentication requests")
        if not self.budget.reserve("auth", wait=True):
            raise BudgetYield()
        return self.post(path, payload, authorization)

    def connect(self):
        self.broker.connect()
        self.store.secrets = tuple(dict.fromkeys((*self.store.secrets, *self.log.secrets)))

    def query(self, name, payload, *, wait=False):
        if name not in ALLOWED:
            raise ValueError("Collector cannot call orders, cancellations or account endpoints")
        self.broker.ensure_token(60)
        path = run.READ_PATHS[name]
        if not self.budget.reserve(scope_for(path), wait=wait):
            raise BudgetYield()
        self.store.secrets = tuple(dict.fromkeys((*self.store.secrets, *self.log.secrets)))
        sent = self.store.clock()
        started = time.monotonic()
        try:
            status, body = self.post(path, payload, self.broker.authorization)
        except Exception as exc:
            self.store.put("http_failure", {"source": "NH_DEMO", "api": name, "request": payload,
                "sent_at": sent, "finished_at": self.store.clock(), "exception_type": type(exc).__name__})
            raise
        received = self.store.clock()
        rid = self.store.put("raw_http", {"source": "NH_DEMO", "environment": "DEMO", "api": name,
            "request": payload, "http_status": status, "body": body, "sent_at": sent,
            "received_at": received, "elapsed_ms": round((time.monotonic()-started)*1000, 3)})
        if not run.succeeded(status, body):
            raise RuntimeError("NH read failed: " + name + " http=" + str(status))
        return body, rid, received

    def instrument(self, symbol):
        body, raw, _ = self.query("price", {"sym": symbol}, wait=True)
        if body.get("sym_exch") != symbol:
            raise ValueError("Instrument symbol mismatch")
        multiplier = number(body.get("mltplr"), positive=True)
        data = {"symbol": symbol, "description": body.get("sym_nm") or body.get("sym_name") or symbol,
                "expiry": body.get("lst_trd_dt"), "price_multiplier": multiplier,
                "source": "NH_DEMO_price", "raw_id": raw, "raw_fields": body}
        iid = self.store.put("instrument", data, refs=[(raw, "source")])
        self.store.set_state("instrument:" + symbol, iid)
        return iid

    def previous_close(self, symbol, day):
        start = (instant(day[:4]+"-"+day[4:6]+"-"+day[6:]+"T00:00:00Z")-timedelta(days=45)).strftime("%Y%m%d")
        body, raw, _ = self.query("chart-daily", {"sym": symbol, "nght_tp": "1", "inq_strt_dt": start,
            "inq_ed_dt": day, "req_qty": "9999", "cidx_yn": "0", "fut_cidx_exp_mod": "0", "nxt_key": "99999999"}, wait=True)
        rows = [r for r in body.get("Occurs1", []) if str(r.get("occurs1_ref_dt", "")) < day]
        rows.sort(key=lambda r: str(r.get("occurs1_ref_dt", "")))
        dates = sorted({str(r.get("occurs1_ref_dt")) for r in rows})
        self.store.set_state("daily_dates:" + symbol, dates)
        if not rows:
            return None
        date = rows[-1]["occurs1_ref_dt"]
        prices = {number(r.get("occurs1_close_pric"), positive=True) for r in rows if r.get("occurs1_ref_dt") == date}
        if None in prices or len(prices) != 1:
            return None
        p = prices.pop()
        rid = self.store.put("daily_reference", {"symbol": symbol, "day": date, "close": p, "raw_id": raw,
                "status": "daily_response_not_cross_checked_against_minute_history"}, refs=[(raw, "source")])
        self.store.set_state("previous_close:" + symbol, {"value": p, "day": date, "record_id": rid})
        return rid

    def bars(self, symbol, day, start_time="084500", end_time="235959"):
        body, raw, received = self.query("chart-minute", {"sym": symbol, "nght_tp": "1", "dcnt": "1",
            "inq_strt_dt": day, "inq_ed_dt": day, "strt_tm": start_time, "ed_tm": end_time,
            "req_qty": "9999", "cidx_yn": "0", "fut_cidx_exp_mod": "0", "nxt_key": "99999999"}, wait=True)
        if body.get("sym", symbol) != symbol:
            raise ValueError("Bar symbol mismatch")
        ids = ingest_bars(self.store, symbol, body.get("Occurs1", []), raw,
                          available_at=self.store.clock(), capture_mode="prospective")
        if day == datetime.now(KST).strftime("%Y%m%d"):
            versions = {}
            for bid in self.store.state("latest_bars:" + symbol, []) + ids:
                row = self.store.get(bid)
                if row and row["payload"].get("interval_start"):
                    versions[row["payload"]["interval_start"]] = bid
            self.store.set_state("latest_bars:" + symbol, [versions[t] for t in sorted(versions)[-90:]])
        return ids

    def quote(self, symbol, day):
        body, raw, received = self.query("price-bid", {"sym": symbol, "exch_cd": "KSP"})
        qid = ingest_quote(self.store, symbol, body, raw, received, day)
        self.store.set_state("latest_quote:" + symbol, qid)
        return qid
