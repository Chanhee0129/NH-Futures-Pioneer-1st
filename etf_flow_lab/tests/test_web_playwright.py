"""Browser test of all 10 pages (Playwright, Chromium). Starts the site on a test port, saves screenshots to
reports/screenshots/ and a machine-readable result to reports/screenshots/browser_check.json.
Skips if Playwright/Chromium or collected data are missing."""
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from etf_flow_lab.settings import ARTIFACTS, PKG, REPORTS

PORT = 8799
PAGES = ["overview", "universe", "disclosure", "graph", "rebalance", "roll", "backtest", "live", "library", "phase2", "phase3"]
SHOTS = REPORTS / "screenshots"

pytestmark = pytest.mark.skipif(not (ARTIFACTS / "site_summary.json").exists() or
                                not (ARTIFACTS / "data" / "exposure_panel.parquet").exists(), reason="no data")


def _wait(port, timeout=40):
    t0 = time.time()
    while time.time() - t0 < timeout:
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return True
        time.sleep(0.3)
    return False


@pytest.fixture(scope="module")
def server():
    env = {**os.environ, "EFL_PORT": str(PORT), "PYTHONUTF8": "1"}
    p = subprocess.Popen([sys.executable, "-m", "etf_flow_lab.web.app"], cwd=str(PKG.parent), env=env,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    assert _wait(PORT), "server did not start"
    yield f"http://127.0.0.1:{PORT}"
    p.terminate()
    p.wait(timeout=10)


def test_all_pages(server):
    sync_api = pytest.importorskip("playwright.sync_api")
    SHOTS.mkdir(parents=True, exist_ok=True)
    results = {}
    with sync_api.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except Exception as e:  # browser binary missing
            pytest.skip(f"chromium unavailable: {e}")
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        errors = []
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(str(e)))
        for name in PAGES:
            errors.clear()
            page.goto(f"{server}/#/{name}")
            page.wait_for_timeout(1800)
            body = page.inner_text("#page")
            overflow = page.evaluate("document.querySelector('.main').scrollWidth - document.querySelector('.main').clientWidth")
            failed = "페이지 로드 실패" in body
            page.screenshot(path=str(SHOTS / f"{name}.png"), full_page=False)
            results[name] = {"console_errors": list(errors), "horizontal_overflow_px": overflow, "load_failed": failed,
                             "text_chars": len(body)}
        # interactions
        page.goto(f"{server}/#/universe"); page.wait_for_timeout(1200)
        page.select_option("#fM", "PLUS"); page.wait_for_timeout(300)
        results["universe_filter_rows"] = page.locator("#tbl tbody tr").count()
        page.locator("#tbl tbody tr").first.click(); page.wait_for_timeout(1200)
        results["universe_detail"] = "0193" in page.inner_text("#det")
        page.goto(f"{server}/#/graph"); page.wait_for_timeout(2000)
        results["graph_nodes"] = page.evaluate("document.querySelectorAll('#cy canvas').length")
        page.goto(f"{server}/#/disclosure"); page.wait_for_timeout(1200)
        page.locator(".doc-item[data-i]", has_text="0193L0").filter(has_text="PROSPECTUS").filter(has_not_text="SUMMARY").first.click(); page.wait_for_timeout(1200)
        page.select_option("#msel", label="D2:gpt-6-luna"); page.wait_for_timeout(800)
        results["disclosure_rules_rows"] = page.locator("#rules tbody tr").count()
        page.locator("#rules tbody tr").nth(8).click(); page.wait_for_timeout(1000)
        results["disclosure_highlight_marks"] = page.locator("#dtext mark").count()
        page.screenshot(path=str(SHOTS / "disclosure_evidence.png"))
        page.goto(f"{server}/#/live"); page.wait_for_timeout(1200)
        page.click("#lord"); page.wait_for_timeout(800)
        results["order_block_text"] = page.inner_text("#lordo")[:200]
        page.goto(f"{server}/#/backtest"); page.wait_for_timeout(1200)
        page.click(".tabs button[data-t=h1]"); page.wait_for_timeout(1500)
        page.screenshot(path=str(SHOTS / "backtest_h1.png"))
        page.goto(f"{server}/#/phase2"); page.wait_for_timeout(1800)
        results["phase2_h3_points"] = page.locator("#h3sc circle").count()
        page.screenshot(path=str(SHOTS / "phase2_full.png"), full_page=True)
        page.goto(f"{server}/#/phase3"); page.wait_for_timeout(2000)
        results["phase3_h2_points"] = page.locator("#h2sc circle").count()
        results["phase3_charts"] = page.locator("#aumc canvas").count()
        page.screenshot(path=str(SHOTS / "phase3_full.png"), full_page=True)
        browser.close()
    (SHOTS / "browser_check.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    for name in PAGES:
        r = results[name]
        assert not r["load_failed"], name
        assert not r["console_errors"], (name, r["console_errors"])
        assert r["horizontal_overflow_px"] <= 1, (name, r["horizontal_overflow_px"])
        assert r["text_chars"] > 200, name
    assert results["universe_filter_rows"] == 2 and results["universe_detail"]
    assert results["graph_nodes"] >= 1
    assert results["disclosure_rules_rows"] == 12
    assert "403" in results["order_block_text"] and "BLOCKED" in results["order_block_text"]
    assert results["phase3_h2_points"] > 100 and results["phase3_charts"] >= 1
