"""Capture and check the main website screens with Playwright (server must be running on --base).

Every page is opened in a real Chromium; console errors, page errors and failed /api responses are collected into
reports/screenshots/browser_check.json so layout or data problems are visible without reading the screenshots.

  python -m futures_alpha_graph.reports.capture --base http://127.0.0.1:8790
"""
from __future__ import annotations

import argparse
import json

from playwright.sync_api import sync_playwright

from futures_alpha_graph.settings import REPORTS, now_kst_iso

# (file name, hash route, optional selector to click, full-page screenshot)
PAGES = [
    ("01_overview", "#/overview", None, True),
    ("02_universe", "#/universe/MGC", None, True),
    ("03_market_graph_economic", "#/graph", None, False),
    ("03b_market_graph_statistical", "#/graph", "button[data-v=statistical]", False),
    ("03c_market_graph_predictive", "#/graph", "button[data-v=predictive]", False),
    ("03d_research_lineage", "#/graph", "button[data-v=lineage]", False),
    ("04_factor_lab", "#/factors/PROPOSED-F12", None, False),
    ("05_portfolio_lab_track_a", "#/portfolio", None, True),
    ("05b_portfolio_lab_track_a_kr", "#/portfolio", "#tabook button[data-v=KR]", True),
    ("05c_portfolio_lab_track_c", "#/portfolio/C", None, True),
    ("05d_portfolio_lab_v1_b1_audit", "#/portfolio/v1", "button[data-m=b1]", False),
    ("06_pair_explorer", "#/pair/CL|RB", None, False),
    ("07_backtest_cross_track", "#/backtest/BASE-TSMOM-CL", None, True),
    ("07b_backtest_track_c", "#/backtest/BASE-TSMOM-CL", "#xtrack button[data-v=C]", False),
    ("08_live_trading", "#/live", None, False),
    ("09_research_library", "#/library/PROPOSED-F12", None, False),
    ("11_track1_universe_card", "#/universe/MGC", None, True),
    ("12_track1_library_card", "#/library", None, True),
    ("13_track1_kr_universe_card", "#/universe/MGC", None, False, "Track 1 국내 선물 데이터셋"),
    ("14_track1_phase2_library_card", "#/library", None, False, "Track 1 Phase 2"),
    ("15_track1_kr_llm_card", "#/library", None, False, "Track 1 국내 LLM 팩터 발굴"),
    ("16_track1_paper40_card", "#/library", None, False, "원 논문 40개 팩터 충실도"),
    ("19_china_universe_card", "#/universe/MGC", None, False, "시장별 Universe"),
    ("20_china_portfolio_card", "#/portfolio", None, False),
    ("21_china_backtest_card", "#/backtest/BASE-TSMOM-CL", None, False),
    ("22_china_library_card", "#/library", None, False, "China Paper Replication"),
    ("23_costaware_overview", "#/overview", None, False, "Cost-aware LLM Factor Discovery"),
    ("24_costaware_discovery_lab", "#/discovery", None, False, "Factor Discovery Lab"),
    ("25_costaware_knowledge_graph", "#/kgraph", None, False, "Knowledge Graph"),
    ("26_costaware_backtest", "#/backtest/BASE-TSMOM-CL", None, False, "B0–B4"),
    ("27_costaware_portfolio_live", "#/portfolio", None, False, "Cost-aware"),
    ("17_lowcost_universe_card", "#/universe/MGC", None, False, "국내 선물 거래비용"),
    ("18_lowcost_backtest_card", "#/backtest/BASE-TSMOM-CL", None, False, "저비용 Universe별"),
]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8790")
    a = ap.parse_args(argv)
    out = REPORTS / "screenshots"
    out.mkdir(parents=True, exist_ok=True)
    report = {"checked_at": now_kst_iso(), "base": "local server", "pages": []}
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1600, "height": 1000}, device_scale_factor=1)
        cur = {"console": [], "page_errors": [], "bad_api": []}
        pg.on("console", lambda m: cur["console"].append(m.text[:200]) if m.type == "error" else None)
        pg.on("pageerror", lambda e: cur["page_errors"].append(str(e)[:200]))
        pg.on("response", lambda r: cur["bad_api"].append(f"{r.status} {r.url.split('?')[0][-60:]}")
              if "/api/" in r.url and r.status >= 400 else None)
        for name, hash_, click, full, *scroll in PAGES:
            for k in cur:
                cur[k].clear()
            pg.goto(a.base + "/?cap=1" + hash_)
            pg.wait_for_timeout(2500)
            if click:
                pg.click(click)
                pg.wait_for_timeout(2500)
            if scroll:
                pg.get_by_text(scroll[0]).first.scroll_into_view_if_needed()
                pg.wait_for_timeout(500)
            text = pg.inner_text("#page")
            pg.screenshot(path=str(out / f"{name}.png"), full_page=full)
            overflow = pg.evaluate("document.documentElement.scrollWidth > window.innerWidth + 2")
            report["pages"].append({"name": name, "route": hash_, "click": click, **{k: list(v) for k, v in cur.items()},
                                    "failed_to_load": "Failed to load" in text, "horizontal_overflow": bool(overflow)})
            print("saved", name, "errors", len(cur["console"]) + len(cur["page_errors"]) + len(cur["bad_api"]))
        pg.set_viewport_size({"width": 390, "height": 844})
        pg.goto(a.base + "/?cap=1#/overview")
        pg.wait_for_timeout(2500)
        pg.screenshot(path=str(out / "10_mobile_overview.png"), full_page=False)
        b.close()
    report["all_clean"] = all(not (x["console"] or x["page_errors"] or x["bad_api"] or x["failed_to_load"]) for x in report["pages"])
    (out / "browser_check.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print("all_clean", report["all_clean"])


if __name__ == "__main__":
    main()
