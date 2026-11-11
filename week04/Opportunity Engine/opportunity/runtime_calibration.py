"""같은 미만기 계약의 오래된 일봉 베타를 실행 전에 당일 자료로 교체한다."""
from __future__ import annotations

from dataclasses import replace
from copy import deepcopy
import hashlib
import json
from pathlib import Path

from .calibration import _identity, build_daily_calibration, validate_daily_calibration
from .models import EngineConfig, parse_time
from .stock_comparison import (collect_stock_comparison, comparison_failure,
                               validate_comparison_config)
from .stock_comparison_market import ComparisonHTTP
from .diagnostics import ERROR_CODE_PATTERN
from .session_calendar import StaleDailyData, previous_completed_session


class DailyCalibrationError(ValueError):
    """인증값 없이 사용자에게 표시할 수 있는 베타 준비 실패."""


def _requested_window(config):
    if config.daily_beta_window is not None:
        return config.daily_beta_window
    return config.beta_calibration.get("window") if config.beta_calibration is not None else None


def _cached_daily_calibration(config, started, directory):
    """같은 거래일의 성공 보고서와 재계산 결과가 일치하는 보정만 재사용한다."""
    root = directory.parent.resolve()
    candidates = sorted(root.glob("approved_pipeline_*/runtime_config.json"), reverse=True)
    for path in candidates[:100]:
        try:
            if path.parent.resolve() == directory.resolve() or not path.resolve().is_relative_to(root):
                continue
            source = path.with_name("daily_calibration_report.json")
            if not source.resolve().is_relative_to(root):
                continue
            if path.stat().st_size > 1_000_000 or source.stat().st_size > 16_000_000:
                continue
            raw_config, raw_report = path.read_bytes(), source.read_bytes()
            stored = json.loads(raw_config.decode("utf-8-sig"))
            report = json.loads(raw_report.decode("utf-8-sig"))
            value = stored["beta_calibration"]
            if value["window"] != _requested_window(config):
                continue
            validate_daily_calibration(value, config, started)
            rebuilt = build_daily_calibration(report, config, parse_time(value["created_at"]),
                                              window=value["window"])
            if rebuilt != value:
                continue
        except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
            continue
        return deepcopy(value), report, {
            "source_runtime_config": str(path.resolve()),
            "source_report": str(source.resolve()),
            "source_config_sha256": hashlib.sha256(raw_config).hexdigest(),
            "source_report_sha256": hashlib.sha256(raw_report).hexdigest(),
        }
    return None


def _report_failure(report):
    """저장 보고서에서 HTTP 상태·허용된 오류코드만 공개 메시지에 포함한다."""
    if not isinstance(report, dict):
        return "당일 베타를 검증하지 못했습니다. daily_calibration_report.json을 확인하세요."
    for group in (report.get("quotes", {}), report.get("legs", {})):
        if not isinstance(group, dict):
            continue
        for leg in group.values():
            if not isinstance(leg, dict):
                continue
            status = leg.get("http_status")
            if type(status) is not int or not 100 <= status <= 599:
                continue
            codes = leg.get("api_error_codes", {})
            safe = sorted({value for value in codes.values()
                           if isinstance(value, str) and ERROR_CODE_PATTERN.fullmatch(value)}) if isinstance(codes, dict) else []
            detail = f"HTTP {status}" + (" / " + ", ".join(safe) if safe else "")
            return f"당일 베타 준비용 시세 조회 실패: {detail}. daily_calibration_report.json을 확인하세요."
    return "당일 베타를 검증하지 못했습니다. daily_calibration_report.json을 확인하세요."


def _save(path, value):
    text = json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    with path.open("x", encoding="utf-8") as stream:
        stream.write(text)


def _same_session_clock(clock, previous):
    current = parse_time(clock())
    if current < previous or current.date() != previous.date():
        raise ValueError("일봉 베타 준비 중 시각이 역행하거나 거래일이 바뀌었습니다.")
    return current


def prepare_daily_config(config: EngineConfig, auth, *, clock, output_dir) -> EngineConfig:
    """당일 보정은 재사용하고 과거의 유효한 동일 계약 보정만 새로 수집한다.

    auth는 get_access_token()을 제공하는 국내 모의 인증 객체다. 보정이 없는
    설정은 daily_beta_window를 명시한 경우 새 일봉으로 준비하며, 둘 다 없는
    설정만 기존 장중 rolling-beta 모드를 유지한다. 원본 설정을 수정하지 않고
    실행 폴더의 runtime_config.json에 실제 사용 설정을 저장한다. 갱신 시에는
    daily_calibration_report.json도 남긴다. 이전 실행의 검증된 당일 보정이 있으면
    원 보고서와 재계산 결과를 대조해 재사용하고, 없으면 새 조회 실패 시 중단한다.
    """
    started = parse_time(clock())
    calibration = config.beta_calibration
    window = _requested_window(config)
    refresh = False
    if calibration is None and window is not None:
        previous_completed_session(started.date())
        _identity(config, started.date())
        validate_comparison_config(config)
        refresh = True
    if calibration is not None:
        # 오래됐다는 이유로 손상되거나 다른 계약에 속한 보정을 묵인하지 않는다.
        created = parse_time(calibration.get("created_at"))
        if created > started:
            raise ValueError("미래에 작성된 일봉 베타를 사용할 수 없습니다.")
        try:
            validate_daily_calibration(calibration, config, created)
        except StaleDailyData:
            # Identity, timestamps, sample structure and stored fit were checked
            # before freshness. Never reuse this calibration; fetch fresh data.
            refresh = True
        if created.date() != started.date() or refresh:
            previous_completed_session(started.date())
            _identity(config, started.date())
            validate_comparison_config(config)
            refresh = True
        else:
            validate_daily_calibration(calibration, config, started)

    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    config_path = directory / "runtime_config.json"
    report_path = directory / "daily_calibration_report.json"
    reuse_path = directory / "daily_calibration_reuse.json"
    if config_path.exists() or (refresh and (report_path.exists() or reuse_path.exists())):
        raise FileExistsError("실행 설정 또는 일봉 베타 보고서가 이미 있습니다.")

    if not refresh:
        _save(config_path, config.to_dict())
        return config

    cached = _cached_daily_calibration(config, started, directory)
    if cached is not None:
        current, report, origin = cached
        reused_at = _same_session_clock(clock, started)
        validate_daily_calibration(current, config, reused_at)
        prepared = replace(config, beta_calibration=current)
        _save(report_path, report)
        _save(reuse_path, {"status": "reused", "reason": "validated_same_session_calibration",
                           "reused_at": reused_at.isoformat(), **origin,
                           "session_date": current["session_date"], "created_at": current["created_at"],
                           "window": current["window"], "beta": current["fit"]["beta"],
                           "network_calls": 0,
                           "notice": "같은 거래일의 검증된 고정 베타만 재사용했습니다. REST 인증·계좌·주문 검증 결과는 아닙니다."})
        _save(config_path, prepared.to_dict())
        return prepared

    try:
        token = auth.get_access_token()
        requested = _same_session_clock(clock, started)
        report = collect_stock_comparison(
            config, token, now=requested,
            http=ComparisonHTTP((config.stock.symbol, config.index.symbol)), clock=clock,
        )
    except Exception as exc:
        # 인증·통신 오류에 담긴 원문이나 토큰을 결과에 복사하지 않는다.
        _save(report_path, {"mode": "domestic_demo_stock_comparison",
                            "as_of": started.isoformat(), **comparison_failure(exc),
                            "calibration_ready": False, "orders_sent": 0})
        raise DailyCalibrationError("당일 일봉 베타 조회에 실패하여 실행을 중단합니다. daily_calibration_report.json을 확인하세요.") from None

    _save(report_path, report)
    completed = _same_session_clock(clock, requested)
    try:
        current = build_daily_calibration(report, config, completed, window=window)
    except StaleDailyData as exc:
        # This exception contains only validated ISO dates and a fixed code.
        raise DailyCalibrationError(str(exc)) from None
    except (ValueError, TypeError, KeyError, OverflowError):
        raise DailyCalibrationError(_report_failure(report)) from None
    prepared = replace(config, beta_calibration=current)
    _save(config_path, prepared.to_dict())
    return prepared
