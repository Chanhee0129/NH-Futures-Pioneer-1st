"""ETF Flow Lab website backend (FastAPI). Serves research artifacts read-only; never computes performance itself.

Run:  etf_flow_lab\\.venv\\Scripts\\python -m etf_flow_lab.web.app   ->  http://127.0.0.1:8792 (8791 requested; it was taken by another session on 2026-11-29; override with EFL_PORT)
Binds to 127.0.0.1 only. Order endpoint always returns 403 (trading/order_guard.py). No LLM calls.
"""
from __future__ import annotations

import csv
import json
import math
import re
from pathlib import Path

import pandas as pd
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from etf_flow_lab.settings import ARTIFACTS, CONFIGS, PKG, RAW, REPORTS, read_json
from etf_flow_lab.trading import order_guard, read_only_monitor

STATIC = PKG / "web" / "static"
app = FastAPI(title="ETF Flow Lab", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


def _clean(o):
    if isinstance(o, float):
        return None if (math.isnan(o) or math.isinf(o)) else o
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    return o


def J(o):
    return JSONResponse(_clean(o))


def _df(df: pd.DataFrame) -> list[dict]:
    return _clean(json.loads(df.to_json(orient="records", force_ascii=False, date_format="iso")))


def _csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, encoding="utf-8-sig") as fh:
        return list(csv.DictReader(fh))


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/summary")
def summary():
    s = read_json(ARTIFACTS / "site_summary.json", {})
    s["ledger"] = (read_json(ARTIFACTS / "llm" / "LLM_COST_LEDGER.json", {}) or {}).get("totals")
    s["r0"] = read_json(ARTIFACTS / "research" / "r0_results.json")
    h1 = read_json(ARTIFACTS / "research" / "h1_results.json", {})
    s["h1_gate4"] = h1.get("gate4")
    s["h2"] = read_json(ARTIFACTS / "research" / "h2_results.json")
    s["graph_index"] = read_json(ARTIFACTS / "graph" / "graph_index.json")
    exp = pd.read_parquet(ARTIFACTS / "data" / "exposure_panel.parquet")
    latest = exp[exp["pdf_date"] == exp["pdf_date"].max()]
    s["latest_baskets"] = _df(latest[["etf_code", "pdf_date", "leverage", "fe", "stock_w", "cu_value", "c0_contract",
                                      "c0_w", "c1_contract", "c1_w"]])
    s["design"] = read_json(CONFIGS / "research_design.json")
    return J(s)


@app.get("/api/universe")
def universe():
    return J({"rows": _csv(REPORTS / "ETF_UNIVERSE.csv"), "mapping": _csv(REPORTS / "NH_FUTURES_MAPPING.csv"),
              "seed": read_json(CONFIGS / "etf_universe_seed.json")})


@app.get("/api/etf/{code}")
def etf(code: str):
    if not re.fullmatch(r"[0-9A-Z]{6}", code):
        raise HTTPException(400, "bad code")
    exp = pd.read_parquet(ARTIFACTS / "data" / "exposure_panel.parquet")
    e = exp[exp["etf_code"] == code]
    nav = pd.read_parquet(ARTIFACTS / "data" / "etf_nav_plus.parquet")
    n = nav[(nav["etf_code"] == code) & nav["close"].notna() & (nav["close"] > 0)]
    row = next((r for r in _csv(REPORTS / "ETF_UNIVERSE.csv") if r["code"] == code), None)
    if row is None:
        raise HTTPException(404, "unknown ETF")
    h = pd.read_parquet(ARTIFACTS / "data" / "pdf_holdings.parquet")
    last = h[(h["etf_code"] == code)]
    last = last[last["pdf_date"] == last["pdf_date"].max()] if len(last) else last
    return J({"row": row, "exposure": _df(e), "nav": _df(n), "latest_holdings": _df(last)})


@app.get("/api/disclosures")
def disclosures():
    reg = read_json(ARTIFACTS / "disclosures" / "document_registry.json", {})
    ext_path = ARTIFACTS / "disclosures" / "DISCLOSURE_EXTRACTIONS.jsonl"
    ext = [json.loads(l) for l in ext_path.read_text(encoding="utf-8").splitlines() if l.strip()] if ext_path.exists() else []
    return J({"documents": reg.get("documents", []), "failures": reg.get("failures", []),
              "skipped_sources": reg.get("skipped_sources", {}),
              "labels": read_json(PKG / "disclosures" / "evaluation" / "reference_labels.json"),
              "extractions": ext, "eval_rows": _csv(REPORTS / "RULE_EXTRACTION_EVAL.csv"),
              "summary": read_json(ARTIFACTS / "disclosures" / "extraction_eval_summary.json", {}),
              "summary_d0_v10": read_json(ARTIFACTS / "disclosures" / "extraction_eval_summary_D0_v1.0.json", {}),
              "ledger": read_json(ARTIFACTS / "llm" / "LLM_COST_LEDGER.json", {}),
              "policy": read_json(CONFIGS / "llm_routing_policy.json")})


@app.get("/api/doc/{doc_id}/page/{page}")
def doc_page(doc_id: str, page: int):
    """Local research viewer only: official document text is shown for verification, not redistributed."""
    if not re.fullmatch(r"[0-9A-Z_]+_[A-Z_]+_[0-9a-f]{10}", doc_id):
        raise HTTPException(400, "bad doc id")
    p = RAW / "docs_text" / f"{doc_id}.json"
    if not p.exists():
        raise HTTPException(404, "document text not available locally (git-ignored; run disclosures.collect)")
    pages = json.loads(p.read_text(encoding="utf-8"))["pages"]
    if not 1 <= page <= len(pages):
        raise HTTPException(404, "page out of range")
    return J({"doc_id": doc_id, "page": page, "pages": len(pages), "text": pages[page - 1]["text"]})


@app.get("/api/graph")
def graph(date: str | None = None):
    idx = read_json(ARTIFACTS / "graph" / "graph_index.json", {})
    d = date or idx.get("latest")
    if d not in (idx.get("snapshot_dates") or []):
        raise HTTPException(404, "no snapshot for that date")
    return J({"index": {"dates": idx["snapshot_dates"], "latest": idx["latest"]},
              "snapshot": read_json(ARTIFACTS / "graph" / "snapshots" / f"{d}.json")})


@app.get("/api/rebalance")
def rebalance():
    f = pd.read_parquet(ARTIFACTS / "research" / "h1_features.parquet")
    exp = pd.read_parquet(ARTIFACTS / "data" / "exposure_panel.parquet")
    return J({"features": _df(f), "baskets": _df(exp[["etf_code", "pdf_date", "underlying", "leverage", "fe", "stock_w",
                                                       "fut_share", "cu_value"]]),
              "h1": read_json(ARTIFACTS / "research" / "h1_results.json")})


@app.get("/api/intraday/{und}/{date}")
def intraday(und: str, date: str):
    if und not in ("005930", "000660") or not re.fullmatch(r"\d{8}", date):
        raise HTTPException(400, "bad request")
    m = pd.read_parquet(ARTIFACTS / "data" / "nh" / "minute" / f"{und}_CONT.parquet", columns=["date", "hhmm", "open",
                                                                                              "high", "low", "close", "volume"])
    g = m[m["date"] == date].copy()
    if g.empty:
        raise HTTPException(404, "no bars")
    g["cum_volume"] = g["volume"].cumsum()
    return J({"bars": _df(g)})


@app.get("/api/roll")
def roll():
    def rd(p):
        return pd.read_csv(p, dtype={"underlying": str, "etf_code": str}).to_dict(orient="records") if p.exists() else []
    px = pd.read_parquet(ARTIFACTS / "research" / "contract_prices_from_baskets.parquet")
    px["trade_date"] = px["trade_date"].astype(str).str[:10]
    return J({"schedule": rd(ARTIFACTS / "research" / "h2_roll_schedule.csv"),
              "events": rd(ARTIFACTS / "research" / "h2_events.csv"), "prices": _df(px),
              "h2": read_json(ARTIFACTS / "research" / "h2_results.json"),
              "sessions": read_json(REPORTS / "MARKET_SESSION_RULES.json")})


@app.get("/api/backtest")
def backtest():
    tr = ARTIFACTS / "research" / "h1_trades.csv"
    trades = pd.read_csv(tr, dtype={"date": str, "underlying": str}) if tr.exists() else pd.DataFrame()
    return J({"comparison": _csv(REPORTS / "BACKTEST_COMPARISON.csv"), "h1_trades": _df(trades),
              "h1": read_json(ARTIFACTS / "research" / "h1_results.json"),
              "h2": read_json(ARTIFACTS / "research" / "h2_results.json"),
              "r0": read_json(ARTIFACTS / "research" / "r0_results.json"),
              "r0_panel": _df(pd.read_parquet(ARTIFACTS / "research" / "r0_panel.parquet")[
                  ["etf_code", "date", "gap", "fe", "r_post", "x", "roll_window"]]),
              "extraction": read_json(ARTIFACTS / "disclosures" / "extraction_eval_summary.json", {})})


@app.get("/api/live")
def live():
    return J(read_only_monitor.snapshot())


@app.post("/api/live/refresh")
def live_refresh():
    return J(read_only_monitor.refresh_quotes())


@app.post("/api/orders")
async def orders(request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    decision = order_guard.check(body if isinstance(body, dict) else {})
    return JSONResponse(decision, status_code=403)


LIBRARY = ["FINAL_REPORT.md", "PAPER_REVIEW.md", "LITERATURE_REVIEW.md", "PAPER_REPLICATION_PROTOCOL.md",
           "PAPER_REPLICATION_REPORT.md", "DATA_SOURCE_AUDIT.md", "DATA_COVERAGE_REPORT.md", "LOCAL_MODEL_BENCHMARK.md",
           "REBALANCING_RESEARCH_REPORT.md", "ROLL_RESEARCH_REPORT.md", "LLM_CONTRIBUTION_REPORT.md",
           "FORWARD_TEST_PROTOCOL.md", "PHASE2_REPORT.md", "KRX_DATA_ACCESS.md", "H3_LITERATURE_REVIEW.md",
           "H3_RESEARCH_REPORT.md", "PAPER_ACCESS.md", "PHASE3_REPORT.md", "phase2_tables.md", "phase3_tables.md"]


@app.get("/api/phase2")
def phase2():
    from etf_flow_lab.connectors import datagokr, krx_openapi
    res = ARTIFACTS / "research"
    h3p = res / "h3_panel.parquet"
    panel = []
    if h3p.exists():
        d = pd.read_parquet(h3p)
        panel = _df(d[["date", "stock", "treat", "post", "r_sig", "press", "rev_on"]])
    xc = res / "price_crosscheck.csv"
    cross = pd.read_csv(xc, dtype={"contract": str}) if xc.exists() else pd.DataFrame()
    if not cross.empty:
        cross["trade_date"] = cross["trade_date"].astype(str).str[:10]
    meta = ARTIFACTS / "data" / "nh_controls" / "collection_meta.json"
    return J({"keys": {"krx_auth_key_present": krx_openapi.load_key() is not None,          # booleans only
                       "datagokr_key_present": datagokr.load_key() is not None},
              "crosscheck": read_json(res / "price_crosscheck.json", {}),
              "crosscheck_rows": _df(cross[[c for c in ("trade_date", "contract", "px_basket", "px_nh", "price_source", "exact") if c in cross]])
              if not cross.empty else [],
              "h3": read_json(res / "h3_results.json", {}), "h3_panel": panel,
              "flow": read_json(res / "phase2_flow_results.json", {}),
              "controls_meta": read_json(meta, {}),
              "designs": {n: read_json(CONFIGS / f"{n}.json", {}) for n in ("h3_design", "h1v2_design", "h2v2_design")}})


@app.get("/api/phase3")
def phase3():
    """Phase 3 (data.go.kr) results. Derived statistics only: raw data.go.kr rows are not served (공공누리 4유형)."""
    from etf_flow_lab.connectors import datagokr, krx_openapi
    res, data = ARTIFACTS / "research", ARTIFACTS / "data"
    out = {"keys": {"krx_auth_key_present": krx_openapi.load_key() is not None,          # booleans only
                    "datagokr_key_present": datagokr.load_key() is not None},
           "results": read_json(res / "phase3_results.json", {}),
           "flow": read_json(res / "phase2_flow_results.json", {}),
           "crosscheck": read_json(res / "price_crosscheck.json", {}),
           "design": read_json(CONFIGS / "phase3_design.json", {}), "aum": [], "h2v2_events": [], "futures_cov": {}}
    ep = data / "etf_daily.parquet"
    if ep.exists():
        e = pd.read_parquet(ep)
        e["side"] = e["leverage"].map(lambda L: "long" if L > 0 else "inverse")
        a = e.groupby(["date", "underlying", "side"]).agg(aum=("aum", "sum"), creation=("net_creation_krw", "sum"))
        out["aum"] = _df(a.reset_index())
    fp = data / "krx_futures_daily.parquet"
    if fp.exists():
        f = pd.read_parquet(fp, columns=["date", "contract", "ym"])
        out["futures_cov"] = {"rows": int(len(f)), "first": f["date"].min(), "last": f["date"].max(),
                              "contract_months": int(f[["contract"]].drop_duplicates().shape[0])}
    hp = res / "h2v2_events.csv"
    if hp.exists():
        h = pd.read_csv(hp, dtype={"stock": str, "near_ym": str, "D": str})
        out["h2v2_events"] = _df(h[["stock", "near_ym", "D", "treat", "post", "d_spread_bp", "oi_share_near_D2"]])
    return J(out)


@app.get("/api/library")
def library():
    return J({"reports": [{"name": n, "exists": (REPORTS / n).exists()} for n in LIBRARY],
              "papers": read_json(PKG / "research" / "library.json", {})})


@app.get("/api/report/{name}")
def report(name: str):
    if name not in LIBRARY or not (REPORTS / name).exists():
        raise HTTPException(404, "unknown report")
    return PlainTextResponse((REPORTS / name).read_text(encoding="utf-8"))


def main():
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=int(__import__("os").environ.get("EFL_PORT", "8792")), log_level="warning")


if __name__ == "__main__":
    main()
