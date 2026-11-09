"""국내 모의 시세 전용 웹소켓. 명시적인 live 실행에서만 네트워크에 연결한다."""
from __future__ import annotations

import asyncio
from datetime import datetime
import json
import logging
import math
import os
import ssl
import time
from urllib import error, parse, request

from .models import KST

DEMO_HTTP = "https://apidemo.futures.co.kr"
DEMO_WS = "wss://apidemo.futures.co.kr/trade/ws-stream"
MARKET_FIELDS = {
    "KA": {"sym", "tick_div", "exch_tm", "last_pric", "exec_qty", "cum_trd_qty", "seq_no", "biz_dt"},
    "KB": {"sym", "exch_tm", "seq_no", "nght_tp", "ask_pric_1", "ask_qty_1", "bid_pric_1", "bid_qty_1", "biz_dt"},
}
DISCONNECT_REASONS = frozenset({
    "stream_stopped", "stream_disconnected", "authentication_failed", "connection_closed",
    "connection_timeout", "network_error", "tls_error", "protocol_error", "handshake_failed",
    "handshake_timeout", "session_init_failed", "subscription_rejected", "invalid_message",
    "symbol_mismatch", "stream_error",
})
EXCEPTION_TYPES = frozenset({
    "StreamConnectionError", "ConnectionClosed", "ConnectionClosedOK", "ConnectionClosedError",
    "TimeoutError", "OSError", "ConnectionError", "ConnectionResetError", "ConnectionAbortedError",
    "BrokenPipeError", "SSLError", "SSLCertVerificationError", "InvalidHandshake", "InvalidMessage",
    "InvalidStatus", "InvalidHeader", "InvalidHeaderValue", "InvalidOrigin", "InvalidUpgrade",
    "ProtocolError", "PayloadTooBig", "gaierror", "OtherError",
})
CONNECTION_PHASES = frozenset({"authentication", "connecting", "session_init", "subscribing", "streaming"})


class StreamConnectionError(RuntimeError):
    """메시지에는 인증정보나 서버가 돌려준 원문을 넣지 않는다."""

    def __init__(self, message, *, reason=None):
        super().__init__(message)
        self.reason = reason if reason in DISCONNECT_REASONS else None


def safe_disconnect_details(details):
    """단절 기록에는 정해진 분류와 숫자만 허용한다. 예외·close reason 원문은 버린다."""
    details = details if isinstance(details, dict) else {}
    reason = details.get("reason")
    result = {"reason": reason if isinstance(reason, str) and reason in DISCONNECT_REASONS else "stream_disconnected"}
    kind, phase = details.get("exception_type"), details.get("phase")
    if isinstance(kind, str) and kind in EXCEPTION_TYPES:
        result["exception_type"] = kind
    if isinstance(phase, str) and phase in CONNECTION_PHASES:
        result["phase"] = phase
    for key in ("received_close_code", "sent_close_code", "close_code"):
        code = details.get(key)
        if isinstance(code, int) and not isinstance(code, bool) and 1000 <= code <= 4999:
            result[key] = int(code)
    seconds, count = details.get("connected_seconds"), details.get("market_messages")
    if isinstance(seconds, (int, float)) and not isinstance(seconds, bool) and math.isfinite(seconds) and seconds >= 0:
        result["connected_seconds"] = round(seconds, 3)
    if type(count) is int and count >= 0:
        result["market_messages"] = count
    return result


def _disconnect_details(exc, phase, ws, connected_seconds, market_messages):
    kind = type(exc).__name__
    if isinstance(exc, StreamConnectionError) and exc.reason:
        reason = exc.reason
    elif phase == "authentication":
        reason = "authentication_failed"
    elif kind in {"ConnectionClosed", "ConnectionClosedOK", "ConnectionClosedError"}:
        reason = "connection_closed"
    elif isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
        reason = "connection_timeout"
    elif isinstance(exc, ssl.SSLError):
        reason = "tls_error"
    elif isinstance(exc, OSError):
        reason = "network_error"
    elif kind in {"ProtocolError", "PayloadTooBig"}:
        reason = "protocol_error"
    elif kind in {"InvalidHandshake", "InvalidMessage", "InvalidStatus", "InvalidHeader", "InvalidHeaderValue", "InvalidOrigin", "InvalidUpgrade"}:
        reason = "handshake_failed"
    else:
        reason = "stream_error"
    details = {
        "reason": reason, "phase": phase,
        "exception_type": kind if kind in EXCEPTION_TYPES else "OtherError",
        "connected_seconds": connected_seconds, "market_messages": market_messages,
        "received_close_code": getattr(getattr(exc, "rcvd", None), "code", None),
        "sent_close_code": getattr(getattr(exc, "sent", None), "code", None),
        "close_code": getattr(ws, "close_code", None),
    }
    return safe_disconnect_details(details)


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _json_message(raw):
    def invalid(value):
        raise ValueError("유한하지 않은 숫자")
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    data = json.loads(raw, parse_constant=invalid)
    if not isinstance(data, dict):
        raise ValueError("웹소켓 메시지는 객체여야 합니다.")
    return data


class DemoSessionProvider:
    """REST·WS가 접근토큰을 공유하고 WS 접속키는 매번 새로 발급한다.

    APP 토큰은 프로세스 메모리에만 보관한다. expires_in이 있으면 만료 전에
    갱신하고, 없으면 임의 만료시간을 가정하지 않는다. 인증 요청은 호출당
    한 번뿐이며 자체 재시도는 없다. 직접 제공한 NH_ACCESS_TOKEN은 자동 갱신하지 않는다.
    """

    def __init__(self, environ=None, transport=None, *, monotonic=None):
        self.environ = os.environ if environ is None else environ
        self.transport = transport or self._http
        self.monotonic = monotonic or time.monotonic
        self._cached_token = None
        self._token_expires_at = None

    @staticmethod
    def _http(method, path, body=None, token=None):
        allowed = {("POST", "/auth-service/v1/token"), ("GET", "/permission/v1/web-socket-key")}
        if (method, path) not in allowed:
            raise StreamConnectionError("시세 연결에 허용되지 않은 API입니다.")
        headers = {"Accept": "application/json"}
        data = None
        if body is not None:
            data = parse.urlencode(body).encode("utf-8")
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        if token:
            headers["Authorization"] = "Bearer " + token
        req = request.Request(DEMO_HTTP + path, data=data, headers=headers, method=method)
        opener = request.build_opener(_NoRedirect(), request.HTTPSHandler(context=ssl.create_default_context()))
        try:
            with opener.open(req, timeout=10) as response:
                raw = response.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise StreamConnectionError("인증 응답 크기가 제한을 초과했습니다.")
            return _json_message(raw)
        except error.HTTPError as exc:
            raise StreamConnectionError(f"모의 인증 API HTTP 오류: {exc.code}") from None
        except (error.URLError, OSError, ValueError, UnicodeError):
            raise StreamConnectionError("모의 인증 API 응답을 확인할 수 없습니다.") from None

    def get_access_token(self, *, force_refresh=False):
        """토큰만 반환한다. 과거분봉 조회에 불필요한 일회용 WS 키를 만들지 않는다."""
        env = self.environ
        if str(env.get("NH_ENV", "DEMO")).upper() != "DEMO":
            raise StreamConnectionError("live는 국내 모의 환경만 지원합니다. NH_ENV=DEMO를 사용하세요.")
        token = str(env.get("NH_ACCESS_TOKEN", "")).strip()
        if token.lower().startswith("bearer "):
            token = token[7:].strip()
        if token:
            if force_refresh:
                raise StreamConnectionError("직접 제공한 NH_ACCESS_TOKEN은 새 값으로 갱신해야 합니다.")
            return token
        now = self.monotonic()
        if (not force_refresh and self._cached_token is not None
                and (self._token_expires_at is None or now < self._token_expires_at)):
            return self._cached_token
        # 갱신이 실패해도 만료된 토큰으로 되돌아가지 않는다.
        self._cached_token, self._token_expires_at = None, None
        key, secret = env.get("NH_APP_KEY"), env.get("NH_APP_SECRET")
        if not key or not secret:
            raise StreamConnectionError("국내 모의 NH_APP_KEY·NH_APP_SECRET 또는 NH_ACCESS_TOKEN이 필요합니다.")
        response = self.transport("POST", "/auth-service/v1/token", {
            "grant_type": "client_credentials", "appkey": key, "appsecret": secret,
        })
        token = response.get("access_token") if isinstance(response, dict) else None
        if not isinstance(token, str) or not token.strip():
            raise StreamConnectionError("국내 모의 접근토큰 발급을 확인할 수 없습니다.")
        self._cached_token = token
        raw_lifetime = response.get("expires_in")
        try:
            lifetime = float(raw_lifetime) if not isinstance(raw_lifetime, bool) else 0
        except (TypeError, ValueError, OverflowError):
            lifetime = 0
        if math.isfinite(lifetime) and lifetime > 0:
            # 10% 또는 최대 30초의 여유를 둔다. 발급 요청 시간도 유효기간에 포함한다.
            self._token_expires_at = now + lifetime - min(30.0, lifetime * 0.1)
        return token

    def __call__(self):
        token = self.get_access_token()
        response = self.transport("GET", "/permission/v1/web-socket-key", token=token)
        access_key = response.get("access_key") if isinstance(response, dict) else None
        if not isinstance(access_key, str) or not access_key.strip():
            raise StreamConnectionError("웹소켓 접속키 발급을 확인할 수 없습니다.")
        return token, access_key


def subscription_messages(symbols):
    if len(symbols) != 2 or len(set(symbols)) != 2 or any(not isinstance(s, str) or not s.strip() for s in symbols):
        raise ValueError("서로 다른 두 선물의 종목코드가 필요합니다.")
    return [{"header": {"api_ver": "1", "action": "A"},
             "body": {"action_code": channel, "action_sym": symbol}}
            for symbol in symbols for channel in ("KA", "KB")]


def market_message_only(message):
    """시세에 필요한 필드만 기록한다. 인증·구독 응답 원문은 보관하지 않는다."""
    header, body = message.get("header"), message.get("body")
    if not isinstance(header, dict) or not isinstance(body, dict):
        raise ValueError("시세 메시지의 header/body가 필요합니다.")
    code = header.get("action_code")
    if not isinstance(code, str) or code not in MARKET_FIELDS:
        raise ValueError("국내 주간 시세 채널만 허용합니다.")
    return {"header": {key: header[key] for key in ("api_ver", "action_code", "action_sym") if key in header},
            "body": {key: body[key] for key in MARKET_FIELDS[code] if key in body}}


class NHWebSocketClient:
    def __init__(self, symbols, *, session_provider=None, connect_factory=None,
                 clock=None, monotonic=None, sleep=None, max_reconnects=5):
        self.subscriptions = subscription_messages(symbols)
        self.expected = {(r["body"]["action_code"], r["body"]["action_sym"]) for r in self.subscriptions}
        self.session_provider = session_provider or DemoSessionProvider()
        self.connect_factory = connect_factory
        self.clock = clock or (lambda: datetime.now(KST))
        self.monotonic = monotonic or time.monotonic
        self.sleep = sleep or asyncio.sleep
        if type(max_reconnects) is not int or max_reconnects < 0:
            raise ValueError("재연결 횟수는 0 이상의 정수입니다.")
        self.max_reconnects = max_reconnects
        self.received_market_messages = 0
        self.disconnect_details = {}

    def _connector(self):
        if self.connect_factory is not None:
            return self.connect_factory
        try:
            from websockets.asyncio.client import connect
        except ImportError:
            raise StreamConnectionError("live 실행에는 requirements.txt의 websockets 설치가 필요합니다.") from None
        return connect

    async def run(self, on_message, on_disconnect, *, duration=300.0, on_idle=None):
        if isinstance(duration, bool) or not isinstance(duration, (int, float)) or not math.isfinite(duration) or duration <= 0:
            raise ValueError("실행 시간은 양의 초 단위 숫자여야 합니다.")
        connect = self._connector()  # 의존성 누락은 인증 요청 전에 확인한다.
        deadline = self.monotonic() + duration
        failures = 0
        # 프로토콜 DEBUG 로그에 세션 토큰·접속키가 기록되지 않도록 독립 로거 사용.
        logger = logging.Logger("opportunity.nh_websocket.private", level=logging.CRITICAL + 1)
        logger.addHandler(logging.NullHandler())
        logger.propagate = False
        try:
            while self.monotonic() < deadline:
                phase, ws, connected_at, connection_messages = "authentication", None, None, 0
                try:
                    remaining = deadline - self.monotonic()
                    token, key = await asyncio.wait_for(asyncio.to_thread(self.session_provider), timeout=min(21.0, remaining))
                    uri = DEMO_WS + "?" + parse.urlencode({"access_key": key})
                    phase = "connecting"
                    async with connect(uri, ssl=ssl.create_default_context(), proxy=None,
                                       open_timeout=min(10.0, max(0.01, deadline - self.monotonic())),
                                       close_timeout=3, ping_interval=None,
                                       max_queue=32, max_size=1048576, logger=logger) as ws:
                        connected_at = self.monotonic()
                        phase = "session_init"
                        initialized = False
                        acknowledged = set()
                        handshake_deadline = min(deadline, self.monotonic() + 10)
                        await ws.send(json.dumps({"header": {"api_ver": "1", "action": "0"},
                                                  "body": {"action_code": "session_init", "session_token": token}}))
                        while self.monotonic() < deadline:
                            if not initialized or acknowledged != self.expected:
                                if self.monotonic() >= handshake_deadline:
                                    raise StreamConnectionError("웹소켓 초기화 또는 구독 응답 시간이 초과됐습니다.", reason="handshake_timeout")
                            try:
                                raw = await asyncio.wait_for(ws.recv(), timeout=min(1.0, max(0.01, deadline - self.monotonic())))
                            except asyncio.TimeoutError:
                                if on_idle is not None:
                                    on_idle(self.clock())
                                continue
                            try:
                                message = _json_message(raw)
                            except (ValueError, UnicodeError, TypeError):
                                raise StreamConnectionError("웹소켓 메시지 형식을 확인할 수 없습니다.", reason="invalid_message") from None
                            code = message.get("code", message.get("rt_cd"))
                            if code == "pingpong":
                                await ws.send(raw)
                                continue
                            if code == "RT_FAIL":
                                raise StreamConnectionError("웹소켓 구독이 거부됐습니다.", reason="subscription_rejected")
                            if not initialized:
                                if code != "INIT" or message.get("msg") != "INIT_SUCCESS":
                                    raise StreamConnectionError("웹소켓 세션 초기화에 실패했습니다.", reason="session_init_failed")
                                initialized = True
                                phase = "subscribing"
                                for sub in self.subscriptions:
                                    await ws.send(json.dumps(sub))
                                continue
                            if code == "RT_INIT":
                                data = message.get("data")
                                if isinstance(data, dict):
                                    pair = (data.get("action_code"), data.get("action_sym"))
                                    if pair in self.expected:
                                        acknowledged.add(pair)
                                        if acknowledged == self.expected:
                                            phase = "streaming"
                                continue
                            header = message.get("header")
                            if acknowledged != self.expected:
                                continue
                            if not isinstance(header, dict):
                                continue
                            pair = (header.get("action_code"), header.get("action_sym"))
                            if pair not in self.expected:
                                continue
                            body = message.get("body")
                            if not isinstance(body, dict) or body.get("sym") != pair[1]:
                                raise StreamConnectionError("웹소켓 종목 식별 정보를 확인할 수 없습니다.", reason="symbol_mismatch")
                            # 승인된 시세 채널만 넘긴다. 세션/접속키 응답은 기록하지 않는다.
                            on_message(market_message_only(message), self.clock())
                            self.received_market_messages += 1
                            connection_messages += 1
                            failures = 0
                    break  # 기간 종료. 정상 종료 후 자동으로 다시 접속하지 않는다.
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    elapsed = max(0, self.monotonic() - connected_at) if connected_at is not None else 0
                    self.disconnect_details = _disconnect_details(exc, phase, ws, elapsed, connection_messages)
                    on_disconnect(self.clock(), self.disconnect_details["reason"])
                    if self.monotonic() >= deadline:
                        break
                    failures += 1
                    if failures > self.max_reconnects:
                        raise StreamConnectionError("웹소켓 연속 재연결 한도를 초과했습니다.") from None
                    await self.sleep(min(2 ** (failures - 1), 30, max(0, deadline - self.monotonic())))
        finally:
            self.disconnect_details = {"reason": "stream_stopped"}
            on_disconnect(self.clock(), "stream_stopped")
        return {"received_market_messages": self.received_market_messages, "orders_sent": 0}
