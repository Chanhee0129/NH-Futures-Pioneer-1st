"""월물 변경 후 고정 일봉 베타를 새로 준비하며 분봉 모드로 대체하지 않는다."""
from dataclasses import replace
import json
from pathlib import Path
import sys
from unittest.mock import Mock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from opportunity.calibration import build_daily_calibration, validate_daily_calibration
from opportunity.engine import OpportunityEngine
from opportunity.models import EngineConfig
from opportunity.runtime_calibration import DailyCalibrationError, prepare_daily_config
from tests.test_calibration import NOW, fixture


def december():
    cfg, report = fixture()
    old_stock, old_index = cfg.stock.symbol, cfg.index.symbol
    cfg = replace(cfg, naver=replace(cfg.stock, symbol="A116C000", contract_month="2026-12", expiry_date="2026-12-10"),
                  index=replace(cfg.index, symbol="A056C000", contract_month="2026-12", expiry_date="2026-12-10"),
                  daily_beta_window=20, cost_filter_enabled=False)
    report["contract_month"] = "2026-12"
    for row, instrument in ((report["stocks"][0], cfg.stock), (report["index"], cfg.index)):
        row.update(symbol=instrument.symbol, contract_month=instrument.contract_month, expiry_date=instrument.expiry_date)
    report["analysis"]["index_symbol"] = cfg.index.symbol
    for row in report["analysis"]["common_daily_returns"]:
        row["returns"] = {cfg.stock.symbol: row["returns"][old_stock], cfg.index.symbol: row["returns"][old_index]}
    return cfg, report


def test_first_daily_calibration_is_collected_and_persisted_for_new_month(tmp_path):
    cfg, report = december()
    auth = Mock()
    auth.get_access_token.return_value = "FAKE_DECEMBER_TOKEN"
    with patch("opportunity.runtime_calibration.ComparisonHTTP"), \
            patch("opportunity.runtime_calibration.collect_stock_comparison", return_value=report) as collect:
        prepared = prepare_daily_config(cfg, auth, clock=lambda: NOW, output_dir=tmp_path)
    assert cfg.beta_calibration is None
    assert prepared.daily_beta_window == 20
    assert prepared.beta_calibration["stock_symbol"] == "A116C000"
    assert prepared.beta_calibration["index_symbol"] == "A056C000"
    assert prepared.beta_calibration["window"] == 20
    assert validate_daily_calibration(prepared.beta_calibration, prepared, NOW)["beta"] == pytest.approx(1.2)
    assert prepared.cost_filter_enabled is False
    assert prepared.baseline_window == cfg.baseline_window
    collect.assert_called_once()
    auth.get_access_token.assert_called_once_with()
    assert json.loads((tmp_path / "runtime_config.json").read_text("utf-8")) == prepared.to_dict()
    assert "FAKE_DECEMBER_TOKEN" not in "".join(p.read_text("utf-8") for p in tmp_path.glob("*.json"))


def test_first_daily_calibration_reuses_verified_same_month_cache(tmp_path):
    cfg, report = december()
    with patch("opportunity.runtime_calibration.ComparisonHTTP"), \
            patch("opportunity.runtime_calibration.collect_stock_comparison", return_value=report):
        first = prepare_daily_config(cfg, Mock(), clock=lambda: NOW,
                                     output_dir=tmp_path / "approved_pipeline_demo_first")
    auth = Mock()
    with patch("opportunity.runtime_calibration.collect_stock_comparison") as collect:
        second = prepare_daily_config(cfg, auth, clock=lambda: NOW,
                                      output_dir=tmp_path / "approved_pipeline_demo_second")
    assert first.beta_calibration == second.beta_calibration
    auth.get_access_token.assert_not_called()
    collect.assert_not_called()


def test_explicit_daily_mode_never_falls_back_to_intraday_beta(tmp_path):
    cfg, _ = december()
    assert OpportunityEngine(cfg)._fit_beta(NOW)["reason"] == "daily_calibration_required"
    with patch("opportunity.runtime_calibration.ComparisonHTTP"), \
            patch("opportunity.runtime_calibration.collect_stock_comparison", return_value={"status": "failed"}):
        with pytest.raises(DailyCalibrationError):
            prepare_daily_config(cfg, Mock(), clock=lambda: NOW, output_dir=tmp_path)
    assert not (tmp_path / "runtime_config.json").exists()


def test_explicit_window_rejects_different_stored_daily_window_before_network(tmp_path):
    cfg, report = december()
    legacy = replace(cfg, daily_beta_window=None)
    seven = build_daily_calibration(report, legacy, NOW, window=7)
    changed = replace(cfg, beta_calibration=seven)
    auth = Mock()
    with pytest.raises(ValueError, match="daily_beta_window"):
        prepare_daily_config(changed, auth, clock=lambda: NOW, output_dir=tmp_path)
    auth.get_access_token.assert_not_called()


@pytest.mark.parametrize("value", [True, 0, 2, 251, "20", 20.0])
def test_daily_window_requires_bounded_integer(value):
    raw = fixture()[0].to_dict()
    raw["daily_beta_window"] = value
    with pytest.raises(ValueError, match="daily_beta_window"):
        EngineConfig.from_dict(raw)
