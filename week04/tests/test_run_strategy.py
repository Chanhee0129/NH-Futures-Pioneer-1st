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
          "baseline_min_coverage": 0.75,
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


LIMIT = {"position_loss_limit": "300000"}


def test_demo_starts_only_when_everything_is_in_place():
    assert run_strategy.demo_blockers(approved(), ELIGIBLE, ENGINE, True, **LIMIT) == []


def test_demo_blocked_without_approval_flag_or_eligible_strategy():
    blockers = run_strategy.demo_blockers
    assert blockers(CONFIG, ELIGIBLE, ENGINE, True, **LIMIT)                 # unapproved, mode SHADOW
    assert blockers(approved(), ELIGIBLE, ENGINE, False, **LIMIT)            # no explicit flag
    assert blockers(approved(), None, ENGINE, True, **LIMIT)
    shadow = {"live_mode": "SHADOW", "strategy_id": "baseline_zscore", "reason": "cost"}
    assert any("SHADOW" in reason for reason in blockers(approved(), shadow, ENGINE, True, **LIMIT))
    factor = {"live_mode": "DEMO_ELIGIBLE", "strategy_id": "single:F1", "reason": "x"}
    assert blockers(approved(), factor, ENGINE, True, **LIMIT)               # not wired to the engine
    assert blockers(approved(), ELIGIBLE, {**ENGINE, "max_gross_notional": 3e8}, True, **LIMIT)


def test_demo_needs_the_same_loss_limit_and_baseline_definition_as_the_backtest():
    blockers = run_strategy.demo_blockers
    assert any("WEEK04_MAX_POSITION_LOSS_KRW" in r for r in blockers(approved(), ELIGIBLE, ENGINE, True))
    assert blockers(approved(), ELIGIBLE, ENGINE, True, position_loss_limit="500000")
    assert blockers(approved(), ELIGIBLE, ENGINE, True, position_loss_limit="abc")
    legacy = {k: v for k, v in ENGINE.items() if k != "baseline_min_coverage"}
    assert any("baseline_min_coverage" in r for r in blockers(approved(), ELIGIBLE, legacy, True, **LIMIT))


def test_halted_mode_needs_approval_but_not_an_eligible_strategy():
    halted = approved()
    halted["mode"] = "HALTED"
    shadow = {"live_mode": "SHADOW", "strategy_id": "baseline_zscore", "reason": "cost"}
    assert run_strategy.demo_blockers(halted, shadow, ENGINE, True, mode="HALTED", **LIMIT) == []
    unapproved = copy.deepcopy(CONFIG)
    unapproved["mode"] = "HALTED"
    assert run_strategy.demo_blockers(unapproved, shadow, ENGINE, True, mode="HALTED", **LIMIT)
    assert run_strategy.demo_blockers(halted, shadow, ENGINE, False, mode="HALTED", **LIMIT)   # exits are orders too


def test_env_value_reads_one_plain_setting(tmp_path):
    path = tmp_path / ".env"
    path.write_text("NH_ENV=DEMO" + chr(10) + "# c" + chr(10) + "WEEK04_MAX_POSITION_LOSS_KRW = 300000" + chr(10)
                    + "EMPTY=" + chr(10), encoding="utf-8")
    assert run_strategy.env_value(path, "WEEK04_MAX_POSITION_LOSS_KRW") == "300000"
    assert run_strategy.env_value(path, "EMPTY") is None and run_strategy.env_value(path, "MISSING") is None
    assert run_strategy.env_value(tmp_path / "none", "X") is None


def test_real_account_environment_is_rejected(tmp_path):
    path = tmp_path / "c.yaml"
    path.write_text(yaml.safe_dump({**CONFIG, "environment": "REAL"}), encoding="utf-8")
    with pytest.raises(ValueError):
        run_strategy.load_config(path)


def test_demo_mode_refused_when_config_says_shadow(capsys):
    assert run_strategy.main(["--mode", "DEMO", "--confirm-demo-orders"]) == 2
    assert "DEMO" in capsys.readouterr().err
