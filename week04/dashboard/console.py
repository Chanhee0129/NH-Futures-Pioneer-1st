"""터미널용 한국어 상태판. 파일만 읽으며 매매 프로세스에 영향을 주지 않는다.

    python -X utf8 -m week04.dashboard.console [--run-dir DIR] [--once] [--interval 2]
"""
from __future__ import annotations

import argparse
import sys
import time

from .state import StateCache, build_state, latest_run_dir

_BOUNDARY = {"session_open": "장 시작", "entry_cutoff": "신규 진입 마감", "flatten_time": "당일 청산",
             "session_close": "정규장 종료"}
_NEXT = {"next_bar_evaluation": "다음 분봉 평가", "candidate_expiry": "후보 만료", "holding_limit": "최대 보유시간",
         "entry_cutoff": "신규 진입 마감", "flatten_time": "당일 청산"}


def _n(value, digits=0):
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "예" if value else "아니오"
    if isinstance(value, (int, float)):
        return f"{value:,.{digits}f}"
    return str(value)


def _ago(seconds):
    if seconds is None:
        return "시각 미확인"
    if -2 < seconds < 0.05:
        return "방금"
    if seconds < 0:
        return f"{-seconds:.0f}초 후"
    if seconds < 120:
        return f"{seconds:.1f}초 전"
    if seconds < 7200:
        return f"{seconds / 60:.0f}분 전"
    return f"{seconds / 3600:.1f}시간 전"


def _clock(value):
    return value[11:19] if isinstance(value, str) and len(value) >= 19 else "-"


def render_text(state) -> str:
    """build_state() 결과를 고정 폭 글꼴용 텍스트로 바꾼다."""
    get = lambda key: state.get(key) or {}
    run, mode, session = get("run"), get("mode"), get("session")
    lines = [f"═══ NH 국내선물 페어 운영 상태판 ═══  {str(state.get('generated_at', ''))[:19].replace('T', ' ')} KST",
             f"[{mode.get('label') or '모드 미확인'}] {mode.get('note') or '실행 모드를 확인하지 못했습니다'}",
             f"실행    : {run.get('name') or '-'} · {run.get('label') or '-'}"
             f" (마지막 기록 {_ago(run.get('last_write_age_seconds'))})"]
    freshness = get("data_as_of")
    if run.get("status") == "missing":
        lines.append("!! 경고: 실행 폴더를 찾지 못했습니다.")
    elif run.get("status") == "finished":
        lines.append("!! 종료된 실행입니다. 아래 값은 마지막 기록이며 실시간이 아닙니다."
                     + (f" 종료 사유: {run['error']}" if run.get("error") else ""))
    elif freshness.get("stale"):
        lines.append(f"!! 경고: 기록이 {_ago(run.get('last_write_age_seconds'))} 이후 갱신되지 않았습니다."
                     " 프로세스 상태를 확인하세요.")
    boundary = session.get("next_boundary")
    lines.append(f"세션    : {session.get('label', '-')}" + (
        f" (다음: {_BOUNDARY.get(boundary['name'], boundary['name'])} {_clock(boundary['at'])})" if boundary else ""))
    if state.get("mode") is None:
        lines.append(f"전략    : {get('strategy').get('label', '미선정')}")
        return "\n".join(lines)

    ws, rest = get("connection").get("websocket") or {}, get("connection").get("rest_api") or {}
    lines.append(f"연결    : 웹소켓 {ws.get('label', '-')}"
                 + (f" ({_ago(ws.get('last_message_age_seconds'))})" if ws.get("last_message_at") else "")
                 + f" | 계좌 API {rest.get('label', '-')}")
    strategy = get("strategy")
    lines.append("전략    : " + (f"{strategy.get('label')} (id {strategy.get('strategy_id') or '-'},"
                                 f" live_mode {strategy.get('live_mode') or '-'},"
                                 f" factor_gate {strategy.get('factor_gate') if strategy.get('factor_gate') is not None else '-'})"
                                 if strategy.get("selected") else "미선정"))
    instruments = get("instruments")
    names = [f"{item.get('symbol')} {item.get('name')}" for item in (instruments.get("stock"), instruments.get("index"))
             if item]
    lines.append(f"종목    : {' / '.join(names) or '-'} (월물 {instruments.get('contract_month') or '-'})")
    quotes = get("quotes")
    for label, leg in (("시세    ", quotes.get("stock")), ("        ", quotes.get("index"))):
        if leg:
            lines.append(f"{label}: {leg.get('symbol')} 현재가 {_n(leg.get('last'), 2)} · 매수 {_n(leg.get('bid'), 2)}"
                         f" / 매도 {_n(leg.get('ask'), 2)} (호가 {_ago(leg.get('quote_age_seconds'))})")
    if not quotes:
        lines.append("시세    : 관측 기록 없음")
    spread = get("spread")
    if spread:
        lines.append(f"스프레드: Z {_n(spread.get('z_score'), 2)} (진입 ±{_n(spread.get('entry_z'), 1)}"
                     f" / 손절 ±{_n(spread.get('stop_z'), 1)}) · 스프레드 {_n(spread.get('spread'), 5)}"
                     f" · β {_n(spread.get('beta'), 3)} · R² {_n(spread.get('r_squared'), 2)}"
                     f" ({_ago(spread.get('age_seconds'))})")
    else:
        lines.append("스프레드: 아직 계산된 값 없음")
    engine = get("engine")
    lines.append(f"엔진    : {engine.get('status', '-')} / {engine.get('reason', '-')}"
                 + (f" [탈락 게이트 {engine['gate']}]" if engine.get("gate") else ""))
    signals = get("signals")
    candidate = signals.get("last_candidate")
    lines.append("신호    : " + (f"최근 후보 {_clock(candidate.get('created_at'))} {candidate.get('direction')}"
                                 f" Z {_n(candidate.get('z_score'), 2)} ({candidate.get('candidate_id')})"
                                 if candidate else "최근 후보 없음"))
    for row in (signals.get("recent_rejections") or [])[-3:]:
        lines.append(f"  탈락  : {_clock(row.get('at'))} {row.get('status')} / {row.get('reason')}"
                     + (f" [게이트 {row['gate']}]" if row.get("gate") else "")
                     + (f" Z {_n(row['z_score'], 2)}" if row.get("z_score") is not None else ""))
    decision = get("llm").get("last_decision")
    lines.append("LLM     : " + (f"{decision.get('decision')} · {decision.get('model_version')}"
                                 f"{' (가상 응답)' if decision.get('synthetic') else ''} · {_clock(decision.get('received_at'))}"
                                 f" · {str(decision.get('reason') or '')[:70]}" if decision else "검토 결과 없음"))
    executor, controls = get("executor"), get("controls")
    halted = controls.get("entries_halted")
    lines.append(f"실행기  : {executor.get('phase', '기록 없음')} ({executor.get('reason', '-')})"
                 f" · 신규 진입 {'중지됨' if halted else '허용' if halted is False else '상태 미확인'}"
                 f" · 복구 필요 {_n(executor.get('recovery_required'))}"
                 f" · 주문 {_n(executor.get('orders_sent'))} / 체결 {_n(executor.get('fills_observed'))}")
    positions = get("positions")
    if positions:
        held = " / ".join(f"{leg['symbol']} {leg['net_quantity']:+d}" for leg in positions.get("legs") or [])
        check = positions.get("last_account_reconciled") or {}
        lines.append(f"보유    : {held or '없음'} (실행기 원장 기준 · 마지막 계좌 대조 {_clock(check.get('at'))}"
                     f" {'일치' if check.get('positions_match') else '불일치' if check.get('positions_match') is False else '기록 없음'})")
    else:
        lines.append("보유    : 실행기 원장 기록 없음")
    pnl = get("pnl")
    tag = " [가상 체결]" if pnl.get("simulated") else ""
    lines.append(f"손익    : 미실현 {_n(pnl.get('unrealized_net_krw'))} · 실현 {_n(pnl.get('realized_net_krw'))}"
                 f" (수수료 {_n(pnl.get('fees_krw'))} 추정, 청산 {_n(pnl.get('closed_trades'))}건)"
                 f" · 일 누적 {_n(pnl.get('daily_net_krw'))}원{tag}")
    risk = get("risk")
    legs = ", ".join(f"{leg['symbol']} {_n(leg.get('held'))}/{_n(leg.get('max_contracts'))}" for leg in risk.get("legs") or [])
    lines.append(f"한도    : 총명목 {_n(risk.get('gross_notional_in_use'))} / {_n(risk.get('max_gross_notional'))}"
                 f" (잔여 {_n(risk.get('gross_notional_remaining'))}) · 계약 {legs or '-'}"
                 f" · 포지션 손실한도 {_n(risk.get('max_position_loss_krw')) if risk.get('max_position_loss_krw') else '미확인'}")
    upcoming = get("next_check")
    lines.append("다음    : " + (f"{_NEXT.get(upcoming.get('kind'), upcoming.get('kind'))} {_clock(upcoming.get('at'))}"
                                 f" ({_n(upcoming.get('in_seconds'))}초 후)" if upcoming.get("at") else "예정 없음"))
    error = state.get("last_error")
    lines.append("오류    : " + (f"{_clock(error.get('at'))} {error.get('status')} / {error.get('reason')}"
                                 if error else "없음"))
    counts = get("counts")
    lines.append(f"카운트  : 분봉 {_n(counts.get('bars'))} · 후보 {_n(counts.get('candidates'))}"
                 f" · LLM 요청 {_n(counts.get('llm_reviews_requested'))} / 판단 {_n(counts.get('llm_decisions'))}"
                 f" · 주문 {_n(counts.get('orders_sent'))} · 체결 {_n(counts.get('fills_observed'))}"
                 + ("" if counts.get("index_complete") else " (색인 진행 중)"))
    for command in (controls.get("commands") or [])[-3:]:
        lines.append(f"  명령  : {_clock(command.get('requested_at'))} {command.get('command')} → "
                     + (f"{command.get('result')}" + (f" ({command['reason']})" if command.get("reason") else "")
                        if command.get("status") == "answered" else f"응답 대기 ({_ago(command.get('age_seconds'))})"))
    if not controls.get("channel_available"):
        lines.append(f"  명령  : 사용 불가 - {controls.get('channel_note')}")
    files = freshness.get("files") or {}
    ages = " · ".join(f"{label} {_ago(files[name]['age_seconds'])}" for label, name in (
        ("events", "events.jsonl"), ("observations", "observations.jsonl"), ("ws", "ws_messages.jsonl"),
        ("원장", "ledger")) if files.get(name, {}).get("exists"))
    lines.append(f"자료기준: 마지막 이벤트 {_clock(freshness.get('latest_event_at'))} | {ages or '파일 없음'}")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="운영 상태판 (읽기 전용)")
    parser.add_argument("--run-dir", help="실행 폴더. 생략하면 가장 최근에 기록된 실행 폴더를 따라간다")
    parser.add_argument("--once", action="store_true", help="한 번만 출력")
    parser.add_argument("--interval", type=float, default=2.0, help="갱신 간격(초)")
    args = parser.parse_args(argv)
    interval = min(max(args.interval, 0.5), 60.0)
    caches = {}
    try:
        while True:
            directory = args.run_dir or latest_run_dir()
            cache = caches.setdefault(str(directory), StateCache())
            try:
                text = render_text(build_state(directory, cache=cache))
            except Exception as exc:  # 표시 오류로 상태판이 끝나지 않게 한다.
                text = f"!! 상태를 읽는 중 오류: {type(exc).__name__}"
            if args.once:
                print(text)
                return 0
            sys.stdout.write("\x1b[H\x1b[2J" + text + "\n\n(Ctrl+C로 종료 · 읽기 전용)\n")
            sys.stdout.flush()
            time.sleep(interval)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
