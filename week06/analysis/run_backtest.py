"""저장된 MGC 5분봉으로 위험관리 적용 전후를 비교한다."""

from __future__ import annotations

import argparse
import csv
from datetime import date
from hashlib import sha256
import json
from pathlib import Path

from .backtest_calibration import ROUND_TRIP_COST_USD, calibrate_policy
from .calibrate_risk import append_sources, historical_signals, load_bars, local_time, WEEK_ROOT
from .risk_backtest import profiles_from_calibration, replay
from ..trading.risk import SESSION_ATR


VARIANTS = ("baseline", "atr", "limited")


def comparison_policy():
    trade_limits = {"morning": 104, "evening": 120}
    return {
        "sessions": {
            name: {"stop_atr_multiplier": float(stop), "target_atr_multiplier": float(target),
                   "trade_limit_usd": trade_limits[name]}
            for _, _, name, stop, target in SESSION_ATR
        },
        "daily_limit_usd": 287,
    }


def run_variants(bars, signals, policy, *, after=None, through):
    profiles = profiles_from_calibration(policy)
    trade_limits = {name: session["trade_limit_usd"] for name, session in policy["sessions"].items()}
    runs = {
        variant: replay(bars, signals, profiles, variant=variant, trade_limits=trade_limits,
                        daily_limit=policy["daily_limit_usd"], after=after, through=through)
        for variant in VARIANTS
    }
    # 동일 진입 비교에서는 시간 청산 전략이 실제로 채택한 신호만 전달한다.
    baseline_signals = [(row["ticker"], local_time(row["entry_at"]), row["side"])
                        for row in runs["baseline"]["trades"]]
    same_entries = {
        variant: replay(bars, baseline_signals, profiles, variant=variant, trade_limits=trade_limits,
                        daily_limit=policy["daily_limit_usd"], after=after, through=through)
        for variant in VARIANTS[1:]
    }
    return runs, same_entries


def write_trades(path, groups):
    trade_rows = [{"sample": group, "strategy": variant, **row}
                  for group, runs in groups.items() for variant, result in runs.items() for row in result["trades"]]
    fields = list(dict.fromkeys(field for row in trade_rows for field in row))
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(trade_rows)


def without_trades(runs):
    return {variant: {key: value for key, value in run.items() if key != "trades"}
            for variant, run in runs.items()}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bars", required=True, type=Path, help="과거 5분봉 CSV")
    parser.add_argument("--predictions", required=True, type=Path, help="저장된 진입 예측 CSV")
    parser.add_argument("--recent-data", required=True, type=Path, help="추가 일별 5분봉 디렉터리")
    parser.add_argument("--through", required=True, type=date.fromisoformat, help="분석 종료일, 한국시간 포함")
    parser.add_argument("--holdout-after", required=True, type=date.fromisoformat, help="비교 규칙 산정에 사용하는 마지막 날")
    parser.add_argument("--output-dir", type=Path, help="요약 및 체결 재생 원장 출력 폴더")
    args = parser.parse_args(argv)
    if not args.bars.is_file() or not args.predictions.is_file() or not args.recent_data.is_dir():
        parser.error("5분봉, 예측 CSV, 일별 시세 폴더 경로를 확인하세요.")

    bars = load_bars(args.bars)
    old_days = {stamp.date() for _, stamp in bars}
    original_through = max(old_days)
    if not original_through <= args.holdout_after < args.through:
        parser.error("산정 마감일은 기존 자료 종료일 이상이며 분석 종료일보다 앞서야 합니다.")
    coverage = append_sources(bars, original_through, args.through, args.recent_data, None)
    incomplete = [day for day, record in coverage.items() if not record["complete"]]
    if incomplete:
        parser.error(f"5분봉이 누락된 날짜: {', '.join(incomplete)}")

    from .recent_signals import predict_recent

    signals = list(historical_signals(args.predictions, original_through))
    signals += predict_recent(bars, original_through, args.through)
    before = calibrate_policy(bars, signals, args.holdout_after)
    configured = comparison_policy()
    full_calibration = calibrate_policy(bars, signals, args.through)
    full, full_matched = run_variants(bars, signals, configured, through=args.through)
    holdout, holdout_matched = run_variants(bars, signals, before, after=args.holdout_after, through=args.through)
    destination = args.output_dir or WEEK_ROOT / "results" / f"backtest_through_{args.through}"
    destination.mkdir(parents=True, exist_ok=True)
    write_trades(destination / "trades.csv", {"full": full, "holdout": holdout})
    summary = {
        "data": {"original_weekdays": len(old_days), "original_through_kst": str(original_through),
                 "through_kst": str(args.through), "recent_coverage": coverage,
                 "bars_sha256": sha256(args.bars.read_bytes()).hexdigest(),
                 "predictions_sha256": sha256(args.predictions.read_bytes()).hexdigest()},
        "assumptions": {"round_trip_cost_usd": ROUND_TRIP_COST_USD, "quantity": 1,
                        "sessions_kst": ["09:00–12:00", "21:00–23:50"],
                        "ohlc_ambiguous_bar": "stop_first", "holdout_after_kst": str(args.holdout_after)},
        "full": {"policy": configured, "recalibrated_policy": full_calibration, "variants": without_trades(full),
                 "same_entries_as_baseline": without_trades(full_matched)},
        "holdout": {"policy": before, "variants": without_trades(holdout),
                    "same_entries_as_baseline": without_trades(holdout_matched)},
    }
    (destination / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for label, runs in [("전체", full), ("시간순 검증", holdout)]:
        for variant, run in runs.items():
            stats = run["metrics"]
            print(f"{label} {variant}: {stats['trade_count']}건, 순손익 ${stats['net_pnl_usd']}, "
                  f"최대낙폭 ${stats['max_drawdown_usd']}, 최악 일손익 ${stats['worst_day_usd']}")
    print(destination)
    return 0
