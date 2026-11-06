"""10년 국채선물 장마감 모멘텀 전략. 표준 라이브러리만 사용하는 단일 실행 파일.

기본 실행은 설정 미리보기입니다. --demo-orders를 지정할 때만 국내 모의계좌에
인증·조회·주문하며, 실전 서버를 지원하지 않습니다. 실행 설정은 같은 폴더의
.env에서 읽고 결과는 results, 복구 상태는 runtime/scheduled_demo에 저장합니다.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import time
import threading
from contextlib import contextmanager
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib import error, parse, request
from uuid import uuid4

WEEK_DIR = Path(__file__).resolve().parent
ENV_FILE = WEEK_DIR / ".env"
RESULT_DIR = WEEK_DIR / "results"
RUNTIME_DIR = WEEK_DIR / "runtime" / "scheduled_demo"
DEFAULT_SYMBOL = "A676C000"
DEFAULT_QUANTITY = 10


BASE_URL = "https://apidemo.futures.co.kr"


KST = timezone(timedelta(hours=9))


TOKEN_PATH = "/auth-service/v1/token"


READ_PATHS = {
    name: "/trade/v1/domestic/" + name
    for name in (
        "price-all-futures", "product-detail", "open-interest",
        "price", "price-bid", "chart-minute", "chart-daily",
    )
}


SENSITIVE_FIELD = re.compile(
    r"token|secret|app.?key|authorization|password|passwd|"
    r"acnt|acct|account|customer|cust_|계좌|성명",
    re.IGNORECASE,
)


PATHS = {name: "/trade/v1/domestic/" + name for name in (
    "price", "price-bid", "open-interest", "order-history", "orderable-quantity", "order", "cancel")}


MUTATIONS = {"order", "cancel"}


# 읽기 전용의 일시적 수신 실패에만 적용. 주문·취소·인증·업무 오류는 재전송하지 않음.
RETRYABLE_READS = {"price", "price-bid", "order-history", "open-interest"}
READ_RETRY_DELAYS = (1, 2)
ORDER_ACTION_LOCK = threading.RLock()


@dataclass(frozen=True)
class RecoveryPolicy:
    """실행 정책. 기존 두 모드는 이전 실행의 복구 호환용으로 유지합니다."""
    mode: str = "scheduled_only"
    interval_seconds: int = 30
    max_interval_seconds: int = 60
    delayed_until: str | None = None
    approval_reference: str | None = None

    def __post_init__(self):
        if self.mode not in {"scheduled_only", "bounded_delayed", "scheduled_cached_once"}:
            raise ValueError("Unknown recovery policy")
        if (type(self.interval_seconds) is not int or type(self.max_interval_seconds) is not int
                or not 30 <= self.interval_seconds <= self.max_interval_seconds <= 300):
            raise ValueError("Recovery intervals must be integers: 30 <= base <= max <= 300 seconds")
        if self.mode == "bounded_delayed":
            if (not isinstance(self.delayed_until, str)
                    or not re.fullmatch(r"15:3[0-5]", self.delayed_until)
                    or not isinstance(self.approval_reference, str)
                    or not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", self.approval_reference)):
                raise ValueError("Delayed close requires explicit until (15:30..15:35) and approval reference")
        elif self.delayed_until is not None or self.approval_reference is not None:
            raise ValueError("Delayed settings require bounded_delayed policy")

    def limit(self, plan):
        if self.mode == "scheduled_cached_once":
            return min(plan.exit + timedelta(seconds=180),
                       plan.exit.replace(hour=15, minute=35, second=0, microsecond=0))
        if self.mode == "scheduled_only":
            return plan.exit
        hour, minute = map(int, self.delayed_until.split(":"))
        end = plan.exit.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if end <= plan.exit:
            raise ValueError("Delayed close limit must be after scheduled close")
        return end


def state_digest(state):
    payload = {k: v for k, v in state.items() if k != "state_sha256"}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def verify_state_digest(state):
    expected = state.get("state_sha256")
    if (expected is not None and expected != state_digest(state)) or (
            state.get("recovery_policy") is not None and expected is None):
        raise ValueError("Saved state integrity check failed; orders blocked")


def strategy_record_path(directory, owner, plan):
    """같은 계좌·거래일·진입 시각의 중복 실행만 예약 파일로 차단합니다."""
    return Path(directory) / "strategy_days" / owner / plan.entry.strftime("%Y%m%d_A67_%H%M%S.json")


SIDE = {"BUY": "1", "SELL": "2"}


STATUS = {"1", "3", "4", "6", "8", "9"}


TERMINAL = {"completed", "no_trade", "entry_unfilled", "not_entered"}


# 모의 API 설정·조회와 전 거래일 종가 검증

def read_settings(path: Path = ENV_FILE) -> dict[str, str]:
    """단순 KEY=VALUE 형식만 읽습니다. 변수 치환이나 명령 실행은 하지 않습니다."""
    settings: dict[str, str] = {}
    if not path.is_file():
        return settings
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        settings[name.strip()] = value
    return settings


def settings_problem(settings: dict[str, str]) -> str | None:
    if settings.get("NH_ENV", "").upper() != "DEMO":
        return "NH_ENV를 DEMO로 설정해야 합니다. 실전 서버는 지원하지 않습니다."
    missing = [name for name in ("NH_APP_KEY", "NH_APP_SECRET") if not settings.get(name)]
    if missing:
        return "입력 필요: " + ", ".join(missing)
    return None


def redact(value, secrets: tuple[str, ...]):
    """공개 시세 응답에서도 인증정보와 개인 식별 필드는 제거합니다."""
    if isinstance(value, dict):
        return {
            str(key): "[제외]" if SENSITIVE_FIELD.search(str(key)) else redact(item, secrets)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact(item, secrets) for item in value]
    if isinstance(value, str):
        for secret in secrets:
            if secret:
                value = value.replace(secret, "[제외]")
    return value


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # 인증정보가 다른 주소로 전달되지 않도록 리다이렉트를 허용하지 않습니다.
        return None


def post(path: str, payload: dict, authorization: str | None = None):
    if path not in {TOKEN_PATH, *READ_PATHS.values()}:
        raise ValueError("허용된 인증·조회 경로가 아닙니다.")
    headers = {"Accept": "application/json"}
    if path == TOKEN_PATH:
        encoded = parse.urlencode(payload).encode("utf-8")
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    else:
        if not authorization:
            raise ValueError("조회용 인증정보가 없습니다.")
        encoded = json.dumps(payload).encode("utf-8")
        headers.update({"Content-Type": "application/json", "Authorization": authorization})
    req = request.Request(BASE_URL + path, data=encoded, headers=headers, method="POST")
    opener = request.build_opener(NoRedirect())
    try:
        response = opener.open(req, timeout=10)
    except error.HTTPError as exc:
        response = exc
    with response:
        return decode_http_response(response)


def response_state(http_status: int, body, *, token: bool = False) -> str:
    if not 200 <= http_status < 300 or not isinstance(body, dict) or not body:
        return "실패"
    success_codes = {"", "0"}
    if token:
        success_codes.add("EGW002")
    for field in ("errorCode", "msg_cd"):
        value = body.get(field)
        if value is not None and str(value).strip() not in success_codes:
            return "응답 코드 확인 필요"
    return "응답 수신"


def public_codes(body: dict) -> dict[str, str]:
    codes = {}
    for field in ("errorCode", "msg_cd"):
        if field in body:
            code = str(body[field])
            codes[field] = code if re.fullmatch(r"[A-Za-z0-9_-]{0,32}", code) else "[제외]"
    return codes


def diagnostic_text(value, secrets=()):
    """오류 메시지만 제한적으로 보존. 헤더·본문 전체나 식별자는 기록하지 않음."""
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return "[제외]"
    text = str(redact(str(value), tuple(secrets)))
    text = re.sub(r"https?://[^\s<>\"']+", "[주소 제외]", text, flags=re.IGNORECASE)
    # 알려진 비밀값 외에도 서버가 메시지에 덧붙인 인증·계좌 필드를 제거한다.
    label = r"(?:access[_-]?token|refresh[_-]?token|token|app[_-]?secret|secret|app[_-]?key|authorization|password|passwd|account(?:[_-]?(?:no|number))?|acnt(?:[_-]?no)?|acct(?:[_-]?no)?|계좌(?:번호)?|성명)"
    text = re.sub(label + r"[\s\"']*[:=][\s\"']*(?:Bearer\s+)?[^\s,;\"'}]+",
                  "[인증·식별정보 제외]", text, flags=re.IGNORECASE)
    text = re.sub(r"\bBearer\s+\S+", "Bearer [제외]", text, flags=re.IGNORECASE)
    text = re.sub(r"(?<!\w)[A-Za-z0-9_+/=-]{24,}(?!\w)", "[식별값 제외]", text)
    text = re.sub(r"(?<!\d)\d(?:[ -]?\d){7,}(?!\d)", "[숫자 식별값 제외]", text)
    return " ".join(text.split())[:500]


def exception_diagnostic(failure, secrets=()):
    """원래 예외 종류/원인은 남기되 임의 예외 원문에 섞인 비밀정보는 배제."""
    cause = failure.reason if isinstance(failure, error.URLError) else failure.__cause__
    def describe(exc):
        if isinstance(exc, TimeoutError):
            return "요청 제한 시간 초과"
        if isinstance(exc, ConnectionError):
            return "연결 중단 또는 재설정"
        if isinstance(exc, json.JSONDecodeError):
            return f"JSON 응답 해석 실패: line={exc.lineno}, column={exc.colno}, position={exc.pos}"
        if isinstance(exc, UnicodeError):
            return "응답 문자 디코딩 실패"
        if isinstance(exc, error.URLError):
            return "URL 전송 실패; cause_type과 오류 번호 확인"
        if isinstance(exc, OSError) and isinstance(exc.errno, int):
            return diagnostic_text(os.strerror(exc.errno), secrets)
        if isinstance(exc, BrokerError):
            return diagnostic_text(str(exc), secrets)
        if isinstance(exc, KeyboardInterrupt):
            return "사용자 중단"
        return "예외 원문 제외; 예외 종류와 오류 번호 확인"
    info = {"exception_type": type(failure).__name__, "exception_message": describe(failure),
            "cause_type": type(cause).__name__ if isinstance(cause, BaseException) else None,
            "cause_message": describe(cause) if isinstance(cause, BaseException) else None,
            "http_status": getattr(failure, "http_status", None),
            "stage": getattr(failure, "diagnostic_stage", "transport"),
            "response_request_id": getattr(failure, "response_request_id", None),
            "message_policy": "normalized_exception_text"}
    for prefix, exc in (("", failure), ("cause_", cause)):
        for field in ("errno", "winerror"):
            value = getattr(exc, field, None)
            if isinstance(value, int):
                info[prefix + field] = value
    return info


def response_diagnostic(body, secrets=()):
    if not isinstance(body, dict):
        return {}
    return {field: diagnostic_text(body[field], secrets)
            for field in ("msg_cntn", "errorMessage", "error_description", "message", "msg")
            if field in body and body[field] is not None}


def decode_http_response(response):
    """본문 수신/JSON 오류에도 HTTP 상태를 보존하며 원문 본문은 저장하지 않음."""
    status = response.code
    headers = getattr(response, "headers", None) or {}
    header_id = headers.get("x-request-id") or headers.get("x-correlation-id")
    request_id = (header_id if isinstance(header_id, str)
                  and re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", header_id) else None)
    stage = "response_read"
    try:
        raw = response.read(2_000_001)
        if len(raw) > 2_000_000:
            raise SchemaError("응답 크기 제한 초과")
        stage = "response_decode"
        return status, json.loads(raw)
    except (Exception, KeyboardInterrupt) as failure:
        failure.http_status = status
        failure.diagnostic_stage = stage
        failure.response_request_id = request_id
        raise


def query_check(name: str, payload: dict, authorization: str, secrets: tuple[str, ...]):
    started = time.perf_counter()
    sent_at = datetime.now(KST).isoformat(timespec="milliseconds")
    try:
        status, body = post(READ_PATHS[name], payload, authorization)
    except (Exception, KeyboardInterrupt) as failure:
        details = {"api": name, **exception_diagnostic(failure, secrets), "sent_at": sent_at,
                   "finished_at": datetime.now(KST).isoformat(timespec="milliseconds"),
                   "elapsed_ms": round((time.perf_counter() - started) * 1000, 3)}
        exc = BrokerError("시세 조회 요청 실패: " + name)
        exc.diagnostic = redact(details, secrets)
        raise exc from None
    check = {"name": name, "http_status": status, "status": response_state(status, body),
             "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
             "request_parameters": payload}
    if not isinstance(body, dict):
        check["response_type"] = type(body).__name__
        return check
    check["response_fields"] = sorted(body.keys())
    check["codes"] = public_codes(body)
    if check["status"] != "응답 수신":
        check["messages"] = response_diagnostic(body, secrets)
    if name == "open-interest":
        # 잔고 원문은 저장하지 않고, 첫 페이지의 구조와 건수만 확인합니다.
        rows = body.get("Occurs1")
        count_text = str(body.get("nrec", "")).strip()
        count = int(count_text) if re.fullmatch(r"[0-9]{1,9}", count_text) else None
        empty_omitted = count == 0 and "Occurs1" not in body
        valid_rows = isinstance(rows, list) and all(isinstance(row, dict) for row in rows)
        check["scope"] = "첫 페이지 응답 구조만 확인; 전체 잔고 확인 아님"
        check["has_next_page"] = bool(str(body.get("nxt_key") or "").strip())
        check["reported_records"] = count
        check["records_on_page"] = 0 if empty_omitted else len(rows) if isinstance(rows, list) else None
        check["row_fields"] = sorted(rows[0]) if valid_rows and rows else []
        check["expected_fields_present"] = all(key in body for key in ("nrec", "nxt_key")) and ("Occurs1" in body or empty_omitted)
        check["response_structure_valid"] = (
            check["expected_fields_present"] and isinstance(body.get("nxt_key"), str)
            and count is not None and (empty_omitted or valid_rows)
            and count == check["records_on_page"]
        )
        if check["status"] == "응답 수신" and not check["response_structure_valid"]:
            check["status"] = "응답 구조 확인 필요"
    elif check["status"] == "응답 수신":
        check["market_response"] = redact(body, secrets)
        check["validation"] = "연결 응답 기록; 가격 필드·시각·최신성은 별도 확인 필요"
    return check


def history_check(report: dict, symbol: str, day: str, authorization: str, secrets: tuple[str, ...]):
    """일봉에서 전 거래일을 찾고 같은 날짜의 마지막 분봉 종가와 대조합니다."""
    base_date = datetime.strptime(day, "%Y%m%d")
    common = {"sym": symbol, "nght_tp": "1", "req_qty": "9999", "cidx_yn": "0",
              "fut_cidx_exp_mod": "0", "nxt_key": "99999999"}
    report["requests_attempted"] += 1
    daily = query_check("chart-daily", {
        **common, "inq_strt_dt": (base_date - timedelta(days=30)).strftime("%Y%m%d"),
        "inq_ed_dt": day,
    }, authorization, secrets)
    report["checks"].append(daily)
    result = {"name": "previous-close-check", "status": "확인 필요", "reference_date": day}
    report["checks"].append(result)
    body = daily.get("market_response", {})
    rows = body.get("Occurs1", [])
    if daily["status"] != "응답 수신" or body.get("sym", symbol) != symbol or not isinstance(rows, list):
        result["reason"] = "일봉 응답 구조 확인 필요"
        return
    dated_rows = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        date = str(row.get("occurs1_ref_dt", ""))
        try:
            datetime.strptime(date, "%Y%m%d")
        except ValueError:
            continue
        if re.fullmatch(r"[0-9]{8}", date) and date < day:
            dated_rows.append((date, row))
    if not dated_rows:
        result["reason"] = "최근 30일 응답에서 전 거래일을 찾지 못함; 필드·페이지 확인 필요"
        return
    previous_date = max(date for date, _ in dated_rows)
    try:
        close_values = [Decimal(str(row.get("occurs1_close_pric", "")))
                        for date, row in dated_rows if date == previous_date]
    except InvalidOperation:
        close_values = []
    # sNaN cannot be hashed; validate Decimal values before forming a set.
    valid_closes = bool(close_values) and all(value.is_finite() and value > 0 for value in close_values)
    closes = set(close_values) if valid_closes else set()
    if len(closes) != 1:
        result["reason"] = "가장 최근 거래일의 종가가 없거나 비정상·상충함; 이전 날짜로 대체하지 않음"
        return
    previous_close = next(iter(closes))
    result.update({"previous_trading_date": previous_date, "daily_close": str(previous_close)})
    time.sleep(1)
    report["requests_attempted"] += 1
    minute = query_check("chart-minute", {
        **common, "dcnt": "1", "inq_strt_dt": previous_date, "inq_ed_dt": previous_date,
        "strt_tm": "000000", "ed_tm": "235959",
    }, authorization, secrets)
    minute["name"] = "previous-day-minute"
    report["checks"].append(minute)
    minute_body = minute.get("market_response", {})
    if minute_body.get("sym", symbol) != symbol:
        result["reason"] = "전 거래일 분봉의 종목코드 불일치"
        return
    records = minute_body.get("Occurs1", [])
    dated_bars = []
    if not isinstance(records, list) or not all(isinstance(row, dict) for row in records):
        result["reason"] = "전 거래일 분봉 목록의 응답 구조 확인 필요"
        return
    for row in records:
        if str(row.get("occurs1_ref_dt", "")) != previous_date:
            continue
        stamp = str(row.get("occurs1_exch_tm", ""))
        try:
            datetime.strptime(stamp, "%H%M%S")
        except ValueError:
            result["reason"] = "전 거래일 분봉 시각이 비정상; 마지막 봉을 확정할 수 없음"
            return
        if not re.fullmatch(r"[0-9]{6}", stamp):
            result["reason"] = "전 거래일 분봉 시각의 형식 확인 필요"
            return
        dated_bars.append((stamp, row))
    if not dated_bars:
        result["reason"] = "전 거래일 분봉을 찾지 못함; 응답 필드·조회 범위 확인 필요"
        return
    # Choose the last timestamp first. An invalid latest price must never cause
    # fallback to an earlier bar, and duplicate last bars must agree on close.
    last_time = max(stamp for stamp, _ in dated_bars)
    last_rows = [row for stamp, row in dated_bars if stamp == last_time]
    result.update({"last_bar_time": last_time, "minute_rows": len(dated_bars),
                   "last_bar_duplicates": len(last_rows) - 1,
                   "expected_regular_close_time": "154500"})
    try:
        last_values = [Decimal(str(row.get("occurs1_close_pric", ""))) for row in last_rows]
    except InvalidOperation:
        last_values = []
    valid_values = bool(last_values) and all(value.is_finite() and value > 0 for value in last_values)
    last_closes = set(last_values) if valid_values else set()
    if len(last_closes) != 1:
        result["reason"] = "마지막 분봉 종가가 없거나 비정상·상충함; 이전 봉으로 대체하지 않음"
        return
    last_close = next(iter(last_closes))
    result.update({"last_bar_close": str(last_close), "prices_match": last_close == previous_close})
    if minute["status"] == "응답 수신" and last_time == "154500" and last_close == previous_close:
        result["status"] = "통과"
    else:
        result["reason"] = "전 거래일 15:45 봉과 일봉 종가의 일치 여부 확인 필요"


# 주문·체결·잔고 조회 연결부

class BrokerError(Exception):
    """요청·인증 실패. 메시지는 비밀정보를 포함하지 않습니다."""


class TransientReadError(BrokerError):
    """전송 중단/빈 응답으로 읽기 결과 미확인. 상태·수량을 추정하지 않습니다."""
    def __init__(self, api, reason):
        self.api, self.reason = api, reason
        super().__init__(f"일시적 조회 수신 실패: {api} ({reason})")


class ReadAPIError(BrokerError):
    """Classified non-retryable response. Do not reinterpret it as a network outage."""
    def __init__(self, api, reason):
        self.api, self.reason = api, reason
        super().__init__(f"조회 응답 오류: {api} ({reason})")


class OrderNotSent(BrokerError):
    """전송 전 안전 검사에서 차단. 응답 유실과 구분하며 자동 재전송하지 않음."""
    def __init__(self, reason):
        self.reason = reason
        super().__init__("주문 미전송: " + reason)


@contextmanager
def order_action():
    # 계좌별 세분화 없이 이 프로세스의 모든 주문 작업을 보수적으로 직렬화.
    if not ORDER_ACTION_LOCK.acquire(blocking=False):
        raise OrderNotSent("concurrent_order_action")
    try:
        yield
    finally:
        ORDER_ACTION_LOCK.release()


def check_order_window(now, day, log, *, stage, deadline=None, monotonic=time.monotonic):
    current = now.astimezone(KST) if now.tzinfo is not None and now.utcoffset() is not None else now
    reason = None
    if current.tzinfo is None or current.utcoffset() is None:
        reason = "clock_timezone_missing"
    elif current.strftime("%Y%m%d") != day:
        reason = "trading_day_changed"
    elif not "090000" <= current.strftime("%H%M%S") < "153500":
        reason = "outside_order_window"
    elif deadline is not None and monotonic() >= deadline:
        reason = "close_deadline_exceeded"
    if reason:
        try:
            log.emit("order_dispatch_blocked", stage=stage, reason=reason,
                     checked_at=current.isoformat(), clock_basis="local_wall_clock_KST",
                     trading_day=day, allowed_from="09:00:00", exclusive_until="15:35:00")
        finally:
            raise OrderNotSent(reason)
    return current.isoformat()


class SchemaError(BrokerError):
    """응답 형식을 확정할 수 없어 자동 처리를 중단합니다."""


class OrderRejected(BrokerError):
    """명시적인 업무 오류를 받았습니다. 체결 여부는 조회로 대조합니다."""


class UnknownOrderOutcome(BrokerError):
    """주문 결과를 확정할 수 없습니다. 같은 주문을 다시 보내면 안 됩니다."""


def count(value, label="수량"):
    text = str(value).strip()
    if isinstance(value, bool) or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", text):
        raise SchemaError(label + " 형식 오류")
    number = Decimal(text)
    if not number.is_finite() or number != number.to_integral_value() or number > 1_000_000_000:
        raise SchemaError(label + " 범위 오류")
    return int(number)


def positive_price(value, required=True):
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        number = Decimal("NaN")
    if number.is_finite() and number > 0:
        return str(number)
    if required:
        raise SchemaError("가격 응답 확인 필요")
    return None


def parse_average_price(row, field):
    """평균가의 부재·0과 스키마 오류를 구분. 일반 체결가로 보완하지 않습니다."""
    if field not in row:
        return {"status": "missing", "value": None, "error": None}
    raw = row[field]
    if raw is None:
        return {"status": "null", "value": None, "error": None}
    reason = None
    if type(raw) not in (str, int, float, Decimal):
        reason = "invalid_type"
    else:
        text = str(raw).strip()
        try:
            number = Decimal(text)
            if not number.is_finite():
                reason = "non_finite"
            elif not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", text):
                reason = "invalid_format"
            elif number < 0:
                reason = "negative_price"
            elif number == 0:
                return {"status": "zero", "value": None, "error": None}
            else:
                return {"status": "positive", "value": str(number), "error": None}
        except (InvalidOperation, ValueError):
            reason = "invalid_format"
    return {"status": "invalid", "value": None, "error": reason}


def verified_order_average(order):
    """현재 NH API에는 이 코드가 검증한 주문별 VWAP 출처가 없습니다.

    운영진 답변(사용자 제공): avg_exec_pric은 미사용이며 0이 정상입니다.
    양수/과거 reported_average 표지도 확정 평균 근거가 아닙니다.
    exec_pric은 참고 체결가격, 보유 평균단가는 별도 정보로 보존합니다.
    """
    return None


def exchange_time(value):
    text = str(value or "").strip()
    if not text or set(text) == {"0"}:
        return None
    if not re.fullmatch(r"[0-9]{6}(?:[0-9]{3})?", text):
        raise SchemaError("거래소 시각 형식 확인 필요")
    try:
        datetime.strptime(text[:6], "%H%M%S")
    except ValueError:
        raise SchemaError("거래소 시각 범위 오류") from None
    return text[:2] + ":" + text[2:4] + ":" + text[4:6] + ("." + text[6:] if len(text) == 9 else "")


def identifier(value):
    text = str(value or "").strip()
    if not re.fullmatch(r"[0-9]{1,20}", text) or set(text) == {"0"}:
        raise SchemaError("유효한 주문번호가 없습니다.")
    return text.zfill(10)


def symbol_text(value):
    text = str(value or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9]{6,20}", text):
        raise SchemaError("종목코드 확인 필요")
    return text


def succeeded(status, body, *, token=False):
    if not isinstance(body, dict):
        return False
    normalized = dict(body)
    for field in ("errorCode", "msg_cd"):
        value = str(body.get(field) or "").strip()
        if value and set(value) == {"0"}:
            normalized[field] = "0"
    return response_state(status, normalized, token=token) == "응답 수신"


def demo_post(path, payload, authorization=None):
    """호스트·경로 고정, 리다이렉트 금지, 자동 재전송 없음."""
    if path not in {TOKEN_PATH, *PATHS.values()}:
        raise BrokerError("허용하지 않은 모의 API 경로")
    headers = {"Accept": "application/json"}
    if path == TOKEN_PATH:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        data = parse.urlencode(payload).encode("utf-8")
    else:
        if not authorization:
            raise BrokerError("인증되지 않았습니다.")
        headers.update({"Content-Type": "application/json", "Authorization": authorization})
        data = json.dumps(payload).encode("utf-8")
    req = request.Request(BASE_URL + path, data=data, headers=headers, method="POST")
    opener = request.build_opener(NoRedirect())
    try:
        response = opener.open(req, timeout=5)
    except error.HTTPError as exc:
        response = exc
    with response:
        return decode_http_response(response)


class DemoBroker:
    def __init__(self, log, *, transport=None, now=None, sleep=time.sleep, settings=None,
                 max_order_quantity=1):
        if type(max_order_quantity) is not int or not 1 <= max_order_quantity <= 20:
            raise BrokerError("주문 수량 상한은 1~20의 정수여야 합니다.")
        self.max_order_quantity = max_order_quantity
        self.log = log
        self.transport = transport or demo_post
        self.now = now or (lambda: datetime.now(KST))
        self.sleep = sleep
        self.settings = settings
        self.authorization = None
        self.expires_at = None
        self.requests_attempted = 0
        self.orders_sent = 0
        self.last_request = {}
        self.order_day = self.now().strftime("%Y%m%d")
        self._requires_owner = True
        self._pre_order_guard = None
        self._final_order_guard = None
        self._mutation_active = False
        self._read_observer = None
        self._read_guard = None

    def connect(self):
        if self.settings is None:
            self.settings = read_settings()
        problem = settings_problem(self.settings)
        if problem:
            raise BrokerError(problem)
        self.log.secrets = tuple(dict.fromkeys((*self.log.secrets,
            self.settings["NH_APP_KEY"], self.settings["NH_APP_SECRET"])))
        self.ensure_token(30)
        return self

    def ensure_token(self, min_valid_seconds=30):
        margin = timedelta(seconds=max(0, min_valid_seconds))
        if self.authorization and self.expires_at and self.expires_at > self.now() + margin:
            return
        if not self.settings or settings_problem(self.settings):
            raise BrokerError("국내 모의 인증 설정이 필요합니다.")
        started = self.now()
        started_request = time.perf_counter()
        self.last_request = {"api": "authentication", "sent_at": started.isoformat(timespec="milliseconds"),
                             "received_at": None, "elapsed_ms": None}
        self.requests_attempted += 1
        try:
            status, body = self.transport(TOKEN_PATH, {
                "grant_type": "client_credentials", "appkey": self.settings["NH_APP_KEY"],
                "appsecret": self.settings["NH_APP_SECRET"],
            })
        except (Exception, KeyboardInterrupt) as failure:
            exc = ReadAPIError("authentication", "authentication_transport")
            exc.diagnostic = self._request_failure("authentication", failure, started_request,
                stage="authentication_" + getattr(failure, "diagnostic_stage", "transport"))
            raise exc from None
        if not succeeded(status, body, token=True):
            # 인증 응답 전체와 발급 토큰은 기록하지 않는다. 오류 메시지에 토큰을
            # 재기재한 경우도 마스킹한 뒤 허용한 오류 필드만 진단에 전달한다.
            returned_secrets = tuple(value for key, value in body.items()
                                     if SENSITIVE_FIELD.search(str(key)) and isinstance(value, str) and value) if isinstance(body, dict) else ()
            secrets = self._diagnostic_secrets() + returned_secrets
            safe_body = {**public_codes(body), **response_diagnostic(body, secrets)} if isinstance(body, dict) else None
            safe_body = redact(safe_body, secrets)
            exc = ReadAPIError("authentication", "authentication")
            exc.diagnostic = self._request_failure("authentication", exc, started_request,
                status=status, body=safe_body, stage="authentication_response")
            raise exc
        token = body.get("access_token")
        if not isinstance(token, str) or not token or "\n" in token or "\r" in token:
            raise SchemaError("접근토큰 형식 확인 필요")
        self.log.secrets = tuple(dict.fromkeys((*self.log.secrets, token)))
        candidates = []
        raw = str(body.get("expires_at") or "").strip()
        if raw:
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y%m%d%H%M%S"):
                try:
                    candidates.append(datetime.strptime(raw, fmt).replace(tzinfo=KST))
                    break
                except ValueError:
                    continue
            if not candidates:
                try:
                    parsed = datetime.fromisoformat(raw)
                    candidates.append(parsed.replace(tzinfo=KST) if parsed.tzinfo is None else parsed)
                except ValueError:
                    pass
        try:
            ttl = count(body.get("expires_in"), "토큰 유효기간")
            candidates.append(started + timedelta(seconds=ttl))
        except SchemaError:
            pass
        if not candidates:
            raise SchemaError("토큰 만료 시각이 없거나 유효기간이 부족합니다.")
        if min(candidates) <= self.now() + margin:
            raise ReadAPIError("authentication", "token_expired_or_insufficient_lifetime")
        kind = str(body.get("token_type") or "Bearer").strip()
        if kind.lower() != "bearer":
            raise SchemaError("지원하지 않는 토큰 유형")
        self.authorization = "Bearer " + token
        self.expires_at = min(candidates)
        self.log.emit("broker_authenticated", expires_at=self.expires_at.isoformat())

    def request(self, name, payload):
        if name in MUTATIONS:
            with order_action():
                if self._mutation_active:
                    raise OrderNotSent("reentrant_mutation")
                self._mutation_active = True
                try:
                    return self._request_once(name, payload)
                finally:
                    self._mutation_active = False
        if name not in RETRYABLE_READS:
            return self._request_once(name, payload)
        attempts = len(READ_RETRY_DELAYS) + 1
        domain = "market" if name in {"price", "price-bid"} else (
            "orders" if name == "order-history" else "positions")
        for attempt in range(1, attempts + 1):
            try:
                if self._read_guard is not None:
                    self._read_guard()
                body = self._request_once(name, payload)
            except TransientReadError as exc:
                self.log.emit("read_failure", api=name, domain=domain, reason=exc.reason, attempt=attempt)
                if self._read_observer is not None:
                    self._read_observer(name, "DEGRADED" if attempt == attempts else "TRANSIENT_FAILURE", exc.reason)
                if attempt == attempts:
                    self.log.emit("read_retry_exhausted", api=name, domain=domain,
                                  attempt=attempt, max_attempts=attempts, reason=exc.reason)
                    raise
                delay = READ_RETRY_DELAYS[attempt - 1]
                self.log.emit("read_retry", api=name, domain=domain, attempt=attempt,
                              max_attempts=attempts, delay_seconds=delay, reason=exc.reason)
                self.sleep(delay)
            except ReadAPIError as exc:
                self.log.emit("read_failure", api=name, domain=domain, reason=exc.reason, attempt=attempt)
                if self._read_observer is not None:
                    self._read_observer(name, "UNAVAILABLE", exc.reason)
                raise
            else:
                if self._read_observer is not None:
                    self._read_observer(name, "HEALTHY", None)
                if attempt > 1:
                    self.log.emit("read_recovered", api=name, domain=domain, attempts=attempt,
                                  note="응답 수신 복구. 주문·잔고 수량 검증은 별도 수행")
                return body

    def _diagnostic_secrets(self):
        values = list(getattr(self.log, "secrets", ()) or ())
        if self.authorization:
            values.extend((self.authorization, self.authorization.removeprefix("Bearer ")))
        if isinstance(self.settings, dict):
            values.extend(self.settings.get(key) for key in ("NH_APP_KEY", "NH_APP_SECRET"))
        return tuple(value for value in values if isinstance(value, str) and value)

    def _request_failure(self, name, failure, started, *, status=None, body=None, stage=None):
        secrets = self._diagnostic_secrets()
        details = exception_diagnostic(failure, secrets)
        if status is not None:
            details["http_status"] = status
        if stage is not None:
            details["stage"] = stage
        finished_at = self.now().isoformat(timespec="milliseconds")
        self.last_request.update(finished_at=finished_at,
            received_at=finished_at if details["http_status"] is not None else None,
            elapsed_ms=round((time.perf_counter() - started) * 1000, 3))
        details.update(api=name, sent_at=self.last_request.get("sent_at"),
                       received_at=self.last_request["received_at"], finished_at=finished_at,
                       elapsed_ms=self.last_request["elapsed_ms"],
                       codes=public_codes(body) if isinstance(body, dict) else {},
                       messages=response_diagnostic(body, secrets))
        details = redact(details, secrets)
        try:
            self.log.emit("broker_failure", **details)
        except Exception:
            # 원래 요청 실패와 전송 여부를 로그 저장 실패로 덮어쓰지 않는다.
            details["diagnostic_log_failed"] = True
        self.last_request["diagnostic"] = details
        return details

    def _request_once(self, name, payload):
        if name not in PATHS:
            raise BrokerError("허용하지 않은 모의 API 요청")
        if name in MUTATIONS:
            allowed = {"sym", "trd_div", "ord_qty", "ord_tp_cd", "ord_pric", "exec_cnd_cd"} if name == "order" else {"sym", "trd_div", "ord_qty", "org_ord_no"}
            if set(payload) != allowed or payload.get("trd_div") not in {"1", "2"}:
                raise BrokerError("허용하지 않은 시험 주문 매개변수")
            quantity = count(payload.get("ord_qty"), "주문 수량")
            if not 1 <= quantity <= self.max_order_quantity or payload["ord_qty"] != str(quantity):
                raise BrokerError("주문 수량은 설정한 상한 이내의 양의 정수여야 합니다.")
            symbol_text(payload.get("sym"))
            if name == "order" and (payload["ord_tp_cd"], payload["ord_pric"], payload["exec_cnd_cd"]) != ("2", "0", "1"):
                raise BrokerError("시장가 FAS만 사용할 수 있습니다.")
            if name == "cancel":
                identifier(payload.get("org_ord_no"))
        self.ensure_token(10)
        if name == "order" and self._pre_order_guard is not None:
            self._pre_order_guard()
        self.log.emit("broker_request", api=name, sent_at=self.now().isoformat())
        started = time.perf_counter()
        self.last_request = {"api": name, "sent_at": self.now().isoformat(timespec="milliseconds"), "received_at": None, "elapsed_ms": None}
        if name == "order":
            if self._final_order_guard is not None:
                self._final_order_guard()
            self.last_request["dispatch_checked_at"] = check_order_window(
                self.now(), self.order_day, self.log, stage="broker_transport")
            self.last_request["sent_at"] = self.last_request["dispatch_checked_at"]
            self.orders_sent += 1
        self.requests_attempted += 1
        try:
            status, body = self.transport(PATHS[name], payload, self.authorization)
        except (Exception, KeyboardInterrupt) as failure:
            diagnostic = self._request_failure(name, failure, started)
            if name in MUTATIONS:
                exc = UnknownOrderOutcome("주문 응답 미확인: 주문내역 대조 필요")
                exc.sent_at = self.last_request["sent_at"]
                exc.diagnostic = diagnostic
                raise exc from None
            status = diagnostic["http_status"]
            exc = None
            if name in RETRYABLE_READS:
                cause = failure.reason if isinstance(failure, error.URLError) else failure
                if status is not None and not 200 <= status < 300:
                    reason = ("authentication" if status in {401, 403} else "rate_limit" if status == 429
                              else "server_response" if status >= 500 else "response_schema")
                    exc = ReadAPIError(name, reason)
                elif isinstance(cause, (TimeoutError, ConnectionError)):
                    reason = "timeout" if isinstance(cause, TimeoutError) else "connection_interrupted"
                    exc = TransientReadError(name, reason)
                elif isinstance(failure, json.JSONDecodeError) and not failure.doc.strip():
                    exc = TransientReadError(name, "empty_response")
                elif not isinstance(failure, KeyboardInterrupt):
                    reason = ("response_decode" if isinstance(failure, (json.JSONDecodeError, UnicodeError))
                              or diagnostic["stage"] == "response_decode" else "transport_failure")
                    # 장애 대응 정책이 읽기 실패로 식별할 수 있게 하되 즉시 재시도는 늘리지 않는다.
                    exc = ReadAPIError(name, reason)
            if exc is None:
                exc = BrokerError("모의 조회 요청 실패: " + name)
            exc.diagnostic = diagnostic
            raise exc from None
        self.last_request.update(received_at=self.now().isoformat(timespec="milliseconds"),
            finished_at=self.now().isoformat(timespec="milliseconds"),
            elapsed_ms=round((time.perf_counter()-started)*1000, 3))
        codes = public_codes(body) if isinstance(body, dict) else {}
        try:
            self.log.emit("broker_response", api=name, http_status=status, codes=codes,
                messages=response_diagnostic(body, self._diagnostic_secrets()) if not succeeded(status, body) else {},
                sent_at=self.last_request["sent_at"], received_at=self.last_request["received_at"], elapsed_ms=self.last_request["elapsed_ms"])
        except Exception as failure:
            diagnostic = self._request_failure(name, failure, started, status=status, stage="response_logging")
            if name in MUTATIONS:
                exc = UnknownOrderOutcome("주문 응답 후 기록 실패: 주문내역 대조 필요")
                exc.sent_at = self.last_request["sent_at"]
                exc.diagnostic = diagnostic
                raise exc from None
            exc = BrokerError("조회 응답 기록 실패")
            exc.diagnostic = diagnostic
            raise exc from None
        if not succeeded(status, body):
            if name in MUTATIONS:
                if isinstance(body, dict) and 200 <= status < 300 and codes:
                    exc = OrderRejected("주문 업무 응답 오류: " + json.dumps(redact(codes, self._diagnostic_secrets())))
                else:
                    exc = UnknownOrderOutcome("주문 응답 상태 미확인: 주문내역 대조 필요")
                    exc.sent_at = self.last_request["sent_at"]
            elif name in RETRYABLE_READS and 200 <= status < 300 and (body is None or body == {} or body == ""):
                exc = TransientReadError(name, "empty_response")
            else:
                reason = ("authentication" if status in {401, 403} else "rate_limit" if status == 429
                          else "server_response" if status >= 500 else "business_response" if codes
                          else "response_schema")
                exc = ReadAPIError(name, reason)
            exc.diagnostic = self._request_failure(name, exc, started, status=status, body=body, stage="response_status")
            raise exc
        return body

    def _rows(self, name, payload):
        rows, seen, key = [], set(), ""
        for _ in range(50):
            body = self.request(name, {**payload, "nxt_key": key})
            if "nrec" not in body or not isinstance(body.get("nxt_key"), str):
                raise SchemaError("계좌 조회 외곽 형식 확인 필요")
            n = count(body["nrec"], "응답 건수")
            part = body.get("Occurs1", [] if n == 0 else None)
            if not isinstance(part, list) or len(part) != n or not all(isinstance(r, dict) for r in part):
                raise SchemaError("계좌 조회 행·건수 불일치")
            rows.extend(part)
            key = body["nxt_key"].strip()
            if not key:
                return rows
            if key in seen:
                raise SchemaError("계좌 연속조회 키 반복")
            seen.add(key)
            self.sleep(1)
        raise SchemaError("계좌 연속조회 제한 초과")

    def positions(self):
        result = []
        for row in self._rows("open-interest", {}):
            side = {"1": "BUY", "2": "SELL"}.get(str(row.get("occurs1_trd_div", "")).strip())
            if side is None:
                raise SchemaError("잔고 매매방향 확인 필요")
            quantity = count(row.get("occurs1_opint_qty"))
            closable = count(row.get("occurs1_cls_psb_qty"))
            if closable > quantity:
                raise SchemaError("청산가능수량이 잔고수량보다 큽니다.")
            average = parse_average_price(row, "occurs1_avg_pric")
            if average["status"] == "invalid":
                self.log.emit("price_validation_error", api="open-interest",
                              field="occurs1_avg_pric", price_status="invalid", reason=average["error"])
            result.append({"symbol": symbol_text(row.get("occurs1_sym")), "side": side,
                "quantity": quantity, "closable": closable,
                "avg_price": average["value"], "raw_avg_price": row.get("occurs1_avg_pric"),
                "avg_price_status": average["status"], "avg_price_error": average["error"]})
        return result

    def orders(self):
        result = []
        payload = {"trd_div": "0", "exec_div": "0", "trd_tm_div_cd": "1", "ord_div_cd": "0"}
        for row in self._rows("order-history", payload):
            side = {"1": "BUY", "2": "SELL"}.get(str(row.get("occurs1_trd_div", "")).strip())
            status = str(row.get("occurs1_ord_sts", "")).strip()
            kind = str(row.get("occurs1_ord_div_cd", "")).strip()
            if side is None or status not in STATUS or kind not in {"1", "2", "3"}:
                raise SchemaError("주문 방향·상태·구분 코드 확인 필요")
            qty = count(row.get("occurs1_ord_qty"))
            filled = count(row.get("occurs1_exec_qty"))
            remaining = count(row.get("occurs1_rem_ord_qty"))
            cancelled = count(row.get("occurs1_cxl_qty"))
            if filled > qty or remaining > qty or cancelled > qty:
                raise SchemaError("주문 수량 관계 확인 필요")
            if kind == "1" and filled + remaining + cancelled > qty:
                raise SchemaError("신규 주문 체결·잔량·취소수량 합계 오류")
            if kind == "1" and status in {"3", "4", "6"} and filled + remaining + cancelled != qty:
                raise SchemaError("확인된 체결·잔량·취소수량의 합계가 주문 수량과 다릅니다.")
            if kind == "1" and status == "6" and filled == 0:
                raise SchemaError("체결 상태에 체결 수량이 없습니다.")
            day = str(row.get("occurs1_trd_dt", "")).strip()
            try:
                if not re.fullmatch(r"[0-9]{8}", day):
                    raise ValueError
                datetime.strptime(day, "%Y%m%d")
            except ValueError:
                raise SchemaError("주문 거래일 확인 필요") from None
            own_id = identifier(row.get("occurs1_ord_no"))
            original = str(row.get("occurs1_org_ord_no") or "").strip()
            original_id = identifier(original) if original and set(original) != {"0"} else None
            if original_id == own_id:
                original_id = None
            # 운영진 확인: avg_exec_pric / per_exec_qty / ptt_exec_cnt는 미사용.
            # 형식 파싱 결과는 감사용으로 보존하되 주문 VWAP/수량 복원에 쓰지 않음.
            raw_avg_exec_price = row.get("occurs1_avg_exec_pric")
            raw_execution_price = row.get("occurs1_exec_pric")
            average = parse_average_price(row, "occurs1_avg_exec_pric")
            if average["status"] == "invalid":
                self.log.emit("price_validation_error", api="order-history",
                              field="occurs1_avg_exec_pric", price_status="invalid", reason=average["error"])
            reported_avg_price = average["value"]
            execution_price = positive_price(raw_execution_price, required=False)
            price = None
            fill_price = execution_price if filled else None
            price_source = "unavailable"
            if filled and execution_price is not None:
                price_source = "single_execution" if filled == 1 else "reported_execution"
            result.append({"id": own_id, "symbol": symbol_text(row.get("occurs1_sym")),
                "side": side, "source": str(row.get("occurs1_med_div") or "").strip() or None,
                "quantity": qty, "filled": filled, "remaining": remaining,
                "cancelled": cancelled, "status": status, "kind": kind, "date": day,
                "avg_price": price if filled else None, "original_id": original_id,
                "raw_avg_exec_price": raw_avg_exec_price, "raw_execution_price": raw_execution_price,
                "avg_exec_price_status": average["status"], "avg_exec_price_error": average["error"],
                "average_field_usage": "unused_provider_confirmed",
                "reported_avg_price": reported_avg_price, "execution_price": execution_price,
                "fill_price": fill_price, "price_source": price_source,
                "exchange_execution_id": str(row.get("occurs1_exch_exec_no") or "").strip() or None,
                "exchange_received_time": exchange_time(row.get("occurs1_exch_rcv_tm")),
                "exchange_filled_time": exchange_time(row.get("occurs1_exch_exec_tm")) if filled else None})
        return result

    def _ack(self, body):
        try:
            order_id = identifier(body.get("ord_no"))
        except SchemaError:
            exc = UnknownOrderOutcome("주문번호 미확인: 주문내역 대조 필요")
            exc.sent_at = self.last_request.get("sent_at")
            raise exc from None
        return {"id": order_id, **self.last_request}

    def send_order(self, symbol, side, quantity=1):
        if side not in SIDE or type(quantity) is not int or not 1 <= quantity <= self.max_order_quantity:
            raise BrokerError("주문 수량은 설정한 상한 이내의 양의 정수여야 합니다.")
        symbol = symbol_text(symbol)
        body = self.request("order", {"sym": symbol, "trd_div": SIDE[side],
            "ord_tp_cd": "2", "ord_qty": str(quantity), "ord_pric": "0", "exec_cnd_cd": "1"})
        return {**self._ack(body), "symbol": symbol, "side": side, "quantity": quantity}

    def cancel_order(self, order):
        side = order.get("side")
        remaining = count(order.get("remaining"), "취소 수량")
        if side not in SIDE or not 1 <= remaining <= self.max_order_quantity:
            raise BrokerError("설정한 상한 이내의 확인된 미체결 잔량만 취소할 수 있습니다.")
        original = identifier(order.get("id"))
        body = self.request("cancel", {"sym": symbol_text(order.get("symbol")),
            "trd_div": SIDE[side], "ord_qty": str(remaining), "org_ord_no": original})
        return {**self._ack(body), "original_id": original}

    def orderable(self, symbol, side, price):
        if side not in SIDE:
            raise BrokerError("주문가능수량 조회 방향 오류")
        body = self.request("orderable-quantity", {"ord_sts": "1", "rt_tp": "2",
            "sym": symbol_text(symbol), "trd_div": SIDE[side], "ord_pric": positive_price(price)})
        return count(body.get("ord_psb_qty"), "신규 주문가능수량")


# 신호 계산, 실행 상태, 재시작 및 결과 보고

class RehearsalError(ValueError):
    """인증정보를 포함하지 않는 내부 검사 오류."""


@dataclass(frozen=True)
class Schedule:
    cutoff: datetime
    entry: datetime
    exit: datetime

    @property
    def ready_by(self):
        return self.entry - timedelta(seconds=30)

    def public(self):
        return {name: getattr(self, name).isoformat() for name in
                ("cutoff", "ready_by", "entry", "exit")}


def make_schedule(day, cutoff, entry, exit_time, *, timer_only=False):
    if not re.fullmatch(r"[0-9]{8}", day):
        raise RehearsalError("날짜는 YYYYMMDD입니다.")
    parsed = []
    for value in (cutoff, entry, exit_time):
        if not re.fullmatch(r"[0-9]{2}:[0-9]{2}(:[0-9]{2})?", value):
            raise RehearsalError("시간은 HH:MM 또는 HH:MM:SS입니다.")
        fmt = "%Y%m%d %H:%M:%S" if value.count(":") == 2 else "%Y%m%d %H:%M"
        parsed.append(datetime.strptime(day + " " + value, fmt).replace(tzinfo=KST))
    plan = Schedule(*parsed)
    if not plan.cutoff < plan.entry < plan.exit:
        raise RehearsalError("관측 마감 < 진입 < 청산 순서여야 합니다.")
    if not timer_only:
        if plan.cutoff >= plan.ready_by:
            raise RehearsalError("관측 마감은 진입 30초 전보다 빨라야 합니다.")
        if plan.cutoff.weekday() >= 5:
            raise RehearsalError("주말은 온라인 시험일로 사용할 수 없습니다.")
        if plan.cutoff.strftime("%H%M%S") < "090000" or plan.exit.strftime("%H%M%S") >= "153500":
            raise RehearsalError("온라인 리허설은 09:00 이후, 15:35 이전으로 설정합니다.")
    return plan


def cutoff_signal(body, symbol, plan, previous_close, *, quantity=1):
    """봉 시각을 시작 시각으로 보수적으로 취급. 늦은 봉/다른 날짜는 제외."""
    if body.get("sym") != symbol or not isinstance(body.get("Occurs1"), list):
        raise RehearsalError("분봉 종목 또는 응답 구조가 다릅니다.")
    previous_close = Decimal(str(previous_close))
    if not previous_close.is_finite() or previous_close <= 0:
        raise RehearsalError("전 거래일 종가가 유효하지 않습니다.")
    eligible = []
    seen = {}
    for row in body["Occurs1"]:
        if not isinstance(row, dict):
            raise RehearsalError("분봉 행이 객체가 아닙니다.")
        if str(row.get("occurs1_ref_dt", "")) != plan.cutoff.strftime("%Y%m%d"):
            continue
        stamp = str(row.get("occurs1_exch_tm", ""))
        if not re.fullmatch(r"[0-9]{6}", stamp):
            raise RehearsalError("당일 분봉 시각 형식을 확인해야 합니다.")
        start = datetime.strptime(plan.cutoff.strftime("%Y%m%d") + stamp, "%Y%m%d%H%M%S").replace(tzinfo=KST)
        end = start + timedelta(minutes=1)
        if start.strftime("%H%M%S") < "084500" or end > plan.cutoff:
            continue
        close = Decimal(str(row.get("occurs1_close_pric", "")))
        if not close.is_finite() or close <= 0:
            raise RehearsalError("사용 범위의 분봉 종가가 유효하지 않습니다.")
        if start in seen and seen[start] != close:
            raise RehearsalError("동일 시각의 분봉 종가가 서로 다릅니다.")
        seen[start] = close
        eligible.append((end, start, close))
    if not eligible:
        raise RehearsalError("관측 마감까지 완성된 당일 분봉이 없습니다.")
    end, start, close = max(eligible, key=lambda x: x[0])
    age = (plan.cutoff - end).total_seconds()
    if age > 120:
        raise RehearsalError("마지막 완성봉이 관측 마감보다 2분 넘게 오래됐습니다.")
    ratio = close / previous_close - 1
    direction = "BUY" if ratio > 0 else "SELL" if ratio < 0 else "NO_TRADE"
    return {
        "rule": "sign(cutoff_price / previous_regular_close - 1)",
        "previous_close": str(previous_close), "cutoff_price": str(close),
        "return": str(ratio), "direction": direction, "planned_quantity": quantity if ratio else 0,
        "bar_timestamp": start.isoformat(), "assumed_bar_end": end.isoformat(),
        "bar_time_assumption": "start; conservative, live timestamp semantics not verified",
        "cutoff": plan.cutoff.isoformat(), "age_at_cutoff_seconds": age,
        "eligible_unique_bars": len(seen), "frozen": True,
    }


class Recorder:
    def __init__(self, mode, plan, symbol, root=RESULT_DIR, *, prefix="schedule",
                 purpose="operational rehearsal, not strategy performance"):
        name = prefix + "_" + datetime.now(KST).strftime("%Y%m%d_%H%M%S_%f") + "_" + uuid4().hex[:8]
        self.directory = Path(root) / name
        self.directory.mkdir(parents=True)
        self.secrets = ()
        self.best_effort = False
        self.mode = mode
        self.events = self.directory / "events.jsonl"
        self.emit("start", mode=mode, symbol=symbol, schedule=plan.public(),
                  orders_sent=0, fills_verified=0, purpose=purpose)

    def emit(self, event, **values):
        record = {"recorded_at": datetime.now(KST).isoformat(timespec="milliseconds"),
                  "event": event, "mode": self.mode, **values}
        try:
            with self.events.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(redact(record, self.secrets), ensure_ascii=False) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
        except OSError:
            if not self.best_effort:
                raise
            # 오류 정리 중에는 이벤트 파일 장애로 조회·청산까지 막지 않습니다.
            # 주문 전 진행 상태의 영구 저장은 여전히 필수입니다.
            print("이벤트 파일 기록 실패:", json.dumps(redact(record, self.secrets), ensure_ascii=False), flush=True)
        print(record["recorded_at"], event, flush=True)

    def save(self, name, value):
        with (self.directory / name).open("x", encoding="utf-8") as stream:
            json.dump(redact(value, self.secrets), stream, ensure_ascii=False, indent=2)
            stream.write("\n")


def wait_until(target, *, now=None, sleep=time.sleep):
    now = now or (lambda: datetime.now(KST))
    while True:
        remaining = (target - now()).total_seconds()
        if remaining <= 0:
            return now()
        sleep(min(0.2, remaining))


def prepare_signal(log, plan, symbol, refresh, *, quantity=1):
    if datetime.now(KST) >= plan.ready_by:
        raise RehearsalError("준비 마감 시각이 지났습니다. 이후 시각으로 새 시험을 설정하세요.")
    auth = refresh()
    report = {"requests_attempted": 0, "checks": []}
    try:
        history_check(report, symbol, plan.cutoff.strftime("%Y%m%d"), auth, log.secrets)
    finally:
        log.save("previous_close.json", report)
    check = next((item for item in report["checks"] if item["name"] == "previous-close-check"), {})
    log.emit("previous_close_check", result=check)
    if check.get("status") != "통과":
        raise RehearsalError("전 거래일 종가 대조가 통과되지 않았습니다.")
    wait_until(plan.cutoff)
    if datetime.now(KST) >= plan.ready_by:
        raise RehearsalError("분봉 조회 전 준비 마감 시각이 지났습니다.")
    # 오래 켜 두어도 관측 시점에 인증을 다시 확인. 실패하면 신호를 만들지 않음.
    auth = refresh()
    day = plan.cutoff.strftime("%Y%m%d")
    log.emit("cutoff_request_started", observation_cutoff=plan.cutoff.isoformat())
    query = query_check("chart-minute", {
        "sym": symbol, "nght_tp": "1", "dcnt": "1", "inq_strt_dt": day,
        "inq_ed_dt": day, "strt_tm": "084500", "ed_tm": plan.cutoff.strftime("%H%M%S"),
        "req_qty": "9999", "cidx_yn": "0", "fut_cidx_exp_mod": "0", "nxt_key": "99999999",
    }, auth, log.secrets)
    log.emit("cutoff_response_received", elapsed_ms=query.get("elapsed_ms"), status=query["status"])
    log.save("cutoff_data.json", query)
    if query["status"] != "응답 수신":
        raise RehearsalError("관측 분봉 조회 실패")
    signal = cutoff_signal(query.get("market_response", {}), symbol, plan, check["daily_close"], quantity=quantity)
    if datetime.now(KST) >= plan.ready_by:
        raise RehearsalError("계산·검증이 준비 마감 시각을 넘겼습니다.")
    log.emit("signal_frozen", **signal)
    return signal


class RuntimeGuard:
    """동시 실행 잠금과 재시작용 상태. 미완료 실행은 --resume으로만 이어갑니다."""
    def __init__(self, directory=RUNTIME_DIR):
        self.directory = Path(directory)
        self.path = self.directory / "active.json"
        self.state = None

    def __enter__(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        self.lock = (self.directory / "process.lock").open("a+b")
        self.lock.seek(0, 2)
        if self.lock.tell() == 0:
            self.lock.write(b"0")
            self.lock.flush()
        self.lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.lock.close()
            raise RehearsalError("다른 모의 거래 시험이 실행 중입니다.") from None
        try:
            if self.path.exists():
                self.state = json.loads(self.path.read_text(encoding="utf-8"))
                if not isinstance(self.state, dict) or self.state.get("version") != 1:
                    raise RehearsalError("저장 상태 형식 확인 필요. 새 주문을 차단합니다.")
                verify_state_digest(self.state)
        except Exception:
            self.__exit__(None, None, None)
            raise
        return self

    def save(self, state):
        state["state_sha256"] = state_digest(state)
        temporary = self.path.with_suffix(".tmp")
        with temporary.open("w", encoding="utf-8") as stream:
            json.dump(state, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, self.path)
        self.state = state

    def __exit__(self, *args):
        if not self.lock.closed:
            self.lock.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.lock.fileno(), fcntl.LOCK_UN)
            self.lock.close()


class DemoSession:
    """모의 실행 엔진. 미확정 주문은 재전송하지 않고 실제 체결 수량을 대조합니다."""
    def __init__(self, broker, log, guard, plan, symbol, *, now=None, sleep=time.sleep,
                 wait=None, monotonic=time.monotonic, resume=False, quantity=1,
                 allowed_prefixes=("A65",), capture_quotes=False, day_record=None,
                 recovery_policy=RecoveryPolicy()):
        self.broker, self.log, self.guard = broker, log, guard
        self.plan, self.symbol = plan, symbol
        self.allowed_prefixes = allowed_prefixes
        self.capture_quotes = capture_quotes
        self.day_record = Path(day_record) if day_record is not None else None
        if type(quantity) is not int or not 1 <= quantity <= 20:
            raise RehearsalError("계약 수량은 1~20의 정수여야 합니다.")
        self.quantity = quantity
        self.now = now or (lambda: datetime.now(KST))
        self.sleep, self.wait, self.monotonic = sleep, wait or wait_until, monotonic
        self.recovery_policy = recovery_policy
        if recovery_policy is not None:
            recovery_policy.limit(plan)
        self._monitor_active = False
        self._monitor_lock = threading.Lock()
        self._clock_wall, self._clock_mono = self.now(), self.monotonic()
        if resume:
            self.state = guard.state
            if self.state:
                verify_state_digest(self.state)
                if recovery_policy is not None and self.state.get("recovery_policy") != asdict(recovery_policy):
                    raise RehearsalError("저장된 복구 정책과 설정이 다릅니다. 정책을 암묵적으로 변경하지 않습니다.")
                self.quantity = self.state.get("quantity", 1)
                if type(self.quantity) is not int or not 1 <= self.quantity <= 20:
                    raise RehearsalError("복구할 계약 수량을 확인해야 합니다.")
                if self.state.get("symbol") != symbol or self.state.get("schedule") != plan.public():
                    raise RehearsalError("복구 설정이 저장된 종목·일정과 다릅니다.")
            if not self.state or self.state.get("phase") in TERMINAL:
                raise RehearsalError("이어갈 미완료 시험이 없습니다.")
            if self.state["day"] != self.now().strftime("%Y%m%d"):
                raise RehearsalError("지난 거래일의 미완료 시험입니다. HTS에서 주문·잔고를 확인하세요.")
        else:
            if guard.state and guard.state.get("phase") not in TERMINAL:
                raise RehearsalError("미완료 시험이 있습니다. --demo-orders --resume으로 대조하세요.")
            if self.day_record is not None and self.day_record.exists():
                raise RehearsalError("이 계좌의 같은 거래일·진입 시각 전략은 이미 실행됐습니다. 중복 진입을 차단합니다.")
            self.state = {"version": 1, "phase": "preparing", "mode": "DEMO", "symbol": symbol,
                "quantity": quantity, "purpose": "strategy" if day_record is not None else "rehearsal",
                "day": plan.entry.strftime("%Y%m%d"), "schedule": plan.public(),
                "result_directory": str(log.directory), "legs": [], "entry": None,
                "exit": None, "baseline_ids": [], "signal": None, "flat_verified": False}
            if recovery_policy is not None:
                self.state.update(recovery_policy=asdict(recovery_policy), execution_id=uuid4().hex,
                                  scheduled_close=plan.exit.isoformat(), api_health="HEALTHY",
                                  api_observations={}, operator_attention=False, close_status="SCHEDULED")
            self.store()
        if recovery_policy is not None:
            self.broker._read_observer = self.observe_read
            self.broker._read_guard = self.check_read_budget

    @property
    def cached_exit_policy(self):
        return self.recovery_policy is not None and self.recovery_policy.mode == "scheduled_cached_once"

    def remember_position(self, snapshot):
        orders, positions = snapshot
        position = self.position(positions)
        self.store(last_verified_position=dict(position) if position else None,
                   position_verified_at=self.now().isoformat(),
                   last_reconciled_at=self.now().isoformat(),
                   cached_order_ids=[o["id"] for o in orders],
                   cached_exit_ready=bool(position))

    def cached_exit_quantity(self, pending_leg=None):
        """저장된 확정 보유만 사용. 전송 여부가 불명확한 기존 청산은 다시 보내지 않습니다."""
        self._verify_owner()
        self.check_recovery_clock()
        if not self.cached_exit_policy or not self.state.get("cached_exit_ready"):
            raise OrderNotSent("confirmed_position_cache_missing")
        if self.state.get("operator_attention") or self.state.get("cached_exit_attempted"):
            raise OrderNotSent("cached_exit_already_attempted_or_blocked")
        entry_index = self.state.get("entry")
        if entry_index is None:
            raise OrderNotSent("confirmed_entry_missing")
        entry = self.state["legs"][entry_index]
        if entry.get("not_sent") or not self.settled(entry.get("observation")):
            raise OrderNotSent("entry_outcome_unverified")
        for leg in self.state["legs"]:
            if leg is pending_leg:
                continue
            if leg["stage"] == "exit" or not self.settled(leg.get("observation")):
                raise OrderNotSent("existing_order_unverified")
        position = self.state.get("last_verified_position")
        if not isinstance(position, dict):
            raise OrderNotSent("confirmed_position_cache_missing")
        quantity = position.get("quantity")
        stamp = datetime.fromisoformat(self.state["position_verified_at"])
        if (type(quantity) is not int or not 1 <= quantity <= self.quantity
                or position.get("side") != entry["side"] or position.get("symbol") != self.symbol
                or position.get("closable") != quantity or abs(self.expected_position()) != quantity
                or stamp.date() != self.now().date() or stamp > self.now()
                or not isinstance(self.state.get("cached_order_ids"), list)):
            raise OrderNotSent("confirmed_position_cache_mismatch")
        return quantity

    def enable_cached_exit(self, failure, pending_leg=None):
        quantity = self.cached_exit_quantity(pending_leg)
        self.store(exit_reason="scheduled_cached_fallback", exit_submission_unverified=True,
                   last_read_error={"api": failure.api, "reason": failure.reason})
        self._cached_exit_selected = True
        self.log.emit("cached_exit_selected", quantity=quantity,
                      position_verified_at=self.state["position_verified_at"],
                      reason=failure.reason, api=failure.api,
                      assumption="이 프로그램 외 주문이 없으며 저장한 보유 수량이 유지됨")
        return quantity

    def store(self, **updates):
        self.state.update(updates)
        self.state["updated_at"] = self.now().isoformat()
        if self.state.get("recovery_policy") is not None:
            phase = self.state["phase"]
            self.state["strategy_status"] = ({"entry_pending": "ENTRY_PENDING", "holding": "HOLDING",
                "exit_pending": "CLOSE_PENDING", "attention": "ATTENTION"}.get(phase,
                "COMPLETED" if phase in TERMINAL else "WAITING"))
            if phase == "holding" and self.now() >= self.plan.exit:
                self.state["strategy_status"] = "CLOSE_DUE"
            self.state["state_sha256"] = state_digest(self.state)
        self.guard.save(self.state)

    def observe_read(self, api, health, reason):
        item = self.state.setdefault("api_observations", {}).setdefault(api, {})
        item.update(health=health, observed_at=self.now().isoformat(), reason=reason)
        if health == "HEALTHY":
            item["last_success_at"] = self.now().isoformat()
        else:
            item["failures"] = item.get("failures", 0) + 1
            item.setdefault("first_failure_at", self.now().isoformat())
        if health != "HEALTHY":
            previous = self.state.get("api_health")
            self.state["api_health"] = ("DEGRADED" if health == "TRANSIENT_FAILURE" and
                                        previous in {"DEGRADED", "RECOVERING"} else health)
        elif all(v.get("health") == "HEALTHY" for v in self.state["api_observations"].values()):
            # Account validation remains a separate gate in verified_recovery_snapshot.
            self.state["api_health"] = "HEALTHY"
        self.store()

    def manual_attention(self, reason):
        """Never send/cancel from this path, including monitor or persistence failures."""
        try:
            if self.state.get("api_health") in {"TRANSIENT_FAILURE", "DEGRADED", "RECOVERING"}:
                self.state["api_health"] = "UNAVAILABLE"
            self.store(phase="attention", operator_attention=True, manual_reason=reason,
                       close_status="DUE_BLOCKED" if self.now() >= self.plan.exit else "SCHEDULE_BLOCKED",
                       scheduler_running=False, next_recovery_at=None, flat_verified=False)
            self.log.emit("manual_attention_required", reason=reason,
                          scheduled_close=self.state.get("scheduled_close"),
                          possible_open_position=True, external_notification_sent=False,
                          order_ids=[leg.get("id") for leg in self.state["legs"]])
        finally:
            print("[ATTENTION] 미청산 가능: 자동 주문 중지. HTS에서 잔고·미체결 확인 및 운영자 인계 필요. "
                  "프로세스 종료 후 예약 작업은 실행되지 않습니다. 사유=" + reason, flush=True)

    def check_recovery_clock(self):
        wall, mono = self.now(), self.monotonic()
        if wall.tzinfo is None or wall.utcoffset() is None:
            raise OrderNotSent("clock_timezone_missing")
        if wall.astimezone(KST).strftime("%Y%m%d") != self.state["day"]:
            raise OrderNotSent("trading_day_changed")
        drift = (wall-self._clock_wall).total_seconds() - (mono-self._clock_mono)
        if abs(drift) > 5 or mono < self._clock_mono:
            raise OrderNotSent("clock_discontinuity")

    def check_read_budget(self):
        self.check_recovery_clock()
        self.mark_close_due()
        limit = getattr(self, "_active_read_limit", None)
        if limit is not None and self.now() > limit:
            raise OrderNotSent("read_monitor_deadline_exceeded")

    def mark_close_due(self):
        if self.now() >= self.plan.exit and not self.state.get("close_due_observed_at"):
            self.store(close_due_observed_at=self.now().isoformat(), close_status="DUE")
            self.log.emit("scheduled_close_due", scheduled_at=self.plan.exit.isoformat(),
                          observed_at=self.now().isoformat(), api_health=self.state.get("api_health"))

    def verified_recovery_snapshot(self):
        self._verify_owner()
        snap = self.snapshot()
        self._validate_exit_snapshot(snap)
        self.remember_position(snap)
        return snap

    def recover_reads(self, failure):
        """Bounded read-only supervision. A transport recovery is not position verification."""
        policy = self.recovery_policy
        limit = policy.limit(self.plan)
        if self.state.get("close_operation_until"):
            limit = min(limit, datetime.fromisoformat(self.state["close_operation_until"]))
        self._active_read_limit = limit
        self.store(api_health="DEGRADED", outage_started_at=self.state.get("outage_started_at") or self.now().isoformat(),
                   recovery_limit=limit.isoformat(), scheduler_running=True)
        self.log.emit("degraded_entered", api=failure.api, reason=failure.reason, until=limit.isoformat())
        print("[DEGRADED] 조회 장애: 읽기 전용 복구 감시, 예정 청산 유지. 청산 완료는 보장되지 않습니다.", flush=True)
        attempt = 0
        while True:
            self.check_recovery_clock()
            self.mark_close_due()
            if self.now() >= limit:
                self.store(api_health="UNAVAILABLE")
                self.manual_attention("recovery_deadline_exhausted")
                return False
            delay = min(policy.max_interval_seconds, policy.interval_seconds * (2 ** min(attempt, 4)))
            target = min(self.now()+timedelta(seconds=delay), limit)
            self.store(next_recovery_at=target.isoformat())
            # Split at the schedule boundary even if the next poll is later.
            while self.now() < target:
                step = target
                if self.now() < self.plan.exit < step:
                    step = self.plan.exit
                self.sleep((step-self.now()).total_seconds())
                self.check_recovery_clock()
                self.mark_close_due()
            if self.now() > limit or (policy.mode == "bounded_delayed" and self.now() >= limit):
                self.store(api_health="UNAVAILABLE")
                self.manual_attention("recovery_deadline_exhausted")
                return False
            attempt += 1
            self.store(api_health="RECOVERING", recovery_attempts=self.state.get("recovery_attempts", 0)+1)
            self.log.emit("recovery_attempt", attempt=attempt, at=self.now().isoformat())
            try:
                self.verified_recovery_snapshot()
                self.check_recovery_clock()
                if self.now() > limit or (policy.mode == "bounded_delayed" and self.now() >= limit):
                    self.manual_attention("recovery_completed_after_deadline")
                    return False
                self.store(api_health="HEALTHY", next_recovery_at=None,
                           recovered_at=self.now().isoformat(), operator_attention=False)
                self._active_read_limit = None
                self.log.emit("recovery_succeeded", at=self.now().isoformat(), scheduled_close=self.plan.exit.isoformat())
                return True
            except TransientReadError as exc:
                self.store(api_health="DEGRADED", last_read_error={"api": exc.api, "reason": exc.reason})
                self.log.emit("recovery_failed", api=exc.api, reason=exc.reason, attempt=attempt)

    def hold_until_scheduled_close(self):
        if self.cached_exit_policy:
            self.store(exit_reason=self.state.get("exit_reason") or "scheduled")
            self.log.emit("holding_wait", until=self.plan.exit.isoformat(), periodic_api_reads=False)
            while self.now() < self.plan.exit:
                self.check_recovery_clock()
                self.sleep(min(30, (self.plan.exit-self.now()).total_seconds()))
            self.check_recovery_clock()
            self.mark_close_due()
            until = self.recovery_policy.limit(self.plan)
            if self.now() >= until:
                raise OrderNotSent("close_policy_deadline_exceeded")
            self.store(close_operation_until=until.isoformat())
            self._active_read_limit = until
            self.log.emit("exit_trigger", scheduled_at=self.plan.exit.isoformat(),
                          triggered_at=self.now().isoformat(),
                          delay_seconds=(self.now()-self.plan.exit).total_seconds())
            self.close()
            return
        quotes_done = False
        while self.now() < self.plan.exit:
            self.check_recovery_clock()
            self.sleep(min(30, (self.plan.exit-self.now()).total_seconds()))
            self.check_recovery_clock()
            self.mark_close_due()
            if self.now() < self.plan.exit:
                self.verified_recovery_snapshot()
                if not quotes_done and self.now() >= self.plan.exit-timedelta(seconds=30):
                    quotes_done = True
                    self.record_quotes("exit")
        self.mark_close_due()
        self.check_recovery_clock()
        if self.state.get("operator_attention"):
            raise OrderNotSent("manual_review_required")
        policy = self.recovery_policy
        if policy.mode == "scheduled_only" and (self.now()-self.plan.exit).total_seconds() > 2:
            raise OrderNotSent("scheduled_close_missed")
        if policy.mode == "bounded_delayed" and self.now() >= policy.limit(self.plan):
            raise OrderNotSent("delayed_close_deadline_exceeded")
        # Existing 180-second close budget is anchored once, never reset by recovery.
        end = min(self.plan.exit.replace(hour=15, minute=35, second=0, microsecond=0),
                  self.plan.exit+timedelta(seconds=180) if policy.mode == "scheduled_only" else
                  min(self.now()+timedelta(seconds=180), policy.limit(self.plan)))
        self.store(close_operation_until=self.state.get("close_operation_until") or end.isoformat())
        self._active_read_limit = datetime.fromisoformat(self.state["close_operation_until"])
        self.log.emit("exit_trigger", scheduled_at=self.plan.exit.isoformat(), triggered_at=self.now().isoformat(),
                      delay_seconds=(self.now()-self.plan.exit).total_seconds())
        self.close()

    def snapshot(self):
        orders = self.broker.orders()
        if self.cached_exit_policy and self.state.get("cached_exit_ready"):
            known = set(self.state.get("cached_order_ids", []))
            previous = {leg.get("id"): leg.get("observation") for leg in self.state["legs"]}
            conflict = any(o["symbol"] == self.symbol and (
                o["id"] not in known or o["remaining"] or
                previous.get(o["id"]) is not None and any(
                    o.get(key) != previous[o["id"]].get(key)
                    for key in ("filled", "quantity", "cancelled", "side", "date"))) for o in orders)
            if conflict:
                # 주문내역만 성공한 경우에도 상충한 새 정보를 과거 캐시로 덮지 않습니다.
                self.store(cached_exit_ready=False)
                self.log.emit("position_cache_invalidated", reason="new_or_changed_order_observed")
        positions = self.broker.positions()
        if len({o["id"] for o in orders}) != len(orders):
            raise SchemaError("중복 주문번호가 있어 대조할 수 없습니다.")
        self.log.emit("reconciliation", total_orders=len(orders), total_positions=len(positions),
                      orders=[o for o in orders if o["symbol"] == self.symbol],
                      positions=[p for p in positions if p["symbol"] == self.symbol])
        return orders, positions

    def position(self, positions):
        own = [p for p in positions if p["symbol"] == self.symbol and p["quantity"]]
        if len(own) > 1 or any(p["quantity"] > self.quantity for p in own):
            raise RehearsalError("시험 종목에 예상하지 못한 복수 포지션이 있습니다.")
        return own[0] if own else None

    def resolve(self, leg, orders):
        if not leg.get("id"):
            fresh = [o for o in orders if o["id"] not in leg["baseline_ids"] and o["kind"] == "1"]
            def within_request_window(order):
                stamp = order.get("exchange_received_time")
                if order.get("source") != "R" or not stamp:
                    return False
                try:
                    server_time = datetime.fromisoformat(self.now().strftime("%Y-%m-%d")+"T"+stamp).replace(tzinfo=KST)
                    requested = datetime.fromisoformat(leg.get("sent_at") or leg["intent_at"])
                except (TypeError, ValueError):
                    return False
                return requested-timedelta(seconds=2) <= server_time <= self.now()+timedelta(seconds=2)
            matches = [o for o in fresh if o["symbol"] == self.symbol and o["side"] == leg["side"]
                       and o["quantity"] == leg["quantity"] and o["date"] == self.state["day"] and within_request_window(o)]
            if len(fresh) == len(matches) == 1:
                leg["id"] = matches[0]["id"]
                self.store()
                self.log.emit("order_identified_after_uncertain_response", stage=leg["stage"], order_id=leg["id"])
            elif fresh:
                raise RehearsalError("응답 미확정 주문과 새 주문내역을 유일하게 연결할 수 없습니다.")
        matches = [o for o in orders if o["id"] == leg.get("id")]
        if not matches:
            return None
        order = matches[0]
        if (order["symbol"], order["side"], order["quantity"], order["kind"], order["date"]) != (self.symbol, leg["side"], leg["quantity"], "1", self.state["day"]):
            raise RehearsalError("주문내역이 요청한 종목·방향·수량·날짜와 다릅니다.")
        previous_filled = leg.get("observation", {}).get("filled", 0)
        if order["filled"] < previous_filled:
            raise SchemaError("누적 체결 수량이 이전 조회보다 줄었습니다.")
        if order["filled"] > previous_filled:
            leg.setdefault("first_fill_observed_at", self.now().isoformat())
            self.log.emit("fill_progress", stage=leg["stage"], order_id=leg["id"],
                          filled=order["filled"], remaining=order["remaining"], avg_price=order.get("avg_price"),
                          execution_price=order.get("execution_price"), fill_price=order.get("fill_price"),
                          price_source=order.get("price_source"),
                          avg_exec_price_status=order.get("avg_exec_price_status"),
                          avg_exec_price_error=order.get("avg_exec_price_error"))
        leg["observation"] = order
        leg["observed_at"] = self.now().isoformat()
        self.store()
        return order

    def expected_position(self):
        total = 0
        for leg in self.state["legs"]:
            filled = leg.get("observation", {}).get("filled", 0)
            total += filled * (1 if leg["side"] == "BUY" else -1)
        if self.state.get("external_close_qty") and self.state.get("entry") is not None:
            entry = self.state["legs"][self.state["entry"]]
            total -= self.state["external_close_qty"] * (1 if entry["side"] == "BUY" else -1)
        return total

    def consistent(self, positions):
        pos = self.position(positions)
        actual = 0 if not pos else pos["quantity"] * (1 if pos["side"] == "BUY" else -1)
        return actual == self.expected_position()

    def settled(self, order):
        if order is None or order["remaining"] != 0:
            return False
        quantity = order.get("quantity", self.quantity)
        return (order["filled"] + order["cancelled"] == quantity or
                order["filled"] == 0 and order["status"] in {"8", "9"})

    def reserve_day(self):
        """공유 잠금 안에서 예약 진입 시각별 실행 의도를 저장합니다."""
        if self.day_record is None:
            return
        self.day_record.parent.mkdir(parents=True, exist_ok=True)
        try:
            with self.day_record.open("x", encoding="utf-8") as stream:
                json.dump({"date": self.state["day"], "symbol": self.symbol,
                           "entry": self.plan.entry.isoformat(),
                           "result_directory": self.state["result_directory"],
                           "reserved_at": self.now().isoformat()}, stream, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
        except FileExistsError:
            raise RehearsalError("같은 거래일·진입 시각의 중복 진입을 차단합니다.") from None

    def poll(self, leg, seconds=20):
        deadline = self.monotonic() + seconds
        while self.monotonic() < deadline:
            try:
                orders, positions = self.snapshot()
                order = self.resolve(leg, orders)
                if order is None and leg.get("response_error") == "OrderRejected" and not leg.get("id") and self.consistent(positions):
                    return {"filled": 0, "remaining": 0, "cancelled": 0, "status": "9", "source": "rejected_response_and_reconciliation"}
                if self.settled(order) and self.consistent(positions):
                    leg.setdefault("settled_observed_at", self.now().isoformat())
                    if self.cached_exit_policy and leg["stage"] == "entry" and order["filled"]:
                        self.check_holding((orders, positions))
                        self.remember_position((orders, positions))
                    self.store()
                    return order
            except BrokerError as exc:
                if self.recovery_policy is not None:
                    raise
                self.log.emit("reconciliation_retry", stage=leg["stage"], reason=str(exc))
            self.sleep(1)
        return None

    def send(self, stage, side, orders, quantity=None):
        with order_action():
            if getattr(self, "_sending", False):
                raise OrderNotSent("reentrant_send")
            self._sending = True
            try:
                return self._send_locked(stage, side, orders, quantity)
            finally:
                self._sending = False

    def _verify_owner(self):
        expected = self.state.get("owner_fingerprint")
        if expected is None:
            if getattr(self.broker, "_requires_owner", False) is True:
                raise OrderNotSent("account_identity_missing")
            return  # isolated Mock sessions; execute_demo always binds the owner
        settings = self.broker.settings
        key = settings.get("NH_APP_KEY") if isinstance(settings, dict) else None
        if not isinstance(key, str) or hashlib.sha256(key.encode("utf-8")).hexdigest() != expected:
            raise OrderNotSent("account_identity_changed")

    def _validate_exit_snapshot(self, snapshot, *, pending_leg=None):
        orders, positions = snapshot
        for leg in self.state["legs"]:
            if leg is pending_leg or leg.get("not_sent"):
                continue
            order = self.resolve(leg, orders)
            if order is None and leg.get("response_error") == "OrderRejected" and not leg.get("id"):
                continue  # explicit rejection still requires full holding reconciliation below
            if not self.settled(order):
                raise OrderNotSent("existing_order_unverified")
        return self.check_holding((orders, positions))

    def _send_locked(self, stage, side, orders, quantity=None):
        self._verify_owner()
        quantity = quantity if quantity is not None else (self.quantity if stage == "entry" else abs(self.expected_position()))
        if type(quantity) is not int or not 1 <= quantity <= self.quantity:
            raise RehearsalError("확인된 주문 수량 범위를 벗어났습니다.")
        if stage == "entry":
            self.reserve_day()
        leg = {"stage": stage, "side": side, "quantity": quantity, "baseline_ids": [o["id"] for o in orders],
               "intent_at": self.now().isoformat(), "id": None, "cancel_sent": False}
        self.state["legs"].append(leg)
        self.state[stage] = len(self.state["legs"]) - 1
        self.store(phase=stage + "_pending", flat_verified=False)
        # 저장 자체가 지연된 경우에도 늦은 신규 진입을 하지 않습니다.
        if stage == "entry" and (self.now() - self.plan.entry).total_seconds() > 2:
            leg["not_sent"] = True
            self.store()
            self.log.emit("entry_not_sent", reason="주문 의도 저장 후 진입 허용 시각 초과")
            return leg
        # 상태를 먼저 저장한 뒤 한 번만 전송. 응답 미확정 시 내역부터 대조합니다.
        def final_guard():
            self._verify_owner()
            if self.recovery_policy is not None:
                self.check_recovery_clock()
                if self.state.get("operator_attention"):
                    raise OrderNotSent("manual_review_required")
                if stage == "exit":
                    until = self.state.get("close_operation_until")
                    if until is None or self.now() >= datetime.fromisoformat(until):
                        raise OrderNotSent("close_policy_deadline_exceeded")
            check_order_window(self.now(), self.state["day"], self.log, stage=stage,
                               deadline=getattr(self, "_close_deadline", None) if stage == "exit" else None,
                               monotonic=self.monotonic)
            if stage == "entry" and (self.now() - self.plan.entry).total_seconds() > 2:
                raise OrderNotSent("entry_deadline_exceeded")

        def pre_guard():
            final_guard()
            if stage == "exit":
                try:
                    if self.cached_exit_policy and getattr(self, "_cached_exit_selected", False):
                        current = self.cached_exit_quantity(pending_leg=leg)
                    else:
                        try:
                            latest = self.snapshot()
                        except (ReadAPIError, TransientReadError) as exc:
                            if not self.cached_exit_policy:
                                raise
                            current = self.enable_cached_exit(exc, pending_leg=leg)
                        else:
                            current = self._validate_exit_snapshot(latest, pending_leg=leg)
                            if self.cached_exit_policy:
                                self.remember_position(latest)
                    if current != quantity or side != ("SELL" if self.expected_position() > 0 else "BUY"):
                        raise OrderNotSent("exit_plan_changed")
                except OrderNotSent:
                    raise
                except (BrokerError, RehearsalError) as exc:
                    self.log.emit("exit_plan_rejected", error_type=type(exc).__name__,
                                  reason="latest_state_not_verified")
                    raise OrderNotSent("exit_revalidation_failed") from None
                if self.cached_exit_policy and getattr(self, "_cached_exit_selected", False):
                    leg["cached_fallback"] = True
                    self.store(cached_exit_attempted=True, exit_submission_unverified=True)
                    self.log.emit("cached_exit_dispatch", quantity=current, side=side,
                                  position_verified_at=self.state["position_verified_at"])
                else:
                    self.log.emit("exit_revalidated", quantity=current, side=side,
                                  checked_at=self.now().isoformat(), account_binding="app_key_fingerprint")
            final_guard()

        previous_pre = getattr(self.broker, "_pre_order_guard", None)
        previous_final = getattr(self.broker, "_final_order_guard", None)
        self.broker._pre_order_guard, self.broker._final_order_guard = pre_guard, final_guard
        try:
            final_guard()
            ack = self.broker.send_order(self.symbol, side, quantity)
            leg.update(id=ack["id"], sent_at=ack["sent_at"], received_at=ack["received_at"])
            self.log.emit("order_acknowledged", stage=stage, **ack)
            if stage == "exit" and self.recovery_policy is not None:
                self.state["exit_submission_unverified"] = True
                self.log.emit("close_submitted", order_id=ack["id"], at=ack["sent_at"])
        except (UnknownOrderOutcome, OrderRejected) as exc:
            leg["response_error"] = type(exc).__name__
            leg["sent_at"] = getattr(exc, "sent_at", None) or self.broker.last_request.get("sent_at")
            self.log.emit("order_response_needs_reconciliation", stage=stage, reason=str(exc))
        except OrderNotSent as exc:
            leg.update(not_sent=True, not_sent_reason=exc.reason, sent_at=None)
            self.store()
            self.log.emit("order_not_sent", stage=stage, reason=exc.reason)
            raise
        finally:
            self.broker._pre_order_guard, self.broker._final_order_guard = previous_pre, previous_final
            if stage == "exit":
                self._cached_exit_selected = False
        self.store()
        return leg

    def cancel_pending(self, leg):
        for _ in range(3):
            orders, positions = self.snapshot()
            order = self.resolve(leg, orders)
            if self.settled(order) and self.consistent(positions):
                if self.cached_exit_policy and leg["stage"] == "entry" and order["filled"]:
                    self.check_holding((orders, positions))
                    self.remember_position((orders, positions))
                return order
            if not order or not order["remaining"] or leg["cancel_sent"]:
                break
            if leg.get("cancel_attempts", 0) >= 3:
                break
            leg["cancel_sent"] = True
            leg["cancel_attempts"] = leg.get("cancel_attempts", 0) + 1
            self.store()
            try:
                ack = self.broker.cancel_order(order)
                leg["cancel_ack"] = ack
                self.log.emit("cancel_acknowledged", stage=leg["stage"], **ack)
            except OrderRejected as exc:
                # 명시적 거절은 새 잔량을 조회한 뒤 제한적으로 다시 취소합니다.
                leg["cancel_sent"] = False
                leg["cancel_rejected"] = True
                self.store()
                self.log.emit("cancel_rejected", stage=leg["stage"], reason=str(exc))
                self.sleep(1)
                continue
            except UnknownOrderOutcome as exc:
                # 취소 응답 유실은 이미 접수됐을 수 있으므로 다시 보내지 않습니다.
                self.log.emit("cancel_needs_reconciliation", reason=str(exc))
            self.store()
            break
        return self.poll(leg)

    def finish(self, phase):
        orders, positions = self.snapshot()
        active = [o for o in orders if o["symbol"] == self.symbol and o["remaining"] > 0]
        if self.position(positions) or active:
            raise RehearsalError("청산 완료 조건인 잔고 0·관련 미체결 없음이 확인되지 않았습니다.")
        self.store(phase=phase, flat_verified=True, finished_at=self.now().isoformat(),
                   exit_submission_unverified=False, cached_exit_ready=False)
        self.log.emit("flat_verified", phase=phase, checked_at=self.state["finished_at"])
        if self.recovery_policy is not None:
            self.store(operator_attention=False, manual_reason=None, next_recovery_at=None,
                       close_status="VERIFIED", scheduler_running=False,
                       last_verified_position=None, position_verified_at=self.now().isoformat(),
                       last_reconciled_at=self.now().isoformat())
            self.log.emit("close_verified", phase=phase, at=self.now().isoformat())

    def preflight(self, signal):
        if not self.symbol.startswith(self.allowed_prefixes):
            raise RehearsalError("이 실행에서 허용된 국채선물 종목이 아닙니다.")
        orders, positions = self.snapshot()
        if any(p["quantity"] for p in positions) or any(o["remaining"] for o in orders):
            raise RehearsalError("기존 보유 또는 미체결 주문이 있어 신규 시험을 중단합니다.")
        price = self.broker.request("price", {"sym": self.symbol})
        expiry = str(price.get("lst_trd_dt", ""))
        if price.get("sym_exch") != self.symbol or not re.fullmatch(r"[0-9]{8}", expiry):
            raise RehearsalError("종목 또는 최종거래일 응답 확인 필요")
        if expiry <= self.state["day"]:
            raise RehearsalError("최종거래일이거나 만기가 지난 월물은 시험하지 않습니다.")
        multiplier = Decimal(str(price.get("mltplr", "")))
        if not multiplier.is_finite() or multiplier != Decimal("1000000"):
            raise RehearsalError("손익 계산용 거래승수 확인 필요")
        if signal["direction"] != "NO_TRADE" and self.broker.orderable(self.symbol, signal["direction"], price.get("last_pric")) < self.quantity:
            raise RehearsalError(f"신규 주문가능수량이 목표 {self.quantity}계약보다 적습니다.")
        self.broker.ensure_token(max(30, (self.plan.exit - self.now()).total_seconds() + 180))
        signal = {**signal, "planned_quantity": self.quantity if signal["direction"] != "NO_TRADE" else 0}
        self.store(signal=signal, baseline_ids=[o["id"] for o in orders], multiplier=str(multiplier),
                   tick_size="0.01", phase="ready")
        if self.now() >= self.plan.ready_by:
            raise RehearsalError("주문 전 준비가 진입 30초 전까지 끝나지 않았습니다.")
        return orders

    def check_holding(self, snapshot):
        orders, positions = snapshot
        entry = self.state["legs"][self.state["entry"]]
        position = self.position(positions)
        known = {leg.get("id") for leg in self.state["legs"]}
        unknown = [o for o in orders if o["symbol"] == self.symbol and o["kind"] == "1"
                   and o["id"] not in known and o["id"] not in self.state["baseline_ids"]]
        if self.cached_exit_policy:
            if any(o["symbol"] == self.symbol and o["remaining"] for o in orders):
                raise RehearsalError("미체결 주문이 있어 청산 수량을 확정할 수 없습니다.")
            opposite = "SELL" if entry["side"] == "BUY" else "BUY"
            external = []
            for order in unknown:
                stamp = order.get("exchange_received_time")
                try:
                    received = datetime.fromisoformat(self.plan.entry.strftime("%Y-%m-%d")+"T"+stamp).replace(tzinfo=KST)
                    entry_at = datetime.fromisoformat(entry.get("sent_at") or entry["intent_at"])
                except (TypeError, ValueError, KeyError):
                    raise RehearsalError("외부 주문 시각을 대조할 수 없습니다.") from None
                if (order["side"] != opposite or order.get("date") != self.state["day"]
                        or not self.settled(order) or order["filled"] <= 0
                        or not entry_at-timedelta(seconds=2) <= received <= self.now()+timedelta(seconds=2)):
                    raise RehearsalError("외부 주문이 완료된 청산인지 확인할 수 없습니다.")
                external.append(order)
            reduced = sum(o["filled"] for o in external)
            previous = self.state.get("external_close_qty", 0)
            own = sum(leg.get("observation", {}).get("filled", 0) * (1 if leg["side"] == entry["side"] else -1)
                      for leg in self.state["legs"])
            actual = 0 if position is None else position["quantity"]
            if (reduced < previous or reduced > own or actual != own-reduced
                    or position and (position["side"] != entry["side"] or position["closable"] != actual)):
                raise RehearsalError("확인된 체결·외부 청산 내역과 잔고가 일치하지 않습니다.")
            if reduced:
                self.store(external_close_qty=reduced, external_close_orders=external,
                           exit_reason="external_close" if actual == 0 else self.state.get("exit_reason", "scheduled"))
                if reduced != previous:
                    self.log.emit("external_close_reconciled", quantity=reduced, remaining=actual)
            return actual
        if unknown or any(o["symbol"] == self.symbol and o["remaining"] for o in orders):
            raise RehearsalError("시험 외 새 주문 또는 미체결이 있어 자동 반대 주문을 차단합니다.")
        if not self.consistent(positions) or not position or position["side"] != entry["side"] or position["closable"] != position["quantity"]:
            raise RehearsalError("확인된 체결 수량과 청산 가능한 잔고가 일치하지 않습니다.")
        return position["quantity"]

    def close(self, snapshot=None):
        with order_action():
            if getattr(self, "_closing", False):
                raise OrderNotSent("reentrant_close")
            self._closing = True
            try:
                return self._close_locked(snapshot)
            finally:
                self._closing = False

    def _close_locked(self, snapshot=None):
        self._verify_owner()
        if snapshot is not None:
            self.log.emit("exit_plan_discarded", reason="fresh_revalidation_required")
        snapshot = None
        entry = self.state["legs"][self.state["entry"]]
        opposite = "SELL" if entry["side"] == "BUY" else "BUY"
        deadline = self.monotonic() + 180
        if self.recovery_policy is not None:
            until = self.state.get("close_operation_until")
            if until is not None:
                deadline = min(deadline, self.monotonic()+max(0, (datetime.fromisoformat(until)-self.now()).total_seconds()))
        self._close_deadline = deadline
        while self.monotonic() < deadline:
            if self.state["exit"] is not None:
                if self.cached_exit_policy and self.state.get("cached_exit_attempted"):
                    return self.reconcile_exit_read_only()
                leg = self.state["legs"][self.state["exit"]]
                if leg.get("not_sent"):
                    raise OrderNotSent("previous_exit_not_sent_requires_review")
                order = self.poll(leg)
                if order is None:
                    order = self.cancel_pending(leg)
                if order is None:
                    raise RehearsalError("청산 주문 결과 미확정. 재주문하지 않습니다.")
                snapshot = None
            if self.expected_position() == 0:
                self.finish("completed")
                return
            check_order_window(self.now(), self.state["day"], self.log, stage="close_validation",
                               deadline=deadline, monotonic=self.monotonic)
            try:
                snapshot = self.snapshot()
            except (ReadAPIError, TransientReadError) as exc:
                if not self.cached_exit_policy:
                    raise
                remaining = self.enable_cached_exit(exc)
                snapshot = ([{"id": order_id} for order_id in self.state["cached_order_ids"]], [])
            else:
                remaining = self._validate_exit_snapshot(snapshot)
                if self.cached_exit_policy:
                    self.remember_position(snapshot)
                if remaining == 0:
                    self.finish("completed")
                    return
            check_order_window(self.now(), self.state["day"], self.log, stage="close_after_query",
                               deadline=deadline, monotonic=self.monotonic)
            if sum(leg["stage"] == "exit" for leg in self.state["legs"]) >= 3:
                break
            self.send("exit", opposite, snapshot[0], quantity=remaining)
            if self.cached_exit_policy and self.state.get("cached_exit_attempted"):
                return self.reconcile_exit_read_only()
            snapshot = None
        raise RehearsalError("청산 재시도 범위에서 잔고 0을 확인하지 못했습니다.")

    def record_quotes(self, stage):
        """주문 준비 단계의 호가를 기록. 실패해도 필요한 청산을 막지 않습니다."""
        if not self.capture_quotes:
            return
        requested_at = self.now().isoformat()
        try:
            body = self.broker.request("price-bid", {"sym": self.symbol, "exch_cd": "KSP"})
            if body.get("sym") != self.symbol or not isinstance(body.get("Occurs1"), list):
                raise SchemaError("호가 종목·응답 구조 확인 필요")
            observed_at = self.now().isoformat()
            levels = []
            for row in body["Occurs1"]:
                if not isinstance(row, dict):
                    raise SchemaError("호가 행 형식 확인 필요")
                bid = Decimal(str(row.get("occurs1_bid_best_pric", "0")))
                ask = Decimal(str(row.get("occurs1_ask_best_pric", "0")))
                if bid.is_finite() and ask.is_finite() and 0 < bid < ask:
                    levels.append({"bid": str(bid), "ask": str(ask),
                                   "bid_quantity": str(row.get("occurs1_bid_qty", "")),
                                   "ask_quantity": str(row.get("occurs1_ask_qty", ""))})
            best = levels[0] if levels else None
            spread = str((Decimal(best["ask"]) - Decimal(best["bid"])) / Decimal("0.01")) if best else None
            self.log.save(f"{stage}_quotes_{uuid4().hex[:8]}.json", {
                "requested_at": requested_at, "observed_at": observed_at,
                "exchange_quote_time": body.get("qt_tm"), "symbol": self.symbol,
                "spread_ticks": spread, "levels": levels, "market_response": body,
                "note": "주문 준비 단계 호가이며 실제 주문 시점의 체결 가격·잔량을 보장하지 않음"})
            self.log.emit("quotes_recorded", stage=stage, observed_at=observed_at,
                          exchange_quote_time=body.get("qt_tm"), best=best, spread_ticks=spread)
        except (BrokerError, ValueError, TypeError, InvalidOperation, OSError) as exc:
            self.log.emit("quotes_unavailable", stage=stage, error_type=type(exc).__name__)

    def run(self, signal=None, *, resume=False):
        if self.recovery_policy is None:
            return self._run_flow(signal, resume=resume)  # historical regression fixtures only
        if not self._monitor_lock.acquire(blocking=False):
            raise OrderNotSent("reentrant_recovery_monitor")
        if self._monitor_active:
            self._monitor_lock.release()
            raise OrderNotSent("reentrant_recovery_monitor")
        self._monitor_active = True
        try:
            if self.state["phase"] in TERMINAL:
                return
            if resume and self.state.get("operator_attention"):
                if self.cached_exit_policy and self.state.get("exit") is not None:
                    return self.reconcile_exit_read_only()
                self.manual_attention("saved_attention_requires_operator_review")
                return
            if (resume and self.state["exit"] is None and self.now() > self.plan.exit
                    and self.recovery_policy.mode == "scheduled_only"):
                # Scheduler wake tolerance is not permission to start a new late job on restart.
                self.manual_attention("scheduled_close_missed_on_resume")
                return
            self.store(scheduler_running=True)
            while True:
                try:
                    self.check_recovery_clock()
                    return self._run_flow(signal, resume=resume)
                except TransientReadError as exc:
                    self.store(last_read_error={"api": exc.api, "reason": exc.reason}, api_health="DEGRADED")
                    if self.state["entry"] is None:
                        self.store(phase="not_entered", operator_attention=False, scheduler_running=False,
                                   last_error="read_failure_before_entry", termination_reason="read_failure_before_entry")
                        return
                    if self.state["exit"] is not None:
                        # After an exit intent, never return to the fresh-order scheduler.
                        self.reconcile_exit_read_only()
                        return
                    if not self.recover_reads(exc):
                        return
                    resume = True
                except ReadAPIError:
                    if self.cached_exit_policy and self.state.get("exit") is not None:
                        self.reconcile_exit_read_only()
                        return
                    raise
        except (Exception, KeyboardInterrupt) as exc:
            if not self.state["legs"]:
                self.store(phase="not_entered", operator_attention=False, scheduler_running=False,
                           last_error=str(exc) if isinstance(exc, (BrokerError, RehearsalError)) else type(exc).__name__,
                           termination_reason="preparation_failed", last_diagnostic=getattr(exc, "diagnostic", None))
                self.log.emit("entry_not_attempted", error_type=type(exc).__name__)
                return
            if (isinstance(exc, KeyboardInterrupt) and self.state["phase"] == "holding"
                    and self.state.get("api_health") == "HEALTHY" and not self.state.get("operator_attention")):
                # Preserve the pre-existing explicit operator-stop cleanup; a read failure
                # never grants this permission. Latest state/time guards still apply.
                self._operator_stop_cleanup = True
                raise
            reason = (exc.reason if isinstance(exc, (OrderNotSent, ReadAPIError)) else
                      "schema_error" if isinstance(exc, SchemaError) else
                      "state_mismatch" if isinstance(exc, RehearsalError) else
                      "interrupted" if isinstance(exc, KeyboardInterrupt) else type(exc).__name__)
            if isinstance(exc, (SchemaError, ReadAPIError)):
                self.store(api_health="UNAVAILABLE")
            self.log.emit("close_blocked", reason=reason, at=self.now().isoformat())
            self.manual_attention(reason)
        finally:
            self._monitor_active = False
            self._monitor_lock.release()

    def reconcile_exit_read_only(self):
        """Unknown/partial exit recovery must not cancel or create another order."""
        policy = self.recovery_policy
        limit = policy.limit(self.plan)
        if self.cached_exit_policy:
            # 기한 후 재시작도 한 번은 대조합니다. 신규 주문·취소는 보내지 않습니다.
            self._active_read_limit = None
            while True:
                self.check_recovery_clock()
                try:
                    self._verify_owner()
                    orders, positions = self.snapshot()
                    settled = True
                    for leg in self.state["legs"]:
                        if leg.get("not_sent"):
                            continue
                        settled = self.settled(self.resolve(leg, orders)) and settled
                    if settled:
                        remaining = self.check_holding((orders, positions))
                        self.remember_position((orders, positions))
                        if remaining == 0:
                            self.finish("completed")
                            return
                    self.log.emit("exit_verification_pending", orders_settled=settled)
                except (ReadAPIError, TransientReadError) as exc:
                    self.store(api_health="DEGRADED", last_read_error={"api": exc.api, "reason": exc.reason})
                if self.now() >= limit:
                    self.manual_attention("exit_outcome_unverified")
                    return
                delay = min(policy.interval_seconds, (limit-self.now()).total_seconds())
                self.store(next_recovery_at=(self.now()+timedelta(seconds=delay)).isoformat())
                self.log.emit("recovery_attempt", domain="exit_read_only", delay_seconds=delay)
                self.sleep(delay)
        while True:
            self.check_recovery_clock()
            try:
                self._verify_owner()
                orders, positions = self.snapshot()
                for leg in self.state["legs"]:
                    if leg.get("not_sent"):
                        continue
                    if not self.settled(self.resolve(leg, orders)):
                        raise OrderNotSent("existing_order_unverified")
                if self.expected_position() != 0 or not self.consistent(positions):
                    raise OrderNotSent("exit_not_flat_requires_review")
                self.finish("completed")
                return
            except TransientReadError as exc:
                self.store(api_health="DEGRADED", last_read_error={"api": exc.api, "reason": exc.reason})
                if self.now() >= limit:
                    self.manual_attention("exit_outcome_unverified")
                    return
                delay = min(policy.interval_seconds, (limit-self.now()).total_seconds())
                self.store(next_recovery_at=(self.now()+timedelta(seconds=delay)).isoformat())
                self.log.emit("recovery_attempt", domain="exit_read_only", delay_seconds=delay)
                self.sleep(delay)

    def _run_flow(self, signal=None, *, resume=False):
        if not resume:
            orders = self.preflight(signal)
            if signal["direction"] == "NO_TRADE":
                self.reserve_day()
                self.log.emit("entry_skipped", reason="관측수익률 0: 미거래 규칙")
                self.finish("no_trade")
                return
            self.wait(self.plan.ready_by-timedelta(seconds=15))
            self.record_quotes("entry")
            orders, positions = self.snapshot()
            if any(p["quantity"] for p in positions) or any(o["remaining"] for o in orders):
                raise RehearsalError("진입 직전 재확인에서 보유·미체결이 발견됐습니다.")
            self.store(baseline_ids=[o["id"] for o in orders])
            if self.now() >= self.plan.ready_by:
                raise RehearsalError("진입 직전 재확인이 준비 마감 시각을 넘겼습니다.")
            trigger = self.wait(self.plan.entry)
            late = (trigger - self.plan.entry).total_seconds()
            self.log.emit("entry_trigger", scheduled_at=self.plan.entry.isoformat(), triggered_at=trigger.isoformat(), delay_seconds=late)
            if late > 2:
                self.finish("not_entered")
                return
            leg = self.send("entry", signal["direction"], orders)
        else:
            if self.state["entry"] is None:
                self.store(phase="not_entered")
                self.log.emit("resume_no_entry", reason="전송 전 중단. 늦은 신규 주문은 하지 않습니다.")
                return
            leg = self.state["legs"][self.state["entry"]]
            # 이미 청산 요청까지 했다면 과거 진입 잔고와 비교하지 않고 청산 내역부터 복구.
            if self.state["exit"] is not None:
                if self.recovery_policy is not None:
                    self.reconcile_exit_read_only()
                    return
                self.close()
                return
            if self.cached_exit_policy and self.state.get("phase") == "holding" and self.state.get("cached_exit_ready"):
                self.hold_until_scheduled_close()
                return
        if leg.get("not_sent"):
            self.finish("not_entered")
            return
        order = self.poll(leg)
        if order is None:
            order = self.cancel_pending(leg)
        if order is None:
            raise RehearsalError("진입 주문 결과 미확정. 자동 중복 주문을 차단합니다.")
        if order["filled"] == 0:
            self.finish("entry_unfilled")
            return
        self.store(phase="holding")
        self.log.emit("entry_fill_verified", order=order, verified_at=self.now().isoformat())
        if self.recovery_policy is not None:
            self.hold_until_scheduled_close()
            return
        # 청산 직전까지 보유·주문내역을 대조하고 마지막 30초는 시간 대기에 사용.
        prepare_exit = self.plan.exit - timedelta(seconds=30)
        while self.now() < prepare_exit:
            self.sleep(min(30, (prepare_exit - self.now()).total_seconds()))
            if self.now() < prepare_exit:
                self.check_holding(self.snapshot())
        self.broker.ensure_token(max(30, (self.plan.exit - self.now()).total_seconds() + 180))
        self.record_quotes("exit")
        snapshot = self.snapshot()
        self.check_holding(snapshot)
        checked = self.now()
        trigger = self.wait(self.plan.exit)
        self.log.emit("exit_trigger", scheduled_at=self.plan.exit.isoformat(), triggered_at=trigger.isoformat(),
                      delay_seconds=(trigger-self.plan.exit).total_seconds())
        if (self.now()-checked).total_seconds() > 45:
            snapshot = None
        self.close(snapshot)

    def abort(self):
        """오류·중단 시 확인 가능한 본 시험 포지션만 정리. 불명확하면 보류."""
        if self.state["phase"] in TERMINAL:
            return
        if not self.state["legs"]:
            self.store(phase="not_entered", operator_attention=False, scheduler_running=False,
                       termination_reason="preparation_failed")
            return
        if self.recovery_policy is not None:
            if not getattr(self, "_operator_stop_cleanup", False):
                self.manual_attention("runner_stopped_no_automatic_liquidation")
                return
            self._operator_stop_cleanup = False
            limit = min(self.now()+timedelta(seconds=180),
                        self.plan.exit.replace(hour=15, minute=35, second=0, microsecond=0))
            self.store(close_operation_until=limit.isoformat(), emergency_reason="explicit_operator_stop_healthy",
                       exit_reason="explicit_operator_stop")
            self._active_read_limit = limit
            self.log.emit("existing_operator_stop_cleanup", reason="explicit_operator_stop_healthy")
        if not self.state["legs"]:
            self.store(phase="not_entered")
            return
        try:
            if self.state["exit"] is not None:
                self.close()
                return
            entry = self.state["legs"][self.state["entry"]]
            if entry.get("not_sent"):
                self.finish("not_entered")
                return
            order = self.poll(entry) or self.cancel_pending(entry)
            if order is None:
                raise RehearsalError("진입 결과가 불명확해 반대 주문 수량을 확정할 수 없습니다.")
            if order["filled"] > 0:
                self.log.emit("early_exit", reason="실행 오류 또는 사용자 중단에 따른 조기 청산")
                self.close()
            else:
                self.finish("entry_unfilled")
        except (Exception, KeyboardInterrupt) as exc:
            reason = str(exc) if isinstance(exc, (RehearsalError, BrokerError)) else type(exc).__name__
            try:
                self.store(phase="attention", last_error=reason)
                self.log.emit("attention_required", reason=reason, flat_verified=False)
            finally:
                print("청산 완료를 확인하지 못했습니다. HTS에서 잔고·미체결을 확인하거나 --demo-orders --resume으로 대조하세요.", flush=True)

    def report(self, *, suffix=""):
        if suffix not in {"", "_corrected"}:
            raise RehearsalError("지원하지 않는 보고서 접미사")
        state = self.state
        entry = state["legs"][state["entry"]] if state["entry"] is not None else {}
        exits = [leg for leg in state["legs"] if leg["stage"] == "exit"]
        sent_exits = [leg for leg in exits if not leg.get("not_sent")]
        first_exit = next((leg for leg in sent_exits if leg.get("sent_at")), {})
        last_exit = next((leg for leg in reversed(sent_exits)
                          if leg.get("observation", {}).get("filled", 0)), {})
        opened = entry.get("observation", {})
        closed = [leg.get("observation", {}) for leg in sent_exits]
        entry_qty = opened.get("filled", 0)
        exit_qty = sum(order.get("filled", 0) for order in closed)
        external_qty = state.get("external_close_qty", 0)
        if type(external_qty) is not int or external_qty < 0:
            external_qty = 0  # An invalid historical annotation cannot verify closure.
        def displayed_price(order):
            if not order.get("filled", 0):
                return None
            return (verified_order_average(order)
                    or positive_price(order.get("execution_price"), required=False)
                    or positive_price(order.get("fill_price"), required=False))

        def weighted_exit(price_of):
            if not exit_qty or not all(price_of(order) for order in closed if order.get("filled", 0)):
                return None
            return sum(Decimal(price_of(order)) * order["filled"]
                       for order in closed if order.get("filled", 0))

        entry_price = displayed_price(opened)
        exit_amount = weighted_exit(displayed_price)
        entry_vwap = verified_order_average(opened) if entry_qty else None
        exit_average_amount = weighted_exit(verified_order_average)
        exit_price = exit_amount / exit_qty if exit_amount is not None else None
        exit_vwap = exit_average_amount / exit_qty if exit_average_amount is not None else None
        price_basis = "unavailable"
        if entry_price is not None and exit_price is not None:
            price_basis = "average" if entry_vwap is not None and exit_vwap is not None else "reported_execution"
        close_accounted = (state["phase"] == "completed" and state["flat_verified"]
                           and entry_qty == exit_qty + external_qty and entry_qty > 0
                           and self.settled(opened) and all(order and self.settled(order) for order in closed))
        # External reductions can prove a flat account without proving this run's P&L.
        can_calculate = close_accounted and external_qty == 0
        execution_status = state["phase"]
        if execution_status == "completed" and not close_accounted:
            execution_status = "unverified"
        filled_orders = [order for order in [opened, *closed] if order.get("filled", 0)]
        invalid_average = any(order.get("avg_exec_price_status") == "invalid" or
                              ("raw_avg_exec_price" in order and
                               parse_average_price(order, "raw_avg_exec_price")["status"] == "invalid")
                              for order in filled_orders)
        price_verification_status = ("invalid" if invalid_average else
            "not_applicable" if execution_status in {"no_trade", "entry_unfilled", "not_entered"} and not filled_orders else
            "verified" if can_calculate and entry_vwap is not None and exit_vwap is not None else "unverified")

        def calculate(open_price, close_amount):
            if not can_calculate or open_price is None or close_amount is None:
                return None, None, None
            difference = (close_amount - Decimal(open_price) * entry_qty) * (1 if entry["side"] == "BUY" else -1)
            contract_ticks = difference / Decimal(state["tick_size"])
            return (str(difference * Decimal(state["multiplier"])),
                    str(contract_ticks / entry_qty), str(contract_ticks))

        gross, ticks, contract_ticks = calculate(entry_vwap, exit_average_amount)
        reference, reference_ticks, reference_contract_ticks = (None, None, None)
        if price_basis == "reported_execution":
            reference, reference_ticks, reference_contract_ticks = calculate(entry_price, exit_amount)
        pnl_status = ("평균 체결가 기준, 비용 차감 전" if gross is not None else
                      "일반 체결가 기준 참고손익: 다계약 가중평균 체결가 미확인" if reference is not None else
                      "미확인: 체결 수량·가격 또는 청산 완료 조건 부족")

        def delay(leg, target, field="sent_at"):
            value = leg.get(field)
            return round((datetime.fromisoformat(value) - target).total_seconds(), 6) if value else None

        entry_delay, exit_delay = delay(entry, self.plan.entry), delay(first_exit, self.plan.exit)

        exit_reason = state.get("exit_reason")
        early_exit = (exit_delay is not None and exit_delay < 0) or exit_reason == "explicit_operator_stop"
        early_exit = early_exit or state.get("emergency_reason") == "explicit_operator_stop_healthy"
        if state["phase"] in {"no_trade", "entry_unfilled", "not_entered"} and not entry_qty:
            exit_outcome = state["phase"]
        elif not close_accounted:
            exit_outcome = "unresolved"
        elif early_exit:
            exit_outcome = "early_close"
        elif external_qty and exit_qty:
            exit_outcome = "mixed_close"
        elif external_qty:
            exit_outcome = "external_close"
        elif exit_reason == "scheduled_cached_fallback":
            exit_outcome = "scheduled_close_cached_fallback"
        else:
            exit_outcome = "scheduled_close"
        outcome_labels = {
            "scheduled_close": "예약 청산 확인",
            "scheduled_close_cached_fallback": "조회 장애 후 저장 수량으로 예약 청산 확인",
            "early_close": "예정 시각 전 조기 청산 확인",
            "external_close": "프로그램 외부 청산 확인",
            "mixed_close": "외부 감소와 프로그램 청산을 함께 확인",
            "unresolved": "거래 종료 미확인",
            "no_trade": "신호 없음: 미거래",
            "entry_unfilled": "진입 미체결 종료",
            "not_entered": "주문 진입 없이 종료",
        }
        if not exits:
            exit_order_status = "not_required" if state["flat_verified"] else "not_requested"
        elif not sent_exits:
            exit_order_status = "not_sent"
        elif closed and all(order and self.settled(order) for order in closed) and exit_qty:
            exit_order_status = "fills_confirmed" if close_accounted else "fills_confirmed_remainder_unverified"
        elif any(leg.get("response_error") == "UnknownOrderOutcome" and not leg.get("id")
                 and not leg.get("observation") for leg in sent_exits):
            exit_order_status = "response_unknown"
        elif exit_qty:
            exit_order_status = "partial_fills_observed"
        elif any(leg.get("id") for leg in sent_exits):
            exit_order_status = "acknowledged_fills_unverified"
        elif all(leg.get("response_error") == "OrderRejected" for leg in sent_exits):
            exit_order_status = "rejected"
        else:
            exit_order_status = "submission_unverified"
        order_status_labels = {
            "not_required": "추가 청산 주문 불필요",
            "not_requested": "청산 주문 요청 없음", "not_sent": "청산 주문 미전송",
            "fills_confirmed": "청산 체결 및 종료 확인",
            "fills_confirmed_remainder_unverified": "체결 확인, 최종 잔여 포지션 미확인",
            "response_unknown": "전송 시도 후 응답 불명: 재전송 금지",
            "partial_fills_observed": "일부 체결 확인, 종료 미확인",
            "acknowledged_fills_unverified": "주문번호 확인, 체결 미확인",
            "rejected": "청산 주문 거절", "submission_unverified": "청산 전송 결과 미확인",
        }
        termination_reason = (state.get("manual_reason") or state.get("last_error")
                              or state.get("emergency_reason") or exit_reason or exit_outcome)
        latest_position = state.get("last_verified_position")
        position_at = state.get("position_verified_at")
        last_quantity = latest_position.get("quantity") if isinstance(latest_position, dict) else (0 if position_at else None)
        last_side = latest_position.get("side") if isinstance(latest_position, dict) else None
        last_fill_time = last_exit.get("observation", {}).get("exchange_filled_time")
        actual_exit = None
        if last_fill_time:
            try:
                actual_exit = datetime.fromisoformat(
                    datetime.strptime(state["day"], "%Y%m%d").date().isoformat() + "T" + last_fill_time
                ).replace(tzinfo=KST).isoformat()
            except (ValueError, TypeError):
                pass  # Preserve the raw server field below; do not invent an actual fill time.
        outcome_fields = {
            "exit_outcome": exit_outcome, "exit_outcome_label": outcome_labels[exit_outcome],
            "exit_reason": exit_reason, "termination_reason": termination_reason,
            "scheduled_exit": self.plan.exit.isoformat(), "actual_exit": actual_exit,
            "exit_verified_at": state.get("finished_at") if state["flat_verified"] else None,
            "exit_order_status": exit_order_status, "exit_order_status_label": order_status_labels[exit_order_status],
            "exit_submission_unverified": exit_order_status in {"response_unknown", "submission_unverified"},
            "external_close_quantity": external_qty,
            "remaining_position_quantity": 0 if state["flat_verified"] else None,
            "remaining_position_verified": bool(state["flat_verified"]),
            "last_verified_position_quantity": last_quantity,
            "last_verified_position_side": last_side, "last_verified_position_at": position_at,
            "error": state.get("last_error"),
        }
        public_legs = []
        for leg in state["legs"]:
            public = {k: v for k, v in leg.items() if k != "baseline_ids"}
            if leg.get("sent_at"):
                sent = datetime.fromisoformat(leg["sent_at"])
                public["first_fill_observed_delay_seconds"] = delay(leg, sent, "first_fill_observed_at")
                public["settled_observed_delay_seconds"] = delay(leg, sent, "settled_observed_at")
            public_legs.append(public)
        result = {"mode": "DEMO", "symbol": self.symbol, "date": state["day"], "status": state["phase"],
            "execution_status": execution_status, "price_verification_status": price_verification_status,
            "purpose": state.get("purpose", "rehearsal"), "planned_quantity": self.quantity,
            "schedule": state["schedule"], "signal": state.get("signal"),
            "entry": public_legs[state["entry"]] if state["entry"] is not None else {},
            "exit": public_legs[state["exit"]] if state["exit"] is not None else {},
            "legs": public_legs, "flat_verified": state["flat_verified"],
            "entry_quantity": entry_qty, "exit_quantity": exit_qty,
            "entry_price": entry_price, "exit_price": str(exit_price) if exit_price is not None else None,
            "entry_vwap": entry_vwap, "exit_vwap": str(exit_vwap) if exit_vwap is not None else None,
            "price_basis": price_basis,
            "price_note": "exec_pric 기준 참고가격. avg_exec_pric은 미사용(0 정상). 주문별 VWAP 미검증; 여러 청산 주문 참고가는 최종 체결수량으로 가중합산.",
            "entry_send_delay_seconds": entry_delay, "exit_send_delay_seconds": exit_delay,
            "send_timing_ok": all(v is not None and 0 <= v <= 2 for v in (entry_delay, exit_delay)),
            "gross_pnl_krw": gross, "gross_pnl_ticks": ticks, "gross_pnl_contract_ticks": contract_ticks,
            "reference_pnl_krw": reference, "reference_pnl_ticks": reference_ticks,
            "reference_pnl_contract_ticks": reference_contract_ticks,
            "pnl_status": pnl_status,
            "tick_metric": "gross_pnl_ticks는 계약당 평균 손익 틱, gross_pnl_contract_ticks는 수량을 반영한 합계",
            "fees_krw": None, "net_pnl_krw": None,
            "fee_status": "확인 불가: 비용 차감 후 손익은 계산하지 않음", "error": state.get("last_error")}
        result.update(outcome_fields)
        if state.get("external_close_orders"):
            result["external_close_orders"] = state["external_close_orders"]
        if state.get("price_recovery"):
            result["price_recovery"] = state["price_recovery"]
        if state.get("recovery_policy") is not None:
            result["recovery"] = {k: state.get(k) for k in (
                "execution_id", "strategy_status", "api_health", "recovery_policy", "scheduled_close",
                "close_status", "close_operation_until", "operator_attention", "manual_reason",
                "outage_started_at", "recovered_at", "next_recovery_at", "recovery_attempts",
                "api_observations", "last_verified_position", "position_verified_at", "last_reconciled_at")}
            result["possible_open_position"] = not state["flat_verified"]
            result["external_notification_sent"] = False
            result["scheduler_runs_after_process_exit"] = False
        result = redact(result, self.log.secrets)
        self.log.save(f"summary{suffix}.json", result)
        fields = {"date": state["day"], "symbol": self.symbol, "status": state["phase"],
            "execution_status": execution_status, "price_verification_status": price_verification_status,
            "planned_quantity": self.quantity, "side": entry.get("side"), "entry_sent_at": entry.get("sent_at"),
            "entry_filled_time": opened.get("exchange_filled_time"), "entry_price": entry_price,
            "entry_quantity": entry_qty, "exit_sent_at": first_exit.get("sent_at"),
            "exit_filled_time": last_exit.get("observation", {}).get("exchange_filled_time"),
            "exit_price": result["exit_price"], "exit_quantity": exit_qty,
            "entry_vwap": result["entry_vwap"], "exit_vwap": result["exit_vwap"], "price_basis": price_basis,
            "gross_pnl_krw": gross, "reference_pnl_krw": reference,
            "reference_pnl_ticks": reference_ticks, "reference_pnl_contract_ticks": reference_contract_ticks,
            "pnl_status": pnl_status,
            "gross_pnl_ticks": ticks, "gross_pnl_contract_ticks": contract_ticks,
            "fees_krw": None, "net_pnl_krw": None, "flat_verified": state["flat_verified"],
            "entry_send_delay_seconds": entry_delay, "exit_send_delay_seconds": exit_delay}
        fields.update(outcome_fields)
        fields = redact(fields, self.log.secrets)
        with (self.log.directory / f"trades{suffix}.csv").open("x", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(fields))
            writer.writeheader()
            writer.writerow(fields)
        def show(value):
            return "미확인" if value is None else format(Decimal(str(value)).normalize(), "f")

        lines = ["# 국내 국채선물 모의 실행 결과", "", f"- 종목: {self.symbol}", f"- 목표 수량: {self.quantity}계약",
                 f"- 결과: {state['phase']}", f"- 잔고 0·관련 미체결 없음 확인: {state['flat_verified']}",
                 f"- 종료 구분: {outcome_fields['exit_outcome_label']}",
                 f"- 종료 사유: {termination_reason}",
                 f"- 청산 주문 상태: {outcome_fields['exit_order_status_label']}",
                 f"- 예정 청산 시각: {outcome_fields['scheduled_exit']}",
                 f"- 실제 마지막 자체 청산 체결 시각(서버): {actual_exit or '미확인'}",
                 f"- 잔고 0·미체결 없음 확인 시각(PC): {outcome_fields['exit_verified_at'] or '미확인'}",
                 f"- 최종 잔여 수량: {show(outcome_fields['remaining_position_quantity'])}",
                 f"- 마지막 확인 잔고: {last_side or '-'} {show(last_quantity)}계약 / {position_at or '미확인'} (현재 잔고 보장 아님)",
                 f"- 외부에서 감소한 확정 수량: {external_qty}계약",
                 f"- 실행 오류: {state.get('last_error') or '없음'}",
                 f"- 실행 상태 / 가격 검증 상태: {execution_status} / {price_verification_status}",
                 f"- 진입 체결 수량 / 표시 체결가: {entry_qty} / {show(entry_price)}",
                 f"- 청산 체결 합계 / 표시 체결가: {exit_qty} / {show(result['exit_price'])}",
                 f"- 진입 / 청산 가중평균 체결가: {show(result['entry_vwap'])} / {show(result['exit_vwap'])}",
                 f"- 목표 대비 진입 전송 지연: {entry_delay}초", f"- 최초 청산 전송 지연: {exit_delay}초"]
        if gross is not None:
            lines.append(f"- 비용 차감 전 손익: {show(gross)}원 / 계약당 평균 {show(ticks)}틱")
        elif reference is not None:
            lines.append(f"- 일반 체결가 기준 참고손익: {show(reference)}원 / 계약당 {show(reference_ticks)}틱 (비용 차감 전)")
            lines.append("- 다계약 가중평균 체결가가 없어 실제 평균 체결가 기준 손익은 미확인")
        else:
            lines.append("- 손익: 미확인 (체결 수량·가격 또는 청산 완료 조건 부족)")
        lines += ["- 수수료·순손익: 확인 불가", "",
                  "일반 체결가와 평균체결가 원본은 summary 파일의 legs에서 확인합니다.",
                  "일반 체결가가 여러 체결 중 마지막 가격일 수 있어, 평균 미확인 시 참고손익과 평균 기준 손익을 구분합니다.",
                  "주문 전송·체결 확인 시각은 PC, 거래소 체결 시각은 서버 기준입니다. 두 시각의 차이를 체결 지연으로 해석하지 않습니다."]
        if state.get("price_recovery"):
            lines += ["", "기존 실행 기록과 저장된 재조회 응답으로 가격만 보완한 보고서입니다. 신규 주문·조회는 하지 않았습니다.",
                      "원래 신호 시각과 체결 시각·수량은 변경하지 않았습니다."]
        if state.get("recovery_policy") is not None:
            lines += ["", f"- 전략 / API 상태: {state.get('strategy_status')} / {state.get('api_health')}",
                      f"- 예정 청산: {state.get('scheduled_close')}; 청산 상태: {state.get('close_status')}",
                      f"- 운영자 확인: {state.get('operator_attention')}; 사유: {state.get('manual_reason')}",
                      "- 외부 알림은 전송하지 않았습니다. 프로세스 종료 후 예약 작업은 실행되지 않습니다."]
            if not state["flat_verified"]:
                lines.append("- 경고: 미청산 포지션 가능. HTS에서 잔고·미체결 확인 및 수동 대응 필요.")
        (self.log.directory / f"summary{suffix}.md").write_text(
            "\n".join(redact(lines, self.log.secrets)) + "\n", encoding="utf-8")


def save_market_history(log, plan, symbol, authorization):
    """포지션 정리 뒤 분석용 분봉 저장. 실패해도 거래 종료 사실을 바꾸지 않습니다."""
    day = plan.entry.strftime("%Y%m%d")
    query = query_check("chart-minute", {"sym": symbol, "nght_tp": "1", "dcnt": "1",
        "inq_strt_dt": day, "inq_ed_dt": day, "strt_tm": "084500", "ed_tm": "235959",
        "req_qty": "9999", "cidx_yn": "0", "fut_cidx_exp_mod": "0", "nxt_key": "99999999"},
        authorization, log.secrets)
    log.save("post_trade_data.json", query)
    body = query.get("market_response", {})
    if query["status"] != "응답 수신" or body.get("sym") != symbol or not isinstance(body.get("Occurs1"), list):
        raise RehearsalError("거래 종료 후 분봉 조회 응답 확인 필요")
    columns = {"date": "occurs1_ref_dt", "time": "occurs1_exch_tm", "open": "occurs1_open_pric",
        "high": "occurs1_high_pric", "low": "occurs1_low_pric", "close": "occurs1_close_pric", "volume": "occurs1_cum_trd_qty"}
    rows = [{name: row.get(field) for name, field in columns.items()} for row in body["Occurs1"]
            if isinstance(row, dict) and str(row.get("occurs1_ref_dt")) == day]
    rows.sort(key=lambda row: str(row["time"]))
    with (log.directory / "prices.csv").open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(columns))
        writer.writeheader(); writer.writerows(rows)
    log.emit("post_trade_prices_saved", rows=len(rows), used_to_change_signal=False)


def execute_demo(args, log, plan):
    session = None
    ok = False
    with RuntimeGuard() as guard:
        quantity = getattr(args, "quantity", 1)
        strategy_run = getattr(args, "strategy_run", False)
        broker = DemoBroker(log, max_order_quantity=quantity)
        try:
            if args.resume and (not guard.state or guard.state.get("schedule") != plan.public()
                                or guard.state.get("symbol") != args.symbol
                                or guard.state.get("quantity", 1) != quantity):
                raise RehearsalError("복구할 상태가 변경됐습니다. 다시 실행하세요.")
            if not args.resume and guard.state and guard.state.get("phase") not in TERMINAL:
                raise RehearsalError("미완료 실행이 있습니다. 원래 실행 파일의 --demo-orders --resume으로 대조하세요.")
            if args.resume and (guard.state.get("purpose") == "strategy") != strategy_run:
                raise RehearsalError("저장된 실행을 시작한 파일의 --demo-orders --resume을 사용하세요.")
            broker.connect()
            owner = hashlib.sha256(broker.settings["NH_APP_KEY"].encode("utf-8")).hexdigest()
            if args.resume and guard.state.get("owner_fingerprint") != owner:
                raise RehearsalError("저장된 실행과 현재 모의 키가 다릅니다. 다른 계좌에는 주문하지 않습니다.")
            day_record = strategy_record_path(guard.directory, owner, plan) if strategy_run else None
            session = DemoSession(broker, log, guard, plan, args.symbol, resume=args.resume,
                                  quantity=quantity, allowed_prefixes=("A67",) if strategy_run else ("A65",),
                                  capture_quotes=strategy_run, day_record=day_record,
                                  recovery_policy=getattr(args, "recovery_policy", RecoveryPolicy()))
            if not args.resume:
                session.store(owner_fingerprint=owner)
            if args.resume:
                log.emit("resume_started", previous_results=session.state.get("result_directory"))
                session.run(resume=True)
            else:
                def refresh():
                    # 신호 조회에는 단기 유효성만 필요하며, 관측 시점에 다시 갱신한다.
                    # 청산까지의 유효성은 대기 이후 preflight에서 진입 전에 확인한다.
                    broker.ensure_token(30)
                    return broker.authorization
                signal = prepare_signal(log, plan, args.symbol, refresh, quantity=quantity)
                session.run(signal)
            ok = session.state["phase"] in {"completed", "no_trade"}
        except (Exception, KeyboardInterrupt) as exc:
            reason = str(exc) if isinstance(exc, (RehearsalError, BrokerError)) else type(exc).__name__
            log.best_effort = True
            try:
                log.emit("demo_error", reason=reason, error_type=type(exc).__name__,
                         diagnostic=getattr(exc, "diagnostic", None))
                print("실행 오류:", reason, flush=True)
            except Exception:
                print("오류 기록 저장 실패:", type(exc).__name__, flush=True)
            if session:
                try:
                    session.store(last_error=reason, last_diagnostic=getattr(exc, "diagnostic", None))
                except Exception:
                    print("상태 저장 실패. 기존 주문의 정리 가능 여부를 확인합니다.", flush=True)
                finally:
                    try:
                        session.abort()
                    except (Exception, KeyboardInterrupt):
                        print("자동 정리 완료를 확인하지 못했습니다. HTS에서 잔고·미체결을 즉시 확인하세요.", flush=True)
        finally:
            if session:
                try:
                    session.report()
                    if session.state["phase"] == "completed":
                        try:
                            save_market_history(log, plan, args.symbol, broker.authorization)
                        except Exception as price_error:
                            log.emit("post_trade_prices_unavailable", error_type=type(price_error).__name__)
                    log.emit("demo_finished", success=ok, phase=session.state["phase"],
                             orders_attempted_this_process=broker.orders_sent,
                             flat_verified=session.state["flat_verified"])
                except Exception:
                    ok = False
                    print("최종 보고서 저장 실패. 거래 상태:", session.state["phase"], flush=True)
    return ok


# 10년 국채선물 실행 명령

def contract_quantity(value):
    try:
        quantity = int(value)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError("계약 수량은 1~20의 정수입니다.") from None
    if not 1 <= quantity <= 20:
        raise argparse.ArgumentTypeError("계약 수량은 1~20의 정수입니다.")
    return quantity


def load_resume(args):
    """재시작은 저장된 종목·수량·시간을 사용하고 신규 진입을 만들지 않습니다."""
    state = json.loads((RUNTIME_DIR / "active.json").read_text(encoding="utf-8"))
    if not isinstance(state, dict) or state.get("version") != 1:
        raise RehearsalError("복구 상태 형식을 확인해야 합니다.")
    if state.get("phase") in TERMINAL:
        raise RehearsalError("복구할 미완료 전략 실행이 없습니다.")
    if state.get("purpose") != "strategy":
        raise RehearsalError("시험 코드의 미완료 상태입니다. 원래 시험 명령에 --resume을 붙여 복구하세요.")
    args.symbol, args.date = state["symbol"], state["day"]
    if type(state.get("quantity")) is not int:
        raise RehearsalError("저장된 계약 수량을 확인해야 합니다.")
    args.quantity = contract_quantity(state["quantity"])
    return Schedule(*(datetime.fromisoformat(state["schedule"][name])
                             for name in ("cutoff", "entry", "exit")))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbol", default=DEFAULT_SYMBOL, help="10년 국채선물 종목코드, 기본 A676C000")
    parser.add_argument("--quantity", type=contract_quantity, default=DEFAULT_QUANTITY, help="목표 계약 수량, 기본 10, 범위 1~20")
    parser.add_argument("--date", default=datetime.now(KST).strftime("%Y%m%d"), help="한국 거래일 YYYYMMDD, 기본 오늘")
    parser.add_argument("--cutoff", default="14:59", help="신호 관측 마감, 한국시간, 기본 14:59")
    parser.add_argument("--entry", default="15:00", help="진입 주문 전송 목표 시각")
    parser.add_argument("--exit", default="15:30", help="청산 주문 전송 목표 시각")
    parser.add_argument("--demo-orders", action="store_true", help="국내 모의계좌에 실제 시장가 주문 전송")
    parser.add_argument("--resume", action="store_true", help="미완료 전략 실행을 저장된 설정으로 복구")
    parser.add_argument("--recovery-policy", choices=("scheduled_cached_once", "scheduled_only", "bounded_delayed"),
                        default="scheduled_cached_once", help="기본: 조회 장애에도 저장한 확정 수량으로 청산 1회 시도")
    parser.add_argument("--recovery-interval", type=int, default=30, help="조회 소진 후 감시 간격, 최소 30초")
    parser.add_argument("--recovery-max-interval", type=int, default=60, help="감시 백오프 상한, 최대 300초")
    parser.add_argument("--delayed-close-until", help="승인된 지연 청산 상한 HH:MM, 최대 15:35 미만 전송")
    parser.add_argument("--recovery-approval", help="팀 승인 참조 ID (비밀정보 입력 금지)")
    args = parser.parse_args(argv)
    args.strategy_run = True
    try:
        if args.resume and not args.demo_orders:
            raise RehearsalError("--resume은 --demo-orders와 함께 사용합니다.")
        plan = load_resume(args) if args.resume else make_schedule(args.date, args.cutoff, args.entry, args.exit)
        args.recovery_policy = RecoveryPolicy(args.recovery_policy, args.recovery_interval,
                                             args.recovery_max_interval, args.delayed_close_until,
                                             args.recovery_approval)
        args.recovery_policy.limit(plan)
        if not re.fullmatch(r"A67[A-Za-z0-9]{3,17}", args.symbol):
            raise RehearsalError("과제 실행은 10년 국채선물(A67)만 지원합니다.")
        if plan.exit.strftime("%H%M%S") > "153200":
            raise RehearsalError("청산 확인 여유를 위해 청산 시각은 15:32 이내여야 합니다.")
        if args.demo_orders:
            now = datetime.now(KST)
            if args.date != now.strftime("%Y%m%d"):
                raise RehearsalError("주문 실행은 한국시간 오늘 거래일만 가능합니다.")
            if not args.resume and now >= plan.cutoff:
                raise RehearsalError("신호 관측 마감이 지났습니다. 다음 거래일에 관측 마감 전에 실행하세요.")
    except (ValueError, OSError, KeyError, TypeError, argparse.ArgumentTypeError) as exc:
        parser.error(str(exc) if isinstance(exc, (RehearsalError, argparse.ArgumentTypeError))
                     else "날짜·시간 또는 저장된 복구 상태를 확인하세요.")

    configuration = {"environment": "DEMO", "symbol": args.symbol, "quantity": args.quantity,
                     "recovery_policy": asdict(args.recovery_policy),
                     "schedule": plan.public(), "results": str(RESULT_DIR),
                     "signal_rule": "관측 마감까지 완성된 1분봉 종가가 전 거래일 종가보다 높으면 매수, 낮으면 매도, 같으면 미거래"}
    print(json.dumps(configuration, ensure_ascii=False, indent=2))
    if not args.demo_orders:
        print("설정 확인만 완료했습니다. 인증정보 읽기·서버 통신·주문은 하지 않았습니다.")
        print("실행: python week02/run.py --demo-orders")
        return 0

    log = Recorder("strategy_demo", plan, args.symbol, root=RESULT_DIR,
                          prefix="strategy", purpose="10년 국채선물 장마감 모멘텀 과제 운영")
    log.emit("strategy_configuration", **configuration, resumed=args.resume)
    print(f"국내 모의계좌에서 목표 {args.quantity}계약을 주문합니다. 실행 중 다른 주문을 넣지 마세요.", flush=True)
    try:
        ok = execute_demo(args, log, plan)
    except (Exception, KeyboardInterrupt) as exc:
        reason = str(exc) if isinstance(exc, (RehearsalError, BrokerError)) else type(exc).__name__
        log.emit("strategy_stopped", reason=reason)
        print("실행 중단:", reason, flush=True)
        ok = False
    print("기록:", log.directory)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
