"""과거 MGC 5분봉에서 사전 고정한 EWMA 후보 규칙을 비교한다."""
import argparse
import csv
from datetime import date, datetime, time, timedelta
import hashlib
import json
import math
import os
from pathlib import Path
import statistics
import sys
import tempfile

from collect import CollectionError, KST, normalize, target_dates

ROOT = Path(__file__).resolve().parents[2]
TICK = 0.1
STRATEGIES = ("PRICE_EMA20", "EMA5_EMA20", "EWMA_BAND05")
NAMES = {"PRICE_EMA20": "가격과 EMA20 교차", "EMA5_EMA20": "EMA5와 EMA20 교차",
         "EWMA_BAND05": "EWMA 변동폭 밴드 돌파"}
STEP = timedelta(minutes=5)
PROTOCOL = dict(ema_fast_span=5, ema_slow_span=20, range_span=20,
                ema_alpha="2/(기간+1)", ema_seed="첫 실제 봉 종가",
                range_definition="TR=max(고가-저가, abs(고가-직전종가), abs(저가-직전종가))",
                range_alpha="2/21", range_seed="첫 봉 고가-저가", range_is_wilder_atr=False,
                band_multiplier=0.5, warmup_observed_bars=100,
                indicator_history="원본의 토요일 봉 포함, 일별 초기화와 빈 봉 보충 없음",
                entry_execution="완성 봉 신호 후 인접한 다음 5분봉 시가",
                entry_times_kst_inclusive=["09:00~11:30", "21:00~23:20"],
                session_ends_kst=["12:00", "23:50"], holding_minutes=30,
                stop_range_multiplier=2.0, stop_rounding="0.1 가격 단위로 거리 올림, 최소 1틱",
                stop_execution="불리한 시가 갭은 시가, 봉내 고저가 접촉은 고정 손절가",
                center_invalidation="보유 방향*(종가-EMA20)<=0이면 다음 봉 시가 청산",
                open_exit_priority="예약된 중심선 청산, 시간·세션 청산, 갭 손절, 봉내 손절",
                same_bar_after_exit="해당 봉 종가에서 재진입 예약 억제", take_profit=False,
                max_contracts=1, additional_entry_filters=False,
                tick_size=TICK, tick_value_usd=1.0, cost_roundtrip_ticks=[2, 4, 6],
                cost_basis="실제 NH 수수료 미확인. 수수료·스프레드·슬리피지를 합친 왕복 감도 가정",
                selection_days=12, confirmation_days=8,
                selection_min_trade_days=9, selection_min_labels_15m=12,
                selection_ranking="15분 중심선 복귀율 낮은 순, 거래 발생일 많은 순, 고정 후보 순서",
                selection_excludes_profit=True,
                confirmation_caveat="매매 시간은 전체 20일 거래량으로 사전 선정되어 완전 독립 미사용 표본은 아님")


def write_csv(path, rows, fields):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def average(values):
    return statistics.mean(values) if values else None


def middle(values):
    return statistics.median(values) if values else None


def session_for(moment):
    minute = moment.hour * 60 + moment.minute
    if 9 * 60 <= minute <= 11 * 60 + 30:
        return "morning", moment.replace(hour=12, minute=0, second=0, microsecond=0)
    if 21 * 60 <= minute <= 23 * 60 + 20:
        return "night", moment.replace(hour=23, minute=50, second=0, microsecond=0)
    return None, None


def indicators(bars):
    fast, slow, ranges = [], [], []
    for i, row in enumerate(bars):
        close, high, low = row["close"], row["high"], row["low"]
        tr = high - low if not i else max(high - low, abs(high - bars[i - 1]["close"]),
                                         abs(low - bars[i - 1]["close"]))
        fast.append(close if not i else 2 / 6 * close + 4 / 6 * fast[-1])
        slow.append(close if not i else 2 / 21 * close + 19 / 21 * slow[-1])
        ranges.append(tr if not i else 2 / 21 * tr + 19 / 21 * ranges[-1])
    return fast, slow, ranges


def direction(strategy, i, bars, fast, slow, ranges):
    close, previous = bars[i]["close"], bars[i - 1]["close"]
    if strategy == "PRICE_EMA20":
        if previous <= slow[i - 1] and close > slow[i]:
            return 1
        if previous >= slow[i - 1] and close < slow[i]:
            return -1
    elif strategy == "EMA5_EMA20":
        if fast[i - 1] <= slow[i - 1] and fast[i] > slow[i]:
            return 1
        if fast[i - 1] >= slow[i - 1] and fast[i] < slow[i]:
            return -1
    else:
        if previous <= slow[i - 1] + 0.5 * ranges[i - 1] and close > slow[i] + 0.5 * ranges[i]:
            return 1
        if previous >= slow[i - 1] - 0.5 * ranges[i - 1] and close < slow[i] - 0.5 * ranges[i]:
            return -1
    return 0


def build_signals(strategy, bars, moments, by_time, fast, slow, ranges, days):
    events, at_index = [], {}
    for i in range(99, len(bars) - 1):
        side = direction(strategy, i, bars, fast, slow, ranges)
        if not side:
            continue
        entry_time = moments[i] + STEP
        session, session_end = session_for(entry_time)
        if entry_time.date().isoformat() not in days or not session or moments[i + 1] != entry_time:
            continue
        entry = bars[i + 1]["open"]
        event = dict(signal_id=f"{strategy}:{moments[i].isoformat()}", strategy=strategy,
                     date_kst=entry_time.date().isoformat(), session=session,
                     signal_bar_start_kst=moments[i].isoformat(), signal_ready_kst=entry_time.isoformat(),
                     reference_entry_kst=entry_time.isoformat(), side="LONG" if side == 1 else "SHORT",
                     reference_entry_price=entry, signal_close=bars[i]["close"],
                     ema5=fast[i], ema20=slow[i], ewma_true_range20=ranges[i],
                     upper_band=slow[i] + 0.5 * ranges[i], lower_band=slow[i] - 0.5 * ranges[i],
                     signal_distance_in_range=(bars[i]["close"] - slow[i]) / ranges[i] if ranges[i] else None,
                     traded=False, skip_reason="", forward_15m_ticks=None, forward_30m_ticks=None,
                     forward_15m_direction_correct=None, forward_30m_direction_correct=None,
                     center_return_within_15m=None)
        for horizon in (15, 30):
            index = by_time.get(entry_time + timedelta(minutes=horizon))
            if index is not None and entry_time + timedelta(minutes=horizon) <= session_end:
                signed_ticks = round(side * (bars[index]["open"] - entry) / TICK, 6)
                event[f"forward_{horizon}m_ticks"] = signed_ticks
                event[f"forward_{horizon}m_direction_correct"] = signed_ticks > 0
        label_indices = [by_time.get(entry_time + STEP * offset) for offset in range(3)]
        if all(index is not None for index in label_indices) and entry_time + timedelta(minutes=15) <= session_end:
            event["center_return_within_15m"] = any(
                side * (bars[index]["close"] - slow[index]) <= 0 for index in label_indices)
        events.append(event)
        at_index[i] = event
    return events, at_index


def simulate(strategy, bars, moments, events_at, slow, ranges):
    trades, position, pending_entry, pending_exit = [], None, None, None

    def finish(index, price, reason):
        nonlocal position, pending_exit
        side = position["direction"]
        gross = round(side * (price - position["entry_price"]) / TICK, 6)
        trade = {k: v for k, v in position.items() if k not in ("direction", "session_end", "deadline")}
        intrabar = reason == "STOP_TOUCH"
        held = (moments[index] - position["entered_at"]).total_seconds() / 60
        trade.update(exit_kst="" if intrabar else moments[index].isoformat(), exit_price=price,
                     exit_bar_start_kst=moments[index].isoformat(),
                     exit_bar_end_kst=(moments[index] + STEP if intrabar else moments[index]).isoformat(),
                     exit_time_basis="INTRABAR_UNKNOWN" if intrabar else "BAR_OPEN",
                     exit_reason=reason, holding_minutes_lower_bound=held,
                     holding_minutes_upper_bound=held + (5 if intrabar else 0),
                     gross_ticks=gross, gross_usd=gross,
                     net_ticks_cost2=gross - 2, net_ticks_cost4=gross - 4, net_ticks_cost6=gross - 6)
        trade.pop("entered_at")
        trades.append(trade)
        position, pending_exit = None, None

    for i, row in enumerate(bars):
        moment, exited_this_bar = moments[i], False
        if position is not None:
            if pending_exit is not None and moment >= pending_exit:
                finish(i, row["open"], "CENTER_INVALIDATION")
                exited_this_bar = True
            elif moment >= position["deadline"]:
                reason = "SESSION_END" if moment >= position["session_end"] else "MAX_HOLD_30M"
                finish(i, row["open"], reason)
                exited_this_bar = True
        if pending_entry is not None:
            event, expected_time, end = pending_entry
            if moment == expected_time and position is None and not exited_this_bar:
                side = 1 if event["side"] == "LONG" else -1
                distance_ticks = max(1, math.ceil(2 * event["ewma_true_range20"] / TICK - 1e-9))
                position = dict(strategy=strategy, signal_id=event["signal_id"], date_kst=event["date_kst"],
                                session=event["session"], side=event["side"], quantity=1,
                                signal_bar_start_kst=event["signal_bar_start_kst"],
                                entry_kst=moment.isoformat(), entry_price=row["open"], entered_at=moment,
                                signal_range=event["ewma_true_range20"], stop_distance_ticks=distance_ticks,
                                stop_price=round(row["open"] - side * distance_ticks * TICK, 10),
                                direction=side, session_end=end,
                                deadline=min(moment + timedelta(minutes=30), end))
                event["traded"], event["skip_reason"] = True, ""
            pending_entry = None
        if position is not None:
            side, stop = position["direction"], position["stop_price"]
            if side * (row["open"] - stop) <= 0:
                finish(i, row["open"], "STOP_GAP")
                exited_this_bar = True
            elif (side == 1 and row["low"] <= stop) or (side == -1 and row["high"] >= stop):
                finish(i, stop, "STOP_TOUCH")
                exited_this_bar = True
        if position is not None and position["direction"] * (row["close"] - slow[i]) <= 0:
            pending_exit = moment + STEP
        event = events_at.get(i)
        if event is not None:
            if position is not None:
                event["skip_reason"] = "POSITION_OPEN"
            elif exited_this_bar:
                event["skip_reason"] = "EXITED_THIS_BAR"
            else:
                _, end = session_for(moment + STEP)
                pending_entry = event, moment + STEP, end
    if position is not None or pending_entry is not None:
        raise ValueError("분석 종료 시점에 미청산 또는 미실행 진입이 남았습니다.")
    return trades


def metrics(strategy, period, days, events, trades):
    selected_events = [e for e in events if e["date_kst"] in days]
    selected_trades = [t for t in trades if t["date_kst"] in days]
    gross = [t["gross_ticks"] for t in selected_trades]
    labels15 = [e for e in selected_events if e["forward_15m_ticks"] is not None]
    labels30 = [e for e in selected_events if e["forward_30m_ticks"] is not None]
    returned = [e["center_return_within_15m"] for e in selected_events
                if e["center_return_within_15m"] is not None]
    distances = [t["stop_distance_ticks"] for t in selected_trades]
    result = dict(strategy=strategy, period=period, period_days=len(days), raw_signals=len(selected_events),
                  labels_15m=len(labels15), labels_30m=len(labels30), trades=len(selected_trades),
                  traded_days=len({t["date_kst"] for t in selected_trades}),
                  long_trades=sum(t["side"] == "LONG" for t in selected_trades),
                  short_trades=sum(t["side"] == "SHORT" for t in selected_trades),
                  mean_gross_ticks=average(gross), median_gross_ticks=middle(gross),
                  gross_total_ticks=sum(gross), win_rate=average([v > 0 for v in gross]),
                  center_return_15m_rate=average(returned),
                  forward_15m_correct_rate=average([e["forward_15m_direction_correct"] for e in labels15]),
                  forward_30m_correct_rate=average([e["forward_30m_direction_correct"] for e in labels30]),
                  forward_15m_mean_ticks=average([e["forward_15m_ticks"] for e in labels15]),
                  forward_30m_mean_ticks=average([e["forward_30m_ticks"] for e in labels30]),
                  mean_stop_distance_ticks=average(distances), median_stop_distance_ticks=middle(distances),
                  minimum_stop_distance_ticks=min(distances) if distances else None,
                  maximum_stop_distance_ticks=max(distances) if distances else None)
    for cost in (2, 4, 6):
        result[f"net_total_ticks_cost{cost}"] = sum(gross) - len(gross) * cost
    return result


def draw_example(path, bars, moments, fast, slow, ranges, selected, trades, confirmation_days):
    candidates = [t for t in trades if t["date_kst"] in confirmation_days and t["session"] == "night"]
    if not candidates:
        candidates = [t for t in trades if t["date_kst"] in confirmation_days] or trades
    if not candidates:
        raise ValueError("예시 그림을 만들 실제 거래가 없습니다.")
    sample = candidates[0]
    day, session = sample["date_kst"], sample["session"]
    start_hour, end_minute = (20, 24 * 60) if session == "night" else (8, 12 * 60 + 30)
    indices = [i for i, moment in enumerate(moments) if moment.date().isoformat() == day
               and start_hour * 60 <= moment.hour * 60 + moment.minute < end_minute]
    shown_trades = [t for t in trades if t["date_kst"] == day and t["session"] == session]
    old_config = os.environ.get("MPLCONFIGDIR")
    with tempfile.TemporaryDirectory(prefix="week05new_rules_mpl_") as directory:
        os.environ["MPLCONFIGDIR"] = directory
        try:
            import matplotlib
            matplotlib.use("Agg")
            import matplotlib.dates as mdates
            import matplotlib.pyplot as plt
            plt.rcParams.update({"font.family": "Malgun Gothic", "axes.unicode_minus": False})
            figure, axis = plt.subplots(figsize=(13, 6.5))
            times = [moments[i] + STEP for i in indices]
            axis.plot(times, [bars[i]["close"] for i in indices], color="#263e53", label="완성 봉 종가")
            axis.plot(times, [slow[i] for i in indices], color="#db8c35", label="EMA20")
            if selected == "EMA5_EMA20":
                axis.plot(times, [fast[i] for i in indices], color="#677f37", label="EMA5")
            elif selected == "EWMA_BAND05":
                axis.fill_between(times, [slow[i] - 0.5 * ranges[i] for i in indices],
                                  [slow[i] + 0.5 * ranges[i] for i in indices], color="#db8c35", alpha=0.16,
                                  label="EMA20 ± 0.5 × EWMA 변동폭")
            for number, trade in enumerate(shown_trades):
                entry = datetime.fromisoformat(trade["entry_kst"])
                exit_at = datetime.fromisoformat(trade["exit_kst"] or trade["exit_bar_start_kst"])
                axis.scatter(entry, trade["entry_price"], marker="^" if trade["side"] == "LONG" else "v",
                             s=80, color="#b83832" if trade["side"] == "LONG" else "#2878ac",
                             zorder=5, label="진입" if number == 0 else None)
                axis.scatter(exit_at, trade["exit_price"], marker="x", s=65, color="#111111", zorder=5,
                             label="청산" if number == 0 else None)
                axis.plot([entry, exit_at], [trade["entry_price"], trade["exit_price"]], color="#777777", alpha=0.55)
                axis.hlines(trade["stop_price"], entry, exit_at, color="#ab4c56", linewidth=0.8, linestyle="--",
                            label="고정 손절선" if number == 0 else None)
            axis.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M", tz=KST))
            axis.set(title=f"{day} · {NAMES[selected]} · 실제 체결이 아닌 과거 봉 기반 모의 계산",
                     xlabel="한국시간 · 선은 봉 종료, 진입은 다음 봉 시작 · 봉내 손절은 해당 봉 시작에 표시",
                     ylabel="금 가격(달러/온스)")
            axis.grid(alpha=0.2)
            axis.legend(loc="best")
            figure.tight_layout()
            figure.savefig(path, dpi=160)
            plt.close(figure)
        finally:
            if old_config is None:
                os.environ.pop("MPLCONFIGDIR", None)
            else:
                os.environ["MPLCONFIGDIR"] = old_config
    return dict(date_kst=day, session=session, displayed_trades=len(shown_trades),
                source_period="confirmation" if day in confirmation_days else "selection")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", type=date.fromisoformat, required=True)
    parser.add_argument("--trading-days", type=int, default=20)
    parser.add_argument("--symbol", default="MGCZ6")
    args = parser.parse_args()
    try:
        if args.trading_days != 20:
            raise ValueError("이번 사전 고정 비교는 20거래일을 대상으로 합니다.")
        days, _ = target_dates(args.date, args.trading_days)
        source = ROOT / "data" / "bars_5min" / f"{args.symbol}_{days[0]}_{days[-1]}_5min.csv"
        original = source.with_suffix(".json")
        document = json.loads(original.read_text(encoding="utf-8"))
        metadata = document["metadata"]
        csv_hash = hashlib.sha256(source.read_bytes()).hexdigest()
        if csv_hash != metadata["csv_sha256"] or not metadata.get("all_pages_received"):
            raise ValueError("입력 CSV 해시 또는 원본 페이지 수신 상태가 일치하지 않습니다.")
        target = sorted(metadata["target_dates_kst"])
        if target != [d.isoformat() for d in days] or metadata["interval"] != "5min":
            raise ValueError("입력 날짜 또는 봉 주기를 확인하세요.")
        start = datetime.combine(days[0], time(), KST)
        end = datetime.combine(days[-1] + timedelta(days=1), time(), KST)
        bars = normalize(document["aggregate_pages"], args.symbol, start, end, 5)
        moments = [datetime.fromisoformat(row["start_kst"]) for row in bars]
        by_time = {moment: i for i, moment in enumerate(moments)}
        fast, slow, ranges = indicators(bars)
        selection, confirmation = target[:12], target[12:]
        all_events, all_trades, comparison = [], [], []
        strategy_records = {}
        for strategy in STRATEGIES:
            events, at_index = build_signals(strategy, bars, moments, by_time, fast, slow, ranges, set(target))
            trades = simulate(strategy, bars, moments, at_index, slow, ranges)
            strategy_records[strategy] = events, trades
            all_events.extend(events)
            all_trades.extend(trades)
            for name, period_days in (("selection", selection), ("confirmation", confirmation), ("all", target)):
                comparison.append(metrics(strategy, name, set(period_days), events, trades))
        selection_metrics = [row for row in comparison if row["period"] == "selection"]
        qualified = [row for row in selection_metrics if row["traded_days"] >= 9 and row["labels_15m"] >= 12
                     and row["center_return_15m_rate"] is not None]
        if qualified:
            best = min(qualified, key=lambda row: (row["center_return_15m_rate"], -row["traded_days"],
                                                  STRATEGIES.index(row["strategy"])))
            chosen, fallback = best["strategy"], False
        else:
            chosen, fallback = STRATEGIES[0], True
        selected_events, selected_trades = strategy_records[chosen]
        summary = dict(source=dict(csv=str(source.relative_to(ROOT)), json=str(original.relative_to(ROOT)),
                                   csv_sha256=csv_hash, json_sha256=hashlib.sha256(original.read_bytes()).hexdigest(),
                                   study_code_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                                   raw_history_bars=len(bars), target_calendar_bars=metadata["bars"],
                                   target_dates_kst=target, selection_dates_kst=selection,
                                   confirmation_dates_kst=confirmation),
                       protocol=PROTOCOL, comparison=comparison,
                       selection=dict(chosen_strategy=chosen, chosen_name=NAMES[chosen], fallback=fallback,
                                      eligible_strategies=[row["strategy"] for row in qualified],
                                      chosen_using="선택 기간의 15분 중심선 복귀율. 손익·확인 기간은 선택에 사용하지 않음."),
                       ml_sample_counts=dict(selected_strategy=chosen, eligible_events=len(selected_events),
                                             executed_trades=len(selected_trades),
                                             labeled_events_15m=sum(e["forward_15m_ticks"] is not None for e in selected_events),
                                             selection_events=sum(e["date_kst"] in selection for e in selected_events),
                                             confirmation_events=sum(e["date_kst"] in confirmation for e in selected_events),
                                             caveat="시계열의 중복·상관이 있는 신호이므로 독립 표본 수로 해석하지 않음"),
                       notes=["미래 15·30분 값은 사후 진단용이며 거래 판단 입력으로 사용하지 않음",
                              "중심선 복귀는 진입 후 첫 3개 완성 봉에서 종가가 EMA20 반대편으로 온 비율",
                              "원시 신호는 진입 허용 시각에 다음 봉이 존재하는 신규 교차 사건. 보유 중 억제된 신호도 포함",
                              "미래 방향 일치는 고정 시점의 방향 수익이 양수인 경우. 실제 청산 결과와는 별도",
                              "STOP_TOUCH의 정확한 청산시각은 알 수 없어 exit_kst를 비우고 5분 판정 구간과 보유시간 상·하한을 기록",
                              "밴드 돌파는 중심선에서 떨어져 진입하므로 복귀율이 구조적으로 낮을 수 있음. 예측력 우위로 해석하지 않음",
                              "봉내 고저가 손절 모형은 주문 지연·시장 충격을 재현하지 않음. 단일 손절만 사용하며 익절 없음"])
        output = ROOT / "results" / "rules"
        output.mkdir(parents=True, exist_ok=True)
        example = draw_example(output / "rule_example.png", bars, moments, fast, slow, ranges,
                               chosen, selected_trades, set(confirmation))
        summary["example"] = example
        write_csv(output / "comparison.csv", comparison, tuple(comparison[0]))
        write_csv(output / "trades.csv", all_trades, tuple(all_trades[0]))
        write_csv(output / "signals.csv", all_events, tuple(all_events[0]))
        (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
        print(json.dumps(dict(source=summary["source"], selection=summary["selection"],
                              comparison=comparison, ml_sample_counts=summary["ml_sample_counts"]),
                         ensure_ascii=False, indent=2))
        return 0
    except (CollectionError, OSError, ValueError, KeyError, TypeError) as exc:
        message = str(exc) if isinstance(exc, (CollectionError, ValueError)) else type(exc).__name__
        print(f"규칙 분석 중단: {message}", file=sys.stderr)
        return 1
