"""검증된 비교 보고서의 일별 수익률로 당일 고정 베타를 준비한다.

일봉 회귀와 장중 스프레드의 평균·표준편차는 서로 다른 추정 단계다.
이 파일의 준비 완료는 장중 평균회귀·체결·수익성 검증을 뜻하지 않는다.
"""
from __future__ import annotations

from datetime import date
import math

from .models import finite, parse_time
from .stock_comparison_analysis import _fit
from .session_calendar import require_latest_close


SCHEMA = "daily-beta-1"
MARKET_SOURCE = "NH_DOMESTIC_DEMO_REST"


def _day(value, field):
    if not isinstance(value, str):
        raise ValueError(f"{field}: YYYY-MM-DD 날짜가 필요합니다.")
    try:
        result = date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{field}: 날짜가 올바르지 않습니다.") from None
    if result.isoformat() != value:
        raise ValueError(f"{field}: YYYY-MM-DD 날짜가 필요합니다.")
    return result


def _timestamp(value, field):
    try:
        return parse_time(value)
    except (ValueError, TypeError, AttributeError):
        raise ValueError(f"{field}: 시간대가 있는 시각이 필요합니다.") from None


def _identity(config, session):
    stock, index = config.naver, config.index
    if (not stock.contract_month or stock.contract_month != index.contract_month
            or not stock.expiry_date or not index.expiry_date):
        raise ValueError("일봉 베타에는 동일 월물과 두 만기일이 필요합니다.")
    if stock.expiry_date != index.expiry_date:
        raise ValueError("주식선물과 지수선물의 만기일이 다릅니다.")
    if any(_day(leg.expiry_date, "expiry_date") <= session for leg in (stock, index)):
        raise ValueError("만기일 또는 만기 이후에는 일봉 베타를 사용할 수 없습니다.")
    return {
        "stock_symbol": stock.symbol, "index_symbol": index.symbol,
        "contract_month": stock.contract_month,
        "stock_expiry_date": stock.expiry_date, "index_expiry_date": index.expiry_date,
    }


def _read_returns(rows, window, session):
    if type(window) is not int or not 3 <= window <= 250:
        raise ValueError("일봉 베타 창은 3~250개 수익률이어야 합니다.")
    if not isinstance(rows, list) or len(rows) != window:
        raise ValueError("일봉 베타 수익률 표본 수가 설정 창과 다릅니다.")
    checked, previous_end = [], None
    for raw in rows:
        if not isinstance(raw, dict):
            raise ValueError("일별 수익률 표본은 객체여야 합니다.")
        before = _day(raw.get("before"), "before")
        after = _day(raw.get("after"), "after")
        if (before >= after or after >= session or before.weekday() >= 5
                or after.weekday() >= 5):
            raise ValueError("일별 수익률에는 당일 이전의 완료된 평일 종가가 필요합니다.")
        if previous_end is not None and before < previous_end:
            raise ValueError("일별 수익률이 중복되거나 시간순서가 올바르지 않습니다.")
        stock_return = finite(raw.get("stock_return"), "stock_return")
        index_return = finite(raw.get("index_return"), "index_return")
        if min(stock_return, index_return) <= -1:
            raise ValueError("양의 종가에서 산출한 일별 수익률이어야 합니다.")
        checked.append({"before": before.isoformat(), "after": after.isoformat(),
                        "stock_return": stock_return, "index_return": index_return})
        previous_end = after
    return checked


def _calculate(rows):
    try:
        fit = _fit([row["index_return"] for row in rows],
                   [row["stock_return"] for row in rows])
    except (OverflowError, ValueError, ZeroDivisionError):
        raise ValueError("일별 수익률 회귀를 계산할 수 없습니다.") from None
    if not fit["ready"] or any(not math.isfinite(fit[key]) for key in ("beta", "intercept", "r_squared")):
        raise ValueError("일별 수익률의 유효한 회귀를 계산할 수 없습니다.")
    return {**fit, "samples": len(rows), "source": "daily_returns", "return_frequency": "daily",
            "first_price_date": rows[0]["before"], "last_price_date": rows[-1]["after"],
            "first_return_end": rows[0]["after"], "last_return_end": rows[-1]["after"]}


def validate_daily_calibration(value, config, now):
    """저장된 당일 보정값을 검증하고 원 수익률로 다시 계산한 회귀를 반환한다."""
    now = _timestamp(now, "now")
    if not isinstance(value, dict) or value.get("schema_version") != SCHEMA:
        raise ValueError("지원하지 않는 일봉 베타 보정 형식입니다.")
    if value.get("source") != "daily_returns" or value.get("market_source") != MARKET_SOURCE:
        raise ValueError("일봉 베타 자료의 출처가 올바르지 않습니다.")
    session = _day(value.get("session_date"), "session_date")
    if session != now.date() or session.weekday() >= 5:
        raise ValueError("일봉 베타는 작성한 거래일에만 사용할 수 있습니다.")
    identity = _identity(config, session)
    if any(value.get(key) != expected for key, expected in identity.items()):
        raise ValueError("일봉 베타의 종목·계약월·만기일이 현재 설정과 다릅니다.")
    created = _timestamp(value.get("created_at"), "created_at")
    source_at = _timestamp(value.get("source_as_of"), "source_as_of")
    completed = _timestamp(value.get("source_completed_at"), "source_completed_at")
    if (not source_at <= completed <= created <= now or created.date() != session
            or source_at.date() != session):
        raise ValueError("일봉 베타에 미래 시각 또는 다른 거래일의 보고서가 포함되어 있습니다.")
    if (value.get("exploratory") is not True or value.get("calendar_continuity_verified") is not False
            or value.get("intraday_mean_reversion_verified") is not False):
        raise ValueError("일봉 베타의 탐색·미검증 상태를 변경할 수 없습니다.")
    if config.daily_beta_window is not None and value.get("window") != config.daily_beta_window:
        raise ValueError("일봉 베타 표본 수가 명시한 daily_beta_window와 다릅니다.")
    rows = _read_returns(value.get("returns"), value.get("window"), session)
    fit = _calculate(rows)
    stored = value.get("fit")
    if not isinstance(stored, dict):
        raise ValueError("저장된 회귀 요약이 없습니다.")
    for key in ("beta", "intercept", "r_squared"):
        number = finite(stored.get(key), key)
        if not math.isclose(number, fit[key], rel_tol=1e-12, abs_tol=1e-14):
            raise ValueError("저장된 회귀값과 원 수익률의 재계산 결과가 다릅니다.")
    if stored.get("samples") != len(rows):
        raise ValueError("저장된 회귀 표본 수가 원 자료와 다릅니다.")
    freshness = require_latest_close(_day(rows[-1]["after"], "after"), session)
    return {**fit, **freshness, "session_date": session.isoformat(), "source_as_of": source_at.isoformat(),
            "market_source": MARKET_SOURCE, "exploratory": True,
            "calendar_continuity_verified": False, "intraday_mean_reversion_verified": False}


def build_daily_calibration(report, config, now, window=20):
    """성공한 같은 월물 비교 보고서에서 선택 페어의 마지막 window개를 고정한다."""
    now = _timestamp(now, "now")
    if not isinstance(report, dict) or report.get("status") != "success":
        raise ValueError("성공한 종목 비교 보고서가 필요합니다.")
    if (report.get("mode") != "domestic_demo_stock_comparison"
            or report.get("source") != MARKET_SOURCE):
        raise ValueError("국내 모의 API 종목 비교 보고서가 필요합니다.")
    if type(window) is not int or not 3 <= window <= 250:
        raise ValueError("일봉 베타 창은 3~250개 수익률이어야 합니다.")
    identity = _identity(config, now.date())
    stock_matches = [row for row in report.get("stocks", [])
                     if isinstance(row, dict) and row.get("symbol") == config.naver.symbol]
    index = report.get("index")
    if len(stock_matches) != 1 or not isinstance(index, dict):
        raise ValueError("비교 보고서에서 현재 두 종목을 확인할 수 없습니다.")
    for row, leg in ((stock_matches[0], config.naver), (index, config.index)):
        if any(row.get(key) != getattr(leg, key) for key in ("symbol", "contract_month", "expiry_date")):
            raise ValueError("비교 보고서와 현재 종목의 계약 정보가 다릅니다.")
    analysis = report.get("analysis")
    if (not isinstance(analysis, dict) or analysis.get("status") != "ready"
            or analysis.get("index_symbol") != config.index.symbol
            or analysis.get("exploratory") is not True
            or analysis.get("calendar_continuity_verified") is not False
            or analysis.get("intraday_mean_reversion_verified") is not False):
        raise ValueError("사용 가능한 탐색용 일별 수익률 분석이 없습니다.")
    raw_rows = analysis.get("common_daily_returns")
    if not isinstance(raw_rows, list) or not window <= len(raw_rows) <= 10000:
        raise ValueError("요청한 일봉 베타 창의 표본이 부족합니다.")
    rows = []
    for row in raw_rows[-window:]:
        if not isinstance(row, dict) or not isinstance(row.get("returns"), dict):
            raise ValueError("비교 보고서의 일별 수익률 형식이 올바르지 않습니다.")
        rows.append({"before": row.get("before"), "after": row.get("after"),
                     "stock_return": row["returns"].get(config.naver.symbol),
                     "index_return": row["returns"].get(config.index.symbol)})
    rows = _read_returns(rows, window, now.date())
    value = {
        "schema_version": SCHEMA, "source": "daily_returns", "market_source": MARKET_SOURCE,
        "session_date": now.date().isoformat(), "created_at": now.isoformat(),
        "source_as_of": report.get("as_of"), "source_completed_at": report.get("completed_at"),
        "source_mode": report["mode"], "source_contract_series": report.get("contract_series"),
        **identity, "window": window, "returns": rows, "fit": _calculate(rows),
        "exploratory": True, "calendar_continuity_verified": False,
        "intraday_mean_reversion_verified": False,
        "notice": "일별 수익률의 당일 고정 베타입니다. 장중 Z점수 기준·수렴·수익성은 별도 검증이 필요합니다.",
    }
    validate_daily_calibration(value, config, now)
    return value
