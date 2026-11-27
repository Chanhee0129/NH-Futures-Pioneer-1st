"""완성봉으로 ATR 청산 거리를 계산하고 실제 청산 가능 가격을 판정한다."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

import pandas as pd

from .model import BAR_DELAY, KST, STEP, DataNotReady, completed_bars


TICK_SIZE = Decimal("0.10")
TICK_VALUE_USD = 1
ATR_BARS = 12
KST_ZONE = ZoneInfo(KST)
ENTRY_START_KST = time(7)
LAST_ENTRY_KST = time(23, 30)
SESSION_END_KST = time(23, 50)
HOLD_TIME = timedelta(minutes=30)
SESSION_ATR = (
    (ENTRY_START_KST, time(20), "morning", Decimal("1.2258"), Decimal("1.8672")),
    (time(20), SESSION_END_KST, "evening", Decimal("1.2956"), Decimal("1.9547")),
)


def _decimal(value) -> Decimal | None:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return number if number.is_finite() else None


def latest_entry_at(end_at: datetime) -> datetime:
    """기본 종료에는 23:30, 더 이른 종료에는 30분 보유가 가능한 마지막 신호를 허용한다."""
    local_end = end_at.astimezone(KST_ZONE)
    if local_end.time() >= SESSION_END_KST:
        return datetime.combine(local_end.date(), LAST_ENTRY_KST, KST_ZONE)
    cutoff = local_end - HOLD_TIME
    return cutoff.replace(minute=cutoff.minute - cutoff.minute % 5, second=0, microsecond=0)


def build_risk_plan(bars: pd.DataFrame, signal_at) -> dict | None:
    """신호 경계까지 끝난 12개 TR의 평균으로 손절·익절 틱 거리를 계산한다."""
    try:
        signal = pd.Timestamp(signal_at)
        if pd.isna(signal) or signal.tzinfo is None or signal != signal.floor(STEP):
            return None
        local_time = signal.tz_convert(KST).time()
    except (ValueError, TypeError, OverflowError):
        return None
    if not ENTRY_START_KST <= local_time <= LAST_ENTRY_KST:
        return None
    _, _, window, stop_multiplier, target_multiplier = next(
        item for item in SESSION_ATR if item[0] <= local_time < item[1])

    try:
        history = completed_bars(bars, signal + BAR_DELAY).tail(ATR_BARS + 1)
    except DataNotReady:
        return None
    if len(history) != ATR_BARS + 1 or not history["start_utc"].diff().iloc[1:].eq(STEP).all():
        return None

    previous_close = Decimal(str(history.iloc[0]["close"]))
    true_range_sum = Decimal(0)
    for bar in history.iloc[1:].itertuples(index=False):
        high, low = Decimal(str(bar.high)), Decimal(str(bar.low))
        true_range_sum += max(high - low, abs(high - previous_close), abs(low - previous_close))
        previous_close = Decimal(str(bar.close))
    if true_range_sum <= 0:
        return None

    tick_divisor = TICK_SIZE * ATR_BARS
    stop_whole, stop_remainder = divmod(true_range_sum * stop_multiplier, tick_divisor)
    target_whole, target_remainder = divmod(true_range_sum * target_multiplier, tick_divisor)
    stop_ticks = int(stop_whole) + bool(stop_remainder)
    target_ticks = int(target_whole) + bool(target_remainder)
    return {
        "window": window,
        "atr_ticks": format(true_range_sum / tick_divisor, "f"),
        "stop_ticks": stop_ticks,
        "target_ticks": target_ticks,
    }


def risk_ticks(plan: dict | None) -> tuple[int, int] | None:
    """진입과 청산에서 쓰는 손절·익절 거리를 검증한다."""
    if not isinstance(plan, dict):
        return None
    stop, target = plan.get("stop_ticks"), plan.get("target_ticks")
    if type(stop) is not int or type(target) is not int or min(stop, target) <= 0:
        return None
    return stop, target


def exit_levels(plan: dict | None, side: str, entry_price) -> tuple[Decimal, Decimal] | None:
    """실제 체결가를 기준으로 손절 가격과 익절 가격을 반환한다."""
    entry = _decimal(entry_price)
    distances = risk_ticks(plan)
    if distances is None or side not in ("LONG", "SHORT") or entry is None or entry <= 0:
        return None
    stop_ticks, target_ticks = distances
    direction = 1 if side == "LONG" else -1
    stop = entry - direction * stop_ticks * TICK_SIZE
    target = entry + direction * target_ticks * TICK_SIZE
    return stop, target


def exit_reason(plan: dict | None, side: str, entry_price, best_exit_price) -> str | None:
    """청산 방향의 유효한 최우선 호가가 경계에 닿으면 청산 사유를 반환한다."""
    levels = exit_levels(plan, side, entry_price)
    price = _decimal(best_exit_price)
    if levels is None or price is None or price <= 0:
        return None
    stop, target = levels
    if side == "SHORT":
        price, stop, target = -price, -stop, -target
    if price <= stop:
        return "STOP_LOSS"
    if price >= target:
        return "TAKE_PROFIT"
    return None
