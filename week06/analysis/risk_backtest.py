"""5분봉으로 동일한 진입 신호와 세 가지 청산 정책을 재생한다."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal, ROUND_CEILING

from ..trading.risk import TICK_VALUE_USD
from .calibrate_risk import Bar, HOLD, KST, STEP
from .backtest_calibration import ROUND_TRIP_COST_USD, atr_exit_pnl_ticks


WINDOWS = {
    "09:00–12:00": ("morning", time(9), time(12)),
    "21:00–24:00": ("evening", time(21), time(23, 50)),
}
EXIT_REASONS = ("STOP_LOSS", "TAKE_PROFIT", "TIME_EXIT")
BLOCK_REASONS = ("BUSY", "TRADE_LIMIT", "DAILY_LIMIT", "DATA_UNAVAILABLE")


@dataclass(frozen=True)
class Candidate:
    ticker: str
    start: datetime
    side: str
    session: str
    true_range_sum_ticks: int
    candles: list[Bar]
    time_exit_price: int


def profiles_from_calibration(calibration_section: dict) -> dict[str, tuple[Decimal, Decimal]]:
    """기존 산정 파일과 새 정책 산정 파일의 세션 이름을 대응시킨다."""
    rows = calibration_section.get("sessions", calibration_section)
    profiles = {}
    for label, (name, _, _) in WINDOWS.items():
        row = rows[label] if label in rows else rows[name]
        profiles[label] = (Decimal(str(row["stop_atr_multiplier"])), Decimal(str(row["target_atr_multiplier"])))
    return profiles


def _session(start: datetime) -> str | None:
    if start.weekday() >= 5:
        return None
    for label, (_, begin, end) in WINDOWS.items():
        if datetime.combine(start.date(), begin, KST) <= start and start + HOLD <= datetime.combine(start.date(), end, KST):
            return label
    return None


def _candidate(bars: dict, ticker: str, start: datetime, side: str, label: str) -> Candidate | None:
    # 완성 12개 봉의 TR을 구하기 위한 종가 1개와 30분 시점 시가까지 확인한다.
    history = [bars.get((ticker, start + i * STEP)) for i in range(-13, 7)]
    if any(bar is None for bar in history):
        return None
    prior = history[:13]
    total = sum(max(bar.high - bar.low, abs(bar.high - previous.close), abs(bar.low - previous.close))
                for previous, bar in zip(prior, prior[1:]))
    if total <= 0:
        return None
    return Candidate(ticker, start, side, label, total, history[13:-1], history[-1].open)


def _ticks(true_range_sum: int, multiplier: Decimal) -> int:
    distance = true_range_sum * multiplier / 12
    return int(distance.to_integral_value(rounding=ROUND_CEILING))


def _trade(candidate: Candidate, stop: int, target: int, *, use_atr: bool) -> dict:
    start = candidate.start
    entry = candidate.candles[0].open
    direction = 1 if candidate.side == "LONG" else -1
    exit_at = start + HOLD
    pnl_ticks = direction * (candidate.time_exit_price - entry)
    reason = "TIME_EXIT"
    ambiguous = stop_gap = target_gap = False
    trigger_bar = None

    hit = atr_exit_pnl_ticks(candidate.candles, direction, stop, target) if use_atr else None
    if hit is not None:
        pnl_ticks, index, reason, ambiguous = hit
        trigger_at = start + index * STEP
        trigger_bar = trigger_at.isoformat()
        opening_pnl = direction * (candidate.candles[index].open - entry)
        stop_gap = reason == "STOP_LOSS" and opening_pnl < -stop
        target_gap = reason == "TAKE_PROFIT" and opening_pnl > target
        at_open = opening_pnl <= -stop or opening_pnl >= target
        # 봉 중간에 발생한 체결은 순서가 불명확하므로 해당 봉 마감에 확인된 것으로 본다.
        exit_at = trigger_at if at_open else trigger_at + STEP

    gross = pnl_ticks * TICK_VALUE_USD
    return {
        "ticker": candidate.ticker, "entry_at": start.isoformat(), "exit_at": exit_at.isoformat(),
        "session": candidate.session, "side": candidate.side, "atr_ticks": candidate.true_range_sum_ticks / 12,
        "stop_ticks": stop if use_atr else None, "target_ticks": target if use_atr else None,
        "entry_price": entry / 10, "exit_price": (entry + direction * pnl_ticks) / 10,
        "planned_loss_usd": stop * TICK_VALUE_USD + ROUND_TRIP_COST_USD if use_atr else None,
        "reason": reason, "trigger_bar_start": trigger_bar, "gross_pnl_usd": gross,
        "net_pnl_usd": gross - ROUND_TRIP_COST_USD,
        "stop_gap": stop_gap, "target_gap": target_gap, "ambiguous_bar": ambiguous,
    }


def _metrics(trades: list[dict], dates: set[date], daily_limit: int | None) -> tuple[dict, dict]:
    daily = {day.isoformat(): {"net_pnl_usd": 0, "trade_count": 0, "max_intraday_loss_usd": 0}
             for day in sorted(dates)}
    cum_net = peak = drawdown = 0
    reasons = Counter()
    for trade in trades:
        net = trade["net_pnl_usd"]
        cum_net += net
        peak = max(peak, cum_net)
        drawdown = max(drawdown, peak - cum_net)
        day = daily[trade["entry_at"][:10]]
        day["net_pnl_usd"] += net
        day["trade_count"] += 1
        day["max_intraday_loss_usd"] = max(day["max_intraday_loss_usd"], -day["net_pnl_usd"])
        reasons[trade["reason"]] += 1
    worst_day = min(daily, key=lambda day: daily[day]["net_pnl_usd"], default=None)
    n = len(trades)
    metrics = {
        "trade_count": n, "trading_days": len(daily),
        "active_days": sum(item["trade_count"] > 0 for item in daily.values()),
        "gross_pnl_usd": sum(trade["gross_pnl_usd"] for trade in trades),
        "net_pnl_usd": cum_net, "total_cost_usd": n * ROUND_TRIP_COST_USD,
        "max_drawdown_usd": drawdown,
        "worst_day_usd": daily[worst_day]["net_pnl_usd"] if worst_day else None,
        "worst_day": worst_day,
        "best_day_usd": max((item["net_pnl_usd"] for item in daily.values()), default=None),
        "worst_intraday_loss_usd": max((item["max_intraday_loss_usd"] for item in daily.values()), default=None),
        "days_below_daily_limit": sum(item["max_intraday_loss_usd"] > daily_limit for item in daily.values())
        if daily_limit is not None else None,
        "win_rate_pct": round(sum(item["net_pnl_usd"] > 0 for item in trades) * 100 / n, 2) if n else None,
        "exit_reasons": {reason: reasons[reason] for reason in EXIT_REASONS},
        "stop_gap_count": sum(trade["stop_gap"] for trade in trades),
        "target_gap_count": sum(trade["target_gap"] for trade in trades),
        "ambiguous_bar_count": sum(trade["ambiguous_bar"] for trade in trades),
    }
    return metrics, daily


def replay(bars: dict, signals, profiles: dict, *, variant: str,
           trade_limits: dict | None = None, daily_limit: int | None = None,
           after: date | None = None, through: date | None = None) -> dict:
    """날짜 범위에 공통 시세와 신호를 적용하고 청산 정책별 손익을 계산한다."""
    if variant not in {"baseline", "atr", "limited"}:
        raise ValueError(f"알 수 없는 백테스트 정책: {variant}")
    limits = {}
    if variant == "limited":
        if trade_limits is None or daily_limit is None or daily_limit <= 0:
            raise ValueError("한도 적용 정책에는 거래당 한도와 양수의 일일 한도가 필요합니다.")
        for label, (name, _, _) in WINDOWS.items():
            limits[label] = trade_limits[label] if label in trade_limits else trade_limits[name]
    blockers = dict.fromkeys(BLOCK_REASONS, 0)
    session_blockers = {label: dict.fromkeys(BLOCK_REASONS, 0) for label in WINDOWS}
    session_dates = {label: set() for label in WINDOWS}
    daily_net = defaultdict(int)
    trades = []
    last_exit = None
    last_signal = None
    for ticker, start, side in sorted(signals, key=lambda signal: signal[1]):
        start = start.astimezone(KST)
        day = start.date()
        label = _session(start)
        if label is None or (after is not None and day <= after) or (through is not None and day > through):
            continue
        if start == last_signal or side not in {"LONG", "SHORT"}:
            raise ValueError(f"중복 시각 또는 잘못된 진입 신호: {start}")
        last_signal = start
        candidate = _candidate(bars, ticker, start, side, label)
        blocked = None
        if candidate is None:
            blocked = "DATA_UNAVAILABLE"
        else:
            session_dates[label].add(day)
            if last_exit is not None and start <= last_exit:
                blocked = "BUSY"
            else:
                stop_multiplier, target_multiplier = (Decimal(str(value)) for value in profiles[label])
                stop = _ticks(candidate.true_range_sum_ticks, stop_multiplier)
                target = _ticks(candidate.true_range_sum_ticks, target_multiplier)
                planned = stop * TICK_VALUE_USD + ROUND_TRIP_COST_USD
                if variant == "limited" and planned > limits[label]:
                    blocked = "TRADE_LIMIT"
                elif variant == "limited" and (daily_net[day] <= -daily_limit or daily_net[day] - planned < -daily_limit):
                    blocked = "DAILY_LIMIT"
                else:
                    trade = _trade(candidate, stop, target, use_atr=variant != "baseline")
                    trades.append(trade)
                    last_exit = datetime.fromisoformat(trade["exit_at"])
                    daily_net[day] += trade["net_pnl_usd"]
        if blocked is not None:
            blockers[blocked] += 1
            session_blockers[label][blocked] += 1
    dates = set.union(*session_dates.values())
    common_dates = set.intersection(*session_dates.values())
    common_dates_str = {day.isoformat() for day in common_dates}
    metrics, day_rows = _metrics(trades, dates, daily_limit)
    common_metrics, _ = _metrics([trade for trade in trades if trade["entry_at"][:10] in common_dates_str],
                                 common_dates, daily_limit)
    session_metrics = {}
    for label in WINDOWS:
        subset = [trade for trade in trades if trade["session"] == label]
        session_metrics[label], _ = _metrics(subset, session_dates[label], None)
        session_metrics[label]["blocked"] = session_blockers[label]
    return {"variant": variant, "metrics": metrics, "common_date_metrics": common_metrics,
            "sessions": session_metrics, "date_metrics": day_rows, "blocked": blockers, "trades": trades}
