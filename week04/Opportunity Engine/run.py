"""기회 탐지·연결 점검·합성 리허설. trade-demo 명시 실행만 국내 모의 주문을 허용한다."""
from __future__ import annotations

import argparse
import asyncio
from datetime import timedelta
import json
from pathlib import Path
import sys

from opportunity.engine import OpportunityEngine
from opportunity.io import RunRecorder, read_json, read_jsonl
from opportunity.models import EngineConfig, PairSnapshot, parse_time
from opportunity.synthetic import demo_config, demo_snapshots

BASE = Path(__file__).resolve().parent


def _report_result(recorder, result, *, at=None):
    event = dict(result)
    if at is not None:
        event.setdefault("observed_at", at.isoformat())
    recorder.emit("events", event)
    candidate = result.get("candidate")
    if result.get("status") == "candidate" and candidate:
        recorder.emit("candidates", candidate)
    reviewed = result.get("reviewed_candidate")
    if reviewed:
        recorder.emit("reviewed_candidates", reviewed)
    elif result.get("status") == "reviewed_candidate" and candidate:
        recorder.emit("reviewed_candidates", candidate)


def _decision(engine, recorder, payload, received_at, *, synthetic=False):
    recorder.emit("llm_decisions", {
        **payload, "received_at": received_at.isoformat(), "synthetic_response": synthetic,
    })
    result = engine.accept_decision(payload, received_at)
    _report_result(recorder, result, at=received_at)


def execute_demo(args):
    config = demo_config()
    engine = OpportunityEngine(config)
    recorder = RunRecorder(args.output, BASE, "synthetic_demo", config.to_dict())
    try:
        for snapshot in demo_snapshots():
            recorder.emit("observations", snapshot.to_dict())
            result = engine.update(snapshot)
            _report_result(recorder, result, at=snapshot.observed_at)
            candidate = result.get("candidate")
            if result.get("status") == "candidate" and candidate:
                _decision(engine, recorder, {
                    "candidate_id": candidate["candidate_id"], "decision": "ENTER",
                    "reason": "가상 응답으로 전달·재검증 경로만 확인합니다. 실적 자료에 근거한 판단이 아닙니다.",
                    "evidence": [{"source": "synthetic:scenario",
                                  "published_at": snapshot.observed_at.isoformat(),
                                  "collected_at": snapshot.observed_at.isoformat()}],
                }, snapshot.observed_at + timedelta(seconds=1), synthetic=True)
        summary = recorder.finish()
    except Exception as exc:
        recorder.finish(error=f"{type(exc).__name__}: {exc}")
        raise
    return recorder.directory, summary


def execute_replay(args):
    config = EngineConfig.from_dict(read_json(args.config))
    engine = OpportunityEngine(config)
    recorder = RunRecorder(args.output, BASE, "offline_replay", config.to_dict())
    decisions = []
    try:
        if args.decisions:
            for line, row, error in read_jsonl(args.decisions):
                try:
                    if error:
                        raise ValueError(error)
                    received_at = parse_time(row["received_at"])
                    synthetic = row.get("synthetic_response", False)
                    if type(synthetic) is not bool:
                        raise ValueError("synthetic_response는 참/거짓 값이어야 합니다.")
                    payload = {key: value for key, value in row.items() if key not in {"received_at", "synthetic_response"}}
                    decisions.append((received_at, line, payload, synthetic))
                except (ValueError, KeyError, TypeError) as exc:
                    recorder.emit("events", {"status": "invalid_decision_record", "line": line, "reason": str(exc)})
        decisions.sort(key=lambda item: (item[0], item[1]))
        position = 0
        def process_decisions(through, *, inclusive):
            nonlocal position
            while position < len(decisions):
                received, _, payload, synthetic = decisions[position]
                if through is not None and (received > through or (received == through and not inclusive)):
                    break
                _decision(engine, recorder, payload, received, synthetic=synthetic)
                position += 1
        for line, row, error in read_jsonl(args.input):
            try:
                if error:
                    raise ValueError(error)
                snapshot = PairSnapshot.from_dict(row)
            except (ValueError, KeyError, TypeError, OverflowError) as exc:
                recorder.emit("events", {"status": "invalid_observation_record", "line": line, "reason": str(exc)})
                continue
            # 응답 시각보다 미래인 관측을 엔진에 먼저 전달하지 않는다.
            process_decisions(snapshot.observed_at, inclusive=False)
            recorder.emit("observations", snapshot.to_dict())
            if engine.history and snapshot.naver.bar_end == engine.history[-1].naver.bar_end:
                result = engine.refresh_quotes(snapshot)
            else:
                result = engine.update(snapshot)
            _report_result(recorder, result, at=snapshot.observed_at)
            process_decisions(snapshot.observed_at, inclusive=True)
        process_decisions(None, inclusive=True)
        summary = recorder.finish()
    except Exception as exc:
        recorder.finish(error=f"{type(exc).__name__}: {exc}")
        raise
    return recorder.directory, summary


def _stream_emit(recorder):
    def emit(event):
        if event.get("type") == "snapshot":
            recorder.emit("observations", event["snapshot"])
        elif event.get("type") == "engine":
            result = dict(event["result"])
            if event.get("received_at"):
                result.setdefault("observed_at", event["received_at"])
            _report_result(recorder, result)
        elif event.get("type") == "ws_message":
            recorder.emit("ws_messages", {"received_at": event["received_at"], "message": event["message"]})
        else:
            recorder.emit("events", event)
    return emit


def _disconnect_reason(reason):
    from opportunity.nh_websocket import safe_disconnect_details
    return safe_disconnect_details({"reason": reason})["reason"]


def execute_ws_replay(args):
    from opportunity.nh_websocket import safe_disconnect_details
    from opportunity.streaming import StreamOpportunity
    config = EngineConfig.from_dict(read_json(args.config))
    if config.bar_seconds != 60:
        raise ValueError("현재 웹소켓 수집기는 1분봉을 생성합니다. bar_seconds=60이 필요합니다.")
    recorder = RunRecorder(args.output, BASE, "websocket_replay", config.to_dict())
    stream = StreamOpportunity(config, _stream_emit(recorder),
                               data_kind="synthetic" if args.synthetic else "recorded_market",
                               source="SYNTHETIC_NH_DOMESTIC_WS" if args.synthetic else "NH_DOMESTIC_DEMO_WS")
    last_at = None
    try:
        for line, row, error in read_jsonl(args.input):
            try:
                if error:
                    raise ValueError(error)
                at = parse_time(row["received_at"])
                last_at = at if last_at is None else max(last_at, at)
                if row.get("event") == "idle":
                    recorder.emit("ws_messages", {"received_at": at.isoformat(), "event": "idle"})
                    stream.advance(at)
                elif row.get("event") == "disconnect":
                    details = safe_disconnect_details(row)
                    recorder.emit("ws_messages", {"received_at": at.isoformat(), "event": "disconnect", **details})
                    stream.reset(at, details["reason"])
                elif row.get("event") == "history_seed":
                    from opportunity.bootstrap import record_seed
                    values = row.get("rows")
                    if not isinstance(values, list) or not 1 <= len(values) <= 10000:
                        raise ValueError("과거 초기 자료 형식이 올바르지 않습니다.")
                    history = [PairSnapshot.from_dict(value) for value in values]
                    if any(item.data_kind == "synthetic" for item in history) != bool(args.synthetic):
                        raise ValueError("가상 초기 자료와 실제 시장 재생을 혼합할 수 없습니다.")
                    # REST 검증 자료 또는 같은 날 실시간 기록에서 이어받은 분봉만 허용한다.
                    if not args.synthetic and any(item.source not in ("NH_DOMESTIC_DEMO_REST", "NH_DOMESTIC_DEMO_WS")
                                                  for item in history):
                        raise ValueError("과거 초기 자료의 출처가 올바르지 않습니다.")
                    record_seed(stream, recorder, history, at)
                elif "event" in row:
                    raise ValueError("지원하지 않는 웹소켓 기록 이벤트입니다.")
                else:
                    stream.feed(row["message"], at)
            except (ValueError, KeyError, TypeError, OverflowError) as exc:
                if last_at is not None:
                    stream.reset(last_at, "invalid_ws_record")
                recorder.emit("events", {"status": "invalid_ws_record", "line": line, "reason": str(exc)})
        summary = recorder.finish()
    except Exception as exc:
        recorder.finish(error=f"{type(exc).__name__}: {exc}")
        raise
    return recorder.directory, summary


def execute_live(args):
    from opportunity.environment import load_live_environment
    from opportunity.streaming import StreamOpportunity
    from opportunity.nh_websocket import DemoSessionProvider, NHWebSocketClient, safe_disconnect_details
    config = EngineConfig.from_dict(read_json(args.config))
    if config.beta_calibration is not None:
        from datetime import datetime
        from opportunity.calibration import validate_daily_calibration
        from opportunity.models import KST
        validate_daily_calibration(config.beta_calibration, config, datetime.now(KST))
    symbols = [config.naver.symbol, config.index.symbol]
    if any("REQUIRED" in symbol or symbol.startswith("SYN_") for symbol in symbols):
        raise ValueError("live 실행 전에 실제 두 선물 종목코드를 입력해야 합니다.")
    if config.bar_seconds != 60:
        raise ValueError("현재 웹소켓 수집기는 1분봉을 생성합니다. bar_seconds=60이 필요합니다.")
    credentials = load_live_environment(BASE.parent / ".env", env_file=getattr(args, "env_file", None))
    provider = DemoSessionProvider(environ=credentials)
    client = NHWebSocketClient(symbols, session_provider=provider)
    recorder = RunRecorder(args.output, BASE, "domestic_demo_websocket", config.to_dict())
    stream = StreamOpportunity(config, _stream_emit(recorder))
    bridge = llm_log = None
    if getattr(args, "llm_shadow", False):
        try:
            from llm_bridge.runtime import attach_shadow
            bridge, llm_log = attach_shadow(stream, recorder, args)
        except Exception as exc:
            recorder.finish(error=f"{type(exc).__name__}: LLM 초기화 실패")
            raise RuntimeError("LLM 초기화 실패. 패키지·week04 환경·증거 자료 설정을 확인하세요.") from None
    def on_message(message, at):
        stream.feed(message, at)
        if bridge:
            bridge.poll(at)
    def on_idle(at):
        recorder.emit("ws_messages", {"received_at": at.isoformat(), "event": "idle"})
        stream.advance(at)
        if bridge:
            bridge.poll(at)
    def on_disconnect(at, reason):
        safe_reason = _disconnect_reason(reason)
        details = ({"reason": "stream_stopped"} if safe_reason == "stream_stopped" else
                   safe_disconnect_details(getattr(client, "disconnect_details", {})))
        details["reason"] = safe_reason
        recorder.emit("ws_messages", {"received_at": at.isoformat(), "event": "disconnect", **details})
        stream.reset(at, safe_reason)
        if bridge:
            bridge.poll(at)
    try:
        if getattr(args, "warmup", False):
            from opportunity.bootstrap import warmup_live
            warmup_live(config, provider, stream, recorder, BASE,
                        reference_path=getattr(args, "history_reference", None))
        receiving = client.run(on_message, on_disconnect, duration=args.duration, on_idle=on_idle)
        asyncio.run(bridge.run(receiving) if bridge else receiving)
        summary = recorder.finish()
    except KeyboardInterrupt:
        summary = recorder.finish(error="사용자 중단")
    except Exception as exc:
        # 통신 예외 원문에는 URL·토큰이 들어갈 수 있으므로 유형만 기록한다.
        recorder.finish(error=f"{type(exc).__name__}: 웹소켓 수집 종료")
        raise
    finally:
        if bridge:
            bridge.close()
        if llm_log:
            llm_log.close()
    return recorder.directory, summary


def execute_check_api(args):
    from opportunity.diagnostics import check_api, save_report
    config_path = getattr(args, "config", None)
    config = EngineConfig.from_dict(read_json(config_path)) if config_path else None
    report = check_api(BASE.parent / ".env", env_file=args.env_file, timeout=args.timeout, config=config)
    directory = save_report(report, BASE, args.output)
    return directory, {
        "mode": report["mode"], "success": report["success"],
        "authentication_succeeded": report["authentication_succeeded"],
        "websocket_key_issued": report["websocket_key_issued"],
        "websocket_connection_tested": False, "orders_sent": 0,
        "statuses": {row["stage"]: row["status"] for row in report["stages"]},
        "failed_steps": report["failed_steps"], "report": "report.json",
    }


def history_check_summary(report):
    history = report.get("history", {})
    seed = report.get("seed", {})
    fit = seed.get("calibration", {})
    return {
        "history_loaded": bool(report.get("history_loaded")),
        "history_status": history.get("status", "unavailable"),
        "reason": report.get("reason", history.get("reason")),
        "http_status": history.get("http_status"),
        "api_error_codes": history.get("api_error_codes", {}),
        "reference_bars": report.get("reference_bars", 0),
        "requests": history.get("requests", 0),
        "time_label": history.get("time_label"),
        "loaded_bars": seed.get("bars", 0),
        "return_samples": history.get("return_samples", 0),
        "required_return_samples": history.get("required_return_samples"),
        "sufficient_samples": bool(history.get("sufficient_samples")),
        "calibration_ready": bool(fit.get("ready")),
        "beta": fit.get("beta"),
        "r_squared": fit.get("r_squared"),
        "beta_source": fit.get("source"),
        "beta_return_frequency": fit.get("return_frequency"),
        "beta_samples": fit.get("samples"),
        "report": "warmup_report.json",
    }


def execute_check_history(args):
    """과거 분봉 조회·검증만 수행한다. 웹소켓 접속·시세 수신 대기는 없다."""
    from opportunity.bootstrap import warmup_live
    from opportunity.environment import load_live_environment
    from opportunity.nh_websocket import DemoSessionProvider
    from opportunity.streaming import StreamOpportunity
    config = EngineConfig.from_dict(read_json(args.config))
    if config.beta_calibration is not None:
        from datetime import datetime
        from opportunity.calibration import validate_daily_calibration
        from opportunity.models import KST
        validate_daily_calibration(config.beta_calibration, config, datetime.now(KST))
    if any("REQUIRED" in item.symbol or item.symbol.startswith("SYN_")
           for item in (config.naver, config.index)):
        raise ValueError("실제 두 선물 종목코드가 필요합니다.")
    if config.bar_seconds != 60:
        raise ValueError("과거 초기 자료는 1분봉 설정이 필요합니다.")
    credentials = load_live_environment(BASE.parent / ".env", env_file=getattr(args, "env_file", None))
    provider = DemoSessionProvider(environ=credentials)
    recorder = RunRecorder(args.output, BASE, "domestic_demo_history_check", config.to_dict())
    stream = StreamOpportunity(config, _stream_emit(recorder))
    try:
        report = warmup_live(config, provider, stream, recorder, BASE,
                             reference_path=getattr(args, "history_reference", None))
        details = history_check_summary(report)
        recorder.write_json("history_check_summary.json", details)
        summary = recorder.finish()
    except Exception:
        recorder.finish(error="과거 분봉 점검을 완료하지 못했습니다.")
        raise
    return recorder.directory, {**summary, **details, "websocket_connection_tested": False}


def history_range_summary(report):
    days = report.get("days", [])
    failed = [leg for day in days for leg in day.get("legs", {}).values()
              if leg.get("status") == "failed"]
    empty = [leg for day in days for leg in day.get("legs", {}).values()
             if leg.get("status") == "empty"]
    return {
        "availability_status": report.get("status", "failed"),
        "requested_weekdays": report.get("requested_weekdays", 0),
        "checked_weekdays": report.get("checked_weekdays", 0),
        "weekdays_with_both_legs": report.get("weekdays_with_both_legs", 0),
        "requests": report.get("requests", 0),
        "chart_requests": report.get("chart_requests", report.get("requests", 0)),
        "auth_control": report.get("auth_control", {"status": "not_checked"}),
        "common_bars": report.get("common_bars", 0),
        "return_samples": report.get("return_samples", 0),
        "first_label": report.get("first_label"),
        "last_label": report.get("last_label"),
        "failed_queries": len(failed),
        "failure_reasons": sorted({leg["reason"] for leg in failed if leg.get("reason")}),
        "empty_queries": len(empty),
        "empty_reasons": sorted({leg["reason"] for leg in empty if leg.get("reason")}),
        "stopped_reason": report.get("stopped_reason"),
        "time_label": report.get("time_label", "unverified"),
        "return_samples_are_provisional": True,
        "complete_sessions_verified": False,
        "history_loaded": False,
        "report": "history_range_report.json",
        "notice": "이전 평일의 과거 자료 확보 여부입니다. 하루 전체 수집·매매용 검증·베타 추정 완료를 뜻하지 않습니다.",
    }


def execute_check_history_range(args):
    """이전 평일별 과거 자료의 반환 범위만 점검한다. 엔진에는 공급하지 않는다."""
    from datetime import datetime
    from opportunity.environment import load_live_environment
    from opportunity.history_probe import probe_history
    from opportunity.models import KST
    from opportunity.nh_websocket import DemoSessionProvider
    config = EngineConfig.from_dict(read_json(args.config))
    if any("REQUIRED" in item.symbol or item.symbol.startswith("SYN_")
           for item in (config.naver, config.index)):
        raise ValueError("실제 두 선물 종목코드가 필요합니다.")
    if config.bar_seconds != 60:
        raise ValueError("과거 범위 점검은 1분봉 설정이 필요합니다.")
    weekdays = getattr(args, "weekdays", 20)
    if type(weekdays) is not int or not 1 <= weekdays <= 20:
        raise ValueError("과거 평일 수는 1~20 사이의 정수입니다.")
    credentials = load_live_environment(BASE.parent / ".env", env_file=getattr(args, "env_file", None))
    provider = DemoSessionProvider(environ=credentials)
    recorder = RunRecorder(args.output, BASE, "domestic_demo_history_range_check", config.to_dict())
    try:
        started_at = datetime.now(KST)
        try:
            token = provider.get_access_token()
        except Exception:
            report = {"mode": "domestic_demo_history_probe", "status": "failed",
                      "as_of": started_at.isoformat(), "completed_at": datetime.now(KST).isoformat(),
                      "requested_weekdays": weekdays, "requests": 0, "days": [],
                      "stopped_reason": "history_authentication_failed", "orders_sent": 0}
        else:
            report = probe_history(config, token, now=started_at, weekdays=weekdays)
        details = history_range_summary(report)
        recorder.write_json("history_range_report.json", report)
        recorder.write_json("history_range_summary.json", details)
        recorder.emit("events", {"status": "history_range_checked", **details, "orders_sent": 0})
        summary = recorder.finish()
    except Exception:
        recorder.finish(error="과거 날짜별 자료 점검을 완료하지 못했습니다.")
        raise RuntimeError("과거 날짜별 자료 점검을 완료하지 못했습니다.") from None
    return recorder.directory, {**summary, **details, "websocket_connection_tested": False}


def history_windows_summary(report):
    windows = report.get("windows", [])
    return {
        "availability_status": report.get("status", "failed"),
        "target_date": report.get("target_date"), "symbol": report.get("symbol"),
        "coverage": "sample_windows_only", "requests": report.get("requests", 0),
        "available_windows": report.get("available_windows", 0),
        "positive_volume_rows": report.get("positive_volume_rows", 0),
        "first_label": report.get("first_label"), "last_label": report.get("last_label"),
        "windows": [{key: row.get(key) for key in (
            "start_time", "end_time", "status", "reason", "positive_volume_rows", "outside_time_rows")}
            for row in windows],
        "stopped_reason": report.get("stopped_reason"),
        "history_loaded": False, "time_label": "unverified",
        "complete_sessions_verified": False, "report": "history_windows_report.json",
        "notice": "과거 단일 종목의 오전·오후 20분 구간만 조회한 결과입니다. 전일 수집·매매용 검증 완료를 뜻하지 않습니다.",
    }


def execute_check_history_windows(args):
    """실패 날짜의 한 종목을 작은 시간창으로 조회해 범위 의존 여부를 확인한다."""
    from datetime import date, datetime
    from opportunity.environment import load_live_environment
    from opportunity.history_probe import probe_history_windows
    from opportunity.models import KST
    from opportunity.nh_websocket import DemoSessionProvider
    config = EngineConfig.from_dict(read_json(args.config))
    if any("REQUIRED" in item.symbol or item.symbol.startswith("SYN_")
           for item in (config.naver, config.index)):
        raise ValueError("실제 두 선물 종목코드가 필요합니다.")
    if config.bar_seconds != 60:
        raise ValueError("과거 시간창 점검은 1분봉 설정이 필요합니다.")
    try:
        target = date.fromisoformat(args.date)
    except (ValueError, TypeError):
        raise ValueError("조회 날짜는 YYYY-MM-DD 형식입니다.") from None
    started_at = datetime.now(KST)
    if target.weekday() >= 5 or not 1 <= (started_at.date() - target).days <= 60:
        raise ValueError("오늘 이전 최근 60일 이내 평일을 지정하세요.")
    leg = getattr(args, "leg", "naver")
    if leg not in ("naver", "index"):
        raise ValueError("조회 레그는 naver 또는 index입니다.")
    credentials = load_live_environment(BASE.parent / ".env", env_file=getattr(args, "env_file", None))
    provider = DemoSessionProvider(environ=credentials)
    recorder = RunRecorder(args.output, BASE, "domestic_demo_history_windows_check", config.to_dict())
    try:
        try:
            token = provider.get_access_token()
        except Exception:
            report = {"mode": "domestic_demo_history_window_probe", "status": "failed",
                      "target_date": target.isoformat(), "symbol": getattr(config, leg).symbol,
                      "as_of": started_at.isoformat(), "completed_at": datetime.now(KST).isoformat(),
                      "requests": 0, "windows": [], "stopped_reason": "history_authentication_failed",
                      "orders_sent": 0}
        else:
            report = probe_history_windows(config, token, now=started_at, target_date=target, leg=leg)
        details = history_windows_summary(report)
        recorder.write_json("history_windows_report.json", report)
        recorder.write_json("history_windows_summary.json", details)
        recorder.emit("events", {"status": "history_windows_checked", **details, "orders_sent": 0})
        summary = recorder.finish()
    except Exception:
        recorder.finish(error="과거 시간창 점검을 완료하지 못했습니다.")
        raise RuntimeError("과거 시간창 점검을 완료하지 못했습니다.") from None
    return recorder.directory, {**summary, **details, "websocket_connection_tested": False}


def daily_history_summary(report):
    dates = report.get("common_positive_close_dates", [])
    return {
        "availability_status": report.get("status", "failed"),
        "requests": report.get("requests", 0),
        "chart_requests": report.get("chart_requests", 0),
        "authentication": report.get("authentication"),
        "auth_control": report.get("auth_control", {"status": "not_checked"}),
        "requested_start_date": report.get("requested_start_date"),
        "requested_end_date": report.get("requested_end_date"),
        "common_close_count": report.get("common_close_count", 0),
        "required_close_count": 61,
        "close_count_sufficient": bool(report.get("close_count_sufficient")),
        "first_common_date": dates[0] if dates else None,
        "last_common_date": dates[-1] if dates else None,
        "legs": {symbol: {key: leg.get(key) for key in (
            "status", "reason", "valid_rows", "positive_volume_rows", "first_date", "last_date",
            "http_status", "api_error_codes", "request_auth")}
            for symbol, leg in report.get("legs", {}).items()},
        "stopped_reason": report.get("stopped_reason"),
        "calendar_continuity_verified": False,
        "history_loaded": False, "calibration_ready": False,
        "report": "daily_history_report.json",
        "notice": "동일 월물의 과거 일별 종가 확보 여부입니다. 61개 가격 확보만으로 거래일 연속성·베타·당일 전략 검증 완료를 뜻하지 않습니다.",
    }


def execute_check_history_daily(args):
    """과거 일봉 제공 범위를 점검한다. 분봉 엔진이나 추정 기간을 바꾸지 않는다."""
    from datetime import datetime
    from opportunity.daily_history import probe_daily_history
    from opportunity.environment import load_live_environment
    from opportunity.models import KST
    from opportunity.nh_websocket import DemoSessionProvider
    config = EngineConfig.from_dict(read_json(args.config))
    if any("REQUIRED" in item.symbol or item.symbol.startswith("SYN_")
           for item in (config.naver, config.index)):
        raise ValueError("실제 두 선물 종목코드가 필요합니다.")
    calendar_days = getattr(args, "calendar_days", 180)
    if type(calendar_days) is not int or not 30 <= calendar_days <= 365:
        raise ValueError("일봉 조회 범위는 30~365 달력일입니다.")
    credentials = load_live_environment(BASE.parent / ".env", env_file=getattr(args, "env_file", None))
    provider = DemoSessionProvider(environ=credentials)
    recorder = RunRecorder(args.output, BASE, "domestic_demo_daily_history_check", config.to_dict())
    try:
        started_at = datetime.now(KST)
        try:
            token = provider.get_access_token()
        except Exception:
            report = {"mode": "domestic_demo_daily_history_probe", "status": "failed",
                      "as_of": started_at.isoformat(), "completed_at": datetime.now(KST).isoformat(),
                      "requests": 0, "legs": {}, "stopped_reason": "history_authentication_failed",
                      "orders_sent": 0}
        else:
            report = probe_daily_history(config, token, now=started_at, calendar_days=calendar_days)
        report["authentication"] = {
            "token_source": "provided_token" if credentials.get("NH_ACCESS_TOKEN", "").strip() else "app_key",
            "token_acquired": report.get("stopped_reason") != "history_authentication_failed",
        }
        details = daily_history_summary(report)
        recorder.write_json("daily_history_report.json", report)
        recorder.write_json("daily_history_summary.json", details)
        recorder.emit("events", {"status": "daily_history_checked", **details, "orders_sent": 0})
        summary = recorder.finish()
    except Exception:
        recorder.finish(error="과거 일봉 점검을 완료하지 못했습니다.")
        raise RuntimeError("과거 일봉 점검을 완료하지 못했습니다.") from None
    return recorder.directory, {**summary, **details, "websocket_connection_tested": False}


def execute_compare_stocks(args):
    """세 주식선물의 동일 월물 자료를 수집하고 같은 날짜 기준으로 비교한다."""
    from datetime import datetime
    from opportunity.diagnostics import _redact
    from opportunity.environment import load_live_environment
    from opportunity.models import KST
    from opportunity.nh_websocket import DemoSessionProvider
    from opportunity.stock_comparison import (
        collect_stock_comparison, comparison_failure, comparison_markdown,
        comparison_summary, validate_comparison_config)
    from opportunity.stock_comparison_market import ComparisonHTTP
    config = EngineConfig.from_dict(read_json(args.config))
    month = validate_comparison_config(config)
    if not 30 <= args.calendar_days <= 365:
        raise ValueError("일봉 조회 범위는 30~365 달력일입니다.")
    credentials = load_live_environment(BASE.parent / ".env", env_file=args.env_file)
    http = ComparisonHTTP((config.naver.symbol, config.index.symbol))
    provider = DemoSessionProvider(environ=credentials, transport=http.auth)
    recorder = RunRecorder(args.output, BASE, "domestic_demo_stock_comparison", config.to_dict())
    token = None
    started_at = datetime.now(KST)
    try:
        try:
            token = provider.get_access_token()
        except Exception as exc:
            report = {"mode": "domestic_demo_stock_comparison", "status": "failed",
                      "as_of": started_at.isoformat(), "contract_month": month,
                      "stopped_reason": "authentication_failed", "authentication_error": comparison_failure(exc)}
        else:
            report = collect_stock_comparison(
                config, token, now=started_at, calendar_days=args.calendar_days, http=http,
                progress=lambda message: print(message, file=sys.stderr, flush=True))
        report["authentication"] = {
            "token_source": "provided_token" if credentials.get("NH_ACCESS_TOKEN", "").strip() else "app_key",
            "token_acquired": token is not None}
        secrets = [value for key, value in credentials.items() if key != "NH_ENV" and value]
        report = _redact(report, secrets + ([token] if token else []))
        details = comparison_summary(report)
        recorder.write_json("stock_comparison_report.json", report)
        recorder.write_json("stock_comparison_summary.json", details)
        with (recorder.directory / "stock_comparison.md").open("x", encoding="utf-8") as stream:
            stream.write(comparison_markdown(report))
        recorder.emit("events", {"status": "stocks_compared", "availability_status": report["status"], "orders_sent": 0})
        summary = recorder.finish()
    except Exception:
        recorder.finish(error="세 주식선물 비교를 완료하지 못했습니다.")
        raise RuntimeError("세 주식선물 비교를 완료하지 못했습니다.") from None
    return recorder.directory, {**summary, **details}


def execute_prepare_stock(args):
    from datetime import datetime
    from opportunity.models import KST
    from opportunity.profiles import prepare_stock_config, public_config
    config = EngineConfig.from_dict(read_json(args.config))
    prepared = prepare_stock_config(config, read_json(args.report), args.stock, datetime.now(KST),
                                    window=args.window, stock_fee=args.stock_fee, index_fee=args.index_fee)
    recorder = RunRecorder(args.output, BASE, "stock_profile_preparation", public_config(prepared))
    recorder.write_json("config.prepared.json", public_config(prepared))
    fit = prepared.beta_calibration["fit"]
    details = {"stock": prepared.stock.name, "stock_symbol": prepared.stock.symbol,
               "index_symbol": prepared.index.symbol, "beta": fit["beta"], "r_squared": fit["r_squared"],
               "beta_return_frequency": "daily", "beta_samples": fit["samples"],
               "valid_session": prepared.beta_calibration["session_date"],
                "missing_fees": [leg.name for leg in (prepared.stock, prepared.index)
                                 if leg.fee_per_contract is None and leg.fee_rate is None],
               "prepared_config": str(recorder.directory / "config.prepared.json"),
               "existing_config_changed": False, "orders_sent": 0}
    recorder.emit("events", {"status": "stock_profile_prepared", **details})
    return recorder.directory, {**recorder.finish(), **details}


def main(argv=None):
    parser = argparse.ArgumentParser(description="개별주식–지수 스프레드 관측 및 명시적 국내 모의 1회 거래")
    sub = parser.add_subparsers(dest="command", required=True)
    diagnose = sub.add_parser("diagnose-candidates", help="과거 실행 폴더의 최초 탈락 게이트·Z·봉 수 분석. 통신·주문 없음")
    diagnose.add_argument("--input", required=True, help="기존 실행 결과 폴더")
    paper_test = sub.add_parser("llm-paper-rehearsal", help="합성 후보·가상 체결 전용 두 단계 LLM 시험. NH 통신 없음")
    paper_test.add_argument("--configured-model", action="store_true", help="승인된 실제 LLM 사용; 기본값 mock")
    paper_test.add_argument("--env-file", help="실제 모델 사용 시 승인된 키가 있는 환경 파일")
    paper_test.add_argument("--output")
    shadow = sub.add_parser("shadow-llm", help="저장 실행 원장의 진입 구간 사건을 복원해 두 단계 Claude 검토를 읽기 전용으로 재생. 주문·브로커 없음")
    shadow.add_argument("--run-dir", required=True, help="events/observations/warmup_history/llm_audit가 있는 기존 실행 폴더(읽기만 함)")
    shadow.add_argument("--env-file", help="승인된 Claude 설정 파일. --mock이 없으면 필수")
    shadow.add_argument("--mock", action="store_true", help="고정 합성 응답으로 복원·연결만 검사. 네트워크 없음")
    shadow.add_argument("--stage-timeout", type=float, default=35.0, help="단계별 모델 호출 한도(초), 기본 35, 최대 120")
    shadow.add_argument("--events", choices=("all", "peak", "none"), default="all",
                        help="사례별 모든 사건, 최대 |Z| 사건만, 또는 실제 사건 없이 합성 시나리오만 검토")
    shadow.add_argument("--synthetic", choices=("all", "none"), default="all", help="합성 체제 시나리오(synthetic=true) 포함 여부")
    shadow.add_argument("--max-gap-seconds", type=float, default=300, help="같은 사례로 묶는 봉 사건 간 최대 간격(초)")
    shadow.add_argument("--report-dir", help="선택: comparison_table.md와 기록 사본을 쓸 발표 자료 폴더")
    shadow.add_argument("--output", help="새 결과 폴더 경로")
    pipeline = sub.add_parser("run", help="후보→LLM 판단→승인 재검사→주문·청산 통합 실행")
    pipeline.add_argument("--mode", choices=("rehearsal", "paper", "demo"), default="rehearsal",
                          help="rehearsal: 전체 합성 시험, paper: 실제 시세·가상 주문, demo: NH 모의 주문")
    pipeline.add_argument("--config", help="paper/demo에 필요한 당일 두 종목 설정")
    pipeline.add_argument("--llm-provider", choices=("mock", "configured"), default="mock",
                          help="mock: 고정 시험 응답, configured: 설정한 실제 모델")
    pipeline.add_argument("--mock-decision", choices=("ENTER", "REJECT", "WAIT"), default="ENTER")
    pipeline.add_argument("--demo-orders", action="store_true")
    pipeline.add_argument("--env-file")
    pipeline.add_argument("--use-app-token", action="store_true", help="앱의 국내 모의 토큰을 베타·분봉·웹소켓·계좌에 공유. 자동 발급 없음")
    pipeline.add_argument("--llm-evidence")
    pipeline.add_argument("--llm-risk-config")
    pipeline.add_argument("--duration", type=float, default=23400)
    pipeline.add_argument("--warmup", action="store_true")
    pipeline.add_argument("--history-reference")
    pipeline.add_argument("--output")
    demo = sub.add_parser("demo", help="가상 시세와 가상 LLM 응답으로 동작 확인")
    demo.add_argument("--output", help="새 결과 폴더 경로. 기존 폴더는 덮어쓰지 않음")
    execution_demo = sub.add_parser("execution-demo", help="외부 접속 없는 합성 주문·체결·청산 리허설")
    execution_demo.add_argument("--output", help="새 결과 폴더 경로")
    watch = sub.add_parser("watch", help="현재 실행의 매매 관련 로그만 표시. API·LLM·주문 호출 없음")
    watch.add_argument("--input", help="감시할 events.jsonl. 생략하면 가장 최근 NH 모의 통합 실행")
    watch.add_argument("--once", action="store_true", help="현재 기록만 표시하고 종료")
    account_check = sub.add_parser("check-account", help="국내 모의 잔고·미체결·주문가능수량·예수금 조회. 주문 없음")
    account_check.add_argument("--config", required=True)
    account_check.add_argument("--env-file", help="기본값 week04/.env")
    account_check.add_argument("--use-app-token", action="store_true", help="앱에 저장된 국내 모의 토큰으로 검사. 토큰 재발급·파일 변경 없음")
    account_check.add_argument("--timeout", type=float, default=10)
    account_check.add_argument("--output")
    stream_check = sub.add_parser("check-stream", help="웹소켓 접속·초기화·구독·실제 시세 수신만 검사. LLM·주문 없음")
    stream_check.add_argument("--config", required=True)
    stream_check.add_argument("--env-file", help="기본값 week04/.env")
    stream_check.add_argument("--use-app-token", action="store_true")
    stream_check.add_argument("--duration", type=float, default=10, help="검사 시간(초), 기본 10, 최대 30")
    stream_check.add_argument("--output")
    smoke = sub.add_parser("smoke-demo", help="전략 신호와 격리된 국내 모의계좌 주문 경로 스모크 1회. --demo-orders 필수")
    smoke.add_argument("--config", required=True, help="당일 일봉 베타가 포함된 두 종목 설정 JSON")
    smoke.add_argument("--env-file", help="기본값 week04/.env")
    smoke.add_argument("--demo-orders", action="store_true", help="NH 국내 모의계좌 주문 허용. 없으면 시작하지 않음")
    smoke.add_argument("--wait-seconds", type=float, default=300, help="첫 완료 분봉·신선한 호가 대기 상한(초)")
    smoke.add_argument("--max-seconds", type=float, default=240, help="진입부터 청산 확인까지 제한시간(초)")
    smoke.add_argument("--hold-seconds", type=float, default=0,
                       help="두 레그 체결 뒤 청산 전 보유 시간(초, 0~60). 보유 중 계좌 증거 조회용. 기본 0=즉시 청산")
    smoke.add_argument("--output")
    trade = sub.add_parser("trade-demo", help="LLM 없이 국내 모의계좌에서 최대 한 페어 진입·청산")
    trade.add_argument("--config", required=True)
    trade.add_argument("--env-file", help="기본값 week04/.env")
    trade.add_argument("--demo-orders", action="store_true", help="NH 국내 모의계좌 주문 허용")
    trade.add_argument("--quant-only", action="store_true", help="LLM 미사용 퀀트 단독 실행임을 명시")
    trade.add_argument("--duration", type=float, default=1800)
    trade.add_argument("--warmup", action="store_true")
    trade.add_argument("--history-reference")
    trade.add_argument("--output")
    replay = sub.add_parser("replay", help="저장된 공통 형식 JSONL을 시간순으로 재생")
    replay.add_argument("--input", required=True, help="PairSnapshot JSONL")
    replay.add_argument("--config", required=True, help="EngineConfig JSON")
    replay.add_argument("--decisions", help="received_at이 포함된 LLM 응답 JSONL")
    replay.add_argument("--output", help="새 결과 폴더 경로")
    ws_replay = sub.add_parser("ws-replay", help="저장된 국내 KA/KB 메시지를 오프라인으로 재생")
    ws_replay.add_argument("--input", required=True, help="received_at/message 형식 JSONL")
    ws_replay.add_argument("--config", required=True, help="EngineConfig JSON")
    ws_replay.add_argument("--output", help="새 결과 폴더 경로")
    ws_replay.add_argument("--synthetic", action="store_true", help="직접 만든 가상 웹소켓 메시지임을 명시")
    live = sub.add_parser("live", help="국내 모의 KA/KB 웹소켓 시세 수집. 주문 없음")
    live.add_argument("--config", required=True, help="실제 두 종목 설정 JSON")
    live.add_argument("--env-file", help="인증 환경 파일. 기본값: run.py 위치 기준 week04/.env")
    live.add_argument("--duration", type=float, default=300, help="실행 시간(초), 기본 300")
    live.add_argument("--output", help="새 결과 폴더 경로")
    live.add_argument("--warmup", action="store_true", help="과거 분봉을 실제 웹소켓 기록과 검증한 뒤 초기 공급")
    live.add_argument("--history-reference", help="검증 기준이 될 실제 observations.jsonl. 생략하면 최근 수신 결과 자동 선택")
    live.add_argument("--llm-shadow", action="store_true", help="선택: LLM 비동기 검토·응답 기록. 주문 없음")
    live.add_argument("--llm-evidence", help="선택 회사의 EvidenceSnapshot JSON 경로")
    live.add_argument("--llm-risk-config", help="LLM 검토용 계약·비용·현금 손실 한도 JSON")
    api_check = sub.add_parser("check-api", help="국내 모의 인증·종목·공개 마스터를 각 1회 조회. 주문 없음")
    api_check.add_argument("--env-file", help="인증 환경 파일. 기본값: run.py 위치 기준 week04/.env")
    api_check.add_argument("--timeout", type=float, default=10, help="각 HTTP 요청 제한시간(초), 기본 10")
    api_check.add_argument("--output", help="report.json을 저장할 새 결과 폴더")
    history_check = sub.add_parser("check-history", help="과거 분봉 조회·검증만 수행. 웹소켓 접속·주문 없음")
    history_check.add_argument("--config", required=True, help="실제 두 종목 설정 JSON")
    history_check.add_argument("--env-file", help="인증 환경 파일. 기본값: week04/.env")
    history_check.add_argument("--history-reference", help="검증 기준 observations.jsonl. 생략하면 최근 정상 수신 기록")
    history_check.add_argument("--output", help="점검 결과를 저장할 새 폴더")
    history_range = sub.add_parser("check-history-range", help="오늘 제외 이전 평일별 과거 분봉 확보 여부 점검. 주문 없음")
    history_range.add_argument("--config", required=True, help="실제 두 종목 설정 JSON")
    history_range.add_argument("--env-file", help="인증 환경 파일. 기본값: week04/.env")
    history_range.add_argument("--weekdays", type=int, default=20, help="오늘 제외 이전 평일 수 1~20, 기본 20. 휴장일 포함 가능")
    history_range.add_argument("--output", help="날짜별 결과를 저장할 새 폴더")
    history_windows = sub.add_parser("check-history-windows", help="과거 한 종목의 오전·오후 20분 구간 점검. 주문 없음")
    history_windows.add_argument("--config", required=True, help="실제 두 종목 설정 JSON")
    history_windows.add_argument("--date", required=True, help="오늘 이전 최근 60일 이내 평일 YYYY-MM-DD")
    history_windows.add_argument("--leg", choices=("stock", "naver", "index"), default="stock", help="조회 레그, naver는 stock의 과거 별칭")
    history_windows.add_argument("--env-file", help="인증 환경 파일. 기본값: week04/.env")
    history_windows.add_argument("--output", help="시간창 결과를 저장할 새 폴더")
    daily_history = sub.add_parser("check-history-daily", help="두 종목의 과거 일별 종가 확보 여부 점검. 주문 없음")
    daily_history.add_argument("--config", required=True, help="실제 두 종목 설정 JSON")
    daily_history.add_argument("--calendar-days", type=int, default=180, help="오늘 제외 이전 달력일 범위 30~365, 기본 180")
    daily_history.add_argument("--env-file", help="인증 환경 파일. 기본값: week04/.env")
    daily_history.add_argument("--output", help="일봉 결과를 저장할 새 폴더")
    compare_stocks = sub.add_parser("compare-stocks", help="NAVER·삼성전자·SK하이닉스와 미니 지수의 동일 월물 비교. 주문 없음")
    compare_stocks.add_argument("--config", required=True, help="현재 개별주식·미니 지수의 같은 계약월 설정 JSON")
    compare_stocks.add_argument("--calendar-days", type=int, default=180, help="과거 일봉 조회 범위 30~365 달력일, 기본 180")
    compare_stocks.add_argument("--env-file", help="인증 환경 파일. 기본값: week04/.env")
    compare_stocks.add_argument("--output", help="비교 보고서를 저장할 새 폴더")
    prepare_stock = sub.add_parser("prepare-stock", help="저장한 비교 보고서로 종목·당일 일봉 베타 설정 준비. 통신·주문 없음")
    prepare_stock.add_argument("--config", required=True, help="기존 EngineConfig JSON")
    prepare_stock.add_argument("--report", required=True, help="오늘 조회한 stock_comparison_report.json")
    prepare_stock.add_argument("--stock", choices=("samsung", "hynix", "naver"), default="samsung")
    prepare_stock.add_argument("--window", type=int, default=20, help="일봉 수익률 표본 수, 기본 20")
    prepare_stock.add_argument("--stock-fee", type=float, help="확인한 주식선물 편도 계약당 수수료(원)")
    prepare_stock.add_argument("--index-fee", type=float, help="확인한 지수선물 편도 계약당 수수료(원)")
    prepare_stock.add_argument("--output", help="새 설정을 저장할 새 결과 폴더. 기존 설정은 변경하지 않음")
    api_check.add_argument("--config", help="선택한 회사의 종목 정보 조회. 생략 시 기존 NAVER 진단")
    args = parser.parse_args(argv)
    if args.command == "check-history-windows" and args.leg == "stock":
        args.leg = "naver"
    if args.command in ("live", "trade-demo", "run") and getattr(args, "history_reference", None) and not args.warmup:
        parser.error("--history-reference는 --warmup과 함께 사용합니다.")
    try:
        if args.command == "diagnose-candidates":
            from opportunity.candidate_diagnostics import diagnose_candidates
            print(json.dumps(diagnose_candidates(args.input), ensure_ascii=False, allow_nan=False, indent=2))
            return 0
        if args.command == "llm-paper-rehearsal":
            from opportunity.llm_paper_rehearsal import run as llm_paper_run
            directory, summary = llm_paper_run(BASE, output=args.output, env_file=args.env_file,
                                               configured=args.configured_model)
            print(json.dumps({"output": str(directory), **summary}, ensure_ascii=False, allow_nan=False, indent=2))
            return 0 if summary["success"] else 1
        if args.command == "shadow-llm":
            from opportunity.llm_shadow_eval import run as shadow_run, write_report_material
            directory, summary = shadow_run(BASE, run_dir=args.run_dir, output=args.output, env_file=args.env_file,
                                            mock=args.mock, stage_timeout=args.stage_timeout, events=args.events,
                                            synthetic=args.synthetic, max_gap_seconds=args.max_gap_seconds)
            if args.report_dir and summary["success"]:
                summary["report_dir"] = str(write_report_material(directory, args.report_dir))
            print(json.dumps({"output": str(directory), **summary}, ensure_ascii=False, allow_nan=False, indent=2))
            return 0 if summary["success"] else 1
        if args.command == "watch":
            from opportunity.watch import watch_events
            return watch_events(BASE, input_path=args.input, follow=not args.once)
        from opportunity.execution_commands import check_account, execution_demo as rehearse, trade_demo
        from opportunity.smoke_demo import smoke_demo
        from opportunity.pipeline_commands import run_pipeline
        from opportunity.stream_diagnostics import check_stream
        handler = {"demo": execute_demo, "replay": execute_replay,
                   "run": lambda a: run_pipeline(a, BASE),
                   "check-account": lambda a: check_account(a, BASE),
                   "check-stream": lambda a: check_stream(a, BASE),
                   "execution-demo": lambda a: rehearse(a, BASE),
                   "trade-demo": lambda a: trade_demo(a, BASE),
                   "smoke-demo": lambda a: smoke_demo(a, BASE),
                   "ws-replay": execute_ws_replay, "live": execute_live,
                     "check-api": execute_check_api, "check-history": execute_check_history,
                     "check-history-range": execute_check_history_range,
                     "check-history-windows": execute_check_history_windows,
                     "check-history-daily": execute_check_history_daily,
                     "compare-stocks": execute_compare_stocks,
                     "prepare-stock": execute_prepare_stock}[args.command]
        directory, summary = handler(args)
    except (ValueError, TypeError, KeyError, OSError, RuntimeError) as exc:
        print(f"실행 실패: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({"output": str(directory.resolve()), **summary}, ensure_ascii=False, allow_nan=False, indent=2))
    if args.command in ("check-account", "check-stream", "execution-demo", "run"):
        return 0 if summary.get("success") else 1
    if args.command == "trade-demo":
        return 1 if summary.get("error") or summary.get("recovery_required") else 0
    if args.command == "smoke-demo":
        return 0 if summary.get("success") else 1
    if args.command == "check-api":
        return 0 if summary["success"] else 1
    if args.command == "check-history":
        return 0 if summary["history_loaded"] and summary["sufficient_samples"] and summary["calibration_ready"] else 1
    if args.command in ("check-history-range", "check-history-windows", "check-history-daily", "compare-stocks"):
        return 0 if summary["availability_status"] == "success" else 1
    return 1 if any(name.startswith("invalid_") for name in summary["statuses"]) else 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
