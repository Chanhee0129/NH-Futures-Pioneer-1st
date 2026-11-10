"""국내 모의 시세 전용 웹소켓. 명시적인 live 실행에서만 네트워크에 연결한다."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import json
import logging
import math
import os
import re
import socket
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
    "connection_timeout", "dns_error", "network_error", "tls_error", "protocol_error", "handshake_failed",
    "handshake_timeout", "session_init_failed", "subscription_rejected", "invalid_message",
    "symbol_mismatch", "stream_error",
    "request_limit_exceeded",
})
EXCEPTION_TYPES = frozenset({
    "StreamConnectionError", "ConnectionClosed", "ConnectionClosedOK", "ConnectionClosedError",
    "TimeoutError", "OSError", "ConnectionError", "ConnectionResetError", "ConnectionAbortedError",
    "BrokenPipeError", "SSLError", "SSLCertVerificationError", "InvalidHandshake", "InvalidMessage",
    "InvalidStatus", "InvalidHeader", "InvalidHeaderValue", "InvalidOrigin", "InvalidUpgrade",
    "ProtocolError", "PayloadTooBig", "gaierror", "OtherError",
})
CONNECTION_PHASES = frozenset({"authentication", "connecting", "session_init", "subscribing", "streaming"})
_WS_ERROR_CODE_FIELDS = ("code", "rt_cd", "msg_cd", "errorCode")
_WS_ERROR_CODE_PATTERN = re.compile(r"(?:EST[0-9]{2}|EGW[0-9]{3}|EAU[0-9]{3})\Z")
_PROTOCOL_CODES = frozenset({"INIT", "RT_FAIL", "INIT_FAIL", "ERROR", "FAIL", "OTHER", "MISSING"})
_SERVER_MESSAGE_KINDS = frozenset({"invalid_token", "expired_token", "missing_token", "invalid_access_key",
                                   "ip_mismatch", "request_limit_exceeded", "invalid_request", "unknown"})
_RESPONSE_SCHEMA_FIELDS = ("code", "rt_cd", "msg", "data", "header", "body",
                           "data.code", "data.rt_cd", "data.msg", "data.errorCode")
_RESPONSE_TYPES = frozenset({"missing", "null", "str", "dict", "list", "int", "float", "bool", "other"})


def _server_message_kind(value):
    """서버 문구·close reason은 고정 분류만 반환하고 원문은 남기지 않는다."""
    if not isinstance(value, str):
        return "unknown"
    text = value[:16384].casefold()
    token = any(word in text for word in ("token", "토큰", "jwt"))
    access_key = any(word in text for word in ("access_key", "access key", "접속키", "접속 키", "접근키"))
    if (("ip" in text or "아이피" in text)
            and any(word in text for word in ("mismatch", "different", "unregistered", "불일치", "일치하지", "등록되지"))):
        return "ip_mismatch"
    if (token or access_key) and any(word in text for word in ("expired", "expiration", "만료")):
        return "expired_token"
    if access_key and any(word in text for word in ("invalid", "not found", "유효하지", "무효", "없", "찾을 수")):
        return "invalid_access_key"
    if token and any(word in text for word in ("missing", "not found", "누락", "찾을 수", "존재하지")):
        return "missing_token"
    if token and any(word in text for word in ("invalid", "유효하지", "무효", "verification failed",
                                              "signature mismatch", "인증 실패", "인증실패", "검증 실패", "서명 불일치")):
        return "invalid_token"
    if any(word in text for word in ("rate limit", "too many", "요청 제한", "호출 제한", "초과", "요청량")):
        return "request_limit_exceeded"
    if any(word in text for word in ("invalid payload", "invalid request", "잘못된 요청", "잘못된 메시지",
                                     "json", "utf-8", "utf8", "인코딩")):
        return "invalid_request"
    return "unknown"


def _safe_response_diagnostics(value):
    if not isinstance(value, dict):
        return {}
    result = {}
    protocol = value.get("protocol_code")
    if isinstance(protocol, str) and protocol in _PROTOCOL_CODES:
        result["protocol_code"] = protocol
    for field in ("init_success_exact", "init_success_after_strip"):
        if type(value.get(field)) is bool:
            result[field] = value[field]
    for field in ("server_message_kind", "close_message_kind"):
        kind = value.get(field)
        if isinstance(kind, str) and kind in _SERVER_MESSAGE_KINDS:
            result[field] = kind
    schema = value.get("response_schema")
    if isinstance(schema, dict):
        safe = {field: schema[field] for field in _RESPONSE_SCHEMA_FIELDS
                if isinstance(schema.get(field), str) and schema[field] in _RESPONSE_TYPES}
        if safe:
            result["response_schema"] = safe
    return result


def _response_diagnostics(message):
    """초기화 응답의 구조와 성공 여부·고정 문구 분류만 관측한다."""
    if not isinstance(message, dict):
        return {}
    code = message.get("code", message.get("rt_cd"))
    msg = message.get("msg")
    protocol = (code if isinstance(code, str) and code in _PROTOCOL_CODES else
                "MISSING" if code is None else "OTHER")
    schema = {}
    for field in _RESPONSE_SCHEMA_FIELDS:
        owner, key = (message.get("data"), field[5:]) if field.startswith("data.") else (message, field)
        if not isinstance(owner, dict) or key not in owner:
            schema[field] = "missing"
        else:
            item = owner[key]
            kind = "null" if item is None else type(item).__name__
            schema[field] = kind if kind in _RESPONSE_TYPES else "other"
    texts = [value for owner in (message, message.get("data")) if isinstance(owner, dict)
             for field in ("msg", "errorMessage", "message") if isinstance(value := owner.get(field), str)]
    kind = "unknown"
    for text in texts:
        classified = _server_message_kind(text)
        if classified != "unknown":
            kind = classified
            break
    return {"protocol_code": protocol,
            "init_success_exact": code == "INIT" and msg == "INIT_SUCCESS",
            "init_success_after_strip": (isinstance(code, str) and isinstance(msg, str)
                                          and code.strip() == "INIT" and msg.strip() == "INIT_SUCCESS"),
            "server_message_kind": kind, "response_schema": schema}


def _safe_ws_error_codes(value):
    """정해진 응답 코드 필드만 확인한다. 자유 문구·URL·헤더에서는 추출하지 않는다."""
    if not isinstance(value, dict):
        return {}
    groups = [value]
    if isinstance(value.get("data"), dict):
        groups.append(value["data"])
    codes = {}
    for group in groups:
        for field in _WS_ERROR_CODE_FIELDS:
            code = group.get(field)
            if isinstance(code, str) and _WS_ERROR_CODE_PATTERN.fullmatch(code):
                codes.setdefault(field, code)
    return codes


class StreamConnectionError(RuntimeError):
    """메시지에는 인증정보나 서버가 돌려준 원문을 넣지 않는다."""

    def __init__(self, message, *, reason=None, http_status=None, codes=None, response_diagnostics=None):
        super().__init__(message)
        self.reason = reason if isinstance(reason, str) and reason in DISCONNECT_REASONS else None
        self.http_status = (http_status if type(http_status) is int and 100 <= http_status <= 599 else None)
        self.codes = _safe_ws_error_codes(codes)
        self.response_diagnostics = _safe_response_diagnostics(response_diagnostics)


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
    http_status = details.get("http_status")
    if type(http_status) is int and 100 <= http_status <= 599:
        result["http_status"] = http_status
    codes = _safe_ws_error_codes(details.get("codes"))
    if codes:
        result["codes"] = codes
    response = _safe_response_diagnostics(details.get("response_diagnostics"))
    if response:
        result["response_diagnostics"] = response
    close_kind = details.get("close_message_kind")
    if isinstance(close_kind, str) and close_kind in _SERVER_MESSAGE_KINDS:
        result["close_message_kind"] = close_kind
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
    elif isinstance(exc, error.HTTPError):
        reason = "authentication_failed" if phase == "authentication" else "handshake_failed"
    elif isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
        reason = "connection_timeout"
    elif isinstance(exc, ssl.SSLError):
        reason = "tls_error"
    elif isinstance(exc, socket.gaierror):
        reason = "dns_error"
    elif isinstance(exc, OSError):
        reason = "network_error"
    elif phase == "authentication":
        reason = "authentication_failed"
    elif kind in {"ConnectionClosed", "ConnectionClosedOK", "ConnectionClosedError"}:
        reason = "connection_closed"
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
        "codes": _safe_ws_error_codes(getattr(exc, "codes", None)),
        "response_diagnostics": _safe_response_diagnostics(getattr(exc, "response_diagnostics", None)),
    }
    close_reason = getattr(getattr(exc, "rcvd", None), "reason", None)
    if not isinstance(close_reason, str) or not close_reason:
        close_reason = getattr(ws, "close_reason", None)
    if isinstance(close_reason, str) and close_reason:
        details["close_message_kind"] = _server_message_kind(close_reason)
    # 예외 객체의 고정 HTTP 상태만 가져오며 URL·헤더·본문·오류 문구는 보관하지 않는다.
    for owner, field in ((exc, "http_status"), (getattr(exc, "response", None), "status_code"),
                         (exc, "code")):
        status = getattr(owner, field, None)
        if type(status) is int and 100 <= status <= 599:
            details["http_status"] = status
            break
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


_AUTH_CODE_FIELDS = ("errorCode", "error_code", "msg_cd", "err_cd", "rt_cd", "code")
_AUTH_CODE_PATTERN = re.compile(r"(?:(?:EAU|EGW|ETR|ERC|ESTAT)[0-9]{3}|EG[0-9]{3}|EST[0-9]{2}|EMG_[0-9]{3}|[0-9]{5})\Z")
_AUTH_ERROR_ENUMS = frozenset({"invalid_token", "invalid_client", "invalid_grant",
                              "insufficient_scope", "unauthorized", "too_many_requests"})


def _auth_response_codes(response, secrets):
    """인증 응답에서 허용한 오류 코드만 남기고 임의 문자열과 인증값은 버린다."""
    codes = {}
    groups = [("", response)]
    if isinstance(response.get("error"), dict):
        groups.append(("error.", response["error"]))
    elif isinstance(response.get("error"), str) and response["error"] in _AUTH_ERROR_ENUMS:
        if response["error"] not in secrets:
            codes["error"] = response["error"]
    for prefix, group in groups:
        for key in _AUTH_CODE_FIELDS:
            value = group.get(key)
            if type(value) is int:
                value = str(value)
            if isinstance(value, str) and _AUTH_CODE_PATTERN.fullmatch(value) and value not in secrets:
                codes[prefix + key] = value
    return codes


def _normalized_token(value):
    if not isinstance(value, str) or "\r" in value or "\n" in value:
        raise ValueError("invalid_token_format")
    value = value.strip()
    if value.lower().startswith("bearer "):
        value = value[7:].strip()
    if (not value or value.lower() == "bearer" or not value.isascii()
            or any(ord(char) < 33 or ord(char) == 127 for char in value)):
        raise ValueError("invalid_token_format")
    return value


class DemoSessionProvider:
    """REST·WS가 접근토큰을 공유하고 WS 접속키는 매번 새로 발급한다.

    APP 토큰은 프로세스 메모리에만 보관한다. expires_in이 있으면 만료 전에
    갱신하고, 없으면 임의 만료시간을 가정하지 않는다. 인증 요청은 호출당
    한 번뿐이며 자체 재시도는 없다. 직접 제공한 NH_ACCESS_TOKEN은 자동 갱신하지 않는다.
    """

    def __init__(self, environ=None, transport=None, *, monotonic=None, clock=None):
        self.environ = os.environ if environ is None else environ
        self.transport = transport or self._http
        self.monotonic = monotonic or time.monotonic
        self.clock = clock or (lambda: datetime.now(KST))
        self._cached_token = None
        self._token_expires_at = None
        self._effective_expiry = None
        self._authentication_metadata = {"source": None, "token_obtained": False}

    def _now(self):
        current = self.clock()
        if not isinstance(current, datetime) or current.tzinfo is None or current.utcoffset() is None:
            raise StreamConnectionError("인증 만료 검사에는 시간대가 있는 현재 시각이 필요합니다.")
        return current.astimezone(KST)

    @property
    def authentication_metadata(self):
        """공개 가능한 발급 상태만 복사한다. 토큰·키·응답 원문은 포함하지 않는다."""
        result = dict(self._authentication_metadata)
        if "codes" in result:
            result["codes"] = dict(result["codes"])
        if self._effective_expiry is not None:
            result["expired"] = self._now() >= self._effective_expiry
        return result

    def _new_authentication_metadata(self, source):
        self._effective_expiry = None
        self._authentication_metadata = {
            "source": source, "token_obtained": False, "token_type_valid": None,
            "scope_is_demo": None, "expires_at": None, "expires_in_seconds": None,
            "effective_expires_at": None, "expiry_basis": "none", "expired": None,
            "codes": {}, "validation_error": None,
        }

    def _reject_issued_response(self, reason):
        self._authentication_metadata["validation_error"] = reason
        raise StreamConnectionError("국내 모의 접근토큰 발급 응답 검증에 실패했습니다.")

    def _accept_issued_token(self, response, started, started_at):
        meta = self._authentication_metadata
        if not isinstance(response, dict):
            self._reject_issued_response("invalid_response_structure")
        value = response.get("access_token")
        meta["token_obtained"] = isinstance(value, str) and bool(value.strip())
        private = {item for item in (value, self.environ.get("NH_APP_KEY"), self.environ.get("NH_APP_SECRET"))
                   if isinstance(item, str) and item}
        try:
            private.add(_normalized_token(value))
        except ValueError:
            pass
        meta["codes"] = _auth_response_codes(response, private)
        for key in _AUTH_CODE_FIELDS:
            if key not in response:
                continue
            code = response[key]
            if code is None or code == "":
                continue
            text = str(code).strip()
            if text != "EGW002" and not (text and set(text) == {"0"}):
                self._reject_issued_response("business_error")
        if response.get("error") or response.get("errors"):
            self._reject_issued_response("business_error")
        try:
            token = _normalized_token(value)
        except ValueError:
            self._reject_issued_response("invalid_token_format")
        if "token_type" in response:
            kind = response["token_type"]
            meta["token_type_valid"] = isinstance(kind, str) and kind.strip().lower() == "bearer"
            if not meta["token_type_valid"]:
                self._reject_issued_response("invalid_token_type")
        if "scopes" in response:
            scope = response["scopes"]
            meta["scope_is_demo"] = isinstance(scope, str) and scope.strip().upper() == "S"
            if not meta["scope_is_demo"]:
                self._reject_issued_response("non_demo_scope")
        expiry_values = []
        if "expires_at" in response:
            raw = response["expires_at"]
            parsed = None
            if isinstance(raw, str):
                for fmt in ("%Y-%m-%d %H:%M:%S", "%Y%m%d%H%M%S"):
                    try:
                        parsed = datetime.strptime(raw.strip(), fmt)
                        break
                    except ValueError:
                        pass
                if parsed is None:
                    try:
                        parsed = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
                    except ValueError:
                        pass
            if parsed is None:
                self._reject_issued_response("invalid_expires_at")
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=KST)
                meta["expires_at_timezone_assumption"] = "KST"
            parsed = parsed.astimezone(KST)
            meta["expires_at"] = parsed.isoformat()
            expiry_values.append(parsed)
            meta["expiry_basis"] = "expires_at"
        if "expires_in" in response:
            raw = response["expires_in"]
            try:
                lifetime = float(raw) if not isinstance(raw, bool) else 0.0
            except (TypeError, ValueError, OverflowError):
                lifetime = 0.0
            if not math.isfinite(lifetime) or lifetime <= 0:
                self._reject_issued_response("invalid_expires_in")
            try:
                relative_expiry = started_at + timedelta(seconds=lifetime)
            except OverflowError:
                self._reject_issued_response("invalid_expires_in")
            meta["expires_in_seconds"] = lifetime
            expiry_values.append(relative_expiry)
            meta["expiry_basis"] = ("earlier_of_expires_at_and_expires_in"
                                    if meta["expires_at"] is not None else "expires_in")
        if expiry_values:
            self._effective_expiry = min(expiry_values)
            meta["effective_expires_at"] = self._effective_expiry.isoformat()
            meta["expired"] = self._now() >= self._effective_expiry
            if meta["expired"]:
                self._reject_issued_response("expired_token_response")
            lifetime = (self._effective_expiry - started_at).total_seconds()
            # API가 최초 총수명 expires_in을 반복해도 더 이른 절대 만료시각을 따른다.
            self._token_expires_at = started + lifetime - min(30.0, lifetime * 0.1)
        self._cached_token = token
        return token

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
            status = exc.code
            # 공통 판독기는 본문 크기를 제한하고 인증값·원문을 버린 뒤 응답을 닫는다.
            from .diagnostics import _http_error_codes
            extracted = _http_error_codes(exc, req)
            codes = {field.removeprefix("error."): value for field, value in extracted.items()}
            limited = status == 429 or any(value in {"EGW020", "EGW036", "EGW037"} for value in codes.values())
            raise StreamConnectionError(f"모의 인증 API HTTP 오류: {status}",
                                        reason="request_limit_exceeded" if limited else "authentication_failed",
                                        http_status=status, codes=codes) from None
        except error.URLError as exc:
            cause = exc.reason
            reason = ("dns_error" if isinstance(cause, socket.gaierror) else
                      "connection_timeout" if isinstance(cause, TimeoutError) else
                      "tls_error" if isinstance(cause, ssl.SSLError) else "network_error")
            raise StreamConnectionError("모의 인증 API에 연결하지 못했습니다.", reason=reason) from None
        except TimeoutError:
            raise StreamConnectionError("모의 인증 API 응답 시간이 초과됐습니다.", reason="connection_timeout") from None
        except ssl.SSLError:
            raise StreamConnectionError("모의 인증 API 보안 연결에 실패했습니다.", reason="tls_error") from None
        except OSError:
            raise StreamConnectionError("모의 인증 API에 연결하지 못했습니다.", reason="network_error") from None
        except (ValueError, UnicodeError):
            raise StreamConnectionError("모의 인증 API 응답을 확인할 수 없습니다.", reason="authentication_failed") from None

    def get_access_token(self, *, force_refresh=False):
        """토큰만 반환한다. 과거분봉 조회에 불필요한 일회용 WS 키를 만들지 않는다."""
        env = self.environ
        if str(env.get("NH_ENV", "DEMO")).upper() != "DEMO":
            raise StreamConnectionError("live는 국내 모의 환경만 지원합니다. NH_ENV=DEMO를 사용하세요.")
        supplied = env.get("NH_ACCESS_TOKEN", "")
        if isinstance(supplied, str) and not supplied.strip() and "\r" not in supplied and "\n" not in supplied:
            supplied = ""
        if supplied:
            self._new_authentication_metadata("explicit")
            try:
                token = _normalized_token(supplied)
            except ValueError:
                self._authentication_metadata["validation_error"] = "invalid_token_format"
                raise StreamConnectionError("직접 제공한 NH_ACCESS_TOKEN의 형식이 올바르지 않습니다.") from None
            self._authentication_metadata["token_obtained"] = True
            if force_refresh:
                raise StreamConnectionError("직접 제공한 NH_ACCESS_TOKEN은 새 값으로 갱신해야 합니다.")
            return token
        now = self.monotonic()
        if (not force_refresh and self._cached_token is not None
                and (self._token_expires_at is None or now < self._token_expires_at)
                and (self._effective_expiry is None or self._now() < self._effective_expiry)):
            return self._cached_token
        # 갱신이 실패해도 만료된 토큰으로 되돌아가지 않는다.
        self._cached_token, self._token_expires_at = None, None
        self._new_authentication_metadata("issued")
        key, secret = env.get("NH_APP_KEY"), env.get("NH_APP_SECRET")
        if not key or not secret:
            raise StreamConnectionError("국내 모의 NH_APP_KEY·NH_APP_SECRET 또는 NH_ACCESS_TOKEN이 필요합니다.")
        started_at = self._now()
        response = self.transport("POST", "/auth-service/v1/token", {
            "grant_type": "client_credentials", "appkey": key, "appsecret": secret,
        })
        return self._accept_issued_token(response, now, started_at)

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
                                reason = "subscription_rejected" if initialized else "session_init_failed"
                                raise StreamConnectionError("웹소켓 초기화 또는 구독이 거부됐습니다.", reason=reason,
                                                            codes=_safe_ws_error_codes(message),
                                                            response_diagnostics=_response_diagnostics(message))
                            if not initialized:
                                if code != "INIT" or message.get("msg") != "INIT_SUCCESS":
                                    raise StreamConnectionError("웹소켓 세션 초기화에 실패했습니다.", reason="session_init_failed",
                                                                codes=_safe_ws_error_codes(message),
                                                                response_diagnostics=_response_diagnostics(message))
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
            # 종료 알림이 실제 연결 실패 원인을 덮어쓰지 않게 한다.
            if not self.disconnect_details or self.disconnect_details.get("reason") == "stream_stopped":
                self.disconnect_details = {"reason": "stream_stopped"}
            on_disconnect(self.clock(), "stream_stopped")
        return {"received_market_messages": self.received_market_messages, "orders_sent": 0}
