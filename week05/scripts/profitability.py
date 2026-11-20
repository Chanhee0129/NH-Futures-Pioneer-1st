"""저장된 평가 예측과 모의 체결의 비용 차감 손익을 계산한다. API·학습·주문은 없다."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timedelta, time
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
from zoneinfo import ZoneInfo


ROOT = Path(__file__).resolve().parents[1]
KST = ZoneInfo("Asia/Seoul")
MULTIPLIER = Decimal("10")
TICK = Decimal("0.1")
TICK_VALUE = TICK * MULTIPLIER
WINDOWS = {"morning": (time(9), time(12)), "evening": (time(21), time(23, 50))}
LABELS = {"morning": "오전", "evening": "야간", "combined": "오전·야간 합산"}


class ProfitabilityError(ValueError):
    pass


def number(value):
    try:
        result = Decimal(str(value))
        if not result.is_finite():
            raise ValueError
        return result
    except (ValueError, InvalidOperation, TypeError):
        raise ProfitabilityError("손익 계산의 숫자 형식을 확인하세요.") from None


def instant(value):
    try:
        result = datetime.fromisoformat(value) if isinstance(value, str) else value
        if result.tzinfo is None or result.utcoffset() is None:
            raise ValueError
        return result.astimezone(KST)
    except (ValueError, TypeError, AttributeError):
        raise ProfitabilityError("시세·예측 시각에는 시간대가 필요합니다.") from None


def sha(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def read_csv(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def resolve(value):
    path = (ROOT / str(value).replace("\\", "/")).resolve()
    if not path.is_relative_to(ROOT) or not path.is_file():
        raise ProfitabilityError("입력 경로가 week05 안의 파일이어야 합니다.")
    return path


def build_trades(rows, window):
    """평가 표본 중 겹치지 않는 30분 거래를 선택한다. 청산과 같은 시각의 신호는 제외한다."""
    if window == "combined":
        return sorted(build_trades(rows, "morning") + build_trades(rows, "evening"),
                      key=lambda trade: trade["entry_time"])
    if window not in WINDOWS:
        raise ProfitabilityError("운용 구간은 morning, evening, combined 중 하나여야 합니다.")
    start, end = WINDOWS[window]
    selected, previous_exit = [], {}
    for row in sorted(rows, key=lambda item: instant(item["decision_kst"])):
        if row.get("split") != "test":
            continue
        decision, entry, exit_at = [instant(row[field]) for field in ("decision_kst", "entry_kst", "exit_kst")]
        if row.get("ticker") != "MGCZ6" or entry != decision or exit_at - entry != timedelta(minutes=30):
            raise ProfitabilityError("평가 표본의 월물·진입 시각·30분 정답이 다릅니다.")
        day = decision.date()
        if entry.date() != day or exit_at.date() != day:
            raise ProfitabilityError("평가 거래가 한국시간 날짜 경계를 넘습니다.")
        if day.weekday() >= 5 or not start <= decision.time().replace(tzinfo=None):
            continue
        if exit_at.time().replace(tzinfo=None) > end:
            continue
        if day in previous_exit and decision <= previous_exit[day]:
            continue
        probability = number(row["xgboost_probability_up"])
        if not 0 <= probability <= 1:
            raise ProfitabilityError("저장 예측 확률이 범위를 벗어났습니다.")
        side = "LONG" if probability >= Decimal("0.5") else "SHORT"
        if int(row["xgboost_prediction"]) != (1 if side == "LONG" else 0):
            raise ProfitabilityError("저장된 예측 방향과 임계값 0.5가 일치하지 않습니다.")
        entry_price, exit_price = number(row["entry_price"]), number(row["exit_price"])
        if min(entry_price, exit_price) <= 0:
            raise ProfitabilityError("가격은 양수여야 합니다.")
        sign = Decimal(1 if side == "LONG" else -1)
        selected.append({"window": window, "date_kst": day.isoformat(),
                         "decision_at": decision, "entry_time": entry, "exit_time": exit_at,
                         "ticker": row["ticker"], "side": side, "quantity": 1,
                         "probability_up": probability, "entry_price": entry_price,
                         "exit_price": exit_price, "gross_pnl_usd": sign * (exit_price - entry_price) * MULTIPLIER})
        previous_exit[day] = exit_at
    return selected


def costed(trade, fee_per_side=2, slippage_ticks=1, actual=False):
    result = dict(trade)
    quantity = number(trade.get("quantity", 1))
    fee, ticks = number(fee_per_side), number(slippage_ticks)
    if fee < 0 or ticks < 0 or quantity <= 0:
        raise ProfitabilityError("수량은 양수, 비용·슬리피지 가정은 0 이상이어야 합니다.")
    result["explicit_fee_usd"] = 2 * fee * quantity
    result["slippage_usd"] = Decimal(0) if actual else 2 * ticks * TICK_VALUE * quantity
    result["net_pnl_usd"] = number(trade["gross_pnl_usd"]) - result["explicit_fee_usd"] - result["slippage_usd"]
    return result


def trade_metrics(trades, fee_per_side=2, slippage_ticks=1, actual=False):
    records = [costed(row, fee_per_side, slippage_ticks, actual) for row in trades]
    total = lambda key: sum((number(row[key]) for row in records), Decimal(0))
    gross, fees, slip, net = [total(key) for key in ("gross_pnl_usd", "explicit_fee_usd", "slippage_usd", "net_pnl_usd")]
    wins = sum(number(row["net_pnl_usd"]) > 0 for row in records)
    losses = sum(number(row["net_pnl_usd"]) < 0 for row in records)
    positive = sum((number(row["net_pnl_usd"]) for row in records if number(row["net_pnl_usd"]) > 0), Decimal(0))
    negative = -sum((number(row["net_pnl_usd"]) for row in records if number(row["net_pnl_usd"]) < 0), Decimal(0))
    equity = peak = drawdown = Decimal(0)
    for row in sorted(records, key=lambda item: instant(item["exit_time"])):
        equity += number(row["net_pnl_usd"])
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
    units = sum((number(row.get("quantity", 1)) for row in records), Decimal(0))
    return {"trades": len(records), "gross_pnl_usd": gross, "explicit_fee_usd": fees,
            "slippage_usd": slip, "net_pnl_usd": net, "net_wins": wins, "net_losses": losses,
            "net_flat": len(records) - wins - losses,
            "net_win_rate_percent": Decimal(100) * wins / len(records) if records else None,
            "average_net_usd": net / len(records) if records else None,
            "profit_factor": positive / negative if negative > 0 else None,
            "closed_trade_max_drawdown_usd": drawdown,
            "break_even_round_trip_total_cost_usd": gross / units if units else None,
            "break_even_fee_per_side_after_slippage_usd": (gross - slip) / (2 * units) if units else None}


def _source_inputs():
    selection_path = ROOT / "models/selected_model.json"
    selected = read_json(selection_path)
    if selected.get("type") != "xgboost" or selected.get("threshold") != 0.5:
        raise ProfitabilityError("선택 모델은 기준 0.5의 XGBoost여야 합니다.")
    run_id = selected["run_id"]
    model_path = resolve(selected["model_path"])
    metadata_path, manifest_path = resolve(selected["metadata_path"]), resolve(selected["manifest_path"])
    metadata, manifest = read_json(metadata_path), read_json(manifest_path)
    if (metadata.get("run_id") != run_id or manifest.get("run_id") != run_id or
            sha(model_path) != selected["model_sha256"] or
            sha(model_path) != manifest["models"]["xgboost"]["sha256"]):
        raise ProfitabilityError("선택 모델과 학습 출처의 해시가 일치하지 않습니다.")
    prediction_path = resolve(f"results/models/{run_id}/predictions.csv")
    result_path = resolve(f"results/models/{run_id}/summary.json")
    summary = read_json(result_path)
    if summary["run"]["fingerprint"] != metadata["fingerprint"]:
        raise ProfitabilityError("저장 예측과 모델 실행 구분이 다릅니다.")
    rows = [row for row in read_csv(prediction_path) if row.get("split") == "test"]
    if len(rows) != summary["run"]["split_rows"]["test"] or len(rows) != 1720:
        raise ProfitabilityError("선택 모델 평가 1,720행과 저장 예측 건수가 다릅니다.")
    expected_dates = set(summary["run"]["dataset_audit"]["split_dates"]["test"])
    dates = {instant(row["decision_kst"]).date().isoformat() for row in rows}
    if dates != expected_dates or len(dates) != 10:
        raise ProfitabilityError("저장된 마지막 10일 평가 구간이 일치하지 않습니다.")
    sources = metadata["configuration"]["sources"]
    source_name = next(name for name in sources if name.endswith("_240days_5min.csv"))
    source_path = resolve(source_name)
    if sha(source_path) != sources[source_name]["sha256"]:
        raise ProfitabilityError("시가 검증에 사용하는 학습 출처 CSV가 변경됐습니다.")
    opens = {(row["ticker"], instant(row["start_utc"])): number(row["open"]) for row in read_csv(source_path)}
    seen = set()
    for row in rows:
        when = instant(row["decision_kst"])
        if when in seen:
            raise ProfitabilityError("평가 예측의 시각이 중복됐습니다.")
        seen.add(when)
        for time_key, price_key in (("entry_kst", "entry_price"), ("exit_kst", "exit_price")):
            if opens.get((row["ticker"], instant(row[time_key]))) != number(row[price_key]):
                raise ProfitabilityError("저장된 예측의 진입·청산 시가가 원자료와 다릅니다.")
    audit = {"run_id": run_id, "model_sha256": sha(model_path), "test_rows": len(rows),
             "test_dates": sorted(dates), "split": "test", "source_prices_verified": True,
             "source_sha256": {str(p.relative_to(ROOT)): sha(p) for p in
                               [selection_path, model_path, metadata_path, manifest_path, prediction_path, source_path]}}
    return rows, audit


def _actual(date):
    path = ROOT / "results/trading/MGCZ26" / date.strftime("%Y%m%d") / "trades.csv"
    if not path.exists():
        return [], {"available": False, "excluded_missing_fill_prices": 0}
    result, skipped, ids = [], 0, set()
    for row in read_csv(path):
        if row["trade_id"] in ids:
            raise ProfitabilityError("실제 거래 기록의 거래 ID가 중복됐습니다.")
        ids.add(row["trade_id"])
        if row.get("symbol") != "MGCZ26" or row.get("side") not in ("LONG", "SHORT"):
            raise ProfitabilityError("실제 체결의 종목·방향이 다릅니다.")
        if not row.get("entry_price") or not row.get("exit_price"):
            skipped += 1
            continue
        entry, exit_price = number(row["entry_price"]), number(row["exit_price"])
        if min(entry, exit_price) <= 0:
            skipped += 1
            continue
        entry_time, exit_at = instant(row["entry_filled_at"]), instant(row["exit_filled_at"])
        if exit_at < entry_time or entry_time.date() != date or exit_at.date() != date:
            raise ProfitabilityError("실제 거래의 체결 날짜·순서가 다릅니다.")
        quantity = int(row["quantity"])
        if quantity != 1:
            raise ProfitabilityError("현재 검증은 MGC 1계약 규칙을 대상으로 합니다.")
        gross = (exit_price - entry) * MULTIPLIER * quantity * (1 if row["side"] == "LONG" else -1)
        if abs(gross - number(row["gross_pnl_usd"])) > Decimal("0.000001"):
            raise ProfitabilityError("실제 거래의 저장 손익과 체결가 재계산이 다릅니다.")
        result.append({"trade_id": row["trade_id"], "window": "actual", "date_kst": date.isoformat(),
                       "entry_time": entry_time, "exit_time": exit_at, "side": row["side"], "quantity": quantity,
                       "entry_price": entry, "exit_price": exit_price, "gross_pnl_usd": gross, "reason": row["reason"]})
    return result, {"available": True, "path": str(path.relative_to(ROOT)), "sha256": sha(path),
                    "excluded_missing_fill_prices": skipped}


def _json_value(value):
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime):
        return value.isoformat()
    raise TypeError(type(value).__name__)


def _write_json(path, value):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False, default=_json_value) + "\n", encoding="utf-8")
    temporary.replace(path)


def _write_csv(path, rows):
    if not rows:
        return
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows({k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in row.items()} for row in rows)
    temporary.replace(path)


def _fmt(value):
    return "해당 없음" if value is None else f"{float(value):,.2f}"


def main(argv=None):
    cli = argparse.ArgumentParser(description="저장 평가 예측·체결의 비용 포함 손익 분석", add_help=False)
    cli.add_argument("-h", "--help", action="help", help="사용 방법 표시")
    cli.add_argument("--date", default="2026-11-19", help="실제 모의 거래 기록 날짜, YYYY-MM-DD")
    cli.add_argument("--fee-per-side", default="2", help="편도 수수료·거래소 등 명시비용 합계의 가정 USD")
    cli.add_argument("--slippage-ticks", default="1", help="과거 시가 백테스트의 편도 추가 슬리피지 틱 수")
    args = cli.parse_args(argv)
    try:
        date = datetime.strptime(args.date, "%Y-%m-%d").date()
        fee, ticks = number(args.fee_per_side), number(args.slippage_ticks)
        if fee < 0 or ticks < 0:
            raise ProfitabilityError("비용 가정은 0 이상이어야 합니다.")
        print("저장 예측·모델 해시와 원자료 시가를 확인합니다.", flush=True)
        rows, audit = _source_inputs()
        groups = {key: build_trades(rows, key) for key in ["morning", "evening", "combined"]}
        historic = {key: trade_metrics(value, fee, ticks) for key, value in groups.items()}
        actual_rows, actual_audit = _actual(date)
        actual_groups = {"all_closed": actual_rows,
                         "time_exit_only": [row for row in actual_rows if row["reason"] == "TIME_EXIT"],
                         "shutdown_exit_only": [row for row in actual_rows if row["reason"] == "PROCESS_SHUTDOWN_EXIT"]}
        actual = {key: trade_metrics(value, fee, 0, True) for key, value in actual_groups.items()}
        sensitivity = []
        fees = sorted({Decimal(1), Decimal(2), Decimal(5), fee})
        slips = sorted({Decimal(0), Decimal(1), Decimal(2), Decimal(3), ticks})
        for key, trades in groups.items():
            for scenario_fee in fees:
                for scenario_ticks in slips:
                    sensitivity.append({"scope": "historical_" + key, "fee_per_side_usd": scenario_fee,
                                        "slippage_ticks_per_side": scenario_ticks,
                                        **trade_metrics(trades, scenario_fee, scenario_ticks)})
        for key, trades in actual_groups.items():
            for scenario_fee in fees:
                sensitivity.append({"scope": "actual_" + key, "fee_per_side_usd": scenario_fee,
                                    "slippage_ticks_per_side": Decimal(0),
                                    **trade_metrics(trades, scenario_fee, 0, True)})
        baseline = {}
        for side in ("LONG", "SHORT"):
            same_schedule = [{**row, "gross_pnl_usd": (row["exit_price"] - row["entry_price"]) * MULTIPLIER *
                              (1 if side == "LONG" else -1)} for row in groups["combined"]]
            baseline["always_" + side.lower()] = trade_metrics(same_schedule, fee, ticks)
        baseline["fair_random_direction_expectation"] = {
            "trades": len(groups["combined"]), "gross_pnl_usd": 0,
            "net_pnl_usd": -historic["combined"]["explicit_fee_usd"] - historic["combined"]["slippage_usd"],
            "note": "같은 거래 시각에서 방향을 독립적으로 50:50 선택하는 이론 기대값이며, 실제 손익이나 유의성 검정 결과가 아니다."}
        notes = [
            "같은 평가 10일을 모델 선택에 반복 사용한 탐색 결과이며, 독립적인 미래 수익성 입증은 아니다.",
            "백테스트는 평가 split만 사용하며, 오전·야간 각 구간마다 최초 유효 신호 후 30분 보유하고 청산보다 뒤의 새 신호로 재진입한다.",
            "과거 진입·청산은 다음 봉 시가를 사용한다. 실시간 조회·발주 지연과 부분 체결은 재현하지 않는다.",
            "편도 명시비용은 수수료·거래소·청산 등 비용 합계의 가정이다. 계좌 실제 수수료나 공식 확정 단가가 아니다.",
            "NH 공식 공개표의 E-micro USD 2 표시는 참고이며 편도·왕복 및 개별 계좌 적용·거래소비용 포함 여부를 확정하지 못했다.",
            "과거 시가 손익에는 스프레드·슬리피지를 편도 가정 틱으로 불리하게 추가 차감한다. 실제 체결 손익에는 이미 반영돼 추가 차감하지 않는다.",
            "닫힌 거래 누적 손익의 최대 낙폭이며 보유 중 평가손익·증거금·강제청산·환전비용·세금은 계산하지 않는다.",
            "실시간 NH 지표와 Massive 과거 지표의 공급자·준비 이력 차이가 있어 과거 예측과 실시간 결과가 일치하지 않을 수 있다.",
            "profit_factor는 순손실 합계가 0이면 null이다. 시간대는 거래량 근거로 정한 기존 구간을 사용하며 이번 손익으로 최적화하지 않았다."]
        summary = {"date": date.isoformat(), "audit": audit, "actual_source": actual_audit,
                   "assumptions": {"fee_per_side_usd": fee, "historical_slippage_ticks_per_side": ticks,
                                   "tick_value_usd": TICK_VALUE, "quantity": 1, "fee_is_assumed": True,
                                   "actual_fill_additional_slippage": 0,
                                   "official_fee_reference": "https://www.futures.co.kr/content/Getcontent.do?content=3000167"},
                   "historical": historic, "actual": actual, "actual_trades": actual_rows,
                   "same_schedule_baselines": baseline, "notes": notes}
        destination = ROOT / "results/profitability" / date.strftime("%Y%m%d")
        destination.mkdir(parents=True, exist_ok=True)
        _write_json(destination / "summary.json", summary)
        backtest_rows = [costed(row, fee, ticks) for key in ("morning", "evening") for row in groups[key]]
        _write_csv(destination / "backtest_trades.csv", sorted(backtest_rows, key=lambda row: row["entry_time"]))
        _write_csv(destination / "cost_sensitivity.csv", sensitivity)
        daily = []
        for key, trades in groups.items():
            for day in audit["test_dates"]:
                daily.append({"window": key, "date_kst": day,
                              **trade_metrics([row for row in trades if row["date_kst"] == day], fee, ticks)})
        _write_csv(destination / "daily_metrics.csv", daily)
        lines = ["# MGC 비용 포함 손익 점검", "", f"실제 모의 기록: {date.isoformat()} / 과거 평가: {audit['test_dates'][0]}~{audit['test_dates'][-1]} 10일.",
                 "", "## 비용 가정", "",
                 f"편도 명시비용 합계를 ${_fmt(fee)}로 가정한다. 과거 시가에는 편도 {ticks}틱(${_fmt(ticks*TICK_VALUE)})의 추가 체결 불리함을 반영한다.",
                 f"과거 왕복 총 비용 가정은 ${_fmt(2*fee+2*ticks*TICK_VALUE)}다. 실제 체결 기록에는 왕복 명시비용 ${_fmt(2*fee)}만 차감한다.",
                 "실제 계좌 비용은 확인되지 않았다. [NH 공식 공개 수수료표](https://www.futures.co.kr/content/Getcontent.do?content=3000167)의 E-micro USD 2는 참고 값이다.",
                 "", "## 마지막 10일의 비중첩 거래", "", "| 구간 | 거래 수 | 비용 전 손익 | 명시비용 | 슬리피지 | 순손익 | 순이익 거래 비율 | 닫힌 거래 최대 낙폭 |", "|---|---:|---:|---:|---:|---:|---:|---:|"]
        for key, result in historic.items():
            lines.append(f"| {LABELS[key]} | {result['trades']} | ${_fmt(result['gross_pnl_usd'])} | ${_fmt(result['explicit_fee_usd'])} | ${_fmt(result['slippage_usd'])} | ${_fmt(result['net_pnl_usd'])} | {_fmt(result['net_win_rate_percent'])}% | ${_fmt(result['closed_trade_max_drawdown_usd'])} |")
        combined = historic["combined"]
        lines += ["", f"손익분기 왕복 총 비용은 계약당 ${_fmt(combined['break_even_round_trip_total_cost_usd'])}다. 편도 {ticks}틱 슬리피지를 적용한 뒤 명시비용의 손익분기는 편도 ${_fmt(combined['break_even_fee_per_side_after_slippage_usd'])}다.",
                  "", "## 실제 모의 체결", "", "| 구분 | 왕복 거래 | 비용 전 손익 | 가정 명시비용 | 비용 차감 손익 |", "|---|---:|---:|---:|---:|"]
        for key, label in [("all_closed", "종료 거래 전체"), ("time_exit_only", "정상 30분 청산"), ("shutdown_exit_only", "중단 청산")]:
            result = actual[key]
            lines.append(f"| {label} | {result['trades']} | ${_fmt(result['gross_pnl_usd'])} | ${_fmt(result['explicit_fee_usd'])} | ${_fmt(result['net_pnl_usd'])} |")
        lines += ["", "## 같은 진입 시각의 보조 비교", "", "| 방향 선택 | 비용 전 손익 | 비용 차감 손익 |", "|---|---:|---:|"]
        for key, label in [("always_long", "항상 매수"), ("always_short", "항상 매도"), ("fair_random_direction_expectation", "50:50 독립 무작위 방향의 이론 기대값")]:
            result = baseline[key]
            lines.append(f"| {label} | ${_fmt(result['gross_pnl_usd'])} | ${_fmt(result['net_pnl_usd'])} |")
        lines += ["", "## 비용 민감도 — 오전·야간 합산", "", "| 편도 명시비용 | 편도 슬리피지 | 왕복 총 비용 | 순손익 |", "|---|---:|---:|---:|"]
        for row in sensitivity:
            if row["scope"] == "historical_combined":
                lines.append(f"| ${_fmt(row['fee_per_side_usd'])} | {row['slippage_ticks_per_side']}틱 | ${_fmt(2*row['fee_per_side_usd']+2*row['slippage_ticks_per_side']*TICK_VALUE)} | ${_fmt(row['net_pnl_usd'])} |")
        lines += ["", "## 해석 범위", ""] + ["- " + note for note in notes]
        lines += ["", "## 재실행", "", "```powershell", f"python week05/run.py --analyze-profitability --date {date.isoformat()} --fee-per-side {fee} --slippage-ticks {ticks}", "```", "", "입력 출처·해시는 summary.json, 개별 거래는 backtest_trades.csv, 일별 결과는 daily_metrics.csv, 비용 가정별 결과는 cost_sensitivity.csv에 저장한다."]
        (destination / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(json.dumps({"status": "PROFITABILITY_COMPLETE", "historical_combined": historic["combined"],
                          "actual_all_closed": actual["all_closed"], "report": str(destination / "report.md")},
                         ensure_ascii=False, default=_json_value), flush=True)
        return 0
    except (OSError, ValueError, KeyError, StopIteration) as exc:
        print(json.dumps({"status": "PROFITABILITY_FAILED", "detail": str(exc)}, ensure_ascii=False), flush=True)
        return 1
