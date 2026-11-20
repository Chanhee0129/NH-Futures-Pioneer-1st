"""기존 돌파·되돌림 전략의 Z 임계값을 두 상품에서 추가 탐색합니다."""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
import sys
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent
if str(ROOT.parents[1]) not in sys.path:
    sys.path.insert(0, str(ROOT.parents[1]))

from week05_old.backtest.engine import simulate
from week05_old.data.feasibility.common import read_env_settings
from week05_old.data_massive.collect import MassiveClient, atomic_json, collection_lock, timestamp_ns
from week05_old.data_massive.validate import load_product, instrument_for, cost_scenarios, save_csv, money
from week05_old.features import reaction
from week05_old.strategies import Parameters, candidates

THRESHOLDS = (.5, 1., 1.5, 2., 2.5, 3.)
UTC = timezone.utc


def fetch_seeds(loaded, out, key):
    path = out / "pre_window_seeds.json"
    seeds = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    needed = []
    for product, (events, by_event, coverage) in loaded.items():
        for event in events:
            start = event["time"] - timedelta(minutes=30)
            identity = product + ":" + event["event_id"]
            if start not in by_event[event["event_id"]] and identity not in seeds:
                needed.append((product, event, coverage[event["event_id"]]["ticker"]))
    print(f"발표 전 기준 가격이 필요한 대상 {len(needed)}건", flush=True)
    client = MassiveClient(key)
    with collection_lock(ROOT / ".state" / "collector.lock"):
        for index, (product, event, ticker) in enumerate(needed, 1):
            t = event["time"]
            print(f"[{index}/{len(needed)}] {product} {event['release_datetime_kst'][:10]} 기준 가격 조회", flush=True)
            params = {"resolution": "1min", "window_start.gte": timestamp_ns(t - timedelta(minutes=60)),
                      "window_start.lt": timestamp_ns(t - timedelta(minutes=30)),
                      "limit": 1000, "sort": "window_start.asc"}
            rows = []
            for envelope in client.pages("/futures/v1/aggs/" + ticker, params):
                for raw in envelope["response"]["results"]:
                    nanos = int(raw["window_start"])
                    moment = datetime.fromtimestamp(nanos // 1_000_000_000, UTC)
                    close = float(raw["close"])
                    if (t - timedelta(minutes=60) <= moment < t - timedelta(minutes=30)
                            and nanos % 60_000_000_000 == 0 and math.isfinite(close) and close > 0
                            and raw.get("ticker", ticker) == ticker):
                        rows.append({"start_utc": moment.isoformat(), "close": close,
                                     "received_at": envelope["received_at"], "ticker": ticker})
            identity = product + ":" + event["event_id"]
            seeds[identity] = max(rows, key=lambda row: row["start_utc"]) if rows else None
            atomic_json(path, seeds)
    return seeds


def feature_view(event, rows, seed):
    """발표 전 창만 직전 관찰 종가로 전진 채움. 발표 후 봉은 실제 관찰값입니다."""
    t = event["time"]
    start = t - timedelta(minutes=30)
    ticker = next(iter(rows.values()))["ticker"] if rows else ""
    if seed:
        seed_start = datetime.fromisoformat(seed["start_utc"])
        if (seed_start.utcoffset() is None or seed_start + timedelta(minutes=1) > start
                or seed.get("ticker") != ticker or not math.isfinite(float(seed["close"]))
                or float(seed["close"]) <= 0):
            raise ValueError("INVALID_CAUSAL_PRE_WINDOW_ANCHOR")
    last_close = float(seed["close"]) if seed else None
    last_received = datetime.fromisoformat(seed["received_at"]) if seed else None
    view, filled = [], 0
    for minute in range(30):
        moment = start + timedelta(minutes=minute)
        raw = rows.get(moment)
        if raw:
            last_close, last_received = raw["close"], raw["received"]
            prices = {name: raw[name] for name in ("open", "high", "low", "close", "volume")}
        elif last_close is not None:
            prices = dict(open=last_close, high=last_close, low=last_close, close=last_close, volume=0.)
            filled += 1
        else:
            raise ValueError("NO_CAUSAL_PRE_WINDOW_ANCHOR")
        view.append(SimpleNamespace(symbol=ticker, start=moment, end=moment + timedelta(minutes=1),
                                    available_at=moment + timedelta(minutes=1), received_at=last_received,
                                    label_verified=True, pre_feature_carried=raw is None, **prices))
    for moment, raw in sorted(rows.items()):
        if moment >= t:
            view.append(SimpleNamespace(symbol=ticker, start=moment, end=raw["end"],
                                        available_at=raw["end"], received_at=raw["received"],
                                        label_verified=True, pre_feature_carried=False,
                                        **{name: raw[name] for name in ("open", "high", "low", "close", "volume")}))
    return view, filled


def replay_event(event, rows, product, seed, threshold, cost, params=None):
    t = event["time"]
    result = {"event_id": event["event_id"], "event_time_kst": event["release_datetime_kst"],
              "product": product, "z_threshold": threshold, "status": "NO_SIGNAL", "reason": "NO_CANDIDATE",
              "z": None, "filled_pre_minutes": 0, "gross_usd": None, "net_usd": None}
    try:
        view, filled = feature_view(event, rows, seed)
        result["filled_pre_minutes"] = filled
        ticker = view[0].symbol
        instrument = instrument_for(product, ticker)
        event_view = SimpleNamespace(event_time=t, schedule_available_at=t)
        params = params or Parameters(z_threshold=threshold, holding_minutes=15)
        initial = reaction(view, event_view, ticker, t + timedelta(minutes=3, milliseconds=1))
        result["z"] = initial.z
        if abs(initial.z) < threshold:
            result["reason"] = "SMALL_IMPULSE"
            return result
        for minute in range(4, 31):
            decision = t + timedelta(minutes=minute, milliseconds=1)
            features = reaction(view, event_view, ticker, decision)
            options, reason = candidates(features, event_view, instrument, params)
            result["reason"] = reason
            if not options:
                continue
            result["signal_time"] = decision.isoformat()
            result.update(stop_ticks=options[0].stop_ticks, target_ticks=options[0].target_ticks,
                          initial_range_ticks=round((features.impulse_high-features.impulse_low)/instrument.tick,8))
            trade = simulate(options[0], view, instrument, cost)
            # 발표 후 진입·청산은 실제 관찰 분봉으로 계산합니다.
            result.update(status="TRADE", reason=trade["exit_reason"], **{
                name: trade[name] for name in ("strategy", "side", "entry_time", "exit_time", "gross_usd", "net_usd")})
            return result
        return result
    except ValueError as exc:
        result.update(status="DATA_UNAVAILABLE", reason=str(exc))
        return result


def summarize(rows):
    trades = [row for row in rows if row["status"] == "TRADE"]
    return {"events": len(rows), "trades": len(trades),
            "signal_events": sum("signal_time" in row for row in rows),
            "data_unavailable": sum(row["status"] == "DATA_UNAVAILABLE" for row in rows),
            "no_signal": sum(row["status"] == "NO_SIGNAL" for row in rows),
            "net_usd": sum(row["net_usd"] for row in trades) if trades else None,
            "gross_usd": sum(row["gross_usd"] for row in trades) if trades else None,
            "win_rate": sum(row["net_usd"] > 0 for row in trades) / len(trades) if trades else None,
            "reasons": dict(Counter(row["reason"] for row in rows))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch-seeds", action="store_true")
    parser.add_argument("--commission-per-side", type=float, default=1.)
    args = parser.parse_args()
    if not math.isfinite(args.commission_per_side) or args.commission_per_side < 0:
        parser.error("수수료 가정값을 확인하세요.")
    out = ROOT / "output" / "z_validation"
    out.mkdir(parents=True, exist_ok=True)
    loaded = {product: load_product(ROOT / "output" / product / "CPI", product) for product in ("6B", "M6B")}
    if args.fetch_seeds:
        settings = read_env_settings(ROOT.parent / ".env")
        key = settings.get("MASSIVE_API_KEY") or os.getenv("MASSIVE_API_KEY")
        if not key:
            parser.error("week05_old/.env에 MASSIVE_API_KEY가 필요합니다.")
        seeds = fetch_seeds(loaded, out, key)
    else:
        path = out / "pre_window_seeds.json"
        seeds = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    costs = cost_scenarios(args.commission_per_side)
    variants = [(f"z_{z:g}", "z", Parameters(z_threshold=z)) for z in THRESHOLDS]
    variants += [(f"stop_{value:g}", "stop", Parameters(stop_vol_multiplier=value)) for value in (3., 6.)]
    variants += [(f"retracement_{value:g}", "retracement", Parameters(reversal_fraction=value)) for value in (.3, .7)]
    variants += [(f"breakout_{value}", "breakout", Parameters(breakout_ticks=value)) for value in (2, 3)]
    assumptions = {"scope": "ADDITIONAL_EXPLORATION_AFTER_PREVIOUS_TEST_REVIEW",
                   "z_thresholds": list(THRESHOLDS), "other_parameters": asdict(Parameters()),
                   "variants": {label: asdict(params) for label, _, params in variants},
                   "pre_window": "30_MINUTE_GRID_PREVIOUS_OBSERVED_CLOSE_FORWARD_ONLY",
                   "post_window": "OBSERVED_BARS_ONLY", "entry_exit": "OBSERVED_BARS_ONLY",
                   "cost_scenarios": {label: asdict(costs[label]) for label in ("gross", "base")},
                   "replay_availability": "BAR_CLOSE_ASSUMPTION_RECEIPTS_PRESERVED"}
    atomic_json(out / "assumptions.json", assumptions)
    details, summary = [], []
    for product, (events, by_event, _) in loaded.items():
        train = {event["event_id"] for event in events[:16]}
        for variant, group, params in variants:
            threshold = params.z_threshold
            for label in ("gross", "base"):
                rows = []
                for event in events:
                    seed = seeds.get(product + ":" + event["event_id"])
                    result = replay_event(event, by_event[event["event_id"]], product, seed, threshold, costs[label], params)
                    result.update(split="train" if event["event_id"] in train else "test", cost_scenario=label,
                                  variant=variant, parameter_group=group,
                                  stop_vol_multiplier=params.stop_vol_multiplier,
                                  reversal_fraction=params.reversal_fraction, breakout_ticks=params.breakout_ticks)
                    rows.append(result)
                details.extend(rows)
                for split in ("train", "test", "all"):
                    subset = rows if split == "all" else [row for row in rows if row["split"] == split]
                    summary.append({"product": product, "variant": variant, "parameter_group": group,
                                    "z_threshold": threshold, "stop_vol_multiplier": params.stop_vol_multiplier,
                                    "reversal_fraction": params.reversal_fraction, "breakout_ticks": params.breakout_ticks,
                                    "cost_scenario": label,
                                    "split": split, **summarize(subset)})
    save_csv(out / "event_results.csv", details)
    save_csv(out / "z_summary.csv", [{key: value for key, value in row.items() if key != "reasons"} for row in summary if row["parameter_group"] == "z"])
    save_csv(out / "parameter_sensitivity.csv", [{key: value for key, value in row.items() if key != "reasons"} for row in summary])
    atomic_json(out / "results.json", {"assumptions": assumptions, "summary": summary, "events": details})
    lines = ["# 기존 돌파·되돌림 전략의 Z 임계값 추가 탐색", "",
             "보유 15분·돌파 1틱·되돌림 50%·손절 변동성배수 1.5·손익비 2를 고정했습니다.",
             "발표 전 누락 분은 직전 관찰 종가로 전진 채웠습니다. 앞선 가격이 없는 창은 제외했습니다.",
             "발표 후의 신호·진입·청산에는 실제 관찰 분봉을 사용했습니다.",
             "앞선 평가 결과를 본 뒤 시행한 추가 탐색입니다. 아래 후속 구간도 탐색 자료로 해석합니다.", "",
             "| 상품 | Z 임계값 | 학습 거래 | 학습 순손익 USD | 후속 거래 | 후속 순손익 USD | 전체 데이터 부족 |", "|---|---:|---:|---:|---:|---:|---:|"]
    for product in ("6B", "M6B"):
        for threshold in THRESHOLDS:
            scoped = {row["split"]: row for row in summary if row["product"] == product and row["parameter_group"] == "z" and row["z_threshold"] == threshold and row["cost_scenario"] == "base"}
            lines.append(f"| {product} | {threshold:g} | {scoped['train']['trades']} | {money(scoped['train']['net_usd'])} | {scoped['test']['trades']} | {money(scoped['test']['net_usd'])} | {scoped['all']['data_unavailable']} |")
    lines += ["", "## 다른 임계값의 개별 변경", "",
              "Z 1.5·보유 15분을 기준으로 손절 변동성배수·되돌림 비율·돌파 틱 수를 한 번에 하나씩 바꿨습니다.", "",
              "| 상품 | 변경 후보 | 학습 거래 | 학습 순손익 USD | 후속 거래 | 후속 순손익 USD | 전체 데이터 부족 |", "|---|---|---:|---:|---:|---:|---:|"]
    for product in ("6B", "M6B"):
        for variant, group, params in variants:
            if group == "z":
                continue
            scoped = {row["split"]: row for row in summary if row["product"] == product and row["variant"] == variant and row["cost_scenario"] == "base"}
            lines.append(f"| {product} | {variant} | {scoped['train']['trades']} | {money(scoped['train']['net_usd'])} | {scoped['test']['trades']} | {money(scoped['test']['net_usd'])} | {scoped['all']['data_unavailable']} |")
    lines += ["", f"기본 비용의 편도 수수료는 {args.commission_per_side:g}달러라는 가정이며 왕복 스프레드 2틱·편도 슬리피지 1틱을 더했습니다.",
              "수수료 가정을 바꿔 실행한 경우 정확한 설정은 assumptions.json에 저장됩니다.", ""]
    (out / "report.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
