"""Quant spread strategy and cost model (BACKTEST). Synthetic data only."""
import numpy as np
import pandas as pd
import pytest

from week04.research import backtest as bt, data, factor_dsl as dsl, factor_selector as sel
from week04.research.factor_validator import evaluate_factor, forward_change
from week04.research.pipeline import score_strategy
from week04.tests.research_helpers import synthetic_panel

LEG_A = bt.Leg("A", 10.0, 8.5e-5, 30, tick_rule="krx_stock_futures")
LEG_B = bt.Leg("B", 50000.0, 1.45e-5, 1, tick_size=0.02, spread_ticks=4.0)
FREE = bt.Settings(slippage_ticks=0.0, cost_gate=False)


def flat_legs():
    return (bt.Leg("A", 10.0, 0.0, 30, tick_size=1e-9, spread_ticks=0.0),
            bt.Leg("B", 50000.0, 0.0, 1, tick_size=1e-9, spread_ticks=0.0))


@pytest.fixture(scope="module")
def panel():
    return synthetic_panel(days=6, bars=260, reversion=0.15, noise=0.0012)


def test_spread_is_beta_hedged_log_return(panel):
    session = panel[panel["date"] == "2026-10-02"]
    a0, b0 = session["a_close"].iloc[0], session["b_close"].iloc[0]
    expected = np.log(session["a_close"] / a0) - 1.2 * np.log(session["b_close"] / b0)
    np.testing.assert_allclose(session["spread"], expected, atol=1e-12)
    assert session["spread"].iloc[0] == 0


def test_hedge_ratio_uses_multipliers_and_integer_contracts():
    sizing = bt.choose_quantities(1.1854, 208_500.0, 840.0, LEG_A, LEG_B, bt.Settings())
    assert sizing["qb"] == 1 and isinstance(sizing["qa"], int)
    notional_a, notional_b = sizing["qa"] * 10 * 208_500, 1 * 50_000 * 840
    assert abs(notional_b / notional_a / 1.1854 - 1) == pytest.approx(sizing["hedge_error"])
    assert sizing["hedge_error"] <= 0.05 and sizing["gross_notional"] <= 100_000_000
    assert sizing["qa"] == 17


def test_infeasible_hedge_is_refused():
    hynix = bt.Leg("H", 10.0, 8.5e-5, 5, tick_rule="krx_stock_futures")
    # 1 mini (42M) needs 2.29 Hynix contracts at beta 1.45: no integer within 5 % under the notional cap
    assert bt.choose_quantities(1.45, 1_263_000.0, 840.0, hynix, LEG_B, bt.Settings()) is None
    assert bt.choose_quantities(-0.3, 200_000.0, 840.0, LEG_A, LEG_B, bt.Settings()) is None
    assert bt.choose_quantities(float("nan"), 200_000.0, 840.0, LEG_A, LEG_B, bt.Settings()) is None


def test_tick_rule_changes_at_200k():
    assert bt.krx_stock_futures_tick(199_900) == 100 and bt.krx_stock_futures_tick(200_000) == 500
    assert bt.krx_stock_futures_tick(1_263_000) == 1000


def test_mean_reversion_signal_direction(panel):
    signals = bt.BaselineZ().prepare(panel)
    z = signals["signal"]
    assert (signals.loc[z >= 2.0, "side"] <= 0).all() and (signals.loc[z <= -2.0, "side"] >= 0).all()
    assert (signals.loc[z.abs() < 2.0, "side"] == 0).all()
    assert (signals.loc[z.abs() >= 3.5, "side"] == 0).all()      # beyond the stop band: no entry
    assert (signals["side"] != 0).sum() > 0


def test_momentum_signal_follows_the_move(panel):
    signals = bt.RelativeMomentum(volume_ratio=0.0).prepare(panel)
    active = signals["side"] != 0
    assert active.sum() > 0
    assert (np.sign(signals.loc[active, "signal"]) == signals.loc[active, "side"]).all()


def test_entry_then_exit_and_fills_use_next_bar_open(panel):
    leg_a, leg_b = flat_legs()
    trades = bt.simulate(panel, bt.BaselineZ(), leg_a, leg_b, FREE)
    assert trades
    for trade in trades:
        session = panel[panel["date"] == trade["date"]].reset_index(drop=True)
        assert trade["entry_bar"] == trade["signal_bar"] + 1          # never filled on the signal bar
        assert trade["a_entry"] == pytest.approx(session["a_open"].iloc[trade["entry_bar"]])
        assert trade["exit_reason"] in {"target", "stop", "max_hold", "flatten_time", "session_end", "signal_exit"}
        assert trade["holding_bars"] <= bt.BaselineZ().max_hold + 1
        assert trade["net_pnl"] == pytest.approx(trade["frictionless_pnl"])
    assert all(t["signal_time"] < "15:00" for t in trades)


def test_no_position_left_open_at_session_end(panel):
    leg_a, leg_b = flat_legs()
    late = bt.Settings(slippage_ticks=0.0, cost_gate=False, entry_cutoff="23:59", flatten_time="23:59")
    trades = bt.simulate(panel, bt.BaselineZ(max_hold=10_000, stop_z=50.0, exit_z=0.0), leg_a, leg_b, late)
    assert any(t["exit_reason"] == "session_end" for t in trades)
    assert all("exit_time" in t for t in trades)


def test_costs_are_charged_on_both_legs_entry_and_exit(panel):
    free_a, free_b = flat_legs()
    base = bt.simulate(panel, bt.BaselineZ(), free_a, free_b, FREE)
    costly_settings = bt.Settings(slippage_ticks=0.5, cost_gate=False)
    costly = bt.simulate(panel, bt.BaselineZ(), LEG_A, LEG_B, costly_settings)
    assert len(base) == len(costly)
    for free, paid in zip(base, costly):
        na, nb = paid["qa"] * 10.0, paid["qb"] * 50000.0
        tick_a = bt.krx_stock_futures_tick(paid["a_entry_ref"])
        expected = 2 * (na * tick_a * (0.5 + 0.5) + nb * 0.02 * (2.0 + 0.5))
        assert paid["spread_slippage_cost"] == pytest.approx(expected, rel=0.02)
        assert paid["fees"] > 0
        assert paid["net_pnl"] == pytest.approx(paid["frictionless_pnl"] - paid["spread_slippage_cost"] - paid["fees"])
        assert paid["net_pnl"] < free["net_pnl"]
    side = costly[0]["side"]
    assert (costly[0]["a_entry"] - costly[0]["a_entry_ref"]) * side > 0     # bought higher / sold lower


def test_entry_refused_when_cost_exceeds_expected_profit(panel):
    gated = bt.simulate(panel, bt.BaselineZ(), LEG_A, LEG_B, bt.Settings(slippage_ticks=1.0, cost_gate=True))
    ungated = bt.simulate(panel, bt.BaselineZ(), LEG_A, LEG_B, bt.Settings(slippage_ticks=1.0, cost_gate=False))
    assert len(gated) < len(ungated)
    for trade in gated:
        assert trade["expected_gross"] > trade["estimated_round_trip_cost"] * 1.5
    impossible = bt.stress(LEG_A, tick_bps=500.0)
    assert bt.simulate(panel, bt.BaselineZ(), impossible, LEG_B, bt.Settings()) == []


def test_sessions_without_prior_beta_are_never_traded():
    panel = synthetic_panel(days=2, with_beta=False)
    leg_a, leg_b = flat_legs()
    assert bt.simulate(panel, bt.BaselineZ(), leg_a, leg_b, FREE) == []


def test_summary_marks_small_samples_unreliable(panel):
    leg_a, leg_b = flat_legs()
    trades = bt.simulate(panel, bt.BaselineZ(), leg_a, leg_b, FREE)
    summary = bt.summarize(trades, sorted(panel["date"].unique()), FREE)
    assert summary["sharpe"] is None and summary["sharpe_reliable"] is False
    assert "표본 부족" in summary["sample_warning"]
    assert summary["trades"] == len(trades)
    assert summary["net_pnl"] == pytest.approx(sum(t["net_pnl"] for t in trades))
    empty = bt.summarize([], ["2026-10-01"], FREE)
    assert empty["trades"] == 0 and empty["win_rate"] is None and empty["net_pnl"] == 0


# ---- out-of-sample hygiene

SPLITS = {"train": ["2026-10-01", "2026-10-02", "2026-10-03"], "validation": ["2026-10-04", "2026-10-05"],
          "test": ["2026-10-06"]}
SPEC = {"name": "t", "category": "spread_zscore", "hypothesis": "h", "formula": "rolling_zscore(spread, 30)",
        "expected_direction": -1, "holding_horizon": 10, "failure_conditions": "f", "generation_model": "test"}


def test_fitted_parameters_ignore_validation_and_test_data(panel):
    item = evaluate_factor(SPEC, panel, SPLITS)
    first = score_strategy("s", [item], panel, SPLITS["train"], 2.0, 10)
    changed = panel.copy()
    later = ~changed["date"].isin(SPLITS["train"])
    changed.loc[later, "spread"] += np.random.default_rng(5).normal(0, 0.01, int(later.sum()))
    item_changed = evaluate_factor(SPEC, changed, SPLITS)
    second = score_strategy("s", [item_changed], changed, SPLITS["train"], 2.0, 10)
    assert first.formulas == second.formulas and first.gamma == second.gamma
    assert item.train == item_changed.train
    assert item.splits["train"] == item_changed.splits["train"]
    assert item.splits["test"] != item_changed.splits["test"]


def test_forward_label_never_crosses_sessions(panel):
    label = forward_change(panel, 10)
    assert label.groupby(panel["date"]).apply(lambda s: s.iloc[-10:].isna().all()).all()


def test_chronological_split_has_no_overlap():
    days = [f"2026-10-{d:02d}" for d in range(1, 15)]
    split = data.split_days(days)
    assert split["train"] + split["validation"] + split["test"] == days
    assert split["train"][-1] < split["validation"][0] < split["test"][0]
    assert all(split[name] for name in split)


def test_prior_beta_uses_earlier_sessions_only(tmp_path):
    rng = np.random.default_rng(3)
    for d in range(1, 5):
        market = np.cumsum(rng.normal(0, 0.0008, 330))
        ts = pd.date_range(f"2026-10-{d:02d} 09:00", periods=330, freq="1min")
        for symbol, price in (("AAA", 100_000 * np.exp((1.0 + d) * market)), ("BBB", 800 * np.exp(market))):
            pd.DataFrame({"symbol": symbol, "date": f"2026-10-{d:02d}", "time": ts.strftime("%H:%M"),
                          "open": price, "high": price, "low": price, "close": price, "volume": 10,
                          "open_interest": 1}).to_csv(tmp_path / f"{symbol}_2026-10-{d:02d}.csv", index=False)
    panel, meta = data.build_panel([("AAA", "BBB")], directory=tmp_path, beta_days=1)
    betas = panel.groupby("date")["beta"].first()
    assert np.isnan(betas.iloc[0])                       # first session has no prior data: untradeable
    assert betas.iloc[1] == pytest.approx(2.0, abs=0.05)  # day 2 uses day 1's true beta, not its own (3.0)
    assert betas.iloc[3] == pytest.approx(4.0, abs=0.05)
    assert meta[2]["beta_sessions"] == ["2026-10-02"]


# ---- selection policy

def row(val, test, *, trades=10, kind="llm_single", stress=None, share=0.3, wf=1.0):
    summary = lambda pnl: {"trades": trades, "net_pnl": pnl, "best_day_share": share}  # noqa: E731
    return {"kind": kind, "validation": summary(val), "test": summary(test),
            "stress_test": summary(test if stress is None else stress), "walk_forward": {"net_pnl": wf}}


def test_selection_keeps_baseline_unless_llm_adds_value():
    rows = {"baseline_zscore": row(100, 100, kind="baseline"), "single:x": row(50, 500)}
    assert sel.select(rows)["strategy"] == "baseline_zscore"          # worse on validation
    rows["single:x"] = row(300, 400)
    decision = sel.select(rows)
    assert decision["strategy"] == "single:x" and decision["llm_contribution"] is True


def test_selection_goes_shadow_when_baseline_fails_costs():
    decision = sel.select({"baseline_zscore": row(0, 0, trades=0, kind="baseline"),
                           "single:x": row(900, 900, trades=2)})      # too few trades: lucky, not selected
    assert decision["strategy"] == "baseline_zscore" and decision["live_mode"] == "SHADOW"
    assert decision["challengers"][0]["accepted"] is False


def test_selection_rejects_concentrated_or_cost_fragile_strategies():
    base = row(10, 10, kind="baseline")
    assert sel.select({"baseline_zscore": base, "single:x": row(300, 400, share=0.9)})["strategy"] == "baseline_zscore"
    assert sel.select({"baseline_zscore": base, "single:x": row(300, 400, stress=-5)})["strategy"] == "baseline_zscore"
    assert sel.select({"baseline_zscore": base, "single:x": row(300, 400, wf=-1)})["strategy"] == "baseline_zscore"


def test_theta_is_chosen_on_train_only():
    grid = {1.0: {"trades": 30, "net_pnl": -5.0}, 2.0: {"trades": 9, "net_pnl": 40.0}, 3.0: {"trades": 2, "net_pnl": 99.0}}
    assert sel.choose_theta(grid) == (2.0, "train_grid")
    assert sel.choose_theta({1.0: {"trades": 30, "net_pnl": -5.0}}) == (sel.DEFAULT_THETA, "train_unprofitable_default_theta")
