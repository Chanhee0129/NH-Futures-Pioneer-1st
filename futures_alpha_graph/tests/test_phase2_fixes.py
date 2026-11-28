"""Phase 2 fixes: one test per corrected rule, plus regression checks that v1 behaviour is still reproducible."""
from __future__ import annotations

import json
import os
import stat

import numpy as np
import pandas as pd
import pytest

from futures_alpha_graph.backtest import engine
from futures_alpha_graph.factors import dsl
from futures_alpha_graph.validation import static
from futures_alpha_graph.tests.test_core import synth_frame


# ------------------------------------------------------------------------------------------- duplicates
def _ev(frames):
    idx = pd.DatetimeIndex(sorted(set().union(*[set(f["start_utc"]) for f in frames.values()])))
    return dsl.Evaluator(frames, idx), idx


def test_duplicate_requires_same_target_and_behaviour():
    frames = {"AAA": synth_frame("AAA"), "BBB": synth_frame("BBB", seed=1)}
    ev, idx = _ev(frames)
    mask = np.ones(len(idx), dtype=bool)
    small = {"factor_id": "BASE", "factor_calculation": 'cumret("AAA", 12)', "target": {"type": "single", "product": "AAA"}}
    big = {"factor_id": "NEW", "factor_calculation": 'where(gt(cumret("BBB", 3), 0), cumret("AAA", 12) - cumret("BBB", 6), 0)',
           "target": {"type": "single", "product": "AAA"}}
    pb = dsl.parse(big["factor_calculation"])
    vals_small = ev.eval(dsl.parse(small["factor_calculation"]))
    vals_big = ev.eval(pb)
    out = static.semantic_duplicate(big, pb, vals_big, [small], {"BASE": vals_small}, mask)
    assert out["duplicate_of"] is None            # v1 called this a duplicate (subtree share vs the SMALLER tree)
    same = dict(big, factor_id="NEW2")
    out2 = static.semantic_duplicate(same, pb, vals_big, [big], {"NEW": vals_big}, mask)
    assert out2["duplicate_of"] == "NEW"
    other_target = dict(big, target={"type": "single", "product": "BBB"})
    out3 = static.semantic_duplicate(other_target, pb, vals_big, [big], {"NEW": vals_big}, mask)
    assert out3["duplicate_of"] is None           # same signal, different traded product = different factor


# ------------------------------------------------------------------------------------------- NaN rule
def test_nan_share_counts_only_bars_where_target_trades():
    a = synth_frame("AAA", n=4000)
    thin = a.iloc[::2].copy()                      # product trades in only half of the bars
    thin["symbol"] = "THNZ26"
    frames = {"AAA": a, "THN": thin}
    ev, idx = _ev(frames)
    f = {"factor_id": "T", "factor_name": "t", "factor_category": "LEAD_LAG", "hypothesis": "h",
         "mathematical_formula": "x", "factor_calculation": 'cumret("AAA", 3) - ret("THN")', "expected_direction": 1,
         "prediction_horizon": 3, "target": {"type": "single", "product": "THN"}, "origin": "TRADITIONAL"}
    res = static.validate(f, research_codes={"AAA", "THN"}, ev=ev, train_mask=np.ones(len(idx), dtype=bool),
                          existing=[], existing_values={}, relation_status={}, alignment=None)
    assert res["state"] == "STATIC_PASSED", res["reasons"]
    assert res["parsed_info"]["train_nan_share_tradable_bars"] < 0.1


# ------------------------------------------------------------------------------------------- selection
def test_selection_prefers_configs_with_enough_trades():
    from futures_alpha_graph.research.pipeline import select_config
    rows = [{"h": 1, "validation_base": {"sharpe": 9.0, "net_pnl": 100, "n_trades": 5}},
            {"h": 3, "validation_base": {"sharpe": 2.0, "net_pnl": 300, "n_trades": 40}}]
    best_v1, _ = select_config(rows, 20, v2=False)
    best_v2, n = select_config(rows, 20, v2=True)
    assert best_v1["h"] == 1 and best_v2["h"] == 3 and n == 1


# ------------------------------------------------------------------------------------------- stress
def test_adverse_fill_never_better_than_base_and_same_trades():
    fr = synth_frame("AAA", n=3000)
    idx = pd.DatetimeIndex(fr["start_utc"])
    sig = pd.Series(np.random.default_rng(5).normal(0, 1, len(idx)), index=idx)
    leg = engine.Leg("AAA", 0.01, 1.0, fr)
    cfg = engine.Config(horizon=6, threshold=1.0, direction=1, window=("00:00", "23:59"))
    base = engine.run(sig, [leg], cfg, engine.Costs(0, 0, 0, "next_bar_open")).trades
    adv = engine.run(sig, [leg], cfg, engine.Costs(0, 0, 0, "adverse")).trades
    assert len(base) == len(adv) and len(base) > 10
    assert (adv["gross"].to_numpy() <= base["gross"].to_numpy() + 1e-9).all()
    old = engine.run(sig, [leg], cfg, engine.Costs(0, 0, 0, "next_bar_ohlc4")).trades
    assert (old["gross"].to_numpy() > base["gross"].to_numpy() + 1e-9).any()   # why v1 'stress' could improve gross


# ------------------------------------------------------------------------------------------- sizing
def test_pair_sizing_minimum_contracts():
    prev = dict(engine.PAIR_SIZING)
    try:
        engine.PAIR_SIZING.update({"mode": "min_contracts", "good_error": 0.10, "max_error": 0.35})
        assert engine.pair_quantities(1.1, 110_800, 123_000, 5) == (1, 1)
        engine.PAIR_SIZING.update({"mode": "min_error"})
        assert sum(engine.pair_quantities(1.1, 110_800, 123_000, 5)) > 2      # v1 behaviour (larger lots)
    finally:
        engine.PAIR_SIZING.clear()
        engine.PAIR_SIZING.update(prev)


# ------------------------------------------------------------------------------------------- snapshot integrity
def test_freeze_verify_detects_change(tmp_path, monkeypatch):
    from futures_alpha_graph.research import freeze
    monkeypatch.setattr(freeze, "RUNS", tmp_path / "runs")
    src = tmp_path / "art"
    (src / "backtest").mkdir(parents=True)
    (src / "backtest" / "x.json").write_text("{}")
    out = freeze.freeze("t1", {"backtest": src / "backtest"}, "test")
    assert freeze.verify("t1")["ok"]
    p = out / "artifacts" / "backtest" / "x.json"
    os.chmod(p, stat.S_IWRITE | stat.S_IREAD)
    p.write_text('{"changed": 1}')
    assert not freeze.verify("t1")["ok"]
    with pytest.raises(SystemExit):
        freeze.freeze("t1", {"backtest": src / "backtest"}, "again")


# ------------------------------------------------------------------------------------------- regression
def test_v1_snapshot_is_intact():
    from futures_alpha_graph.research import freeze
    if not (freeze.RUNS / "v1_20261129_0250").exists():
        pytest.skip("v1 snapshot not present in this checkout")
    assert freeze.verify("v1_20261129_0250")["ok"]


def test_config_v2_differs_from_v1_only_in_declared_fields():
    from futures_alpha_graph.settings import CONFIGS
    v1 = json.loads((CONFIGS / "research.json").read_text(encoding="utf-8"))
    v2 = json.loads((CONFIGS / "research_v2.json").read_text(encoding="utf-8"))
    changed = {k for k in set(v1) | set(v2) if v1.get(k) != v2.get(k)} - {"_comment"}
    assert changed == {"costs", "baseline_cap", "version", "pair_sizing"}
    assert v1["costs"]["base"] == v2["costs"]["base"]
    s1, s2 = dict(v1["costs"]["stressed"]), dict(v2["costs"]["stressed"])
    assert s1.pop("fill") == "next_bar_ohlc4" and s2.pop("fill") == "adverse" and s1 == s2


# ------------------------------------------------------------------------------------------- cost sensitivity
def test_pct_notional_cost_and_no_fee_without_position_change():
    fr = synth_frame("AAA", n=600)
    idx = pd.DatetimeIndex(fr["start_utc"])
    sig = pd.Series(0.0, index=idx)
    sig.iloc[400] = 50.0
    leg = engine.Leg("AAA", 0.01, 1.0, fr)                   # multiplier 100
    cfg = engine.Config(horizon=2, threshold=1.0, direction=1, window=("00:00", "23:59"))
    t = engine.run(sig, [leg], cfg, engine.Costs(0, 0, 0, "next_bar_open", 0.00025)).trades.iloc[0]
    expected = 0.00025 * 100 * (fr["open"].iloc[401] + fr["open"].iloc[403])
    assert t["cost"] == pytest.approx(expected)
    from futures_alpha_graph.backtest import portfolio as pf
    scores = pd.DataFrame(np.tile(np.arange(20.0), (10, 1)), index=pd.date_range("2026-07-01", periods=10, tz="UTC"),
                          columns=[f"P{i}" for i in range(20)])          # identical ranking every day
    res, _ = pf.run_portfolio(scores, scores * 0, pd.Series(0.001, index=scores.columns), long_only=False)
    assert res["cost"].iloc[1:].sum() == 0                  # unchanged positions are never charged
