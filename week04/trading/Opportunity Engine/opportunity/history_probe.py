"""과거 날짜별 분봉 제공 여부를 확인하는 읽기 전용 진단.

최초 페이지만 조회한다. 자료가 존재한다는 사실과 하루 전체를 확보했다는 판단을
구분하며, 이 결과를 엔진 초기 자료나 거래 신호로 전달하지 않는다.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
import time

from .daily_history import _check_auth_control, _request_auth
from .history import (HistoryFailure, HistoryHTTP, SOURCE, _failure_details,
                      _parse_bar, _request_body, _response, _response_shape, _window)
from .models import KST, parse_time


MAX_WEEKDAYS = 20
MAX_PROBE_SECONDS = 60.0
_TRANSIENT_ERRORS = {"history_timeout", "history_network_error", "history_dns_error",
                     "history_tls_error"}


def _previous_weekdays(today, count):
    days = []
    day = today - timedelta(days=1)
    while len(days) < count:
        if day.weekday() < 5:
            days.append(day)
        day -= timedelta(days=1)
    return days


def _empty_leg(symbol):
    return {"symbol": symbol, "status": "not_checked", "reason": None,
            "returned_rows": 0, "valid_rows": 0, "positive_volume_rows": 0,
            "first_label": None, "last_label": None, "outside_date_rows": 0,
            "outside_session_rows": 0, "outside_time_rows": 0,
            "zero_volume_rows": 0, "duplicate_rows": 0,
            "conflicting_rows": 0, "missing_minute_slots": 0}


def _probe_leg(http, token, symbol, day, result, *, start="090000", end="154500"):
    """개수·날짜·중복 검증을 마친 해당 날짜 자료만 반환한다."""
    _window(start, end)
    response = http.fetch_chart(_request_body(symbol, day, "99999999", start, end), token)
    result["response_shape"] = _response_shape(response, symbol)
    raw, cursor = _response(response, symbol)
    result["returned_rows"] = len(raw)
    result["continuation_present"] = bool(cursor and set(cursor) != {"9"})
    parsed = [_parse_bar(row, symbol) for row in raw]
    if parsed:
        result["first_returned_label"] = min(row.label_time for row in parsed).isoformat()
        result["last_returned_label"] = max(row.label_time for row in parsed).isoformat()
    unique = {}
    for row in parsed:
        if row.label_time.date() != day:
            result["outside_date_rows"] += 1
            continue
        if not "090000" <= row.label_time.strftime("%H%M%S") <= "154500":
            result["outside_session_rows"] += 1
            continue
        if not start <= row.label_time.strftime("%H%M%S") <= end:
            result["outside_time_rows"] += 1
            continue
        previous = unique.get(row.label_time)
        if previous is not None:
            if previous != row:
                result["conflicting_rows"] += 1
                raise HistoryFailure("conflicting_chart_rows")
            result["duplicate_rows"] += 1
            continue
        unique[row.label_time] = row
    ordered = sorted(unique)
    result["valid_rows"] = len(ordered)
    result["positive_volume_rows"] = sum(row.volume > 0 for row in unique.values())
    result["zero_volume_rows"] = len(ordered) - result["positive_volume_rows"]
    if ordered:
        result["first_label"], result["last_label"] = ordered[0].isoformat(), ordered[-1].isoformat()
        result["missing_minute_slots"] = int((ordered[-1] - ordered[0]).total_seconds() // 60) + 1 - len(ordered)
    if result["positive_volume_rows"]:
        result["status"] = "available"
    elif ordered:
        result.update(status="empty", reason="no_positive_volume_bars")
    elif result["outside_date_rows"]:
        result.update(status="empty", reason="requested_date_not_returned")
    elif result["outside_session_rows"]:
        result.update(status="empty", reason="requested_session_not_returned")
    elif result["outside_time_rows"]:
        result.update(status="empty", reason="requested_time_window_not_returned")
    else:
        result.update(status="empty", reason="empty_response")
    return unique


def probe_history(config, token, *, now, weekdays=20, http=None, clock=None,
                  monotonic=None, on_progress=None):
    """오늘 이전 평일을 날짜별 1페이지씩 조회하고 안전한 가용성 보고서를 만든다.

주말만 제외하므로 휴장일이 포함될 수 있다. 시각 라벨·체결량 의미는 이 진단에서
검증하지 않으며, 표본 수는 원래 라벨과 양수 거래량의 교집합으로 계산한다.
    """
    if type(weekdays) is not int or not 1 <= weekdays <= MAX_WEEKDAYS:
        raise ValueError("조회 평일 수는 1~20의 정수여야 합니다.")
    if not isinstance(token, str) or not token:
        raise ValueError("과거 조회에 접근토큰이 필요합니다.")
    if config.bar_seconds != 60:
        raise ValueError("과거 자료 가용성 진단은 1분봉 설정이 필요합니다.")
    as_of = parse_time(now)
    clock = clock or (lambda: datetime.now(KST))
    monotonic = monotonic or time.monotonic
    began = monotonic()
    symbols = (config.naver.symbol, config.index.symbol)
    if len(set(symbols)) != 2:
        raise ValueError("서로 다른 두 종목이 필요합니다.")
    http = http if http is not None else HistoryHTTP(symbols)
    days = _previous_weekdays(as_of.date(), weekdays)
    report = {
        "mode": "domestic_demo_history_probe", "status": "pending", "source": SOURCE,
        "as_of": as_of.isoformat(), "requested_weekdays": weekdays,
        "calendar_basis": "weekdays_excluding_today_holidays_not_checked",
        "checked_weekdays": 0, "weekdays_with_both_legs": 0,
        "requests": 0, "chart_requests": 0, "max_requests": 2 * weekdays + 1,
        "max_chart_requests": 2 * weekdays, "max_seconds": MAX_PROBE_SECONDS,
        "auth_control": {"status": "not_checked"},
        "common_bars": 0, "return_samples": 0, "first_label": None, "last_label": None,
        "stopped_reason": None, "time_label": "unverified", "volume_semantics": "unverified",
        "return_samples_are_provisional": True, "complete_sessions_verified": False,
        "history_loaded": False, "orders_sent": 0, "fills_generated": 0,
        "days": [], "raw_chart_rows": {symbol: [] for symbol in symbols},
        "notice": "날짜별 최초 페이지의 제공 여부 점검입니다. 휴장일·하루 전체 수집·시각 규격·매매 적합성은 확인하지 않습니다. 누락 분은 무체결인지 자료 누락인지 구분하지 않습니다.",
    }
    all_common = []
    consecutive_transient = 0
    for day in days:
        daily = {"date": day.isoformat(), "legs": {symbol: _empty_leg(symbol) for symbol in symbols},
                 "two_legs_available": False, "common_positive_bars": 0,
                 "adjacent_return_samples": 0, "first_common_label": None,
                 "last_common_label": None}
        report["days"].append(daily)
        records = {symbol: {} for symbol in symbols}
        for symbol in symbols:
            if report["stopped_reason"]:
                continue
            if monotonic() - began >= MAX_PROBE_SECONDS:
                report["stopped_reason"] = "time_budget_reached"
                continue
            result = daily["legs"][symbol]
            report["requests"] += 1
            report["chart_requests"] += 1
            result["request_number"] = report["requests"]
            started = monotonic()
            try:
                records[symbol] = _probe_leg(http, token, symbol, day, result)
                report["raw_chart_rows"][symbol].extend(row.record() for _, row in sorted(records[symbol].items()))
                consecutive_transient = 0
            except Exception as exc:
                category, details = _failure_details(exc)
                result.update(status="failed", reason=category, **details)
                status = details.get("http_status")
                if status in (401, 403, 429):
                    report["stopped_reason"] = "http_authorization_or_rate_limit"
                transient = category in _TRANSIENT_ERRORS or (isinstance(status, int) and 500 <= status <= 599)
                consecutive_transient = consecutive_transient + 1 if transient else 0
                if consecutive_transient >= 2:
                    report["stopped_reason"] = "consecutive_transport_failures"
            finally:
                result["request_auth"] = _request_auth(http)
                result["elapsed_ms"] = round(max(0.0, monotonic() - started) * 1000, 3)
            if (result.get("http_status") == 401
                    and "EGW023" in result.get("api_error_codes", {}).values()
                    and callable(getattr(http, "fetch_auth_control", None))):
                # 같은 실패를 재시도하지 않는다. 같은 토큰의 다른 읽기 경로만 1회 비교한다.
                if monotonic() - began < MAX_PROBE_SECONDS:
                    report["requests"] += 1
                    report["auth_control"] = _check_auth_control(http, token)
                else:
                    report["auth_control"] = {"status": "not_checked", "reason": "time_budget_reached"}
        if all(leg["status"] != "not_checked" for leg in daily["legs"].values()):
            report["checked_weekdays"] += 1
        positive = [{stamp for stamp, bar in records[symbol].items() if bar.volume > 0} for symbol in symbols]
        shared = sorted(positive[0] & positive[1])
        daily["two_legs_available"] = bool(shared)
        daily["common_positive_bars"] = len(shared)
        daily["adjacent_return_samples"] = sum((right-left).total_seconds() == 60 for left, right in zip(shared, shared[1:]))
        if shared:
            daily["first_common_label"], daily["last_common_label"] = shared[0].isoformat(), shared[-1].isoformat()
            report["weekdays_with_both_legs"] += 1
            all_common.extend(shared)
        report["common_bars"] += len(shared)
        report["return_samples"] += daily["adjacent_return_samples"]
        if on_progress:
            on_progress({"date": daily["date"], "requests": report["requests"],
                         "common_positive_bars": daily["common_positive_bars"],
                         "stopped_reason": report["stopped_reason"]})
    if all_common:
        report["first_label"] = min(all_common).isoformat()
        report["last_label"] = max(all_common).isoformat()
    # success는 모든 날짜에서 공통 자료가 관측됐다는 의미이지 완전 수집 보증이 아니다.
    if report["weekdays_with_both_legs"] == weekdays:
        report["status"] = "success"
    elif report["weekdays_with_both_legs"]:
        report["status"] = "partial"
    else:
        report["status"] = "failed"
    for rows in report["raw_chart_rows"].values():
        rows.sort(key=lambda row: row["label_time"])
    report["completed_at"] = parse_time(clock()).isoformat()
    report["elapsed_seconds"] = round(max(0.0, monotonic() - began), 3)
    return report


def probe_history_windows(config, token, *, now, target_date, leg="naver",
                          windows=None, http=None, clock=None, monotonic=None):
    """과거 하루의 작은 표본 시간창만 조회하여 날짜·시간 조건의 동작을 확인한다."""
    as_of = parse_time(now)
    if type(target_date) is not date or not 1 <= (as_of.date() - target_date).days <= 60 or target_date.weekday() >= 5:
        raise ValueError("조회일은 오늘 이전 최근 60일 안의 평일이어야 합니다.")
    if leg not in ("naver", "index"):
        raise ValueError("조회 레그는 naver 또는 index여야 합니다.")
    if not isinstance(token, str) or not token:
        raise ValueError("과거 조회에 접근토큰이 필요합니다.")
    if config.bar_seconds != 60:
        raise ValueError("과거 자료 가용성 진단은 1분봉 설정이 필요합니다.")
    windows = [("094000", "095900"), ("130000", "131900")] if windows is None else windows
    if not isinstance(windows, (list, tuple)) or not 1 <= len(windows) <= 4:
        raise ValueError("표본 시간창은 1~4개여야 합니다.")
    checked_windows = []
    for item in windows:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise ValueError("시간창에는 시작·종료 시각이 필요합니다.")
        start, end = item
        try:
            _window(start, end)
        except HistoryFailure:
            raise ValueError("표본 시간창의 시각 형식 또는 범위가 잘못됐습니다.") from None
        checked_windows.append((start, end))
    checked_windows.sort()
    if any(right[0] <= left[1] for left, right in zip(checked_windows, checked_windows[1:])):
        raise ValueError("표본 시간창은 서로 겹치지 않아야 합니다.")
    clock = clock or (lambda: datetime.now(KST))
    monotonic = monotonic or time.monotonic
    began = monotonic()
    symbols = (config.naver.symbol, config.index.symbol)
    if len(set(symbols)) != 2:
        raise ValueError("서로 다른 두 종목이 필요합니다.")
    symbol = getattr(config, leg).symbol
    http = http if http is not None else HistoryHTTP(symbols)
    report = {
        "mode": "domestic_demo_history_window_probe", "status": "pending", "source": SOURCE,
        "as_of": as_of.isoformat(), "target_date": target_date.isoformat(), "symbol": symbol,
        "leg": leg, "coverage": "sample_windows_only", "requested_windows": len(checked_windows),
        "requests": 0, "max_requests": len(checked_windows), "max_seconds": MAX_PROBE_SECONDS,
        "valid_rows": 0, "positive_volume_rows": 0, "first_label": None, "last_label": None,
        "missing_minute_slots": 0, "missing_minute_slots_scope": "within_each_observed_window",
        "available_windows": 0, "empty_queries": 0, "failed_queries": 0,
        "stopped_reason": None, "time_label": "unverified", "volume_semantics": "unverified",
        "complete_sessions_verified": False, "history_loaded": False, "orders_sent": 0,
        "fills_generated": 0, "windows": [], "raw_chart_rows": {symbol: []},
        "notice": "과거 하루 중 표본 시간창만 조회한 결과입니다. 하루 전체 수집·시각 규격·베타·매매 적합성은 확인하지 않습니다. 빈 응답은 해당 날짜에 자료가 없다는 확정 근거가 아닙니다.",
    }
    records = {}
    consecutive_transient = 0
    for start, end in checked_windows:
        result = {**_empty_leg(symbol), "start_time": start, "end_time": end}
        report["windows"].append(result)
        if report["stopped_reason"]:
            continue
        if monotonic() - began >= MAX_PROBE_SECONDS:
            report["stopped_reason"] = "time_budget_reached"
            continue
        report["requests"] += 1
        result["request_number"] = report["requests"]
        started = monotonic()
        try:
            rows = _probe_leg(http, token, symbol, target_date, result, start=start, end=end)
            records.update(rows)  # 검증된 창이 서로 겹치지 않으므로 같은 라벨을 덮어쓰지 않는다.
            consecutive_transient = 0
        except Exception as exc:
            category, details = _failure_details(exc)
            result.update(status="failed", reason=category, **details)
            status = details.get("http_status")
            if status in (401, 403, 429):
                report["stopped_reason"] = "http_authorization_or_rate_limit"
            transient = category in _TRANSIENT_ERRORS or (isinstance(status, int) and 500 <= status <= 599)
            consecutive_transient = consecutive_transient + 1 if transient else 0
            if consecutive_transient >= 2:
                report["stopped_reason"] = "consecutive_transport_failures"
        finally:
            result["elapsed_ms"] = round(max(0.0, monotonic() - started) * 1000, 3)
    ordered = sorted(records)
    report["valid_rows"] = len(ordered)
    report["positive_volume_rows"] = sum(bar.volume > 0 for bar in records.values())
    report["missing_minute_slots"] = sum(item["missing_minute_slots"] for item in report["windows"])
    report["available_windows"] = sum(item["status"] == "available" for item in report["windows"])
    report["empty_queries"] = sum(item["status"] == "empty" for item in report["windows"])
    report["failed_queries"] = sum(item["status"] == "failed" for item in report["windows"])
    if ordered:
        report["first_label"], report["last_label"] = ordered[0].isoformat(), ordered[-1].isoformat()
    report["raw_chart_rows"][symbol] = [records[stamp].record() for stamp in ordered]
    if report["positive_volume_rows"] and all(item["status"] in ("available", "empty") for item in report["windows"]):
        report["status"] = "success"
    elif report["positive_volume_rows"]:
        report["status"] = "partial"
    else:
        report["status"] = "failed"
    report["completed_at"] = parse_time(clock()).isoformat()
    report["elapsed_seconds"] = round(max(0.0, monotonic() - began), 3)
    return report
