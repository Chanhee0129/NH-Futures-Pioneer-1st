"""HTML pages that print the recorded facts of one DEMO trade (trade.json), one page per
event: entry order of each leg, fill confirmation, open position, exit order, exit fill.

Every number comes from the executor ledger, the websocket record or a read-only account
response. The header of each page says so and says it is not a broker (HTS) screen.
"""
from __future__ import annotations

import html
import json
from pathlib import Path

from week04.evidence.capture import EVIDENCE, INSTRUMENT_A, INSTRUMENT_B, MONTH, PAGE_STYLE, RAW, _table, now, record, screenshot

NAMES = {"A116C000": "삼성전자 주식선물 2026-12", "A056C000": "미니코스피200 선물 2026-12"}
SIDE = {"SELL": "매도", "BUY": "매수"}
CATEGORY = {"validation": "운영자 승인 DEMO 검증 거래 (전략 신호 거래 아님)", "strategy": "전략 신호 거래"}


def _clock(stamp):
    return "" if not stamp else str(stamp)[11:23]


def _kpis(pairs):
    return '<div class="kpi">' + "".join(
        f"<div>{html.escape(str(k))}<b>{html.escape('' if v is None else str(v))}</b></div>" for k, v in pairs) + "</div>"


def _order_rows(orders):
    return [{"구분": "진입" if o["scope"] == "entry" else "청산", "종목": o["symbol"], "종목명": NAMES.get(o["symbol"], ""),
             "매매": SIDE.get(o["side"], o["side"]), "주문유형": o["order_type"], "주문수량": o["quantity"],
             "체결수량": o["filled"], "미체결": o["remaining"], "체결가": o["fill_price"],
             "주문요청(원장)": _clock(o.get("requested_at")), "접수확인(원장)": _clock(o.get("acknowledged_at")),
             "거래소 체결시각": o.get("exchange_filled_time"), "주문번호(해시)": o["order_id_masked"],
             "체결 출처": o["fill_source"]} for o in orders]


ORDER_COLUMNS = ["구분", "종목", "종목명", "매매", "주문유형", "주문수량", "주문요청(원장)", "접수확인(원장)", "주문번호(해시)"]
FILL_COLUMNS = ["구분", "종목", "매매", "주문수량", "체결수량", "미체결", "체결가", "거래소 체결시각", "주문번호(해시)", "체결 출처"]


def _quotes(trade):
    quotes = trade.get("quotes_before_entry") or {}
    rows = [{"종목": symbol, "종목명": NAMES.get(symbol, ""), "매수1호가": q.get("bid"), "매도1호가": q.get("ask"),
             "매수잔량": q.get("bid_qty"), "매도잔량": q.get("ask_qty"), "직전 분봉 종가": q.get("close"),
             "분봉 종료": _clock(q.get("bar_end"))} for symbol, q in quotes.items() if isinstance(q, dict)]
    head = f"<h2>주문 직전 호가 — 웹소켓 수신 기록 ({html.escape(_clock(quotes.get('observed_at')))})</h2>"
    return head + _table(rows, ["종목", "종목명", "매수1호가", "매도1호가", "매수잔량", "매도잔량", "직전 분봉 종가", "분봉 종료"])


def _timeline(trade, events):
    rows = [{"시각": _clock(row["at"]), "원장 이벤트": row.get("event"), "상태": row.get("phase"),
             "사유": row.get("reason"), "계좌 잔고 일치": row.get("positions_match")}
            for row in trade["timeline"] if row.get("event") in events]
    return "<h2>실행 원장 기록</h2>" + _table(rows, ["시각", "원장 이벤트", "상태", "사유", "계좌 잔고 일치"])


def _page(trade, title, subtitle, body):
    return f"""<!doctype html><html lang="ko"><head><meta charset="utf-8"><style>{PAGE_STYLE}
.tag{{display:inline-block;background:#ffe9c7;color:#7a4a00;border-radius:4px;padding:2px 8px;font-size:12px;margin-left:8px}}</style></head><body>
<header><h1>{html.escape(title)}<span class="tag">{html.escape(CATEGORY[trade['trade_category']])}</span></h1>
<p>{html.escape(subtitle)} · NH선물 국내 DEMO(모의) · 거래 ID {html.escape(trade['trade_id'])} ·
실행 원장·웹소켓 기록·계좌 조회 응답을 표로 옮긴 화면이며 증권사 HTS 화면이 아님</p></header><main>{body}
<p class="note">주문번호는 해시로 가렸다. 수수료는 공개 요율 추정이고 그 밖의 값은 기록된 값이다.
원본: results/evidence/trades/{html.escape(trade['trade_id'])}/trade.json · 승인 근거: {html.escape(str(trade.get('approval') or ''))}</p>
</main></body></html>"""


def _leg(trade, scope, index):
    return [o for o in trade["orders"] if o["scope"] == scope][index]


def views(trade, open_snapshot=None):
    """(key, file prefix, event type, event time, title, html, row count) for each page that has data."""
    sizing, pnl = trade.get("sizing") or {}, trade["pnl"]
    entry = [o for o in trade["orders"] if o["scope"] == "entry"]
    exits = [o for o in trade["orders"] if o["scope"] != "entry"]
    common = [("방향", trade.get("direction")), ("헤지 비율 β", None if not sizing else round(sizing.get("effective_beta", 0), 4)),
              ("헤지 오차", None if not sizing else f"{sizing.get('hedge_error', 0):.2%}"),
              ("총 명목(원)", None if not sizing else f"{sizing.get('gross_notional', 0):,.0f}")]
    out = []
    for index, label in enumerate(("legA", "legB")):
        if index >= len(entry):
            continue
        order = entry[index]
        body = _kpis([("종목", order["symbol"]), ("매매", SIDE.get(order["side"])), ("수량(계약)", order["quantity"]),
                      ("주문유형", "시장가"), ("주문 요청", _clock(order.get("requested_at"))),
                      ("접수 확인", _clock(order.get("acknowledged_at")))] + common[:1])
        body += "<h2>진입 주문</h2>" + _table(_order_rows([order]), ORDER_COLUMNS) + _quotes(trade)
        body += _timeline(trade, ("order_intent", "order_acknowledged"))
        out.append((f"order_entry_{label}", f"0{4 + index}_order_entry_{label}", f"order_entry_{label}",
                    order.get("acknowledged_at"), f"진입 주문 — 레그 {'AB'[index]} {NAMES.get(order['symbol'], order['symbol'])}",
                    body, 12))
    if entry:
        body = _kpis([("진입 체결 확인", _clock(trade.get("position_open_confirmed_at"))),
                      ("첫 거래소 체결시각", min((o["exchange_filled_time"] for o in entry if o["exchange_filled_time"]), default=None)),
                      ("미체결 합계", sum(o["remaining"] for o in entry))] + common)
        body += "<h2>진입 체결 — 계좌 주문내역(order-history) 응답</h2>" + _table(_order_rows(entry), FILL_COLUMNS)
        body += _timeline(trade, ("account_reconciled", "state_changed"))
        out.append(("fill_confirmation", "06_fill_confirmation", "fill_confirmation", trade.get("position_open_confirmed_at"),
                    "진입 체결 확인 — 두 레그", body, 14))
    if open_snapshot and not open_snapshot.get("error"):
        deposit = open_snapshot.get("deposit") or {}
        body = _kpis([("조회 시각", _clock(open_snapshot.get("taken_at"))), ("보유 포지션", open_snapshot.get("open_position_count")),
                      ("미체결 주문", open_snapshot.get("pending_order_count")), ("주문가능현금", deposit.get("ord_psb_tot_amt")),
                      ("요청 보유 시간(초)", trade.get("hold_seconds_requested"))] + common)
        body += "<h2>보유 포지션 — 계좌 잔고(open-interest) 응답</h2>" + _table(
            open_snapshot.get("positions", []), ["symbol", "side", "quantity", "closable", "avg_price", "avg_price_status"])
        body += "<h2>이 시점의 당일 주문내역</h2>" + _table(
            open_snapshot.get("order_history", []), ["exchange_filled_time", "symbol", "side", "quantity", "filled",
                                                     "remaining", "fill_price", "status", "order_id_masked"])
        out.append(("position_open", "07_position_open", "position_open", open_snapshot.get("taken_at"),
                    "포지션 보유 — 진입 후 청산 전 계좌 잔고", body,
                    10 + len(open_snapshot.get("positions", [])) + len(open_snapshot.get("order_history", []))))
    if exits:
        body = _kpis([("청산 사유", trade.get("exit_reason")), ("청산 주문 수", len(exits)),
                      ("청산 요청", _clock(exits[0].get("requested_at"))), ("접수 확인", _clock(exits[-1].get("acknowledged_at")))])
        body += "<h2>청산 주문 — 두 레그 반대매매</h2>" + _table(_order_rows(exits), ORDER_COLUMNS)
        body += _timeline(trade, ("order_intent", "order_acknowledged", "state_changed"))
        out.append(("exit_order", "08_exit_order", "exit_order", exits[-1].get("acknowledged_at"),
                    "청산 주문 — 두 레그", body, 16))
        post = (trade.get("account_snapshots") or {}).get("post") or {}
        body = _kpis([("평탄 확인(실행기)", trade.get("flat_verified")), ("청산 확인", _clock(trade.get("closed_at"))),
                      ("계좌 보유/미체결", f"{post.get('open_position_count')} / {post.get('pending_order_count')}"),
                      ("총손익(원)", pnl.get("gross_krw")), ("추정 수수료(원)", pnl.get("fees_estimated_krw")),
                      ("순손익 계산(원)", pnl.get("net_computed_krw")), ("계좌 현금 변화(원)", pnl.get("account_cash_change_krw")),
                      ("계좌−계산 차이(원)", pnl.get("account_minus_computed_krw"))])
        body += "<h2>청산 체결 — 계좌 주문내역(order-history) 응답</h2>" + _table(_order_rows(exits), FILL_COLUMNS)
        body += "<h2>전체 주문 4건</h2>" + _table(_order_rows(trade["orders"]), FILL_COLUMNS)
        body += ("<p class='note'>이 거래의 손익은 주문·체결·청산 경로를 확인한 비용이며 전략 성과에 넣지 않는다 "
                 f"(counts_for_strategy_performance = {str(trade['counts_for_strategy_performance']).lower()}).</p>")
        out.append(("exit_fill", "09_exit_fill", "exit_fill", trade.get("closed_at"), "청산 체결·평탄 확인·손익 대사", body, 20))
    return out


def render(trade_id, *, open_snapshot_path=None, after_the_fact=False):
    """Write and screenshot every page of a trade; one manifest row each. Returns the rows."""
    trade = json.loads((EVIDENCE / "trades" / trade_id / "trade.json").read_text(encoding="utf-8"))
    open_snapshot = json.loads(Path(open_snapshot_path).read_text(encoding="utf-8")) if open_snapshot_path else None
    pages = EVIDENCE / "pages"
    pages.mkdir(parents=True, exist_ok=True)
    rows = []
    for key, prefix, event, at, title, body, lines in views(trade, open_snapshot):
        stamp = str(at or "")[:19].replace("-", "").replace(":", "").replace("T", "_") or "unknown_time"
        name = f"{prefix}_{stamp}"
        page = pages / f"{name}.html"
        page.write_text(_page(trade, title, f"이벤트 시각 {str(at)[:23]}", body), encoding="utf-8")
        ok = screenshot(page, RAW / f"{name}.png", width=1500, height=min(1700, 430 + 40 * lines), wait_ms=1500)
        orders = [o["order_id_masked"] for o in trade["orders"]
                  if key in ("fill_confirmation", "position_open", "exit_fill")
                  or (key.startswith("order_entry") and o is _leg(trade, "entry", 0 if key.endswith("legA") else 1))
                  or (key == "exit_order" and o["scope"] != "entry")]
        rows.append(record({
            "file_name": f"close_run/{name}.png", "captured_at": now().isoformat(timespec="seconds"),
            "instrument_a": INSTRUMENT_A, "instrument_b": INSTRUMENT_B, "month": MONTH, "event_type": event,
            "source_kind": "rendering of executor ledger + websocket record + read-only account API response",
            "strategy_trade": trade["strategy_trade"],
            "operator_approved_demo_validation": trade["operator_approved_demo_validation"],
            "caption": title, "related_order_id": ";".join(orders), "related_trade_id": trade_id,
            "notes": f"event time {at}; " + ("rendered after the event from the saved ledger and account snapshot"
                                             if after_the_fact else "rendered right after the trade finished"),
            "status": "captured" if ok else "capture_failed"}))
    return rows


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="거래 1건의 이벤트별 증거 화면 생성")
    parser.add_argument("--trade-id", required=True)
    parser.add_argument("--open-snapshot")
    parser.add_argument("--after-the-fact", action="store_true")
    args = parser.parse_args()
    for row in render(args.trade_id, open_snapshot_path=args.open_snapshot, after_the_fact=args.after_the_fact):
        print(row["file_name"], row["status"])
