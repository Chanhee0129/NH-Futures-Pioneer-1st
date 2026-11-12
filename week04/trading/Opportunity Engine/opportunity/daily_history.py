"""국내 모의 일별 종가의 확보 범위를 확인하는 읽기 전용 진단."""
from __future__ import annotations

from datetime import datetime, timedelta
import json
import time
from urllib import request

from .diagnostics import JSON_LIMIT, MINI_PATH, ReadOnlyHTTP, _json_object, _market_rows
from .history import (HistoryFailure, MIN_HISTORY_INTERVAL_SECONDS, SOURCE,
                      _date, _failure_details, _numeric, _response, _response_shape)
from .models import KST, parse_time
from .nh_websocket import DEMO_HTTP


DAILY_PATH = "/trade/v1/domestic/chart-daily"
DAILY_KEYS = frozenset({"nght_tp", "sym", "inq_strt_dt", "inq_ed_dt", "req_qty",
                        "cidx_yn", "nxt_key", "fut_cidx_exp_mod"})


def _daily_body(symbol, start, end):
    return {"nght_tp": "1", "sym": symbol, "inq_strt_dt": start.strftime("%Y%m%d"),
            "inq_ed_dt": end.strftime("%Y%m%d"), "req_qty": "300", "cidx_yn": "0",
            "nxt_key": "99999999", "fut_cidx_exp_mod": "0"}


def _daily_request_dates(today, calendar_days):
    """조회 상한은 오늘, 계산 표본은 별도 필터로 오늘 이전에 한정한다.

    종료일을 전일로 보내면 전일 일봉이 빠진 실제 응답이 있어 오늘까지
    요청한다. 서버의 종료일 포함 여부와 관계없이 미완성 당일 봉은
    _read_daily_leg에서 제외한다. 요청 길이는 양 끝 포함 30~365일이다.
    """
    if type(calendar_days) is not int or not 30 <= calendar_days <= 365:
        raise ValueError("조회 달력일 수는 30~365의 정수여야 합니다.")
    return today - timedelta(days=calendar_days - 1), today


class DailyHistoryHTTP(ReadOnlyHTTP):
    """같은 두 월물의 주간 일봉 첫 페이지만 허용한다."""
    def __init__(self, symbols, timeout=10.0, *, clock=None, sleep=None):
        super().__init__(timeout)
        if len(symbols) != 2 or len(set(symbols)) != 2:
            raise ValueError("서로 다른 두 종목이 필요합니다.")
        self.symbols = frozenset(symbols)
        self._clock = clock or time.monotonic
        self._sleep = sleep or time.sleep
        self._last_request_started = None
        self.last_request_auth = None

    def _read(self, req, limit):
        # 요청 객체의 구성만 기록한다. 서버에 실제 도달한 헤더를 뜻하지 않는다.
        authorization = req.get_header("Authorization")
        self.last_request_auth = {
            "scope": "client_request_before_open",
            "authorization_header_present": isinstance(authorization, str),
            "bearer_token_present": (isinstance(authorization, str)
                                     and authorization.startswith("Bearer ")
                                     and bool(authorization[7:].strip())),
        }
        current = self._clock()
        if self._last_request_started is not None:
            delay = MIN_HISTORY_INTERVAL_SECONDS - (current - self._last_request_started)
            if delay > 0:
                self._sleep(delay)
        self._last_request_started = self._clock()
        return super()._read(req, limit)

    def fetch_auth_control(self, token):
        """일봉 인증 오류 직후 같은 토큰으로 미니 선물 목록을 한 번 비교한다."""
        return self.market(MINI_PATH, {"prd": "05"}, token)

    def fetch_chart(self, body, token):
        if not isinstance(body, dict) or set(body) != DAILY_KEYS:
            raise HistoryFailure("request_not_allowed")
        fixed = {"nght_tp": "1", "req_qty": "300", "cidx_yn": "0",
                 "nxt_key": "99999999", "fut_cidx_exp_mod": "0"}
        if (body.get("sym") not in self.symbols or not isinstance(token, str) or not token
                or any(body.get(key) != value for key, value in fixed.items())):
            raise HistoryFailure("request_not_allowed")
        try:
            start, end = _date(body["inq_strt_dt"]), _date(body["inq_ed_dt"])
        except HistoryFailure:
            raise HistoryFailure("request_not_allowed") from None
        if not 30 <= (end - start).days + 1 <= 365:
            raise HistoryFailure("request_not_allowed")
        headers = {"Accept": "application/json", "Content-Type": "application/json",
                   "Authorization": "Bearer " + token}
        req = request.Request(DEMO_HTTP + DAILY_PATH, data=json.dumps(body).encode("utf-8"),
                              headers=headers, method="POST")
        return _json_object(self._read(req, JSON_LIMIT))


def _empty_leg(symbol):
    return {"symbol": symbol, "status": "not_checked", "reason": None,
            "returned_rows": 0, "valid_rows": 0, "positive_volume_rows": 0,
            "first_date": None, "last_date": None, "outside_date_rows": 0,
            "today_or_future_rows": 0, "weekend_rows": 0, "zero_volume_rows": 0,
            "duplicate_rows": 0, "conflicting_rows": 0}


def _request_auth(http):
    metadata = getattr(http, "last_request_auth", None)
    if not isinstance(metadata, dict):
        return None
    # 주입된 통신 어댑터에서도 고정 항목의 참·거짓만 가져온다.
    return {"scope": "client_request_before_open",
            "authorization_header_present": metadata.get("authorization_header_present") is True,
            "bearer_token_present": metadata.get("bearer_token_present") is True}


def _check_auth_control(http, token):
    result = {"status": "failed", "path": MINI_PATH, "same_token": True,
              "reason": None, "http_status": None, "api_error_codes": {},
              "request_auth": None}
    began = time.monotonic()
    try:
        response = http.fetch_auth_control(token)
        rows, _ = _market_rows(response)
        result.update(status="success", http_status=200, returned_rows=len(rows))
    except Exception as exc:
        category, details = _failure_details(exc)
        result.update(reason=category, **details)
    finally:
        result["request_auth"] = _request_auth(http)
        result["elapsed_ms"] = round(max(0.0, time.monotonic() - began) * 1000, 3)
    return result


def _read_daily_leg(http, token, symbol, start, end, today, result):
    response = http.fetch_chart(_daily_body(symbol, start, end), token)
    result["response_shape"] = _response_shape(response, symbol)
    # 저장된 일봉 응답에서 확인된 정확한 빈 자료 형식만 별도 취급한다.
    # 원문 형식을 진단에 남기고 공통 오류·종목 검사를 그대로 통과시킨다.
    empty_form = (isinstance(response, dict) and response.get("sym") == symbol
                  and response.get("nght_tp") == "1" and response.get("nrec") == "0"
                  and response.get("nxt_key") == "0" and "Occurs1" not in response)
    checked = {**response, "Occurs1": []} if empty_form else response
    raw, cursor = _response(checked, symbol)
    if empty_form:
        result["empty_response_form"] = "zero_count_without_array"
    if "nght_tp" in response and (isinstance(response["nght_tp"], bool)
                                  or response["nght_tp"] not in ("1", 1)):
        raise HistoryFailure("daily_session_mismatch")
    result["returned_rows"] = len(raw)
    result["continuation_present"] = bool(raw and cursor and set(cursor) != {"9"})
    unique = {}
    for row in raw:
        if not isinstance(row, dict):
            raise HistoryFailure("invalid_chart_row")
        day = _date(row.get("occurs1_ref_dt"))
        if day >= today:
            result["today_or_future_rows"] += 1
            continue
        if not start <= day <= end:
            result["outside_date_rows"] += 1
            continue
        if day.weekday() >= 5:
            result["weekend_rows"] += 1
            continue
        close = _numeric(row.get("occurs1_close_pric"), positive=True)
        volume = _numeric(row.get("occurs1_cum_trd_qty"), integer=True)
        values = (close, volume)
        if day in unique:
            if unique[day] != values:
                result["conflicting_rows"] += 1
                raise HistoryFailure("conflicting_daily_rows")
            result["duplicate_rows"] += 1
            continue
        unique[day] = values
    days = sorted(unique)
    result["valid_rows"] = len(days)
    result["positive_volume_rows"] = sum(volume > 0 for _, volume in unique.values())
    result["zero_volume_rows"] = len(days) - result["positive_volume_rows"]
    if days:
        result["first_date"], result["last_date"] = days[0].isoformat(), days[-1].isoformat()
    from .session_calendar import previous_completed_session, CALENDAR_VERSION
    try:
        latest = previous_completed_session(today)
        result["freshness"] = {
            "expected_last_session": latest.isoformat(), "calendar_version": CALENDAR_VERSION,
            "latest_session_present": latest in unique,
            "latest_session_positive_volume": latest in unique and unique[latest][1] > 0,
            "status": "CURRENT" if latest in unique and unique[latest][1] > 0 else "MISSING_LATEST_SESSION",
            "pages_requested": 1,
        }
    except ValueError:
        result["freshness"] = {"status": "UNVERIFIED_CALENDAR", "pages_requested": 1}
    if result["positive_volume_rows"]:
        result["status"] = "available"
    elif days:
        result.update(status="empty", reason="no_positive_volume_daily_bars")
    elif raw:
        result.update(status="empty", reason="requested_past_weekdays_not_returned")
    else:
        result.update(status="empty", reason="empty_response")
    return unique


def probe_daily_history(config, token, *, now, calendar_days=180, http=None, clock=None):
    """일별 종가 개수를 점검한다. 거래일 연속성·운용 베타는 아직 검증하지 않는다."""
    if type(calendar_days) is not int or not 30 <= calendar_days <= 365:
        raise ValueError("조회 달력일 수는 30~365의 정수여야 합니다.")
    if not isinstance(token, str) or not token:
        raise ValueError("일봉 조회에 접근토큰이 필요합니다.")
    as_of = parse_time(now)
    clock = clock or (lambda: datetime.now(KST))
    start, end = _daily_request_dates(as_of.date(), calendar_days)
    symbols = (config.naver.symbol, config.index.symbol)
    if len(set(symbols)) != 2:
        raise ValueError("서로 다른 두 종목이 필요합니다.")
    http = http if http is not None else DailyHistoryHTTP(symbols)
    report = {
        "mode": "domestic_demo_daily_history_probe", "status": "pending", "source": SOURCE,
        "as_of": as_of.isoformat(), "calendar_days": calendar_days,
        "requested_start_date": start.isoformat(), "requested_end_date": end.isoformat(),
        "daily_sample_before_date": as_of.date().isoformat(),
        "current_session_excluded": True,
        "requests": 0, "chart_requests": 0, "max_requests": 3, "stopped_reason": None,
        "auth_control": {"status": "not_checked"},
        "legs": {symbol: _empty_leg(symbol) for symbol in symbols},
        "common_positive_close_dates": [], "common_close_count": 0,
        "required_close_count": 61, "close_count_sufficient": False,
        "calendar_continuity_verified": False, "complete_history_verified": False,
        "contract_series": "configured_contracts_without_roll",
        "history_loaded": False, "calibration_ready": False,
        "orders_sent": 0, "fills_generated": 0, "raw_daily_rows": {symbol: [] for symbol in symbols},
        "notice": "같은 월물의 일별 종가 첫 페이지 확보 여부입니다. 61개 종가 충족은 개수 조건일 뿐 거래일 연속성·베타·장중 매매 적합성 검증 완료가 아닙니다.",
    }
    records = {symbol: {} for symbol in symbols}
    for symbol in symbols:
        if report["stopped_reason"]:
            break
        leg = report["legs"][symbol]
        report["requests"] += 1
        report["chart_requests"] += 1
        leg["request_number"] = report["requests"]
        began = time.monotonic()
        try:
            records[symbol] = _read_daily_leg(http, token, symbol, start, end, as_of.date(), leg)
            report["raw_daily_rows"][symbol] = [
                {"symbol": symbol, "date": day.isoformat(), "close": str(close), "volume": volume}
                for day, (close, volume) in sorted(records[symbol].items())]
        except Exception as exc:
            category, details = _failure_details(exc)
            leg.update(status="failed", reason=category, **details)
            if details.get("http_status") in (401, 403, 429):
                report["stopped_reason"] = "http_authorization_or_rate_limit"
        finally:
            leg["request_auth"] = _request_auth(http)
            leg["elapsed_ms"] = round(max(0.0, time.monotonic() - began) * 1000, 3)
        # 다른 401이나 403·429에는 비교 조회를 추가하지 않는다.
        if (leg.get("http_status") == 401
                and "EGW023" in leg.get("api_error_codes", {}).values()
                and callable(getattr(http, "fetch_auth_control", None))):
            report["requests"] += 1
            report["auth_control"] = _check_auth_control(http, token)
    positive = [{day for day, (_, volume) in records[symbol].items() if volume > 0}
                for symbol in symbols]
    common = sorted(positive[0] & positive[1])
    report["common_positive_close_dates"] = [day.isoformat() for day in common]
    report["common_close_count"] = len(common)
    report["close_count_sufficient"] = len(common) >= report["required_close_count"]
    if common and all(leg["status"] == "available" for leg in report["legs"].values()):
        report["status"] = "success"
    elif any(records.values()):
        report["status"] = "partial"
    else:
        report["status"] = "failed"
    report["completed_at"] = parse_time(clock()).isoformat()
    return report
