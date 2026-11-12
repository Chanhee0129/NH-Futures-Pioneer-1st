"""Mode dispatcher: DEMO orders start only with approval, an eligible strategy and limits in range."""
import copy
import importlib.util
from pathlib import Path

import pytest
import yaml

WEEK04 = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("week04_run_strategy", WEEK04 / "run_strategy.py")
run_strategy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run_strategy)

CONFIG = yaml.safe_load((WEEK04 / "config" / "domestic_demo.yaml").read_text(encoding="utf-8"))
ENGINE = {"stock": {"max_contracts": 30}, "index": {"max_contracts": 1}, "max_gross_notional": 1e8,
          "max_hedge_error": 0.05, "max_holding_seconds": 1800, "max_quote_age_seconds": 5.0,
          "max_quote_skew_seconds": 2.0, "stop_z": 3.5, "slippage_ticks": 1.0, "cost_buffer": 1.5, "entry_z": 2.0}
ELIGIBLE = {"live_mode": "DEMO_ELIGIBLE", "strategy_id": "baseline_zscore", "reason": "ok"}


def approved():
    config = copy.deepcopy(CONFIG)
    config["mode"] = "DEMO"
    config["demo"] = {"orders_approved": True, "approved_by": "user", "approved_at": "2026-11-12T10:00:00+09:00",
                      "approved_scope": "1 mini + hedge"}
    return config


def test_committed_config_is_shadow_and_unapproved():
    assert CONFIG["mode"] == "SHADOW" and CONFIG["environment"] == "DEMO"
    assert CONFIG["demo"]["orders_approved"] is False


def test_engine_limits_within_risk_limits():
    assert run_strategy.limit_violations(ENGINE, CONFIG["risk"]) == []


@pytest.mark.parametrize("key,value", [("max_gross_notional", 2e8), ("max_hedge_error", 0.2), ("stop_z", 9.0),
                                       ("slippage_ticks", 0.0), ("cost_buffer", 1.0), ("entry_z", 1.0),
                                       ("max_holding_seconds", 7200)])
def test_looser_engine_limits_are_reported(key, value):
    assert run_strategy.limit_violations({**ENGINE, key: value}, CONFIG["risk"])


def test_demo_starts_only_when_everything_is_in_place():
    assert run_strategy.demo_blockers(approved(), ELIGIBLE, ENGINE, True) == []


def test_demo_blocked_without_approval_flag_or_eligible_strategy():
    assert run_strategy.demo_blockers(CONFIG, ELIGIBLE, ENGINE, True)                 # unapproved, mode SHADOW
    assert run_strategy.demo_blockers(approved(), ELIGIBLE, ENGINE, False)            # no explicit flag
    assert run_strategy.demo_blockers(approved(), None, ENGINE, True)
    shadow = {"live_mode": "SHADOW", "strategy_id": "baseline_zscore", "reason": "cost"}
    assert any("SHADOW" in reason for reason in run_strategy.demo_blockers(approved(), shadow, ENGINE, True))
    factor = {"live_mode": "DEMO_ELIGIBLE", "strategy_id": "single:F1", "reason": "x"}
    assert run_strategy.demo_blockers(approved(), factor, ENGINE, True)               # not wired to the engine
    assert run_strategy.demo_blockers(approved(), ELIGIBLE, {**ENGINE, "max_gross_notional": 3e8}, True)


def test_real_account_environment_is_rejected(tmp_path):
    path = tmp_path / "c.yaml"
    path.write_text(yaml.safe_dump({**CONFIG, "environment": "REAL"}), encoding="utf-8")
    with pytest.raises(ValueError):
        run_strategy.load_config(path)


def test_demo_mode_refused_when_config_says_shadow(capsys):
    assert run_strategy.main(["--mode", "DEMO", "--confirm-demo-orders"]) == 2
    assert "DEMO" in capsys.readouterr().err
