"""저장된 가격의 장중 수렴 탐색. 인증·주문·체결 시뮬레이션을 수행하지 않는다."""
from __future__ import annotations

from collections import Counter, deque
from datetime import date, datetime, time, timedelta
import math
from statistics import mean, median, stdev

from .models import EngineConfig, PairSnapshot, parse_time
from .statistics import spread_value


def fit_daily_before(report: dict, config: EngineConfig, evaluation_day: date) -> dict:
    """평가일 이전 공통 종가만 사용한다. 운용 표본 부족도 탐색 결과에 표시한다."""
    symbols = (config.naver.symbol, config.index.symbol)
    data = report.get("raw_daily_rows", {})
    if not isinstance(data, dict) or any(symbol not in data for symbol in symbols):
        raise ValueError("두 종목의 저장 일봉이 필요합니다.")
    legs = []
    for symbol in symbols:
        rows = {}
        for raw in data[symbol]:
            day = date.fromisoformat(raw["date"])
            # 평가일과 미래 가격은 값 검증·표본 선택에도 사용하지 않는다.
            if day >= evaluation_day:
                continue
            if raw.get("symbol") != symbol or day.weekday() >= 5:
                raise ValueError("일봉의 종목 또는 날짜가 올바르지 않습니다.")
            close, volume = float(raw["close"]), float(raw["volume"])
            if (not math.isfinite(close) or close <= 0 or not math.isfinite(volume)
                    or volume < 0 or volume != int(volume)):
                raise ValueError("일봉의 가격 또는 거래량이 올바르지 않습니다.")
            if day in rows and rows[day] != (close, volume):
                raise ValueError("충돌하는 중복 일봉입니다.")
            rows[day] = (close, volume)
        legs.append(rows)
    days = sorted(legs[0].keys() | legs[1].keys())
    pairs, skipped = [], 0
    for before, after in zip(days, days[1:]):
        if any(day not in leg or leg[day][1] <= 0 for leg in legs for day in (before, after)):
            skipped += 1
            continue
        y = legs[0][after][0] / legs[0][before][0] - 1
        x = legs[1][after][0] / legs[1][before][0] - 1
        pairs.append((x, y, before, after))
    chosen = pairs[-config.beta_window:]
    result = {"ready": False, "samples": len(chosen), "required_samples": config.beta_window,
              "operational_sample_requirement_met": len(chosen) >= config.beta_window,
              "evaluation_day": evaluation_day.isoformat(), "calendar_continuity_verified": False,
              "excluded_nonpositive_or_unpaired_intervals": skipped,
              "first_price_date": chosen[0][2].isoformat() if chosen else None,
              "last_price_date": chosen[-1][3].isoformat() if chosen else None}
    if len(chosen) < 3:
        return {**result, "reason": "insufficient_exploratory_samples"}
    xs, ys = [v[0] for v in chosen], [v[1] for v in chosen]
    mx, my = mean(xs), mean(ys)
    xx, yy = sum((x - mx) ** 2 for x in xs), sum((y - my) ** 2 for y in ys)
    if min(xx, yy) <= 1e-16:
        return {**result, "reason": "zero_return_variance"}
    xy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    beta = xy / xx
    return {**result, "ready": True, "beta": beta, "intercept": my - beta * mx,
            "r_squared": min(1.0, max(0.0, xy * xy / (xx * yy)))}


def _finish(event, outcome, stamp, spread):
    result = dict(event)
    result.update(outcome=outcome, last_observed_time=stamp.isoformat(), last_spread=spread,
                  hold_seconds=(stamp - parse_time(event["entry_time"])).total_seconds(),
                  spread_change_bps=event["sign"] * (event["entry_spread"] - spread) * 10000,
                  censored=outcome.startswith("censored_"))
    return result


def _summary(events, observations, gaps):
    counts = dict(Counter(event["outcome"] for event in events))
    completed = sum(not event["censored"] for event in events)
    targets = [event for event in events if event["outcome"] == "target"]
    return {"total_excursions": len(events), "completed_excursions": completed,
            "censored_excursions": len(events) - completed, "outcome_counts": counts,
            "target_rate_among_completed": len(targets) / completed if completed else None,
            "target_fraction_of_all_started": len(targets) / len(events) if events else None,
            "median_target_seconds": median(event["hold_seconds"] for event in targets) if targets else None,
            "median_max_adverse_bps": median(event["max_adverse_bps"] for event in events) if events else None,
            "max_adverse_bps": max((event["max_adverse_bps"] for event in events), default=None),
            "evaluated_bars": sum(row["z_score"] is not None for row in observations),
            "gap_resets": gaps}


def analyze_session(rows: list[PairSnapshot], daily_report: dict, config: EngineConfig, *, quality: dict) -> dict:
    """당일 고정 베타와 신호 시점에 고정한 기준으로 가격의 복귀를 관찰한다."""
    if not rows:
        raise ValueError("평가할 분봉이 필요합니다.")
    previous = None
    day = rows[0].naver.bar_end.date()
    for row in rows:
        stamp = row.naver.bar_end
        if ((row.naver.symbol, row.index.symbol) != (config.naver.symbol, config.index.symbol)
                or row.index.bar_end != stamp or stamp.date() != day
                or stamp.second or stamp.microsecond or day.weekday() >= 5
                or not time(9, 1) <= stamp.time() <= time(15, 45)
                or min(row.naver.volume, row.index.volume) <= 0
                or row.source != "NH_DOMESTIC_DEMO_REST" or row.data_kind != "recorded_market"
                or previous is not None and stamp <= previous):
            raise ValueError("같은 날의 정렬된 양수 거래량 분봉 두 레그가 필요합니다.")
        previous = stamp
    calibration = fit_daily_before(daily_report, config, day)
    reasons = []
    if not calibration["operational_sample_requirement_met"]:
        reasons.append("insufficient_daily_beta_samples")
    if not calibration.get("ready"):
        reasons.append(calibration["reason"])
    elif calibration["beta"] <= 0:
        reasons.append("nonpositive_beta")
    elif calibration["r_squared"] < config.min_r_squared:
        reasons.append("weak_market_relationship")
    reasons.extend(["daily_calendar_not_fully_verified", "intraday_quotes_and_fills_not_evaluated"])
    if not quality.get("minute_semantics_verified", False):
        reasons.append("minute_semantics_unverified")
    if any(instrument.multiplier is None or (instrument.tick_size is None and instrument.tick_rule is None)
           or (instrument.fee_per_contract is None and instrument.fee_rate is None)
           for instrument in (config.naver, config.index)):
        reasons.append("contract_metadata_or_costs_unverified")
    if any(instrument.expiry_date is None or instrument.expiry_date <= day.isoformat()
           for instrument in (config.naver, config.index)):
        reasons.append("expiry_not_verified_or_expiry_day")
    report = {"date": day.isoformat(), "bars": len(rows),
              "first_bar_end": rows[0].naver.bar_end.isoformat(), "last_bar_end": rows[-1].naver.bar_end.isoformat(),
              "calibration": calibration, "quality": dict(quality),
              "operational_eligibility": {"allowed": False, "reasons": reasons},
              "reference": {"time": rows[0].naver.bar_end.isoformat(),
                            "naver": rows[0].naver.close, "index": rows[0].index.close},
              "observations": [], "excursions": [], "orders_sent": 0, "fills_generated": 0}
    if not calibration.get("ready") or calibration["beta"] <= 0:
        report["summary"] = _summary([], [], 0)
        report["analysis_status"] = "not_evaluated"
        return report
    report["analysis_status"] = "exploratory"
    beta = calibration["beta"]
    history = deque(maxlen=config.baseline_window)
    events, observations = report["excursions"], report["observations"]
    active, previous, previous_spread, cooldown = None, None, None, None
    armed, gaps = True, 0
    entry_start, entry_cutoff = time.fromisoformat(config.entry_start), time.fromisoformat(config.entry_cutoff)
    flatten = datetime.combine(day, time.fromisoformat(config.flatten_time), rows[0].naver.bar_end.tzinfo)
    for row in rows:
        stamp = row.naver.bar_end
        if previous is not None and (stamp - previous).total_seconds() != config.bar_seconds:
            if active is not None:
                events.append(_finish(active, "censored_gap", previous, previous_spread))
                active = None
            history.clear()
            armed, gaps = True, gaps + 1
        spread = spread_value(row.naver.close, row.index.close, beta,
                              report["reference"]["naver"], report["reference"]["index"])
        baseline_mean, baseline_std, z = None, None, None
        if len(history) == config.baseline_window:
            values = [value for _, value in history]
            baseline_mean, baseline_std = mean(values), stdev(values)
            if baseline_std > 1e-12:
                z = (spread - baseline_mean) / baseline_std
        observation = {"timestamp": stamp.isoformat(), "spread": spread, "z_score": z,
                       "baseline_mean": baseline_mean, "baseline_std": baseline_std,
                       "baseline_last_bar_end": history[-1][0].isoformat() if len(history) == config.baseline_window else None,
                       "active_frozen_z": None, "event": None}
        closed = False
        if active is not None:
            frozen_z = (spread - active["entry_mean"]) / active["entry_std"]
            observation["active_frozen_z"] = frozen_z
            favorable = active["sign"] * (active["entry_spread"] - spread) * 10000
            active["max_favorable_bps"] = max(active["max_favorable_bps"], favorable)
            active["max_adverse_bps"] = max(active["max_adverse_bps"], -favorable)
            direction_z = active["sign"] * frozen_z
            outcome = None
            if direction_z >= config.stop_z:
                outcome = "stop"
            elif direction_z <= config.exit_z:
                outcome = "target"
            elif stamp >= flatten:
                outcome = "session_end"
            elif (stamp - parse_time(active["entry_time"])).total_seconds() >= config.max_holding_seconds:
                outcome = "timeout"
            if outcome is not None:
                events.append(_finish(active, outcome, stamp, spread))
                active, closed = None, True
                cooldown = stamp + timedelta(seconds=config.cooldown_seconds)
                observation["event"] = outcome
        if active is None and not closed and z is not None:
            if abs(z) <= config.rearm_z:
                armed = True
            if (armed and entry_start <= stamp.time() < entry_cutoff
                    and (cooldown is None or stamp >= cooldown)
                    and config.entry_z <= abs(z) < config.stop_z):
                sign = 1 if z > 0 else -1
                active = {"entry_time": stamp.isoformat(), "entry_spread": spread,
                          "entry_mean": baseline_mean, "entry_std": baseline_std, "entry_z": z,
                          "baseline_last_bar_end": history[-1][0].isoformat(),
                          "target_spread": baseline_mean + sign * config.exit_z * baseline_std,
                          "stop_spread": baseline_mean + sign * config.stop_z * baseline_std,
                          "sign": sign, "direction": "SHORT_SPREAD" if sign > 0 else "LONG_SPREAD",
                          "max_favorable_bps": 0.0, "max_adverse_bps": 0.0}
                armed = False
                observation["event"] = "start"
        observations.append(observation)
        history.append((stamp, spread))
        previous, previous_spread = stamp, spread
    if active is not None:
        events.append(_finish(active, "censored_end", previous, previous_spread))
    report["summary"] = _summary(events, observations, gaps)
    return report
