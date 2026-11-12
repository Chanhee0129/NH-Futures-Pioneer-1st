"""이전 5개 거래일의 분봉을 연구용으로 저장한다. 운용 엔진에는 공급하지 않는다."""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, time as day_time
import hashlib
import json
from pathlib import Path
import sys
from uuid import uuid4

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE.parent))
sys.path.insert(0, str(BASE / "trading" / "Opportunity Engine"))

from opportunity.app_token import AppTokenSessionProvider
from opportunity.environment import load_live_environment
from opportunity.history import HistoryHTTP, HistoryFailure, SOURCE, _failure_details, _parse_bar, _request_body, _response
from opportunity.models import EngineConfig, KST, parse_time
from opportunity.session_calendar import CALENDAR_VERSION, is_session

MAX_PAGES = 3
LABEL_SHIFT_SECONDS = 60


class ResearchHistoryHTTP(HistoryHTTP):
    """운용과 별도 실행할 수 있도록 분봉 조회를 최소 2초 간격으로 제한한다."""

    def _pace(self):
        current = self._clock()
        if self._last_request_started is not None:
            delay = 2 - (current - self._last_request_started)
            if delay > 0:
                self._sleep(delay)
        self._last_request_started = self._clock()


def previous_sessions(today, count=5):
    result, day = [], today - timedelta(days=1)
    while len(result) < count:
        if is_session(day):
            result.append(day)
        day -= timedelta(days=1)
    return sorted(result)


def _evaluation_date(value):
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if not isinstance(value, str):
        raise ValueError("evaluation_date_requires_yyyy_mm_dd")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("evaluation_date_requires_yyyy_mm_dd") from exc
    if parsed.isoformat() != value:
        raise ValueError("evaluation_date_requires_yyyy_mm_dd")
    return parsed


def _collection_dates(as_of, include_today, evaluation_date):
    if evaluation_date is not None:
        if include_today:
            raise ValueError("evaluation_date_conflicts_with_include_today")
        evaluation_date = _evaluation_date(evaluation_date)
        if evaluation_date >= as_of.date():
            raise ValueError("evaluation_date_must_precede_collection_date")
        if not is_session(evaluation_date):
            raise ValueError("evaluation_date_must_be_krx_session")
        training = previous_sessions(evaluation_date)
        return training, training + [evaluation_date], evaluation_date
    training = previous_sessions(as_of.date())
    if include_today and not is_session(as_of.date()):
        raise ValueError("include_today_must_be_krx_session")
    return training, training + ([as_of.date()] if include_today else []), None


def _leg(symbol):
    return {"symbol": symbol, "status": "not_checked", "pages": 0, "returned_rows": 0,
            "valid_rows": 0, "positive_volume_rows": 0, "zero_volume_rows": 0,
            "duplicate_rows": 0, "outside_date_rows": 0, "outside_session_rows": 0,
            "unfinished_rows": 0, "conflicting_rows": 0, "pagination_complete": False,
            "coverage_verified": False, "stop_reason": None}


def _read_leg(http, token, symbol, day, as_of, report, detail):
    records, cursor, seen_cursors, seen_pages = {}, "99999999", set(), set()
    detail["status"] = "empty"
    for _ in range(MAX_PAGES):
        if cursor in seen_cursors:
            detail["stop_reason"] = "cursor_cycle"
            break
        if report["requests_attempted"] >= report["max_requests"]:
            raise HistoryFailure("history_request_limit")
        seen_cursors.add(cursor)
        report["requests_attempted"] += 1
        detail["pages"] += 1
        response = http.fetch_chart(_request_body(symbol, day, cursor), token)
        raw, following = _response(response, symbol)
        bars = [_parse_bar(row, symbol) for row in raw]
        detail["returned_rows"] += len(bars)
        signature = hashlib.sha256(json.dumps([bar.record() for bar in bars], sort_keys=True).encode()).hexdigest()
        if signature in seen_pages:
            detail["stop_reason"] = "duplicate_page"
            break
        seen_pages.add(signature)
        if not bars:
            detail.update(stop_reason="empty_page", pagination_complete=True)
            break
        added = 0
        for bar in bars:
            if bar.label_time.date() != day:
                detail["outside_date_rows"] += 1
                continue
            end = bar.label_time + timedelta(seconds=LABEL_SHIFT_SECONDS)
            if end.date() != day or not day_time(9, 1) <= end.time() <= day_time(15, 45):
                detail["outside_session_rows"] += 1
                continue
            if end + timedelta(seconds=2) > as_of:
                detail["unfinished_rows"] += 1
                continue
            previous = records.get(end)
            if previous is not None:
                if previous != bar:
                    detail["conflicting_rows"] += 1
                    raise HistoryFailure("conflicting_chart_rows")
                detail["duplicate_rows"] += 1
                continue
            records[end] = bar
            added += 1
        if not following or set(following) == {"9"}:
            detail.update(stop_reason="end_cursor", pagination_complete=True)
            break
        if added == 0:
            detail["stop_reason"] = "no_progress"
            break
        cursor = following
    else:
        detail["stop_reason"] = "page_limit"
    detail["valid_rows"] = len(records)
    detail["positive_volume_rows"] = sum(bar.volume > 0 for bar in records.values())
    detail["zero_volume_rows"] = len(records) - detail["positive_volume_rows"]
    if records:
        detail.update(first_bar_end=min(records).isoformat(), last_bar_end=max(records).isoformat())
    if detail["positive_volume_rows"]:
        detail["status"] = "available"
    return records


def collect(config, token, *, now, include_today=False, evaluation_date=None, http=None, clock=None):
    """가용한 표본을 반환한다. collected도 세션 전체·시각 의미 검증 성공은 아니다."""
    as_of = parse_time(now).astimezone(KST)
    if not isinstance(token, str) or not token.strip():
        raise ValueError("접근 토큰이 필요합니다.")
    if (config.bar_seconds != 60 or config.stock.symbol == config.index.symbol
            or not config.stock.contract_month or config.stock.contract_month != config.index.contract_month
            or config.stock.expiry_date != config.index.expiry_date
            or any(i.symbol.startswith("SYN_") or "REQUIRED" in i.symbol for i in (config.stock, config.index))):
        raise ValueError("동일 월물의 실제 두 종목과 1분봉 설정이 필요합니다.")
    training, dates, evaluation_date = _collection_dates(as_of, include_today, evaluation_date)
    clock = clock or (lambda: datetime.now(KST))
    http = http if http is not None else ResearchHistoryHTTP((config.stock.symbol, config.index.symbol), timeout=10)
    report = {"schema": "domestic_bar_research_v1", "mode": "five_session_bar_collection",
        "source": SOURCE, "as_of": as_of.isoformat(), "collected_at": as_of.isoformat(),
        "symbols": {"stock": config.stock.symbol, "index": config.index.symbol},
        "contract_month": config.stock.contract_month, "training_sessions": [day.isoformat() for day in training],
        "evaluation_date": evaluation_date.isoformat() if evaluation_date is not None else None,
        "include_today": bool(include_today), "calendar_version": CALENDAR_VERSION,
        "days": [{"date": day.isoformat(), "stock": _leg(config.stock.symbol), "index": _leg(config.index.symbol),
                  "common_bars": 0, "common_positive_bars": 0, "pagination_complete": False,
                  "coverage_verified": False} for day in dates],
        "requests_attempted": 0, "max_requests": len(dates) * 2 * MAX_PAGES,
        "request_interval_seconds": 2, "max_pages_per_leg_day": MAX_PAGES,
        "status": "failed", "time_label": "REST_label_plus_one_minute_unverified",
        "label_shift_seconds": LABEL_SHIFT_SECONDS, "minute_semantics_verified": False,
        "volume_semantics": "REST_cum_trd_qty_unverified", "complete_sessions_verified": False,
        "live_execution_verified": False, "execution_allowed": False, "history_loaded": False,
        "orders_sent": 0, "llm_calls": 0, "broker_account_queries": 0,
        "stopped_reason": None,
        "notice": "표본 수집 결과이며 하루 전체·분봉 시각·거래량 의미·LLM 승인·실제 거래를 검증하지 않습니다. 라이브 초기 자료로 사용하지 않습니다."}
    combined = []
    for day, daily in zip(dates, report["days"]):
        if report["stopped_reason"]:
            break
        legs = {}
        for role in ("stock", "index"):
            symbol = report["symbols"][role]
            detail = daily[role]
            try:
                legs[role] = _read_leg(http, token, symbol, day, as_of, report, detail)
            except Exception as exc:
                reason, diagnostic = _failure_details(exc)
                detail.update(status="failed", reason=reason, error_type=type(exc).__name__, **diagnostic)
                report["stopped_reason"] = ("http_authorization_or_rate_limit" if diagnostic.get("http_status") in (401, 403, 429)
                                             else reason)
                break
        if set(legs) != {"stock", "index"}:
            continue
        daily["pagination_complete"] = all(daily[role]["pagination_complete"] for role in ("stock", "index"))
        stock, index = legs["stock"], legs["index"]
        common = sorted(stock.keys() & index.keys())
        daily["common_bars"] = len(common)
        daily["unpaired_bars"] = len(stock.keys() ^ index.keys())
        eligible = [end for end in common if min(stock[end].volume, index[end].volume) > 0]
        daily["common_positive_bars"] = len(eligible)
        daily["zero_volume_common_bars"] = len(common) - len(eligible)
        daily["missing_minute_slots_between_first_last"] = (int((eligible[-1]-eligible[0]).total_seconds() // 60) + 1 - len(eligible)
                                                             if eligible else 0)
        daily["available"] = bool(eligible)
        for end in eligible:
            combined.append({"bar_end": end.isoformat(), "session_date": day.isoformat(),
                "stock_close": float(stock[end].close), "index_close": float(index[end].close),
                "stock_volume": stock[end].volume, "index_volume": index[end].volume})
    report["training_sessions_available"] = sum(bool(day.get("available")) for day in report["days"] if day["date"] in report["training_sessions"])
    report["bar_count"] = len(combined)
    incomplete = [day for day in report["days"] if not day["pagination_complete"]]
    report["pagination_incomplete_days"] = [day["date"] for day in incomplete]
    report["pagination_incomplete_details"] = [
        {"date": day["date"], "legs": {
            role: {"status": day[role]["status"], "pages": day[role]["pages"],
                   "reason": day[role].get("reason") or day[role]["stop_reason"] or day[role]["status"]}
            for role in ("stock", "index") if not day[role]["pagination_complete"]}}
        for day in incomplete]
    available = sum(bool(day.get("available")) for day in report["days"])
    if available == len(dates) and not report["stopped_reason"] and not incomplete:
        report["status"] = "collected"
    elif available:
        report["status"] = "partial"
    report["reason"] = report["stopped_reason"] or (
        "pagination_incomplete" if incomplete else
        "requested_pages_collected" if report["status"] == "collected" else
        "insufficient_common_positive_bars")
    report["completed_at"] = parse_time(clock()).astimezone(KST).isoformat()
    return report, combined


def arguments(argv=None):
    parser = argparse.ArgumentParser(description="이전 5개 KRX 거래일의 두 종목 1분봉 연구 자료 수집. 주문·LLM 없음")
    parser.add_argument("--use-app-token", action="store_true", required=True, help="앱 국내 모의 토큰만 사용. 자동 발급 없음")
    evaluation = parser.add_mutually_exclusive_group()
    evaluation.add_argument("--include-today", action="store_true", help="현재 완료된 오늘 분봉도 별도 포함")
    evaluation.add_argument("--evaluation-date", type=_evaluation_date, metavar="YYYY-MM-DD",
                            help="완료된 과거 KRX 평가일과 그 직전 5거래일을 수집")
    parser.add_argument("--config", default=str(BASE / "trading" / "Opportunity Engine" / "config.local.json"))
    parser.add_argument("--env-file", default=str(BASE / ".env"))
    parser.add_argument("--output", help="새 결과 폴더. 기존 폴더를 덮어쓰지 않음")
    return parser.parse_args(argv)


def main(argv=None):
    args = arguments(argv)
    now = datetime.now(KST)
    try:
        _collection_dates(now, args.include_today, args.evaluation_date)
    except ValueError as exc:
        print(json.dumps({"status": "failed", "reason": "invalid_collection_dates",
                          "detail": str(exc), "orders_sent": 0, "llm_calls": 0}, ensure_ascii=False))
        return 2
    output = Path(args.output).resolve() if args.output else BASE / "results" / (
        "five_day_bars_" + datetime.now(KST).strftime("%m%d_%H%M%S_") + uuid4().hex[:6])
    try:
        output.mkdir(parents=True, exist_ok=False)
    except OSError as exc:
        print(json.dumps({"status": "failed", "reason": "new_output_directory_required", "error_type": type(exc).__name__}, ensure_ascii=False))
        return 2
    report, bars = {}, []
    try:
        config = EngineConfig.from_dict(json.loads(Path(args.config).read_text(encoding="utf-8-sig")))
        credentials = load_live_environment(BASE / ".env", env_file=args.env_file)
        provider = AppTokenSessionProvider(credentials, clock=lambda: datetime.now(KST))
        token = provider.get_access_token()
        report, bars = collect(config, token, now=now, include_today=args.include_today,
                               evaluation_date=args.evaluation_date)
        report["authentication"] = provider.authentication_metadata
    except Exception as exc:
        report = {"schema": "domestic_bar_research_v1", "status": "failed", "reason": "collection_setup_failed",
                  "error_type": type(exc).__name__, "live_execution_verified": False, "execution_allowed": False,
                  "orders_sent": 0, "llm_calls": 0, "broker_account_queries": 0}
    report.update(output=str(output), bars_file="bars.jsonl")
    try:
        data = "".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in bars).encode("utf-8")
        (output / "bars.jsonl").write_bytes(data)
        report["bars_sha256"] = hashlib.sha256(data).hexdigest()
        (output / "manifest.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as exc:
        report.update(status="failed", reason="report_write_failed", error_type=type(exc).__name__)
    console = {key: value for key, value in report.items() if key != "days"}
    console["days"] = [{"date": day["date"], "stock_status": day["stock"]["status"],
                        "index_status": day["index"]["status"],
                        "common_positive_bars": day["common_positive_bars"],
                        "pagination_complete": day["pagination_complete"],
                        "stock_reason": day["stock"].get("reason"),
                        "index_reason": day["index"].get("reason")}
                       for day in report.get("days", [])]
    print(json.dumps(console, ensure_ascii=False, indent=2))
    return 0 if report["status"] == "collected" else 1


if __name__ == "__main__":
    raise SystemExit(main())
