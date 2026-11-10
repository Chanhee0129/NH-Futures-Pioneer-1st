"""외부 접속 없이 실행 전 당일 베타 갱신과 중단 조건을 검증한다."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta
import json
from pathlib import Path
import sys
from unittest.mock import Mock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from opportunity.calibration import build_daily_calibration, validate_daily_calibration
from opportunity.models import KST
from opportunity.runtime_calibration import prepare_daily_config
from tests.test_calibration import NOW, fixture


PREVIOUS = datetime(2026, 11, 6, 14, 0, tzinfo=KST)


def calibrated(when=PREVIOUS, window=20):
    cfg, report = fixture()
    report["as_of"] = (when - timedelta(minutes=2)).isoformat()
    report["completed_at"] = (when - timedelta(minutes=1)).isoformat()
    report["analysis"]["common_daily_returns"] = [
        row for row in report["analysis"]["common_daily_returns"]
        if row["after"] < when.date().isoformat()
    ]
    return replace(cfg, beta_calibration=build_daily_calibration(report, cfg, when, window))


def current_report():
    _, report = fixture()
    report["as_of"] = NOW.isoformat()
    report["completed_at"] = NOW.isoformat()
    return report


@pytest.fixture
def network():
    # 모든 경로에서 실수로라도 외부 HTTP를 호출할 수 없게 두 경계를 막는다.
    with patch("opportunity.runtime_calibration.ComparisonHTTP") as http, patch(
            "opportunity.runtime_calibration.collect_stock_comparison") as collect:
        collect.return_value = current_report()
        yield http, collect


def test_stale_same_contract_refreshes_original_window_and_preserves_source(tmp_path, network):
    cfg = calibrated(window=7)
    before = deepcopy(cfg.to_dict())
    auth, clock = Mock(), Mock(return_value=NOW)
    auth.get_access_token.return_value = "test-token"

    prepared = prepare_daily_config(cfg, auth, clock=clock, output_dir=tmp_path)

    assert prepared is not cfg
    assert cfg.to_dict() == before
    assert prepared.beta_calibration["window"] == 7
    assert prepared.beta_calibration["session_date"] == "2026-11-09"
    assert validate_daily_calibration(prepared.beta_calibration, prepared, NOW)["beta"] == pytest.approx(1.2)
    http, collect = network
    auth.get_access_token.assert_called_once_with()
    http.assert_called_once_with((cfg.stock.symbol, cfg.index.symbol))
    collect.assert_called_once_with(cfg, "test-token", now=NOW, http=http.return_value, clock=clock)
    assert json.loads((tmp_path / "runtime_config.json").read_text("utf-8")) == prepared.to_dict()
    assert json.loads((tmp_path / "daily_calibration_report.json").read_text("utf-8")) == current_report()


@pytest.mark.parametrize("daily", [True, False])
def test_current_or_rolling_config_needs_no_authentication_or_api(tmp_path, network, daily):
    cfg = calibrated(NOW) if daily else fixture()[0]
    auth = Mock()

    assert prepare_daily_config(cfg, auth, clock=lambda: NOW, output_dir=tmp_path) is cfg

    auth.get_access_token.assert_not_called()
    for mock in network:
        mock.assert_not_called()
    assert not (tmp_path / "daily_calibration_report.json").exists()
    assert json.loads((tmp_path / "runtime_config.json").read_text("utf-8")) == cfg.to_dict()


@pytest.mark.parametrize("now", [
    datetime(2026, 11, 7, 14, 0, tzinfo=KST),  # 주말
    datetime(2026, 11, 12, 9, 0, tzinfo=KST),  # 만기 당일
    datetime(2026, 11, 13, 9, 0, tzinfo=KST),  # 만기 이후
    PREVIOUS - timedelta(seconds=1),         # 미래 작성 보정
])
def test_invalid_session_cannot_start_refresh(tmp_path, network, now):
    auth = Mock()
    with pytest.raises(ValueError):
        prepare_daily_config(calibrated(), auth, clock=lambda: now, output_dir=tmp_path)
    auth.get_access_token.assert_not_called()
    network[1].assert_not_called()
    assert not (tmp_path / "runtime_config.json").exists()


@pytest.mark.parametrize("field,value", [
    ("symbol", "TEST_OTHER"), ("contract_month", "2026-12"), ("expiry_date", "2026-12-10"),
])
def test_old_calibration_from_another_contract_is_not_automatically_replaced(tmp_path, network, field, value):
    cfg = calibrated()
    cfg = replace(cfg, naver=replace(cfg.stock, **{field: value}))
    auth = Mock()
    with pytest.raises(ValueError):
        prepare_daily_config(cfg, auth, clock=lambda: NOW, output_dir=tmp_path)
    auth.get_access_token.assert_not_called()
    network[1].assert_not_called()


@pytest.mark.parametrize("same_day", [True, False])
def test_tampered_stored_beta_cannot_trigger_a_refresh(tmp_path, network, same_day):
    cfg = calibrated(NOW if same_day else PREVIOUS)
    cfg.beta_calibration["fit"]["beta"] = 99
    auth = Mock()
    with pytest.raises(ValueError):
        prepare_daily_config(cfg, auth, clock=lambda: NOW, output_dir=tmp_path)
    auth.get_access_token.assert_not_called()
    network[1].assert_not_called()


@pytest.mark.parametrize("malformation", ["failed", "other_contract", "short_history", "future_report"])
def test_bad_collected_report_is_saved_but_no_usable_config_is_written(tmp_path, network, malformation):
    report = current_report()
    if malformation == "failed":
        report["status"] = "failed"
    elif malformation == "other_contract":
        report["index"]["symbol"] = "TEST_OTHER_INDEX"
    elif malformation == "short_history":
        report["analysis"]["common_daily_returns"] = report["analysis"]["common_daily_returns"][-19:]
    else:
        report["completed_at"] = (NOW + timedelta(seconds=1)).isoformat()
    network[1].return_value = report
    with pytest.raises(ValueError):
        prepare_daily_config(calibrated(), Mock(), clock=lambda: NOW, output_dir=tmp_path)
    assert json.loads((tmp_path / "daily_calibration_report.json").read_text("utf-8")) == report
    assert not (tmp_path / "runtime_config.json").exists()


@pytest.mark.parametrize("where", ["auth", "collection"])
def test_auth_or_network_failure_stops_and_does_not_persist_exception_body(tmp_path, network, where):
    auth = Mock()
    secret = "secret-token-never-save"
    if where == "auth":
        auth.get_access_token.side_effect = RuntimeError(secret)
    else:
        network[1].side_effect = RuntimeError(secret)
    with pytest.raises(ValueError) as error:
        prepare_daily_config(calibrated(), auth, clock=lambda: NOW, output_dir=tmp_path)
    report_text = (tmp_path / "daily_calibration_report.json").read_text("utf-8")
    assert secret not in report_text
    assert secret not in str(error.value)
    assert json.loads(report_text)["status"] == "failed"
    assert not (tmp_path / "runtime_config.json").exists()


def test_failed_quote_exposes_http_status_and_safe_code_without_private_body(tmp_path, network):
    report = current_report()
    report.update(status="failed", quotes={"TEST_STOCK": {
        "status": "failed", "http_status": 401,
        "api_error_codes": {"errorCode": "EGW023", "message": "private-token-never-show"},
    }})
    network[1].return_value = report
    with pytest.raises(ValueError) as error:
        prepare_daily_config(calibrated(), Mock(), clock=lambda: NOW, output_dir=tmp_path)
    assert "HTTP 401 / EGW023" in str(error.value)
    assert "private-token-never-show" not in str(error.value)
    assert not (tmp_path / "runtime_config.json").exists()


@pytest.mark.parametrize("where,changed", [
    ("authentication", NOW - timedelta(seconds=1)),
    ("authentication", NOW + timedelta(days=1)),
    ("collection", NOW - timedelta(seconds=1)),
    ("collection", NOW + timedelta(days=1)),
])
def test_clock_rollback_or_session_change_during_refresh_stops(tmp_path, network, where, changed):
    times = [NOW, changed] if where == "authentication" else [NOW, NOW, changed]
    clock = Mock(side_effect=times)
    with pytest.raises(ValueError):
        prepare_daily_config(calibrated(), Mock(), clock=clock, output_dir=tmp_path)
    if where == "authentication":
        network[1].assert_not_called()
    assert not (tmp_path / "runtime_config.json").exists()


def test_naive_clock_is_rejected_before_api(tmp_path, network):
    auth = Mock()
    with pytest.raises(ValueError):
        prepare_daily_config(calibrated(), auth, clock=lambda: NOW.replace(tzinfo=None), output_dir=tmp_path)
    auth.get_access_token.assert_not_called()
    network[1].assert_not_called()


@pytest.mark.parametrize("filename", ["runtime_config.json", "daily_calibration_report.json"])
def test_existing_output_is_never_overwritten_and_prevents_requests(tmp_path, network, filename):
    path = tmp_path / filename
    path.write_text("existing", encoding="utf-8")
    auth = Mock()
    with pytest.raises(FileExistsError):
        prepare_daily_config(calibrated(), auth, clock=lambda: NOW, output_dir=tmp_path)
    assert path.read_text("utf-8") == "existing"
    auth.get_access_token.assert_not_called()
    network[1].assert_not_called()
