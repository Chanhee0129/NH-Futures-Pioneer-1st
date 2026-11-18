"""Trading Terminal: events.jsonl → LLM 판단 → Risk → NH 주문 → 체결 → 청산 → 대사 추적 화면.

  serve   : 127.0.0.1에서 5초마다 갱신되는 읽기 전용 화면(주문·NH 접속 없음)
  capture : 정적 HTML을 만들고 Edge headless로 1920×1080 PNG 저장
"""
from __future__ import annotations

import argparse
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess

from .nh import WEEK04

RUNTIME = WEEK04 / "orderflow" / "runtime"
EDGE = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")


def load(run_dir: Path):
    rows = []
    path = run_dir / "events.jsonl"
    if path.exists():
        with path.open("r", encoding="utf-8") as fh:  # 읽기 전용, 파일 교체 없음
            for line in fh:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    pass
    return rows


def _fmt(v):
    if isinstance(v, float):
        return f"{v:,.2f}"
    if isinstance(v, int):
        return f"{v:,}"
    return escape(str(v))


def _imb_svg(bars):
    bars = [b for b in bars if b.get("mean_imbalance") is not None][-40:]
    if not bars:
        return "<div class=muted>완료된 1분 구간 없음</div>"
    w, h, n = 860, 170, len(bars)
    bw = w / max(n, 1)
    y0 = h / 2
    parts = [f'<line x1="0" x2="{w}" y1="{y0}" y2="{y0}" class="axis"/>']
    for t in (0.3, -0.3):
        y = y0 - t * (h / 2)
        parts.append(f'<line x1="0" x2="{w}" y1="{y}" y2="{y}" class="thr"/>')
    for i, b in enumerate(bars):
        v = max(-1, min(1, b["mean_imbalance"]))
        hh = abs(v) * (h / 2)
        y = y0 - hh if v > 0 else y0
        cls = "pos" if v > 0 else "neg"
        op = "1" if b.get("complete") else "0.35"
        parts.append(f'<rect x="{i * bw + 1:.1f}" y="{y:.1f}" width="{bw - 2:.1f}" height="{hh:.1f}" class="{cls}" opacity="{op}">'
                     f'<title>{escape(b["start"][11:16])} {v:+.3f} n={b["snapshots"]}</title></rect>')
    labels = "".join(f'<text x="{i * bw + bw / 2:.1f}" y="{h + 14}" class="lbl">{escape(b["start"][11:16])}</text>'
                     for i, b in enumerate(bars) if i % 5 == 0)
    return f'<svg viewBox="0 0 {w} {h + 18}" width="100%" height="190">{"".join(parts)}{labels}</svg>'


def render(run_dir: Path, refresh: bool = False) -> str:
    ev = load(run_dir)
    start = next((e for e in ev if e["type"] == "run_start"), {})
    cfg = start.get("config", {})
    bars = [e for e in ev if e["type"] == "bar"]
    final = next((e for e in reversed(ev) if e["type"] == "final_reconcile"), None)
    blocks = [e for e in ev if e["type"] == "hard_block"]
    trades = {}
    for e in ev:
        tid = e.get("trade_id")
        if tid:
            trades.setdefault(tid, []).append(e)
    # 거래별 파이프라인 행
    trade_rows = []
    for tid, es in trades.items():
        def first(kind, **match):
            return next((x for x in es if x["type"] == kind and all(x.get(k) == v for k, v in match.items())), None)
        llm = first("llm_decision", stage="entry")
        risk = first("risk_check")
        sends = [x for x in es if x["type"] == "order_ack"]
        fills = [x for x in es if x["type"] == "fill"]
        closed = first("position_closed")
        recs = [x for x in es if x["type"] == "reconcile"]
        trade_rows.append(
            "<tr>"
            f"<td>{escape(tid)}</td>"
            f"<td><b>{escape(str(llm and llm.get('decision')))}</b><div class=small>{escape(str(llm and llm.get('reason'))[:140])}</div></td>"
            f"<td>{'PASS' if risk and risk.get('passed') else escape(', '.join(risk.get('reasons', [])) if risk else '-')}</td>"
            f"<td>{'<br>'.join(escape(x['purpose'] + ' #' + str(x['order_id'])) for x in sends) or '-'}</td>"
            f"<td>{'<br>'.join(escape(x['side'] + ' @ ' + str(x['price'])) for x in fills) or '-'}</td>"
            f"<td>{escape(closed['reason']) + ' / ' + _fmt(closed['pnl_ticks']) + '틱 / ' + _fmt(closed['net_krw_est']) + '원' if closed else ('보유 중' if fills else '-')}</td>"
            f"<td>{' '.join('OK' if x.get('ok') else 'MISMATCH' for x in recs) or '-'}</td>"
            "</tr>")
    log_rows = "".join(
        f"<tr><td>{escape(e['ts'][11:19])}</td><td>{escape(e['type'])}</td><td class=small>"
        f"{escape(json.dumps({k: v for k, v in e.items() if k not in ('seq', 'ts', 'type', 'config', 'checks', 'usage', 'bars', 'deposit', 'price')}, ensure_ascii=False, default=str)[:220])}</td></tr>"
        for e in [x for x in ev if x["type"] != "bar"][-22:][::-1])
    llm_calls = [e for e in ev if e["type"] == "llm_decision"]
    sent = [e for e in ev if e["type"] == "order_ack"]
    filled = [e for e in ev if e["type"] == "fill"]
    closed_all = [e for e in ev if e["type"] == "position_closed"]
    pnl = sum(e.get("net_krw_est", 0) for e in closed_all)
    status = ("BLOCKED" if blocks else "FLAT 확인" if final and final.get("flat") else "RUNNING")
    mode = start.get("mode", "-")
    meta = '<meta http-equiv="refresh" content="5">' if refresh else ""
    return f"""<!doctype html><html lang=ko><head><meta charset=utf-8>{meta}<title>Order Flow Terminal</title>
<style>
:root{{--bg:#0d1117;--panel:#161b22;--line:#30363d;--fg:#e6edf3;--muted:#8b949e;--pos:#3fb950;--neg:#f85149;--acc:#58a6ff;--warn:#d29922}}
body{{margin:0;background:var(--bg);color:var(--fg);font:14px/1.45 'Segoe UI','Malgun Gothic',sans-serif}}
header{{display:flex;gap:24px;align-items:baseline;padding:14px 22px;border-bottom:1px solid var(--line)}}
h1{{font-size:20px;margin:0}} .muted{{color:var(--muted)}} .small{{font-size:12px;color:var(--muted)}}
.badge{{padding:2px 10px;border-radius:12px;border:1px solid var(--line);font-weight:600}}
.grid{{display:grid;grid-template-columns:repeat(6,1fr);gap:12px;padding:14px 22px}}
.kpi{{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:10px 14px}}
.kpi b{{display:block;font-size:22px}}
section{{background:var(--panel);border:1px solid var(--line);border-radius:8px;margin:0 22px 12px;padding:10px 14px}}
h2{{font-size:15px;margin:0 0 8px}} table{{width:100%;border-collapse:collapse}} td,th{{border-bottom:1px solid var(--line);padding:5px 6px;text-align:left;vertical-align:top}}
th{{color:var(--muted);font-weight:500}} .two{{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin:0 22px 12px}} .two section{{margin:0}}
svg .axis{{stroke:var(--muted)}} svg .thr{{stroke:var(--warn);stroke-dasharray:4 4}} svg .pos{{fill:var(--pos)}} svg .neg{{fill:var(--neg)}} svg .lbl{{fill:var(--muted);font-size:10px;text-anchor:middle}}
</style></head><body>
<header><h1>Persistent Order Flow Pressure · Trading Terminal</h1>
<span class=badge>{escape(mode)}</span><span class=badge>{escape(cfg.get('symbol', '-'))} {escape(cfg.get('name', ''))}</span>
<span class=badge style="color:var(--warn)">{escape(cfg.get('validation_status', ''))}</span>
<span class=badge>{escape(status)}</span><span class=muted>{escape(run_dir.name)}</span></header>
<div class=grid>
<div class=kpi><span class=muted>완료 1분 구간</span><b>{sum(1 for b in bars if b.get('complete'))}</b></div>
<div class=kpi><span class=muted>Claude 판단</span><b>{len(llm_calls)}</b></div>
<div class=kpi><span class=muted>NH 주문 접수</span><b>{len(sent)}</b></div>
<div class=kpi><span class=muted>체결 확인</span><b>{len(filled)}</b></div>
<div class=kpi><span class=muted>청산 거래 / 추정 순손익</span><b>{len(closed_all)} / {pnl:,.0f}원</b></div>
<div class=kpi><span class=muted>최종 대사</span><b>{escape('포지션 0·미체결 0' if final and final.get('flat') else ('불일치' if final else '진행 중'))}</b></div>
</div>
<section><h2>5단계 호가 불균형 (1분 평균, 점선 ±0.3 시험 임계값)</h2>{_imb_svg([b for b in bars])}</section>
<section><h2>거래 추적: LLM 판단 → Risk → NH 주문 → 체결 → 청산 → 계좌 대사</h2>
<table><tr><th>거래</th><th>Claude 판단</th><th>Risk</th><th>NH 주문번호</th><th>체결</th><th>청산</th><th>대사</th></tr>
{''.join(trade_rows) or '<tr><td colspan=7 class=muted>아직 후보 없음</td></tr>'}</table></section>
<section><h2>최근 이벤트 {('· 차단: ' + escape(', '.join(b['reason'] for b in blocks))) if blocks else ''}</h2>
<table><tr><th>시각</th><th>유형</th><th>내용</th></tr>{log_rows}</table></section>
<div class=small style="padding:0 22px 12px">임계값·보유시간은 검증되지 않은 시험 설정이며 수익성 근거가 아니다. 손익은 체결가·공개 요율 기준 추정이며 계좌 정산과 별개다.</div>
</body></html>"""


def latest_run():
    runs = sorted([p for p in RUNTIME.glob("*_2*") if p.is_dir()], key=lambda p: p.stat().st_mtime)
    if not runs:
        raise SystemExit("runtime 폴더에 실행 기록이 없습니다.")
    return runs[-1]


def capture(run_dir: Path, out: Path):
    html = run_dir / "terminal.html"
    html.write_text(render(run_dir), encoding="utf-8")
    out = out.resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    subprocess.run([str(EDGE), "--headless=new", "--disable-gpu", "--hide-scrollbars",
                    "--window-size=1920,1080", f"--screenshot={out}", html.resolve().as_uri()],
                   check=True, timeout=60, capture_output=True)
    return out


def serve(run_dir_arg, port):
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            run_dir = Path(run_dir_arg) if run_dir_arg else latest_run()
            body = render(run_dir, refresh=True).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    print(f"http://127.0.0.1:{port}/")
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()


def main(argv=None):
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--run")
    s.add_argument("--port", type=int, default=8790)
    c = sub.add_parser("capture")
    c.add_argument("--run")
    c.add_argument("--out")
    a = p.parse_args(argv)
    if a.cmd == "serve":
        serve(a.run, a.port)
    else:
        run_dir = Path(a.run) if a.run else latest_run()
        out = Path(a.out) if a.out else run_dir / "terminal_1920x1080.png"
        print(capture(run_dir, out))


if __name__ == "__main__":
    main()
