"""같은 미만기 계약의 오래된 일봉 베타를 실행 전에 당일 자료로 교체한다."""
from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path

from .calibration import _identity, build_daily_calibration, validate_daily_calibration
from .models import EngineConfig, parse_time
from .stock_comparison import (collect_stock_comparison, comparison_failure,
                               validate_comparison_config)
from .stock_comparison_market import ComparisonHTTP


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
    설정은 기존 장중 rolling-beta 모드를 유지한다. 원본 설정을 수정하지 않고
    실행 폴더의 runtime_config.json에 실제 사용 설정을 저장한다. 갱신 시에는
    daily_calibration_report.json도 남기며, 조회·검증·저장 실패는 그대로 중단한다.
    """
    started = parse_time(clock())
    calibration = config.beta_calibration
    refresh = False
    if calibration is not None:
        # 오래됐다는 이유로 손상되거나 다른 계약에 속한 보정을 묵인하지 않는다.
        created = parse_time(calibration.get("created_at"))
        if created > started:
            raise ValueError("미래에 작성된 일봉 베타를 사용할 수 없습니다.")
        validate_daily_calibration(calibration, config, created)
        if created.date() == started.date():
            validate_daily_calibration(calibration, config, started)
        else:
            if started.weekday() >= 5:
                raise ValueError("평일 거래일에만 일봉 베타를 갱신할 수 있습니다.")
            _identity(config, started.date())
            validate_comparison_config(config)
            refresh = True

    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    config_path = directory / "runtime_config.json"
    report_path = directory / "daily_calibration_report.json"
    if config_path.exists() or (refresh and report_path.exists()):
        raise FileExistsError("실행 설정 또는 일봉 베타 보고서가 이미 있습니다.")

    if not refresh:
        _save(config_path, config.to_dict())
        return config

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
        raise ValueError("당일 일봉 베타 조회에 실패하여 실행을 중단합니다.") from None

    _save(report_path, report)
    completed = _same_session_clock(clock, requested)
    current = build_daily_calibration(report, config, completed, window=calibration["window"])
    prepared = replace(config, beta_calibration=current)
    _save(config_path, prepared.to_dict())
    return prepared
