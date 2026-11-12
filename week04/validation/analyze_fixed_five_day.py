"""과거 하루를 직전 5거래일 고정 Z 기준으로 분석한다. 외부 호출은 없다."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, datetime, timedelta
import hashlib
import json
import math
from pathlib import Path
import sys
from uuid import uuid4

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE.parent))
sys.path.insert(0, str(BASE / "trading" / "Opportunity Engine"))

from week04.validation.analyze_trading_windows import (
    AnalysisDataError, AnalysisWaiting, MAX_JSON_BYTES, MAX_LOG_ROWS,
    _bar, _read_config, _unique, previous_sessions, read_json,
    simulate_excursions, z_observations,
)
from opportunity.calibration import _calculate
from opportunity.models import KST, parse_time
from opportunity.session_calendar import CALENDAR_VERSION, is_session

SOURCE = "NH_DOMESTIC_DEMO_REST"


def _day(value):
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value:
            raise ValueError
        return parsed
    except (ValueError, TypeError):
        raise AnalysisDataError("invalid_iso_date") from None


def _positive_number(value):
    try:
        result = float(value)
    except (ValueError, TypeError, OverflowError):
        raise AnalysisDataError("invalid_positive_price_or_multiplier") from None
    if isinstance(value, bool) or not math.isfinite(result) or result <= 0:
        raise AnalysisDataError("invalid_positive_price_or_multiplier")
    return result


def _evaluation_day(day, config, now):
    if not isinstance(day, date) or isinstance(day, datetime):
        raise AnalysisDataError("evaluation_date_required")
    try:
        valid = is_session(day)
    except ValueError:
        raise AnalysisDataError("unverified_evaluation_calendar") from None
    if day >= now.date() or not valid:
        raise AnalysisDataError("evaluation_day_must_be_a_past_session")
    if (config.bar_seconds != 60 or config.stock.symbol == config.index.symbol
            or not config.stock.contract_month or config.stock.contract_month != config.index.contract_month
            or not config.stock.expiry_date or config.stock.expiry_date != config.index.expiry_date
            or _day(config.stock.expiry_date) <= day):
        raise AnalysisDataError("invalid_pair_contract_or_bar_interval")


def _daily_identity(report, config):
    if (report.get("mode") != "domestic_demo_stock_comparison" or report.get("source") != SOURCE
            or report.get("status") != "success" or report.get("contract_series") != "same_month_without_roll"):
        raise AnalysisDataError("daily_report_source_or_status_mismatch")
    stocks = report.get("stocks")
    if not isinstance(stocks, list):
        raise AnalysisDataError("daily_contract_metadata_missing")
    selected = [leg for leg in stocks if isinstance(leg, dict) and leg.get("symbol") == config.stock.symbol]
    index = report.get("index")
    if len(selected) != 1 or not isinstance(index, dict):
        raise AnalysisDataError("daily_contract_metadata_missing")
    for metadata, configured, multiplier_key in (
            (selected[0], config.stock, "master_multiplier"), (index, config.index, "multiplier")):
        if any(metadata.get(key) != getattr(configured, key) for key in ("symbol", "contract_month", "expiry_date")):
            raise AnalysisDataError("daily_contract_mismatch")
        if not math.isclose(_positive_number(metadata.get(multiplier_key)), configured.multiplier, rel_tol=1e-12):
            raise AnalysisDataError("daily_contract_multiplier_mismatch")
        quote = report.get("quotes", {}).get(configured.symbol, {})
        if not isinstance(quote, dict) or quote.get("identity_verified") is not True:
            raise AnalysisDataError("daily_contract_identity_not_verified")


def reconstruct_beta(report, config, evaluation_day, now):
    """평가일 이전 연속 21개 완료 종가로 20개 수익률을 다시 만든다."""
    now = parse_time(now).astimezone(KST)
    _evaluation_day(evaluation_day, config, now)
    _daily_identity(report, config)
    try:
        as_of = parse_time(report["as_of"]).astimezone(KST)
        completed = parse_time(report["completed_at"]).astimezone(KST)
    except (KeyError, ValueError, TypeError):
        raise AnalysisDataError("invalid_daily_collection_time") from None
    if not as_of <= completed <= now:
        raise AnalysisDataError("future_daily_collection_time")
    required = previous_sessions(evaluation_day, 21)
    wanted = set(required)
    raw = report.get("raw_daily_rows")
    if not isinstance(raw, dict):
        raise AnalysisWaiting("raw_daily_rows_not_available")
    legs = []
    excluded = {}
    for symbol in (config.stock.symbol, config.index.symbol):
        data = raw.get(symbol)
        if not isinstance(data, list):
            raise AnalysisWaiting("raw_daily_leg_not_available")
        if len(data) > MAX_LOG_ROWS:
            raise AnalysisDataError("daily_row_limit")
        chosen, excluded[symbol] = {}, 0
        for row in data:
            if not isinstance(row, dict):
                raise AnalysisDataError("invalid_daily_row")
            stamp = _day(row.get("date"))
            # 평가일 이후 가격은 숫자 검증과 표본 선택 모두에 사용하지 않는다.
            if stamp >= evaluation_day:
                excluded[symbol] += 1
                continue
            if stamp not in wanted:
                continue
            if row.get("symbol") != symbol:
                raise AnalysisDataError("daily_row_symbol_mismatch")
            close, volume = _positive_number(row.get("close")), row.get("volume")
            if type(volume) is not int or volume <= 0:
                raise AnalysisWaiting("daily_positive_volume_required")
            if stamp in chosen and chosen[stamp] != (close, volume):
                raise AnalysisDataError("conflicting_daily_close")
            chosen[stamp] = close, volume
        if set(chosen) != wanted:
            raise AnalysisWaiting("twenty_one_contiguous_daily_closes_required")
        legs.append(chosen)
    returns = [{"before": a.isoformat(), "after": b.isoformat(),
                "stock_return": legs[0][b][0] / legs[0][a][0] - 1,
                "index_return": legs[1][b][0] / legs[1][a][0] - 1}
               for a, b in zip(required, required[1:])]
    try:
        fit = _calculate(returns)
    except (ValueError, TypeError, ArithmeticError):
        raise AnalysisDataError("daily_beta_reconstruction_failed") from None
    if fit["beta"] <= 0:
        raise AnalysisDataError("nonpositive_reconstructed_beta")
    if fit["r_squared"] < config.min_r_squared:
        raise AnalysisWaiting("reconstructed_beta_below_minimum_r_squared")
    return {**fit, "window": 20, "close_count": 21, "returns": returns,
        "calendar_version": CALENDAR_VERSION, "calendar_continuity_verified": True,
        "source_report_as_of": as_of.isoformat(), "source_report_completed_at": completed.isoformat(),
        "cutoff_exclusive": evaluation_day.isoformat(), "evaluation_day_and_future_rows_excluded": excluded,
        "calibration_basis": "reconstructed_from_later_collected_history", "point_in_time_verified": False,
        "minimum_r_squared": config.min_r_squared, "minimum_r_squared_passed": True}


def load_bars(directory, config, evaluation_day, now, *, allow_partial=False):
    directory = Path(directory)
    manifest = read_json(directory / "manifest.json")
    expected = {"stock": config.stock.symbol, "index": config.index.symbol}
    if (manifest.get("schema") != "domestic_bar_research_v1" or manifest.get("symbols") != expected
            or manifest.get("contract_month") != config.stock.contract_month):
        raise AnalysisDataError("research_contract_or_schema_mismatch")
    if manifest.get("evaluation_date") != evaluation_day.isoformat():
        raise AnalysisDataError("research_evaluation_date_mismatch")
    sessions = [day.isoformat() for day in previous_sessions(evaluation_day)]
    if manifest.get("training_sessions") != sessions:
        raise AnalysisDataError("five_completed_sessions_mismatch")
    partial = manifest.get("status") == "partial"
    if manifest.get("reason") == "collection_setup_failed":
        raise AnalysisDataError("research_collection_setup_failed")
    if manifest.get("status") != "collected" and not (allow_partial and partial):
        raise AnalysisWaiting("five_sessions_not_collected")
    try:
        as_of = parse_time(manifest["as_of"]).astimezone(KST)
    except (KeyError, ValueError, TypeError):
        raise AnalysisDataError("invalid_research_time") from None
    if as_of > now:
        raise AnalysisDataError("future_research_collection_time")
    if manifest.get("bars_file") != "bars.jsonl":
        raise AnalysisDataError("research_bars_path_not_allowed")
    path = directory / "bars.jsonl"
    if not path.is_file():
        raise AnalysisWaiting("research_bars_not_available")
    with path.open("rb") as stream:
        raw = stream.read(MAX_JSON_BYTES + 1)
    if len(raw) > MAX_JSON_BYTES:
        raise AnalysisDataError("research_bars_size_limit")
    if hashlib.sha256(raw).hexdigest() != manifest.get("bars_sha256"):
        raise AnalysisDataError("research_bars_hash_mismatch")
    if raw and not raw.endswith(b"\n"):
        raise AnalysisDataError("research_bars_incomplete")
    bars = []
    for line in raw.splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line.decode("utf-8-sig"))
            item = _bar(row["bar_end"], row["stock_close"], row["index_close"], row["stock_volume"], row["index_volume"])
        except (ValueError, TypeError, KeyError, UnicodeError):
            raise AnalysisDataError("invalid_research_bar") from None
        if (row.get("session_date") != item.end.date().isoformat() or item.end > as_of
                or row.get("session_date") not in sessions + [evaluation_day.isoformat()]):
            raise AnalysisDataError("research_bar_outside_selected_sessions")
        bars.append(item)
        if len(bars) > MAX_LOG_ROWS:
            raise AnalysisDataError("research_row_limit")
    bars, duplicates = _unique(bars)
    training = [bar for bar in bars if bar.end.date() < evaluation_day]
    evaluation = [bar for bar in bars if bar.end.date() == evaluation_day]
    counts = Counter(bar.end.date().isoformat() for bar in training)
    if sorted(counts) != sessions:
        raise AnalysisWaiting("five_sessions_have_missing_bars")
    if len(training) < 60:
        raise AnalysisWaiting("insufficient_training_bars")
    if not evaluation:
        raise AnalysisWaiting("evaluation_session_bars_not_available")
    quality = {"collection_status": manifest["status"], "partial_collection_used": partial,
        "manifest_as_of": as_of.isoformat(), "training_sessions": sessions,
        "training_bars": len(training), "bars_per_training_session": dict(counts),
        "evaluation_bars": len(evaluation), "duplicate_bars": duplicates, "hash_verified": True,
        "time_label": manifest.get("time_label"), "minute_semantics_verified": False,
        "complete_sessions_verified": False, "live_execution_verified": False,
        "warnings": ["minute_semantics_and_full_session_coverage_unverified", "point_in_time_unverified"] +
            (["partial_collection_explicitly_allowed_provisional_research_only"] if partial else []) +
            (["sparse_five_session_sample"] if len(training) < 300 else [])}
    for key in ("pagination_incomplete_days", "pagination_incomplete_details"):
        quality[key] = manifest.get(key, [])
    quality["session_quality"] = [{key: day[key] for key in (
        "date", "common_bars", "common_positive_bars", "pagination_complete", "unpaired_bars",
        "zero_volume_common_bars", "missing_minute_slots_between_first_last") if key in day}
        for day in manifest.get("days", []) if isinstance(day, dict)]
    quality["training_observation_gaps"] = sum(
        a.end.date() == b.end.date() and (b.end-a.end).total_seconds() != 60 for a, b in zip(training, training[1:]))
    return training, evaluation, quality


def analyze(data_dir, daily_report_path, config, evaluation_day, now, *, allow_partial=False):
    now = parse_time(now).astimezone(KST)
    _evaluation_day(evaluation_day, config, now)
    training, evaluation, quality = load_bars(data_dir, config, evaluation_day, now, allow_partial=allow_partial)
    daily = reconstruct_beta(read_json(daily_report_path), config, evaluation_day, now)
    observations = z_observations(evaluation, training, daily["beta"], reference=training[0])
    if any(row["z_score"] is None for row in observations):
        raise AnalysisDataError("zero_fixed_spread_variance")
    first = observations[0]
    rules = {key: getattr(config, key) for key in (
        "entry_z", "exit_z", "stop_z", "rearm_z", "cooldown_seconds", "max_holding_seconds",
        "entry_start", "entry_cutoff", "flatten_time")}
    return {"status": "analyzed_provisional", "success": True, "provisional": True,
        "analysis_kind": "fixed_five_session_price_only", "evaluation_date": evaluation_day.isoformat(),
        "analyzed_at": now.isoformat(), "source": SOURCE,
        "symbols": {"stock": config.stock.symbol, "index": config.index.symbol},
        "contract_month": config.stock.contract_month, "daily_beta": daily,
        "source_daily_report": str(Path(daily_report_path).resolve()),
        "source_daily_report_as_of": daily["source_report_as_of"], "data_directory": str(Path(data_dir).resolve()),
        "calibration_basis": "reconstructed_from_later_collected_history", "point_in_time_verified": False,
        "model": {"beta": daily["beta"], "mean": first["baseline_mean"], "std": first["baseline_std"],
            "samples": first["baseline_samples"], "reference_time": first["reference_time"],
            "reference_stock": first["reference_stock"], "reference_index": first["reference_index"],
            "reference_basis": "first_training_bar", "frozen_for_entire_evaluation_session": True},
        "rules": rules, "data_quality": quality,
        "fixed_five_day": {"evaluated_bars": len(observations),
            "first_bar_end": observations[0]["bar_end"], "last_bar_end": observations[-1]["bar_end"],
            "entry_band_bars": sum(config.entry_z <= abs(row["z_score"]) < config.stop_z for row in observations),
            "outside_stop_band_bars": sum(abs(row["z_score"]) >= config.stop_z for row in observations),
            "z_only": simulate_excursions(observations, config), "observations": observations},
        "orders_sent": 0, "llm_calls": 0, "broker_calls": 0, "execution_allowed": False,
        "live_configuration_changed": False, "pnl_calculated": False,
        "not_verified": ["point_in_time_information_availability", "full_session_coverage", "minute_semantics",
            "llm_approvals", "quotes_and_executable_z", "account_and_order_checks", "fills_and_pnl"],
        "notice": "나중에 수집한 과거 가격으로 베타를 재구성한 잠정 회고 분석입니다. 종가 기준 신호·가격 복귀 사건이며 실제 거래 횟수·체결·수익률을 뜻하지 않습니다."}


def find_data(config, evaluation_day):
    found = []
    for directory in (BASE / "results").glob("five_day_bars_*"):
        try:
            manifest = read_json(directory / "manifest.json")
            stamp = parse_time(manifest["as_of"])
        except (AnalysisDataError, AnalysisWaiting, OSError, ValueError, TypeError, KeyError):
            continue
        if (manifest.get("symbols") == {"stock": config.stock.symbol, "index": config.index.symbol}
                and manifest.get("contract_month") == config.stock.contract_month
                and manifest.get("evaluation_date") == evaluation_day.isoformat()):
            found.append((stamp, directory))
    if not found:
        raise AnalysisWaiting("matching_historical_five_day_download_not_available")
    return max(found, key=lambda item: item[0])[1]


def find_daily_report(config):
    root = BASE / "trading" / "Opportunity Engine" / "results"
    found = []
    for name in ("daily_calibration_report.json", "stock_comparison_report.json"):
        for path in root.glob("*/" + name):
            try:
                report = read_json(path)
                _daily_identity(report, config)
                found.append((parse_time(report["completed_at"]), path))
            except (AnalysisDataError, AnalysisWaiting, OSError, ValueError, TypeError, KeyError):
                continue
    if not found:
        raise AnalysisWaiting("matching_raw_daily_report_not_available")
    return max(found, key=lambda item: item[0])[1]


def main(argv=None):
    parser = argparse.ArgumentParser(description="과거 하루의 직전 5거래일 고정 Z 분석. API·LLM·주문 없음")
    parser.add_argument("--evaluation-date", required=True, help="분석할 과거 KRX 거래일 YYYY-MM-DD")
    parser.add_argument("--data", help="지정 평가일을 수집한 폴더. 생략하면 최신 일치 자료")
    parser.add_argument("--daily-report", help="원 일봉 자료가 있는 비교 보고서. 생략하면 최신 일치 보고서")
    parser.add_argument("--allow-partial", action="store_true", help="5거래일 모두 있는 부분 수집을 잠정 연구에 허용")
    parser.add_argument("--config", default=str(BASE / "trading" / "Opportunity Engine" / "config.local.json"))
    parser.add_argument("--output", help="새 결과 폴더")
    args = parser.parse_args(argv)
    now = datetime.now(KST)
    output = Path(args.output).resolve() if args.output else BASE / "results" / (
        "fixed_five_day_" + args.evaluation_date.replace("-", "") + "_" + now.strftime("%m%d_%H%M%S_") + uuid4().hex[:6])
    try:
        output.mkdir(parents=True, exist_ok=False)
    except OSError as exc:
        print(json.dumps({"success": False, "reason": "new_output_directory_required", "error_type": type(exc).__name__}))
        return 2
    try:
        evaluation_day = _day(args.evaluation_date)
        config = _read_config(args.config)
        _evaluation_day(evaluation_day, config, now)
        data = Path(args.data) if args.data else find_data(config, evaluation_day)
        daily = Path(args.daily_report) if args.daily_report else find_daily_report(config)
        report = analyze(data, daily, config, evaluation_day, datetime.now(KST), allow_partial=args.allow_partial)
    except (AnalysisWaiting, AnalysisDataError) as exc:
        report = {"success": False, "status": "waiting" if isinstance(exc, AnalysisWaiting) else "invalid_data",
            "reason": str(exc), "orders_sent": 0, "llm_calls": 0, "broker_calls": 0, "execution_allowed": False}
    except Exception as exc:
        report = {"success": False, "status": "failed", "reason": "fixed_five_day_analysis_failed",
            "error_type": type(exc).__name__, "orders_sent": 0, "llm_calls": 0, "broker_calls": 0, "execution_allowed": False}
    report["output"] = str(output)
    try:
        (output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as exc:
        print(json.dumps({"success": False, "reason": "analysis_report_write_failed", "error_type": type(exc).__name__}))
        return 2
    compact = {key: report.get(key) for key in (
        "status", "success", "reason", "provisional", "evaluation_date", "output", "orders_sent", "llm_calls")}
    if report.get("fixed_five_day"):
        window = report["fixed_five_day"]
        compact.update(evaluated_bars=window["evaluated_bars"], entry_band_bars=window["entry_band_bars"],
            price_only_entries=window["z_only"]["price_only_entries"],
            price_only_completed=window["z_only"]["price_only_completed"], outcomes=window["z_only"]["outcomes"])
    print(json.dumps(compact, ensure_ascii=False), flush=True)
    return 0 if report.get("success") else 1


if __name__ == "__main__":
    raise SystemExit(main())
