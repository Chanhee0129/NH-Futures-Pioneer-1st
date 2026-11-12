"""운용 로그와 수집 분봉으로 Z 기준을 비교한다. API·LLM·주문을 호출하지 않는다."""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, time as daytime, timedelta
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import time
from uuid import uuid4

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE.parent))
sys.path.insert(0, str(BASE / "trading" / "Opportunity Engine"))

from opportunity.calibration import validate_daily_calibration
from opportunity.models import EngineConfig, KST, PairSnapshot, parse_time
from opportunity.session_calendar import previous_completed_session
from opportunity.statistics import describe, spread_value

MAX_JSON_BYTES = 32 * 1024 * 1024
MAX_LOG_BYTES = 512 * 1024 * 1024
MAX_LOG_ROWS = 1_000_000


class AnalysisWaiting(ValueError):
    """새 자료가 저장되면 다시 검사할 수 있는 준비 상태."""


class AnalysisDataError(ValueError):
    """원본을 임의 수정하거나 무시하면 안 되는 입력 오류."""


@dataclass(frozen=True)
class Bar:
    end: datetime
    stock: float
    index: float
    stock_volume: int
    index_volume: int

    def prices(self):
        return self.stock, self.index, self.stock_volume, self.index_volume


def read_json(path):
    path = Path(path)
    if not path.is_file():
        raise AnalysisWaiting("required_file_not_available")
    with path.open("rb") as stream:
        raw = stream.read(MAX_JSON_BYTES + 1)
    if len(raw) > MAX_JSON_BYTES:
        raise AnalysisDataError("json_size_limit")
    try:
        value = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeError, ValueError):
        raise AnalysisDataError("invalid_json_file") from None
    if not isinstance(value, dict):
        raise AnalysisDataError("json_object_required")
    return value


def read_jsonl_snapshot(path, *, max_bytes=MAX_LOG_BYTES):
    """읽기 시작 시 EOF를 고정하고 미완성 마지막 줄만 제외한다."""
    path = Path(path)
    if not path.is_file():
        return [], {"rows": 0, "bytes": 0, "incomplete_last_line": False}
    rows = []
    with path.open("rb") as stream:
        limit = stream.seek(0, 2)
        if limit > max_bytes:
            raise AnalysisDataError("jsonl_size_limit")
        stream.seek(0)
        incomplete = False
        while stream.tell() < limit:
            raw = stream.readline(limit - stream.tell())
            if not raw.endswith(b"\n"):
                incomplete = bool(raw.strip())
                break
            if not raw.strip():
                continue
            try:
                value = json.loads(raw.decode("utf-8-sig"))
            except (ValueError, UnicodeError):
                raise AnalysisDataError("invalid_complete_jsonl_record") from None
            if not isinstance(value, dict):
                raise AnalysisDataError("jsonl_object_required")
            rows.append(value)
            if len(rows) > MAX_LOG_ROWS:
                raise AnalysisDataError("jsonl_row_limit")
    return rows, {"rows": len(rows), "bytes": limit, "incomplete_last_line": incomplete}


def previous_sessions(day, count=5):
    sessions = []
    for _ in range(count):
        day = previous_completed_session(day)
        sessions.append(day)
    return list(reversed(sessions))


def _bar(stamp, stock, index, stock_volume, index_volume):
    try:
        stamp = parse_time(stamp).astimezone(KST)
        if stamp.second or stamp.microsecond or not daytime(9, 1) <= stamp.time() <= daytime(15, 45):
            raise ValueError()
        values = (stock, index, stock_volume, index_volume)
        if any(isinstance(value, bool) for value in values):
            raise ValueError()
        stock, index, a, b = map(float, values)
        if not all(math.isfinite(value) and value > 0 for value in (stock, index, a, b)):
            raise ValueError()
        if a != int(a) or b != int(b):
            raise ValueError()
        return Bar(stamp, stock, index, int(a), int(b))
    except (TypeError, ValueError, OverflowError):
        raise AnalysisDataError("invalid_paired_bar") from None


def _unique(rows):
    chosen, duplicates = {}, 0
    for row in rows:
        prior = chosen.get(row.end)
        if prior is not None:
            if prior.prices() != row.prices():
                raise AnalysisDataError("conflicting_completed_bar")
            duplicates += 1
        else:
            chosen[row.end] = row
    return [chosen[key] for key in sorted(chosen)], duplicates


def load_research(directory, config, now, *, allow_partial=False):
    directory = Path(directory)
    manifest = read_json(directory / "manifest.json")
    expected = {"stock": config.stock.symbol, "index": config.index.symbol}
    if (manifest.get("schema") != "domestic_bar_research_v1"
            or manifest.get("symbols") != expected
            or manifest.get("contract_month") != config.stock.contract_month):
        raise AnalysisDataError("research_contract_or_schema_mismatch")
    if config.stock.contract_month != config.index.contract_month:
        raise AnalysisDataError("pair_contract_month_mismatch")
    wanted = [day.isoformat() for day in previous_sessions(now.date())]
    if manifest.get("training_sessions") != wanted:
        raise AnalysisDataError("five_completed_sessions_mismatch")
    collection_status = manifest.get("status")
    if manifest.get("reason") == "collection_setup_failed":
        raise AnalysisDataError("research_collection_setup_failed")
    partial_used = collection_status == "partial" and allow_partial
    if collection_status != "collected" and not partial_used:
        raise AnalysisWaiting("five_sessions_not_collected")
    try:
        as_of = parse_time(manifest["as_of"]).astimezone(KST)
    except (KeyError, TypeError, ValueError):
        raise AnalysisDataError("invalid_research_time") from None
    if as_of > now or as_of.date() != now.date():
        raise AnalysisDataError("research_date_or_future_mismatch")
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
    records = []
    for line in raw.splitlines():
        if not line.strip():
            continue
        try:
            value = json.loads(line.decode("utf-8-sig"))
        except (ValueError, UnicodeError):
            raise AnalysisDataError("invalid_complete_jsonl_record") from None
        if not isinstance(value, dict):
            raise AnalysisDataError("jsonl_object_required")
        records.append(value)
        if len(records) > MAX_LOG_ROWS:
            raise AnalysisDataError("jsonl_row_limit")
    bars = []
    for row in records:
        try:
            item = _bar(row["bar_end"], row["stock_close"], row["index_close"],
                        row["stock_volume"], row["index_volume"])
        except KeyError:
            raise AnalysisDataError("research_bar_fields_missing") from None
        if row.get("session_date") != item.end.date().isoformat():
            raise AnalysisDataError("research_bar_session_mismatch")
        if item.end > as_of or item.end.date().isoformat() not in wanted + [now.date().isoformat()]:
            raise AnalysisDataError("research_bar_outside_selected_sessions")
        bars.append(item)
    bars, duplicates = _unique(bars)
    training = [bar for bar in bars if bar.end.date() < now.date()]
    if sorted({bar.end.date().isoformat() for bar in training}) != wanted:
        raise AnalysisWaiting("five_sessions_have_missing_bars")
    if len(training) < max(60, config.baseline_window):
        raise AnalysisWaiting("insufficient_training_bars")
    quality_fields = ("date", "common_bars", "common_positive_bars", "pagination_complete",
                      "coverage_verified", "unpaired_bars", "zero_volume_common_bars",
                      "missing_minute_slots_between_first_last")
    leg_fields = ("status", "pages", "valid_rows", "positive_volume_rows", "zero_volume_rows",
                  "duplicate_rows", "conflicting_rows", "pagination_complete", "coverage_verified",
                  "reason", "stop_reason")
    quality = []
    for day in manifest.get("days", []):
        if not isinstance(day, dict):
            raise AnalysisDataError("invalid_day_quality_record")
        detail = {key: day[key] for key in quality_fields if key in day}
        for role in ("stock", "index"):
            leg = day.get(role, {})
            if isinstance(leg, dict):
                detail[role] = {key: leg[key] for key in leg_fields if key in leg}
        quality.append(detail)
    incomplete_details = []
    for day in manifest.get("pagination_incomplete_details", []):
        if not isinstance(day, dict) or not isinstance(day.get("legs", {}), dict):
            raise AnalysisDataError("invalid_pagination_quality_record")
        detail = {"date": day.get("date"), "legs": {}}
        for role in ("stock", "index"):
            leg = day.get("legs", {}).get(role)
            if isinstance(leg, dict):
                detail["legs"][role] = {key: leg[key] for key in ("status", "pages", "reason") if key in leg}
        incomplete_details.append(detail)
    return training, [bar for bar in bars if bar.end.date() == now.date()], {
        "directory": str(directory.resolve()), "manifest_as_of": as_of.isoformat(),
        "collection_status": collection_status, "partial_collection_used": partial_used,
        "pagination_incomplete_days": manifest.get("pagination_incomplete_days", []),
        "pagination_incomplete_details": incomplete_details,
        "time_label": manifest.get("time_label"), "hash_verified": True,
        "training_sessions": wanted, "training_bars": len(training),
        "bars_per_training_session": dict(Counter(bar.end.date().isoformat() for bar in training)),
        "complete_sessions_verified": manifest.get("complete_sessions_verified") is True,
        "session_quality": quality,
        "warnings": ["coverage_and_minute_semantics_not_verified"] +
                    (["partial_collection_explicitly_allowed_provisional_research_only"] if partial_used else []) +
                    (["sparse_five_session_sample"] if len(training) < 5 * 60 else []),
        "minute_semantics_verified": False, "duplicate_bars": duplicates,
        "live_execution_verified": False,
    }


def _config_identity(config):
    return (config.stock.symbol, config.index.symbol, config.stock.contract_month,
            config.index.contract_month, config.stock.expiry_date, config.index.expiry_date)


def _read_config(path):
    try:
        return EngineConfig.from_dict(read_json(path))
    except AnalysisWaiting:
        raise
    except (TypeError, ValueError):
        raise AnalysisDataError("invalid_engine_configuration") from None


def read_run_snapshots(directory):
    """평가 시각을 기록하기 전에 각 로그의 읽기 범위를 고정한다."""
    directory = Path(directory)
    return {name: read_jsonl_snapshot(directory / (name + ".jsonl"))
            for name in ("observations", "warmup_history", "events")}


def load_run(directory, selected, now, *, run_snapshots=None):
    directory = Path(directory)
    runtime = directory / "runtime_config.json"
    settings = runtime if runtime.is_file() else directory / "settings_used.json"
    config = _read_config(settings)
    if _config_identity(config) != _config_identity(selected):
        raise AnalysisDataError("run_contract_mismatch")
    calibration = config.beta_calibration
    if not isinstance(calibration, dict):
        raise AnalysisWaiting("daily_beta_not_ready")
    if calibration.get("window") != 20:
        raise AnalysisDataError("daily_beta_window_is_not_twenty")
    try:
        fit = validate_daily_calibration(calibration, config, now)
    except (TypeError, ValueError, KeyError):
        raise AnalysisDataError("invalid_or_stale_daily_beta") from None
    if fit["beta"] <= 0:
        raise AnalysisDataError("nonpositive_daily_beta")
    snapshots = read_run_snapshots(directory) if run_snapshots is None else run_snapshots
    observations, observed_read = snapshots["observations"]
    warmup, warmup_read = snapshots["warmup_history"]

    def convert(records, today):
        bars = []
        for row in records:
            try:
                pair = PairSnapshot.from_dict(row)
            except (TypeError, ValueError, KeyError):
                raise AnalysisDataError("invalid_run_snapshot") from None
            if (pair.stock.symbol, pair.index.symbol) != (config.stock.symbol, config.index.symbol):
                raise AnalysisDataError("run_snapshot_contract_mismatch")
            if pair.stock.bar_end != pair.index.bar_end:
                raise AnalysisDataError("run_snapshot_bars_unaligned")
            stamp = pair.stock.bar_end
            if stamp > now or pair.observed_at > now or pair.observed_at < stamp:
                raise AnalysisDataError("future_run_bar")
            if pair.source not in {"NH_DOMESTIC_DEMO_REST", "NH_DOMESTIC_DEMO_WS"} or pair.data_kind not in {"recorded_market", "live_market"}:
                raise AnalysisDataError("run_snapshot_provenance_mismatch")
            if (stamp.date() == now.date()) != today:
                continue
            if today and (pair.data_kind != "live_market" or pair.source != "NH_DOMESTIC_DEMO_WS"):
                raise AnalysisDataError("non_live_ws_run_observation")
            bars.append(_bar(stamp, pair.stock.close, pair.index.close, pair.stock.volume, pair.index.volume))
        return _unique(bars)

    today, today_duplicates = convert(observations, True)
    prior, warmup_duplicates = convert(warmup, False)
    # 실제 초기화에 쓰인 당일 초기 자료도 함께 보존한다.
    current_seed = []
    for row in warmup:
        pair = PairSnapshot.from_dict(row)
        if pair.stock.bar_end.date() == now.date():
            current_seed.append(_bar(pair.stock.bar_end, pair.stock.close, pair.index.close,
                                     pair.stock.volume, pair.index.volume))
    prior, _ = _unique(prior + current_seed)
    if today:
        prior = [bar for bar in prior if bar.end < today[0].end]
    events, event_read = snapshots["events"]
    statuses = Counter(row.get("status", "unknown") for row in events)
    logged = {"candidate_events": statuses["candidate"], "decision_requested_events": statuses["decision_requested"],
              "reviewed_candidate_events": statuses["reviewed_candidate"], "orders_sent_reported": None}
    summary_file = directory / "summary.json"
    if summary_file.is_file():
        summary = read_json(summary_file)
        count = summary.get("orders_sent")
        if type(count) is int and count >= 0:
            logged["orders_sent_reported"] = count
    return config, fit, prior, today, {"directory": str(directory.resolve()), "configuration": str(settings.resolve()),
        "observations": observed_read, "warmup": warmup_read, "events": event_read,
        "observation_duplicate_bars": today_duplicates, "warmup_duplicate_bars": warmup_duplicates,
        "actual_logged_counts": logged}


def z_observations(today, training, beta, *, window=None, reference=None):
    """현재 봉을 제외하며 명시한 공통 가격 기준점을 고정한다."""
    history = list(training)
    if reference is None and window is None and history:
        reference = history[0]
    output = []
    for bar in today:
        baseline = history if window is None else history[-window:]
        required = 2 if window is None else window
        if len(baseline) >= required:
            if reference is None:
                reference = baseline[0]
            values = [spread_value(p.stock, p.index, beta, reference.stock, reference.index) for p in baseline]
            mu, sigma = describe(values)
            spread = spread_value(bar.stock, bar.index, beta, reference.stock, reference.index)
            z = (spread - mu) / sigma if sigma > 1e-12 else None
            output.append({"bar_end": bar.end.isoformat(), "spread": spread, "z_score": z,
                "baseline_mean": mu, "baseline_std": sigma, "baseline_samples": len(baseline),
                "baseline_last_bar_end": baseline[-1].end.isoformat(),
                "reference_time": reference.end.isoformat(), "reference_stock": reference.stock,
                "reference_index": reference.index})
        else:
            output.append({"bar_end": bar.end.isoformat(), "z_score": None})
        if window is not None:
            history.append(bar)
    return output


def simulate_excursions(observations, config):
    """종가 기준 가격 사건만 계산한다. 실제 승인·체결·손익 시뮬레이션은 아니다."""
    events, active = [], None
    armed, cooldown, previous = True, None, None
    gaps = 0
    for row in observations:
        stamp = parse_time(row["bar_end"])
        closed = False
        if previous is not None and (stamp - previous).total_seconds() != config.bar_seconds:
            gaps += 1
            if active is not None:
                events.append({**active, "exit_time": previous.isoformat(), "outcome": "censored_gap", "censored": True})
                active = None
                armed = False
                cooldown = stamp + timedelta(seconds=config.cooldown_seconds)
        z = row["z_score"]
        if active is not None:
            frozen_z = (row["spread"] - active["entry_mean"]) / active["entry_std"]
            directed = active["sign"] * frozen_z
            outcome = None
            if stamp.time().replace(tzinfo=None) >= daytime.fromisoformat(config.flatten_time):
                outcome = "session_flatten"
            elif (stamp - parse_time(active["entry_time"])).total_seconds() >= config.max_holding_seconds:
                outcome = "max_holding_time"
            elif directed <= config.exit_z:
                outcome = "spread_target"
            elif directed >= config.stop_z:
                outcome = "spread_stop"
            if outcome:
                events.append({**active, "exit_time": stamp.isoformat(), "outcome": outcome, "censored": False})
                active, closed = None, True
                cooldown = stamp + timedelta(seconds=config.cooldown_seconds)
        if active is None and z is not None:
            if abs(z) <= config.rearm_z:
                armed = True
            if (not closed and armed and config.entry_z <= abs(z) < config.stop_z
                    and daytime.fromisoformat(config.entry_start) <= stamp.time().replace(tzinfo=None) < daytime.fromisoformat(config.entry_cutoff)
                    and (cooldown is None or stamp >= cooldown)):
                active = {"entry_time": stamp.isoformat(), "entry_z": z, "entry_mean": row["baseline_mean"],
                          "entry_std": row["baseline_std"], "sign": 1 if z > 0 else -1,
                          "direction": "SHORT_SPREAD" if z > 0 else "LONG_SPREAD"}
                armed = False
        previous = stamp
    if active is not None:
        events.append({**active, "exit_time": previous.isoformat(), "outcome": "censored_end", "censored": True})
    return {"price_only_entries": len(events), "price_only_completed": sum(not row["censored"] for row in events),
            "outcomes": dict(Counter(row["outcome"] for row in events)), "gap_count": gaps, "events": events}


def _find_data(config, now):
    for directory in sorted((BASE / "results").glob("five_day_bars_*"), reverse=True):
        try:
            manifest = read_json(directory / "manifest.json")
        except (AnalysisWaiting, AnalysisDataError, OSError):
            continue
        if (manifest.get("symbols") == {"stock": config.stock.symbol, "index": config.index.symbol}
                and str(manifest.get("as_of", "")).startswith(now.date().isoformat())):
            return directory
    raise AnalysisWaiting("five_day_download_not_available")


def _find_run(config, now):
    root = BASE / "trading" / "Opportunity Engine" / "results"
    directories = [p for pattern in ("approved_pipeline_demo_*", "approved_pipeline_paper_*") for p in root.glob(pattern)]
    # 모드 이름의 사전순보다 날짜·시각을 먼저 비교한다.
    def timestamp(directory):
        parts = directory.name.removeprefix("approved_pipeline_").split("_")
        return tuple(parts[1:4])
    for directory in sorted(directories, key=timestamp, reverse=True):
        if "_" + now.strftime("%Y%m%d") + "_" not in directory.name:
            continue
        try:
            source = directory / "runtime_config.json"
            if not source.is_file():
                source = directory / "settings_used.json"
            candidate = _read_config(source)
        except (AnalysisWaiting, AnalysisDataError, OSError):
            continue
        if _config_identity(candidate) == _config_identity(config):
            return directory
    raise AnalysisWaiting("matching_today_run_not_available")


def analyze(data_dir, run_dir, selected, now, *, allow_partial=False, run_snapshots=None):
    now = parse_time(now).astimezone(KST)
    training, rest_today, data_quality = load_research(data_dir, selected, now, allow_partial=allow_partial)
    config, fit, warmup, ws_today, run_quality = load_run(run_dir, selected, now, run_snapshots=run_snapshots)
    conflicts = sorted(set(bar.end for bar in ws_today) & set(bar.end for bar in rest_today))
    ws_map, rest_map = {bar.end: bar for bar in ws_today}, {bar.end: bar for bar in rest_today}
    conflicted = [stamp.isoformat() for stamp in conflicts if ws_map[stamp].prices() != rest_map[stamp].prices()]
    today = ws_today if ws_today else rest_today
    if not today:
        raise AnalysisWaiting("today_completed_bars_not_available")
    # REST와 WS를 보간·결합하지 않고 동일한 평가 봉으로 두 기준을 비교한다.
    source = "NH_DOMESTIC_DEMO_WS" if ws_today else "NH_DOMESTIC_DEMO_REST_provisional"
    if not warmup:
        warmup = training[-max(config.beta_window * 8 + 1, 61):]
        warmup_origin = "research_bars_fallback_not_live_seed_reproduction"
    else:
        warmup_origin = "run_warmup_history"
    # 실제 엔진의 최초 60봉 모델 준비 때와 같은 기준 가격을 두 기간에 공통 적용한다.
    first_model_history = warmup if len(warmup) >= 60 else (warmup + today)[:60]
    if len(first_model_history) < 60 or len(warmup) + len(today) <= 60:
        raise AnalysisWaiting("no_common_evaluable_bars")
    reference = first_model_history[-60]
    sixty = z_observations(today, warmup, fit["beta"], window=60, reference=reference)
    five = z_observations(today, training, fit["beta"], reference=reference)
    shared = {row["bar_end"] for row in sixty if row["z_score"] is not None} & {
        row["bar_end"] for row in five if row["z_score"] is not None}
    if not shared:
        raise AnalysisWaiting("no_common_evaluable_bars")
    comparisons = {}
    for name, records in (("rolling_60_bars", sixty), ("fixed_previous_5_sessions", five)):
        records = [row for row in records if row["bar_end"] in shared]
        comparisons[name] = {"evaluated_bars": len(records),
            "entry_band_bars": sum(config.entry_z <= abs(row["z_score"]) < config.stop_z for row in records),
            "outside_stop_band_bars": sum(abs(row["z_score"]) >= config.stop_z for row in records),
            "z_only": simulate_excursions(records, config), "observations": records}
    provisional = data_quality["partial_collection_used"] or not ws_today or warmup_origin != "run_warmup_history"
    return {"status": "analyzed_provisional" if provisional else "analyzed", "success": True,
        "provisional": provisional, "analysis_kind": "price_only_exploration",
        "as_of": now.isoformat(), "evaluation_day": now.date().isoformat(), "source": source,
        "symbols": {"stock": config.stock.symbol, "index": config.index.symbol},
        "contract_month": config.stock.contract_month, "daily_beta": fit,
        "first_bar_end": today[0].end.isoformat(), "last_bar_end": today[-1].end.isoformat(),
        "common_evaluated_bars": len(shared), "available_today_bars": len(today),
        "data_quality": data_quality, "run_quality": run_quality, "warmup_origin": warmup_origin,
        "rest_ws_conflicting_bar_ends": conflicted, "rest_ws_conflicts_ignored_for_ws_analysis": bool(conflicted),
        "comparisons": comparisons, "orders_sent": 0, "llm_calls": 0, "broker_calls": 0,
        "execution_allowed": False, "live_configuration_changed": False,
        "not_verified": ["actual_llm_approvals", "executable_z_and_integer_hedge", "quotes_and_account_checks",
                         "actual_fills_and_pnl", "minute_semantics", "point_in_time_information_availability"],
        "notice": ("부분 수집 자료를 명시적으로 허용한 잠정 연구 분석입니다. " if data_quality["partial_collection_used"] else "") +
                  "종가 기준 신호와 가격 복귀 사건의 비교입니다. 실제 거래 가능 횟수·체결·수익성 또는 하루 전체 예측이 아닙니다."}


def arguments(argv=None):
    parser = argparse.ArgumentParser(description="별도 저장 자료의 60봉·5거래일 Z 비교. API·LLM·주문 없음")
    parser.add_argument("--data", help="manifest.json과 bars.jsonl이 있는 수집 폴더. 생략하면 최신 일치 자료")
    parser.add_argument("--run", help="운용 결과 폴더. 생략하면 당일 최신 일치 실행")
    parser.add_argument("--config", default=str(BASE / "trading" / "Opportunity Engine" / "config.local.json"))
    parser.add_argument("--output", help="새 분석 결과 폴더")
    parser.add_argument("--watch", action="store_true", help="저장 파일만 주기적으로 다시 읽음")
    parser.add_argument("--allow-partial", action="store_true", help="5거래일 모두 존재하는 부분 수집 자료를 잠정 연구 분석에만 허용")
    parser.add_argument("--interval", type=float, default=60, help="재검사 간격(초), 1~3600")
    args = parser.parse_args(argv)
    if not math.isfinite(args.interval) or not 1 <= args.interval <= 3600:
        parser.error("--interval은 1~3600초입니다.")
    return args


def main(argv=None):
    args = arguments(argv)
    now = datetime.now(KST)
    output = Path(args.output).resolve() if args.output else BASE / "results" / (
        "window_analysis_" + now.strftime("%m%d_%H%M%S_") + uuid4().hex[:6])
    try:
        output.mkdir(parents=True, exist_ok=False)
    except OSError as exc:
        print(json.dumps({"success": False, "reason": "new_output_directory_required", "error_type": type(exc).__name__}))
        return 2
    report = {}
    try:
        while True:
            now = datetime.now(KST)
            try:
                selected = _read_config(args.config)
                data = Path(args.data) if args.data else _find_data(selected, now)
                run = Path(args.run) if args.run else _find_run(selected, now)
                run_snapshots = read_run_snapshots(run)
                now = datetime.now(KST)
                report = analyze(data, run, selected, now, allow_partial=args.allow_partial,
                                 run_snapshots=run_snapshots)
            except (AnalysisWaiting, AnalysisDataError) as exc:
                report = {"status": "waiting" if isinstance(exc, AnalysisWaiting) else "invalid_data",
                    "success": False, "reason": str(exc), "as_of": now.isoformat(),
                    "orders_sent": 0, "llm_calls": 0, "broker_calls": 0, "execution_allowed": False}
            except Exception as exc:
                report = {"status": "failed", "success": False, "reason": "analysis_failed",
                    "error_type": type(exc).__name__, "orders_sent": 0, "llm_calls": 0, "broker_calls": 0}
            report["output"] = str(output)
            pending = output / "report.pending.json"
            pending.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(pending, output / "report.json")
            compact = {key: report.get(key) for key in ("status", "success", "reason", "provisional", "output", "source", "common_evaluated_bars")}
            if report.get("comparisons"):
                compact["comparisons"] = {name: {"entry_band_bars": value["entry_band_bars"],
                    "price_only_entries": value["z_only"]["price_only_entries"],
                    "outcomes": value["z_only"]["outcomes"]} for name, value in report["comparisons"].items()}
            print(json.dumps(compact, ensure_ascii=False), flush=True)
            if not args.watch:
                return 0 if report.get("success") else 1
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print(json.dumps({"status": "analysis_stopped", "output": str(output), "orders_sent": 0, "llm_calls": 0}, ensure_ascii=False))
        return 130
    except OSError as exc:
        print(json.dumps({"status": "failed", "reason": "analysis_report_write_failed", "error_type": type(exc).__name__}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
