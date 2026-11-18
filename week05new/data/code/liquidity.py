"""수집한 MGC 5분봉으로 시간대별 거래량과 매매 후보 시간을 비교한다."""
import argparse
import csv
from datetime import date, datetime, time, timedelta, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import statistics
import sys
import tempfile
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

ROOT = Path(__file__).resolve().parents[2]
KST = timezone(timedelta(hours=9))
ALLOWED_START, ALLOWED_END = 7, 24


def percentile(values, fraction):
    values = sorted(values)
    position = (len(values) - 1) * fraction
    lower, upper = math.floor(position), math.ceil(position)
    return values[lower] + (values[upper] - values[lower]) * (position - lower)


def regular_open(moment, chicago):
    local = moment.astimezone(chicago)
    weekday = local.weekday()
    clock = local.hour * 60 + local.minute
    if weekday == 5:
        return False
    if weekday == 6:
        return clock >= 17 * 60
    if weekday == 4:
        return clock < 16 * 60
    return clock < 16 * 60 or clock >= 17 * 60


def weekday_start(end, count):
    cursor, found = end, []
    while len(found) < count:
        if cursor.weekday() < 5:
            found.append(cursor)
        cursor -= timedelta(days=1)
    return found[-1]


def make_period(days, volumes, expected, observed):
    daily = []
    for day in days:
        by_hour = volumes[day]
        allowed_volume = sum(by_hour[ALLOWED_START:ALLOWED_END])
        daily.append(dict(date_kst=day, volume_contracts=sum(by_hour),
                          allowed_volume_contracts=allowed_volume,
                          hourly_volume_contracts=by_hour,
                          hourly_expected_bars=expected[day],
                          hourly_observed_bars=observed[day]))
    hourly = []
    for hour in range(24):
        values = [volumes[day][hour] for day in days]
        day_shares = [volumes[day][hour] / sum(volumes[day])
                      for day in days if sum(volumes[day])]
        allowed_shares = [row["hourly_volume_contracts"][hour] / row["allowed_volume_contracts"]
                          for row in daily if row["allowed_volume_contracts"]]
        expected_count = sum(expected[day][hour] for day in days)
        observed_count = sum(observed[day][hour] for day in days)
        hourly.append(dict(hour_kst=hour, label=f"{hour:02d}:00~{hour + 1:02d}:00",
                           days=len(days), mean_volume=statistics.mean(values),
                           median_volume=statistics.median(values), p25_volume=percentile(values, 0.25),
                           mean_share_of_day=statistics.mean(day_shares) if day_shares else None,
                           mean_share_of_allowed=(statistics.mean(allowed_shares)
                                                  if hour >= ALLOWED_START and allowed_shares else None),
                           median_share_of_allowed=(statistics.median(allowed_shares)
                                                    if hour >= ALLOWED_START and allowed_shares else None),
                           expected_bars=expected_count, observed_bars=observed_count,
                           bar_presence_rate=observed_count / expected_count if expected_count else None))

    def window(start, end):
        values = [sum(volumes[day][start:end]) for day in days]
        shares = [sum(row["hourly_volume_contracts"][start:end]) / row["allowed_volume_contracts"]
                  for row in daily if row["allowed_volume_contracts"]]
        expected_count = sum(sum(expected[day][start:end]) for day in days)
        observed_count = sum(sum(observed[day][start:end]) for day in days)
        nominal_count = len(days) * (end - start) * 12
        presence = observed_count / expected_count if expected_count else None
        open_ratio = expected_count / nominal_count
        return dict(start_hour_kst=start, end_hour_kst_exclusive=end,
                    label=f"{start:02d}:00~{end:02d}:00", hours=end - start, days=len(days),
                    mean_volume=statistics.mean(values), median_volume=statistics.median(values),
                    p25_volume=percentile(values, 0.25),
                    mean_share_of_allowed=statistics.mean(shares) if shares else None,
                    median_share_of_allowed=statistics.median(shares) if shares else None,
                    expected_bars=expected_count, observed_bars=observed_count,
                    bar_presence_rate=presence, scheduled_open_ratio=open_ratio,
                    eligible_for_recommendation=open_ratio >= 0.95 and presence is not None and presence >= 0.95)

    windows = {}
    for length in (3, 4, 6):
        candidates = [window(start, start + length)
                      for start in range(ALLOWED_START, ALLOWED_END - length + 1)]
        candidates.sort(key=lambda row: (row["eligible_for_recommendation"], row["median_volume"],
                                         row["p25_volume"], row["mean_volume"]), reverse=True)
        for rank, row in enumerate(candidates, 1):
            row["rank_within_same_length"] = rank
        windows[f"{length}h"] = candidates
    comparisons = [window(start, end) for start, end in
                   ((9, 15), (15, 19), (17, 21), (18, 22), (19, 23), (20, 24), (21, 24))]
    return dict(dates_kst=days, days=len(days), daily=daily, hourly=hourly,
                ranked_windows=windows, comparison_windows=comparisons)


def draw_figure(summary, destination):
    previous = os.environ.get("MPLCONFIGDIR")
    with tempfile.TemporaryDirectory(prefix="week05new_mpl_") as config_dir:
        os.environ["MPLCONFIGDIR"] = config_dir
        try:
            import matplotlib
            matplotlib.use("Agg")
            import matplotlib.pyplot as plt
            import numpy as np

            plt.rcParams.update({"font.family": "Malgun Gothic", "axes.unicode_minus": False})
            all_days = summary["periods"]["all_days"]
            focus = summary["periods"][summary["recommendation"]["basis_period"]]
            figure, axes = plt.subplots(2, 1, figsize=(13, 11), height_ratios=(1, 1.8))
            hours = np.arange(24)
            axes[0].bar(hours - 0.19, [row["mean_volume"] for row in focus["hourly"]],
                        width=0.38, label="평균 거래량", color="#3977af")
            axes[0].bar(hours + 0.19, [row["median_volume"] for row in focus["hourly"]],
                        width=0.38, label="중앙값 거래량", color="#db9047")
            axes[0].axvspan(-0.5, 6.5, color="#999999", alpha=0.15, label="모의 운용 범위 밖")
            axes[0].set(xticks=hours, xlim=(-0.6, 23.6), ylabel="시간당 계약 수",
                        xlabel="한국시간: 각 막대는 해당 시각부터 1시간",
                        title=f"현재 표준시간 기준 {focus['days']}일의 시간별 거래량")
            axes[0].grid(axis="y", alpha=0.2)
            axes[0].legend(loc="upper left")

            matrix = []
            for row in all_days["daily"]:
                total = row["allowed_volume_contracts"]
                matrix.append([100 * row["hourly_volume_contracts"][hour] / total
                               if total and row["hourly_expected_bars"][hour] else np.nan
                               for hour in range(ALLOWED_START, ALLOWED_END)])
            palette = plt.get_cmap("YlOrRd").copy()
            palette.set_bad("#dedede")
            heatmap = axes[1].imshow(np.array(matrix), aspect="auto", cmap=palette,
                                     vmin=0, vmax=max(15, float(np.nanpercentile(matrix, 95))))
            axes[1].set(xticks=range(17), xticklabels=[f"{hour:02d}" for hour in range(7, 24)],
                        yticks=range(len(all_days["daily"])),
                        yticklabels=[row["date_kst"][5:] for row in all_days["daily"]],
                        xlabel="한국시간: 해당 시각부터 1시간", ylabel="날짜",
                        title="날짜별 07~24시 거래량 중 시간대 비중 · 회색은 정기 휴장")
            figure.colorbar(heatmap, ax=axes[1], label="당일 운용 가능 시간 거래량 대비 비중(%)")
            figure.suptitle(f"MGC 12월물 거래 시간 검토 · {all_days['days']}일", fontsize=16)
            figure.tight_layout()
            figure.savefig(destination, dpi=160)
            plt.close(figure)
        finally:
            if previous is None:
                os.environ.pop("MPLCONFIGDIR", None)
            else:
                os.environ["MPLCONFIGDIR"] = previous


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", type=date.fromisoformat, required=True)
    parser.add_argument("--trading-days", type=int, default=20)
    parser.add_argument("--symbol", default="MGCZ6")
    parser.add_argument("--interval", choices=("5min",), default="5min")
    args = parser.parse_args()
    try:
        if not 2 <= args.trading_days <= 120 or args.date.weekday() >= 5:
            raise ValueError("분석 기간과 마지막 평일 날짜를 확인하세요.")
        chicago = ZoneInfo("America/Chicago")
        start = weekday_start(args.date, args.trading_days)
        source = ROOT / "data" / "bars_5min" / f"{args.symbol}_{start}_{args.date}_5min.csv"
        original = source.with_suffix(".json")
        document = json.loads(original.read_text(encoding="utf-8"))
        metadata = document["metadata"]
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        if digest != metadata["csv_sha256"] or not metadata.get("all_pages_received"):
            raise ValueError("원본 수집 완료 상태 또는 CSV 해시가 일치하지 않습니다.")
        days = sorted(metadata["target_dates_kst"])
        if len(days) != args.trading_days or len(set(days)) != len(days):
            raise ValueError("수집한 날짜 목록과 요청한 거래일 수가 다릅니다.")
        volumes = {day: [0] * 24 for day in days}
        expected = {day: [0] * 24 for day in days}
        observed = {day: [0] * 24 for day in days}
        expected_times, seen = set(), set()
        for day in days:
            midnight = datetime.combine(date.fromisoformat(day), time(), KST)
            for minute in range(0, 1440, 5):
                moment = midnight + timedelta(minutes=minute)
                if regular_open(moment, chicago):
                    expected_times.add(moment)
                    expected[day][moment.hour] += 1
        with source.open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                moment = datetime.fromisoformat(row["start_kst"])
                day = moment.astimezone(KST).date().isoformat()
                volume = float(row["volume"])
                if (moment.utcoffset() != timedelta(hours=9) or moment.minute % 5 or moment.second
                        or moment.microsecond or day not in volumes or row["ticker"] != args.symbol
                        or not math.isfinite(volume) or volume < 0 or not volume.is_integer()
                        or moment in seen):
                    raise ValueError("CSV의 시간·종목·거래량·중복 검증에 실패했습니다.")
                if moment not in expected_times:
                    raise ValueError("정기 휴장으로 분류한 구간에 봉이 있어 시간 해석 확인이 필요합니다.")
                seen.add(moment)
                volumes[day][moment.hour] += int(volume)
                observed[day][moment.hour] += 1
        current_offset = datetime.combine(args.date, time(12), KST).astimezone(chicago).utcoffset()
        current_days = [day for day in days
                        if datetime.combine(date.fromisoformat(day), time(12), KST)
                        .astimezone(chicago).utcoffset() == current_offset]
        periods = {"all_days": make_period(days, volumes, expected, observed)}
        basis = "all_days"
        if current_days and current_days != days:
            basis = "current_standard_time" if current_offset == timedelta(hours=-6) else "current_daylight_time"
            periods[basis] = make_period(current_days, volumes, expected, observed)
        focus = periods[basis]
        summary = dict(source=dict(csv=str(source.relative_to(ROOT)), json=str(original.relative_to(ROOT)),
                                   csv_sha256=digest, ticker=args.symbol, interval=args.interval,
                                   start_date_kst=days[0], end_date_kst=days[-1], bars=len(seen)),
                       method=dict(date_basis="한국시간 달력 날짜", allowed_hours_kst="07:00~24:00",
                                   volume_basis="계약 수", ranking="같은 길이의 창끼리 일별 거래량 중앙값 우선, 하위 25%·평균 순",
                                   schedule="시카고 일요일 17시~금요일 16시, 매일 16~17시 휴장. 정기 휴장만 반영",
                                   coverage="정기 휴장 제외 예정 5분 슬롯 대비 실제 봉 수. 가격 봉을 채우지 않음",
                                   caveat="거래량 기반 시간대 비교이며 스프레드·체결 가능성·수익성은 측정하지 않음"),
                       coverage=dict(expected_open_bars=len(expected_times), observed_bars=len(seen),
                                     bar_presence_rate=len(seen) / len(expected_times),
                                     absent_open_bars=len(expected_times - seen),
                                     absent_open_starts_kst=[t.isoformat() for t in sorted(expected_times - seen)]),
                       periods=periods,
                       recommendation=dict(basis_period=basis, basis_days=focus["days"],
                                           best_3h=focus["ranked_windows"]["3h"][0],
                                           best_4h=focus["ranked_windows"]["4h"][0],
                                           best_6h=focus["ranked_windows"]["6h"][0],
                                           operational_note="통계는 24시까지 관측. 실제 운용은 23:50 청산 여유와 신규 진입 종료 시각을 별도로 정할 것"))
        output = ROOT / "results" / "liquidity"
        output.mkdir(parents=True, exist_ok=True)
        with (output / "hourly_volume.csv").open("w", encoding="utf-8-sig", newline="") as stream:
            fields = ("period",) + tuple(periods["all_days"]["hourly"][0])
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            for name, period in periods.items():
                writer.writerows(dict(period=name, **row) for row in period["hourly"])
        (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
        draw_figure(summary, output / "volume_by_time.png")
        print(json.dumps(dict(source=summary["source"], coverage=summary["coverage"],
                              recommendation=summary["recommendation"]), ensure_ascii=False, indent=2))
        return 0
    except ZoneInfoNotFoundError:
        print("분석 중단: 시카고 시간대 자료가 없습니다. tzdata 설치가 필요합니다.", file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, TypeError) as exc:
        message = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
        print(f"분석 중단: {message}", file=sys.stderr)
        return 1
