"""국내 모의계좌 어댑터. 인증·조회와 명시적으로 켠 주문만 허용한다.

2주차에서 검증한 잔고/체결 응답 파서를 재사용한다. 2주차 실행 설정이나
스케줄러는 호출하지 않으며 토큰·원문 응답을 기록하지 않는다. 요청은 각각
한 번만 전송한다. 주문 응답이 불명확하면 자동 재전송하지 않는다.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
import importlib.util
import json
import math
from pathlib import Path
import socket
import ssl
import sys
import threading
import time
from urllib import error, request

from .environment import load_live_environment
from .diagnostics import DiagnosticFailure, ReadOnlyHTTP, ERROR_CODE_FIELDS, ERROR_CODE_PATTERN, OAUTH_ERRORS
from .models import KST
from .nh_websocket import DEMO_HTTP, DemoSessionProvider


def _load_parser():
    name = "_nh_week04_account_parser"
    if name not in sys.modules:
        path = Path(__file__).resolve().parents[2] / "shared" / "account_parser.py"
        spec = importlib.util.spec_from_file_location(name, path)
        if spec is None or spec.loader is None:
            raise RuntimeError("검증된 계좌 응답 파서를 찾을 수 없습니다.")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        try:
            spec.loader.exec_module(module)
        except BaseException:
            sys.modules.pop(name, None)
            raise
    return sys.modules[name]


_legacy = _load_parser()
PATHS = {name: "/trade/v1/domestic/" + name for name in (
    "open-interest", "order-history", "orderable-quantity", "deposit", "price", "order", "cancel")}
MUTATIONS = frozenset({"order", "cancel"})
ERROR_REASONS = frozenset({
    "authentication_failed", "request_preparation_failed", "response_unconfirmed",
    "account_response_failed", "response_too_large", "invalid_json", "invalid_status",
    "account_page_schema", "account_page_count", "account_page_rows", "account_cursor_cycle",
    "account_page_limit", "position_schema_invalid", "order_schema_invalid",
    "orderable_schema_invalid", "price_symbol_invalid", "price_symbol_mismatch", "price_invalid",
    "deposit_amount_invalid", "deposit_amounts_missing", "clock_timezone_missing",
    "account_rate_limited",
})
TRANSPORT_REASONS = frozenset({"dns_error", "timeout", "tls_error", "network_error",
    "http_error", "redirect_refused", "invalid_json", "invalid_response_structure", "response_too_large"})


def _safe_codes(body, secrets=()):
    if not isinstance(body, dict):
        return {}
    result = {}
    groups = [("", body)]
    if isinstance(body.get("error"), dict):
        groups.append(("error.", body["error"]))
    elif isinstance(body.get("error"), str) and body["error"] in OAUTH_ERRORS and body["error"] not in secrets:
        result["error"] = body["error"]
    for prefix, group in groups:
        for key in ERROR_CODE_FIELDS:
            value = group.get(key)
            if type(value) is int:
                value = str(value)
            if isinstance(value, str) and ERROR_CODE_PATTERN.fullmatch(value) and value not in secrets:
                result[prefix + key] = value
    return result


def _response_schema(body):
    """명세 필드의 자료형만 남긴다. 응답 값·계좌번호·연속조회 키는 기록하지 않는다."""
    def kind(value):
        return "null" if value is None else type(value).__name__
    if not isinstance(body, dict):
        return {"body_type": kind(body)}
    fields = ("nrec", "nxt_key", "Occurs1", "sym_exch", "last_pric", "ord_psb_qty")
    result = {key: kind(body[key]) if key in body else "missing" for key in fields}
    if isinstance(body.get("Occurs1"), list):
        result["rows_count"] = len(body["Occurs1"])
    return result


def _request_auth(req):
    """전송 직전 요청 객체만 관측한다. 서버 수신 여부나 인증값은 기록하지 않는다."""
    authorization = req.get_header("Authorization")
    parts = authorization.split() if isinstance(authorization, str) else []
    bearer = bool(len(parts) >= 2 and parts[0].lower() == "bearer" and parts[1])
    return {"scope": "client_request_before_open",
            "authorization_header_present": bool(authorization),
            "bearer_token_present": bearer,
            "single_bearer_prefix": bool(bearer and len(parts) == 2 and parts[1].lower() != "bearer")}


def _error_message_kind(body):
    """서버 오류 문구는 고정 분류로만 남기며, 원문은 반환하지 않는다."""
    if not isinstance(body, dict):
        return "absent"
    groups = [body]
    if isinstance(body.get("error"), dict):
        groups.append(body["error"])
    messages = [group[key].lower() for group in groups for key in ("errorMessage", "message", "msg1")
                if isinstance(group.get(key), str) and group[key]]
    if not messages:
        return "absent"
    for message in messages:
        if (("authorization" in message or "접근토큰" in message or "접근 토큰" in message)
                and ("missing" in message or "누락" in message)):
            return "authorization_missing"
        if (("token" in message and "invalid" in message)
                or ("토큰" in message and ("무효" in message or "유효하지" in message))):
            return "invalid_token"
    return "other"


class BrokerError(RuntimeError):
    """예외 메시지는 고정된 오류 분류만 포함한다."""


class BrokerRateLimited(BrokerError):
    """조회만 지연 후 다시 시도할 수 있다. 주문 전송의 재시도 신호가 아니다."""

    retryable = True

    def __init__(self, retry_after_seconds=5.0, *, http_status=429, api=None):
        super().__init__("account_rate_limited")
        value = float(retry_after_seconds)
        self.retry_after_seconds = value if math.isfinite(value) and value > 0 else 5.0
        self.http_status = http_status
        self.api = api


def _retry_after_seconds(value, now):
    """Retry-After 원문 대신 유효한 대기 시간만 반환한다."""
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        return None
    try:
        seconds = float(value.strip())
    except ValueError:
        try:
            stamp = parsedate_to_datetime(value.strip())
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            seconds = (stamp-now).total_seconds()
        except (ValueError, TypeError, OverflowError):
            return None
    return max(1.0, seconds) if math.isfinite(seconds) and seconds >= 0 else None


class BrokerNotSent(BrokerError):
    outcome = "not_sent"


class BrokerRejected(BrokerError):
    rejected = True
    outcome = "rejected"


class UnknownOrderOutcome(BrokerError):
    outcome = "unknown"


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _ParserLog:
    secrets = ()

    def __init__(self, emit):
        self._emit = emit

    def emit(self, event, **values):
        # 파서의 원문 값/오류 문장 대신 정해진 분류만 전달한다.
        if event == "price_validation_error":
            self._emit({"status": "broker_price_unverified", "api": values.get("api")})


class DemoPairBroker(_legacy.DemoBroker):
    """조회 기본, 국내 모의 고정. executor의 별도 주문 전 검사를 대체하지 않는다."""

    environment = "DEMO"

    def __init__(self, *, env_file=None, credentials=None, session_provider=None,
                 transport=None, orders_enabled=False, timeout=10,
                 max_order_quantity=100, emit=None, clock=None,
                 min_request_interval=1.0, sleep=time.sleep, monotonic=time.monotonic):
        if type(orders_enabled) is not bool:
            raise ValueError("orders_enabled는 bool 값이어야 합니다.")
        if type(max_order_quantity) is not int or not 1 <= max_order_quantity <= 10000:
            raise ValueError("계약당 주문 상한은 1~10000 정수입니다.")
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or not 0 < timeout <= 10:
            raise ValueError("요청 제한시간은 0초 초과 10초 이하입니다.")
        if not isinstance(min_request_interval, (int, float)) or isinstance(min_request_interval, bool) or not math.isfinite(min_request_interval) or not 0 <= min_request_interval <= 5:
            raise ValueError("조회 간격 범위 오류")
        if credentials is not None and env_file is not None:
            raise ValueError("인증 설정 출처를 하나만 지정하세요.")
        if credentials is None and session_provider is None:
            credentials = load_live_environment(Path(__file__).resolve().parents[3] / ".env", env_file=env_file)
        if credentials is None:
            credentials = getattr(session_provider, "environ", {})
        if str(credentials.get("NH_ENV", "DEMO")).strip().upper() != "DEMO":
            raise ValueError("국내 모의 환경 DEMO만 사용할 수 있습니다.")
        provider_env = getattr(session_provider, "environ", {}) if session_provider else {}
        if str(provider_env.get("NH_ENV", "DEMO")).strip().upper() != "DEMO":
            raise ValueError("국내 모의 인증 제공자가 필요합니다.")
        self.provider = session_provider or DemoSessionProvider(
            environ=dict(credentials), transport=ReadOnlyHTTP(timeout=timeout).auth)
        self._secrets = {value for key in ("NH_APP_KEY", "NH_APP_SECRET", "NH_ACCESS_TOKEN")
                         if isinstance(value := credentials.get(key), str) and value}
        self.transport = transport or self._http
        self.orders_enabled = orders_enabled
        self.before_order_send = None
        self.max_order_quantity = max_order_quantity
        self.timeout = float(timeout)
        self.emit = emit or (lambda event: None)
        self.log = _ParserLog(self._emit_status)
        self.now = clock or (lambda: datetime.now(KST))
        self.sleep, self.monotonic = sleep, monotonic
        self.min_request_interval = float(min_request_interval)
        self._last_request_started = None
        self._read_cooldown_until = 0.0
        self._last_attempted_token = None
        self.auth_control = {"status": "not_checked"}
        self._mutation_lock = threading.Lock()
        self._request_lock = threading.RLock()
        self.requests_attempted = self.orders_sent = self.cancels_sent = 0
        self.last_request = {}
        self.preflight_stages = []
        self.token_obtained = False
        self.authentication_succeeded = False
        self.order_day = self._now().date()

    def _now(self):
        current = self.now()
        if not isinstance(current, datetime) or current.tzinfo is None or current.utcoffset() is None:
            raise BrokerNotSent("clock_timezone_missing")
        return current.astimezone(KST)

    def _emit_status(self, event):
        """화면·큐 출력 실패가 요청 결과나 주문 확정 상태를 바꾸지 않게 한다."""
        try:
            self.emit(event)
        except Exception:
            pass

    def _emit_request_failure(self, name, reason, *, request_attempted):
        event = {"status": "broker_request_failed", "api": name, "reason": reason,
                 "request_attempted": request_attempted,
                 "orders_sent": self.orders_sent, "cancels_sent": self.cancels_sent}
        status = self.last_request.get("http_status")
        if type(status) is int and 100 <= status <= 599:
            event["http_status"] = status
        codes = self.last_request.get("codes")
        if isinstance(codes, dict):
            # 전송 실패 진단도 정해진 코드 형식만 화면 이벤트에 전달한다.
            allowed = set(ERROR_CODE_FIELDS) | {"error." + key for key in ERROR_CODE_FIELDS}
            event["codes"] = {key: value for key, value in codes.items()
                              if key in allowed and isinstance(value, str)
                              and ERROR_CODE_PATTERN.fullmatch(value) and value not in self._secrets}
            oauth = codes.get("error")
            if isinstance(oauth, str) and oauth in OAUTH_ERRORS and oauth not in self._secrets:
                event["codes"]["error"] = oauth
        category = self.last_request.get("transport_reason")
        if category in TRANSPORT_REASONS or category == "transport_error":
            event["transport_reason"] = category
        self._emit_status(event)

    def connect(self):
        try:
            token = self.provider.get_access_token()
            if not isinstance(token, str) or not token or "\r" in token or "\n" in token:
                raise ValueError("invalid_token")
            self._secrets.add(token)
        except Exception as exc:
            self.last_request = {"api": "access_token"}
            self._record_transport_failure(exc)
            self._emit_request_failure("access_token", "authentication_failed", request_attempted=False)
            raise BrokerError("authentication_failed") from None
        self.token_obtained = True
        self._emit_status({"status": "broker_token_obtained", "environment": "DEMO"})
        return self

    def _http(self, path, payload, authorization=None):
        if path not in PATHS.values() or not authorization:
            raise BrokerNotSent("invalid_transport_request")
        req = request.Request(DEMO_HTTP + path, data=json.dumps(payload, allow_nan=False).encode(),
                              headers={"Authorization": authorization, "Content-Type": "application/json",
                                       "Accept": "application/json"}, method="POST")
        self.last_request["request_auth"] = _request_auth(req)
        opener = request.build_opener(_NoRedirect(), request.HTTPSHandler(context=ssl.create_default_context()))
        try:
            response = opener.open(req, timeout=self.timeout)
        except error.HTTPError as exc:
            response = exc
        with response:
            status = response.getcode()
            self.last_request["http_status"] = status
            headers = getattr(response, "headers", None)
            delay = _retry_after_seconds(headers.get("Retry-After") if headers is not None else None,
                                         self._now())
            if delay is not None:
                self.last_request["retry_after_seconds"] = delay
            raw = response.read(2_000_001)
        if len(raw) > 2_000_000:
            raise BrokerError("response_too_large")
        def invalid_number(_):
            raise ValueError("nonfinite_json")
        try:
            body = json.loads(raw.decode("utf-8-sig"), parse_constant=invalid_number)
        except (ValueError, UnicodeError):
            raise BrokerError("invalid_json") from None
        return status, body

    def _record_transport_failure(self, exc):
        cause = exc.reason if isinstance(exc, error.URLError) else exc
        if isinstance(exc, DiagnosticFailure):
            category = exc.category if exc.category in TRANSPORT_REASONS else "transport_error"
            if type(exc.http_status) is int and 100 <= exc.http_status <= 599:
                self.last_request["http_status"] = exc.http_status
            # DiagnosticFailure의 codes는 이미 원문과 인증값을 제거한 코드이다.
            self.last_request["codes"] = {key: value for key, value in exc.codes.items()
                                           if value not in self._secrets}
        elif isinstance(cause, socket.gaierror):
            category = "dns_error"
        elif isinstance(cause, TimeoutError):
            category = "timeout"
        elif isinstance(cause, ssl.SSLError):
            category = "tls_error"
        elif isinstance(cause, OSError):
            category = "network_error"
        elif isinstance(exc, BrokerError) and str(exc) in TRANSPORT_REASONS:
            category = str(exc)
        else:
            category = "transport_error"
        self.last_request["transport_reason"] = category

    def failure_report(self, exc):
        failed = next((row["stage"] for row in self.preflight_stages if row["status"] == "failed"), None)
        return {"error_type": type(exc).__name__,
                "reason": str(exc) if isinstance(exc, BrokerError) and str(exc) in ERROR_REASONS else "unexpected_error",
                "authentication_succeeded": self.authentication_succeeded,
                "token_obtained": self.token_obtained,
                "account_queries_succeeded": False, "failed_stage": failed,
                "stages": self.preflight_stages, "last_request": self.last_request,
                "auth_control": self.auth_control,
                "requests_attempted": self.requests_attempted,
                "orders_sent": self.orders_sent, "cancels_sent": self.cancels_sent}

    def _validate_mutation(self, name, payload):
        if not self.orders_enabled:
            raise BrokerNotSent("orders_disabled")
        allowed = {"sym", "trd_div", "ord_qty", "ord_tp_cd", "ord_pric", "exec_cnd_cd"} if name == "order" else {"sym", "trd_div", "ord_qty", "org_ord_no"}
        if set(payload) != allowed or payload.get("trd_div") not in {"1", "2"}:
            raise BrokerNotSent("invalid_order_parameters")
        try:
            quantity = _legacy.count(payload.get("ord_qty"))
            _legacy.symbol_text(payload.get("sym"))
            if name == "cancel":
                _legacy.identifier(payload.get("org_ord_no"))
        except _legacy.BrokerError:
            raise BrokerNotSent("invalid_order_parameters") from None
        if not 1 <= quantity <= self.max_order_quantity or payload["ord_qty"] != str(quantity):
            raise BrokerNotSent("order_quantity_limit")
        if name == "order" and (payload["ord_tp_cd"], payload["ord_pric"], payload["exec_cnd_cd"]) != ("2", "0", "1"):
            raise BrokerNotSent("market_fas_only")
        self._check_mutation_clock()

    def _check_mutation_clock(self):
        current = self._now()
        if current.date() != self.order_day or current.weekday() >= 5:
            raise BrokerNotSent("trading_day_changed_or_weekend")
        if not "090000" <= current.strftime("%H%M%S") < "153500":
            raise BrokerNotSent("outside_order_window")

    def request(self, name, payload):
        if name not in PATHS:
            raise BrokerNotSent("endpoint_not_allowed")
        mutation = name in MUTATIONS
        acquired = False
        request_locked = False
        if mutation:
            self._validate_mutation(name, payload)
            acquired = self._mutation_lock.acquire(blocking=False)
            if not acquired:
                raise BrokerNotSent("concurrent_order_request")
        try:
            self._request_lock.acquire()
            request_locked = True
            if not mutation:
                remaining = self._read_cooldown_until - self.monotonic()
                if remaining > 0:
                    raise BrokerRateLimited(remaining, api=name)
            try:
                token = self.provider.get_access_token()
                if not isinstance(token, str) or not token or "\r" in token or "\n" in token:
                    raise ValueError("invalid_token")
                self._secrets.add(token)
                self.token_obtained = True
                if self._last_request_started is not None:
                    wait = self.min_request_interval - (self.monotonic() - self._last_request_started)
                    if wait > 0:
                        self.sleep(wait)
                if mutation:
                    self._check_mutation_clock()
                stamp = self._now().isoformat()
                self._emit_status({"status": "broker_request", "api": name, "observed_at": stamp})
            except BrokerNotSent:
                raise
            except Exception as exc:
                self.last_request = {"api": name}
                self._record_transport_failure(exc)
                self._emit_request_failure(name, "request_preparation_failed", request_attempted=False)
                raise (BrokerNotSent if mutation else BrokerError)("request_preparation_failed") from None
            self.last_request = {"api": name, "sent_at": stamp, "received_at": None,
                                 "same_token_as_previous_request": (
                                     None if self._last_attempted_token is None else token == self._last_attempted_token)}
            # 인증 갱신·요청 간격 대기·로그 저장 중 바뀐 신호를 최종 확인한다.
            # 이 지점 이후에는 토큰 발급, 대기, 로그 I/O를 수행하지 않는다.
            if mutation:
                self._check_mutation_clock()
            if name == "order" and self.before_order_send is not None:
                try:
                    allowed = self.before_order_send()
                except (Exception, KeyboardInterrupt):
                    raise BrokerNotSent("final_order_guard_blocked") from None
                if allowed is False:
                    raise BrokerNotSent("final_order_guard_blocked")
            self.requests_attempted += 1
            self.orders_sent += int(name == "order")
            self.cancels_sent += int(name == "cancel")
            self._last_request_started = started = self.monotonic()
            self._last_attempted_token = token
            try:
                status, body = self.transport(PATHS[name], payload, "Bearer " + token)
                if type(status) is not int:
                    raise ValueError("invalid_status")
                self.last_request.update(http_status=status, codes=_safe_codes(body, self._secrets),
                                         error_message_kind=_error_message_kind(body),
                                         response_schema=_response_schema(body), received_at=self._now().isoformat(),
                                         elapsed_ms=round((self.monotonic() - started) * 1000, 3))
                self._emit_status({"status": "broker_response", "api": name, "http_status": status,
                                   "codes": dict(self.last_request["codes"]),
                                   "error_message_kind": self.last_request["error_message_kind"],
                                    "request_succeeded": (_legacy.succeeded(status, body) and status != 429 and
                                                          "EGW020" not in self.last_request["codes"].values()),
                                   "orders_sent": self.orders_sent, "cancels_sent": self.cancels_sent,
                                   "elapsed_ms": self.last_request["elapsed_ms"]})
            except (Exception, KeyboardInterrupt) as exc:
                self._record_transport_failure(exc)
                if not mutation and self.last_request.get("http_status") == 429:
                    self._emit_request_failure(name, "account_rate_limited", request_attempted=True)
                    raise self._rate_limited(name) from None
                self._emit_request_failure(name, "response_unconfirmed", request_attempted=True)
                raise (UnknownOrderOutcome if mutation else BrokerError)("response_unconfirmed") from None
            rate_limited = status == 429 or "EGW020" in self.last_request.get("codes", {}).values()
            if not _legacy.succeeded(status, body) or rate_limited:
                if status in (401, 403):
                    self.authentication_succeeded = False
                business_error = isinstance(body, dict) and any(str(body.get(k) or "").strip().strip("0") for k in ("errorCode", "msg_cd"))
                if mutation:
                    kind = BrokerRejected if 200 <= status < 300 and business_error else UnknownOrderOutcome
                    raise kind("business_rejection" if kind is BrokerRejected else "response_unconfirmed")
                if rate_limited:
                    raise self._rate_limited(name)
                exc = BrokerError("account_response_failed")
                exc.http_status = status
                raise exc
            self.authentication_succeeded = True
            return body
        finally:
            if request_locked:
                self._request_lock.release()
            if acquired:
                self._mutation_lock.release()

    def _rate_limited(self, name):
        delay = self.last_request.get("retry_after_seconds", 5.0)
        if isinstance(delay, bool) or not isinstance(delay, (int, float)) or not math.isfinite(delay) or delay <= 0:
            delay = 5.0
        self._read_cooldown_until = max(self._read_cooldown_until, self.monotonic() + delay)
        self.last_request["retry_after_seconds"] = delay
        return BrokerRateLimited(delay, http_status=self.last_request.get("http_status", 429), api=name)

    def probe_failed_authorization(self):
        """check-account 전용: 실패한 토큰으로 잔고 첫 페이지만 한 번 대조한다."""
        if self.auth_control["status"] != "not_checked":
            return self.auth_control
        failed = self.last_request
        eligible = (not self.orders_enabled and failed.get("api") == "order-history"
                    and failed.get("http_status") == 401
                    and "EGW023" in failed.get("codes", {}).values()
                    and any(row.get("stage") == "open-interest" and row.get("status") == "ok"
                            for row in self.preflight_stages)
                    and any(row.get("stage") == "order-history" and row.get("status") == "failed"
                            for row in self.preflight_stages)
                    and isinstance(self._last_attempted_token, str) and bool(self._last_attempted_token))
        if not eligible:
            self.auth_control = {"status": "skipped"}
            return self.auth_control
        # 인증 제공자를 다시 호출하지 않고 실패 요청의 토큰을 메모리 안에서만 고정한다.
        token = self._last_attempted_token
        control = {"status": "failed", "api": "open-interest", "same_token_as_failed_request": True}
        self.auth_control = control
        self.last_request = control
        try:
            if self._last_request_started is not None:
                wait = self.min_request_interval - (self.monotonic() - self._last_request_started)
                if wait > 0:
                    self.sleep(wait)
            control["sent_at"] = self._now().isoformat()
            self.requests_attempted += 1
            self._last_request_started = started = self.monotonic()
            status, body = self.transport(PATHS["open-interest"], {"nxt_key": ""}, "Bearer " + token)
            if type(status) is not int:
                raise ValueError("invalid_status")
            control.update(http_status=status, codes=_safe_codes(body, self._secrets),
                           error_message_kind=_error_message_kind(body), response_schema=_response_schema(body),
                           received_at=self._now().isoformat(),
                           elapsed_ms=round((self.monotonic() - started) * 1000, 3))
            if 200 <= status < 300 and _legacy.succeeded(status, body):
                control["status"] = "ok"
        except Exception as exc:
            self._record_transport_failure(exc)
        finally:
            self.last_request = failed
        return control

    def _rows(self, name, payload):
        rows, seen, cursor = [], set(), ""
        for _ in range(20):
            body = self.request(name, {**payload, "nxt_key": cursor})
            if "nrec" not in body or not isinstance(body.get("nxt_key"), str):
                raise BrokerError("account_page_schema")
            try:
                n = _legacy.count(body["nrec"])
            except _legacy.BrokerError:
                raise BrokerError("account_page_count") from None
            part = body.get("Occurs1", [] if n == 0 else None)
            if not isinstance(part, list) or len(part) != n or not all(isinstance(row, dict) for row in part):
                raise BrokerError("account_page_rows")
            rows.extend(part)
            cursor = body["nxt_key"].strip()
            if not cursor:
                return rows
            if cursor in seen:
                raise BrokerError("account_cursor_cycle")
            seen.add(cursor)
        raise BrokerError("account_page_limit")

    def positions(self):
        try:
            rows = super().positions()
        except _legacy.BrokerError:
            raise BrokerError("position_schema_invalid") from None
        keep = ("symbol", "side", "quantity", "closable", "avg_price", "avg_price_status")
        return [{key: row.get(key) for key in keep} for row in rows]

    def orders(self):
        try:
            rows = super().orders()
        except _legacy.BrokerError:
            raise BrokerError("order_schema_invalid") from None
        keep = ("id", "symbol", "side", "quantity", "filled", "remaining", "cancelled", "status",
                "kind", "date", "avg_price", "original_id", "fill_price", "price_source",
                "exchange_received_time", "exchange_filled_time", "average_field_usage")
        return [{key: row.get(key) for key in keep} for row in rows]

    def _ack(self, body):
        try:
            return {"id": _legacy.identifier(body.get("ord_no")), **self.last_request}
        except _legacy.BrokerError:
            raise UnknownOrderOutcome("order_id_unconfirmed") from None

    def send_order(self, symbol, side, quantity=1):
        try:
            return super().send_order(symbol, side, quantity)
        except _legacy.BrokerError:
            raise BrokerNotSent("invalid_order_parameters") from None

    def cancel_order(self, order):
        try:
            return super().cancel_order(order)
        except _legacy.BrokerError:
            raise BrokerNotSent("invalid_cancel_parameters") from None

    def orderable(self, symbol, side, price):
        try:
            return super().orderable(symbol, side, price)
        except _legacy.BrokerError:
            raise BrokerError("orderable_schema_invalid") from None

    def current_price(self, symbol):
        """주문가능수량 조회용 REST 가격. 실시간 호가 신선도 증명이 아니다."""
        try:
            symbol = _legacy.symbol_text(symbol)
        except _legacy.BrokerError:
            raise BrokerError("price_symbol_invalid") from None
        body = self.request("price", {"sym": symbol})
        if body.get("sym_exch") != symbol:
            raise BrokerError("price_symbol_mismatch")
        try:
            price = float(_legacy.positive_price(body.get("last_pric")))
        except (_legacy.BrokerError, ValueError, OverflowError):
            raise BrokerError("price_invalid") from None
        if not math.isfinite(price) or price <= 0:
            raise BrokerError("price_invalid")
        return price

    def deposit(self):
        """공식 예수금조회에서 필요한 금액만 반환. 수수료는 계좌 전체 누적값이다."""
        day = self._now().strftime("%Y%m%d")
        body = self.request("deposit", {"biz_dt": day})
        result = {"business_date": day}
        for key in ("ord_psb_tot_amt", "ord_psb_csh_amt", "fee", "nght_fee", "dps_tot_amt", "dps_csh_amt"):
            value = body.get(key)
            if value is None or value == "":
                result[key] = None
                continue
            try:
                number = Decimal(str(value))
                if isinstance(value, bool) or not number.is_finite():
                    raise InvalidOperation
            except (InvalidOperation, ValueError):
                raise BrokerError("deposit_amount_invalid") from None
            result[key] = str(number)
        if all(value is None for key, value in result.items() if key != "business_date"):
            raise BrokerError("deposit_amounts_missing")
        return result

    def account_preflight(self, instruments, *, include_deposit=True):
        """두 상품 양방향 주문가능수량·잔고·미체결 확인. 주문은 전송하지 않는다."""
        if len(instruments) != 2 or len({row["symbol"] for row in instruments}) != 2:
            raise ValueError("서로 다른 두 상품이 필요합니다.")
        self.preflight_stages = []
        self.token_obtained = False
        self.authentication_succeeded = False
        self.last_request = {}
        def check(stage, action, **context):
            item = {"stage": stage, **context, "status": "failed"}
            self.preflight_stages.append(item)
            try:
                value = action()
            finally:
                # Preserve each endpoint's safe diagnostics even if a later
                # endpoint fails. Never include payloads, headers or tokens.
                if stage != "access_token":
                    item["request"] = dict(self.last_request)
            item["status"] = "ok"
            if stage == "open-interest":
                item["open_position_count"] = sum(row["quantity"] > 0 for row in value)
            elif stage == "order-history":
                item["order_history_count"] = len(value)
                item["pending_order_count"] = sum(row["kind"] == "1" and row["remaining"] > 0 for row in value)
            return value
        check("access_token", self.connect)
        positions = check("open-interest", self.positions)
        orders = check("order-history", self.orders)
        capacities = []
        for row in instruments:
            supplied = row.get("price") is not None
            price = row["price"] if supplied else check("price", lambda: self.current_price(row["symbol"]), symbol=row["symbol"])
            for side in ("BUY", "SELL"):
                capacities.append({"symbol": row["symbol"], "side": side,
                                   "price": price, "price_source": "supplied" if supplied else "REST_snapshot",
                                   "price_freshness_verified": False,
                                   "quantity": check("orderable-quantity", lambda: self.orderable(row["symbol"], side, price),
                                                     symbol=row["symbol"], side=side)})
        pending = sum(1 for row in orders if row["kind"] == "1" and row["remaining"] > 0)
        open_positions = sum(1 for row in positions if row["quantity"] > 0)
        deposit = check("deposit", self.deposit) if include_deposit else None
        return {"environment": "DEMO", "authentication_succeeded": True,
                "token_obtained": self.token_obtained,
                "account_queries_succeeded": True, "open_position_count": open_positions,
                "order_history_count": len(orders),
                "pending_order_count": pending, "orderable": capacities,
                "account_clear": open_positions == 0 and pending == 0,
                "deposit": deposit, "stages": self.preflight_stages,
                "requests_attempted": self.requests_attempted,
                "orders_sent": self.orders_sent, "cancels_sent": self.cancels_sent,
                "notice": "연결·조회 결과이며 두 레그 동시 증거금 확보나 주문 성공을 의미하지 않습니다."}
