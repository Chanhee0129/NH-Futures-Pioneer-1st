"""Diagnostics re-score frozen arms only; Test dates never appear. Synthetic data."""
import json

from week05.european_open.core import read_bars, read_sessions
from week05.european_open.market_study import diagnostics as D
from week05.european_open.market_study.study import arms
from week05.european_open.run_research import screened_sessions, split
from week05.european_open.sample_data import make_synthetic


def test_cost_grid_is_full_factorial_and_monotone(tmp_path):
    b, s = make_synthetic(tmp_path, days=40)
    bars, sessions = read_bars(b), read_sessions(s)
    idx, eligible, _ = screened_sessions(bars, sessions)
    sets = split(eligible)
    grid = D.cost_grid(sets, idx, arms())
    per = len(D.FEE_PER_SIDE) * len(D.SPREAD_TICKS) * len(D.SLIP_TICKS_PER_SIDE)
    assert len(grid) == 2 * 3 * per
    b1 = [r for r in grid if r["arm"] == "B1_baseline_breakout" and r["split"] == "train"
          and r["spread"] == "spread_1tick_min" and r["slippage"] == "slip_0"]
    nets = [r["net_usd"] for r in sorted(b1, key=lambda r: r["round_trip_usd"])]
    assert nets == sorted(nets, reverse=True)


def test_main_never_scores_test_dates(tmp_path):
    b, s = make_synthetic(tmp_path / "d", days=40)
    rep = D.main(["--bars", str(b), "--sessions", str(s), "--out", str(tmp_path / "o")])
    assert rep["oos_consumed"] is False and rep["orders_sent"] == 0
    bars, sessions = read_bars(b), read_sessions(s)
    _, eligible, _ = screened_sessions(bars, sessions)
    test_dates = {x.london_date.isoformat() for x in split(eligible)["test"]}
    assert not any(d in json.dumps(rep) for d in test_dates)
