"""NH DEMO 운영 사전점검: 기존 `week06/run.py --trade --probe`를 실행하고 오프라인 점검을 더해 저장한다.

python -X utf8 -m week06.explorer.precheck
→ week06/results/explorer/YYYYMMDD/precheck.json, precheck.md

주문을 내지 않는다(--probe는 orders_enabled=False). 키 값은 읽어도 출력하지 않는다.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta
import json
from pathlib import Path
import subprocess
import sys

from .collector import EngineProbe
from .event_schema import KST, UTC, parse_time

WEEK06 = Path(__file__).resolve().parents[1]
REPO = WEEK06.parent
DEMO_HOST = "https://apidemo.futures.co.kr"
HOLIDAY_SOURCES = ["https://www.cmegroup.com/trading-hours.html",
                   "https://crosstrade.io/blog/cme-trading-hours-2026",
                   "https://edgeclear.com/exchange-holiday-hours/"]


def env_check():
    path = WEEK06 / ".env"
    if not path.exists():
        return {"ok": False, "detail": "week06/.env 없음"}
    values = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip('"').strip("'")
    env = values.get("NH_ENV", "DEMO").upper()
    urls = {k: v for k, v in values.items() if k.startswith("NH_") and (k.endswith("URL") or k.endswith("HOST")) and v}
    bad_urls = [k for k, v in urls.items() if v.rstrip("/") not in (DEMO_HOST, "wss://apidemo.futures.co.kr/trade/ws-stream")]
    has_keys = all(values.get(k) for k in ("NH_DEMO_OVERSEAS_APP_KEY", "NH_DEMO_OVERSEAS_APP_SECRET"))
    return {"ok": env == "DEMO" and not bad_urls and has_keys, "nh_env": env, "non_demo_url_keys": bad_urls,
            "demo_keys_present": has_keys, "host": DEMO_HOST}


def model_check():
    try:
        from week06.trading.model import FrozenModel
        model = FrozenModel(WEEK06)
        return {"ok": True, "run_id": model.run_id, "model_sha256": model.model_hash,
                "last_trade_date": model.last_trade_date}
    except Exception as exc:
        return {"ok": False, "detail": f"{type(exc).__name__}: {exc}"}


def state_check(engine_running):
    path = WEEK06 / "results/trading/MGCZ26/state.json"
    if engine_running:
        return {"ok": False, "detail": "엔진 실행 중: state.json을 열지 않음"}
    if not path.exists():
        return {"ok": True, "detail": "state.json 없음(새 상태로 시작)"}
    state = json.loads(path.read_text(encoding="utf-8"))
    flat = state.get("position") == 0 and state.get("pending") is None
    ok = flat and not state.get("halted") and not state.get("write_forbidden")
    return {"ok": ok, "position": state.get("position"), "pending": bool(state.get("pending")),
            "halted": state.get("halted"), "halt_reason": state.get("halt_reason"),
            "write_forbidden": state.get("write_forbidden"), "phase": state.get("phase")}


def atr_check():
    import pandas as pd
    from week06.trading.risk import build_risk_plan
    path = WEEK06 / "results/trading/MGCZ26/cache/MGCZ26.csv"
    if not path.exists():
        return {"ok": False, "detail": "cache/MGCZ26.csv 없음"}
    bars = pd.read_csv(path, encoding="utf-8-sig")
    bars["start_utc"] = pd.to_datetime(bars["start_utc"], utc=True)
    latest = bars["start_utc"].iloc[-1]
    decision = latest + pd.Timedelta(minutes=5)
    plan = build_risk_plan(bars, decision)
    return {"ok": plan is not None, "bars": len(bars), "latest_bar_start_utc": str(latest),
            "test_decision_kst": decision.tz_convert("Asia/Seoul").isoformat(), "plan": plan,
            "note": "최근 완성봉 기준으로 risk_plan이 계산되는지만 확인(주문 판단 아님)"}


def run_probe(timeout=150):
    started = datetime.now(UTC)
    proc = subprocess.run([sys.executable, "-X", "utf8", "week06/run.py", "--trade", "--probe"], cwd=REPO,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    events = []
    for line in proc.stdout.splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            continue
    return {"exit_code": proc.returncode, "started_utc": started.isoformat(), "events": events,
            "stderr_tail": proc.stderr[-600:] if proc.returncode else ""}


def stream_check(seconds=45):
    """probe의 12초 대기가 짧을 때 쓰는 보조 점검: 주문 경로를 끈 브로커로 실시간 체결·호가만 확인한다."""
    import time
    from week06.trading.nh import DemoBroker
    broker = DemoBroker(WEEK06, enable_orders=False, emit=lambda *a, **k: None)
    broker.authenticate()
    broker.start_stream()
    started, deadline = time.monotonic(), time.monotonic() + seconds
    try:
        while time.monotonic() < deadline:
            q = broker.get_quote()
            if q and q.get("book_received_at") and q.get("observed_at"):
                now = datetime.now(UTC)
                book = (now - parse_time(q["book_received_at"])).total_seconds()
                trade = (now - parse_time(q["observed_at"])).total_seconds()
                if book <= 15 and trade <= 15:
                    return {"ok": True, "first_fresh_after_s": round(time.monotonic() - started, 1),
                            "book_age_s": round(book, 2), "trade_age_s": round(trade, 2),
                            "bid": q.get("bid"), "ask": q.get("ask"), "last": q.get("last")}
            time.sleep(0.5)
        return {"ok": False, "detail": f"{seconds}초 안에 신선한 체결·호가 없음"}
    finally:
        broker.stop_stream()


def summarize(probe):
    by = {}
    for e in probe["events"]:
        by.setdefault(e.get("status"), []).append(e)
    complete = (by.get("PROBE_COMPLETE") or [{}])[-1]
    account = (by.get("ACCOUNT_READ_ONLY") or [{}])[-1]
    stream = (by.get("MARKET_STREAM_READY") or [{}])[-1]
    bars = (by.get("FIVE_MINUTE_BARS_READY") or [{}])[-1]
    model = (by.get("MODEL_READY") or [{}])[-1]
    api = [e for e in by.get("NH_API", [])]
    quote = stream.get("quote") or {}
    now = datetime.now(UTC)
    book = parse_time(quote.get("book_received_at"))
    return {
        "auth_rest_ok": any(e.get("endpoint") == "token" and e.get("api_status") == 200 for e in api) or bool(bars),
        "nh_api_non_200": [{k: e.get(k) for k in ("endpoint", "api_status", "code")} for e in api if e.get("api_status") != 200],
        "bars": bars.get("bars"), "latest_bar_start": bars.get("latest_bar_start"),
        "model_ready": complete.get("model_ready"), "stream_ready": complete.get("stream_ready"),
        "orders_enabled": complete.get("orders_enabled"),
        "probe_signal": {k: (model.get("signal") or {}).get(k) for k in ("decision_at", "side", "probability_up")} if model else None,
        "account_position": account.get("position"), "account_pending_orders": account.get("pending_orders"),
        "quote": {k: quote.get(k) for k in ("last", "bid", "ask", "observed_at", "received_at", "book_received_at")},
        "quote_age_at_probe_s": round((parse_time(complete.get("time_kst")) - book).total_seconds(), 2)
        if book and complete.get("time_kst") else None,
        "data_not_ready": [e.get("detail") for e in by.get("DATA_NOT_READY", [])],
        "startup_failed": [e.get("detail") for e in by.get("STARTUP_FAILED", [])],
    }


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--skip-probe", action="store_true", help="오프라인 점검만(테스트용)")
    args = cli.parse_args(argv)
    now = datetime.now(UTC)
    local = now.astimezone(KST)
    probe_engines = EngineProbe()
    probe_engines.refresh(force=True)
    engines = [p for p in probe_engines.processes if p["mode"] != "PROBE"]
    checks = {"now_kst": local.isoformat(timespec="seconds"), "weekday_kst": local.strftime("%A"),
              "env": env_check(), "model": model_check(),
              "duplicate_engine": {"ok": not engines, "running": engines},
              "recovery_state": state_check(bool(engines))}
    checks["contract"] = {"ok": checks["model"].get("ok") and local.date().isoformat() <= checks["model"]["last_trade_date"],
                          "symbol": "MGCZ26", "last_trade_date": checks["model"].get("last_trade_date")}
    cutoff = local.replace(hour=23, minute=30, second=0, microsecond=0)
    end = local.replace(hour=23, minute=50, second=0, microsecond=0)
    checks["session_window"] = {
        "ok": local.weekday() < 5 and local < cutoff,
        "entry_window_kst": "07:00~23:30 (신규 진입), 23:50 전량 청산·대사", "now_before_cutoff": local < cutoff,
        "holiday": {"event": "US Thanksgiving (Thu 2026-11-26)",
                    "finding": "CME Globex 금속은 수요일 17:00 CT(목 08:00 KST) 개장 후 목요일 조기 중단(자료별 12:00~13:30 CT = 금 03:00~04:30 KST). "
                               "자료 간 시각이 다르나 모든 자료에서 23:50 KST(08:50 CT) 이전은 개장 중.",
                    "margin_hours_to_earliest_reported_halt": round(
                        ((local.replace(hour=0, minute=0) + timedelta(days=1, hours=3)) - end).total_seconds() / 3600, 1),
                    "daily_maintenance_kst": "07:00~08:00 (16:00~17:00 CT) — 이 구간에는 시세가 없어 엔진이 STALE_QUOTE로 차단",
                    "sources": HOLIDAY_SOURCES,
                    "verification": "공식 CME 페이지는 자동 조회 제한으로 세부 시각 미확인. 사전점검 실시간 체결·호가 수신으로 시장 개장을 확인"}}
    if not args.skip_probe and checks["env"]["ok"] and checks["model"]["ok"] and checks["duplicate_engine"]["ok"]:
        probe = run_probe()
        checks["probe"] = {"exit_code": probe["exit_code"], **summarize(probe), "stderr_tail": probe["stderr_tail"]}
    else:
        checks["probe"] = {"exit_code": None, "detail": "필수 오프라인 점검 실패 또는 --skip-probe로 생략"}
    try:
        checks["atr_ready"] = atr_check()
    except Exception as exc:
        checks["atr_ready"] = {"ok": False, "detail": f"{type(exc).__name__}: {exc}"}
    p = checks["probe"]
    quote_ok = p.get("stream_ready") is True and p.get("quote_age_at_probe_s") is not None and p["quote_age_at_probe_s"] <= 15
    if not quote_ok and p.get("exit_code") is not None and checks["env"]["ok"]:
        checks["stream_supplement"] = stream_check()
        quote_ok = checks["stream_supplement"].get("ok") is True
    required = {
        "DEMO 환경(NH_ENV=DEMO, 모의 호스트, 키 존재)": checks["env"]["ok"],
        "모델 파일·해시 검증(FrozenModel)": checks["model"]["ok"],
        "중복 거래 엔진 없음": checks["duplicate_engine"]["ok"],
        "복구 상태 정상(포지션 0·미체결 없음·정지 아님)": checks["recovery_state"]["ok"],
        "계약 유효(최종 거래일 이전)": bool(checks["contract"]["ok"]),
        "평일·신규 진입 마감 전": checks["session_window"]["ok"],
        "probe 실행(주문 없음)": p.get("exit_code") in (0, 2) and not p.get("startup_failed"),
        "NH REST 인증·분봉 조회": bool(p.get("bars")),
        "모델 예측 준비(model_ready)": p.get("model_ready") is True,
        "WebSocket 체결·호가 수신·신선도 ≤15초(probe 또는 보조 점검)": quote_ok,
        "계좌 조회: 포지션 0": p.get("account_position") == 0,
        "계좌 조회: 미체결 0": p.get("account_pending_orders") == 0,
        "ATR 계산 완성봉 확보": checks["atr_ready"].get("ok") is True,
    }
    checks["required"] = required
    checks["all_required_pass"] = all(required.values())
    checks["orders_sent_by_precheck"] = 0
    out = WEEK06 / "results/explorer" / local.strftime("%Y%m%d")
    out.mkdir(parents=True, exist_ok=True)
    (out / "precheck.json").write_text(json.dumps(checks, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    lines = [f"# NH DEMO 사전점검 — {checks['now_kst']}", "",
             f"결과: **{'PASS' if checks['all_required_pass'] else 'FAIL'}** · 사전점검 주문 0건", "",
             "| 필수 항목 | 결과 |", "|---|---|"]
    lines += [f"| {k} | {'PASS' if v else 'FAIL'} |" for k, v in required.items()]
    lines += ["", "## 세부", "",
              f"- 모델: `{checks['model'].get('run_id')}` sha256 `{(checks['model'].get('model_sha256') or '')[:16]}…`",
              f"- 분봉: {p.get('bars')}개, 최신 시작 {p.get('latest_bar_start')}",
              f"- 시세: last {p.get('quote', {}).get('last')} · bid {p.get('quote', {}).get('bid')} / ask {p.get('quote', {}).get('ask')} · 호가 경과 {p.get('quote_age_at_probe_s')}초",
              f"- 계좌: 포지션 {p.get('account_position')} · 미체결 {p.get('account_pending_orders')}",
              f"- 복구 상태: {json.dumps(checks['recovery_state'], ensure_ascii=False)}",
              f"- ATR 준비: {json.dumps(checks['atr_ready'].get('plan'), ensure_ascii=False)}",
              f"- 휴일: {checks['session_window']['holiday']['finding']}",
              f"- 일일 점검 시간: {checks['session_window']['holiday']['daily_maintenance_kst']}",
              f"- 출처: {', '.join(HOLIDAY_SOURCES)}", ""]
    (out / "precheck.md").write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps({"all_required_pass": checks["all_required_pass"], "required": required,
                      "out": out.as_posix()}, ensure_ascii=False, indent=1))
    return 0 if checks["all_required_pass"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
