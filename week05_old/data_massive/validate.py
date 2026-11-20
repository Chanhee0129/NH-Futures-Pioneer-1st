"""Massive에서 수집한 6B·M6B의 CPI 반응과 규칙 후보를 오프라인 검증합니다."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timedelta, timezone
import hashlib
import math
import os
from pathlib import Path
import statistics
import sys
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent
if str(ROOT.parents[1]) not in sys.path:
    sys.path.insert(0, str(ROOT.parents[1]))

from week05_old.backtest.costs import Costs
from week05_old.backtest.engine import bootstrap, simulate
from week05_old.data_massive.collect import atomic_json, write_csv
from week05_old.features import reaction
from week05_old.models import Instrument
from week05_old.strategies import Parameters, candidates

UTC = timezone.utc
HOLDING_MINUTES = (5, 15, 30)
DIRECTIONS = ("momentum", "reversal")
ENTRY_DELAY_MINUTES = 4
LABELS = {"momentum": "초기 방향 추종", "reversal": "초기 방향 반전"}


def read_csv(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def load_product(folder, product):
    events = read_csv(folder / "events.csv")
    coverage = {row["event_id"]: row for row in read_csv(folder / "coverage.csv")}
    ids = set()
    for event in events:
        event["time"] = datetime.fromisoformat(event["release_datetime_utc"])
        if event["time"].utcoffset() is None or event["event_id"] in ids:
            raise ValueError("발표 시각 또는 중복 event_id를 확인하세요.")
        if event["event_type"] != "CPI":
            raise ValueError("이번 검증의 대상은 CPI입니다.")
        ids.add(event["event_id"])
    events.sort(key=lambda event: event["time"])
    bars = {event_id: {} for event_id in ids}
    for row in read_csv(folder / "bars_1min.csv"):
        event_id = row["event_id"]
        if event_id not in bars or row["product"] != product:
            raise ValueError("분봉의 이벤트 또는 상품이 입력 목록과 다릅니다.")
        if row["ticker"] != coverage[event_id]["ticker"]:
            raise ValueError("분봉과 월물 선택 기록이 다릅니다.")
        start, end, received = (datetime.fromisoformat(row[name])
                                for name in ("start_utc", "end_utc", "received_at"))
        if (any(value.utcoffset() is None for value in (start, end, received))
                or start.second or start.microsecond or end != start + timedelta(minutes=1)
                or received < end or start in bars[event_id]):
            raise ValueError("분봉 시각 또는 중복 분봉을 확인하세요.")
        values = {name: float(row[name]) for name in ("open", "high", "low", "close", "volume")}
        if (not all(math.isfinite(value) for value in values.values()) or values["volume"] < 0
                or not 0 < values["low"] <= min(values["open"], values["close"])
                <= max(values["open"], values["close"]) <= values["high"]):
            raise ValueError("OHLCV 값이 유효하지 않습니다.")
        bars[event_id][start] = {**row, **values, "start": start, "end": end, "received": received}
    for event in events:
        start, end = event["time"] - timedelta(minutes=30), event["time"] + timedelta(minutes=65)
        if any(not start <= moment < end for moment in bars[event["event_id"]]):
            raise ValueError("수집 구간 밖의 분봉이 있습니다.")
    return events, bars, coverage


def instrument_for(product, ticker):
    multiplier = 62500 if product == "6B" else 6250
    return Instrument(ticker, product, .0001, .0001 * multiplier, multiplier)


def cost_scenarios(commission):
    return {"gross": Costs(0, 0, 0), "fee_only": Costs(commission, 0, 0),
            "base": Costs(commission, 2, 1), "stress": Costs(commission, 4, 2)}


def cost_metadata(cost, instrument):
    return {"commission_per_side_usd": cost.commission_per_side,
            "round_trip_spread_ticks": cost.spread_ticks,
            "slippage_ticks_per_side": cost.slippage_ticks_per_side,
            "round_trip_cost_usd": cost.round_trip(instrument),
            "basis": "RESEARCH_ASSUMPTION"}


def baseline_trade(event, rows, product, direction, holding):
    """3분 종가 신호를 완성한 뒤 T+4 시가에 1계약 진입합니다."""
    t = event["time"]
    required = {"pre": t - timedelta(minutes=1), "signal": t + timedelta(minutes=2),
                "entry": t + timedelta(minutes=ENTRY_DELAY_MINUTES),
                "exit": t + timedelta(minutes=ENTRY_DELAY_MINUTES + holding)}
    absent = [name for name, moment in required.items() if moment not in rows]
    if absent:
        return None, "MISSING_" + "_".join(absent).upper()
    pre, signal = rows[required["pre"]]["close"], rows[required["signal"]]["close"]
    impulse_ticks = round((signal - pre) / .0001, 8)
    if impulse_ticks == 0:
        return None, "ZERO_INITIAL_MOVE"
    sign = 1 if impulse_ticks > 0 else -1
    if direction == "reversal":
        sign *= -1
    entry, exit_bar = rows[required["entry"]], rows[required["exit"]]
    gross_ticks = round(sign * (exit_bar["open"] - entry["open"]) / .0001, 8)
    instrument = instrument_for(product, entry["ticker"])
    return {"event_id": event["event_id"], "event_time_kst": event["release_datetime_kst"],
            "product": product, "ticker": entry["ticker"], "direction": direction,
            "holding_minutes": holding, "side": "LONG" if sign > 0 else "SHORT",
            "initial_move_ticks": impulse_ticks,
            "signal_time_utc": (t + timedelta(minutes=3)).isoformat(),
            "entry_time_utc": required["entry"].isoformat(), "exit_time_utc": required["exit"].isoformat(),
            "entry_price": entry["open"], "exit_price": exit_bar["open"],
            "gross_ticks": gross_ticks, "gross_usd": gross_ticks * instrument.tick_value,
            "fill_assumption": "ONE_MINUTE_DELAY_THEN_EXACT_BAR_OPEN"}, "OK"


def metrics(trades, instrument, costs):
    result = {"trades": len(trades), "gross_ticks": sum(row["gross_ticks"] for row in trades),
              "mean_gross_ticks": statistics.mean(row["gross_ticks"] for row in trades) if trades else None,
              "scenarios": {}}
    for label, cost in costs.items():
        fee = cost.round_trip(instrument)
        pnls = [row["gross_usd"] - fee for row in trades]
        equity = peak = drawdown = 0.0
        for pnl in pnls:
            equity += pnl
            peak = max(peak, equity)
            drawdown = max(drawdown, peak - equity)
        result["scenarios"][label] = {
            "round_trip_cost_usd": fee, "total_net_usd": sum(pnls),
            "mean_net_usd": statistics.mean(pnls) if pnls else None,
            "median_net_usd": statistics.median(pnls) if pnls else None,
            "win_rate": sum(pnl > 0 for pnl in pnls) / len(pnls) if pnls else None,
            "max_drawdown_usd": drawdown}
    return result


def select_policy(results, train_ids, instrument, costs):
    """후보 모두에 가격이 존재하는 학습 사건만으로 비교합니다."""
    common = set(train_ids)
    for trades in results.values():
        common &= {row["event_id"] for row in trades if row["event_id"] in train_ids}
    ranking = []
    for (direction, holding), trades in results.items():
        subset = [row for row in trades if row["event_id"] in common]
        score = metrics(subset, instrument, costs)["scenarios"]["base"]["mean_net_usd"]
        ranking.append({"direction": direction, "holding_minutes": holding, "mean_net_usd": score})
    if not common:
        return None, common, ranking
    # 같은 점수이면 선언된 후보 순서를 유지합니다.
    winner = max(ranking, key=lambda row: row["mean_net_usd"])
    return {"direction": winner["direction"], "holding_minutes": winner["holding_minutes"]}, common, ranking


def event_features(events, bars, product, train_ids):
    result = []
    for event in events:
        t, rows = event["time"], bars[event["event_id"]]
        pre = rows.get(t - timedelta(minutes=1))
        signal = rows.get(t + timedelta(minutes=2))
        row = {"event_id": event["event_id"], "product": product,
               "event_time_kst": event["release_datetime_kst"],
               "split": "train" if event["event_id"] in train_ids else "test",
               "pre_bars_available": sum(t - timedelta(minutes=30) <= moment < t for moment in rows),
               "initial_3_bars_available": sum(t <= moment < t + timedelta(minutes=3) for moment in rows),
               "initial_move_ticks": round((signal["close"] - pre["close"]) / .0001, 8) if pre and signal else None}
        for horizon in (5, 15, 30):
            endpoint = rows.get(t + timedelta(minutes=horizon - 1))
            row[f"total_move_at_{horizon}m_ticks"] = round((endpoint["close"] - pre["close"]) / .0001, 8) if pre and endpoint else None
        result.append(row)
    return result


def legacy_replay(events, bars, product, costs, train_ids):
    """기존 신호·체결 함수를 마감시각 기준 연구용 뷰로 재사용합니다."""
    reports, trades = [], []
    params = Parameters()
    for event in events:
        rows = bars[event["event_id"]]
        ticker = next(iter(rows.values()))["ticker"] if rows else ""
        result = {"event_id": event["event_id"], "product": product,
                  "split": "train" if event["event_id"] in train_ids else "test",
                  "status": "NO_SIGNAL", "reason": "NO_CANDIDATE", "gross_ticks": None}
        # 원본 downloaded/received 시각은 보존합니다. available_at은 연구 재생의 마감시각 가정입니다.
        replay_bars = [SimpleNamespace(symbol=ticker, start=row["start"], end=row["end"],
                                      open=row["open"], high=row["high"], low=row["low"], close=row["close"],
                                      volume=row["volume"], received_at=row["received"],
                                      available_at=row["end"], label_verified=True)
                       for row in rows.values()]
        event_view = SimpleNamespace(event_time=event["time"], schedule_available_at=event["time"])
        if not all(event["time"] + timedelta(minutes=i) in rows for i in range(-30, 3)):
            result.update(status="DATA_UNAVAILABLE", reason="EXISTING_RULE_REQUIRES_CONTIGUOUS_PRE30_AND_INITIAL3")
            reports.append(result)
            continue
        instrument = instrument_for(product, ticker)
        for minute in range(3, 31):
            decision = event["time"] + timedelta(minutes=minute, milliseconds=1)
            try:
                features = reaction(replay_bars, event_view, ticker, decision)
                options, reason = candidates(features, event_view, instrument, params)
                result["reason"] = reason
                if not options:
                    continue
                trade = simulate(options[0], replay_bars, instrument, costs["base"])
                trade.update(event_id=event["event_id"], product=product,
                             split=result["split"], ticker=ticker,
                             gross_ticks=round(trade["gross_usd"] / instrument.tick_value, 8))
                trades.append(trade)
                result.update(status="TRADE", reason=trade["exit_reason"], gross_ticks=trade["gross_ticks"])
                break
            except ValueError as exc:
                result.update(status="DATA_UNAVAILABLE", reason=str(exc))
                break
        reports.append(result)
    return {"parameters": params.__dict__, "events": reports, "trades": trades,
            "scope": "EXISTING_SIGNAL_AND_SIMULATE_FUNCTIONS_WITH_BAR_CLOSE_RESEARCH_AVAILABILITY"}


def validate_product(events, bars, product, train_ids, costs):
    instrument = instrument_for(product, product + "Z6")
    all_trades, exclusions, results = [], [], {}
    for direction in DIRECTIONS:
        for holding in HOLDING_MINUTES:
            trades = []
            for event in events:
                trade, reason = baseline_trade(event, bars[event["event_id"]], product, direction, holding)
                split = "train" if event["event_id"] in train_ids else "test"
                if trade is None:
                    exclusions.append({"product": product, "event_id": event["event_id"], "split": split,
                                       "direction": direction, "holding_minutes": holding, "reason": reason})
                    continue
                trade["split"] = split
                for label, cost in costs.items():
                    trade[f"net_{label}_usd"] = trade["gross_usd"] - cost.round_trip(instrument)
                trades.append(trade)
            results[direction, holding] = trades
            all_trades.extend(trades)
    selected, common_train, ranking = select_policy(results, train_ids, instrument, costs)
    candidate_report = []
    for (direction, holding), trades in results.items():
        item = {"direction": direction, "holding_minutes": holding}
        for split in ("train", "test"):
            item[split] = metrics([row for row in trades if row["split"] == split], instrument, costs)
        item["common_train"] = metrics([row for row in trades if row["event_id"] in common_train], instrument, costs)
        candidate_report.append(item)
    selected_report = None
    if selected:
        trades = results[selected["direction"], selected["holding_minutes"]]
        test = [row for row in trades if row["split"] == "test"]
        selected_report = {**selected, "common_training_events": sorted(common_train),
                           "training_mean_net_usd": next(row["mean_net_usd"] for row in ranking
                                                         if row["direction"] == selected["direction"]
                                                         and row["holding_minutes"] == selected["holding_minutes"]),
                           "test": metrics(test, instrument, costs),
                           "test_mean_net_95ci_usd": bootstrap([row["net_base_usd"] for row in test]),
                           "selection": "TRAIN_COMMON_EVENTS_BASE_COST_MEAN_ONLY"}
    report = {"product": product, "tick_size": instrument.tick, "tick_value_usd": instrument.tick_value,
              "costs": {name: cost_metadata(cost, instrument) for name, cost in costs.items()},
              "common_training_events": len(common_train), "training_ranking": ranking,
              "candidates": candidate_report, "selected": selected_report,
              "legacy": legacy_replay(events, bars, product, costs, train_ids)}
    return report, all_trades, exclusions


def paired_comparison(trades):
    indexed = {(row["product"], row["event_id"], row["direction"], row["holding_minutes"]): row for row in trades}
    result = []
    for row in trades:
        if row["product"] != "6B":
            continue
        other = indexed.get(("M6B", row["event_id"], row["direction"], row["holding_minutes"]))
        if other:
            result.append({"event_id": row["event_id"], "split": row["split"],
                           "direction": row["direction"], "holding_minutes": row["holding_minutes"],
                           "gross_ticks_6b": row["gross_ticks"], "gross_ticks_m6b": other["gross_ticks"],
                           "net_base_usd_6b": row["net_base_usd"], "net_base_usd_m6b": other["net_base_usd"],
                           "same_entry_side": row["side"] == other["side"]})
    return result


def transfer_selected(report, trades):
    selected = report["6B"]["selected"]
    if not selected:
        return None
    chosen = [row for row in trades if row["split"] == "test"
              and row["direction"] == selected["direction"]
              and row["holding_minutes"] == selected["holding_minutes"]]
    micro_ids = {row["event_id"] for row in chosen if row["product"] == "M6B"}
    return {"direction": selected["direction"], "holding_minutes": selected["holding_minutes"],
            "signal_source": "EACH_PRODUCT_OWN_PRICE",
            "paired_test_events": sorted(micro_ids & {row["event_id"] for row in chosen if row["product"] == "6B"}),
            "trades": chosen}


def save_csv(path, rows):
    fields = list(dict.fromkeys(key for row in rows for key in row))
    write_csv(path, rows, fields or ["event_id"])


def money(value):
    return "—" if value is None else f"{value:+.3f}"


def write_report(path, result):
    protocol = result["protocol"]
    lines = ["# CPI 발표 후 파운드 선물 기초 검증", "",
             f"대상은 CPI {protocol['events']}회입니다. 앞 {protocol['train_events']}회로 후보를 선택하고 뒤 {protocol['test_events']}회에서 고정된 후보를 평가했습니다.", "",
             f"학습 발표일은 {protocol['train_start_date']}부터 {protocol['train_end_date']}, 평가 발표일은 {protocol['test_start_date']}부터 {protocol['test_end_date']}입니다.", "",
             "초기 방향은 발표 직전 1분봉 종가와 발표 후 세 번째 1분봉 종가를 비교했습니다.",
             "신호 완성은 T+3분, 진입은 T+4분봉 시가입니다. 보유 5·15·30분의 청산은 T+9·19·34분봉 시가입니다.",
             "가격이 필요한 정확한 시각의 봉이 있어야 계산합니다. 경로상의 손절·익절을 추가할 때는 해당 구간의 봉이 더 필요합니다.", "",
             "비용은 연구 가정입니다. 기본 시나리오는 왕복 스프레드 2틱과 편도 슬리피지 1틱, 상품별로 지정한 편도 수수료를 적용합니다.",
             "분봉 시가는 체결가격을 근사한 값입니다. 실제 호가·체결률은 이 자료의 검증 범위 밖입니다.", "",
             "## 학습 순위 1위 후보의 평가 결과", "",
             "순위 1위는 학습 평균 손익이 가장 큰 후보입니다. 학습 평균 손익의 부호는 아래에 함께 표시합니다.", "",
             "| 상품 | 공통 학습 사건 | 학습 순위 1위 | 보유 | 학습 평균 순손익 USD | 평가 거래 | 비용 전 합계 USD | 기본 비용 후 합계 USD | 기본 비용 후 승률 |", "|---|---:|---|---:|---:|---:|---:|---:|---:|"]
    for product, report in result["products"].items():
        selected = report["selected"]
        if not selected:
            lines.append(f"| {product} | 0 | 선택 불가 | — | — | — | — | — | — |")
            continue
        test = selected["test"]
        gross, net = test["scenarios"]["gross"], test["scenarios"]["base"]
        win = "—" if net["win_rate"] is None else f"{net['win_rate']:.1%}"
        lines.append(f"| {product} | {report['common_training_events']} | {LABELS[selected['direction']]} | {selected['holding_minutes']}분 | {money(selected['training_mean_net_usd'])} | {test['trades']} | {money(gross['total_net_usd'])} | {money(net['total_net_usd'])} | {win} |")
    lines += ["", "후보 선택에는 모든 보유시간 후보가 공통으로 계산되는 학습 사건을 사용했습니다. 상품별 결측으로 계산 가능한 사건 수가 달라집니다.",
              "두 상품의 규칙은 각각의 자체 가격에서 초기 방향을 계산합니다. 6B에서 고른 매개변수를 M6B에 적용한 결과도 M6B 자체 신호를 사용합니다.",
              "평가 구간의 전체 후보 성적은 탐색 참고 자료입니다. 이후 평가 결과를 보고 후보를 바꾸면 새 독립 검증 구간이 필요합니다.", "",
              "## 비용 가정", "",
              "| 상품 | 편도 수수료 USD | 기본 왕복 비용 USD | 스트레스 왕복 비용 USD |", "|---|---:|---:|---:|"]
    for product, report in result["products"].items():
        costs = report["costs"]
        lines.append(f"| {product} | {costs['base']['commission_per_side_usd']:.2f} | {costs['base']['round_trip_cost_usd']:.3f} | {costs['stress']['round_trip_cost_usd']:.3f} |")
    lines += ["", "## 모든 후보의 후속 평가 결과", "",
              "| 상품 | 후보 | 보유 | 평가 거래 | 비용 전 합계 USD | 수수료만 반영 USD | 기본 비용 후 USD | 스트레스 비용 후 USD |",
              "|---|---|---:|---:|---:|---:|---:|---:|"]
    for product, report in result["products"].items():
        for candidate in report["candidates"]:
            test = candidate["test"]
            pnl = test["scenarios"]
            lines.append(f"| {product} | {LABELS[candidate['direction']]} | {candidate['holding_minutes']}분 | {test['trades']} | {money(pnl['gross']['total_net_usd'])} | {money(pnl['fee_only']['total_net_usd'])} | {money(pnl['base']['total_net_usd'])} | {money(pnl['stress']['total_net_usd'])} |")
    lines += ["", "## 기존 매매 규칙 재생", "",
              "기존 reaction·candidates·simulate 함수를 재사용했습니다. 기본 z 임계값 1.5, 보유 15분, 돌파·되돌림 확인과 기존 손절·익절 조건을 유지했습니다.",
              "연구 재생에서는 마감된 봉이 그 마감시각에 공개됐다고 가정합니다. 원본 파일의 실제 다운로드 시각은 그대로 보존합니다.",
              "발표 일정은 발표 시점까지 알려졌다고 가정했습니다.", "",
              "| 상품 | 실제 계산 거래 | 데이터 부족 사건 | 신호 없는 사건 |", "|---|---:|---:|---:|"]
    for product, report in result["products"].items():
        events = report["legacy"]["events"]
        counts = {status: sum(row["status"] == status for row in events)
                  for status in ("TRADE", "DATA_UNAVAILABLE", "NO_SIGNAL")}
        lines.append(f"| {product} | {counts['TRADE']} | {counts['DATA_UNAVAILABLE']} | {counts['NO_SIGNAL']} |")
    lines += ["", "기존 규칙은 발표 전 30분의 연속된 봉을 요구합니다. 해당 봉의 부족으로 제외된 사건은 성과 판단의 근거가 부족한 사건입니다.",
              "단순 방향·시간청산 후보와 기존 매매 규칙은 각각의 정의로 계산했습니다.", "",
              "## 생성 파일", "",
              "- `candidate_summary.csv`에 모든 후보의 학습·평가·공통 학습 결과를 저장했습니다.",
              "- `baseline_trades.csv`에 후보별 진입·청산 시각, 가격, 비용별 손익을 저장했습니다.",
              "- `excluded.csv`에 결측 시각 또는 초기 움직임 0으로 제외된 사건을 저장했습니다.",
              "- `event_features.csv`에 초기 움직임과 발표 5·15·30분 시점의 누적 움직임을 저장했습니다.",
              "- `paired_products.csv`에 같은 사건에서 두 상품 모두 계산된 후보 결과를 저장했습니다.",
              "- `legacy_events.csv`와 `legacy_trades.csv`에 기존 규칙의 재생 결과를 저장했습니다.",
              "- `results.json`에 비용 가정, 표본 수, 선택 기준과 선택 후보의 평가 평균 손익 부트스트랩 구간을 저장했습니다.",
              "- `protocol.json`에 계산 전에 정한 검증 조건과 입력 파일 해시를 저장했습니다.", ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def plot_result(path, result):
    config = path.parent / ".matplotlib"
    config.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("MPLCONFIGDIR", str(config))
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams["font.family"] = "Malgun Gothic"
    plt.rcParams["axes.unicode_minus"] = False
    fig, axes = plt.subplots(2, 1, figsize=(11, 8), constrained_layout=True)
    for axis, (product, report) in zip(axes, result["products"].items()):
        labels, train, test = [], [], []
        for item in report["candidates"]:
            labels.append(f"{LABELS[item['direction']]}\n{item['holding_minutes']}분")
            train.append(item["common_train"]["scenarios"]["base"]["mean_net_usd"])
            test.append(item["test"]["scenarios"]["base"]["mean_net_usd"])
        positions = list(range(len(labels)))
        axis.bar([i - .18 for i in positions], [v if v is not None else float("nan") for v in train], width=.36, label="공통 학습 사건")
        axis.bar([i + .18 for i in positions], [v if v is not None else float("nan") for v in test], width=.36, label="후속 평가 사건")
        axis.set_xticks(positions, labels)
        axis.axhline(0, color="#777777", linewidth=.7)
        axis.set_ylabel("기본 비용 후 거래당 평균 손익 USD")
        axis.set_title(f"{product} · 학습 공통 사건 {report['common_training_events']}회")
        axis.legend()
    fig.suptitle("CPI 초기 방향·보유시간 후보 검증\n상품별 가격 결측으로 계산된 사건 수가 다릅니다")
    fig.savefig(path, dpi=150)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=ROOT / "output")
    parser.add_argument("--out", type=Path, default=ROOT / "output" / "validation")
    parser.add_argument("--train-events", type=int, default=16)
    parser.add_argument("--commission-6b", type=float, default=1.0)
    parser.add_argument("--commission-m6b", type=float, default=1.0)
    args = parser.parse_args()
    if any(not math.isfinite(value) or value < 0 for value in (args.commission_6b, args.commission_m6b)):
        parser.error("편도 수수료 가정은 0 이상의 유한한 값이어야 합니다.")
    loaded, hashes = {}, {}
    for product in ("6B", "M6B"):
        folder = args.data_root / product / "CPI"
        loaded[product] = load_product(folder, product)
        for name in ("events.csv", "bars_1min.csv", "coverage.csv"):
            hashes[f"{product}/{name}"] = hashlib.sha256((folder / name).read_bytes()).hexdigest()
    events = loaded["6B"][0]
    if [(row["event_id"], row["time"]) for row in events] != [(row["event_id"], row["time"]) for row in loaded["M6B"][0]]:
        raise ValueError("두 상품의 발표 목록이 다릅니다.")
    if not 1 <= args.train_events < len(events):
        parser.error("학습 사건 수는 1 이상이며 전체 사건 수보다 작아야 합니다.")
    train_ids = {row["event_id"] for row in events[:args.train_events]}
    protocol = {"created_at": datetime.now(UTC).isoformat(), "events": len(events),
                "train_events": args.train_events, "test_events": len(events) - args.train_events,
                "train_start_date": events[0]["release_datetime_kst"][:10],
                "train_end_date": events[args.train_events - 1]["release_datetime_kst"][:10],
                "test_start_date": events[args.train_events]["release_datetime_kst"][:10],
                "test_end_date": events[-1]["release_datetime_kst"][:10],
                "train_ids": [row["event_id"] for row in events[:args.train_events]],
                "test_ids": [row["event_id"] for row in events[args.train_events:]],
                "input_sha256": hashes, "entry_minutes_after_event": ENTRY_DELAY_MINUTES,
                "validator_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                "directions": list(DIRECTIONS), "holding_minutes": list(HOLDING_MINUTES),
                "commission_per_side_usd": {"6B": args.commission_6b, "M6B": args.commission_m6b},
                "missing_price_policy": "REQUIRE_EXACT_REQUIRED_ENDPOINTS",
                "selection": "COMMON_TRAINING_EVENTS_MEAN_NET_BASE_COST_ONLY",
                "research_availability": "BAR_CLOSE_ASSUMPTION_ACTUAL_RECEIPTS_PRESERVED",
                "scope": "EXPLORATORY_OFFLINE_RESEARCH"}
    args.out.mkdir(parents=True, exist_ok=True)
    atomic_json(args.out / "protocol.json", protocol)
    result = {"protocol": protocol, "products": {}}
    all_trades, all_excluded, features, legacy_events, legacy_trades = [], [], [], [], []
    for product, (product_events, bars, _) in loaded.items():
        costs = cost_scenarios(protocol["commission_per_side_usd"][product])
        report, trades, excluded = validate_product(product_events, bars, product, train_ids, costs)
        result["products"][product] = report
        all_trades.extend(trades)
        all_excluded.extend(excluded)
        features.extend(event_features(product_events, bars, product, train_ids))
        legacy_events.extend(report["legacy"]["events"])
        legacy_trades.extend(report["legacy"]["trades"])
    result["transfer_6b_policy_to_m6b"] = transfer_selected(result["products"], all_trades)
    summary = []
    for product, report in result["products"].items():
        for candidate in report["candidates"]:
            for split in ("train", "test", "common_train"):
                stats = candidate[split]
                for label, scenario in stats["scenarios"].items():
                    summary.append({"product": product, "direction": candidate["direction"],
                                    "holding_minutes": candidate["holding_minutes"], "split": split,
                                    "cost_scenario": label, "trades": stats["trades"],
                                    "mean_gross_ticks": stats["mean_gross_ticks"], **scenario})
    atomic_json(args.out / "results.json", result)
    save_csv(args.out / "candidate_summary.csv", summary)
    save_csv(args.out / "baseline_trades.csv", all_trades)
    save_csv(args.out / "excluded.csv", all_excluded)
    save_csv(args.out / "event_features.csv", features)
    save_csv(args.out / "paired_products.csv", paired_comparison(all_trades))
    save_csv(args.out / "legacy_events.csv", legacy_events)
    save_csv(args.out / "legacy_trades.csv", legacy_trades)
    write_report(args.out / "report.md", result)
    plot_result(args.out / "candidate_comparison.png", result)
    for product, report in result["products"].items():
        selected = report["selected"]
        if selected:
            test = selected["test"]
            print(f"{product} 학습 순위 1위 {LABELS[selected['direction']]} {selected['holding_minutes']}분, "
                  f"평가 {test['trades']}거래, 기본 비용 후 합계 "
                  f"{money(test['scenarios']['base']['total_net_usd'])} USD")
        else:
            print(f"{product} 공통 학습 사건이 부족해 후보 선택을 계산하지 못했습니다.")
    print(f"검증 결과 저장 완료 {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
