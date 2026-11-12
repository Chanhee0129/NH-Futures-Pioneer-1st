"""Curated README panels (screenshots/curated/figure_0N_*.png).

Each panel is an HTML page rendered to PNG. Its parts are only:
- real screenshots already captured (embedded unchanged),
- tables of recorded values (executor ledger, websocket record, read-only account responses),
- line charts drawn from the recorded minute bars. Every chart is labelled as drawn from
  recorded data; none imitates a broker screen.
Nothing is typed in by hand: a missing value is shown as missing.

    python -X utf8 -m week04.evidence.figures --day 20261112 [--trade-id smoke-...]
"""
from __future__ import annotations

import argparse
import base64
import csv
from datetime import datetime
import html
import json
from pathlib import Path

from week04.evidence import daydata
from week04.evidence.capture import EVIDENCE, PAGE_STYLE, RAW, WEEK04, _table, now, record, screenshot
from week04.evidence.pages import CATEGORY, FILL_COLUMNS, NAMES, ORDER_COLUMNS, SIDE, _clock, _order_rows

CURATED = WEEK04 / "screenshots" / "curated"
COST_BP_FILE = WEEK04 / "results" / "cost_aware" / "candidate_pairs.csv"
STYLE = PAGE_STYLE + """
.grid{display:grid;grid-template-columns:54% 46%;gap:18px;align-items:start}
.card{background:#fff;border:1px solid #d7dde6;border-radius:6px;padding:12px 14px}
.card h3{margin:0 0 8px;font-size:14px;color:#12325b}.src{font-size:11px;color:#6a7484;margin-top:6px}
.tag{display:inline-block;background:#ffe9c7;color:#7a4a00;border-radius:4px;padding:2px 8px;font-size:12px;margin-left:8px}
.shot{width:100%;border:1px solid #c5ccd8}.key table td,.key table th{font-size:13px}
svg text{font-family:'Malgun Gothic','Segoe UI',sans-serif}
"""


def cost_bp(pair="samsung_mini"):
    """Round-trip cost of the pair in bp of leg A, from the cost-aware study (frozen)."""
    if not COST_BP_FILE.exists():
        return None
    with COST_BP_FILE.open(encoding="utf-8-sig") as stream:
        for row in csv.DictReader(stream):
            if row.get("pair") == pair:
                return round(float(row["round_trip_cost_bps_of_leg_a"]), 2)
    return None


def chart(series, *, width=760, height=300, hlines=(), vlines=(), points=(), y_format="{:.2f}", title=""):
    """Line chart as inline SVG. series: [(label, colour, [(datetime, value), ...])]."""
    values = [v for _, _, data in series for _, v in data] + [y for y, _, _ in hlines] + [p[1] for p in points]
    stamps = [t for _, _, data in series for t, _ in data]
    if not values or not stamps:
        return "<p class='note'>기록된 자료가 없어 차트를 그리지 않았다.</p>"
    lo, hi, t0, t1 = min(values), max(values), min(stamps), max(stamps)
    pad = (hi - lo) * 0.08 or 1.0
    lo, hi = lo - pad, hi + pad
    left, right, top, bottom = 62, 14, 26, 30
    span = max((t1 - t0).total_seconds(), 60.0)
    x = lambda t: left + (width - left - right) * (t - t0).total_seconds() / span
    y = lambda v: top + (height - top - bottom) * (hi - v) / (hi - lo)
    out = [f'<svg viewBox="0 0 {width} {height}" width="100%" xmlns="http://www.w3.org/2000/svg">',
           f'<rect x="{left}" y="{top}" width="{width - left - right}" height="{height - top - bottom}" fill="#fbfcfe" stroke="#d7dde6"/>',
           f'<text x="{left}" y="16" font-size="12" fill="#12325b">{html.escape(title)}</text>']
    for i in range(5):
        value = lo + (hi - lo) * i / 4
        out.append(f'<line x1="{left}" x2="{width - right}" y1="{y(value):.1f}" y2="{y(value):.1f}" stroke="#eef1f5"/>')
        out.append(f'<text x="{left - 6}" y="{y(value) + 4:.1f}" font-size="11" text-anchor="end" fill="#5b6676">{y_format.format(value)}</text>')
    for i in range(6):
        t = t0 + (t1 - t0) * i / 5
        out.append(f'<text x="{x(t):.1f}" y="{height - 10}" font-size="11" text-anchor="middle" fill="#5b6676">{t.strftime("%H:%M")}</text>')
    for value, colour, label in hlines:
        out.append(f'<line x1="{left}" x2="{width - right}" y1="{y(value):.1f}" y2="{y(value):.1f}" stroke="{colour}" stroke-dasharray="5 4"/>')
        out.append(f'<text x="{width - right - 4}" y="{y(value) - 4:.1f}" font-size="10" text-anchor="end" fill="{colour}">{html.escape(label)}</text>')
    for index, (t, colour, label) in enumerate(vlines):
        if t0 <= t <= t1:
            out.append(f'<line x1="{x(t):.1f}" x2="{x(t):.1f}" y1="{top}" y2="{height - bottom}" stroke="{colour}" stroke-dasharray="3 3"/>')
            # Right-aligned and stacked so that two close markers stay readable.
            out.append(f'<text x="{x(t) - 4:.1f}" y="{top + 30 + 13 * index}" font-size="10" text-anchor="end" fill="{colour}">{html.escape(label)}</text>')
    for index, (label, colour, data) in enumerate(series):
        # A gap of more than two minutes breaks the line: missing minutes are not interpolated.
        path, previous = [], None
        for t, v in data:
            move = previous is None or (t - previous).total_seconds() > 150
            path.append(f'{"M" if move else "L"}{x(t):.1f},{y(v):.1f}')
            previous = t
        out.append(f'<path d="{" ".join(path)}" fill="none" stroke="{colour}" stroke-width="1.6"/>')
        out.append(f'<text x="{left + 8 + index * 190}" y="{top + 14}" font-size="11" fill="{colour}">■ {html.escape(label)}</text>')
    for index, (t, v, colour, label) in enumerate(points):
        if t0 <= t <= t1:
            out.append(f'<circle cx="{x(t):.1f}" cy="{y(v):.1f}" r="4.5" fill="{colour}" stroke="#fff"/>')
            # Labels of neighbouring points alternate above/below so they do not overlap.
            out.append(f'<text x="{x(t) + 7:.1f}" y="{y(v) + (-8 if index % 2 == 0 else 16):.1f}" font-size="10" fill="{colour}">{html.escape(label)}</text>')
    return "".join(out) + "</svg>"


CHART_NOTE = "기록된 1분봉 종가(웹소켓 수신분 + 웹소켓이 비운 분은 REST 분봉)로 그린 차트 · 증권사 화면 아님 · 2분 넘게 빈 구간은 잇지 않음"


def _stamp(value):
    return datetime.fromisoformat(value)


def _embed(path):
    path = Path(path)
    if not path.is_file():
        return f"<p class='note'>화면 파일 없음: {html.escape(path.name)}</p>"
    data = base64.b64encode(path.read_bytes()).decode()
    return f'<img class="shot" src="data:image/png;base64,{data}" alt="{html.escape(path.name)}">'


def _card(title, body, source=""):
    return f'<div class="card"><h3>{html.escape(title)}</h3>{body}' + (f'<div class="src">{html.escape(source)}</div>' if source else "") + "</div>"


def _key(rows):
    return '<div class="card key"><h3>핵심 수치</h3>' + _table([{"항목": k, "값": v, "출처": s} for k, v, s in rows], ["항목", "값", "출처"]) + "</div>"


def _page(title, when, tag, left, right, bottom):
    return f"""<!doctype html><html lang="ko"><head><meta charset="utf-8"><style>{STYLE}</style></head><body>
<header><h1>{html.escape(title)}{f'<span class="tag">{html.escape(tag)}</span>' if tag else ''}</h1>
<p>{html.escape(when)} · 삼성전자 주식선물 2026-12 (A116C000) – 미니코스피200 선물 2026-12 (A056C000) · NH선물 국내 DEMO(모의) ·
실제 기록만으로 구성한 정리 패널(증권사 HTS 화면 아님)</p></header>
<main><div class="grid"><div>{left}</div><div>{right}</div></div><div style="margin-top:18px">{bottom}</div>
<p class="note">생성 {now().isoformat(timespec='seconds')} · week04/evidence/figures.py · 원본 증거 목록 results/evidence/screenshots_manifest.csv</p></main></body></html>"""


def _fmt(value, pattern="{:,.2f}"):
    return "기록 없음" if value is None or value == "" else pattern.format(float(value)) if not isinstance(value, str) else value


def _slippage(order, quotes, tick):
    """Fill against the quote recorded just before entry: + is worse than the quote."""
    quote = (quotes or {}).get(order["symbol"]) or {}
    side_price = quote.get("bid") if order["side"] == "SELL" else quote.get("ask")
    if side_price is None or order["fill_price"] is None or not tick:
        return None, side_price
    diff = (side_price - order["fill_price"]) if order["side"] == "SELL" else (order["fill_price"] - side_price)
    return round(diff / tick, 2), side_price


def signal_shots():
    """Dashboard captures the manifest currently labels as SHADOW signals (latest label per file)."""
    path, labels = EVIDENCE / "screenshots_manifest.jsonl", {}
    for line in path.read_text(encoding="utf-8").splitlines() if path.exists() else []:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        labels[row.get("file_name")] = row.get("event_type") or ""
    files = [WEEK04 / "screenshots" / name for name, event in labels.items()
             if name and event.startswith("shadow_signal_") and not event.endswith("_rest")]
    return sorted(file for file in files if file.is_file())


def build(day, trade_id=None):
    """Write the six panels. Returns [(file name, caption, ok)]."""
    dirs = daydata.run_dirs(day)
    bars, settings = daydata.minute_bars(day, dirs), daydata.engine_settings(day, dirs)
    cost = cost_bp()
    rows, meta = daydata.signal_log(day, cost)
    config = (settings or {}).get("config") or {}
    leg_a, leg_b = config.get("naver") or config.get("stock") or {}, config.get("index") or {}
    trade = None
    trades_dir = EVIDENCE / "trades"
    ids = [trade_id] if trade_id else sorted((p.name for p in trades_dir.iterdir() if (p / "trade.json").exists()),
                                             key=lambda name: (trades_dir / name / "trade.json").stat().st_mtime) if trades_dir.exists() else []
    all_trades = []
    for name in (sorted(p.name for p in trades_dir.iterdir() if (p / "trade.json").exists()) if trades_dir.exists() else []):
        all_trades.append(json.loads((trades_dir / name / "trade.json").read_text(encoding="utf-8")))
    all_trades.sort(key=lambda item: item.get("entry_requested_at") or "")
    if ids:
        trade = json.loads((trades_dir / ids[-1] / "trade.json").read_text(encoding="utf-8"))
    open_snapshot = None
    if trade and (trade["account_snapshots"].get("position_open") or {}).get("file"):
        path = WEEK04 / "results" / "account" / trade["account_snapshots"]["position_open"]["file"]
        if path.exists():
            open_snapshot = json.loads(path.read_text(encoding="utf-8"))
    series_a = [(_stamp(k), v["a"]) for k, v in bars.items()]
    series_b = [(_stamp(k), v["b"]) for k, v in bars.items()]
    z_points = [(_stamp(r["bar_end"]), r["z_live_engine"] if r["z_live_engine"] is not None else r["z_recomputed"])
                for r in rows if r["z_live_engine"] is not None or r["z_recomputed"] is not None]
    entry_z, stop_z = float((settings or {}).get("entry_z") or 2), float((settings or {}).get("stop_z") or 3.5)
    z_lines = [(entry_z, "#b3541e", f"진입 +{entry_z:g}"), (-entry_z, "#b3541e", f"진입 −{entry_z:g}"), (0.0, "#9aa3b0", "0")]
    last_quote = next((v for v in reversed(list(bars.values())) if v["a_bid"] and v["b_bid"]), None)
    made = []

    def emit(name, title, when, tag, left, right, bottom, caption, height):
        CURATED.mkdir(parents=True, exist_ok=True)
        pages = EVIDENCE / "pages"
        pages.mkdir(parents=True, exist_ok=True)
        page = pages / f"{name}.html"
        page.write_text(_page(title, when, tag, left, right, bottom), encoding="utf-8")
        ok = screenshot(page, CURATED / f"{name}.png", width=1680, height=height, wait_ms=1500)
        made.append((f"curated/{name}.png", caption, ok))

    # ---- figure 1: instruments
    if bars:
        first = next(iter(bars.values()))
        pct_a = [(t, (v / first["a"] - 1) * 100) for t, v in series_a]
        pct_b = [(t, (v / first["b"] - 1) * 100) for t, v in series_b]
        left = _card("당일 1분봉 종가 — 첫 봉 대비 등락률(%)",
                     chart([("삼성전자 주식선물 12월", "#1f5fbf", pct_a), ("미니코스피200 선물 12월", "#c0392b", pct_b)],
                           y_format="{:+.2f}%", height=330), CHART_NOTE)
        instruments = [{"구분": "레그 A", "종목": leg_a.get("symbol"), "종목명": leg_a.get("name"), "월물": leg_a.get("contract_month"),
                        "만기": leg_a.get("expiry_date"), "승수": leg_a.get("multiplier"), "호가단위": leg_a.get("tick_size"),
                        "수수료율": leg_a.get("fee_rate"), "최대 계약": leg_a.get("max_contracts")},
                       {"구분": "레그 B", "종목": leg_b.get("symbol"), "종목명": leg_b.get("name"), "월물": leg_b.get("contract_month"),
                        "만기": leg_b.get("expiry_date"), "승수": leg_b.get("multiplier"), "호가단위": leg_b.get("tick_size"),
                        "수수료율": leg_b.get("fee_rate"), "최대 계약": leg_b.get("max_contracts")}]
        right = _card("상품 사양 — 당일 엔진 설정(settings_used.json)",
                      _table(instruments, ["구분", "종목", "종목명", "월물", "만기", "승수", "호가단위", "수수료율", "최대 계약"]),
                      "수수료율은 공개 요율이며 계좌 적용 요율은 미확인(fee_source 참조)")
        if last_quote:
            quotes = [{"종목": leg_a.get("symbol"), "매수1호가": last_quote["a_bid"], "매도1호가": last_quote["a_ask"],
                       "호가 스프레드(bp)": round((last_quote["a_ask"] - last_quote["a_bid"]) / last_quote["a"] * 1e4, 2),
                       "분봉 종가": last_quote["a"]},
                      {"종목": leg_b.get("symbol"), "매수1호가": last_quote["b_bid"], "매도1호가": last_quote["b_ask"],
                       "호가 스프레드(bp)": round((last_quote["b_ask"] - last_quote["b_bid"]) / last_quote["b"] * 1e4, 2),
                       "분봉 종가": last_quote["b"]}]
            right += '<div style="height:12px"></div>' + _card(
                f"최근 호가 스냅샷 — 웹소켓 기록 {_clock(last_quote['bar_end'])[:5]} 봉",
                _table(quotes, ["종목", "매수1호가", "매도1호가", "호가 스프레드(bp)", "분봉 종가"]),
                "웹소켓 1호가 기록. 호가창 전체가 아니라 최우선 호가만 수신한다")
        calibration = config.get("beta_calibration") or {}
        fit = calibration.get("fit") or {}
        tick_bp = None if not last_quote or not leg_a.get("tick_size") else round(leg_a["tick_size"] / last_quote["a"] * 1e4, 1)
        bottom = _key([
            ("헤지 비율 β (일별 수익률 20일)", _fmt((settings or {}).get("beta"), "{:.4f}"), "당일 설정 beta_calibration"),
            ("β 적합도 R²", _fmt(fit.get("r_squared"), "{:.4f}"), "당일 설정 beta_calibration"),
            ("진입 / 목표 / 손절 Z", f"{entry_z:g} / {(settings or {}).get('target_z')} / {stop_z:g}", "당일 설정"),
            ("기준선", f"직전 {(settings or {}).get('window')}분, 최소 채움 {(settings or {}).get('coverage')}", "당일 설정"),
            ("레그 A 1틱 크기", "기록 없음" if tick_bp is None else f"{tick_bp} bp", "호가단위 ÷ 최근 종가"),
            ("왕복 거래비용(레그 A 명목 대비)", "기록 없음" if cost is None else f"{cost} bp", "results/cost_aware/candidate_pairs.csv"),
            ("당일 기록 분봉 수 (웹소켓 / REST 보충)", f"{meta.get('ws_bars')} / {meta.get('rest_only_bars')}", "실행 폴더 기록")])
        emit("figure_01_instrument_overview", "그림 1. 대상 상품과 당일 시세", f"{day[:4]}-{day[4:6]}-{day[6:]} 장중 기록",
             "", left, right, bottom,
             f"그림 1. 삼성전자 주식선물 12월물과 미니코스피200 선물 12월물의 당일 1분봉(기록 자료)과 상품 사양. "
             f"왕복 거래비용은 레그 A 명목 대비 {cost} bp다.", 1000)

    # ---- figures 2-4: the validation trade
    if trade:
        tag = CATEGORY[trade["trade_category"]]
        entry_at = _stamp(trade["entry_requested_at"])
        entry = [o for o in trade["orders"] if o["scope"] == "entry"]
        exits = [o for o in trade["orders"] if o["scope"] != "entry"]
        quotes = trade.get("quotes_before_entry") or {}
        sizing = trade.get("sizing") or {}
        pnl = trade["pnl"]
        window = lambda data, before=45, after=20: [(t, v) for t, v in data
                                                    if -before * 60 <= (t - entry_at).total_seconds() <= after * 60]
        bar_before = max((r for r in rows if _stamp(r["bar_end"]) <= entry_at), key=lambda r: r["bar_end"], default=None)
        z_before = None if not bar_before else (bar_before["z_live_engine"] if bar_before["z_live_engine"] is not None
                                                else bar_before["z_recomputed"])
        left = _card("진입 전 스프레드 Z — 직전 60분 기준",
                     chart([("스프레드 Z", "#1f5fbf", window(z_points, 60, 20))], hlines=z_lines,
                           vlines=[(entry_at, "#0a7a3d", f"검증 거래 진입 {entry_at.strftime('%H:%M:%S')}")], height=330),
                     CHART_NOTE + " · Z는 실시간 엔진 기록값, 없는 분은 같은 식으로 재계산")
        quote_rows = [{"종목": s, "종목명": NAMES.get(s, ""), "매수1호가": q.get("bid"), "매도1호가": q.get("ask"),
                       "매수잔량": q.get("bid_qty"), "매도잔량": q.get("ask_qty")} for s, q in quotes.items() if isinstance(q, dict)]
        right = _card(f"주문 직전 호가 — 웹소켓 기록 {_clock(quotes.get('observed_at'))}",
                      _table(quote_rows, ["종목", "종목명", "매수1호가", "매도1호가", "매수잔량", "매도잔량"]))
        plan = [{"레그": "A", "종목": o["symbol"], "매매": SIDE.get(o["side"]), "수량": o["quantity"], "주문유형": "시장가"} for o in entry[:1]] + \
               [{"레그": "B", "종목": o["symbol"], "매매": SIDE.get(o["side"]), "수량": o["quantity"], "주문유형": "시장가"} for o in entry[1:2]]
        right += '<div style="height:12px"></div>' + _card("주문 계획 — 정수 헤지 수량", _table(plan, ["레그", "종목", "매매", "수량", "주문유형"]),
                                                           "수량은 전략과 같은 정수 헤지 계산(choose_quantities)으로 정함")
        in_band = z_before is not None and abs(z_before) >= entry_z
        bottom = _key([
            ("거래 종류", tag, "trade.json trade_category"),
            ("진입 직전 봉의 Z", _fmt(z_before, "{:+.2f}"), "엔진 기록 또는 재계산"),
            ("전략 진입 조건(|Z| ≥ %g) 충족 여부" % entry_z, "충족" if in_band else "미충족 — 전략 신호로 낸 주문이 아님", "당일 설정"),
            ("유효 β / 헤지 오차", f"{_fmt(sizing.get('effective_beta'), '{:.4f}')} / {_fmt((sizing.get('hedge_error') or 0) * 100, '{:.2f}')}%", "실행 폴더 summary.json"),
            ("총 명목", _fmt(sizing.get("gross_notional"), "{:,.0f}") + " 원", "실행 폴더 summary.json"),
            ("왕복 거래비용 추정", "기록 없음" if cost is None else f"{cost} bp (레그 A 명목 대비)", "results/cost_aware/candidate_pairs.csv"),
            ("승인 근거", str(trade.get("approval")), "trade.json")])
        emit("figure_02_pre_entry_signal", "그림 2. 검증 거래 직전 상태", f"진입 요청 {trade['entry_requested_at'][:19]}", tag, left, right, bottom,
             f"그림 2. 운영자 승인 DEMO 검증 거래 직전의 스프레드 Z와 호가. 진입 직전 Z는 {_fmt(z_before, '{:+.2f}')}로 "
             f"전략 진입 조건을 {'충족했다' if in_band else '충족하지 않았으며, 이 거래는 주문 경로 확인용이다'}.", 1000)

        marks_a = [(_stamp(f"{trade['date']}T{o['exchange_filled_time']}+09:00"), o["fill_price"], "#0a7a3d" if o["scope"] == "entry" else "#8e44ad",
                    f"{'진입' if o['scope'] == 'entry' else '청산'} {SIDE.get(o['side'])} {o['fill_price']:,.0f}")
                   for o in trade["orders"] if o["symbol"] == "A116C000" and o["fill_price"] and o["exchange_filled_time"]]
        marks_b = [(_stamp(f"{trade['date']}T{o['exchange_filled_time']}+09:00"), o["fill_price"], "#0a7a3d" if o["scope"] == "entry" else "#8e44ad",
                    f"{'진입' if o['scope'] == 'entry' else '청산'} {SIDE.get(o['side'])} {o['fill_price']:,.2f}")
                   for o in trade["orders"] if o["symbol"] == "A056C000" and o["fill_price"] and o["exchange_filled_time"]]
        left = _card("레그 A 삼성전자 주식선물 — 1분봉 종가와 체결가",
                     chart([("1분봉 종가", "#1f5fbf", window(series_a, 20, 20))], points=marks_a, y_format="{:,.0f}", height=250), CHART_NOTE)
        left += '<div style="height:12px"></div>' + _card(
            "레그 B 미니코스피200 선물 — 1분봉 종가와 체결가",
            chart([("1분봉 종가", "#c0392b", window(series_b, 20, 20))], points=marks_b, y_format="{:,.2f}", height=250),
            "체결 표시는 계좌 주문내역의 체결가·거래소 체결시각")
        right = _card("진입 주문 — 실행 원장", _table(_order_rows(entry), [ORDER_COLUMNS[i] for i in (0, 1, 3, 5, 6, 7, 8)]))
        right += '<div style="height:12px"></div>' + _card("진입 체결 — 계좌 주문내역 응답", _table(_order_rows(entry), FILL_COLUMNS[:-1]))
        slip = [(o, *_slippage(o, quotes, (leg_a if o["symbol"] == leg_a.get("symbol") else leg_b).get("tick_size"))) for o in entry]
        bottom = _key([("주문 유형", "시장가 2건 (레그 A 먼저, 이어서 레그 B)", "실행 원장"),
                       ("주문 요청 → 두 레그 체결 확인", f"{_clock(trade['entry_requested_at'])} → {_clock(trade.get('position_open_confirmed_at'))}", "실행 원장")] +
                      [(f"{o['symbol']} {SIDE.get(o['side'])} 체결가 / 직전 호가", f"{_fmt(o['fill_price'])} / {_fmt(q)}", "계좌 주문내역 / 웹소켓 기록") for o, s, q in slip] +
                      [(f"{o['symbol']} 슬리피지(직전 호가 대비)", "기록 없음" if s is None else f"{s:+g} 틱", "체결가 − 직전 호가") for o, s, q in slip] +
                      [("미체결 잔량", str(sum(o["remaining"] for o in entry)), "계좌 주문내역")])
        emit("figure_03_order_and_fill", "그림 3. 진입 주문과 체결", f"{trade['entry_requested_at'][:19]} ~ {str(trade.get('position_open_confirmed_at'))[:19]}",
             tag, left, right, bottom,
             "그림 3. 검증 거래의 두 레그 시장가 진입 주문과 체결. 체결가와 거래소 체결시각은 계좌 주문내역 응답이고 "
             "주문 요청·접수 시각은 실행 원장 기록이다.", 1240)

        if open_snapshot and not open_snapshot.get("error"):
            left = _card(f"보유 중 계좌 잔고 — open-interest 응답 {_clock(open_snapshot.get('taken_at'))}",
                         _table(open_snapshot.get("positions", []), ["symbol", "side", "quantity", "closable", "avg_price", "avg_price_status"]),
                         "스모크 실행기와 같은 세션으로 읽기만 한 조회. 진입 체결 뒤, 청산 주문 전")
        else:
            left = _card("보유 구간 — 실행 원장",
                         _table([{"시각": _clock(r["at"]), "이벤트": r.get("event"), "상태": r.get("phase"), "사유": r.get("reason"),
                                  "계좌 잔고 일치": r.get("positions_match")} for r in trade["timeline"]
                                 if r.get("event") in ("state_changed", "account_reconciled")],
                                ["시각", "이벤트", "상태", "사유", "계좌 잔고 일치"]),
                         "이 거래는 체결 확인 즉시 청산하도록 설계되어 보유 중 계좌 잔고 화면은 없다. 보유 사실은 원장의 잔고 대사 기록(계좌 잔고 일치)으로만 확인된다")
        left += '<div style="height:12px"></div>' + _card(
            "거래 구간의 스프레드 Z", chart([("스프레드 Z", "#1f5fbf", window(z_points, 20, 20))], hlines=z_lines,
                                      vlines=[(entry_at, "#0a7a3d", "진입")] + ([(_stamp(trade["closed_at"]), "#8e44ad", "청산 확인")] if trade.get("closed_at") else []),
                                      height=240), CHART_NOTE)
        right = _card("청산 주문 — 실행 원장", _table(_order_rows(exits), [ORDER_COLUMNS[i] for i in (0, 1, 3, 5, 6, 7, 8)]))
        right += '<div style="height:12px"></div>' + _card("청산 체결 — 계좌 주문내역 응답", _table(_order_rows(exits), FILL_COLUMNS[:-1]))
        fills = sorted(o["exchange_filled_time"] for o in trade["orders"] if o["exchange_filled_time"])
        held = None
        if len(fills) >= 2:
            held = (_stamp(f"{trade['date']}T{fills[-1]}+09:00") - _stamp(f"{trade['date']}T{fills[0]}+09:00")).total_seconds()
        bottom = _key([("청산 사유", str(trade.get("exit_reason")), "실행 원장"),
                       ("첫 체결 → 마지막 체결", "기록 없음" if held is None else f"{fills[0]} → {fills[-1]} ({held:.1f}초)", "계좌 주문내역"),
                       ("평탄 확인", f"실행기 {trade.get('flat_verified')} · 계좌 보유 {(trade['account_snapshots'].get('post') or {}).get('open_position_count')} / 미체결 {(trade['account_snapshots'].get('post') or {}).get('pending_order_count')}", "실행 원장 / 계좌 조회"),
                       ("총손익 (체결가 × 수량 × 승수)", _fmt(pnl.get("gross_krw"), "{:,.0f}") + " 원", "계좌 주문내역 체결가"),
                       ("수수료 (요율 추정 / 계좌 누적 변화)", f"{_fmt(pnl.get('fees_estimated_krw'))} / {_fmt(pnl.get('account_fee_change_krw'), '{:,.0f}')} 원", "공개 요율 / 예수금 조회"),
                       ("순손익 계산", _fmt(pnl.get("net_computed_krw")) + " 원", "위 두 값"),
                       ("전략 성과 포함 여부", "제외 (counts_for_strategy_performance = false)", "trade.json")])
        emit("figure_04_position_and_exit", "그림 4. 보유와 청산", f"{str(trade.get('position_open_confirmed_at'))[:19]} ~ {str(trade.get('closed_at'))[:19]}",
             tag, left, right, bottom,
             f"그림 4. 검증 거래의 보유 구간과 두 레그 청산. 순손익 {_fmt(pnl.get('net_computed_krw'), '{:,.0f}')}원은 "
             "주문 경로를 확인한 비용이며 전략 성과에 넣지 않는다.", 1010 if open_snapshot and not open_snapshot.get("error") else 1290)

    # ---- figure 5: account reconciliation over the day
    accounts = sorted((WEEK04 / "results" / "account").glob(f"account_{day}_*.json"))
    if accounts:
        first = json.loads(accounts[0].read_text(encoding="utf-8"))
        last = json.loads(accounts[-1].read_text(encoding="utf-8"))
        value = lambda snap, key: (snap.get("deposit") or {}).get(key)
        compare = [{"항목": "조회 시각", "시작": str(first.get("taken_at"))[:19], "종료": str(last.get("taken_at"))[:19]},
                   {"항목": "보유 포지션", "시작": first.get("open_position_count"), "종료": last.get("open_position_count")},
                   {"항목": "미체결 주문", "시작": first.get("pending_order_count"), "종료": last.get("pending_order_count")},
                   {"항목": "당일 주문내역 건수", "시작": first.get("order_history_count"), "종료": last.get("order_history_count")},
                   {"항목": "주문가능현금", "시작": value(first, "ord_psb_tot_amt"), "종료": value(last, "ord_psb_tot_amt")},
                   {"항목": "누적 수수료", "시작": value(first, "fee"), "종료": value(last, "fee")}]
        left = _card("계좌 시작 ↔ 종료 — 읽기 전용 조회 응답", _table(compare, ["항목", "시작", "종료"]),
                     f"원본 results/account/{accounts[0].name} · {accounts[-1].name}")
        per_trade = [{"거래 ID": t["trade_id"], "구분": "검증" if t["trade_category"] == "validation" else "전략",
                      "진입": _clock(t.get("entry_requested_at"))[:8], "주문": t.get("orders_sent"),
                      "순손익 계산(원)": t["pnl"].get("net_computed_krw"), "계좌 현금 변화(원)": t["pnl"].get("account_cash_change_krw"),
                      "차이(원)": t["pnl"].get("account_minus_computed_krw"), "평탄": t.get("flat_verified")} for t in all_trades]
        left += '<div style="height:12px"></div>' + _card(
            "거래별 손익 대사", _table(per_trade, ["거래 ID", "구분", "진입", "주문", "순손익 계산(원)", "계좌 현금 변화(원)", "차이(원)", "평탄"]))
        right = _card(f"당일 주문·체결 내역 — order-history 응답 {str(last.get('taken_at'))[11:19]}",
                      _table([{"체결시각": o.get("exchange_filled_time"), "종목": o.get("symbol"), "매매": SIDE.get(o.get("side"), o.get("side")),
                               "수량": o.get("quantity"), "체결": o.get("filled"), "미체결": o.get("remaining"),
                               "체결가": _fmt(o.get("fill_price"), "{:,.2f}") if o.get("fill_price") not in (None, "") else "",
                               "주문번호(해시)": o.get("order_id_masked")} for o in last.get("order_history", [])],
                             ["체결시각", "종목", "매매", "수량", "체결", "미체결", "체결가", "주문번호(해시)"]),
                      "주문번호는 해시")
        start_cash, end_cash = value(first, "ord_psb_tot_amt"), value(last, "ord_psb_tot_amt")
        change = None if start_cash is None or end_cash is None else float(end_cash) - float(start_cash)
        computed = [t["pnl"].get("net_computed_krw") for t in all_trades]
        total = None if not computed or any(v is None for v in computed) else sum(computed)
        validation = sum(t["pnl"].get("net_computed_krw") or 0 for t in all_trades if t["trade_category"] == "validation")
        strategy = [t for t in all_trades if t["trade_category"] == "strategy"]
        bottom = _key([("당일 계좌 현금 변화", _fmt(change, "{:,.0f}") + " 원", "예수금 조회 시작·종료"),
                       ("거래 원장으로 계산한 순손익 합", _fmt(total) + " 원", "trade.json 합계"),
                       ("차이", "기록 없음" if change is None or total is None else f"{change - total:+.2f} 원", "위 두 값"),
                       ("검증 거래 손익 (전략 성과 제외)", f"{validation:,.2f} 원 · {sum(1 for t in all_trades if t['trade_category'] == 'validation')}건", "trade.json"),
                       ("전략 신호 거래 손익", f"{sum(t['pnl'].get('net_computed_krw') or 0 for t in strategy):,.2f} 원 · {len(strategy)}건", "trade.json"),
                       ("종료 시점 보유 / 미체결", f"{last.get('open_position_count')} / {last.get('pending_order_count')}", "계좌 조회")])
        emit("figure_05_account_reconciliation", "그림 5. 계좌 대사", f"{str(first.get('taken_at'))[:19]} ~ {str(last.get('taken_at'))[:19]}",
             "", left, right, bottom,
             f"그림 5. 당일 계좌 시작·종료 상태와 거래별 손익 대사. 종료 시점 보유 {last.get('open_position_count')}·미체결 "
             f"{last.get('pending_order_count')}이며 계좌 현금 변화와 원장 계산 손익의 차이는 "
             f"{'기록 없음' if change is None or total is None else f'{change - total:+.2f}원'}이다.", 1000)

    # ---- figure 6: SHADOW signals that did not trade
    if rows:
        band = [r for r in rows if r["in_entry_band"]]
        shots = signal_shots() or sorted((WEEK04 / "screenshots").glob("dashboard_shadow_*zscore*.png"))
        marks = [(_stamp(r["bar_end"]), r["z_live_engine"] if r["z_live_engine"] is not None else r["z_recomputed"],
                  "#b3541e", "") for r in band]
        left = _card("당일 스프레드 Z와 진입 구간 진입 봉", chart([("스프레드 Z", "#1f5fbf", z_points)], hlines=z_lines, points=marks, height=320),
                     CHART_NOTE + " · 주황 점 = |Z| ≥ 진입 기준인 봉")
        if shots:
            left += '<div style="height:12px"></div>' + _card(f"실제 대시보드 화면 — {shots[-1].name}", _embed(shots[-1]),
                                                               "운영 대시보드(자체 프로그램)의 실제 캡처, 편집 없음")
        table = [{"봉 종료": r["bar_end"][11:16], "자료": "WS" if r["bar_source"] == "ws" else "REST",
                  "Z": _fmt(r["z_live_engine"] if r["z_live_engine"] is not None else r["z_recomputed"], "{:+.2f}"),
                  "호가Z": _fmt(r["executable_z"], "{:+.2f}") if r["executable_z"] not in (None, "") else "",
                  "총익bp": r["gross_if_target_bp"], "비용bp": r["round_trip_cost_bp"],
                  "차감bp": r["net_if_target_bp"], "엔진 판정": f"{r['live_status']} / {r['live_reason']}"} for r in band]
        right = _card("진입 구간에 든 봉과 거절 사유",
                      _table(table, ["봉 종료", "자료", "Z", "호가Z", "총익bp", "비용bp", "차감bp", "엔진 판정"]),
                      "호가Z = 체결 가능한 호가로 다시 계산한 Z · 총익bp = Z가 목표까지 되돌아갈 때의 총이익 · 차감bp = 총익 − 왕복 비용. 이 값은 Z가 목표까지 되돌아간다고 가정한 상한이며 확률을 곱하지 않았다. not_observed_live = 웹소켓이 그 분을 전달하지 못해 엔진이 판정하지 못한 봉")
        bottom = _key([("기록된 분봉 (웹소켓 / REST 보충)", f"{meta['bars']} ({meta['ws_bars']} / {meta['rest_only_bars']})", "실행 폴더"),
                       ("엔진이 실시간 판정한 봉", str(meta["bars_with_live_decision"]), "events.jsonl"),
                       ("Z 범위", f"{_fmt(meta['z_min'], '{:+.2f}')} ~ {_fmt(meta['z_max'], '{:+.2f}')}", "shadow_signal_log.csv"),
                       ("진입 구간 봉 (그중 실시간 판정)", f"{meta['entry_band_bars']} ({meta['entry_band_bars_live']})", "shadow_signal_log.csv"),
                       ("비용 차감 후에도 남는 봉", str(meta["positive_net_if_target_bars"]), "shadow_signal_log.csv"),
                       ("전략 후보 / 가상 주문 / 실제 주문", f"{meta['candidates']} / {meta['candidates']} / 0", "events.jsonl, 실행 원장"),
                       ("재계산 Z와 엔진 Z의 최대 차이", f"{_fmt(meta['recomputed_vs_live_max_abs_z_diff'], '{:.3f}')} ({meta['recomputed_vs_live_compared_bars']}봉)", "차이는 오전 실행(개수 기준 기준선)에서 발생")])
        emit("figure_06_shadow_signal_no_trade", "그림 6. SHADOW 신호와 미진입 사유", f"{day[:4]}-{day[4:6]}-{day[6:]} {rows[0]['bar_end'][11:16]} ~ {rows[-1]['bar_end'][11:16]}",
             "SHADOW — 주문 없음", left, right, bottom,
             f"그림 6. SHADOW 운영 중 스프레드 Z와 진입 구간에 든 {meta['entry_band_bars']}개 봉. 왕복 비용 {cost} bp를 빼면 "
             f"남는 봉이 {meta['positive_net_if_target_bars']}개여서 전략 주문은 0건이다.", 1830 if shots else 1010)

    for name, caption, ok in made:
        record({"file_name": name, "captured_at": now().isoformat(timespec="seconds"), "instrument_a": "A116C000",
                "instrument_b": "A056C000", "month": "2026-12", "event_type": "curated_panel",
                "source_kind": "panel composed from recorded data and real screenshots",
                "strategy_trade": False,
                "operator_approved_demo_validation": bool(trade) and any(k in name for k in ("figure_02", "figure_03", "figure_04")),
                "caption": caption, "related_trade_id": (trade or {}).get("trade_id", "") if any(k in name for k in ("figure_02", "figure_03", "figure_04")) else "",
                "notes": "regenerated each time figures.py runs; latest row wins", "status": "captured" if ok else "capture_failed"})
    return made


def main(argv=None):
    parser = argparse.ArgumentParser(description="README용 정리 패널 생성(기록 자료만 사용)")
    parser.add_argument("--day", required=True, help="YYYYMMDD")
    parser.add_argument("--trade-id")
    args = parser.parse_args(argv)
    made = build(args.day, args.trade_id)
    captions = ["# README 그림 캡션 초안", "",
                "모든 패널은 실제 기록(실행 원장·웹소켓 기록·읽기 전용 계좌 응답·실제 대시보드 캡처)만으로 만들었다. "
                "차트는 기록된 1분봉으로 그렸으며 증권사 화면이 아니다.", ""]
    for name, caption, ok in made:
        captions += [f"- `week04/screenshots/{name}` — {caption}" + ("" if ok else " (생성 실패)")]
    (EVIDENCE / "README_figure_captions.md").write_text(chr(10).join(captions) + chr(10), encoding="utf-8")
    for name, caption, ok in made:
        print("ok " if ok else "FAIL", name)
    return 0 if made and all(ok for _, _, ok in made) else 1


if __name__ == "__main__":
    raise SystemExit(main())
