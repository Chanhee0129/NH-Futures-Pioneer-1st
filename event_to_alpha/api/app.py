"""Event-to-Alpha Quant Data API + website (FastAPI). Read-only research service; there is no order endpoint.

python -m event_to_alpha.api.app            # http://127.0.0.1:8797  (docs at /docs, OpenAPI at /openapi.json)
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd
import requests
from fastapi import Body, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from event_to_alpha import config as C
from event_to_alpha.graph import cross_market as G
from event_to_alpha.query import engine as Q
from event_to_alpha.research import engine as E

WEB = C.PKG / "web"
RES = C.DATA / "results"
PORT = 8797
app = FastAPI(title="Event-to-Alpha Quant Data API", version="1.0.0",
              description="US macro events -> Cross-Market Graph -> Korean financial futures. Research data product; "
                          "validation status is attached to every response. No order execution.")

SOURCES = {
    "krx": "KRX futures daily via data.go.kr FSC API (KOGL type 4: no redistribution of raw rows)",
    "us": "FRED (S&P 500, NASDAQ-100, DGS2, DGS10, VIXCLS) + NH overseas DX continuous",
    "news": "GDELT Global Frontpage Graph hourly snapshots (headline text only; publisher copyright)",
    "official": "ALFRED first prints (BLS/BEA/DOL series) + federalreserve.gov FOMC pages",
    "llm": f"local {C.OLLAMA_MODEL}, prompt {C.LLM_PROMPT_VERSION}",
}


def clean(o):
    if isinstance(o, dict):
        return {k: clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [clean(v) for v in o]
    if isinstance(o, (float, np.floating)):
        return None if (math.isnan(o) or math.isinf(o)) else float(o)
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.bool_,)):
        return bool(o)
    if isinstance(o, (pd.Timestamp, datetime)):
        return o.isoformat()
    return o


def env(data, *, sources=("krx", "us"), as_of=None, validation="RESEARCH_ONLY", missing=None, extra=None):
    meta = {"data_sources": [SOURCES[s] for s in sources], "analysis_cutoff": as_of or f"{C.INFO_CUTOFF_KST} KST of each Korean trading day",
            "model_version": C.MODEL_VERSION, "llm_model": C.OLLAMA_MODEL, "protocol_version": C.PROTOCOL_VERSION,
            "validation_status": validation, "missing": missing or [], "generated_at": datetime.now(timezone.utc).isoformat()}
    meta.update(extra or {})
    return JSONResponse(clean({"meta": meta, "data": data}))


# ----------------------------------------------------------------------------- loaders
@lru_cache(maxsize=1)
def design() -> pd.DataFrame:
    return pd.read_parquet(C.DATA / "design.parquet")


@lru_cache(maxsize=1)
def events() -> dict:
    out = {}
    p = C.DATA / "events.jsonl"
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            out[r["event_id"]] = r
    return out


@lru_cache(maxsize=1)
def news_items() -> pd.DataFrame:
    p = C.DATA / "NEWS_ITEMS.parquet"
    return pd.read_parquet(p) if p.exists() else pd.DataFrame()


@lru_cache(maxsize=1)
def official() -> pd.DataFrame:
    o = pd.read_parquet(C.DATA / "official_events.parquet")
    o["kr_date"] = pd.to_datetime(o.kr_date)
    return o


def out_json(name):
    p = C.OUT / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def out_csv(name):
    p = C.OUT / name
    return pd.read_csv(p).replace({np.nan: None}).to_dict("records") if p.exists() else []


@lru_cache(maxsize=16)
def fc(sample: str, arm: str) -> pd.DataFrame | None:
    p = RES / f"fc_{sample}_{arm}.parquet"
    return pd.read_parquet(p) if p.exists() else None


@lru_cache(maxsize=16)
def daily(sample: str, arm: str) -> pd.DataFrame | None:
    p = RES / f"daily_{sample}_{arm}.parquet"
    return pd.read_parquet(p) if p.exists() else None


@lru_cache(maxsize=16)
def trades(sample: str, arm: str) -> pd.DataFrame | None:
    p = RES / f"trades_{sample}_{arm}.parquet"
    return pd.read_parquet(p) if p.exists() else None


def gate_of(sample, arm):
    for r in out_csv("BASELINE_COMPARISON.csv"):
        if r["sample"] == sample and r["arm"] == arm:
            return r.get("gate") or "RESEARCH_ONLY"
    return "NOT_RUN"


# ----------------------------------------------------------------------------- customer API
@app.get("/events", tags=["events"], summary="List daily event records")
def list_events(start: str | None = None, end: str | None = None, shock: str | None = Query(None, description="INFLATION|GROWTH|MONETARY_POLICY|OTHER"),
                limit: int = 500):
    rows = []
    for r in events().values():
        if start and r["kr_date"] < start or end and r["kr_date"] > end:
            continue
        if shock and not any(s.get("shock_type") == shock for s in r.get("shocks", [])):
            continue
        rows.append({k: r.get(k) for k in ("event_id", "kr_date", "event_type", "primary_shock", "risk_sentiment", "uncertainty",
                                           "analysis_status", "n_headlines", "official_event_ids", "available_at")}
                    | {"shocks": [{k: s.get(k) for k in ("shock_type", "direction", "intensity", "mechanism")} for s in r.get("shocks", [])],
                       "candidates": [c["asset"] for c in r.get("affected_asset_candidates", [])]})
    rows.sort(key=lambda x: x["kr_date"])
    miss = [] if rows else ["no LLM event records (news sample not processed)"]
    return env(rows[-limit:], sources=("news", "official", "llm"), validation="LLM_STRUCTURED_EVIDENCE (hypotheses, not causal facts)", missing=miss)


@app.get("/events/{event_id}", tags=["events"], summary="Full event record with evidence")
def get_event(event_id: str):
    r = events().get(event_id)
    if r is None:
        raise HTTPException(404, "event not found")
    ni = news_items()
    items = ni[ni.kr_date == r["kr_date"]].to_dict("records") if len(ni) else []
    off = official()
    oe = off[off.kr_date == pd.Timestamp(r["kr_date"])][["official_event_id", "event_type", "release_date", "release_time_et", "value",
                                                          "prev_value_same_vintage", "change_vs_prev", "unit", "source_url"]].to_dict("records")
    d = design()
    kr = d[d.date == pd.Timestamp(r["kr_date"])][["asset", "gap_ret", "oc_ret", "contract_id"]].to_dict("records")
    return env({**r, "news_items": items, "official_releases": oe, "kr_outcomes_after_close": kr}, sources=("news", "official", "llm", "krx"),
               validation="LLM_STRUCTURED_EVIDENCE", as_of=r.get("available_at"),
               missing=["market consensus", "article full text (headline only)"],
               extra={"licence_note": "headline text is shown for research display with a source link; not redistributable"})


def graph_for_date(date: str | None):
    stats = out_json("GRAPH_EDGE_STATS.json") or []
    nodes = [dict(n) for n in G.NODES]
    edges = [dict(e) for e in G.EDGES] + stats
    day = None
    active, cands, ev = [], [], None
    if date:
        t = pd.Timestamp(date)
        d = design()
        dd = d[d.date == t]
        if dd.empty:
            raise HTTPException(404, "not a Korean trading day in the panel")
        day = {"date": date}
        u = dd.iloc[0]
        vals = {"US_2Y": u.us_dy2_bp, "US_10Y": u.us_dy10_bp, "US_SPX": u.us_spx_ret * 100, "US_NDX": u.us_ndx_ret * 100,
                "US_VIX": u.us_dvix, "US_DOLLAR": u.us_dx_ret * 100 if pd.notna(u.us_dx_ret) else None}
        units = {"US_2Y": "bp", "US_10Y": "bp", "US_SPX": "%", "US_NDX": "%", "US_VIX": "pt", "US_DOLLAR": "%"}
        for n in nodes:
            if n["id"] in vals:
                n["value"], n["unit"] = vals[n["id"]], units[n["id"]]
            if n["id"] in C.ASSETS:
                r = dd[dd.asset == n["id"]]
                if len(r):
                    n["gap_bp_priced_before_entry"] = float(r.gap_ret.iloc[0] * 1e4) if pd.notna(r.gap_ret.iloc[0]) else None
                    n["oc_bp_realised_after_close"] = float(r.oc_ret.iloc[0] * 1e4) if pd.notna(r.oc_ret.iloc[0]) else None
        ev = events().get(f"E2A-{t:%Y%m%d}")
        off = official()
        day["official"] = off[off.kr_date == t][["official_event_id", "event_type", "change_vs_prev", "unit"]].to_dict("records")
        if ev:
            active = [s for s in ev.get("shocks", []) if s.get("direction") in ("UP", "DOWN", "MIXED")]
            cands = ev.get("affected_asset_candidates", [])
            day["event_id"] = ev["event_id"]
        else:
            # official-only day: shock types from the calendar, direction unknown
            m = {"CPI": "INFLATION", "PPI": "INFLATION", "PCE": "INFLATION", "NFP": "GROWTH", "GDP": "GROWTH", "JOBLESS_CLAIMS": "GROWTH",
                 "FOMC_STATEMENT": "MONETARY_POLICY", "FOMC_MINUTES": "MONETARY_POLICY"}
            sts = sorted({m[x["event_type"]] for x in day["official"]})
            active = [{"shock_type": s, "direction": "UNKNOWN", "evidence_ids": [], "source": "official calendar"} for s in sts]
            cands = G.candidates_for_shocks(sts)
        act_nodes = {G.SHOCK_NODE[s["shock_type"]] for s in active if s["shock_type"] in G.SHOCK_NODE}
        on_path = set()
        for en in act_nodes:
            for p in G.paths_from(en):
                for e in p:
                    on_path.add(e["edge_id"])
        for e in edges:
            base_id = e["edge_id"].split(":", 1)[-1]
            e["active_today"] = base_id in on_path or e["edge_id"] in on_path
        for n in nodes:
            n["active_today"] = n["id"] in act_nodes or any(e["active_today"] and (e["source_node"] == n["id"] or e["target_node"] == n["id"]) for e in edges)
        day["active_shocks"] = active
        day["candidates"] = cands
    return {"nodes": nodes, "edges": edges, "day": day}


@app.get("/graph", tags=["graph"], summary="Cross-Market Graph (optionally activated for a date)")
def get_graph(date: str | None = None):
    g = graph_for_date(date)
    val = "ECONOMIC_HYPOTHESIS edges are a priori; OBSERVED_ASSOCIATION edges carry HAC CIs; predictive edges VALIDATED only if OOS test passed"
    return env(g, sources=("krx", "us", "official", "llm"), validation=val)


@app.get("/graph/edges/{edge_id:path}", tags=["graph"], summary="One edge with evidence and statistics")
def get_edge(edge_id: str):
    g = graph_for_date(None)
    hits = [e for e in g["edges"] if e["edge_id"] == edge_id]
    if not hits:
        raise HTTPException(404, "edge not found")
    e = hits[0]
    rel = [x for x in g["edges"] if x["source_node"] == e["source_node"] and x["target_node"] == e["target_node"] and x["edge_id"] != edge_id]
    refs = {r["ref_id"]: r for r in (pd.read_csv(C.OUT / "PAPER_EVIDENCE.csv").to_dict("records") if (C.OUT / "PAPER_EVIDENCE.csv").exists() else [])}
    return env({"edge": e, "related_edges": rel, "papers": [refs.get(p, {"ref_id": p}) for p in e.get("paper_references", [])]},
               validation=e.get("validation_status", "UNKNOWN"))


@app.post("/research/query", tags=["query"], summary="Natural-language research question -> QuerySpec -> execution")
def research_query(payload: dict = Body(..., examples=[{"question": "미국 고용시장 둔화 이벤트 이후 국내 국채선물의 수익률을 분석해 줘."}])):
    q = str(payload.get("question", "")).strip()
    if not q and "spec" not in payload:
        raise HTTPException(400, "question or spec required")
    if "spec" in payload:
        parsed = {"spec": payload["spec"], "parser": "USER_SPEC", "llm_errors": []}
    else:
        parsed = Q.parse(q, use_llm=bool(payload.get("use_llm", True)))
    res = Q.run(parsed["spec"])
    status = res.get("status")
    return env({"question": q, **parsed, "result": res}, sources=("krx", "us", "official", "llm"),
               validation="EXPLORATORY_USER_QUERY" if status == "OK" else status)


@app.post("/backtests", tags=["backtest"], summary="Re-run a pre-registered arm under a cost scenario / capital")
def run_backtest(payload: dict = Body(..., examples=[{"sample": "NEWS_COMMON", "arm": "B3", "cost": "C3", "capital": 1000000000}])):
    s, a = payload.get("sample", "FULL_QUANT"), payload.get("arm", "B1")
    cost, cap = payload.get("cost", "C3"), float(payload.get("capital", C.BASE_CAPITAL))
    if cost not in C.COST_MODELS or a not in ("B0", "B1", "B2", "B3", "B4") or s not in ("FULL_QUANT", "NEWS_COMMON"):
        raise HTTPException(400, "unknown sample/arm/cost")
    f = fc(s, "B3" if a == "B4" else a)
    if f is None:
        return env({"status": "DATA_UNAVAILABLE"}, validation="NOT_RUN", missing=[f"{s}/{a} forecasts not computed"])
    d = design()
    gate = d.set_index(["date", "asset"]).graph_candidate.reindex(list(zip(f.date, f.asset))).fillna(False).astype(bool).reset_index(drop=True) if a == "B4" else None
    tr, dl = E.backtest(f, d, cost, cap, gate=gate)
    m = E.metrics(dl, cap)
    lo, hi = E.sharpe_ci(dl.ret)
    eq = [{"time": str(k.date()), "value": float(v)} for k, v in (dl.net_pnl.cumsum() / cap * 100).items()]
    geq = [{"time": str(k.date()), "value": float(v)} for k, v in (dl.gross_pnl.cumsum() / cap * 100).items()]
    return env({"sample": s, "arm": a, "cost": cost, "capital": cap, "metrics": m, "sharpe_ci90": [lo, hi], "equity_net_pct": eq,
                "equity_gross_pct": geq, "trades_by_asset": tr.groupby("asset").net_pnl.agg(["count", "sum"]).reset_index().to_dict("records")},
               validation=gate_of(s, a))


def basket_for(date: str, capital: float):
    t = pd.Timestamp(date)
    d = design()
    dd = d[d.date == t]
    if dd.empty:
        return None
    ev = events().get(f"E2A-{t:%Y%m%d}")
    use = ("NEWS_COMMON", "B4") if ev and fc("NEWS_COMMON", "B3") is not None and (fc("NEWS_COMMON", "B3").date == t).any() else ("FULL_QUANT", "B1")
    f = fc(use[0], "B3" if use[1] == "B4" else use[1])
    rows = []
    cands = {c["asset"]: c for c in (ev or {}).get("affected_asset_candidates", [])}
    for _, r in dd.iterrows():
        a = r.asset
        x = f[(f.date == t) & (f.asset == a)] if f is not None else pd.DataFrame()
        hurdle = 2 * (C.COMMISSION_RATE + C.COST_MODELS["C3"] * r.tick / r.open)
        notional = r.open * r.multiplier
        vol = r.oc_vol20_prev
        n = int(np.floor(C.RISK_BUDGET_PER_TRADE * capital / (vol * notional))) if pd.notna(vol) and vol > 0 else 0
        mr = json.loads(C.MARGIN_FILE.read_text(encoding="utf-8"))["rates"][a]["consignment"]
        rec = {"asset": a, "label": C.UNIVERSE[a]["label"], "contract": r.contract_id, "graph_candidate": a in cands if use[1] == "B4" else None,
               "graph_sign_for_up_shock": cands.get(a, {}).get("hypothesized_sign_for_up_shock"), "graph_paths": cands.get(a, {}).get("paths", [])}
        if x.empty:
            rec.update({"decision": "NO_SIGNAL", "reason": "no walk-forward forecast for this date (training window not reached)"})
        else:
            fv = float(x.forecast.iloc[0])
            reason = None
            if use[1] == "B4" and a not in cands:
                dec, reason = "EXCLUDED", "no Event->Mechanism->Asset path for today's active shocks"
            elif abs(fv) <= hurdle:
                dec, reason = "NO_TRADE", f"|forecast| {abs(fv) * 1e4:.2f}bp <= round-trip cost {hurdle * 1e4:.2f}bp (C3)"
            elif n == 0:
                dec, reason = "NO_TRADE", "integer contract constraint: risk budget < 1 contract at this capital"
            else:
                dec = "LONG" if fv > 0 else "SHORT"
            rec.update({"forecast_bp": fv * 1e4, "forecast_sd_bp": float(x.forecast_sd.iloc[0]) * 1e4, "roundtrip_cost_bp": hurdle * 1e4,
                        "decision": dec, "reason": reason, "contracts": n if dec in ("LONG", "SHORT") else 0, "notional_per_contract": notional,
                        "margin_per_contract": notional * mr, "vol20_bp": vol * 1e4 if pd.notna(vol) else None,
                        "realised_oc_bp_after_close": float(r.oc_ret * 1e4) if pd.notna(r.oc_ret) else None})
        rows.append(rec)
    return {"date": date, "model": f"{use[0]}/{use[1]}", "event_id": (ev or {}).get("event_id"), "capital": capital,
            "assets": rows, "validation": gate_of(*use)}


@app.get("/baskets", tags=["baskets"], summary="Event-driven basket candidates for a date (Python sizing, integer contracts)")
def get_baskets(date: str, capital: float = C.BASE_CAPITAL):
    b = basket_for(date, capital)
    if b is None:
        raise HTTPException(404, "not a Korean trading day in the panel")
    return env(b, sources=("krx", "us", "official", "llm"), validation=b["validation"], as_of=f"{date} {C.INFO_CUTOFF_KST} KST")


@app.get("/signals", tags=["signals"], summary="Trade signals (NO_SIGNAL when none)")
def get_signals(date: str | None = None):
    d = design()
    date = date or str(d.date.max().date())
    b = basket_for(date, C.BASE_CAPITAL)
    if b is None:
        raise HTTPException(404, "not a trading day")
    sig = [a for a in b["assets"] if a.get("decision") in ("LONG", "SHORT")]
    status = b["validation"]
    data = {"date": date, "model": b["model"], "signals": sig or "NO_SIGNAL", "tradeable": status == "TRADEABLE_CANDIDATE",
            "note": "Research signals only. No arm passed the pre-registered tradeability gate -> not for execution." if status != "TRADEABLE_CANDIDATE" else ""}
    return env(data, validation=status)


@app.get("/attribution", tags=["attribution"], summary="Return and risk attribution")
def get_attribution(arm: str = "NEWS_COMMON/B3"):
    a = out_json("ATTRIBUTION_DETAIL.json") or {}
    if arm not in a:
        return env({"available": list(a)}, validation="NOT_RUN", missing=[f"{arm} not computed"])
    return env(a[arm], validation=gate_of(*arm.split("/")))


@app.get("/data-quality", tags=["data"], summary="Coverage, point-in-time audit, manifest")
def data_quality():
    cov = out_csv("NEWS_COVERAGE.csv")
    pit = out_csv("POINT_IN_TIME_AUDIT.csv")
    man = out_json("DATA_MANIFEST.json")
    return env({"news_coverage": cov, "point_in_time_audit": pit, "manifest": man,
                "licences": {"krx": "KOGL type 4 (no redistribution)", "gdelt": "GDELT open data (cite); headlines belong to publishers",
                             "fred": "series-specific; S&P/NASDAQ index levels personal-use", "alfred_fed": "US public domain releases"}},
               sources=("krx", "us", "news", "official"), validation="AUDITED")


@app.get("/system/status", tags=["system"], summary="Versions, data freshness, LLM server, NH order block")
def system_status():
    try:
        v = requests.get(C.OLLAMA_URL + "/api/version", timeout=2).json().get("version")
        llm = {"status": "UP", "url": C.OLLAMA_URL, "version": v}
    except Exception:  # noqa: BLE001
        llm = {"status": "DOWN", "url": C.OLLAMA_URL, "fallback": "rule parser for Query Lab"}
    d = design()
    nh = out_json("NH_READINESS.json") or {"status": "NOT_CHECKED"}
    return env({"protocol": C.PROTOCOL_VERSION, "llm": llm, "krx_last_date": str(d.date.max().date()), "events": len(events()),
                "orders": {"real": "BLOCKED", "demo": "BLOCKED (separate user approval required; no order path in this code)"},
                "nh_readonly": nh, "results": out_json("RESULTS_SUMMARY.json")}, validation="SYSTEM")


# ----------------------------------------------------------------------------- website helpers
@app.get("/api/ui/overview", include_in_schema=False)
def ui_overview():
    return env({"results": out_json("RESULTS_SUMMARY.json"), "baseline": out_csv("BASELINE_COMPARISON.csv"),
                "event_study": out_csv("EVENT_STUDY_RESULTS.csv"), "llm_eval": out_json("LLM_EXTRACTION_SUMMARY.json"),
                "coverage": out_json("DATA_MANIFEST.json"), "latest_date": str(design().date.max().date()),
                "news_days": sorted(r["kr_date"] for r in events().values())})


@app.get("/api/ui/tables/{name}", include_in_schema=False)
def ui_table(name: str):
    allowed = {"BASELINE_COMPARISON", "TRANSACTION_COST_SENSITIVITY", "EVENT_STUDY_RESULTS", "WALK_FORWARD_RESULTS", "GRAPH_ABLATION_RESULTS",
               "NESTED_COMPARISONS", "CAPITAL_FEASIBILITY", "NIGHT_MARKET_REGIME_RESULTS", "ATTRIBUTION_RESULTS", "LLM_EXTRACTION_EVALUATION",
               "NEWS_COVERAGE", "POINT_IN_TIME_AUDIT", "PAPER_EVIDENCE", "EVENT_STUDY_NIGHT_MARKET_SPLIT"}
    if name not in allowed:
        raise HTTPException(404)
    return env(out_csv(f"{name}.csv"))


@app.get("/api/ui/series", include_in_schema=False)
def ui_series(sample: str = "NEWS_COMMON", arm: str = "B3"):
    dl = daily(sample, arm)
    if dl is None:
        return env([], validation="NOT_RUN")
    return env({"net": [{"time": str(k.date()), "value": float(v)} for k, v in (dl.net_pnl.cumsum() / C.BASE_CAPITAL * 100).items()],
                "gross": [{"time": str(k.date()), "value": float(v)} for k, v in (dl.gross_pnl.cumsum() / C.BASE_CAPITAL * 100).items()]},
               validation=gate_of(sample, arm))


@app.get("/api/ui/event-trades", include_in_schema=False)
def ui_event_trades(date: str):
    out = []
    for s, a in [("NEWS_COMMON", "B3"), ("NEWS_COMMON", "B4"), ("FULL_QUANT", "B1")]:
        t = trades(s, a)
        if t is None:
            continue
        x = t[t.date == pd.Timestamp(date)]
        for _, r in x.iterrows():
            out.append({"model": f"{s}/{a}", "asset": r.asset, "side": "LONG" if r.position > 0 else "SHORT", "contracts": r.contracts,
                        "gross_pnl": r.gross_pnl, "cost": r.cost, "net_pnl": r.net_pnl})
    return env(out)


@app.get("/api/ui/docs/{name}", include_in_schema=False)
def ui_doc(name: str):
    p = C.DOCS / f"{name}.md"
    if not p.exists() or "/" in name or "\\" in name:
        raise HTTPException(404)
    return env({"name": name, "markdown": p.read_text(encoding="utf-8")})


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(WEB / "index.html")


app.mount("/static", StaticFiles(directory=WEB), name="static")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
