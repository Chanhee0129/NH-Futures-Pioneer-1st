"""Factor DSL: only causal, whitelisted, dimensionless expressions are accepted."""
import numpy as np
import pandas as pd
import pytest

from week04.research import factor_dsl as dsl
from week04.research.factor_validator import evaluate_factor
from week04.tests.research_helpers import synthetic_panel


@pytest.fixture(scope="module")
def panel():
    return synthetic_panel()


def spec(formula, **extra):
    return {"name": "t", "category": "spread_zscore", "hypothesis": "h", "formula": formula,
            "expected_direction": -1, "holding_horizon": 10, "failure_conditions": "f",
            "generation_model": "test", **extra}


SPLITS = {"train": ["2026-10-01", "2026-10-02", "2026-10-03"], "validation": ["2026-10-04", "2026-10-05"],
          "test": ["2026-10-06"]}


# ---- future data cannot be referenced

@pytest.mark.parametrize("formula", [
    "lag(spread, -1)", "lag(spread, 0)", "delta(spread, -5)", "log_return(a_close, -1)",
    "rolling_mean(spread, -3)", "rolling_zscore(spread, 0)", "rolling_zscore(spread, 1)",
    "lag(spread, 1.5)", "lag(spread, a_close)", "rolling_std(spread, 100000)"])
def test_negative_or_invalid_lag_and_window_rejected(formula):
    with pytest.raises(dsl.DSLError):
        dsl.parse(formula)


@pytest.mark.parametrize("formula", [
    "rolling_zscore(spread, 60)", "delta(spread, 10) / rolling_std(spread, 30)",
    "rolling_corr(log_return(a_close, 1), log_return(b_close, 1), 30)",
    "ema(spread, 20) - rolling_mean(spread, 60)", "since_open(log(a_close)) - since_open(log(b_close))",
    "rolling_beta(log_return(a_close, 1), log_return(b_close, 1), 40) * tod"])
def test_values_do_not_change_when_future_bars_are_removed(panel, formula):
    node = dsl.parse(formula)
    session = panel[panel["date"] == "2026-10-02"]
    assert dsl.causality_violations(node, session, checks=25) == 0
    full = dsl.evaluate_session(node, session)
    for cut in (61, 97, 150):
        part = dsl.evaluate_session(node, session.iloc[:cut])
        pd.testing.assert_series_equal(part, full.iloc[:cut], check_names=False)


def test_changing_future_bars_does_not_change_past_values(panel):
    node = dsl.parse("rolling_zscore(spread, 30) * log(rolling_sum(a_volume, 5) / rolling_sum(b_volume, 5))")
    session = panel[panel["date"] == "2026-10-03"].copy()
    before = dsl.evaluate_session(node, session)
    session.iloc[120:, session.columns.get_loc("spread")] += 5.0
    session.iloc[120:, session.columns.get_loc("a_volume")] *= 9.0
    after = dsl.evaluate_session(node, session)
    pd.testing.assert_series_equal(before.iloc[:120], after.iloc[:120])


def test_sessions_are_independent(panel):
    node = dsl.parse("rolling_mean(delta(spread, 1), 20)")
    whole = dsl.evaluate(node, panel)
    for day, frame in panel.groupby("date"):
        pd.testing.assert_series_equal(whole.loc[frame.index], dsl.evaluate_session(node, frame))
    assert whole.groupby(panel["date"]).apply(lambda s: s.iloc[:20].isna().all()).all()


# ---- unsafe or malformed expressions

@pytest.mark.parametrize("formula", [
    "eval('1')", "exec('x=1')", "__import__('os').system('dir')", "open('x')", "spread.shift(-1)",
    "spread[1:]", "lambda: 1", "spread if tod > 0.5 else 0", "spread > 0", "spread ** 2", "'spread'",
    "rolling_mean(spread, w=5)", "rolling_mean(*[spread, 5])", "unknown_column", "foo(spread)",
    "add(spread, 1)", "", "   ", "1 + 2", "3", "rolling_mean(spread)", "spread;import os", "spread\nspread",
    "True", "nan", "x" * 500])
def test_invalid_expressions_rejected(formula):
    with pytest.raises(dsl.DSLError):
        dsl.parse(formula)


@pytest.mark.parametrize("formula", [
    "a_close", "a_volume", "a_close + a_volume", "a_close * b_close", "rolling_mean(a_close, 5)",
    "a_close - 100", "log(log(a_close))", "tod / a_close", "clip(a_close, 0, 1)",
    "rolling_beta(a_close, a_volume, 20)", "log(a_close) - log(a_volume)"])
def test_dimension_errors_rejected(formula):
    with pytest.raises(dsl.DSLError):
        dsl.parse(formula)


def test_complexity_limits():
    deep = "spread"
    for _ in range(12):
        deep = f"abs({deep})"
    with pytest.raises(dsl.DSLError):
        dsl.parse(deep)
    with pytest.raises(dsl.DSLError):   # lookback beyond the limit
        dsl.parse("rolling_mean(rolling_mean(spread, 200), 200)")


# ---- numerical safety

def test_division_by_zero_gives_nan_not_inf(panel):
    session = panel[panel["date"] == "2026-10-01"].copy()
    session["a_volume"] = 0.0
    for formula in ("log_return(b_volume, 1) / log_return(a_volume, 1)",
                    "rolling_sum(b_volume, 5) / rolling_sum(a_volume, 5)", "log(rolling_sum(a_volume, 5) / rolling_sum(b_volume, 5))"):
        values = dsl.evaluate_session(dsl.parse(formula), session)
        assert not np.isinf(values).any()
        assert values.isna().all()


def test_zero_variance_gives_nan(panel):
    session = panel[panel["date"] == "2026-10-01"].copy()
    session["spread"] = 0.001
    for formula in ("rolling_zscore(spread, 20)", "rolling_corr(spread, tod, 20)", "rolling_beta(tod, spread, 20)"):
        values = dsl.evaluate_session(dsl.parse(formula), session)
        assert values.isna().all() and not np.isinf(values).any()


def test_nan_and_inf_inputs_never_produce_inf(panel):
    session = panel[panel["date"] == "2026-10-01"].copy()
    session.iloc[40, session.columns.get_loc("a_close")] = np.nan
    session.iloc[80, session.columns.get_loc("b_close")] = np.inf
    session.iloc[90, session.columns.get_loc("a_close")] = -5.0
    values = dsl.evaluate_session(
        dsl.parse("rolling_zscore(log_return(a_close, 1) - log_return(b_close, 1), 10)"), session)
    assert not np.isinf(values).any()
    assert values.iloc[40:50].isna().all() and values.iloc[90:100].isna().all()
    assert values.iloc[150:].notna().all()


def test_insufficient_history_blocks_the_signal(panel):
    from week04.research import backtest as bt
    session = panel[panel["date"] == "2026-10-02"].iloc[:59]
    assert dsl.evaluate_session(dsl.parse("rolling_zscore(spread, 60)"), session).isna().all()
    assert (bt.BaselineZ().prepare(session)["side"] == 0).all()


# ---- identity, duplicates, determinism

def test_canonical_form_and_hash():
    a, b = dsl.parse("delta(spread, 5) + rolling_mean(spread, 10)"), dsl.parse("rolling_mean(spread,10)+delta(spread,5)")
    assert dsl.canonical(a) == dsl.canonical(b) and dsl.factor_hash(a) == dsl.factor_hash(b)
    assert dsl.factor_hash(a) != dsl.factor_hash(dsl.parse("delta(spread, 6) + rolling_mean(spread, 10)"))
    assert dsl.canonical(dsl.parse("-(-spread)")) == "spread"
    assert dsl.canonical(dsl.parse("spread - tod")) != dsl.canonical(dsl.parse("tod - spread"))


def test_duplicate_factors_detected(panel):
    first = evaluate_factor(spec("rolling_zscore(spread, 60)"), panel, SPLITS)
    assert first.status == "valid"
    same = evaluate_factor(spec("rolling_zscore(spread,60)"), panel, SPLITS, [first])
    assert same.status == "duplicate" and same.duplicate_of == first.spec["factor_id"]
    scaled = evaluate_factor(spec("rolling_zscore(spread, 60) * 2"), panel, SPLITS, [first])
    assert scaled.status == "duplicate" and "상관" in scaled.reason
    different = evaluate_factor(spec("rolling_zscore(log(rolling_sum(a_volume, 5) / rolling_sum(b_volume, 5)), 60)"),
                                panel, SPLITS, [first])
    assert different.status == "valid"


def test_evaluation_is_deterministic(panel):
    node = dsl.parse("rolling_corr(delta(spread, 1), lag(spread, 1), 30) * rolling_zscore(spread, 30)")
    first, second = dsl.evaluate(node, panel), dsl.evaluate(dsl.parse(dsl.canonical(node).replace(
        "mul(", "mul(")), panel) if False else dsl.evaluate(node, panel.copy())
    pd.testing.assert_series_equal(first, second)
    record_a = evaluate_factor(spec("rolling_zscore(spread, 60)"), panel, SPLITS).record()
    record_b = evaluate_factor(spec("rolling_zscore(spread, 60)"), panel, SPLITS).record()
    assert record_a == record_b


def test_invalid_specs_are_recorded_not_raised(panel):
    assert evaluate_factor(spec("lag(spread, -1)"), panel, SPLITS).status == "invalid"
    assert evaluate_factor(spec("rolling_zscore(spread, 60)", expected_direction=0), panel, SPLITS).status == "invalid"
    assert evaluate_factor(spec("rolling_zscore(spread, 60)", holding_horizon=7), panel, SPLITS).status == "invalid"
    assert evaluate_factor({"formula": None}, panel, SPLITS).status == "invalid"
    assert evaluate_factor(spec("rolling_zscore(spread, 240)"), panel, SPLITS).status == "invalid"   # never defined
