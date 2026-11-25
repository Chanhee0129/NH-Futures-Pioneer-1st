"""후보 거래의 과거 시세로 ATR 배수와 손실 예산을 산정한다."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from math import ceil
from typing import Sequence

from .calibrate_risk import Bar, HOLD, KST, STEP, WINDOWS, excursions, percentile, window_for


SESSION_BY_WINDOW = dict(zip(WINDOWS, ("morning", "evening"), strict=True))
ROUND_TRIP_COST_USD = 6


@dataclass(frozen=True)
class Candidate:
    ticker: str
    entered_at: datetime
    direction: int
    atr_ticks: float
    adverse_ticks: int
    favorable_ticks: int


def atr_exit_pnl_ticks(
    candles: Sequence[Bar], direction: int, stop_ticks: int, target_ticks: int
) -> tuple[int, int, str, bool] | None:
    """진입 봉 시가 기준 청산 손익·봉 인덱스·사유·봉 내 양쪽 충족 여부."""
    entry = candles[0].open
    for index, candle in enumerate(candles):
        opening = direction * (candle.open - entry)
        adverse = direction * ((candle.low if direction == 1 else candle.high) - entry)
        favorable = direction * ((candle.high if direction == 1 else candle.low) - entry)
        if opening <= -stop_ticks:
            return opening, index, "STOP_LOSS", False
        if opening >= target_ticks:
            return target_ticks, index, "TAKE_PROFIT", False
        if adverse <= -stop_ticks:
            return -stop_ticks, index, "STOP_LOSS", favorable >= target_ticks
        if favorable >= target_ticks:
            return target_ticks, index, "TAKE_PROFIT", False
    return None


def _sample_candidates(bars, signals, through: date):
    samples = {window: [] for window in WINDOWS}
    counts = {window: dict(candidate_signals=0, skipped_busy=0, skipped_missing_path=0) for window in WINDOWS}
    previous_exit = {}
    for ticker, stamp, side in sorted(signals, key=lambda signal: signal[1]):
        stamp = stamp.astimezone(KST)
        window = window_for(stamp)
        day = stamp.date()
        if window is None or day > through or day.weekday() >= 5:
            continue
        counts[window]["candidate_signals"] += 1
        key = window, day
        if key in previous_exit and stamp <= previous_exit[key]:
            counts[window]["skipped_busy"] += 1
            continue
        excursion = excursions(bars, ticker, stamp, side)
        if excursion is None:
            counts[window]["skipped_missing_path"] += 1
            continue
        samples[window].append(Candidate(ticker, stamp, 1 if side == "LONG" else -1, *excursion))
        previous_exit[key] = stamp + HOLD
    return samples, counts


def _modeled_net(bars, sample, stop_ticks, target_ticks, through):
    candles = [bars[sample.ticker, sample.entered_at + index * STEP] for index in range(HOLD // STEP)]
    exit_fill = atr_exit_pnl_ticks(candles, sample.direction, stop_ticks, target_ticks)
    if exit_fill is not None:
        return exit_fill[0] - ROUND_TRIP_COST_USD
    exit_at = sample.entered_at + HOLD
    after = bars.get((sample.ticker, exit_at)) if exit_at.date() <= through else None
    price = after.open if after else candles[-1].close
    return sample.direction * (price - candles[0].open) - ROUND_TRIP_COST_USD


def calibrate_policy(bars, signals, through: date) -> dict:
    """전략과 시간대를 고정하고 cutoff 이하의 진입·가격으로만 정책을 산정한다."""
    samples, counts = _sample_candidates(bars, signals, through)
    sessions, modeled_by_day = {}, defaultdict(list)
    trading_days = []
    for window, session_samples in samples.items():
        if not session_samples:
            raise ValueError(f"위험관리 기준 산정 표본 없음 ({through}, {window})")
        stop = round(percentile([s.adverse_ticks / s.atr_ticks for s in session_samples], 60), 4)
        target = round(percentile([s.favorable_ticks / s.atr_ticks for s in session_samples], 70), 4)
        plan = [ceil(s.atr_ticks * stop) + ROUND_TRIP_COST_USD for s in session_samples]
        trade_limit = ceil(percentile(plan, 75))
        days = {sample.entered_at.date() for sample in session_samples}
        trading_days.append(days)
        sessions[SESSION_BY_WINDOW[window]] = {
            "window_kst": window,
            **counts[window],
            "trades": len(session_samples),
            "trading_days": len(days),
            "stop_atr_multiplier": stop,
            "target_atr_multiplier": target,
            "trade_limit_usd": trade_limit,
            "trade_limit_blocks": sum(planned > trade_limit for planned in plan),
        }
        for sample, planned in zip(session_samples, plan, strict=True):
            if planned > trade_limit:
                continue
            target_ticks = ceil(sample.atr_ticks * target)
            net = _modeled_net(bars, sample, planned - ROUND_TRIP_COST_USD, target_ticks, through)
            modeled_by_day[sample.entered_at.date()].append((sample.entered_at, net))

    common_days = set.intersection(*trading_days)
    if not common_days:
        raise ValueError(f"하루 한도 산정에 필요한 양 세션 공통 표본 없음 ({through})")
    daily_losses = []
    for day in common_days:
        net = lowest = 0
        for _, pnl in sorted(modeled_by_day[day]):
            net += pnl
            lowest = min(lowest, net)
        daily_losses.append(-lowest)
    daily_q90 = percentile(daily_losses, 90)
    return {
        "through_kst": through.isoformat(),
        "sessions": sessions,
        "daily_limit_usd": ceil(daily_q90),
        "daily_paired_days": len(common_days),
        "daily_limit_p90_usd": daily_q90,
        "round_trip_cost_usd": ROUND_TRIP_COST_USD,
    }
