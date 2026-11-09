"""기회 탐지 실행. 가상·재생·국내 모의 웹소켓 수집을 지원하며 주문은 없다."""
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
    # 전송 라이브러리 예외·서버 원문·접속 URL을 기록하지 않는다.
    return "stream_stopped" if reason == "stream_stopped" else "stream_disconnected"


def execute_ws_replay(args):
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
                    reason = _disconnect_reason(row.get("reason"))
                    recorder.emit("ws_messages", {"received_at": at.isoformat(), "event": "disconnect", "reason": reason})
                    stream.reset(at, reason)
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
    from opportunity.nh_websocket import DemoSessionProvider, NHWebSocketClient
    config = EngineConfig.from_dict(read_json(args.config))
    symbols = [config.naver.symbol, config.index.symbol]
    if any("REQUIRED" in symbol or symbol.startswith("SYN_") for symbol in symbols):
        raise ValueError("live 실행 전에 실제 두 선물 종목코드를 입력해야 합니다.")
    if config.bar_seconds != 60:
        raise ValueError("현재 웹소켓 수집기는 1분봉을 생성합니다. bar_seconds=60이 필요합니다.")
    credentials = load_live_environment(BASE.parent / ".env", env_file=getattr(args, "env_file", None))
    client = NHWebSocketClient(symbols, session_provider=DemoSessionProvider(environ=credentials))
    recorder = RunRecorder(args.output, BASE, "domestic_demo_websocket", config.to_dict())
    stream = StreamOpportunity(config, _stream_emit(recorder))
    bridge = llm_log = None
    if getattr(args, 'llm_shadow', False):
        from llm_bridge.runtime import attach_shadow
        try:
            bridge, llm_log = attach_shadow(stream, recorder, args)
        except Exception as exc:
            recorder.finish(error=f'{type(exc).__name__}: LLM initialization failed')
            raise RuntimeError('LLM SHADOW initialization failed; check model/evidence/risk settings.') from None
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
        recorder.emit("ws_messages", {"received_at": at.isoformat(), "event": "disconnect", "reason": safe_reason})
        stream.reset(at, safe_reason)
        if bridge:
            bridge.poll(at)
    try:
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


def main(argv=None):
    parser = argparse.ArgumentParser(description="NAVER–지수 스프레드 계산·웹소켓 시세 관찰. 주문 없음.")
    sub = parser.add_subparsers(dest="command", required=True)
    demo = sub.add_parser("demo", help="가상 시세와 가상 LLM 응답으로 동작 확인")
    demo.add_argument("--output", help="새 결과 폴더 경로. 기존 폴더는 덮어쓰지 않음")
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
    live.add_argument('--llm-shadow', action='store_true', help='선택: 일시적 괴리·당일 수렴 가정 LLM 검토. 주문 없음')
    live.add_argument('--llm-evidence', help='수집기가 갱신하는 검증된 EvidenceSnapshot JSON 경로')
    live.add_argument('--llm-risk-config', help='검증된 계약·세션·비용과 현금 스프레드 손실 한도 JSON')
    args = parser.parse_args(argv)
    try:
        handler = {"demo": execute_demo, "replay": execute_replay,
                   "ws-replay": execute_ws_replay, "live": execute_live}[args.command]
        directory, summary = handler(args)
    except (ValueError, TypeError, KeyError, OSError, RuntimeError) as exc:
        print(f"실행 실패: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({"output": str(directory.resolve()), **summary}, ensure_ascii=False, allow_nan=False, indent=2))
    return 1 if any(name.startswith("invalid_") for name in summary["statuses"]) else 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
