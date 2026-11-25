"""시간대별 마이크로 금 손절·익절 배수를 산정한다."""

from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
import json
from math import ceil
from pathlib import Path
from statistics import mean, quantiles

WEEK_ROOT = Path(__file__).resolve().parents[1]
KST = timezone(timedelta(hours=9))
STEP = timedelta(minutes=5)
HOLD = timedelta(minutes=30)
WINDOWS = {"09:00–12:00": (9, 12), "21:00–24:00": (21, 24)}


@dataclass(frozen=True)
class Bar:
    open: int
    high: int
    low: int
    close: int
    volume: int


def local_time(value: str) -> datetime:
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is None:
        raise ValueError(f"시간대가 없는 시세: {value}")
    return stamp.astimezone(KST)


def rows(path: Path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        yield from csv.DictReader(stream)


def load_bars(path: Path) -> dict[tuple[str, datetime], Bar]:
    result = {}
    for row in rows(path):
        ticker = row["ticker"].replace("MGCZ26", "MGCZ6")
        stamp = local_time(row["start_utc"])
        prices = [Decimal(row[name]) * 10 for name in ("open", "high", "low", "close")]
        volume = Decimal(row["volume"])
        if (stamp.minute % 5 or stamp.second or stamp.microsecond or
                any(price <= 0 or price != price.to_integral_value() for price in prices) or
                volume < 0 or volume != volume.to_integral_value()):
            raise ValueError(f"5분 경계, 가격 틱 또는 거래량이 올바르지 않습니다: {path.name}, {stamp}")
        bar = Bar(*(int(price) for price in prices), int(volume))
        if not bar.low <= min(bar.open, bar.close) <= max(bar.open, bar.close) <= bar.high:
            raise ValueError(f"고가·저가가 올바르지 않습니다: {path.name}, {stamp}")
        key = (ticker, stamp)
        if key in result and result[key] != bar:
            raise ValueError(f"동일 시각의 값이 충돌합니다: {path.name}, {stamp}")
        result[key] = bar
    return result


def slot_counts(bars: dict, day: date) -> dict[str, int]:
    midnight = datetime.combine(day, time(), KST)
    return {
        name: sum(("MGCZ6", midnight + STEP * i) in bars for i in range(start * 12, end * 12))
        for name, (start, end) in WINDOWS.items()
    }


def append_sources(bars: dict, after: date, through: date,
                   recent_data: Path | None, nh_bars: Path | None) -> dict:
    nh_by_date: dict[date, dict] = {}
    if nh_bars is not None:
        for key, bar in load_bars(nh_bars).items():
            day = key[1].date()
            if after < day <= through:
                nh_by_date.setdefault(day, {})[key] = bar
    coverage = {}
    for offset in range(1, (through - after).days + 1):
        day = after + timedelta(days=offset)
        file = recent_data / f"MGCZ6_{day}_5min.csv" if recent_data is not None else None
        if file is not None and file.is_file():
            new = load_bars(file)
            if not new or any(ticker != "MGCZ6" or stamp.date() != day for ticker, stamp in new):
                raise ValueError(f"수집 날짜 또는 월물이 맞지 않습니다: {file.name}")
            source = "Massive"
        else:
            new = nh_by_date.get(day, {})
            source = "NH" if new else None
        bars.update(new)
        if day.weekday() < 5:
            counts = slot_counts(new, day)
            coverage[str(day)] = {"source": source, "bars_by_window": counts, "complete": all(n == 36 for n in counts.values())}
    return coverage


def historical_signals(predictions: Path, before: date):
    for row in rows(predictions):
        start = local_time(row["entry_kst"])
        if start.date() <= before and local_time(row["exit_kst"]) - start == HOLD:
            side = "LONG" if Decimal(row["xgboost_probability_up"]) >= Decimal("0.5") else "SHORT"
            yield row["ticker"], start, side


def window_for(stamp: datetime) -> str | None:
    midnight = datetime.combine(stamp.date(), time(), KST)
    for name, (start, end) in WINDOWS.items():
        if midnight + timedelta(hours=start) <= stamp and stamp + HOLD <= midnight + timedelta(hours=end):
            return name
    return None


def excursions(bars: dict, ticker: str, start: datetime, side: str) -> tuple[float, int, int] | None:
    candles = [bars.get((ticker, start + i * STEP)) for i in range(-13, 6)]
    if any(bar is None for bar in candles):
        return None
    prior, forward = candles[:13], candles[13:]
    atr = mean(max(bar.high - bar.low, abs(bar.high - previous.close), abs(bar.low - previous.close))
               for previous, bar in zip(prior, prior[1:]))
    if atr <= 0:
        return None
    entry = forward[0].open
    low = min(bar.low for bar in forward)
    high = max(bar.high for bar in forward)
    adverse, favorable = (entry - low, high - entry) if side == "LONG" else (high - entry, entry - low)
    return atr, adverse, favorable


def percentile(values, percent):
    return quantiles(values, n=100, method="inclusive")[percent - 1] if len(values) > 1 else values[0]


def calibrate(bars: dict, signals: list) -> dict:
    samples: dict[str, list] = {name: [] for name in WINDOWS}
    previous_exit: dict[tuple, datetime] = {}
    for ticker, start, side in sorted(signals, key=lambda signal: signal[1]):
        window = window_for(start)
        if window is None or start.weekday() >= 5:
            continue
        key = window, start.date()
        if key in previous_exit and start <= previous_exit[key]:
            continue
        move = excursions(bars, ticker, start, side)
        if move is not None:
            samples[window].append((start.date(), side, *move))
            previous_exit[key] = start + HOLD

    result = {}
    for name, sample in samples.items():
        if not sample:
            raise ValueError(f"산정할 유효 거래가 없습니다: {name}")
        stop = round(percentile([adverse / atr for _, _, atr, adverse, _ in sample], 60), 4)
        target = round(percentile([favorable / atr for _, _, atr, _, favorable in sample], 70), 4)
        atr_median = percentile([atr for _, _, atr, _, _ in sample], 50)
        days = sorted({day for day, *_ in sample})
        result[name] = {
            "trades": len(sample), "trading_days": len(days), "first_day": str(days[0]), "last_day": str(days[-1]),
            "long_trades": sum(side == "LONG" for _, side, *_ in sample),
            "median_atr_ticks": round(atr_median, 2), "stop_atr_multiplier": stop, "target_atr_multiplier": target,
            "stop_ticks_at_median_atr": ceil(atr_median * stop), "target_ticks_at_median_atr": ceil(atr_median * target),
        }
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--through", required=True, type=date.fromisoformat, help="마지막 한국시간 날짜 (포함)")
    parser.add_argument("--bars", required=True, type=Path, help="기존 5분봉 CSV 경로")
    parser.add_argument("--predictions", required=True, type=Path, help="기존 진입 신호 예측 CSV 경로")
    parser.add_argument("--recent-data", type=Path, help="추가 Massive 일별 5분봉 CSV 디렉터리")
    parser.add_argument("--nh-bars", type=Path, help="Massive 자료가 없는 날에 사용할 NH 5분봉 CSV 경로")
    parser.add_argument("--allow-incomplete", action="store_true", help="데이터 누락을 표시한 예비 산정 허용")
    parser.add_argument("--output", type=Path, help="결과 JSON 저장 경로. 기본값은 이 주차의 results 폴더")
    args = parser.parse_args(argv)

    for name in ("bars", "predictions", "nh_bars"):
        path = getattr(args, name)
        if path is not None and not path.is_file():
            parser.error(f"입력 파일이 없습니다: {path}")
    if args.recent_data is not None and not args.recent_data.is_dir():
        parser.error(f"추가 5분봉 디렉터리가 없습니다: {args.recent_data}")

    bars = load_bars(args.bars)
    original_days = {stamp.date() for _, stamp in bars}
    cutoff = min(max(original_days), args.through)
    coverage = append_sources(bars, cutoff, args.through, args.recent_data, args.nh_bars)
    incomplete = [day for day, record in coverage.items() if not record["complete"]]
    if incomplete and not args.allow_incomplete:
        parser.exit(2, f"{args.through}까지 완료되지 않은 날짜: {', '.join(incomplete)}\n")

    old_signals = list(historical_signals(args.predictions, cutoff))
    complete_days = {date.fromisoformat(day) for day, record in coverage.items() if record["complete"]}
    recent = []
    if complete_days:
        from .recent_signals import predict_recent

        recent = [signal for signal in predict_recent(bars, cutoff, args.through) if signal[1].date() in complete_days]
    result = {
        "state": "PARTIAL" if incomplete else "COMPLETE",
        "requested_through_kst": str(args.through), "massive_original_through_kst": str(cutoff),
        "original_trading_weekdays": sum(day <= cutoff for day in original_days),
        "recent_coverage_kst": coverage, "incomplete_dates": incomplete,
        "method": {"atr_completed_5m_bars": 12, "holding_minutes": 30, "entry": "5분봉 시가",
                   "stop_excursion_percentile": 60, "target_excursion_percentile": 70,
                   "model": "5주차 고정 XGBoost, 예측 0.5 기준", "role": "계수 산정, 독립 수익성 검증과 별개"},
        "massive_original_only": calibrate(bars, old_signals),
        "including_available_recent_complete_days": calibrate(bars, old_signals + recent),
    }
    serialized = json.dumps(result, indent=2, ensure_ascii=False) + "\n"
    suffix = ".partial.json" if incomplete else ".json"
    output = args.output or WEEK_ROOT / "results" / f"calibration_through_{args.through}{suffix}"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(serialized, encoding="utf-8")
    print(serialized, end="")
    return 0
