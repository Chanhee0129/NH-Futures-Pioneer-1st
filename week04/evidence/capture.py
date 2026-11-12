"""Capture raw evidence: screenshots of the live dashboard and of pages that show real
API responses, each with a manifest row.

    python -X utf8 -m week04.evidence.capture status --label start
    python -X utf8 -m week04.evidence.capture dashboard --name 02_shadow_dashboard_start --event shadow_dashboard
    python -X utf8 -m week04.evidence.capture account --name 01_account_start --event account_snapshot --snapshot <json>

What a capture is
- `dashboard`: a headless-browser screenshot of the running operator dashboard
  (week04/dashboard/server.py), i.e. a real screen of our own program.
- `account` / `orders`: a page that prints the fields of a saved read-only account
  snapshot (week04/account_snapshot.py) and its screenshot. The page header says it is a
  rendering of the API response, not a broker (HTS) screen.
No capture is ever edited afterwards; a failed capture is recorded as failed.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timedelta, timezone
import html
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
from urllib import request

WEEK04 = Path(__file__).resolve().parents[1]
RAW = WEEK04 / "screenshots" / "close_run"
EVIDENCE = WEEK04 / "results" / "evidence"
KST = timezone(timedelta(hours=9))
DASHBOARD = "http://127.0.0.1:8765"
BROWSERS = (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe")
FIELDS = ["file_name", "captured_at", "instrument_a", "instrument_b", "month", "event_type", "source_kind",
          "strategy_trade", "operator_approved_demo_validation", "caption", "related_order_id",
          "related_trade_id", "notes", "status"]
INSTRUMENT_A, INSTRUMENT_B, MONTH = "A116C000", "A056C000", "2026-12"


def now():
    return datetime.now(KST)


def browser():
    for path in BROWSERS:
        if Path(path).is_file():
            return path
    return None


def screenshot(target, out, *, width=1300, height=1250, wait_ms=6000, profile_tag=""):
    """Headless screenshot of a URL or a local HTML file. Returns True when a PNG was written."""
    exe = browser()
    if exe is None:
        return False
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    url = target if str(target).startswith("http") else Path(target).resolve().as_uri()
    # The profile lives next to the run folders (untracked) rather than in the system temp
    # folder: the system drive ran out of space during the 2026-11-12 close run.
    profile = WEEK04 / "Opportunity Engine" / "results" / f".evidence_browser_profile{profile_tag}"
    try:
        subprocess.run([exe, "--headless=new", "--disable-gpu", "--hide-scrollbars",
                        f"--window-size={width},{height}", f"--virtual-time-budget={wait_ms}",
                        f"--user-data-dir={profile}", f"--screenshot={out}", url],
                       capture_output=True, timeout=90)
    except (OSError, subprocess.SubprocessError):
        return False
    return out.is_file() and out.stat().st_size > 2000


_RECORD_LOCK = threading.Lock()


def record(row):
    """Append one manifest row (CSV and JSONL). Unknown keys are dropped, missing ones empty."""
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    row = {key: row.get(key, "") for key in FIELDS}
    path = EVIDENCE / "screenshots_manifest.csv"
    with _RECORD_LOCK:
        new = not path.exists()
        with path.open("a", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=FIELDS)
            if new:
                writer.writeheader()
            writer.writerow(row)
        with (EVIDENCE / "screenshots_manifest.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, ensure_ascii=False) + chr(10))
    return row


def dashboard_state():
    try:
        with request.urlopen(DASHBOARD + "/api/state", timeout=5) as response:
            return json.loads(response.read().decode("utf-8"))
    except Exception:
        return None


def latest_account_snapshot():
    files = sorted((WEEK04 / "results" / "account").glob("account_*.json"))
    return files[-1] if files else None


def _table(rows, columns):
    head = "".join(f"<th>{html.escape(str(c))}</th>" for c in columns)
    body = "".join("<tr>" + "".join(f"<td>{html.escape('' if r.get(c) is None else str(r.get(c)))}</td>"
                                    for c in columns) + "</tr>" for r in rows)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body or '<tr><td colspan=99>0건</td></tr>'}</tbody></table>"


PAGE_STYLE = """
body{font-family:'Malgun Gothic','Segoe UI',sans-serif;margin:0;background:#f4f6f9;color:#16202e}
header{background:#12325b;color:#fff;padding:18px 28px}
header h1{margin:0;font-size:22px} header p{margin:6px 0 0;font-size:13px;opacity:.85}
main{padding:20px 28px} h2{font-size:15px;margin:22px 0 8px;color:#12325b}
table{border-collapse:collapse;width:100%;background:#fff;font-size:13px}
th,td{border:1px solid #d7dde6;padding:7px 10px;text-align:right} th{background:#e9eef5;text-align:center}
td:first-child,th:first-child{text-align:left}
.kpi{display:flex;gap:12px;flex-wrap:wrap}.kpi div{background:#fff;border:1px solid #d7dde6;border-radius:6px;padding:10px 16px;min-width:150px}
.kpi b{display:block;font-size:20px;margin-top:4px}.note{font-size:12px;color:#5b6676;margin-top:14px}
.ok{color:#0a7a3d}.warn{color:#b3541e}
"""


def account_page(snapshot, title):
    """HTML that prints a saved account snapshot. Every value comes from the API response."""
    deposit = snapshot.get("deposit") or {}
    orders = snapshot.get("order_history", [])
    flat = snapshot.get("open_position_count") == 0 and snapshot.get("pending_order_count") == 0
    kpis = [("보유 포지션", snapshot.get("open_position_count")), ("미체결 주문", snapshot.get("pending_order_count")),
            ("당일 주문내역", snapshot.get("order_history_count")), ("주문가능현금", deposit.get("ord_psb_tot_amt")),
            ("누적 수수료", deposit.get("fee")), ("영업일", deposit.get("business_date"))]
    order_columns = ["exchange_filled_time", "symbol", "side", "quantity", "filled", "remaining", "fill_price",
                     "price_source", "status", "order_id_masked"]
    return f"""<!doctype html><html lang="ko"><head><meta charset="utf-8"><style>{PAGE_STYLE}</style></head><body>
<header><h1>{html.escape(title)}</h1>
<p>NH선물 국내 DEMO 계좌 조회 응답(읽기 전용 API)을 그대로 표로 옮긴 화면 · 조회 시각 {html.escape(str(snapshot.get('taken_at')))} ·
주문·취소 전송 {snapshot.get('orders_sent')}/{snapshot.get('cancels_sent')}건 · 증권사 HTS 화면이 아님</p></header><main>
<div class="kpi">{''.join(f'<div>{html.escape(k)}<b>{html.escape(str(v))}</b></div>' for k, v in kpis)}</div>
<p class="{'ok' if flat else 'warn'}">{'보유 0 · 미체결 0 (평탄)' if flat else '보유 또는 미체결이 남아 있음'}</p>
<h2>보유 포지션 (open-interest)</h2>{_table(snapshot.get('positions', []), ['symbol', 'side', 'quantity', 'closable', 'avg_price', 'avg_price_status'])}
<h2>당일 주문·체결 내역 (order-history)</h2>{_table(orders, order_columns)}
<p class="note">주문번호는 해시로 가렸다. 계좌번호·인증값은 저장하지 않는다. 원본: results/account/{html.escape(str(snapshot.get('_file', '')))}</p>
</main></body></html>"""


def capture_dashboard(name, event, caption, **extra):
    file_name = f"{name}_{now().strftime('%Y%m%d_%H%M%S')}.png" if extra.pop("stamp", False) else f"{name}.png"
    taken_at = now()
    ok = screenshot(DASHBOARD + "/", RAW / file_name, profile_tag=extra.pop("profile_tag", ""))
    state = dashboard_state() or {}
    notes = extra.pop("notes", "")
    spread = state.get("spread") or {}
    detail = f"run={(state.get('run') or {}).get('name')}; mode={(state.get('mode') or {}).get('label')}; z={spread.get('z_score')}"
    return record({"file_name": f"close_run/{file_name}", "captured_at": taken_at.isoformat(timespec="seconds"),
                   "instrument_a": INSTRUMENT_A, "instrument_b": INSTRUMENT_B, "month": MONTH, "event_type": event,
                   "source_kind": "live dashboard screenshot (our program)", "caption": caption,
                   "strategy_trade": extra.get("strategy_trade", False),
                   "operator_approved_demo_validation": extra.get("operator_approved_demo_validation", False),
                   "related_trade_id": extra.get("related_trade_id", ""), "related_order_id": extra.get("related_order_id", ""),
                   "notes": "; ".join(x for x in (notes, detail) if x), "status": "captured" if ok else "capture_failed"})


def capture_account(name, event, caption, snapshot_path=None, **extra):
    path = Path(snapshot_path) if snapshot_path else latest_account_snapshot()
    if path is None or not path.is_file():
        return record({"file_name": f"close_run/{name}.png", "captured_at": now().isoformat(timespec="seconds"),
                       "event_type": event, "caption": caption, "status": "no_account_snapshot"})
    snapshot = json.loads(path.read_text(encoding="utf-8"))
    snapshot["_file"] = path.name
    file_name = f"{name}_{now().strftime('%Y%m%d_%H%M%S')}.png" if extra.pop("stamp", False) else f"{name}.png"
    pages = EVIDENCE / "pages"
    pages.mkdir(parents=True, exist_ok=True)
    page = pages / (Path(file_name).stem + ".html")
    page.write_text(account_page(snapshot, extra.pop("title", caption)), encoding="utf-8")
    rows = len(snapshot.get("order_history", [])) + len(snapshot.get("positions", []))
    ok = screenshot(page, RAW / file_name, width=1300, height=min(1600, 520 + 34 * rows))
    return record({"file_name": f"close_run/{file_name}", "captured_at": now().isoformat(timespec="seconds"),
                   "instrument_a": INSTRUMENT_A, "instrument_b": INSTRUMENT_B, "month": MONTH, "event_type": event,
                   "source_kind": "rendering of read-only NH DEMO account API response", "caption": caption,
                   "strategy_trade": extra.get("strategy_trade", False),
                   "operator_approved_demo_validation": extra.get("operator_approved_demo_validation", False),
                   "related_trade_id": extra.get("related_trade_id", ""),
                   "related_order_id": ";".join(str(o.get("order_id_masked")) for o in snapshot.get("order_history", [])),
                   "notes": f"account snapshot {path.name} taken {snapshot.get('taken_at')}; " + extra.get("notes", ""),
                   "status": "captured" if ok else "capture_failed"})


SENSITIVE = ("ac_no", "ac_nm", "acnt", "token", "secret", "appkey", "ord_id", "ip")


def _public(value):
    """Drop any field whose name looks like an account or credential field (market data has none)."""
    if isinstance(value, dict):
        return {key: _public(item) for key, item in value.items()
                if not any(mark in str(key).lower() for mark in SENSITIVE)}
    if isinstance(value, list):
        return [_public(item) for item in value]
    return value


def _response_tables(response):
    scalars = [{"필드": key, "값": value} for key, value in response.items() if not isinstance(value, (dict, list))]
    parts = [_table(scalars, ["필드", "값"])] if scalars else []
    for key, value in response.items():
        rows = value if isinstance(value, list) else [value] if isinstance(value, dict) else []
        rows = [row for row in rows if isinstance(row, dict)]
        if rows:
            columns = list(dict.fromkeys(column for row in rows for column in row))
            if len(rows) == 1:
                parts.append(f"<h2>{html.escape(str(key))}</h2>" + _table(
                    [{"필드": column, "값": rows[0].get(column)} for column in columns], ["필드", "값"]))
            else:
                parts.append(f"<h2>{html.escape(str(key))}</h2>" + _table(rows[:12], columns[:12]))
    return "".join(parts)


def quote_page(snapshot):
    blocks = []
    for item in snapshot["quotes"]:
        body = (_response_tables(item["response"]) if isinstance(item.get("response"), dict)
                else f"<p class='warn'>조회 실패: {html.escape(str(item.get('error')))}</p>")
        blocks.append(f"<div><h2 style='font-size:17px'>{html.escape(item['symbol'])} · {html.escape(item['name'])} · "
                      f"{html.escape(item['path'])} · 응답 수신 {html.escape(item['received_at'][11:23])}</h2>{body}</div>")
    return f"""<!doctype html><html lang="ko"><head><meta charset="utf-8"><style>{PAGE_STYLE}
main{{display:grid;grid-template-columns:1fr 1fr;gap:24px}}</style></head><body>
<header><h1>시세·호가 스냅샷 — NH 국내 DEMO REST 응답</h1>
<p>조회 {html.escape(snapshot['taken_at'])} · 읽기 전용 시세 API(price) 응답의 필드를 이름 그대로 옮긴 화면 ·
주문 전송 0건 · 증권사 HTS 화면이 아님 · 원본 results/evidence/quotes/{html.escape(snapshot['file'])}</p></header>
<main>{''.join(blocks)}</main></body></html>"""


def capture_quotes(name, event, caption, **extra):
    """Ask the read-only market-data API for price and order book of both legs and screenshot the answer."""
    from week04.research.nh_readonly import NHReadOnly, ReadOnlyError
    stamp = now()
    snapshot = {"taken_at": stamp.isoformat(timespec="seconds"), "environment": "DEMO", "orders_sent": 0, "quotes": []}
    try:
        client = NHReadOnly()
    except Exception as exc:
        client, snapshot["error"] = None, type(exc).__name__
    names = {INSTRUMENT_A: "삼성전자 주식선물 2026-12", INSTRUMENT_B: "미니코스피200 선물 2026-12"}
    for symbol in (INSTRUMENT_A, INSTRUMENT_B) if client else ():
        # price-bid answered HTTP 400 to {"sym": ...} on 2026-11-12 (request format unknown), so only
        # the current-price call is made; it carries the best bid and ask.
        for path in ("/trade/v1/domestic/price",):
            item = {"symbol": symbol, "name": names[symbol], "path": path}
            try:
                item["response"] = _public(client.call(path, {"sym": symbol}))
            except ReadOnlyError as exc:
                item["error"] = f"{exc.category} {exc.http_status or ''}".strip()
            item["received_at"] = now().isoformat()
            snapshot["quotes"].append(item)
    folder = EVIDENCE / "quotes"
    folder.mkdir(parents=True, exist_ok=True)
    snapshot["file"] = f"quote_{stamp.strftime('%Y%m%d_%H%M%S')}.json"
    (folder / snapshot["file"]).write_text(json.dumps(snapshot, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    file_name = f"{name}_{stamp.strftime('%Y%m%d_%H%M%S')}.png"
    answered = [item for item in snapshot["quotes"] if "response" in item]
    ok = False
    if answered:
        page = EVIDENCE / "pages" / (Path(file_name).stem + ".html")
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text(quote_page(snapshot), encoding="utf-8")
        rows = max(len(item["response"]) for item in answered)
        ok = screenshot(page, RAW / file_name, width=1500, height=min(2600, 260 + 35 * rows), wait_ms=1500)
    return record({"file_name": f"close_run/{file_name}" if ok else "", "captured_at": stamp.isoformat(timespec="seconds"),
                   "instrument_a": INSTRUMENT_A, "instrument_b": INSTRUMENT_B, "month": MONTH, "event_type": event,
                   "source_kind": "rendering of read-only NH DEMO market-data REST responses (price)",
                   "strategy_trade": False,
                   "operator_approved_demo_validation": extra.get("operator_approved_demo_validation", False),
                   "caption": caption, "related_trade_id": extra.get("related_trade_id", ""),
                   "notes": f"raw responses quotes/{snapshot['file']}; answered {len(answered)}/{len(snapshot['quotes'])}; " + extra.get("notes", ""),
                   "status": "captured" if ok else "capture_failed"})


def run_status(label):
    """One JSON with the account, the SHADOW run and the frozen strategy at this moment."""
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    state = dashboard_state() or {}
    account_path = latest_account_snapshot()
    account = json.loads(account_path.read_text(encoding="utf-8")) if account_path else None
    selected = None
    path = WEEK04 / "results" / "cost_aware" / "selected_pair_strategy.json"
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        selected = {key: data.get(key) for key in ("run_id", "decision", "live_mode", "reason", "candidates_tested")}
    executor = state.get("executor") or state.get("execution") or {}
    status = {
        "label": label, "captured_at": now().isoformat(timespec="seconds"),
        "execution_mode": (state.get("mode") or {}).get("label"),
        "real_broker_orders_enabled": (state.get("mode") or {}).get("real_broker_orders"),
        "shadow_run": state.get("run"), "session": state.get("session"), "connection": state.get("connection"),
        "instruments": state.get("instruments"), "quotes": state.get("quotes"), "spread": state.get("spread"),
        "engine": state.get("engine"), "selected_strategy_dashboard": state.get("strategy"),
        "cost_aware_selection": selected, "executor": executor,
        "new_entries_allowed": None if not executor else not executor.get("entries_halted", False),
        "account": None if account is None else {
            "taken_at": account.get("taken_at"), "open_position_count": account.get("open_position_count"),
            "pending_order_count": account.get("pending_order_count"),
            "order_history_count": account.get("order_history_count"), "deposit": account.get("deposit"),
            "source_file": account_path.name},
        "note": "기대손익 평가는 results/evidence/shadow_signal_log.csv 참조. 전략 선정이 없어 기본 상태는 SHADOW.",
    }
    out = EVIDENCE / f"run_status_{label}.json"
    out.write_text(json.dumps(status, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return out, status


def main(argv=None):
    parser = argparse.ArgumentParser(description="README용 원본 증거 캡처(실제 화면·실제 응답만)")
    sub = parser.add_subparsers(dest="command", required=True)
    status = sub.add_parser("status")
    status.add_argument("--label", required=True)
    for name in ("dashboard", "account", "quotes"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--name", required=True)
        cmd.add_argument("--event", required=True)
        cmd.add_argument("--caption", required=True)
        cmd.add_argument("--stamp", action="store_true", help="파일 이름에 캡처 시각을 붙임")
        cmd.add_argument("--validation", action="store_true", help="운영자 승인 검증 거래 관련")
        cmd.add_argument("--trade-id", default="")
        cmd.add_argument("--notes", default="")
        if name == "account":
            cmd.add_argument("--snapshot")
            cmd.add_argument("--title")
    args = parser.parse_args(argv)
    if args.command == "status":
        out, payload = run_status(args.label)
        print(json.dumps({"file": str(out), "mode": payload["execution_mode"], "account": payload["account"]},
                         ensure_ascii=False, default=str))
        return 0
    extra = {"stamp": args.stamp, "operator_approved_demo_validation": args.validation,
             "related_trade_id": args.trade_id, "notes": args.notes}
    if args.command == "dashboard":
        row = capture_dashboard(args.name, args.event, args.caption, **extra)
    elif args.command == "quotes":
        row = capture_quotes(args.name, args.event, args.caption, **extra)
    else:
        if args.title:
            extra["title"] = args.title
        row = capture_account(args.name, args.event, args.caption, args.snapshot, **extra)
    print(json.dumps(row, ensure_ascii=False))
    return 0 if row["status"] == "captured" else 1


if __name__ == "__main__":
    raise SystemExit(main())
