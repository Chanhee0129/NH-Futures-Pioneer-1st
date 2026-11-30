"""Playwright end-to-end check of the website (server must run on 127.0.0.1:8797).

python event_to_alpha/scripts/e2e_playwright.py     -> outputs/screenshots/*.png + outputs/WEB_E2E_RESULTS.json
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SHOTS = ROOT / "outputs" / "screenshots"
BASE = "http://127.0.0.1:8797"
PAGES = ["overview", "events", "graph", "query", "basket", "backtest", "attribution", "api", "live", "library"]
NO_COMMIT = {"events"}   # shows publisher headline text -> screenshot kept local only


def run() -> dict:
    SHOTS.mkdir(parents=True, exist_ok=True)
    res = {"checked_at": time.strftime("%Y-%m-%d %H:%M:%S"), "pages": {}, "interactions": {}, "console_errors": []}
    with sync_playwright() as p:
        br = p.chromium.launch()
        for vp_name, vp in [("desktop", {"width": 1440, "height": 900}), ("mobile", {"width": 390, "height": 844})]:
            ctx = br.new_context(viewport=vp)
            page = ctx.new_page()
            errs = []
            page.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: errs.append(str(e)))
            for name in PAGES:
                page.goto(f"{BASE}/#/{name}")
                page.wait_for_timeout(2500 if name in ("graph", "backtest") else 1500)
                body = page.inner_text("#page")
                overflow = page.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth + 1")
                fail = "Failed to load" in body
                res["pages"][f"{vp_name}:{name}"] = {"ok": not fail, "horizontal_overflow": bool(overflow), "chars": len(body)}
                fn = SHOTS / f"{vp_name}_{name}.png"
                if name in NO_COMMIT:
                    fn = ROOT / "data_local" / "screenshots" / f"{vp_name}_{name}.png"
                    fn.parent.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(fn), full_page=False)
            res["console_errors"] += [f"{vp_name}: {e}" for e in errs if "favicon" not in e]
            ctx.close()
        # ---------------- interactions (desktop)
        ctx = br.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        errs = []
        page.on("pageerror", lambda e: errs.append(str(e)))
        days = page.request.get(f"{BASE}/api/ui/overview").json()["data"]["news_days"]
        d1, d2 = days[len(days) // 3], days[2 * len(days) // 3]
        page.goto(f"{BASE}/#/graph/{d1}")
        page.wait_for_timeout(2500)
        s1 = page.inner_text("#gsum")
        n_nodes = page.evaluate("cy.nodes(':visible').length")
        n_edges = page.evaluate("cy.edges(':visible').length")
        pos = page.evaluate("(() => { const n = cy.getElementById('KTB10'); const p = n.renderedPosition(); const b = document.querySelector('#cy').getBoundingClientRect(); return [b.x + p.x, b.y + p.y]; })()")
        page.mouse.click(pos[0], pos[1])
        page.wait_for_timeout(1200)
        node_detail = page.inner_text("#gdetail")
        epos = page.evaluate("(() => { const e = cy.edges(':visible').filter(x => x.data('raw').relation_type === 'OBSERVED_ASSOCIATION')[0] || cy.edges(':visible')[0]; const p = e.renderedMidpoint(); const b = document.querySelector('#cy').getBoundingClientRect(); return [b.x + p.x, b.y + p.y, e.id()]; })()")
        page.mouse.click(epos[0], epos[1])
        page.wait_for_timeout(1500)
        edge_detail = page.inner_text("#gdetail")
        basket_txt = page.inner_text("#gbasket")
        page.goto(f"{BASE}/#/graph/{d2}")
        page.wait_for_timeout(2500)
        s2 = page.inner_text("#gsum")
        res["interactions"]["graph"] = {"date1": d1, "date2": d2, "nodes": n_nodes, "edges": n_edges, "summary_changes_with_date": s1 != s2,
                                        "node_click_detail": "layer" in node_detail.lower(), "edge_click_detail": ("유형" in edge_detail) and ("선행연구" in edge_detail),
                                        "edge_clicked": epos[2], "basket_linked": "투자 후보" in basket_txt}
        page.screenshot(path=str(SHOTS / "desktop_graph_edge_detail.png"))
        # filters
        page.click("#ffam .chip[data-f='RATES']")
        page.wait_for_timeout(1800)
        vis = page.evaluate("cy.nodes(':visible').map(n => n.id())")
        res["interactions"]["family_filter_hides_rates"] = "KTB3" not in vis and "KTB10" not in vis
        page.click("#ffam .chip[data-f='RATES']")
        page.wait_for_timeout(1500)
        # event evidence
        page.goto(f"{BASE}/#/events/E2A-{d1.replace('-', '')}")
        page.wait_for_timeout(2000)
        ev = page.inner_text("#evd")
        res["interactions"]["event_evidence"] = {"has_evidence_ids": "H1" in ev, "has_official_or_none": ("공식 발표" in ev)}
        # query lab
        page.goto(f"{BASE}/#/query")
        page.wait_for_timeout(1000)
        page.click("[data-x='1']")
        page.click("#run")
        page.wait_for_function("document.querySelector('#res').innerText.length > 40 && !document.querySelector('#res').innerText.includes('실행 중')", timeout=120000)
        qr = page.inner_text("#res")
        spec = page.inner_text("#spec")
        res["interactions"]["query_lab"] = {"spec_shown": "event_filter" in spec, "result": qr[:160], "exploratory_label": "EXPLORATORY" in qr}
        page.screenshot(path=str(SHOTS / "desktop_query_result.png"))
        # backtest chart
        page.goto(f"{BASE}/#/backtest")
        page.wait_for_timeout(3000)
        res["interactions"]["backtest_chart_canvas"] = page.evaluate("document.querySelectorAll('#eq canvas').length") > 0
        res["console_errors"] += [f"interactions: {e}" for e in errs]
        br.close()
    res["all_pages_ok"] = all(v["ok"] for v in res["pages"].values())
    res["overflow_pages"] = [k for k, v in res["pages"].items() if v["horizontal_overflow"]]
    (ROOT / "outputs" / "WEB_E2E_RESULTS.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return res


if __name__ == "__main__":
    r = run()
    print(json.dumps(r, ensure_ascii=False, indent=1)[:4000])
    sys.exit(0 if r["all_pages_ok"] and not r["console_errors"] else 1)
