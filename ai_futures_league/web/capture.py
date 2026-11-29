"""Real-browser check of every page (Playwright/Chromium) + screenshots.

    python -m ai_futures_league.web.capture [--base PATH] [--out reports/screenshots]

Starts its own server on a free port (127.0.0.1), visits all 8 pages at desktop and phone widths, records console
errors, failed API requests, horizontal overflow and key-element presence, exercises the memory diff (clicks a
reference), the market chart and the controls (STOP only, against a temporary runtime folder), and writes
reports/browser_check.json.
"""
from __future__ import annotations

import argparse
import json
import socket
import tempfile
import threading
import time
from pathlib import Path

from ..settings import REPORTS, ROOT, iso, write_json

PAGES = ["overview", "arena", "market", "conversations", "memory", "trades", "experiments", "system"]
EXPECT = {"overview": "현재 Generation", "arena": "League M", "market": "거래 후보 상품", "conversations": "경쟁자 정보 활용",
          "memory": "세대 체인", "trades": "판단", "experiments": "리그 합계", "system": "위험 제한"}


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def run(base: Path, out: Path) -> dict:
    import uvicorn
    from playwright.sync_api import sync_playwright
    from . import server
    server.RUNTIME = Path(tempfile.mkdtemp(prefix="afl_web_rt_"))       # controls never touch the real runtime
    port = _free_port()
    cfg = uvicorn.Config(server.create_app(base), host="127.0.0.1", port=port, log_level="error")
    srv = uvicorn.Server(cfg)
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.1)
    out.mkdir(parents=True, exist_ok=True)
    result = {"checked_at": iso(), "base": "ai_futures_league" if base == ROOT else base.name, "pages": {}, "interactions": {}}
    url = f"http://127.0.0.1:{port}/"
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for vp_name, vp in [("desktop", {"width": 1440, "height": 900}), ("mobile", {"width": 390, "height": 844})]:
            ctx = browser.new_context(viewport=vp, device_scale_factor=1)
            page = ctx.new_page()
            errors, failed = [], []
            page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("response", lambda r: failed.append(f"{r.status} {r.url}") if r.status >= 400 else None)
            for p in PAGES:
                errors.clear(); failed.clear()
                page.goto(url + "#" + p)
                try:
                    page.wait_for_function("document.querySelector('#page') && !document.querySelector('#page').innerText.includes('불러오는 중')", timeout=15000)
                except Exception:
                    pass
                page.wait_for_timeout(900)
                text = page.inner_text("#page")
                overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
                shot = out / f"{vp_name}_{PAGES.index(p) + 1:02d}_{p}.png"
                page.screenshot(path=str(shot), full_page=(vp_name == "desktop"))
                result["pages"][f"{vp_name}:{p}"] = {
                    "console_errors": list(errors), "failed_requests": [f for f in failed if "/api/stream" not in f],
                    "horizontal_overflow_px": overflow, "expected_text_found": EXPECT[p].lower() in text.lower(),
                    "load_error": "데이터를 불러오지 못했습니다" in text, "screenshot": shot.name}
            if vp_name == "desktop":
                # memory diff + reference click
                page.goto(url + "#memory"); page.wait_for_timeout(1500)
                refs = page.locator(".ref")
                n = refs.count()
                if n:
                    refs.first.click(); page.wait_for_timeout(300)
                detail = page.inner_text("#refdetail") if page.locator("#refdetail").count() else ""
                nodes = page.locator(".chain .node").count()
                page.screenshot(path=str(out / "desktop_05b_memory_diff.png"), full_page=True)
                result["interactions"]["memory"] = {"chain_nodes": nodes, "refs": n, "ref_detail": detail[:200],
                                                    "diff_items": page.locator(".mem-item").count()}
                # market chart
                page.goto(url + "#market"); page.wait_for_timeout(2000)
                result["interactions"]["market_chart_canvas"] = page.locator("#pchart canvas").count()
                # live update stream reachable
                page.goto(url + "#arena"); page.wait_for_timeout(2500)
                result["interactions"]["sse_connected"] = page.evaluate("document.querySelector('#livedot').classList.contains('on')")
                # controls: STOP works (temp runtime), orders cannot be enabled from the page
                page.goto(url + "#system"); page.wait_for_timeout(1500)
                page.click("#b-stop"); page.wait_for_timeout(500)
                result["interactions"]["stop_button"] = page.inner_text("#ctrlmsg")[:120]
                result["interactions"]["order_enable_endpoint_status"] = page.evaluate(
                    "fetch('/api/control/enable-orders',{method:'POST'}).then(r=>r.status)")
            ctx.close()
        browser.close()
    srv.should_exit = True
    pages = result["pages"].values()
    result["summary"] = {"pages_checked": len(result["pages"]),
                         "console_errors": sum(len(p["console_errors"]) for p in pages),
                         "failed_requests": sum(len(p["failed_requests"]) for p in pages),
                         "pages_with_overflow": [k for k, p in result["pages"].items() if p["horizontal_overflow_px"] > 1],
                         "missing_expected_text": [k for k, p in result["pages"].items() if not p["expected_text_found"]],
                         "load_errors": [k for k, p in result["pages"].items() if p["load_error"]]}
    write_json(REPORTS / "browser_check.json", result)
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=str(ROOT))
    ap.add_argument("--out", default=str(REPORTS / "screenshots"))
    a = ap.parse_args()
    r = run(Path(a.base), Path(a.out))
    print(json.dumps({"summary": r["summary"], "interactions": r["interactions"]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
