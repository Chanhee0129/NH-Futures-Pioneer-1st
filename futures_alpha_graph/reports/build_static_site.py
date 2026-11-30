"""Export the website as a static snapshot that opens from a folder (file://) without the Python backend.

  python -m futures_alpha_graph.reports.build_static_site

Output: futures_alpha_graph/site/  (index.html, app.js, styles.css, vendor/, data.js)
        futures_alpha_graph/site.zip
Every API response is produced by the real backend code (FastAPI TestClient, in-process) and stored in data.js under a
canonical key, so the snapshot shows exactly what the live site shows at export time. Live-only features: arbitrary
Pair Explorer pairs / date ranges (only the economic and statistical relation pairs are precomputed) and the running
DEMO engine state after the export.
"""
from __future__ import annotations

import json
import shutil
import time
import zipfile
from urllib.parse import parse_qsl, urlencode, urlsplit

from fastapi.testclient import TestClient

from futures_alpha_graph.backend.app import app
from futures_alpha_graph.settings import ARTIFACTS, PKG, clean, now_kst_iso, read_json

SITE = PKG / "site"
FRONT = PKG / "frontend"
PAIR_EXCLUDE = {"start", "end", "entry_z", "exit_z", "lookback", "points"}


def key_of(path: str) -> str:
    """Same canonical key as staticKey() in frontend/app.js."""
    u = urlsplit(path)
    params = [(k, v) for k, v in parse_qsl(u.query, keep_blank_values=True)
              if v != "" and not (u.path == "/api/pair" and k in PAIR_EXCLUDE)]
    params.sort(key=lambda kv: f"{kv[0]}={kv[1]}")
    return u.path + ("?" + "&".join(f"{k}={v}" for k, v in params) if params else "")


def to_2h(bars: list[dict]) -> list[dict]:
    """Aggregate consecutive 30-minute bars into 2-hour buckets (UTC epoch seconds)."""
    out, cur = [], None
    for b in bars:
        k = b["time"] - b["time"] % 7200
        if cur is None or cur["time"] != k:
            cur = {"time": k, "open": b["open"], "high": b["high"], "low": b["low"], "close": b["close"],
                   "volume": b.get("volume", 0), "contract": b.get("contract")}
            out.append(cur)
        else:
            cur["high"], cur["low"] = max(cur["high"], b["high"]), min(cur["low"], b["low"])
            cur["close"], cur["contract"] = b["close"], b.get("contract")
            cur["volume"] = (cur["volume"] or 0) + (b.get("volume") or 0)
    return out


def round_floats(o, sig: int = 6):
    if isinstance(o, float):
        return float(f"{o:.{sig}g}")
    if isinstance(o, dict):
        return {k: round_floats(v, sig) for k, v in o.items()}
    if isinstance(o, list):
        return [round_floats(v, sig) for v in o]
    return o


def build():
    t0 = time.time()
    c = TestClient(app)
    data, failed = {}, []

    def get(path):
        r = c.get(path)
        if r.status_code == 200:
            data[key_of(path)] = r.json()
            return r.json()
        failed.append({"path": path, "status": r.status_code, "detail": r.text[:160]})
        return None

    get("/api/overview")
    full = get("/api/universe?limit=1000")
    data["/api/universe"] = data.pop(key_of("/api/universe?limit=1000"))
    for row in full["rows"]:
        d = get(f"/api/universe/{row['code']}")
        if d and d.get("intraday_30m"):
            d["intraday_30m"] = to_2h(d["intraday_30m"])     # snapshot size: 2-hour bars (live site: 30 minutes)
            data[key_of(f"/api/universe/{row['code']}")] = d
    for view in ("economic", "statistical", "predictive", "lineage"):
        get(f"/api/graph?view={view}")
    rels = read_json(ARTIFACTS / "graph" / "relations_all.json", {})
    pairs = {("MGC", "SI"), ("CL", "RB")}
    for k in ("llm", "brief", "statistical"):
        for r in rels.get(k, []):
            get(f"/api/relations/{r['relation_id']}")
            a, b = r["source_product"].replace(":M2", "_M2"), r["target_product"].replace(":M2", "_M2")
            pairs.add((a, b))
    for e in read_json(ARTIFACTS / "graph" / "statistical_layer.json", []):
        if e.get("corr_ret_5m") is not None and abs(e["corr_ret_5m"]) >= 0.6:
            pairs.add((e["source"], e["target"]))
    for a, b in sorted(pairs):
        get("/api/pair?" + urlencode({"a": a, "b": b, "points": 700}))
    fl = get("/api/factors")
    for f in fl["rows"]:
        fid = f["factor_id"]
        get(f"/api/factors/{fid}")
        get(f"/api/backtest/{fid}")
        get(f"/api/trace/{fid}")
    get("/api/backtest/summary")
    ps = get("/api/paper/summary")
    for book in ("daily_oo", "daily_cc", "intraday"):
        pf = get(f"/api/paper/factors?book={book}")
        for r in (pf or {}).get("rows", []):
            get(f"/api/paper/factor/{r['factor_id']}?book={book}")
        for arm in ((ps or {}).get("books", {}).get(book, {}).get("multi") or {}):
            for variant in ("static", "dynamic_ls", "dynamic_lo"):
                for side in ("ls", "lo"):
                    get("/api/paper/multi?" + urlencode({"book": book, "arm": arm, "variant": variant, "side": side}))
    get("/api/paper/b1")
    get("/api/track1/summary")
    get("/api/track1/kr")
    get("/api/track1/phase2")
    get("/api/track1/kr_llm")
    get("/api/track1/paper40")
    get("/api/track1/lowcost")
    get("/api/china")
    get("/api/cost_aware")
    ts = get("/api/tracks/summary")
    for book in ((ts or {}).get("track_a") or {}):
        for arm, variants in ts["track_a"][book].get("multi", {}).items():
            for variant in variants:
                if variant in ("factors", "static_polarity"):
                    continue
                get("/api/tracks/series?" + urlencode({"track": "A", "book": book, "arm": arm, "variant": variant}))
    for arm in (((ts or {}).get("track_c") or {}).get("arms") or {}):
        get("/api/tracks/series?" + urlencode({"track": "C", "arm": arm}))
    calls = get("/api/llm/calls")
    for cl in calls or []:
        get(f"/api/llm/calls/{cl['call_id']}")
    get("/api/llm/budget")
    get("/api/live")
    get("/api/library")
    # ---------------------------------------------------------------- write the site
    if SITE.exists():
        shutil.rmtree(SITE)
    SITE.mkdir(parents=True)
    shutil.copytree(FRONT / "vendor", SITE / "vendor")
    shutil.copy2(FRONT / "app.js", SITE / "app.js")
    shutil.copy2(FRONT / "china.js", SITE / "china.js")
    shutil.copy2(FRONT / "costaware.js", SITE / "costaware.js")
    shutil.copy2(FRONT / "styles.css", SITE / "styles.css")
    html = (FRONT / "index.html").read_text(encoding="utf-8")
    html = html.replace('href="/static/', 'href="./').replace('src="/static/', 'src="./')
    html = html.replace('<script src="./app.js', '<script src="./data.js"></script>\n<script src="./app.js')
    html = html.replace("기본 상태: 주문 비활성화", "기본 상태: 주문 비활성화 · 정적 스냅샷")
    (SITE / "index.html").write_text(html, encoding="utf-8")
    payload = {"generated_at": now_kst_iso(), "n_responses": len(data), "data": round_floats(clean(data))}
    js = "window.FAG_STATIC = " + json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + ";\n"
    (SITE / "data.js").write_text(js, encoding="utf-8")
    (SITE / "README.txt").write_text(
        "FUTURES ALPHA GRAPH — static website snapshot\n"
        f"Generated {payload['generated_at']} from the project artifacts ({len(data)} API responses).\n\n"
        "Open index.html in Chrome/Edge (double-click). No server or internet connection is needed.\n"
        "All numbers are the same as the live site at export time. Live-only: arbitrary Pair Explorer pairs/date\n"
        "ranges (economic and |corr|>=0.6 statistical pairs are included) and DEMO engine state after export.\n"
        "Live site: python -m uvicorn futures_alpha_graph.backend.app:app --port 8790\n", encoding="utf-8")
    zp = PKG / "site.zip"
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
        for f in SITE.rglob("*"):
            z.write(f, "futures_alpha_graph_site/" + str(f.relative_to(SITE)))
    size = sum(f.stat().st_size for f in SITE.rglob("*")) / 1e6
    print(f"{len(data)} responses, {len(failed)} failed, site {size:.1f} MB, zip {zp.stat().st_size / 1e6:.1f} MB, "
          f"{time.time() - t0:.0f}s")
    for f in failed[:20]:
        print("  FAILED", f)


if __name__ == "__main__":
    build()
