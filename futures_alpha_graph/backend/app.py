"""FUTURES ALPHA GRAPH — backend API (read-only over research artifacts and the trading state).

  python -m uvicorn futures_alpha_graph.backend.app:app --port 8790

No endpoint can place orders or reveal credentials; the Live page only reads trading_state files and the
read-only connection check.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from futures_alpha_graph.data import panel
from futures_alpha_graph.data.nh_bars import load_bars
from futures_alpha_graph.graph import evidence
from futures_alpha_graph.settings import ARTIFACTS, CONFIGS, KST, PKG, clean, read_json
from futures_alpha_graph.validation import stats

app = FastAPI(title="Futures Alpha Graph API", version="0.1.0-beta")
FRONT = PKG / "frontend"
STATE = PKG / "trading_state"


def J(obj):
    return JSONResponse(clean(obj))


def art(rel: str, default=None):
    return read_json(ARTIFACTS / rel, default)


# ------------------------------------------------------------------------------------------------ overview
@app.get("/api/overview")
def overview():
    split = art("universe/universe_split.json", {})
    summ = split.get("summary", {})
    rels = art("graph/relations_all.json", {})
    reg = art("factors/registry.json", [])
    exp = art("backtest/experiment_summary.json", {})
    llm_rows = [r for r in reg if r.get("origin") == "LLM"]
    states = {}
    for r in reg:
        states[r["state"]] = states.get(r["state"], 0) + 1
    collect = art("data/collect_log.json", {})
    calls = _llm_calls()
    events = _events(limit=15)
    approved = sum(1 for s in art("backtest/strategies.json", []) if s.get("state") == "DEMO_APPROVED")
    funnel = [
        {"stage": "Discoverable products", "n": summ.get("n_discoverable")},
        {"stage": "Research universe", "n": summ.get("n_research")},
        {"stage": "Economic relations (LLM)", "n": len(rels.get("llm", []))},
        {"stage": "Relations usable", "n": exp.get("relations", {}).get("llm_usable")},
        {"stage": "Factors generated (all arms)", "n": len(reg)},
        {"stage": "LLM factors generated", "n": len(llm_rows)},
        {"stage": "Static validation passed", "n": sum(1 for r in reg if (r.get("static") or {}).get("state") == "STATIC_PASSED")},
        {"stage": "Validation passed", "n": sum(1 for r in reg if r.get("strategy"))},
        {"stage": "OOS passed", "n": states.get("OOS_PASSED", 0)},
        {"stage": "DEMO approved", "n": approved},
    ]
    demo_pnl = _demo_pnl()
    summ = {**summ, "ladder": art("universe/audit/status_ladder.json", {}).get("cumulative_counts"),
            "frozen_design": {k: (art("../configs/frozen_design.json") or {}).get(k) for k in
                              ("frozen_at", "forward_start", "design_sha256")}}
    return J({"universe": summ, "relations": {"llm": len(rels.get("llm", [])), "brief": len(rels.get("brief", [])),
                                              "statistical": len(rels.get("statistical", []))},
              "factors": {"total": len(reg), "llm": len(llm_rows), "by_state": states},
              "funnel": funnel, "collection": collect, "experiment": {k: exp.get(k) for k in
                                                                       ("generated_at", "context", "holdout")},
              "llm_usage": _budget(),
              "demo": demo_pnl, "recent_events": events, "research_log": _research_log(collect, exp, calls)})


def _budget():
    from futures_alpha_graph.research import llm
    return llm.budget_status()


def _research_log(collect, exp, calls):
    log = []
    if collect:
        log.append({"at": collect.get("finished"), "what": f"NH data collection finished ({collect.get('seconds')} s)"})
    for c in calls[-8:]:
        log.append({"at": c.get("finished"), "what": f"LLM call {c.get('purpose')} ({c.get('model_served')}, "
                                                    f"${c.get('cost_usd_estimate')})"})
    if exp:
        log.append({"at": exp.get("generated_at"), "what": "research pipeline run (backtests + holdout)"})
    return sorted([x for x in log if x["at"]], key=lambda x: x["at"], reverse=True)


def _demo_pnl():
    ev = _events(limit=100000)
    sent = [e for e in ev if (e.get("action") or {}).get("status") == "SENT"] if ev else []
    return {"connected_check": read_json(STATE / "connection_check.json"), "orders_sent": len(sent),
            "realised_pnl": None if not sent else "see reconciliation", "environment": "NH DEMO only"}


# ------------------------------------------------------------------------------------------------ universe
@lru_cache(maxsize=1)
def _universe():
    prods = art("universe/products.json", [])
    split = {r["product_id"]: r for r in art("universe/universe_split.json", {}).get("products", [])}
    qual = art("data/quality_products.json", {})
    daily = art("data/daily_stats.json", {})
    lad = {r["product_id"]: r for r in art("universe/audit/status_ladder.json", {}).get("products", [])}
    out = []
    for p in prods:
        s = split.get(p["product_id"], {})
        L = lad.get(p["product_id"], {})
        # "tradable" is NOT confirmed: no DEMO order has been executed; spec-rule result kept as spec_rules_ok
        out.append({**p, "research": s.get("research", False), "spec_rules_ok": s.get("tradable", False),
                    "tradable": None, "level": L.get("level", "MASTER_ONLY"), "probe": L,
                    "research_reasons": s.get("research_reasons", []), "tradable_reasons": s.get("tradable_reasons", []),
                    "quality": qual.get(p["code"]) if p["market"] == "overseas" else None,
                    "daily": daily.get(p["product_id"])})
    return out


@app.get("/api/universe")
def universe(q: str = "", asset_class: str = "", exchange: str = "", market: str = "", research: str = "",
             tradable: str = "", limit: int = 1000):
    rows = _universe()
    ql = q.lower()
    out = []
    for r in rows:
        if ql and ql not in r["code"].lower() and ql not in (r["name"] or "").lower():
            continue
        if asset_class and r["asset_class"] != asset_class:
            continue
        if exchange and r["exchange"] != exchange:
            continue
        if market and r["market"] != market:
            continue
        if research and str(r["research"]).lower() != research.lower():
            continue
        if tradable and r["level"] != tradable:
            continue
        out.append({k: r.get(k) for k in ("product_id", "code", "name", "market", "exchange", "asset_class",
                                          "currency", "tick_size", "tick_value", "margin_per_contract",
                                          "trading_hours_kst", "front_contract", "n_contracts", "research",
                                          "tradable", "spec_rules_ok", "level", "research_reasons",
                                          "tradable_reasons")}
                   | {"probe_errors": (r.get("probe") or {}).get("errors"),
                      "probed_contract": (r.get("probe") or {}).get("probed_contract"),
                      "quote_state": (r.get("probe") or {}).get("quote_state")}
                   | {"history_first": (r.get("quality") or {}).get("first"),
                      "window_good_days": (r.get("quality") or {}).get("window_good_days"),
                      "avg_volume_20d": (r.get("daily") or {}).get("avg_volume_20d")})
    facets = {"asset_class": sorted({r["asset_class"] for r in rows}), "exchange": sorted({r["exchange"] for r in rows})}
    ladder = art("universe/audit/status_ladder.json", {})
    facets["level"] = ladder.get("levels", [])
    return J({"n": len(out), "rows": out[:limit], "facets": facets, "ladder": {k: ladder.get(k) for k in
              ("cumulative_counts", "levels", "probe_started", "probe_note", "imported_at")},
              "scope": art("universe/audit/scope_explain.json"), "summary":
              art("universe/universe_split.json", {}).get("summary"), "build": art("universe/build_summary.json")})


@app.get("/api/universe/{code}")
def product_detail(code: str):
    p = next((r for r in _universe() if r["code"] == code), None)
    if p is None:
        raise HTTPException(404, "unknown product")
    contracts = [c for c in art("universe/contracts.json", []) if c["product_id"] == p["product_id"]]
    rels = art("graph/relations_all.json", {})
    linked = [r for k in ("llm", "brief", "statistical") for r in rels.get(k, [])
              if code in (r["source_product"].split(":")[0].replace("_M2", ""),
                          r["target_product"].split(":")[0].replace("_M2", ""))]
    daily = load_bars("daily", p["front_contract"]) if p.get("front_contract") else None
    dchart = [] if daily is None else [{"time": str(d.date()), "open": o, "high": h, "low": l, "close": c, "volume": v}
                                       for d, o, h, l, c, v in daily[["date", "open", "high", "low", "close", "volume"]]
                                       .itertuples(index=False)]
    intraday = []
    if p["market"] == "overseas":
        s = panel.cached_continuous(code)
        if not s.empty:
            r = s.set_index("start_utc").resample("30min").agg({"open": "first", "high": "max", "low": "min",
                                                                "close": "last", "volume": "sum",
                                                                "symbol": "last"}).dropna()
            intraday = [{"time": int(t.timestamp()), "open": o, "high": h, "low": l, "close": c, "volume": v,
                         "contract": sym} for t, o, h, l, c, v, sym in r.itertuples()]
    fetch_meta = art("data/min5_fetch_meta.json", {})
    return J({"product": p, "contracts": contracts, "relations": linked, "daily": dchart, "intraday_30m": intraday,
              "contract_quality": {c["symbol"]: art("data/quality_contracts.json", {}).get(c["symbol"])
                                   for c in contracts if c["kind"] == "FUTURE"},
              "fetch_meta": {c["symbol"]: fetch_meta.get(c["symbol"]) for c in contracts}})


# ------------------------------------------------------------------------------------------------ graph
@app.get("/api/graph")
def graph(view: str = "economic"):
    """Graph layers. Statistical/predictive edges are returned unfiltered beyond a loose floor; the website's
    strength threshold / Top-K controls are VIEW filters only and never feed strategy selection."""
    prods = {p["code"]: p for p in _universe()}
    rels = art("graph/relations_all.json", {})
    reg = art("factors/registry.json", [])
    ctxj = art("graph/context.json", {})
    by_rel = {}
    for f in reg:
        for rid in f.get("relation_ids") or []:
            by_rel.setdefault(rid, []).append({"factor_id": f["factor_id"], "state": f["state"], "group": f["group"],
                                               "val_net": ((f.get("validation") or {}).get("base") or {}).get("net_pnl")})
    meta = {"split": ctxj.get("split"), "generated_at": (art("backtest/experiment_summary.json", {}) or {}).get("generated_at")}
    if view == "lineage":
        lin = art("graph/lineage.json", {"nodes": [], "edges": []})
        nodes, edges = list(lin["nodes"]), list(lin["edges"])
        import os
        for s in art("backtest/strategies.json", []):
            fid = s["factor_id"]
            tr = art(f"backtest/trades/{fid.replace('>', '_to_')}.json", [])
            nodes.append({"id": f"T:{s['strategy_id']}", "type": "Trade", "label": f"{len(tr)} backtest trades · DEMO 0",
                          "state": s.get("state")})
            edges.append({"source": f"S:{s['strategy_id']}", "target": f"T:{s['strategy_id']}", "type": "STRATEGY_TRADE"})
        return J({"view": view, "nodes": nodes, "edges": edges, "meta": meta})
    nodes, edges = {}, []

    def node(code):
        base = code.replace(":M2", "").replace("_M2", "")
        p = prods.get(base, {})
        label = code.replace(":M2", " M2").replace("_M2", " M2")
        nodes[code] = {"id": code, "label": label, "base": base, "asset_class": p.get("asset_class", "OTHER"),
                       "name": p.get("name"), "research": p.get("research"), "level": p.get("level")}

    if view == "economic":
        for origin, key in (("LLM", "llm"), ("BRIEF", "brief")):
            for r in rels.get(key, []):
                s, t = r["source_product"].replace(":M2", "_M2"), r["target_product"].replace(":M2", "_M2")
                node(s), node(t)
                st = r.get("status") or ""
                strength = 1.0 if st in ("ECONOMIC_HYPOTHESIS_REVIEWED", "BRIEF_DEFINED") else 0.25 if st.startswith("REJECTED") else 0.6
                edges.append({"id": r["relation_id"], "source": s, "target": t, "origin": origin,
                              "type": r["relationship_type"], "directed": r.get("directionality") == "SOURCE_TO_TARGET",
                              "status": st, "usable": r.get("usable", True), "strength": strength,
                              "mechanism": r.get("economic_mechanism"), "evidence": r.get("supporting_evidence"),
                              "conditions": r.get("applicability_conditions"),
                              "factors": by_rel.get(r["relation_id"], [])})
    elif view == "statistical":
        for e in art("graph/statistical_layer.json", []):
            c = e.get("corr_ret_5m")
            if c is None or abs(c) < 0.2:
                continue
            node(e["source"]), node(e["target"])
            edges.append({"id": f"{e['source']}~{e['target']}", "source": e["source"], "target": e["target"],
                          "origin": "STAT", "type": "CORRELATION", "weight": c, "strength": abs(c),
                          "eg_pvalue": e.get("eg_pvalue"), "adf_pvalue": e.get("adf_pvalue"),
                          "hedge_ratio": e.get("hedge_ratio"), "half_life_bars": e.get("half_life_bars"),
                          "directed": False})
        meta["period"] = (ctxj.get("split") or {}).get("train")
    elif view == "predictive":
        val = {(x["source"], x["target"]): x for x in art("graph/predictive_validation.json", {}).get("edges", [])}
        pv = art("graph/predictive_validation.json", {})
        for e in art("graph/predictive_layer.json", {}).get("edges", []):
            t = e.get("t_src")
            if t is None:
                continue
            node(e["source"]), node(e["target"])
            v = val.get((e["source"], e["target"]), {})
            edges.append({"id": f"{e['source']}>{e['target']}", "source": e["source"], "target": e["target"],
                          "origin": "PRED", "type": "LEAD_LAG", "weight": e.get("beta_src"), "t": t,
                          "strength": abs(t), "directed": True, "n": e.get("n"), "k": e.get("k"), "h": e.get("h"),
                          "val_t": v.get("val_t"), "val_beta": v.get("val_beta"), "val_status": v.get("status")})
        meta["period"] = {"train": pv.get("train"), "validation": pv.get("validation")}
        meta["note"] = pv.get("note")
    else:
        raise HTTPException(400, "view must be economic|statistical|predictive|lineage")
    return J({"view": view, "nodes": list(nodes.values()), "edges": edges, "meta": meta})


@app.get("/api/relations/{rid}")
def relation(rid: str):
    rels = art("graph/relations_all.json", {})
    r = next((x for k in ("llm", "brief", "statistical") for x in rels.get(k, []) if x["relation_id"] == rid), None)
    if r is None:
        raise HTTPException(404, "unknown relation")
    s, t = r["source_product"].replace(":M2", "_M2"), r["target_product"].replace(":M2", "_M2")
    st = next((e for e in art("graph/statistical_layer.json", []) if {e["source"], e["target"]} == {s, t}), None)
    pr = [e for e in art("graph/predictive_layer.json", {}).get("edges", []) if {e["source"], e["target"]} == {s, t}]
    facs = [{k: f.get(k) for k in ("factor_id", "factor_name", "state", "group", "reasons")}
            for f in art("factors/registry.json", []) if rid in (f.get("relation_ids") or [])]
    prods = {p["code"]: p for p in _universe()}
    trad = {c: prods.get(c.replace("_M2", ""), {}).get("tradable") for c in (s, t)}
    evid = [e for e in evidence.all_evidence() if e["id"] in (r.get("supporting_evidence") or [])]
    return J({"relation": r, "statistical": st, "predictive": pr, "factors": facs, "tradable": trad,
              "evidence": evid})


# ------------------------------------------------------------------------------------------------ factors
@app.get("/api/factors")
def factors(group: str = "", state: str = "", origin: str = ""):
    reg = art("factors/registry.json", [])
    rows = []
    for f in reg:
        if group and f["group"] != group or state and f["state"] != state or origin and f.get("origin") != origin:
            continue
        rows.append({k: f.get(k) for k in ("factor_id", "factor_name", "factor_category", "group", "origin", "state",
                                           "reasons", "target", "relation_ids", "prediction_horizon",
                                           "expected_direction", "mathematical_formula", "factor_calculation",
                                           "llm_model", "source_references", "economic_mechanism", "hypothesis",
                                           "required_fields", "selected_config")}
                    | {"val_sharpe": ((f.get("validation") or {}).get("base") or {}).get("sharpe"),
                       "val_net": ((f.get("validation") or {}).get("base") or {}).get("net_pnl"),
                       "oos_net": ((f.get("oos") or {}).get("base") or {}).get("net_pnl")})
    states = sorted({f["state"] for f in reg})
    return J({"n": len(rows), "rows": rows, "states": states, "groups": sorted({f["group"] for f in reg})})


@app.get("/api/factors/{fid}")
def factor_detail(fid: str):
    f = next((x for x in art("factors/registry.json", []) if x["factor_id"] == fid), None)
    if f is None:
        raise HTTPException(404, "unknown factor")
    call = None
    if f.get("llm_call_id"):
        call = next((c for c in _llm_calls() if c["call_id"] == f["llm_call_id"]), None)
    return J({"factor": f, "llm_call": call, "versions": [{"version": f.get("version", 1),
                                                          "state_history": f.get("state_history")}]})


@lru_cache(maxsize=1)
def _llm_calls_cached(mtime: float):
    p = ARTIFACTS / "llm" / "calls.jsonl"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def _llm_calls():
    p = ARTIFACTS / "llm" / "calls.jsonl"
    return _llm_calls_cached(p.stat().st_mtime if p.exists() else 0.0)


@app.get("/api/llm/calls")
def llm_calls():
    return J([{k: c.get(k) for k in ("call_id", "purpose", "model_served", "started", "finished", "seconds",
                                     "usage", "cost_usd_estimate", "status", "stop_reason")} for c in _llm_calls()])


@app.get("/api/llm/calls/{cid}")
def llm_call(cid: str):
    c = next((x for x in _llm_calls() if x["call_id"] == cid), None)
    if c is None:
        raise HTTPException(404, "unknown call")
    return J(c)


# ------------------------------------------------------------------------------------------------ pair explorer
@app.get("/api/pair")
def pair(a: str, b: str, start: str = "", end: str = "", entry_z: float = 2.0, exit_z: float = 0.0,
         lookback: int = 576, points: int = 4000):
    fa, fb = panel.cached_continuous(a) if not a.endswith("_M2") else panel.continuous(a), \
        panel.cached_continuous(b) if not b.endswith("_M2") else panel.continuous(b)
    if fa.empty or fb.empty:
        raise HTTPException(404, "no research data for one of the products")
    d = pd.concat([fa.set_index("start_utc")["adj_close"].rename("a"),
                   fb.set_index("start_utc")["adj_close"].rename("b")], axis=1).sort_index().ffill(limit=2).dropna()
    if start:
        d = d[d.index >= pd.Timestamp(start, tz="UTC")]
    if end:
        d = d[d.index < pd.Timestamp(end, tz="UTC")]
    if len(d) < lookback + 50:
        raise HTTPException(400, "not enough overlapping data")
    la, lb = np.log(d["a"]), np.log(d["b"])
    mp = lookback // 2
    cov = (la * lb).rolling(lookback, min_periods=mp).mean() - la.rolling(lookback, min_periods=mp).mean() * lb.rolling(lookback, min_periods=mp).mean()
    var = (lb * lb).rolling(lookback, min_periods=mp).mean() - lb.rolling(lookback, min_periods=mp).mean() ** 2
    beta = cov / var
    alpha = la.rolling(lookback, min_periods=mp).mean() - beta * lb.rolling(lookback, min_periods=mp).mean()
    spread = la - (alpha + beta * lb)
    z = (spread - spread.rolling(288, min_periods=100).mean()) / spread.rolling(288, min_periods=100).std()
    ra, rb = la.diff(), lb.diff()
    rc = ra.rolling(288, min_periods=100).corr(rb)
    co = stats.cointegration(la, lb)
    # signal markers: spread rich (z > entry) -> sell A / buy B ; cheap (z < -entry) -> buy A / sell B
    marks, pos = [], 0
    for t, zz in z.dropna().items():
        if pos == 0 and zz > entry_z:
            pos = -1
            marks.append({"time": int(t.timestamp()), "type": "ENTRY", "action": f"SELL {a} / BUY {b}", "z": zz})
        elif pos == 0 and zz < -entry_z:
            pos = 1
            marks.append({"time": int(t.timestamp()), "type": "ENTRY", "action": f"BUY {a} / SELL {b}", "z": zz})
        elif pos != 0 and ((pos == -1 and zz <= exit_z) or (pos == 1 and zz >= -exit_z)):
            marks.append({"time": int(t.timestamp()), "type": "EXIT", "action": "close both legs", "z": zz})
            pos = 0
    step = max(1, len(d) // max(200, min(points, 8000)))

    def ser(s):
        s = s.iloc[::step].dropna()
        return [{"time": int(t.timestamp()), "value": float(v)} for t, v in s.items()]
    prods = {p["code"]: p for p in _universe()}
    cost = {}
    for c in (a, b):
        p = prods.get(c.replace("_M2", ""), {})
        if p.get("tick_value"):
            cost[c] = {"tick_value": p["tick_value"], "round_trip_cost_usd_base": 2 * (2.5 + 1.0 * p["tick_value"])}
    return J({"a": a, "b": b, "n": int(len(d)), "normalized_a": ser(d["a"] / d["a"].iloc[0] * 100),
              "normalized_b": ser(d["b"] / d["b"].iloc[0] * 100), "spread": ser(spread), "zscore": ser(z),
              "rolling_corr": ser(rc), "hedge_ratio": ser(beta), "cointegration_full_sample": co,
              "half_life_bars": co.get("half_life_bars"), "markers": marks[-400:], "cost_estimate": cost,
              "note": "Explorer only: markers show where the z rule would trigger; no order is ever sent from here. "
                      "Cointegration here uses the selected date range (not the training split)."})


# ------------------------------------------------------------------------------------------------ backtest
@app.get("/api/backtest/summary")
def backtest_summary():
    return J(art("backtest/experiment_summary.json", {}))


@app.get("/api/backtest/{fid}")
def backtest_factor(fid: str):
    f = next((x for x in art("factors/registry.json", []) if x["factor_id"] == fid), None)
    if f is None:
        raise HTTPException(404, "unknown factor")
    trades = art(f"backtest/trades/{fid.replace('>', '_to_')}.json", [])
    eq = []
    cum = 0.0
    peak = 0.0
    for t in sorted(trades, key=lambda x: x["exit_time"]):
        cum += t["net"]
        peak = max(peak, cum)
        eq.append({"time": t["exit_time"], "cum_net": cum, "drawdown": cum - peak, "period": t["period"]})
    return J({"factor_id": fid, "state": f["state"], "reasons": f.get("reasons"), "grid": f.get("grid"),
              "selected_config": f.get("selected_config"), "train": f.get("train"), "validation": f.get("validation"),
              "oos": f.get("oos"), "ic_validation": f.get("ic_validation"), "ic_oos": f.get("ic_oos"),
              "trades": trades, "equity": eq, "target": f.get("target")})


# ------------------------------------------------------------------------------------------------ live + library
def _events(limit=200):
    p = STATE / "events.jsonl"
    if not p.exists():
        return []
    lines = p.read_text(encoding="utf-8").splitlines()[-limit:]
    return [json.loads(x) for x in lines if x.strip()]


@app.get("/api/live")
def live():
    from futures_alpha_graph.risk.limits import RiskConfig, kill_switch_on, leg_risk_policy
    from futures_alpha_graph.trading import approval
    from datetime import datetime
    ev = _events()
    appr = approval.load(datetime.now(KST))
    steps = [e for e in ev if e["event"] == "STEP"]
    last = steps[-1] if steps else None
    return J({"environment": "NH DEMO (모의투자) — REAL trading is not implemented",
              "mode": (last or {}).get("mode", "NOT_RUNNING"), "last_step": last, "events": ev[-100:],
              "connection_check": read_json(STATE / "connection_check.json"), "approval": {k: appr.get(k) for k in
              ("valid", "reason", "strategy_id", "approved_by", "expires_at", "symbols")},
              "kill_switch": kill_switch_on(), "risk_limits": RiskConfig().__dict__ | {"allowed_symbols": []},
              "leg_risk_policy": leg_risk_policy(), "reconciliation": read_json(STATE / "reconciliation.json"),
              "strategies": art("backtest/strategies.json", [])})


@app.get("/api/library")
def library():
    return J({"evidence": evidence.all_evidence(), "lineage": art("graph/lineage.json", {"nodes": [], "edges": []}),
              "strategies": art("backtest/strategies.json", [])})


@app.get("/api/trace/{fid}")
def trace(fid: str):
    """Paper -> Relation -> Hypothesis -> Factor -> Validation -> Strategy -> (Signal -> Order -> Fill -> PnL)."""
    f = next((x for x in art("factors/registry.json", []) if x["factor_id"] == fid), None)
    if f is None:
        raise HTTPException(404, "unknown factor")
    rels = art("graph/relations_all.json", {})
    rl = [x for k in ("llm", "brief", "statistical") for x in rels.get(k, []) if x["relation_id"] in (f.get("relation_ids") or [])]
    ev_ids = set(f.get("source_references") or []) | {e for r in rl for e in (r.get("supporting_evidence") or [])}
    evid = [e for e in evidence.all_evidence() if e["id"] in ev_ids]
    sig = [e for e in _events(100000) if e.get("factor_id") == fid]
    return J({"evidence": evid, "relations": rl, "factor": {k: f.get(k) for k in (
        "factor_id", "hypothesis", "economic_mechanism", "mathematical_formula", "factor_calculation", "state",
        "reasons", "selected_config", "llm_call_id")}, "strategy": f.get("strategy"), "signals": sig[-50:],
        "backtest_trades": art(f"backtest/trades/{fid.replace('>', '_to_')}.json", [])[-30:],
        "note": "Explanations come from records written before trading (hypothesis, relation, validation); no "
                "post-hoc LLM explanation is generated."})


# ------------------------------------------------------------------------------------------------ paper track
PAPER_BOOKS = {"daily_oo": "paper/paper_daily_oo.json", "daily_cc": "paper/paper_daily_cc.json",
               "intraday": "paper/paper_intraday.json"}


@lru_cache(maxsize=8)
def _paper_cached(book: str, mtime: float):
    return read_json(ARTIFACTS / PAPER_BOOKS[book], {})


def _paper(book: str) -> dict:
    if book not in PAPER_BOOKS:
        raise HTTPException(400, "book must be daily_oo | daily_cc | intraday")
    p = ARTIFACTS / PAPER_BOOKS[book]
    return _paper_cached(book, p.stat().st_mtime if p.exists() else 0.0)


@app.get("/api/paper/summary")
def paper_summary():
    s = art("paper/paper_summary.json", {})
    out = {"summary": s, "books": {}}
    for book in PAPER_BOOKS:
        d = _paper(book)
        if not d:
            continue
        arms = {}
        for r in d.get("factors", []):
            a = arms.setdefault(r["arm"], {"n": 0, "valid": 0, "states": {}})
            a["n"] += 1
            a["valid"] += r["state"] == "VALID"
            a["states"][r["state"]] = a["states"].get(r["state"], 0) + 1
        multi = {arm: {k: {per: {kk: v.get(kk) for kk in ("ann_return", "sharpe", "max_drawdown", "total", "n")}
                           for per, v in val.items() if per in ("train", "validation", "oos")}
                       for k, val in mm.items() if isinstance(val, dict) and "oos" in val}
                 for arm, mm in d.get("multi", {}).items()}
        out["books"][book] = {"arms": arms, "multi": multi, "ipca": d.get("ipca"), "feasibility": d.get("feasibility")}
    return J(out)


@app.get("/api/paper/factors")
def paper_factors_list(book: str = "daily_oo"):
    d = _paper(book)
    rows = []
    for r in d.get("factors", []):
        rows.append({k: r.get(k) for k in ("factor_id", "factor_name", "arm", "state", "reasons", "status", "expr",
                                           "abbr", "implementation_note", "economic_meaning", "mathematical_formula",
                                           "origin", "turnover_ls", "rank_ic", "factor_category", "llm_model")}
                    | {"perf": r.get("perf"), "gross_ls": r.get("gross_ls")})
    return J({"book": book, "rows": rows})


@app.get("/api/paper/factor/{fid}")
def paper_factor(fid: str, book: str = "daily_oo"):
    d = _paper(book)
    r = next((x for x in d.get("factors", []) if x["factor_id"] == fid), None)
    if r is None:
        raise HTTPException(404, "unknown factor")
    ranking = (d.get("ranking_last") or {}).get(fid)
    return J({"factor": r, "ranking_last": ranking})


@app.get("/api/paper/multi")
def paper_multi(book: str = "daily_oo", arm: str = "B1+B2", variant: str = "static", side: str = "ls"):
    d = _paper(book)
    mm = d.get("multi", {}).get(arm)
    if not mm:
        raise HTTPException(404, "arm not available in this book")
    key = f"{variant}_{side}"
    base, stressed = mm.get(key + "_base"), mm.get(key + "_stressed")
    if base is None:
        raise HTTPException(400, "variant must be static | dynamic_ls | dynamic_lo and side ls | lo")
    return J({"arm": arm, "variant": variant, "side": side, "factors": mm.get("factors"),
              "static_polarity": mm.get("static_polarity"), "base": {k: v for k, v in base.items() if k != "series"},
              "stressed": {k: v for k, v in stressed.items() if k != "series"}, "series": base.get("series"),
              "contrib": mm.get(key + "_base_contrib"), "last_weights": mm.get(key + "_base_last_weights"),
              "feasibility": (d.get("feasibility") or {}).get(arm) if variant == "static" and side == "ls" else None,
              "arms": sorted(d.get("multi", {}).keys())})


@app.get("/api/paper/b1")
def paper_b1():
    return J(art("paper/b1_audit.json", []))


@app.get("/api/tracks/summary")
def tracks_summary():
    """Overnight multi-track phase (exploratory): Track A (OV / KR daily cross-sectional), Track B (intraday graph
    book, v2 + re-costing + low-turnover), Track C (daily ranks -> one 15-18 KST trade per day), universe-v2."""
    ta = {}
    for book in ("OV", "KR"):
        s = art(f"track_a/{book}/summary.json")
        if s:
            m = art(f"track_a/{book}/multi.json", {})
            f = art(f"track_a/{book}/factors.json", [])
            ta[book] = {"summary": s, "multi": {arm: {k: {kk: vv for kk, vv in v.items() if kk not in ("series_C3",)}
                                                      for k, v in mm.items() if isinstance(v, dict)}
                                               for arm, mm in m.items()},
                        "factors": [{k: r.get(k) for k in ("factor_id", "arm", "state", "reasons", "status", "turnover_ls",
                                                           "rank_ic_oo", "n_products_mean")}
                                    | {"perf": {ck: r["perf"][ck] for ck in ("ls_C0", "ls_C3", "ls_C4", "lo_C3")} if r.get("perf") else None}
                                    for r in f]}
    tb = art("track_b/summary.json")
    if tb:
        tb = {k: v for k, v in tb.items() if k != "lowturn"} | {"lowturn": {"by_group_book": tb["lowturn"]["by_group_book"],
                                                                         "rules": tb["lowturn"]["rules"]}}
    return J({"track_a": ta, "track_b": tb, "track_c": art("track_c/summary.json"),
              "universe_v2": art("universe/universe_v2.json"), "integrity": art("integrity/integrity_report.json"),
              "preregistration": art("overnight/preregistration.json"), "comparison": art("overnight/cross_track.json"),
              "forward": {"protocol": art("forward/protocol.json"), "design_freeze": {k: (art("../configs/frozen_design.json") or {}).get(k)
                                                                                      for k in ("frozen_at", "forward_start", "design_sha256")}}})


@app.get("/api/tracks/series")
def tracks_series(track: str = "A", book: str = "OV", arm: str = "ALL", variant: str = "static_ls"):
    """Daily net/gross series for charts (Track A multi-factor; Track C selected filter)."""
    if track == "A":
        m = art(f"track_a/{book}/multi.json", {})
        v = (m.get(arm) or {}).get(variant) or {}
        return J({"series": v.get("series_C3", []), "contracts": v.get("contracts_C3"), "turnover": v.get("turnover")})
    if track == "C":
        tr = art("track_c/trades_selected.json", [])
        rows = [t for t in tr if t.get("arm") == arm]
        return J({"trades": rows[-600:]})
    raise HTTPException(400, "track must be A or C")


@app.get("/api/track1/summary")
def track1_summary():
    """Track 1 paper-fidelity dataset audit (separate study; does not change Track A/B/C or the forward protocol)."""
    import csv as _csv
    rep = PKG / "reports" / "track1_dataset_audit"

    def rows(name, limit=400):
        f = rep / name
        return list(_csv.DictReader(f.open(encoding="utf-8")))[:limit] if f.exists() else []
    yearly = ARTIFACTS / "track1_dataset" / "quality" / "cross_section_by_year.csv"
    probe = art("track1_dataset/raw/nh_probe/probe_results.json", {}) or {}
    return J({"summary": art("track1_dataset/quality/track1_summary.json"),
              "yearly": list(_csv.DictReader(yearly.open(encoding="utf-8"))) if yearly.exists() else [],
              "subset_counts": art("track1_dataset/quality/subset_counts.json"),
              "probe": [{k: r.get(k) for k in ("market", "label", "kind", "sym", "status", "rows", "first", "last", "error")}
                        for r in probe.get("results", [])],
              "reconciliation": rows("SOURCE_RECONCILIATION.csv"), "providers": rows("DATA_PROVIDER_COMPARISON.csv"),
              "schema": rows("PAPER_SCHEMA_MAPPING.csv"), "factor_recovery": rows("FACTOR_RECOVERY_MATRIX.csv"),
              "verdict": "DATA_NO_GO", "verdict_text": "데이터 양(기간·횡단면)은 축소 연구 기준을 넘었지만 최소 변수 목표(기간구조)와 "
              "원 논문의 선물 고유 변수(현물·basis·premium·거래대금)가 부족해 신규 LLM 팩터 생성은 보류",
              "reports": sorted(p.name for p in rep.glob("*.md")) if rep.exists() else []})


@app.get("/api/track1/phase2")
def track1_phase2():
    """Track 1 Phase 2 (overseas): Databento cost quote, NH connected roll/settlement audit, factor re-evaluation."""
    import csv as _csv
    rep = PKG / "reports" / "track1_dataset_audit"

    def rows(name, limit=400):
        f = rep / name
        return list(_csv.DictReader(f.open(encoding="utf-8")))[:limit] if f.exists() else []
    q = art("track1_dataset/quality/databento_quote.json", {}) or {}
    ra = art("track1_dataset/quality/roll_audit.json", {}) or {}
    fe = art("track1_dataset/factor_eval/summary.json", {}) or {}
    return J({"databento": {k: q.get(k) for k in ("generated_at", "source", "unit_price_usd_per_gb", "plans", "free_credit",
                                                  "glbx_history_from", "nh_mapping_differences", "aggregate")},
              "roll_audit": {k: ra.get(k) for k in ("generated_at", "g1_products", "g1_events", "g2_events", "I3_volume", "roll_jump_g1")}
              | {"I1": {k: (ra.get("I1_settlement") or {}).get(k) for k in ("mean_matched_share_non_roll", "min_matched_share_non_roll", "pass")},
                 "I2": {k: (ra.get("I2_roll") or {}).get(k) for k in ("verified_products", "status_counts", "pooled_oos_within1")},
                 "I4": {k: (ra.get("I4_cross_endpoint") or {}).get(k) for k in ("pooled_matched_share", "min_matched_share", "products_below_0_99", "pass")}},
              "roll_rules": rows("NH_ROLL_RULES.csv"), "volume_definition": rows("NH_VOLUME_DEFINITION.csv"),
              "factor_eval": {k: fe.get(k) for k in ("status", "integrity_gate", "aggregate", "old_vs_new", "regimes", "tests_total")},
              "verdict": "DATA_NO_GO (overseas, unchanged)"})


@app.get("/api/track1/kr")
def track1_kr():
    """Track 1 domestic re-scope: KRX futures panel from data.go.kr (aggregate statistics only; raw rows are not served)."""
    import csv as _csv
    rep = PKG / "reports" / "track1_dataset_audit"

    def rows(name, limit=400):
        f = rep / name
        return list(_csv.DictReader(f.open(encoding="utf-8")))[:limit] if f.exists() else []
    au = art("track1_dataset/kr/kr_audit.json", {}) or {}
    return J({"summary": art("track1_dataset/kr/kr_summary.json"), "gates": art("track1_dataset/kr/kr_gates.json"),
              "factors": art("track1_dataset/kr/kr_factors.json"),
              "audit": {"checks": au.get("checks"), "amount_ratio_quantiles": au.get("amount_ratio_quantiles"), "K6": au.get("K6"),
                        "K7": {k: (au.get("K7") or {}).get(k) for k in ("match_share", "days_compared")},
                        "nh_products_compared": len(au.get("nh_comparison") or [])},
              "by_year": rows("KR_CROSS_SECTION_BY_YEAR.csv"), "environments": rows("KR_DATA_ENVIRONMENT_COMPARISON.csv"),
              "failure_causes": rows("KR_FAILURE_CAUSES_STATUS.csv"), "paper40": rows("KR_PAPER40_RECOVERY.csv"),
              "computability": rows("KR_FACTOR_COMPUTABILITY.csv")})


@app.get("/api/track1/kr_llm")
def track1_kr_llm():
    """Track 1 domestic LLM factor discovery: frozen protocol, execution audit, factor re-verification, GPT pilot."""
    import csv as _csv
    rep = PKG / "reports" / "track1_dataset_audit"

    def rows(name, limit=400):
        f = rep / name
        return list(_csv.DictReader(f.open(encoding="utf-8")))[:limit] if f.exists() else []
    pf = art("track1_dataset/kr_llm/pilot_factors.json", {}) or {}
    keep = ("factor_id", "factor_name", "economic_meaning", "mathematical_formula", "expr", "columns_used", "dsl_accessors_used",
            "dsl_valid", "technically_valid", "uses_two_columns", "missing_rate_eligible", "coverage_median_series",
            "lookahead_prefix_test", "max_abs_rank_corr_existing", "most_similar_existing", "duplicate_of_existing")
    ev = [r for r in rows("KR_FACTOR_EVALUATION.csv", 2000) + rows("KR_PILOT_FACTOR_EVALUATION.csv", 200) if r.get("universe") == "KR_PAPER"]
    cols = ("arm", "factor_id", "ls_primary_C0_full_sharpe", "ls_primary_C0_full_t", "ls_primary_CKR_full_sharpe",
            "ls_primary_CKR_historical_pre_gpt4o_cutoff_sharpe", "ls_primary_CKR_post_gpt4o_cutoff_sharpe", "ls_nh_open_C0_full_sharpe",
            "ls_int1bn_CKR_full_sharpe", "ls_turnover", "rank_ic_mean", "bh_q_within_arm")
    return J({"protocol": read_json(CONFIGS / "track1_kr_protocol.json", {}), "freeze": art("track1_dataset/kr_freeze/FREEZE.json", {}),
              "exec_audit": art("track1_dataset/kr/kr_exec_audit.json", {}), "eval": art("track1_dataset/kr_eval/summary.json", {}),
              "pilot_eval": art("track1_dataset/kr_eval/pilot_summary.json", {}),
              "pilot": {k: pf.get(k) for k in ("model", "pilot_cost_usd", "budget_after", "n_turns", "selection_note")}
              | {"factors": [{k: f.get(k) for k in keep} for f in pf.get("factors", [])]},
              "factor_rows": [{k: r.get(k) for k in cols} for r in ev], "plan": art("track1_dataset/kr_llm/plan_40.json", {})})


@app.get("/api/track1/paper40")
def track1_paper40():
    """Track 1 Paper-40 fidelity audit: 40 Table B1 factors, frozen definitions, E1-E4 single and multi-factor results."""
    import csv as _csv
    rep = PKG / "reports" / "track1_dataset_audit"

    def rows(name, limit=600):
        f = rep / name
        return list(_csv.DictReader(f.open(encoding="utf-8")))[:limit] if f.exists() else []
    keep = ("row", "abbr", "class", "class_label", "assumptions", "vs_existing", "validation", "missing_rate_eligible",
            "lookahead_prefix_test", "max_abs_rank_corr_existing")
    single = [r for r in rows("PAPER40_SINGLE_FACTOR_E1_E4.csv")]
    sh = {}
    for r in single:
        sh.setdefault(r["row"], {})[r["condition"]] = r.get("LS_evaluation_sharpe")
    summ = art("track1_dataset/paper40/summary.json", {}) or {}
    return J({"config": {k: v for k, v in (read_json(CONFIGS / "track1_paper40.json", {}) or {}).items() if k != "factors"},
              "factors": [{k: r.get(k) for k in keep} | {"sharpe_eval": sh.get(r["row"], {})} for r in rows("PAPER40_RECLASSIFICATION.csv")],
              "by_condition": summ.get("by_condition"), "consistency_check": summ.get("consistency_check"),
              "multi": rows("PAPER40_MULTI_FACTOR_E1_E4.csv"), "diagnostics": rows("PAPER40_DIAGNOSTICS.csv"),
              "curves": art("track1_dataset/paper40/multi_curves.json", {})})


@app.get("/api/track1/lowcost")
def track1_lowcost():
    """Track 1 low-cost KRX universe study: product cost matrix, PIT universe counts, backtests, cost sensitivity."""
    import csv as _csv
    rep = PKG / "reports" / "track1_lowcost"

    def rows(name, limit=5000):
        f = rep / name
        return list(_csv.DictReader(f.open(encoding="utf-8")))[:limit] if f.exists() else []
    bt = rows("LOW_COST_UNIVERSE_BACKTEST.csv")
    keep = ("universe", "group", "method", "portfolio", "timing", "paper_reproduction", "executable", "positions_mean", "gross_sharpe_eval",
            "turnover_daily", "breakeven_cost_per_side_bp", "avg_C3_per_side_bp_traded", "net_sharpe_PAPER_OW", "net_sharpe_PAPER_RT",
            "net_sharpe_C1", "net_sharpe_C2", "net_sharpe_C3", "net_sharpe_C4", "net_pnl_krw_per_year_C3", "gross_sharpe_recent_1y")
    return J({"config": read_json(CONFIGS / "track1_lowcost.json", {}), "matrix_summary": art("track1_dataset/lowcost/matrix.json", {}),
              "products": rows("KR_PRODUCT_COST_MATRIX.csv"), "counts": rows("LOW_COST_UNIVERSE_COUNTS.csv"),
              "backtest": [{k: r.get(k) for k in keep} for r in bt if r.get("group") in ("MULTI_AB", "MULTI_AB_NH")],
              "sensitivity": rows("TRANSACTION_COST_SENSITIVITY.csv"), "feasibility": art("track1_dataset/lowcost/nh_feasibility.json", {})})


@app.get("/api/china")
def china_replication():
    """China paper replication (cn-replication-1.0) and US transfer gate: universe, paper reference, single / multi results, gates."""
    import csv as _csv
    rep = PKG / "reports" / "china_replication"

    def rows(name, keep=None, where=None, limit=20000):
        f = rep / name
        if not f.exists():
            return []
        out = []
        for r in _csv.DictReader(f.open(encoding="utf-8")):
            if where and not where(r):
                continue
            out.append({k: r.get(k) for k in keep} if keep else r)
            if len(out) >= limit:
                break
        return out

    def num(rs):
        for r in rs:
            for k, v in r.items():
                try:
                    r[k] = float(v) if v not in (None, "") and k not in ("factor_id", "abbr", "class", "timing", "period", "universe", "group", "portfolio",
                                                                         "variety", "product", "exchange", "asset_class", "relation", "us_codes", "note") else (v if v != "" else None)
                except ValueError:
                    pass
        return rs
    mkeep = ("universe", "group", "n_factors", "portfolio", "timing", "period", "turnover", "gross_exposure", "breakeven_bp_per_side",
             "C0_sharpe", "C0_ann_geo", "C0_mdd", "C0_t_nw", "C1P_sharpe", "C1a_sharpe", "C1b_sharpe", "C2_sharpe", "C3_sharpe", "C4_sharpe", "C5_sharpe",
             "C1P_ann_geo", "C3_ann_geo")
    skeep = ("factor_id", "row", "abbr", "class", "timing", "period", "polarity_sign", "turnover_ls", "LS_C0_sharpe", "LS_C0_ann_geo", "LS_C0_t_nw",
             "LO_C0_sharpe", "LS_C1P_sharpe", "LS_C4_sharpe", "LS_pol_C0_sharpe", "IC", "IR", "RankIC")
    curves = art("china_replication/curves.json", {})
    kr = art("track1_dataset/paper40/summary.json", {})
    return J({"config": read_json(CONFIGS / "china_replication.json", {}), "gates": art("china_replication/gates.json", {}),
              "dataset": art("china_replication/dataset_summary.json", {}), "build": art("china_replication/cn_build.json", {}),
              "paper": art("china_replication/paper_reference.json", {}), "us": art("china_replication/us_feasibility.json", {}),
              "ipca_fit": art("china_replication/ipca.json", {}), "robust": art("china_replication/robustness.json", {}),
              "universe": num(rows("CHINA_UNIVERSE.csv")), "mapping": rows("CHINA_US_PRODUCT_MAPPING.csv"), "counts": num(rows("CHINA_CROSS_SECTION_COUNTS.csv")),
              "paper_tables": num(rows("PAPER_REFERENCE_TABLES.csv", ("table", "period", "portfolio", "factor", "metric", "value"))),
              "single": num(rows("CHINA_SINGLE_FACTOR_RESULTS.csv", skeep, lambda r: r["universe"] == "CN-FULL")),
              "multi": num(rows("CHINA_MULTI_FACTOR_RESULTS.csv", mkeep)), "ipca": num(rows("CHINA_IPCA_RESULTS.csv")),
              "yearly": num(rows("CHINA_YEARLY.csv")), "robustness": num(rows("CHINA_ROBUSTNESS.csv", ("timing", "period", "portfolio", "cost", "variant", "sharpe", "t_nw"))),
              "curves": {k: v for k, v in curves.items() if "|F-AB|" in k},
              "korea_reference": [m for m in kr.get("multi", []) if m.get("group") == "MULTI_AB"]})


@app.get("/api/llm/budget")
def llm_budget():
    from futures_alpha_graph.research import llm
    return J(llm.budget_status())


# ------------------------------------------------------------------------------------------------ static
app.mount("/static", StaticFiles(directory=str(FRONT)), name="static")


@app.get("/api/cost_aware")
def cost_aware_factors():
    """Cost-aware LLM factor discovery for Korean futures (caf-1.0): factors, validation, evaluation, tests, selection."""
    import csv as _csv
    rep = PKG / "reports" / "cost_aware_factors"
    TEXT = {"factor_id", "experiment_group", "group", "class", "policy", "timing", "E4_timing", "formula_dsl", "formula_raw", "factor_name",
            "economic_hypothesis", "economic_mechanism", "declared_direction", "fail_stage", "V1", "V2", "V3", "V4", "V5", "V6", "V1_reason",
            "V2_reason", "V2_warnings", "V4_duplicate_of", "V4_most_correlated", "nh_computability", "accessors", "output_dimension",
            "execution_timing_E4", "related_research", "failure_conditions", "expected_signal_persistence", "turnover_rationale",
            "transaction_cost_considerations", "product", "asset_class", "study_group", "item", "status", "source_or_reason", "fold", "basis",
            "instrument", "execution_contract", "test_fold", "is_E4", "paper_id", "title", "authors", "venue", "doi_or_arxiv", "topic", "verified",
            "korea_applicability", "first_date", "last_date", "nh_status_reason", "C5_bp", "roll_cost", "code", "margin", "listed_now",
            "nh_connected_series", "eligible_last_session", "bh_sig_pos", "suggested_holding_days", "declared_horizon", "lookback_days"}

    def rows(name, keep=None, where=None, limit=50000):
        f = rep / name
        if not f.exists():
            return []
        out = []
        for r in _csv.DictReader(f.open(encoding="utf-8")):
            if where and not where(r):
                continue
            r = {k: r.get(k) for k in keep} if keep else dict(r)
            for k, v in r.items():
                if k not in TEXT and v not in (None, ""):
                    try:
                        r[k] = float(v)
                    except ValueError:
                        pass
                elif v == "":
                    r[k] = None
            out.append(r)
            if len(out) >= limit:
                break
        return out
    bkeep = ("factor_id", "group", "class", "policy", "timing", "is_E4", "horizon", "sharpe_gross", "sharpe_C0", "sharpe_C1", "sharpe_C2",
             "sharpe_C3", "sharpe_C4", "ann_C3", "turnover", "holding_days", "breakeven_bp", "mdd_C3", "folds_positive_C3", "trades", "gross_exposure",
             "nw_t_C3", "max_instrument_pnl_share")
    sel = art("cost_aware_factors/selection.json", {})
    return J({"config": read_json(CONFIGS / "cost_aware_factors.json", {}), "features": art("cost_aware_factors/features_summary.json", {}),
              "factors": rows("ALL_FACTORS.csv"), "validation": rows("FACTOR_VALIDATION_RESULTS.csv"),
              "backtest": rows("FACTOR_BACKTEST_RESULTS.csv", bkeep, lambda r: r["is_E4"] == "True"),
              "timing": rows("FACTOR_BACKTEST_RESULTS.csv", ("factor_id", "group", "class", "policy", "timing", "sharpe_gross", "sharpe_C3"), lambda r: r["policy"] in ("P0", "P2")),
              "ic": rows("FACTOR_IC_RESULTS.csv"), "decay": rows("FACTOR_SIGNAL_DECAY.csv"),
              "groups": rows("EXPERIMENT_GROUP_COMPARISON.csv"), "classes": rows("ASSET_CLASS_COMPARISON.csv"),
              "tests": read_json(rep / "HYPOTHESIS_TESTS.json", {}), "selection": {k: v for k, v in sel.items()},
              "selected": read_json(rep / "SELECTED_FACTORS.json", {}), "nh": art("cost_aware_factors/nh_feasibility.json", {}),
              "robust": rows("ROBUSTNESS_BY_REGIME.csv"), "universe": rows("ASSET_CLASS_UNIVERSE.csv"), "availability": rows("DATA_AVAILABILITY_MATRIX.csv"),
              "costs": rows("TRANSACTION_COST_MATRIX.csv"), "papers": rows("PAPER_EVIDENCE.csv", ("paper_id", "title", "authors", "venue", "year", "doi_or_arxiv", "topic", "verified", "korea_applicability")),
              "verdict": read_json(rep / "VERDICT.json", {}), "generation": rows("FACTOR_GENERATION_COSTS.csv")})


@app.get("/")
def index():
    return FileResponse(FRONT / "index.html")
