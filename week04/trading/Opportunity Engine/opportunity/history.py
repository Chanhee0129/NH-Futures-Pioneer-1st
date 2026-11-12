"""국내 모의 과거 1분봉 조회와 웹소켓 완료 봉을 이용한 입력 규격 검증.

가격·거래량을 주기적으로 조회하지 않는다. 시작 시 고정된 과거 구간만 읽으며,
REST 시간 라벨과 분 거래량을 실제 웹소켓 봉으로 확인한 경우에만 초기 자료를 만든다.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
import hashlib
import json
import re
import time
from urllib import request

from .diagnostics import DiagnosticFailure, JSON_LIMIT, MINI_PATH, ReadOnlyHTTP, _json_object
from .models import KST, EngineConfig, MarketLeg, PairSnapshot, parse_time
from .nh_websocket import DEMO_HTTP


SOURCE = "NH_DOMESTIC_DEMO_REST"
REFERENCE_SOURCE = "NH_DOMESTIC_DEMO_WS"
CHART_PATH = "/trade/v1/domestic/chart-minute"
MIN_REFERENCE_BARS = 3
MAX_HISTORY_REQUESTS = 20
MIN_HISTORY_INTERVAL_SECONDS = 0.25
REQUEST_KEYS = frozenset({"nght_tp", "sym", "inq_strt_dt", "inq_ed_dt", "strt_tm",
                          "ed_tm", "req_qty", "dcnt", "cidx_yn", "nxt_key", "fut_cidx_exp_mod"})


class HistoryFailure(RuntimeError):
    """응답 원문·인증정보를 포함하지 않는 고정 오류 분류."""

    def __init__(self, category):
        super().__init__(category)
        self.category = category


class HistoryHTTP(ReadOnlyHTTP):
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
        # 클라이언트 요청 객체만 확인하며 토큰 값이나 서버 수신 여부는 기록하지 않는다.
        authorization = req.get_header("Authorization")
        self.last_request_auth = {
            "scope": "client_request_before_open",
            "authorization_header_present": isinstance(authorization, str),
            "bearer_token_present": (isinstance(authorization, str)
                                     and authorization.startswith("Bearer ")
                                     and bool(authorization[7:].strip())),
        }
        return super()._read(req, limit)

    def _pace(self):
        current = self._clock()
        if self._last_request_started is not None:
            delay = MIN_HISTORY_INTERVAL_SECONDS - (current - self._last_request_started)
            if delay > 0:
                self._sleep(delay)
        self._last_request_started = self._clock()

    def fetch_auth_control(self, token):
        """분봉 인증 오류 진단용으로 동일 토큰의 현재가 경로를 한 번 비교한다."""
        self._pace()
        return self.market(MINI_PATH, {"prd": "05"}, token)

    def fetch_chart(self, body, token):
        if not isinstance(body, dict) or set(body) != REQUEST_KEYS:
            raise HistoryFailure("request_not_allowed")
        if body.get("sym") not in self.symbols or not isinstance(token, str) or not token:
            raise HistoryFailure("request_not_allowed")
        fixed = {"nght_tp": "1", "req_qty": "2000", "dcnt": "1", "cidx_yn": "0", "fut_cidx_exp_mod": "0"}
        if any(body.get(key) != value for key, value in fixed.items()):
            raise HistoryFailure("request_not_allowed")
        if body.get("inq_strt_dt") != body.get("inq_ed_dt"):
            raise HistoryFailure("request_not_allowed")
        try:
            _date(body["inq_strt_dt"])
            _cursor(body["nxt_key"])
            _window(body["strt_tm"], body["ed_tm"])
        except HistoryFailure:
            raise HistoryFailure("request_not_allowed") from None
        headers = {"Accept": "application/json", "Content-Type": "application/json",
                   "Authorization": "Bearer " + token}
        req = request.Request(DEMO_HTTP + CHART_PATH, data=json.dumps(body).encode("utf-8"),
                              headers=headers, method="POST")
        # 초기 과거 자료 조회끼리도 서버 호출 한도에 여유를 둔다.
        # 실시간 시세 폴링이나 재시도 루프는 아니다.
        self._pace()
        return _json_object(self._read(req, JSON_LIMIT))


def _date(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{8}", value):
        raise HistoryFailure("invalid_chart_date")
    try:
        return date(int(value[:4]), int(value[4:6]), int(value[6:]))
    except ValueError:
        raise HistoryFailure("invalid_chart_date") from None


def _cursor(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{1,24}", value):
        raise HistoryFailure("invalid_chart_cursor")
    return value


def _window(start, end):
    for value in (start, end):
        if not isinstance(value, str) or not re.fullmatch(r"\d{4}00", value):
            raise HistoryFailure("invalid_chart_window")
        if not 0 <= int(value[:2]) <= 23 or not 0 <= int(value[2:4]) <= 59:
            raise HistoryFailure("invalid_chart_window")
    if not "090000" <= start <= end <= "154500":
        raise HistoryFailure("invalid_chart_window")


def _failure_details(exc):
    category = exc.category if isinstance(exc, HistoryFailure) else "history_fetch_failed"
    details = {}
    if isinstance(exc, DiagnosticFailure):
        allowed = {"http_error", "dns_error", "timeout", "tls_error", "network_error",
                   "response_too_large", "invalid_json", "invalid_response_structure", "redirect_refused"}
        if exc.category in allowed:
            category = "history_" + exc.category
        if type(exc.http_status) is int and 100 <= exc.http_status <= 599:
            details["http_status"] = exc.http_status
        # HTTP 어댑터가 정제한 오류코드도 이 경계에서 동일한 형식만 허용한다.
        keys = {"code", "error_code", "errorCode", "err_cd", "msg_cd", "rt_cd"}
        allowed_keys = keys | {"error." + key for key in keys}
        pattern = r"(?:EAU|EGW|ETR|ERC|ESTAT)[0-9]{3}|EG[0-9]{3}|EST[0-9]{2}|EMG_[0-9]{3}|[0-9]{5}"
        error_codes = exc.codes if isinstance(exc.codes, dict) else {}
        codes = {key: value for key, value in error_codes.items()
                 if key in allowed_keys and isinstance(value, str) and re.fullmatch(pattern, value)}
        enums = {"invalid_token", "invalid_client", "invalid_grant", "insufficient_scope",
                 "unauthorized", "too_many_requests"}
        if isinstance(error_codes.get("error"), str) and error_codes["error"] in enums:
            codes["error"] = error_codes["error"]
        if codes:
            details["api_error_codes"] = codes
    return category, details


def _numeric(value, *, integer=False, positive=False):
    if isinstance(value, bool) or value is None:
        raise HistoryFailure("invalid_chart_number")
    try:
        number = Decimal(str(value).strip())
        if not number.is_finite() or number < 0 or (positive and number <= 0):
            raise ValueError()
        if integer and number != number.to_integral_value():
            raise ValueError()
        if abs(number) > Decimal("1e20"):
            raise ValueError()
        return int(number) if integer else number
    except (ValueError, InvalidOperation, OverflowError):
        raise HistoryFailure("invalid_chart_number") from None


@dataclass(frozen=True)
class ChartBar:
    symbol: str
    label_time: datetime
    close: Decimal
    volume: int

    def record(self):
        return {"symbol": self.symbol, "label_time": self.label_time.isoformat(),
                "close": str(self.close), "volume": self.volume}


def _parse_bar(row, symbol):
    if not isinstance(row, dict):
        raise HistoryFailure("invalid_chart_row")
    day = _date(row.get("occurs1_ref_dt"))
    stamp = row.get("occurs1_exch_tm")
    if not isinstance(stamp, str) or not re.fullmatch(r"\d{6}", stamp) or stamp[4:] != "00":
        raise HistoryFailure("invalid_chart_time")
    try:
        label = datetime(day.year, day.month, day.day, int(stamp[:2]), int(stamp[2:4]), tzinfo=KST)
    except ValueError:
        raise HistoryFailure("invalid_chart_time") from None
    return ChartBar(symbol, label, _numeric(row.get("occurs1_close_pric"), positive=True),
                    _numeric(row.get("occurs1_cum_trd_qty"), integer=True))


def _response_shape(response, symbol):
    """본문 값 대신 고정 자료형·개수·종목 일치 여부만 진단한다."""
    def kind(value):
        if value is None:
            return "null"
        if isinstance(value, bool):
            return "boolean"
        if isinstance(value, dict):
            return "object"
        if isinstance(value, list):
            return "array"
        if isinstance(value, str):
            return "string"
        if isinstance(value, int):
            return "integer"
        if isinstance(value, float):
            return "number"
        return "other"

    result = {"response_type": kind(response)}
    if not isinstance(response, dict):
        return result
    count, rows = response.get("nrec"), response.get("Occurs1")
    result.update(nrec_present="nrec" in response, nrec_type=kind(count),
                  occurs1_present="Occurs1" in response, occurs1_type=kind(rows),
                  symbol_present="sym" in response, symbol_matches=response.get("sym") == symbol)
    if isinstance(rows, list):
        result["actual_rows"] = len(rows)
    # 임의 문자열·큰 정수·오류 메시지에 포함된 인증정보는 보존하지 않는다.
    if type(count) is int and 0 <= count <= 999999:
        result["declared_count"] = count
    elif isinstance(count, str):
        stripped = count.strip()
        if len(stripped) <= 6 and re.fullmatch(r"[0-9]+", stripped):
            result["declared_count"] = int(stripped)
    return result


def _response(response, symbol):
    if not isinstance(response, dict):
        raise HistoryFailure("invalid_chart_response")
    for key in ("error", "errors", "errorCode", "errorMessage"):
        if response.get(key):
            raise HistoryFailure("chart_server_error")
    for key in ("rt_cd", "msg_cd", "err_cd", "error_code"):
        value = response.get(key)
        if value is not None and str(value).strip() and not re.fullmatch(r"0+", str(value).strip()):
            raise HistoryFailure("chart_server_error")
    if response.get("sym") != symbol:
        raise HistoryFailure("chart_symbol_mismatch")
    rows, count = response.get("Occurs1"), response.get("nrec")
    if (not isinstance(rows, list) or len(rows) > 5000 or isinstance(count, bool)
            or not isinstance(count, (str, int)) or not str(count).strip().isdigit()
            or int(str(count).strip()) != len(rows)):
        raise HistoryFailure("chart_count_mismatch")
    cursor = response.get("nxt_key", "")
    if cursor:
        cursor = _cursor(cursor)
    return rows, cursor


def _request_body(symbol, day, cursor, start="090000", end="154500"):
    return {"nght_tp": "1", "sym": symbol, "inq_strt_dt": day.strftime("%Y%m%d"),
            "inq_ed_dt": day.strftime("%Y%m%d"), "strt_tm": start, "ed_tm": end,
            "req_qty": "2000", "dcnt": "1", "cidx_yn": "0", "nxt_key": cursor,
            "fut_cidx_exp_mod": "0"}


def _fetch_day(http, token, symbol, day, as_of, max_pages, records, report, *,
               start="090000", end="154500", purpose="day"):
    _window(start, end)
    cursor, seen_keys, seen_pages = "99999999", set(), set()
    query = {"symbol": symbol, "date": day.isoformat(), "start_time": start, "end_time": end,
             "purpose": purpose, "pages": 0, "new_rows": 0, "outside_time_rows": 0,
             "stop_reason": "page_limit", "attempts": []}
    report["queries"].append(query)
    if purpose != "day":
        report["time_window_queries"] += 1
    for _ in range(max_pages):
        if cursor in seen_keys:
            query["stop_reason"] = "cursor_cycle"
            report["cursor_cycles"] += 1
            break
        seen_keys.add(cursor)
        if report["requests"] >= MAX_HISTORY_REQUESTS:
            query["stop_reason"] = "request_limit"
            raise HistoryFailure("history_request_limit")
        report["requests"] += 1
        query["pages"] += 1
        attempt = {"request_number": report["requests"], "page": query["pages"]}
        query["attempts"].append(attempt)
        began = time.monotonic()
        try:
            response = http.fetch_chart(_request_body(symbol, day, cursor, start, end), token)
            attempt["response_shape"] = _response_shape(response, symbol)
            raw_rows, next_cursor = _response(response, symbol)
            attempt["returned_rows"] = len(raw_rows)
            parsed = []
            for raw in raw_rows:
                try:
                    parsed.append(_parse_bar(raw, symbol))
                except HistoryFailure:
                    report["invalid_rows"] += 1
                    raise
            if parsed:
                labels = [bar.label_time for bar in parsed]
                attempt["first_returned_label"] = min(labels).isoformat()
                attempt["last_returned_label"] = max(labels).isoformat()
        except Exception as exc:
            category, details = _failure_details(exc)
            attempt.update(error=category, **details)
            query.update(stop_reason="request_failed", error=category)
            raise
        finally:
            attempt["elapsed_ms"] = round((time.monotonic() - began) * 1000, 3)
        digest = hashlib.sha256(json.dumps([bar.record() for bar in parsed], sort_keys=True).encode()).hexdigest()
        if digest in seen_pages:
            report["duplicate_pages"] += 1
            query["stop_reason"] = "duplicate_page"
            break
        seen_pages.add(digest)
        if not parsed:
            query["stop_reason"] = "empty_page"
            break
        added = 0
        for bar in parsed:
            if bar.label_time.date() != day or day.weekday() >= 5:
                report["outside_date_rows"] += 1
                continue
            if not "090000" <= bar.label_time.strftime("%H%M%S") <= "154500":
                report["outside_session_rows"] += 1
                continue
            if not start <= bar.label_time.strftime("%H%M%S") <= end:
                report["outside_time_rows"] += 1
                query["outside_time_rows"] += 1
                continue
            if bar.label_time > as_of:
                report["future_rows"] += 1
                continue
            if bar.label_time + timedelta(minutes=1, seconds=2) > as_of:
                # 라벨 의미가 확인되기 전에는 시작 라벨인 경우까지 고려한다.
                # 진행 중 봉을 다음 페이지에서 다시 받아 값이 바뀌는 것도 피한다.
                report["provisional_unfinished_rows"] += 1
                continue
            previous = records.get(bar.label_time)
            if previous is not None:
                if previous != bar:
                    report["conflicting_rows"] += 1
                    raise HistoryFailure("conflicting_chart_rows")
                report["duplicate_rows"] += 1
                continue
            records[bar.label_time] = bar
            added += 1
        query["new_rows"] += added
        if purpose != "day":
            report["time_window_new_rows"] += added
        if added == 0:
            query["stop_reason"] = "no_progress"
            report["no_progress_pages"] += 1
            break
        if not next_cursor or set(next_cursor) == {"9"}:
            query["stop_reason"] = "end_cursor"
            break
        cursor = next_cursor
    return query


def _reference(reference_rows, config, as_of, earliest):
    result = {}
    for position, row in enumerate(reference_rows):
        if position >= 100000:
            raise HistoryFailure("reference_too_large")
        if not isinstance(row, PairSnapshot):
            raise HistoryFailure("invalid_reference")
        if row.data_kind not in ("live_market", "recorded_market") or row.source != REFERENCE_SOURCE:
            raise HistoryFailure("invalid_reference_provenance")
        if (row.naver.symbol, row.index.symbol) != (config.naver.symbol, config.index.symbol):
            raise HistoryFailure("reference_symbol_mismatch")
        end = row.naver.bar_end
        if end != row.index.bar_end or end.second or end.microsecond:
            raise HistoryFailure("invalid_reference_boundary")
        if row.observed_at > as_of or row.observed_at < end:
            raise HistoryFailure("future_reference")
        if end.date() < earliest or end + timedelta(seconds=2) > as_of:
            continue
        if end.weekday() >= 5 or not "090100" <= end.strftime("%H%M%S") <= "154500":
            continue
        if min(row.naver.volume, row.index.volume) <= 0:
            continue
        values = tuple((_numeric(leg.close, positive=True), _numeric(leg.volume, integer=True))
                       for leg in (row.naver, row.index))
        previous = result.get(end)
        if previous is not None and previous != values:
            raise HistoryFailure("conflicting_reference_bars")
        result[end] = values
    if len(result) < MIN_REFERENCE_BARS:
        raise HistoryFailure("insufficient_reference_bars")
    return result


def _validate_labels(records, references, symbols, as_of):
    hypotheses = []
    for shift, label in ((0, "end"), (60, "start")):
        checks = []
        for leg_index, symbol in enumerate(symbols):
            overlaps, matches, mismatches = 0, 0, 0
            for end, expected in sorted(references.items()):
                bar = records[symbol].get(end - timedelta(seconds=shift))
                if bar is None or end + timedelta(seconds=2) > as_of:
                    continue
                overlaps += 1
                if (bar.close, bar.volume) == expected[leg_index]:
                    matches += 1
                else:
                    mismatches += 1
            checks.append({"symbol": symbol, "overlaps": overlaps, "matches": matches, "mismatches": mismatches})
        hypotheses.append({"label": label, "shift_seconds": shift, "checks": checks,
                           "valid": all(c["matches"] >= MIN_REFERENCE_BARS and c["mismatches"] == 0 for c in checks)})
    valid = [item for item in hypotheses if item["valid"]]
    if len(valid) == 1:
        return valid[0]["shift_seconds"], hypotheses, None
    if len(valid) > 1:
        return None, hypotheses, "ambiguous_chart_time_label"
    enough = any(all(c["overlaps"] >= MIN_REFERENCE_BARS for c in item["checks"]) for item in hypotheses)
    return None, hypotheses, "chart_reference_mismatch" if enough else "insufficient_reference_overlap"


def _aligned(records, symbols, shift, as_of, observed_at):
    normalized = []
    filtered = {"unfinished_rows": 0, "outside_normalized_session_rows": 0, "empty_volume_rows": 0}
    for symbol in symbols:
        rows = {}
        for bar in records[symbol].values():
            end = bar.label_time + timedelta(seconds=shift)
            if end + timedelta(seconds=2) > as_of:
                filtered["unfinished_rows"] += 1
                continue
            if not "090100" <= end.strftime("%H%M%S") <= "154500":
                filtered["outside_normalized_session_rows"] += 1
                continue
            if bar.volume <= 0:
                filtered["empty_volume_rows"] += 1
                continue
            rows[end] = MarketLeg(symbol, end, float(bar.close), bar.volume)
        normalized.append(rows)
    shared = sorted(set(normalized[0]) & set(normalized[1]))
    pairs = [PairSnapshot(observed_at, "recorded_market", SOURCE,
                          normalized[0][end], normalized[1][end]) for end in shared]
    filtered["unpaired_bars"] = len(set(normalized[0]) ^ set(normalized[1]))
    return pairs, filtered


def _return_samples(rows, bar_seconds):
    return sum(before.naver.bar_end.date() == after.naver.bar_end.date()
               and (after.naver.bar_end - before.naver.bar_end).total_seconds() == bar_seconds
               for before, after in zip(rows, rows[1:]))


def _enough_records(records, symbols, shift, as_of, config):
    pairs, _ = _aligned(records, symbols, shift, as_of, as_of)
    return (len(pairs) >= config.baseline_window
            and (config.beta_calibration is not None
                 or _return_samples(pairs, config.bar_seconds) >= config.beta_window))


def _collect_and_validate_reference(http, token, records, references, symbols, as_of, max_pages, report):
    """참조 봉이 존재하는 날짜만 검증한다. 다른 날짜 조회로 중첩 부족을 숨기지 않는다."""
    for day in sorted({end.date() for end in references}, reverse=True):
        for symbol in symbols:
            # 실제 서버에서 같은 cursor 페이지가 반복된 사례가 있어 최초 한 페이지만 읽는다.
            # 빠진 구간은 아래의 필요한 시간창으로 지정하여 회수한다.
            _fetch_day(http, token, symbol, day, as_of, 1, records[symbol], report)
        shift, checks, failure = _validate_labels(records, references, symbols, as_of)
        report["reference_validation"] = checks
        if shift is not None:
            return shift
        if failure != "insufficient_reference_overlap":
            raise HistoryFailure(failure)
        day_refs = [end for end in references if end.date() == day]
        start = max(min(day_refs) - timedelta(minutes=1),
                    datetime(day.year, day.month, day.day, 9, tzinfo=KST)).strftime("%H%M%S")
        end = min(max(day_refs), datetime(day.year, day.month, day.day, 15, 45, tzinfo=KST)).strftime("%H%M%S")
        for position, symbol in enumerate(symbols):
            # 이미 한 가설로 검증된 종목은 다시 요청하지 않는다.
            if any(item["checks"][position]["matches"] >= MIN_REFERENCE_BARS
                   and item["checks"][position]["mismatches"] == 0 for item in checks):
                continue
            query = _fetch_day(http, token, symbol, day, as_of, 1, records[symbol], report,
                               start=start, end=end, purpose="reference")
            if query["new_rows"] == 0 and query["outside_time_rows"]:
                report["ignored_time_windows"] += 1
        shift, checks, failure = _validate_labels(records, references, symbols, as_of)
        report["reference_validation"] = checks
        if shift is not None:
            return shift
        if failure != "insufficient_reference_overlap":
            raise HistoryFailure(failure)
        # 참조가 없는 이전 날은 조회하지 않는다. 다음 반복도 실제 참조일뿐이다.
    raise HistoryFailure("insufficient_reference_overlap")


def _fill_history(http, token, records, symbols, shift, as_of, config, lookback_days, max_pages, report):
    queried = {(query["symbol"], query["date"]) for query in report["queries"] if query["purpose"] == "day"}
    for offset in range(lookback_days):
        if _enough_records(records, symbols, shift, as_of, config):
            return
        day = as_of.date() - timedelta(days=offset)
        if day.weekday() >= 5:
            continue
        for symbol in symbols:
            if (symbol, day.isoformat()) not in queried:
                _fetch_day(http, token, symbol, day, as_of, 1, records[symbol], report)
                queried.add((symbol, day.isoformat()))
        if _enough_records(records, symbols, shift, as_of, config):
            return
        lower = datetime(day.year, day.month, day.day, 9, tzinfo=KST)
        upper = min(datetime(day.year, day.month, day.day, 15, 45, tzinfo=KST),
                    (as_of - timedelta(minutes=1, seconds=2)).replace(second=0, microsecond=0))
        inactive_symbols = set()
        # 최신 과거 구간부터 최대 20분씩 한 번만 회수한다. 시간창을 무시하면 중단한다.
        while upper >= lower and len(inactive_symbols) < len(symbols):
            start = max(lower, upper - timedelta(minutes=19))
            minutes = {start + timedelta(minutes=i) for i in range(int((upper - start).total_seconds() // 60) + 1)}
            for symbol in symbols:
                if symbol in inactive_symbols or minutes.issubset(records[symbol]):
                    continue
                query = _fetch_day(http, token, symbol, day, as_of, 1, records[symbol], report,
                                   start=start.strftime("%H%M%S"), end=upper.strftime("%H%M%S"), purpose="fill")
                if query["new_rows"] == 0:
                    inactive_symbols.add(symbol)
                    if query["outside_time_rows"]:
                        report["ignored_time_windows"] += 1
                if _enough_records(records, symbols, shift, as_of, config):
                    return
            upper = start - timedelta(minutes=1)


def _finalize_pairs(records, symbols, shift, as_of, collected_at, config, report, *, warning=None):
    if collected_at < as_of:
        raise HistoryFailure("collection_clock_before_as_of")
    pairs, filtered = _aligned(records, symbols, shift, as_of, collected_at)
    report.update(filtered)
    report.update(status="ready", collected_at=collected_at.isoformat(), time_label="start" if shift else "end",
                  label_shift_seconds=shift, volume_semantics="per_bar_verified_against_websocket",
                  loaded_bars=len(pairs), return_samples=_return_samples(pairs, config.bar_seconds))
    report["sufficient_samples"] = ((config.beta_calibration is not None or report["return_samples"] >= config.beta_window)
                                    and len(pairs) >= config.baseline_window)
    if warning or not report["sufficient_samples"]:
        report["status"] = "partial"
        report["reason"] = warning or "insufficient_history_samples"
    if pairs:
        report["first_bar_end"] = pairs[0].naver.bar_end.isoformat()
        report["last_bar_end"] = pairs[-1].naver.bar_end.isoformat()
    return pairs


def prepare_history(config: EngineConfig, token, reference_rows, *, now, http=None,
                    lookback_days=7, max_pages_per_day=3, clock=None):
    """검증된 초기 자료와 안전한 보고서를 반환한다. 실패 시 자료는 전부 비운다.

    now는 조회 시작 당시의 고정 정보 마감시각이다. 반환 행의 observed_at은 실제
    수집 완료시각이며 과거 봉의 시각으로 되돌리지 않는다. clock은 단위검사용이다.
    """
    as_of = parse_time(now)
    clock = clock or (lambda: datetime.now(KST))
    symbols = (config.naver.symbol, config.index.symbol)
    report = {"mode": "domestic_demo_history", "status": "pending", "source": SOURCE,
              "as_of": as_of.isoformat(), "orders_sent": 0, "requests": 0, "queries": [],
              "duplicate_pages": 0, "duplicate_rows": 0, "cursor_cycles": 0,
              "no_progress_pages": 0, "outside_date_rows": 0, "outside_session_rows": 0, "outside_time_rows": 0,
              "future_rows": 0, "provisional_unfinished_rows": 0, "invalid_rows": 0, "conflicting_rows": 0,
              "reference_validation": [], "loaded_bars": 0, "return_samples": 0,
              "required_return_samples": 0 if config.beta_calibration is not None else config.beta_window,
              "required_baseline_bars": config.baseline_window,
              "beta_source": "daily_returns" if config.beta_calibration is not None else "intraday_returns",
              "volume_semantics": "unverified", "time_label": None,
              "time_window_queries": 0, "time_window_new_rows": 0, "ignored_time_windows": 0,
              "max_requests": MAX_HISTORY_REQUESTS}
    records = {symbol: {} for symbol in symbols}
    pairs, references, shift = [], {}, None
    try:
        if (type(lookback_days) is not int or not 1 <= lookback_days <= 14
                or type(max_pages_per_day) is not int or not 1 <= max_pages_per_day <= 5
                or config.bar_seconds != 60):
            raise HistoryFailure("invalid_history_options")
        if not isinstance(token, str) or not token:
            raise HistoryFailure("missing_access_token")
        earliest = as_of.date() - timedelta(days=lookback_days - 1)
        references = _reference(reference_rows, config, as_of, earliest)
        report["reference_bars"] = len(references)
        http = http if http is not None else HistoryHTTP(symbols)
        shift = _collect_and_validate_reference(http, token, records, references, symbols, as_of, max_pages_per_day, report)
        _fill_history(http, token, records, symbols, shift, as_of, config, lookback_days, max_pages_per_day, report)
        final_shift, checks, failure = _validate_labels(records, references, symbols, as_of)
        report["reference_validation"] = checks
        if final_shift is None or final_shift != shift:
            raise HistoryFailure(failure or "chart_reference_mismatch")
        pairs = _finalize_pairs(records, symbols, shift, as_of, parse_time(clock()), config, report)
    except Exception as exc:
        # 예외 원문과 서버 메시지에는 토큰·헤더·URL이 섞일 수 있다.
        category, details = _failure_details(exc)
        report.update(details)
        recoverable = {"history_timeout", "history_network_error", "history_dns_error", "history_tls_error",
                       "history_http_error", "history_request_limit"}
        if shift is not None and category in recoverable:
            # 이미 두 레그의 규격을 검증한 자료는 추가 조회의 통신 실패로 버리지 않는다.
            try:
                final_shift, checks, failure = _validate_labels(records, references, symbols, as_of)
                report["reference_validation"] = checks
                if final_shift is None or final_shift != shift:
                    raise HistoryFailure(failure or "chart_reference_mismatch")
                pairs = _finalize_pairs(records, symbols, shift, as_of, parse_time(clock()), config, report, warning=category)
            except Exception as finalize_error:
                reason = finalize_error.category if isinstance(finalize_error, HistoryFailure) else "history_finalize_failed"
                report.update(status="failed", reason=reason, loaded_bars=0, sufficient_samples=False)
                pairs = []
        else:
            report.update(status="failed", reason=category, loaded_bars=0, sufficient_samples=False)
            pairs = []
    report["raw_chart_rows"] = {symbol: [bar.record() for _, bar in sorted(records[symbol].items())]
                                for symbol in symbols}
    return pairs, report
