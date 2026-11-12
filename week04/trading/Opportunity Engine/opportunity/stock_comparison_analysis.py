"""세 주식선물을 같은 지수·일별 표본으로 비교하는 순수 계산 함수."""
from __future__ import annotations

from datetime import date
import math
from statistics import mean, median

from .models import parse_time


def _read_rows(raw_rows, symbol, evaluation_day):
    if not isinstance(raw_rows, list):
        raise ValueError("일봉 자료는 목록이어야 합니다.")
    rows, duplicates, excluded = {}, 0, 0
    for raw in raw_rows:
        if not isinstance(raw, dict) or not isinstance(raw.get("date"), str):
            raise ValueError("일봉 날짜 형식이 올바르지 않습니다.")
        try:
            day = date.fromisoformat(raw["date"])
        except ValueError:
            raise ValueError("일봉 날짜 형식이 올바르지 않습니다.") from None
        # 당일 미완성 종가·미래 가격은 비교와 값 검증에 사용하지 않는다.
        if day >= evaluation_day:
            excluded += 1
            continue
        if raw.get("symbol") != symbol or day.weekday() >= 5:
            raise ValueError("일봉 종목 또는 날짜가 올바르지 않습니다.")
        if isinstance(raw.get("close"), bool) or isinstance(raw.get("volume"), bool):
            raise ValueError("일봉 가격 또는 거래량이 올바르지 않습니다.")
        try:
            close, volume = float(raw["close"]), float(raw["volume"])
        except (KeyError, TypeError, ValueError, OverflowError):
            raise ValueError("일봉 가격 또는 거래량이 올바르지 않습니다.") from None
        if (not math.isfinite(close) or close <= 0 or not math.isfinite(volume)
                or volume < 0 or volume != int(volume)):
            raise ValueError("일봉 가격 또는 거래량이 올바르지 않습니다.")
        values = (close, int(volume))
        if day in rows:
            if rows[day] != values:
                raise ValueError("충돌하는 중복 일봉입니다.")
            duplicates += 1
        rows[day] = values
    return rows, duplicates, excluded


def _empty_fit(reason):
    return {"ready": False, "reason": reason, "beta": None, "r_squared": None,
            "correlation": None, "intercept": None}


def _fit(xs, ys):
    if len(xs) < 3:
        return _empty_fit("insufficient_exploratory_samples")
    mx, my = mean(xs), mean(ys)
    xx = math.fsum((x - mx) ** 2 for x in xs)
    yy = math.fsum((y - my) ** 2 for y in ys)
    if min(xx, yy) <= 1e-16:
        return _empty_fit("zero_return_variance")
    xy = math.fsum((x - mx) * (y - my) for x, y in zip(xs, ys))
    beta = xy / xx
    correlation = max(-1.0, min(1.0, xy / math.sqrt(xx * yy)))
    return {"ready": True, "reason": None, "beta": beta,
            "r_squared": correlation ** 2, "correlation": correlation,
            "intercept": my - beta * mx}


def _window(samples, stocks, index_symbol, requested):
    enough = requested is None or len(samples) >= requested
    chosen = (samples if requested is None else samples[-requested:]) if enough else []
    result = {"status": "unavailable", "requested_samples": requested,
              "available_samples": len(samples), "samples": len(chosen),
              "first_price_date": chosen[0]["before"] if chosen else None,
              "last_price_date": chosen[-1]["after"] if chosen else None,
              "return_date_pairs": [{"before": x["before"], "after": x["after"]} for x in chosen],
              "fits": {}}
    for stock in stocks:
        symbol = stock["symbol"]
        fit = (_fit([x["returns"][index_symbol] for x in chosen],
                    [x["returns"][symbol] for x in chosen])
               if enough else _empty_fit("insufficient_window_samples"))
        result["fits"][symbol] = {"name": stock["name"], "symbol": symbol, **fit}
    ready = sum(fit["ready"] for fit in result["fits"].values())
    if ready:
        result["status"] = "ready" if ready == len(stocks) else "partial"
    result["reason"] = (None if ready == len(stocks) else
                        "insufficient_window_samples" if not enough else
                        "insufficient_exploratory_samples" if len(chosen) < 3 else
                        "zero_return_variance")
    return result


def analyze_stocks(raw_daily_rows, stocks, index_symbol, *, as_of, windows=(10, 20, 30, 60)):
    """기존 관측 날짜의 인접 구간만 써서 세 주식의 베타·설명력을 비교한다.

    모든 종목에서 빠진 날짜는 이 함수만으로 식별할 수 없으므로 거래일
    연속성이 검증되었다고 표시하지 않는다. 고정 창의 표본 부족을 더 짧은
    창으로 대체하지 않으며, 전체 가용 표본은 별도 탐색치로 제공한다.
    """
    stamp = parse_time(as_of)
    if not isinstance(raw_daily_rows, dict) or not isinstance(stocks, (list, tuple)) or len(stocks) != 3:
        raise ValueError("세 주식의 종목 정보와 일봉 자료가 필요합니다.")
    if any(not isinstance(stock, dict) or not isinstance(stock.get("name"), str)
           or not stock["name"].strip() or not isinstance(stock.get("symbol"), str)
           or not stock["symbol"].strip() for stock in stocks):
        raise ValueError("종목명과 종목코드가 필요합니다.")
    symbols = [stock["symbol"] for stock in stocks] + [index_symbol]
    if not isinstance(index_symbol, str) or not index_symbol.strip() or len(set(symbols)) != 4:
        raise ValueError("서로 다른 세 주식선물과 지수선물이 필요합니다.")
    if (not isinstance(windows, (tuple, list)) or not windows
            or any(type(n) is not int or n < 3 for n in windows)
            or len(set(windows)) != len(windows)):
        raise ValueError("비교 창은 3 이상인 서로 다른 정수여야 합니다.")
    names = {stock["symbol"]: stock["name"] for stock in stocks}
    names[index_symbol] = "미니코스피200"
    records, instruments = {}, {}
    for symbol in symbols:
        raw = raw_daily_rows.get(symbol, [])
        rows, duplicates, excluded = _read_rows(raw, symbol, stamp.date())
        records[symbol] = rows
        days = sorted(rows)
        positive = sum(volume > 0 for _, volume in rows.values())
        instruments[symbol] = {
            "name": names[symbol], "symbol": symbol, "received_rows": len(raw),
            "valid_rows": len(rows), "positive_volume_rows": positive,
            "zero_volume_rows": len(rows) - positive, "duplicate_rows": duplicates,
            "today_or_future_rows_excluded": excluded,
            "first_date": days[0].isoformat() if days else None,
            "last_date": days[-1].isoformat() if days else None,
        }
    days = sorted(set().union(*(set(rows) for rows in records.values())))
    common = [day for day in days if all(day in rows and rows[day][1] > 0 for rows in records.values())]
    volume_dates = common[-20:]
    for symbol, instrument in instruments.items():
        instrument.update(
            median_daily_volume=median(records[symbol][day][1] for day in volume_dates) if volume_dates else None,
            volume_sample_count=len(volume_dates),
            volume_dates=[day.isoformat() for day in volume_dates],
            volume_unit="contracts")
    samples, skipped = [], 0
    for before, after in zip(days, days[1:]):
        if any(day not in rows or rows[day][1] <= 0 for rows in records.values() for day in (before, after)):
            skipped += 1
            continue
        returns = {symbol: rows[after][0] / rows[before][0] - 1 for symbol, rows in records.items()}
        if not all(math.isfinite(value) for value in returns.values()):
            raise ValueError("일별 수익률이 유한수가 아닙니다.")
        samples.append({"before": before.isoformat(), "after": after.isoformat(), "returns": returns})
    all_available = _window(samples, stocks, index_symbol, None)
    status = ("no_common_samples" if not samples else "insufficient_samples" if len(samples) < 3
              else "ready" if all_available["status"] == "ready" else all_available["status"])
    return {
        "status": status, "as_of": stamp.isoformat(), "exploratory": True,
        "method": "simple_daily_return_ols_with_intercept_same_four_instrument_date_pairs",
        "index_symbol": index_symbol, "contract_series": "selected_contracts_without_roll",
        "calendar_continuity_verified": False, "intraday_mean_reversion_verified": False,
        "operational_calibration_changed": False,
        "common_positive_close_dates": [day.isoformat() for day in common],
        "common_close_count": len(common), "common_return_samples": len(samples),
        "common_return_date_pairs": [{"before": x["before"], "after": x["after"]} for x in samples],
        "common_daily_returns": samples,
        "excluded_intervals": skipped,
        "windows": {str(n): _window(samples, stocks, index_symbol, n) for n in windows},
        "all_available": all_available, "instruments": instruments,
        "notice": "동일 날짜의 일별 수익률 비교이며 장중 수렴·수익성 검증은 아닙니다. 계약 수 거래량은 가격·승수 차이를 반영하지 않습니다.",
    }
