"""당일 베타 재사용의 출처·기간·설정 보존을 외부 접속 없이 검증한다."""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
import hashlib
import json
from pathlib import Path
import sys
from unittest.mock import Mock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from opportunity.calibration import build_daily_calibration
from opportunity.runtime_calibration import prepare_daily_config
from tests.test_calibration import NOW, fixture
from tests.test_runtime_calibration import PREVIOUS, calibrated, current_report


@pytest.fixture
def external():
    with patch("opportunity.runtime_calibration.ComparisonHTTP") as http, patch(
            "opportunity.runtime_calibration.collect_stock_comparison") as collect, patch(
            "urllib.request.OpenerDirector.open", side_effect=AssertionError("외부 접속 금지")):
        collect.return_value = current_report()
        auth = Mock()
        auth.get_access_token.return_value = "private-test-token"
        yield auth, http, collect


def stored(root, *, name="approved_pipeline_demo_20261109_130000_cache",
           when=None, window=20):
    when = when or NOW - timedelta(minutes=30)
    cfg, report = fixture()
    report["as_of"] = (when - timedelta(minutes=2)).isoformat()
    report["completed_at"] = (when - timedelta(minutes=1)).isoformat()
    report["analysis"]["common_daily_returns"] = [
        row for row in report["analysis"]["common_daily_returns"]
        if row["after"] < when.date().isoformat()
    ]
    value = build_daily_calibration(report, cfg, when, window=window)
    previous_cfg = replace(cfg, beta_calibration=value, max_holding_seconds=120,
                           max_gross_notional=50000000)
    path = root / name
    path.mkdir(parents=True)
    write(path / "runtime_config.json", previous_cfg.to_dict())
    write(path / "daily_calibration_report.json", report)
    return path, value, report


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def test_verified_today_cache_avoids_auth_and_preserves_current_execution_settings(tmp_path, external):
    auth, http, collect = external
    source, value, report = stored(tmp_path)
    original_source = {p.name: p.read_bytes() for p in source.iterdir()}
    cfg = calibrated()
    cfg = replace(cfg, naver=replace(cfg.stock, max_contracts=23),
                  index=replace(cfg.index, max_contracts=1), max_holding_seconds=3600,
                  max_gross_notional=90000000, baseline_window=63)
    original_config = deepcopy(cfg.to_dict())
    output = tmp_path / "approved_pipeline_demo_new"

    prepared = prepare_daily_config(cfg, auth, clock=lambda: NOW, output_dir=output)

    expected = {**original_config, "beta_calibration": value}
    assert prepared.to_dict() == expected
    assert cfg.to_dict() == original_config
    assert {p.name: p.read_bytes() for p in source.iterdir()} == original_source
    assert json.loads((output / "runtime_config.json").read_text("utf-8")) == expected
    assert json.loads((output / "daily_calibration_report.json").read_text("utf-8")) == report
    reused = json.loads((output / "daily_calibration_reuse.json").read_text("utf-8"))
    assert reused["status"] == "reused"
    assert reused["network_calls"] == 0
    assert reused["created_at"] == value["created_at"]
    assert reused["reused_at"] == NOW.isoformat()
    assert Path(reused["source_runtime_config"]) == (source / "runtime_config.json").resolve()
    assert Path(reused["source_report"]) == (source / "daily_calibration_report.json").resolve()
    assert reused["source_config_sha256"] == hashlib.sha256(original_source["runtime_config.json"]).hexdigest()
    assert reused["source_report_sha256"] == hashlib.sha256(original_source["daily_calibration_report.json"]).hexdigest()
    assert "private-test-token" not in (output / "daily_calibration_reuse.json").read_text("utf-8")
    auth.get_access_token.assert_not_called()
    http.assert_not_called()
    collect.assert_not_called()


@pytest.mark.parametrize("fault", [
    "previous_day", "other_window", "tampered_fit", "future", "other_contract",
    "missing_report", "failed_report", "partial_report", "source_report_disagrees",
    "invalid_runtime_json", "invalid_report_json", "unrelated_folder", "nested_folder",
])
def test_unusable_cache_is_not_a_fallback_for_normal_valid_refresh(tmp_path, external, fault):
    auth, http, collect = external
    root = tmp_path / "nested" if fault == "nested_folder" else tmp_path
    name = "unrelated_previous_run" if fault == "unrelated_folder" else "approved_pipeline_demo_cached"
    when = PREVIOUS if fault == "previous_day" else (
        NOW + timedelta(minutes=1) if fault == "future" else NOW - timedelta(minutes=30))
    source, value, report = stored(root, name=name, when=when,
                                   window=7 if fault == "other_window" else 20)
    if fault == "tampered_fit":
        value["fit"]["beta"] = 99
    elif fault == "other_contract":
        value["stock_symbol"] = "TEST_OTHER_STOCK"
    if fault in {"tampered_fit", "other_contract"}:
        data = json.loads((source / "runtime_config.json").read_text("utf-8"))
        data["beta_calibration"] = value
        write(source / "runtime_config.json", data)
    if fault == "missing_report":
        (source / "daily_calibration_report.json").unlink()
    elif fault in {"failed_report", "partial_report", "source_report_disagrees"}:
        if fault == "source_report_disagrees":
            report["analysis"]["common_daily_returns"][-1]["returns"]["TEST_SAMSUNG"] += 0.001
        else:
            report["status"] = "failed" if fault == "failed_report" else "partial"
        write(source / "daily_calibration_report.json", report)
    elif fault == "invalid_runtime_json":
        (source / "runtime_config.json").write_text("{", encoding="utf-8")
    elif fault == "invalid_report_json":
        (source / "daily_calibration_report.json").write_text("{", encoding="utf-8")
    output = tmp_path / "approved_pipeline_demo_new"

    prepared = prepare_daily_config(calibrated(), auth, clock=lambda: NOW, output_dir=output)

    assert prepared.beta_calibration["created_at"] == NOW.isoformat()
    assert prepared.beta_calibration["window"] == 20
    assert not (output / "daily_calibration_reuse.json").exists()
    auth.get_access_token.assert_called_once_with()
    http.assert_called_once()
    collect.assert_called_once()


def test_bad_newest_cache_does_not_hide_an_earlier_valid_same_day_cache(tmp_path, external):
    auth, http, collect = external
    _, valid, _ = stored(tmp_path, name="approved_pipeline_demo_20261109_110000_valid")
    newest, _, report = stored(tmp_path, name="approved_pipeline_demo_20261109_135000_failed",
                               when=NOW - timedelta(minutes=5))
    report["status"] = "failed"
    write(newest / "daily_calibration_report.json", report)

    result = prepare_daily_config(calibrated(), auth, clock=lambda: NOW,
                                  output_dir=tmp_path / "approved_pipeline_demo_new")

    assert result.beta_calibration == valid
    auth.get_access_token.assert_not_called()
    http.assert_not_called()
    collect.assert_not_called()


def test_bad_current_input_is_not_hidden_by_a_valid_today_cache(tmp_path, external):
    auth, http, collect = external
    stored(tmp_path)
    cfg = calibrated()
    cfg.beta_calibration["fit"]["beta"] = 99
    output = tmp_path / "approved_pipeline_demo_new"

    with pytest.raises(ValueError):
        prepare_daily_config(cfg, auth, clock=lambda: NOW, output_dir=output)

    assert not (output / "runtime_config.json").exists()
    auth.get_access_token.assert_not_called()
    http.assert_not_called()
    collect.assert_not_called()


def test_invalid_cache_and_failed_fresh_query_never_produce_usable_config(tmp_path, external):
    auth, _, collect = external
    source, _, report = stored(tmp_path)
    report["status"] = "partial"
    write(source / "daily_calibration_report.json", report)
    failed = current_report()
    failed["status"] = "failed"
    collect.return_value = failed
    output = tmp_path / "approved_pipeline_demo_new"

    with pytest.raises(ValueError):
        prepare_daily_config(calibrated(), auth, clock=lambda: NOW, output_dir=output)

    assert not (output / "runtime_config.json").exists()
    assert not (output / "daily_calibration_reuse.json").exists()
    assert json.loads((output / "daily_calibration_report.json").read_text("utf-8"))["status"] == "failed"
    auth.get_access_token.assert_called_once_with()
    collect.assert_called_once()


@pytest.mark.parametrize("changed", [NOW - timedelta(seconds=1), NOW + timedelta(days=1)])
def test_cache_read_cannot_cross_session_or_reverse_clock(tmp_path, external, changed):
    auth, http, collect = external
    stored(tmp_path)
    output = tmp_path / "approved_pipeline_demo_new"

    with pytest.raises(ValueError):
        prepare_daily_config(calibrated(), auth, clock=Mock(side_effect=[NOW, changed]),
                             output_dir=output)

    assert not (output / "runtime_config.json").exists()
    assert not (output / "daily_calibration_reuse.json").exists()
    auth.get_access_token.assert_not_called()
    http.assert_not_called()
    collect.assert_not_called()


def test_reuse_metadata_is_not_overwritten_by_another_cache_attempt(tmp_path, external):
    auth, http, collect = external
    stored(tmp_path)
    output = tmp_path / "approved_pipeline_demo_new"
    output.mkdir()
    metadata = output / "daily_calibration_reuse.json"
    metadata.write_text("existing", encoding="utf-8")

    with pytest.raises(FileExistsError):
        prepare_daily_config(calibrated(), auth, clock=lambda: NOW, output_dir=output)

    assert metadata.read_text("utf-8") == "existing"
    auth.get_access_token.assert_not_called()
    http.assert_not_called()
    collect.assert_not_called()
