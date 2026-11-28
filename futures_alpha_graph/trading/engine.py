"""NH DEMO strategy engine for one frozen strategy.

Modes
  SIGNAL_ONLY (default): live NH bars -> frozen factor -> frozen rule -> risk check -> the intended order is logged,
                         nothing is sent. This is a readiness/record mode, not an LLM opinion mode.
  DEMO_ORDERS:           same path, orders go through trading/gateway.py (all gates must pass).
The direction comes only from the validated factor and the frozen rule; no LLM is called at trading time, and
no LLM can change size, limits or exits.

  python -m futures_alpha_graph.trading.engine --strategy STR-... [--once] [--demo-orders]
"""
from __future__ import annotations

import argparse
import json
import time
import uuid
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

from futures_alpha_graph.backtest import engine as bt
from futures_alpha_graph.connectors.nh_readonly import NHError, NHReadOnly
from futures_alpha_graph.data import nh_bars
from futures_alpha_graph.factors import dsl
from futures_alpha_graph.risk import limits
from futures_alpha_graph.settings import ARTIFACTS, PKG, UTC, now_kst_iso, read_json, write_json
from futures_alpha_graph.trading import approval as approval_mod
from futures_alpha_graph.trading.gateway import DemoGateway, OrderBlocked

STATE = PKG / "trading_state"
EVENTS = STATE / "events.jsonl"


def log_event(kind: str, **fields):
    STATE.mkdir(parents=True, exist_ok=True)
    rec = {"at": now_kst_iso(), "event": kind, **fields}
    with EVENTS.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
    return rec


class StrategyEngine:
    def __init__(self, strategy_id: str, *, demo_orders: bool = False, reader: NHReadOnly | None = None,
                 gateway: DemoGateway | None = None, clock=None):
        strategies = {s["strategy_id"]: s for s in read_json(ARTIFACTS / "backtest" / "strategies.json", [])}
        if strategy_id not in strategies:
            raise SystemExit(f"unknown strategy {strategy_id}")
        self.strategy = strategies[strategy_id]
        reg = {f["factor_id"]: f for f in read_json(ARTIFACTS / "factors" / "registry.json", [])}
        self.factor = reg[self.strategy["factor_id"]]
        self.products = {p["code"]: p for p in read_json(ARTIFACTS / "universe" / "products.json")
                         if p["market"] == "overseas"}
        self.clock = clock or (lambda: datetime.now(UTC))
        self.reader = reader or NHReadOnly("overseas", cache=False)
        self.mode = "DEMO_ORDERS" if demo_orders else "SIGNAL_ONLY"
        self.approval = approval_mod.load(self.clock()) if demo_orders else {"valid": False,
                                                                             "reason": "signal-only mode"}
        self.gateway = gateway or (DemoGateway(enable_orders=True, approval=self.approval) if demo_orders else None)
        t = self.factor["target"]
        self.leg_codes = [t["long_leg"], t["short_leg"]] if t["type"] == "pair" else [t["product"]]
        self.symbols = {c: self._front(c) for c in self._needed_codes()}
        cfgsel = self.strategy["config"]
        self.cfg = bt.Config(horizon=cfgsel["horizon_bars"], threshold=cfgsel["threshold_z"],
                             direction=int(cfgsel["direction"]))
        self.risk_cfg = limits.RiskConfig(allowed_symbols={self.symbols[c] for c in self.leg_codes},
                                          max_contracts_per_leg=int(self.approval.get("max_contracts_per_leg", 1))
                                          if self.approval.get("valid") else 1)
        self.risk = limits.RiskState()
        self.position = None          # {"side", "entry_bar", "exit_due", "qty", "signal_id"}

    def _front(self, code: str) -> str:
        base = code[:-3] if code.endswith("_M2") else code
        p = self.products[base]
        if code.endswith("_M2"):
            cons = [c for c in read_json(ARTIFACTS / "universe" / "contracts.json")
                    if c["product_id"] == p["product_id"] and c["kind"] == "FUTURE"]
            cons.sort(key=lambda c: c["expiry_yyyymm"] or "")
            syms = [c["symbol"] for c in cons]
            i = syms.index(p["front_contract"]) if p["front_contract"] in syms else 0
            return syms[min(i + 1, len(syms) - 1)]
        return p["front_contract"]

    def _needed_codes(self) -> list[str]:
        codes = set(self.leg_codes)
        expr = self.factor.get("factor_calculation")
        if expr and self.factor.get("kind") != "NETWORK":
            codes |= set(dsl.parse(expr).products)
        else:
            codes |= set(self.factor.get("neighbours", []))
        return sorted(codes)

    def fetch(self) -> tuple[dict, float]:
        frames, delays = {}, []
        now = self.clock()
        for code, sym in self.symbols.items():
            base = code[:-3] if code.endswith("_M2") else code
            df, meta = nh_bars.fetch_minutes(self.reader, sym, self.products[base]["nh_exch_cd"], dcnt=5,
                                             max_pages=3, now=now)
            if df.empty:
                raise NHError(f"no bars for {sym}")
            df = df.copy()
            df["adj_close"] = df["close"]
            gap = df["start_utc"].diff().dt.total_seconds().div(60)
            r = np.log(df["close"] / df["close"].shift())
            r[gap > 15] = np.nan
            df["ret"] = r
            df["roll"] = False
            frames[code] = df
            delays.append((now - (df["start_utc"].iloc[-1] + timedelta(minutes=5)).to_pydatetime()).total_seconds())
        return frames, max(delays)

    def factor_now(self, frames: dict) -> tuple[float, float]:
        idx = pd.DatetimeIndex(sorted(set().union(*[set(f["start_utc"]) for f in frames.values()])))
        ev = dsl.Evaluator(frames, idx)
        if self.factor.get("kind") == "NETWORK":
            w = (self.factor.get("static") or {}).get("parsed_info", {}).get("network_weights_train", {})
            vals = sum(ev.field(n, "ret").fillna(0).rolling(self.factor.get("k", 3)).sum() * wt for n, wt in w.items())
        else:
            vals = ev.eval(dsl.parse(self.factor["factor_calculation"]))
        z = bt.rolling_z(vals, 288)
        return float(vals.iloc[-1]), float(z.iloc[-1])

    def step(self) -> dict:
        now = self.clock()
        try:
            frames, delay = self.fetch()
        except NHError as e:
            return log_event("DATA_ERROR", strategy=self.strategy["strategy_id"], error=str(e)[:160])
        value, z = self.factor_now(frames)
        signal_side = int(np.sign(z) * self.cfg.direction) if np.isfinite(z) and abs(z) >= self.cfg.threshold else 0
        last_bar = frames[self.leg_codes[0]]["start_utc"].iloc[-1]
        sid = f"SIG-{self.strategy['strategy_id']}-{last_bar.strftime('%Y%m%dT%H%M')}"
        rec = {"strategy": self.strategy["strategy_id"], "factor_id": self.factor["factor_id"], "mode": self.mode,
               "bar": str(last_bar), "factor_value": value, "z": z, "signal": signal_side, "bar_delay_s": delay,
               "symbols": self.symbols}
        # exits first
        if self.position is not None:
            due = self.position["exit_due"] <= now or limits.must_flatten(self.risk_cfg, now)
            if due:
                rec["action"] = self._send(sid + "-X", -self.position["side"], is_entry=False, delay=delay)
                self.position = None
            return log_event("STEP", **rec)
        if signal_side == 0:
            rec["action"] = "NO_SIGNAL"
            return log_event("STEP", **rec)
        rec["action"] = self._send(sid, signal_side, is_entry=True, delay=delay)
        if rec["action"].get("status") in ("SENT", "SIGNAL_ONLY_RECORDED"):
            self.position = {"side": signal_side, "signal_id": sid,
                             "exit_due": now + timedelta(minutes=5 * self.cfg.horizon)}
        return log_event("STEP", **rec)

    def _send(self, sid: str, side: int, *, is_entry: bool, delay: float) -> dict:
        syms = [self.symbols[c] for c in self.leg_codes]
        qty = [1] * len(syms)
        ok, why = limits.pre_trade(self.risk_cfg, self.risk, now=self.clock(), signal_id=sid, symbols=syms,
                                   quantities=qty, quote_ages_s=[0.0] * len(syms), bar_delay_s=delay,
                                   is_entry=is_entry)
        intended = [{"symbol": s, "side": ("BUY" if (side if i == 0 else -side) > 0 else "SELL"), "qty": q}
                    for i, (s, q) in enumerate(zip(syms, qty))]
        if not ok:
            return {"status": "RISK_BLOCKED", "reason": why, "intended": intended}
        self.risk.sent_signal_ids.add(sid)
        if self.mode != "DEMO_ORDERS":
            return {"status": "SIGNAL_ONLY_RECORDED", "intended": intended,
                    "note": "orders disabled; nothing sent to NH"}
        results = []
        for leg in intended:
            try:
                r = self.gateway.market_order(leg["symbol"], leg["side"], leg["qty"], signal_id=sid)
            except OrderBlocked as e:
                return {"status": "ORDER_BLOCKED", "reason": str(e), "intended": intended, "results": results}
            results.append(r)
            if r["outcome"] != "ACK":
                self.risk.halted, self.risk.halt_reason = True, f"leg {leg['symbol']} {r['outcome']}"
                return {"status": "LEG_RISK", "policy": limits.leg_risk_policy(), "results": results}
        return {"status": "SENT", "results": results}


def connection_check() -> dict:
    """Read-only DEMO readiness check: auth, product/quote read, account position and order reads. No order."""
    out = {"checked_at": now_kst_iso(), "host": "apidemo.futures.co.kr", "steps": []}
    try:
        r = NHReadOnly("overseas", allow_account_reads=True, cache=False)
        r.authenticate()
        out["steps"].append({"step": "token", "ok": True})
        g = DemoGateway(enable_orders=False, reader=r)
        pos = g.positions()
        out["steps"].append({"step": "open-interest read", "ok": True, "n_positions": len(pos)})
        ords = g.orders()
        out["steps"].append({"step": "order-history read", "ok": True, "n_orders_today": len(ords)})
        ok, why = g.order_gate()
        out["steps"].append({"step": "order gate (expected closed)", "ok": not ok, "detail": why})
        out["account_tag"] = r.account_tag
    except Exception as e:
        out["steps"].append({"step": "error", "ok": False, "detail": str(e)[:200]})
    out["all_ok"] = all(s["ok"] for s in out["steps"])
    write_json(STATE / "connection_check.json", out)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--strategy")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--demo-orders", action="store_true")
    ap.add_argument("--check", action="store_true", help="read-only DEMO connection check")
    a = ap.parse_args(argv)
    if a.check:
        print(json.dumps(connection_check(), indent=1))
        return
    eng = StrategyEngine(a.strategy, demo_orders=a.demo_orders)
    log_event("START", strategy=a.strategy, mode=eng.mode, approval=eng.approval.get("reason", "valid"))
    while True:
        print(eng.step())
        if a.once:
            break
        now = datetime.now(UTC)
        nxt = (now + timedelta(minutes=5)).replace(second=20, microsecond=0)
        nxt = nxt - timedelta(minutes=nxt.minute % 5)
        time.sleep(max(5.0, (nxt - now).total_seconds()))


if __name__ == "__main__":
    main()
