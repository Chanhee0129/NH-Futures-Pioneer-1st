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


class StreamConnectionError(RuntimeError):
    """메시지에는 인증정보나 서버가 돌려준 원문을 넣지 않는다."""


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
    """발급된 국내 토큰 또는 현재 프로세스의 국내 모의 APP 자격증명 사용."""

    def __init__(self, environ=None, transport=None):
        self.environ = os.environ if environ is None else environ
        self.transport = transport or self._http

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

    def __call__(self):
        env = self.environ
        if str(env.get("NH_ENV", "DEMO")).upper() != "DEMO":
            raise StreamConnectionError("live는 국내 모의 환경만 지원합니다. NH_ENV=DEMO를 사용하세요.")
        token = str(env.get("NH_ACCESS_TOKEN", "")).strip()
        if token.lower().startswith("bearer "):
            token = token[7:].strip()
        if not token:
            key, secret = env.get("NH_APP_KEY"), env.get("NH_APP_SECRET")
            if not key or not secret:
                raise StreamConnectionError("국내 모의 NH_APP_KEY·NH_APP_SECRET 또는 NH_ACCESS_TOKEN이 필요합니다.")
            response = self.transport("POST", "/auth-service/v1/token", {
                "grant_type": "client_credentials", "appkey": key, "appsecret": secret,
            })
            token = response.get("access_token") if isinstance(response, dict) else None
        if not isinstance(token, str) or not token.strip():
            raise StreamConnectionError("국내 모의 접근토큰 발급을 확인할 수 없습니다.")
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
                try:
                    remaining = deadline - self.monotonic()
                    token, key = await asyncio.wait_for(asyncio.to_thread(self.session_provider), timeout=min(21.0, remaining))
                    uri = DEMO_WS + "?" + parse.urlencode({"access_key": key})
                    async with connect(uri, ssl=ssl.create_default_context(), proxy=None,
                                       open_timeout=min(10.0, max(0.01, deadline - self.monotonic())),
                                       close_timeout=3, ping_interval=20, ping_timeout=20,
                                       max_queue=32, max_size=1048576, logger=logger) as ws:
                        initialized = False
                        acknowledged = set()
                        handshake_deadline = min(deadline, self.monotonic() + 10)
                        await ws.send(json.dumps({"header": {"api_ver": "1", "action": "0"},
                                                  "body": {"action_code": "session_init", "session_token": token}}))
                        while self.monotonic() < deadline:
                            if not initialized or acknowledged != self.expected:
                                if self.monotonic() >= handshake_deadline:
                                    raise StreamConnectionError("웹소켓 초기화 또는 구독 응답 시간이 초과됐습니다.")
                            try:
                                raw = await asyncio.wait_for(ws.recv(), timeout=min(1.0, max(0.01, deadline - self.monotonic())))
                            except asyncio.TimeoutError:
                                if on_idle is not None:
                                    on_idle(self.clock())
                                continue
                            try:
                                message = _json_message(raw)
                            except (ValueError, UnicodeError, TypeError):
                                raise StreamConnectionError("웹소켓 메시지 형식을 확인할 수 없습니다.") from None
                            code = message.get("code", message.get("rt_cd"))
                            if code == "pingpong":
                                await ws.send(raw)
                                continue
                            if code == "RT_FAIL":
                                raise StreamConnectionError("웹소켓 구독이 거부됐습니다.")
                            if not initialized:
                                if code != "INIT" or message.get("msg") != "INIT_SUCCESS":
                                    raise StreamConnectionError("웹소켓 세션 초기화에 실패했습니다.")
                                initialized = True
                                for sub in self.subscriptions:
                                    await ws.send(json.dumps(sub))
                                continue
                            if code == "RT_INIT":
                                data = message.get("data")
                                if isinstance(data, dict):
                                    pair = (data.get("action_code"), data.get("action_sym"))
                                    if pair in self.expected:
                                        acknowledged.add(pair)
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
                                raise StreamConnectionError("웹소켓 종목 식별 정보를 확인할 수 없습니다.")
                            # 승인된 시세 채널만 넘긴다. 세션/접속키 응답은 기록하지 않는다.
                            on_message(market_message_only(message), self.clock())
                            self.received_market_messages += 1
                            failures = 0
                    break  # 기간 종료. 정상 종료 후 자동으로 다시 접속하지 않는다.
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    reason = str(exc) if isinstance(exc, StreamConnectionError) else "웹소켓 연결 또는 수신이 중단됐습니다."
                    on_disconnect(self.clock(), reason)
                    if self.monotonic() >= deadline:
                        break
                    failures += 1
                    if failures > self.max_reconnects:
                        raise StreamConnectionError("웹소켓 연속 재연결 한도를 초과했습니다.") from None
                    await self.sleep(min(2 ** (failures - 1), 30, max(0, deadline - self.monotonic())))
        finally:
            on_disconnect(self.clock(), "stream_stopped")
        return {"received_market_messages": self.received_market_messages, "orders_sent": 0}
