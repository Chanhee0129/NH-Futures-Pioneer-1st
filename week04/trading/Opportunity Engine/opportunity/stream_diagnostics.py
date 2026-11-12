"""국내 모의 웹소켓 접속·구독·시세 수신만 한 번 검사한다."""
from __future__ import annotations

import asyncio
from datetime import datetime
import math
from pathlib import Path

from .app_token import AppTokenError, AppTokenSessionProvider
from .environment import load_live_environment
from .execution_commands import _SharedSession, _directory, _write
from .io import read_json
from .models import EngineConfig, KST
from .nh_websocket import DemoSessionProvider, NHWebSocketClient, safe_disconnect_details


class _StreamCheckStopped(RuntimeError):
    """첫 단절 뒤 추가 인증·연결 시도를 시작하지 않기 위한 내부 중단 신호."""


def _authentication_metadata(provider, source):
    """인증 객체의 공개 메타데이터 중 정해진 형식만 보고서에 보존한다."""
    result = {"source": source, "token_obtained": False}
    metadata = getattr(provider, "authentication_metadata", None)
    if not isinstance(metadata, dict):
        return result
    if isinstance(metadata.get("source"), str) and metadata["source"] in {"issued", "explicit", "app_cache"}:
        result["source"] = metadata["source"]
    for key in ("token_obtained", "key_pair_matches_configuration", "token_type_is_bearer",
                "demo_scope_confirmed", "token_type_valid", "scope_is_demo", "expired"):
        if key in metadata and (type(metadata[key]) is bool or metadata[key] is None):
            result[key] = metadata[key]
    for key in ("expires_at", "effective_expires_at"):
        raw = metadata.get(key)
        if not isinstance(raw, str):
            continue
        try:
            at = datetime.fromisoformat(raw)
            if at.tzinfo is not None and at.utcoffset() is not None:
                result[key] = at.isoformat()
        except ValueError:
            pass
    return result


def check_stream(args, base):
    """접속 한 번만 시도하며, 시세 원문·인증값·기업 자료는 저장하지 않는다."""
    duration = args.duration
    if (type(duration) not in (int, float) or not math.isfinite(duration)
            or not 0 < duration <= 30):
        raise ValueError("웹소켓 검사 시간은 0초 초과 30초 이하여야 합니다.")
    config = EngineConfig.from_dict(read_json(args.config))
    symbols = [config.stock.symbol, config.index.symbol]
    expected = {(channel, symbol) for symbol in symbols for channel in ("KA", "KB")}
    directory = _directory(base, args.output, "domestic_demo_stream_check")
    source = "app_cache" if getattr(args, "use_app_token", False) else "issued"
    report = {
        "mode": "domestic_demo_stream_check", "environment": "DEMO",
        "started_at": datetime.now(KST).isoformat(), "duration_seconds": duration,
        "success": False, "connection_verified": False, "subscriptions_verified": False,
        "all_channels_received": False, "received_market_messages": 0,
        "channels_received": [], "connection_attempt_limit": 1,
        "orders_sent": 0, "cancels_sent": 0, "llm_calls": 0,
        "authentication": {"source": source, "token_obtained": False},
        "error": None, "notice": "웹소켓 연결·구독·수신 검사입니다. 매매 규칙·LLM·계좌 조회·주문을 실행하지 않습니다.",
    }
    provider = client = None
    seen, received, failed = set(), 0, False
    stage = "configuration"
    try:
        credentials = load_live_environment(Path(base).parent / ".env", env_file=args.env_file)
        stage = "authentication"
        if getattr(args, "use_app_token", False):
            provider = AppTokenSessionProvider(environ=credentials)
            provider.get_access_token()  # 앱 파일 검증이며 토큰 발급 요청은 하지 않는다.
        else:
            provider = DemoSessionProvider(environ=credentials)
        auth = _SharedSession(provider)
        client = NHWebSocketClient(symbols, session_provider=auth, max_reconnects=0)
        stage = "websocket"

        def on_message(message, at):
            nonlocal received
            if not isinstance(message, dict) or not isinstance(message.get("header"), dict):
                return
            header, body = message["header"], message.get("body")
            pair = (header.get("action_code"), header.get("action_sym"))
            if pair not in expected or not isinstance(body, dict) or body.get("sym") != pair[1]:
                return
            received += 1
            seen.add(pair)

        def on_disconnect(at, reason):
            nonlocal failed
            if reason == "stream_stopped":
                return
            details = getattr(client, "disconnect_details", {})
            details = dict(details) if isinstance(details, dict) else {}
            details["reason"] = reason
            # 종료 콜백이 객체 상태를 바꾸더라도 최초 실패 당시의 진단은 유지한다.
            if "websocket_disconnect" not in report:
                report["websocket_disconnect"] = safe_disconnect_details(details)
            failed = True
            raise _StreamCheckStopped()

        asyncio.run(client.run(on_message, on_disconnect, duration=duration))
    except KeyboardInterrupt:
        failed = True
        report.update(reason="user_interrupted", error="사용자 요청으로 웹소켓 검사를 종료했습니다.")
    except Exception as exc:
        failed = True
        if isinstance(exc, AppTokenError):
            report.update(reason="app_token_unavailable", error="앱의 국내 모의 토큰을 읽거나 검증하지 못했습니다.")
        else:
            report.update(reason="stream_connection_failed" if isinstance(exc, _StreamCheckStopped) else "stream_check_failed",
                          error="웹소켓 접속·초기화·구독 검사를 완료하지 못했습니다.")
    finally:
        report["authentication"] = _authentication_metadata(provider, source)
        report["received_market_messages"] = received
        report["connection_verified"] = received > 0
        # 클라이언트는 세션 초기화와 네 구독 ACK를 모두 받은 뒤에만 시세를 전달한다.
        report["subscriptions_verified"] = received > 0
        report["all_channels_received"] = seen == expected
        report["channels_received"] = [{"channel": channel, "symbol": symbol}
                                       for channel, symbol in sorted(seen)]
        report["completed_at"] = datetime.now(KST).isoformat()
        if not failed and received == 0:
            report.update(reason="market_messages_not_received", error="웹소켓에서 실제 시세 메시지를 받지 못했습니다.")
        report["success"] = not failed and received > 0
        disconnect = report.get("websocket_disconnect", {})
        report["failure_stage"] = (disconnect.get("phase", stage) if not report["success"] else None)
        _write(directory / "report.json", report)
    return directory, report
