"""Forward test (new NH data from 2026-11-30 KST). Protocol is frozen BEFORE any forward data exists.

  python -m futures_alpha_graph.research.forward freeze      # once, writes runs/forward_protocol_20261130
  python -m futures_alpha_graph.research.forward collect     # read-only NH 5-minute bars since the last stored bar
  python -m futures_alpha_graph.research.forward evaluate    # frozen strategies on bars entered >= forward start

Rules fixed here (never changed during the forward window):
* candidates   = strategies that passed the v2 train/validation rules (retrospective holdout NOT used)
* monitor_only = every PROPOSED factor that passed v2 static validation, with its v2-selected config
                 (forward evidence on the LLM factors; never DEMO candidates)
* no LLM calls, no parameter / weight / formula changes; z-scores roll forward with the same 288-bar rule;
  network weights stay at their frozen training values
* NH DEMO orders stay disabled; a candidate that meets the criteria is only ELIGIBLE FOR OPERATOR REVIEW
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from datetime import datetime

import numpy as np
import pandas as pd

from futures_alpha_graph.backtest import dsr as dsrmod
from futures_alpha_graph.backtest import engine
from futures_alpha_graph.settings import ARTIFACTS, CONFIGS, KST, PKG, now_kst_iso, read_json, write_json

FORWARD_START_KST = "2026-11-30T00:00:00+09:00"
PROTOCOL_RUN = "forward_protocol_20261130"
CRITERIA = {"min_trading_days": 40, "min_trades": 30, "net_positive_base": True, "net_positive_adverse_stress": True,
            "min_psr_sr_gt_0": 0.90, "max_drawdown_usd": 2000.0, "capital_usd": 25000,
            "outcome_if_met": "ELIGIBLE_FOR_OPERATOR_REVIEW (DEMO orders still need a separate operator approval file)"}


def _spec(f: dict) -> dict:
    keep = ("factor_id", "group", "factor_category", "factor_calculation", "target", "expected_direction", "kind",
            "neighbours", "k", "prediction_horizon")
    s = {k: f.get(k) for k in keep}
    s["selected_config"] = f.get("selected_config")
    if f.get("kind") == "NETWORK":
        s["network_weights_train"] = (f.get("static") or {}).get("parsed_info", {}).get("network_weights_train")
    return s


def build_protocol() -> dict:
    reg = read_json(ARTIFACTS / "factors" / "registry.json", [])
    summ = read_json(ARTIFACTS / "backtest" / "experiment_summary.json", {})
    if summ.get("run_version") != "v2":
        raise SystemExit("forward protocol must be built from the v2 retrospective-audit registry")
    cand = [f for f in reg if f.get("strategy")]
    monitor = [f for f in reg if f["group"] == "PROPOSED" and (f.get("static") or {}).get("state") == "STATIC_PASSED"
               and f.get("selected_config")]
    proto = {"protocol_id": PROTOCOL_RUN, "created_at": now_kst_iso(), "forward_start_kst": FORWARD_START_KST,
             "source_run": "v2 retrospective audit (configs/research_v2.json)",
             "selection_rule": "candidates = strategies passing v2 train/validation rules; holdout results not used",
             "criteria": CRITERIA, "costs": read_json(CONFIGS / "research_v2.json")["costs"],
             "risk_limits": "risk/limits.py RiskConfig defaults (1 contract per leg, 300 USD daily loss, entries "
                            "15:00-17:40 KST, flat by 17:55 KST)",
             "candidates": [_spec(f) for f in cand], "monitor_only": [_spec(f) for f in monitor],
             "excluded_from_forward": "audit-derived versions PROPOSED-F12-v2 and F20-v2 failed v2 validation (cost)"}
    blob = json.dumps({k: proto[k] for k in ("candidates", "monitor_only", "criteria", "costs")}, sort_keys=True)
    proto["spec_sha256"] = hashlib.sha256(blob.encode()).hexdigest()
    return proto


def freeze_protocol():
    from futures_alpha_graph.research import freeze
    proto = build_protocol()
    tmp = ARTIFACTS / "forward" / "protocol.json"
    write_json(tmp, proto)
    out = freeze.freeze(PROTOCOL_RUN, {"forward": ARTIFACTS / "forward"},
                        "Forward-test protocol frozen before any data from 2026-11-30 exists",
                        {"research_v2.json": CONFIGS / "research_v2.json"})
    print(out, proto["spec_sha256"], len(proto["candidates"]), len(proto["monitor_only"]))


def load_protocol() -> dict:
    from futures_alpha_graph.research import freeze
    v = freeze.verify(PROTOCOL_RUN)
    if not v["ok"]:
        raise SystemExit(f"forward protocol snapshot changed: {v}")
    return json.loads((PKG / "runs" / PROTOCOL_RUN / "artifacts" / "forward" / "protocol.json").read_text(encoding="utf-8"))


def collect():
    """Read-only NH chart-minute for every symbol the protocol needs; append-only merge (existing bars kept)."""
    from futures_alpha_graph.connectors.nh_readonly import NHReadOnly
    from futures_alpha_graph.data import nh_bars
    from futures_alpha_graph.data.panel import product_symbols
    proto = load_protocol()
    codes = set()
    for s in proto["candidates"] + proto["monitor_only"]:
        t = s["target"]
        codes |= {t.get("product"), t.get("long_leg"), t.get("short_leg")} - {None, ""}
        codes |= set(s.get("neighbours") or [])
        if s.get("factor_calculation") and s.get("kind") != "NETWORK":
            from futures_alpha_graph.factors import dsl
            codes |= set(dsl.parse(s["factor_calculation"]).products)
    products = {p["code"]: p for p in read_json(ARTIFACTS / "universe" / "products.json") if p["market"] == "overseas"}
    c = NHReadOnly("overseas", cache=False)
    log = {}
    for code in sorted(codes):
        base = code[:-3] if code.endswith("_M2") else code
        for sym in product_symbols(base):
            old = nh_bars.load_bars("min5", sym)
            since = old["start_utc"].max() - pd.Timedelta(hours=2) if old is not None and len(old) else None
            df, meta = nh_bars.fetch_minutes(c, sym, products[base]["nh_exch_cd"], dcnt=5, since=since, max_pages=20)
            merged = pd.concat([old, df]) if old is not None else df
            merged = merged.drop_duplicates("start_utc", keep="first").sort_values("start_utc")
            nh_bars.save_bars(merged.reset_index(drop=True), "min5", sym)
            log[sym] = {"new_rows": int(len(merged) - (0 if old is None else len(old))), **meta}
    write_json(ARTIFACTS / "forward" / f"collect_{datetime.now(KST):%Y%m%dT%H%M}.json", log)
    print(log)


def evaluate():
    os.environ.setdefault("FAG_RESEARCH_CONFIG", "research_v2.json")
    os.environ["FAG_NO_LLM"] = "1"
    from futures_alpha_graph.factors import dsl
    from futures_alpha_graph.research import pipeline as P
    proto = load_protocol()
    ctx = P.build_context()
    for code in ("GC",):
        pass
    ev = dsl.Evaluator(ctx["frames"], ctx["index"])
    rets = pd.DataFrame({c: ev.field(c, "ret") for c in ctx["frames"]})
    start = pd.Timestamp(proto["forward_start_kst"]).tz_convert("UTC")
    costs = {k: engine.Costs.from_cfg(v) for k, v in proto["costs"].items()}
    last_bar = ctx["index"][-1]
    out = {"evaluated_at": now_kst_iso(), "protocol_sha256": proto["spec_sha256"], "forward_start": str(start),
           "data_last_bar_utc": str(last_bar), "results": {}}
    fdays = sorted({d for d in ctx["kdates"][ctx["index"] >= start].unique()})
    out["forward_trading_days"] = len(fdays)
    if last_bar < start:
        out["status"] = "NO_FORWARD_DATA_YET"
    for role in ("candidates", "monitor_only"):
        for s in proto[role]:
            f = dict(s)
            if f.get("kind") == "NETWORK":
                w = f["network_weights_train"] or {}
                vals = sum(rets[n].fillna(0).rolling(f.get("k", 3)).sum() * wt for n, wt in w.items())
            else:
                vals = ev.eval(dsl.parse(f["factor_calculation"]))
            legs = P.make_legs(ctx, f)
            hedge = None
            if f["target"]["type"] == "pair":
                a, b = f["target"]["long_leg"], f["target"]["short_leg"]
                x, y = rets[b], rets[a]
                cov = (x * y).rolling(288, min_periods=144).mean() - x.rolling(288, min_periods=144).mean() * y.rolling(288, min_periods=144).mean()
                var = (x * x).rolling(288, min_periods=144).mean() - x.rolling(288, min_periods=144).mean() ** 2
                hedge = (cov / var.where(var > 1e-18)).ffill()
            cfg = engine.Config(horizon=f["selected_config"]["horizon_bars"], threshold=f["selected_config"]["threshold_z"],
                                direction=int(f["expected_direction"]), window=tuple(P.CFG["trade_window_kst"]))
            res = {}
            for ck in ("base", "stressed"):
                tr = engine.run(vals, legs, cfg, costs[ck], hedge_beta=hedge).trades
                tr = tr[pd.to_datetime(tr["entry_time"]) >= start] if not tr.empty else tr
                m = engine.metrics(tr, pd.DatetimeIndex([pd.Timestamp(d) for d in fdays]), CRITERIA["capital_usd"]) \
                    if fdays else {"n_trades": 0}
                res[ck] = m
            psr = None
            if fdays and res["base"].get("n_trades"):
                b = res["base"]
                psr = dsrmod.psr(b["daily_sr"], 0.0, b["n_days"], b["daily_skew"], b["daily_kurt"])
            met = (role == "candidates" and len(fdays) >= CRITERIA["min_trading_days"]
                   and res["base"].get("n_trades", 0) >= CRITERIA["min_trades"]
                   and res["base"].get("net_pnl", 0) > 0 and res["stressed"].get("net_pnl", 0) > 0
                   and (psr or 0) >= CRITERIA["min_psr_sr_gt_0"]
                   and abs(res["base"].get("max_drawdown_usd", 0)) <= CRITERIA["max_drawdown_usd"])
            out["results"][f["factor_id"]] = {"role": role, "base": res["base"], "adverse_stress": res["stressed"],
                                              "psr_sr_gt_0": psr, "criteria_met": bool(met)}
    write_json(ARTIFACTS / "forward" / f"evaluation_{datetime.now(KST):%Y%m%dT%H%M}.json", out)
    print(json.dumps({"status": out.get("status", "EVALUATED"), "forward_days": len(fdays),
                      "n": len(out["results"])}, indent=1))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["freeze", "collect", "evaluate"])
    a = ap.parse_args(argv)
    {"freeze": freeze_protocol, "collect": collect, "evaluate": evaluate}[a.cmd]()


if __name__ == "__main__":
    main()
