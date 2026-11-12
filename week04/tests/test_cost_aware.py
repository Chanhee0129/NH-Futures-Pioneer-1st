"""Cost-aware adaptive spread: data gaps, shared beta, risk limits, OU, expectancy, parity.
Synthetic data only; no network, no broker."""
from dataclasses import replace
from datetime import datetime, timedelta
import math
from pathlib import Path
import sys

import numpy as np
import pandas as pd
import pytest

from week04.research import adaptive, backtest as bt, expectancy as ex, factor_dsl as dsl, ou, panel as P, sim
from week04.research import adaptive_report, parity

ENGINE = Path(__file__).resolve().parents[1] / "Opportunity Engine"
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))
from opportunity import hedge_beta  # noqa: E402
from opportunity.engine import OpportunityEngine  # noqa: E402
from opportunity.models import KST, EngineConfig, Instrument, MarketLeg, PairSnapshot  # noqa: E402
from opportunity.stock_comparison_analysis import _fit  # noqa: E402

LEG_A = bt.Leg("A", 10.0, 8.5e-5, 30, tick_size=100.0, spread_ticks=1.0)
LEG_B = bt.Leg("B", 50_000.0, 1.45e-5, 1, tick_size=0.02, spread_ticks=4.0)
FREE_A = bt.Leg("A", 10.0, 0.0, 30, tick_size=1e-9, spread_ticks=0.0)
FREE_B = bt.Leg("B", 50_000.0, 0.0, 1, tick_size=1e-9, spread_ticks=0.0)
DAYS = [f"2026-10-{d:02d}" for d in (5, 6, 7, 8, 9, 12, 13, 14, 15, 16, 19, 20)]


def write_universe(tmp, *, gap_day="2026-10-08", gap=(120, 150), beta=1.2, seed=3, reversion=0.1, noise=0.0008):
    """Two synthetic contracts with one 30-minute outage; returns (minute_dir, daily_dir)."""
    minute, daily = tmp / "minute", tmp / "daily"
    minute.mkdir()
    daily.mkdir()
    rng = np.random.default_rng(seed)
    closes = {"AAA": [], "BBB": []}
    a0, b0 = 180_000.0, 800.0
    for back in range(40, 0, -1):             # daily history before the first session
        day = (pd.Timestamp(DAYS[0]) - pd.Timedelta(days=back)).strftime("%Y-%m-%d")
        if pd.Timestamp(day).weekday() >= 5:
            continue
        market = rng.normal(0, 0.012)
        b0 *= 1 + market
        a0 *= 1 + beta * market + rng.normal(0, 0.003)
        closes["AAA"].append((day, a0, 1000))
        closes["BBB"].append((day, b0, 1000))
    for day in DAYS:
        market = np.cumsum(rng.normal(0, 0.0004, P.SESSION_MINUTES))
        residual = np.zeros(P.SESSION_MINUTES)
        for i in range(1, P.SESSION_MINUTES):
            residual[i] = (1 - reversion) * residual[i - 1] + rng.normal(0, noise)
        b = b0 * (1 + market)
        a = a0 * (1 + beta * market + residual)
        ts = P.session_grid(day)
        keep = np.ones(P.SESSION_MINUTES, dtype=bool)
        if day == gap_day:
            keep[gap[0]:gap[1]] = False
        for symbol, price in (("AAA", a), ("BBB", b)):
            frame = pd.DataFrame({"symbol": symbol, "date": day, "time": ts.strftime("%H:%M"),
                                  "open": np.concatenate([[price[0]], price[:-1]]), "high": price, "low": price,
                                  "close": price, "volume": 100, "open_interest": 1})[keep]
            frame.to_csv(minute / f"{symbol}_{day}.csv", index=False)
        a0, b0 = float(a[-1]), float(b[-1])
        closes["AAA"].append((day, a0, 1000))
        closes["BBB"].append((day, b0, 1000))
    for symbol, rows in closes.items():
        pd.DataFrame(rows, columns=["date", "close", "volume"]).assign(symbol=symbol)[
            ["symbol", "date", "close", "volume"]].to_csv(daily / f"{symbol}.csv", index=False)
    return minute, daily


@pytest.fixture(scope="module")
def universe(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("universe")
    minute, daily = write_universe(tmp)
    leg = lambda s: P.LegSpec(s, ((s, None),), s)  # noqa: E731
    sessions, report = P.build(leg("AAA"), leg("BBB"), days=DAYS, minute_dir=minute, daily_dir=daily)
    return sessions, report, P.with_spread(sessions, "daily_ols_20")


# ---------------------------------------------------------------- shared beta

def test_engine_and_research_share_one_ols():
    rng = np.random.default_rng(1)
    xs = list(rng.normal(0, 0.01, 20))
    ys = [1.3 * x + e for x, e in zip(xs, rng.normal(0, 0.002, 20))]
    engine, shared = _fit(xs, ys), hedge_beta.ols_fit(xs, ys)
    assert engine["beta"] == shared["beta"] and engine["r_squared"] == shared["r_squared"]
    assert shared["beta"] == pytest.approx(np.polyfit(xs, ys, 1)[0], rel=1e-12)


def test_huber_resists_an_outlier_and_ewma_follows_recent_data():
    rng = np.random.default_rng(2)
    xs = list(rng.normal(0, 0.01, 200))
    ys = [1.0 * x + e for x, e in zip(xs, rng.normal(0, 0.0005, 200))]
    ys[10] += 0.5
    xs[10] = 0.05
    assert abs(hedge_beta.huber_fit(xs, ys)["beta"] - 1.0) < abs(hedge_beta.ols_fit(xs, ys)["beta"] - 1.0)
    xs2 = list(rng.normal(0, 0.01, 400))
    ys2 = [(0.5 if i < 200 else 1.5) * x for i, x in enumerate(xs2)]
    assert hedge_beta.ewma_fit(xs2, ys2, halflife=30)["beta"] == pytest.approx(1.5, abs=0.05)
    assert hedge_beta.ols_fit(xs2, ys2)["beta"] == pytest.approx(1.0, abs=0.2)
    assert hedge_beta.ols_fit([0.0] * 5, [0.0] * 5)["ready"] is False
    with pytest.raises(ValueError):
        hedge_beta.ols_fit([1.0], [1.0, 2.0])


def test_daily_beta_uses_only_closes_before_the_session(universe):
    sessions, report, _ = universe
    daily_a, daily_b = P.load_daily("AAA", Path(report["quality"][0]["symbol"] and sessions and
                                                str(Path(__file__))).parent), None
    row = next(r for r in report["sessions"] if r["date"] == DAYS[5])
    assert row["beta_daily_ols_20"] == pytest.approx(1.2, abs=0.15)
    first = report["sessions"][0]
    assert first["beta_m5_ols_5d"] is None            # no prior intraday session exists yet
    assert first["beta_daily_ols_20"] is not None     # but 20 daily returns before it do


def test_estimator_is_chosen_on_train_and_keeps_the_engine_one_within_tolerance(universe):
    sessions, _, _ = universe
    chosen, info = P.choose_estimator(sessions, DAYS[:6])
    assert chosen in P.BETA_ESTIMATORS and info["common_train_sessions"] >= 3
    scores = info["scores_residual_std_5min"]
    if scores["daily_ols_20"] <= min(v for v in scores.values() if v) * 1.02:
        assert chosen == "daily_ols_20"


# ---------------------------------------------------------------- gaps and contracts

def test_thirty_minute_outage_is_missing_rows_not_consecutive_bars(universe):
    _, report, panel = universe
    day = panel[panel["date"] == "2026-10-08"]
    assert len(day) == P.SESSION_MINUTES
    assert (~day["present"]).sum() == 30 and day.loc[~day["present"], "a_close"].isna().all()
    quality = next(q for q in report["quality"] if q["date"] == "2026-10-08" and q["leg"] == "a")
    assert quality["max_gap_minutes"] == 30 and quality["gap_count"] == 1 and quality["gaps_10min_or_more"] == 1
    z = dsl.evaluate(dsl.parse(ex.FEATURES["z60"]), day, coverage=ex.COVERAGE)
    start = int(np.flatnonzero(~day["present"].to_numpy())[0])
    assert z.iloc[start:start + 30].isna().all()                 # nothing is computed inside the gap
    strict = dsl.evaluate(dsl.parse(ex.FEATURES["z60"]), day, coverage=1.0)
    assert strict.iloc[start + 30:start + 60].isna().all()       # a full window refuses to span it
    assert z.iloc[start + 30:start + 60].notna().sum() == 0      # 30 of 60 minutes present < 75 % coverage
    assert z.iloc[start + 46:start + 80].notna().any()           # resumes once 45 of the last 60 exist


def test_coverage_never_changes_values_on_complete_windows(universe):
    _, _, panel = universe
    day = panel[panel["date"] == DAYS[0]]
    node = dsl.parse("rolling_zscore(spread, 30)")
    full, loose = dsl.evaluate(node, day), dsl.evaluate(node, day, coverage=0.75)
    pd.testing.assert_series_equal(full.dropna(), loose.loc[full.dropna().index])
    with pytest.raises(dsl.DSLError):
        dsl.evaluate(node, day, coverage=0.2)


def test_contract_map_links_research_and_order_contracts(tmp_path):
    minute, daily = write_universe(tmp_path)
    for path in minute.glob("AAA_*.csv"):       # pretend AAA rolls: old contract until the 9th
        if path.stem.split("_")[1] > "2026-10-09":
            path.rename(minute / path.name.replace("AAA", "AAC"))
    (daily / "AAC.csv").write_text((daily / "AAA.csv").read_text())
    leg_a = P.LegSpec("a", (("AAA", "2026-10-09"), ("AAC", None)), "AAC")
    leg_b = P.LegSpec("b", (("BBB", None),), "BBB")
    _, report = P.build(leg_a, leg_b, days=DAYS, minute_dir=minute, daily_dir=daily)
    mapping = {row["date"]: row for row in report["contract_map"]}
    assert mapping["2026-10-09"]["research_contract_a"] == "AAA" and not mapping["2026-10-09"]["same_as_order_contract"]
    assert mapping["2026-10-12"]["research_contract_a"] == "AAC" and mapping["2026-10-12"]["same_as_order_contract"]
    assert all(row["order_contract_a"] == "AAC" for row in report["contract_map"])


# ---------------------------------------------------------------- simulator and risk limits

def one_session(panel, day=DAYS[4]):
    return panel[panel["date"] == day].reset_index(drop=True)


def manual_signal(frame, minute, side=1, target=np.nan, stop=0.01, horizon=30):
    out = pd.DataFrame({"side": 0.0, "target": np.nan, "stop": np.nan, "horizon": horizon, "rearm": True},
                       index=frame.index)
    out.loc[minute, ["side", "target", "stop"]] = [side, target, stop]
    return out


def test_no_entry_is_filled_when_the_next_minute_is_missing(universe):
    _, _, panel = universe
    frame = one_session(panel, "2026-10-08")
    gap_start = int(np.flatnonzero(~frame["present"].to_numpy())[0])
    trades, info = sim.simulate(frame, manual_signal(frame, gap_start - 1), FREE_A, FREE_B, bt.Settings(slippage_ticks=0),
                                sim.Risk(max_loss_per_trade=None))
    assert trades == [] and info["rejected"] == {"next_minute_missing": 1}


def test_exit_waits_for_the_first_bar_after_a_gap_and_time_is_real(universe):
    _, _, panel = universe
    frame = one_session(panel, "2026-10-08")
    gap_start = int(np.flatnonzero(~frame["present"].to_numpy())[0])
    signal = manual_signal(frame, gap_start - 11, horizon=10)
    trades, _ = sim.simulate(frame, signal, FREE_A, FREE_B, bt.Settings(slippage_ticks=0), sim.Risk(max_loss_per_trade=None))
    trade = trades[0]
    assert trade["exit_reason"] == "max_hold" and trade["entry_minute"] == gap_start - 10
    assert trade["exit_minute"] == gap_start + 30            # first present minute after the outage
    assert trade["trigger_minute"] == gap_start - 1 and trade["exit_delay_minutes"] == 30
    assert trade["holding_bars"] == 40                       # minutes on the clock, not bars seen
    assert trade["a_exit"] == pytest.approx(frame["a_open"].iloc[gap_start + 30])


def test_net_equals_frictionless_minus_costs_and_costs_are_counted_once(universe):
    _, _, panel = universe
    frame = one_session(panel)
    signal = manual_signal(frame, 100, horizon=20)
    free, _ = sim.simulate(frame, signal, FREE_A, FREE_B, bt.Settings(slippage_ticks=0), sim.Risk(max_loss_per_trade=None))
    paid, _ = sim.simulate(frame, signal, LEG_A, LEG_B, bt.Settings(slippage_ticks=0.5), sim.Risk(max_loss_per_trade=None))
    f, p = free[0], paid[0]
    assert p["frictionless_pnl"] == pytest.approx(f["net_pnl"])           # same unadjusted opens
    assert p["net_pnl"] == pytest.approx(p["frictionless_pnl"] - p["spread_slippage_cost"] - p["fees"])
    na, nb = p["qa"] * 10.0, p["qb"] * 50_000.0
    assert p["spread_slippage_cost"] == pytest.approx(2 * (na * 100 * 1.0 + nb * 0.02 * 2.5))
    estimate = bt.round_trip_cost(p["qa"], p["qb"], frame["a_close"].iloc[100], frame["b_close"].iloc[100],
                                  LEG_A, LEG_B, bt.Settings(slippage_ticks=0.5))
    assert p["spread_slippage_cost"] + p["fees"] == pytest.approx(estimate["total"], rel=0.01)


def test_trade_whose_planned_loss_exceeds_the_limit_is_refused(universe):
    _, _, panel = universe
    frame = one_session(panel)
    wide, tight = manual_signal(frame, 100, stop=0.05), manual_signal(frame, 100, stop=0.001)
    settings = bt.Settings(slippage_ticks=0.5)
    refused, info = sim.simulate(frame, wide, LEG_A, LEG_B, settings, sim.Risk(max_loss_per_trade=300_000))
    assert refused == [] and info["rejected"] == {"position_loss_limit": 1}
    taken, _ = sim.simulate(frame, tight, LEG_A, LEG_B, settings, sim.Risk(max_loss_per_trade=300_000))
    assert len(taken) == 1
    no_stop, info = sim.simulate(frame, manual_signal(frame, 100, stop=np.nan), LEG_A, LEG_B, settings, sim.Risk())
    assert no_stop == [] and info["rejected"] == {"no_stop_defined": 1}


def test_daily_loss_limit_stops_new_entries(universe):
    _, _, panel = universe
    frame = one_session(panel)
    signal = pd.DataFrame({"side": 0.0, "target": np.nan, "stop": 0.002, "horizon": 5, "rearm": True}, index=frame.index)
    signal.loc[[60, 90, 120, 150, 180, 210], "side"] = 1.0
    costly = replace(LEG_A, tick_size=2000.0)          # every round trip loses a lot
    risk = sim.Risk(max_loss_per_trade=None, daily_loss_limit=600_000)
    limited, info = sim.simulate(frame, signal, costly, LEG_B, bt.Settings(slippage_ticks=0.5), risk)
    unlimited, _ = sim.simulate(frame, signal, costly, LEG_B, bt.Settings(slippage_ticks=0.5),
                                replace(risk, daily_loss_limit=None))
    assert len(unlimited) == 6 and len(limited) < 6 and info["rejected"]["daily_loss_limit"] == 1
    assert sum(t["net_pnl"] for t in limited[:-1]) > -600_000 >= sum(t["net_pnl"] for t in limited)


def test_labels_match_the_sequential_simulator(universe):
    _, _, panel = universe
    frame = one_session(panel)
    events = pd.DataFrame({"side": [1.0], "target": [0.002], "stop": [0.004], "horizon": [20]}, index=[150])
    labels = sim.label_events(frame, events, LEG_A, LEG_B, bt.Settings(), sim.Risk(max_loss_per_trade=None))
    signal = manual_signal(frame, 150, target=0.002, stop=0.004, horizon=20)
    trades, _ = sim.simulate(frame, signal, LEG_A, LEG_B, bt.Settings(), sim.Risk(max_loss_per_trade=None))
    assert labels.loc[150, "net"] == pytest.approx(trades[0]["net_pnl"])
    assert labels.loc[150, "frictionless"] - labels.loc[150, "cost"] == pytest.approx(labels.loc[150, "net"])


# ---------------------------------------------------------------- mean reversion

def ou_frame(kappa, sigma, days=6, seed=5):
    rng = np.random.default_rng(seed)
    frames = []
    for d in range(days):
        s = np.zeros(P.SESSION_MINUTES)
        for i in range(1, P.SESSION_MINUTES):
            s[i] = s[i - 1] * math.exp(-kappa) + sigma * math.sqrt(1 - math.exp(-2 * kappa)) * rng.standard_normal()
        frames.append(pd.DataFrame({"date": f"2026-09-{d + 1:02d}", "spread": s, "beta": 1.0,
                                    "tod": np.arange(P.SESSION_MINUTES) / P.SESSION_MINUTES}))
    return pd.concat(frames, ignore_index=True)


def test_ou_parameters_are_recovered_and_gaps_do_not_form_transitions():
    panel = ou_frame(kappa=0.07, sigma=0.002)
    result = ou.diagnose(panel)
    assert result["mean_reversion_valid"] and result["half_life_minutes"] == pytest.approx(math.log(2) / 0.07, rel=0.25)
    assert result["ou_sigma_equilibrium_bps"] == pytest.approx(20.0, rel=0.2)
    holed = panel.copy()
    holed.loc[holed.index % 7 == 0, "spread"] = np.nan
    assert ou.diagnose(holed)["transitions"] < result["transitions"]


def test_random_walk_gets_no_half_life():
    rng = np.random.default_rng(9)
    frames = [pd.DataFrame({"date": f"2026-09-{d + 1:02d}", "spread": np.cumsum(rng.normal(0, 0.0003, P.SESSION_MINUTES)),
                            "beta": 1.0, "tod": np.arange(P.SESSION_MINUTES) / P.SESSION_MINUTES}) for d in range(6)]
    result = ou.diagnose(pd.concat(frames, ignore_index=True))
    assert result["adf_reject_5pct_share"] <= 0.34
    assert ou.ou_parameters({"slope": 1.01, "intercept": 0.0, "resid_std": 1.0}) is None
    assert ou.ou_parameters({"slope": -0.2, "intercept": 0.0, "resid_std": 1.0}) is None
    assert ou.ou_parameters(None) is None


def test_optimal_levels_are_deterministic_and_vanish_when_cost_is_too_high():
    rows_a, best_a = ou.optimal_boundaries(0.07, 0.002, 0.0005, paths=4000)
    rows_b, best_b = ou.optimal_boundaries(0.07, 0.002, 0.0005, paths=4000)
    assert rows_a == rows_b                                             # fixed seed
    assert best_a[30] is not None and best_a[30]["expected_net_spread"] > 0
    _, expensive = ou.optimal_boundaries(0.07, 0.002, 0.02, paths=4000)   # cost of ten sigmas
    assert all(level is None for level in expensive.values())
    low = max(r["expected_net_spread"] for r in rows_a if r["entry_sigma"] == 1.0 and r["horizon_minutes"] == 30)
    high = max(r["expected_net_spread"] for r in rows_a if r["entry_sigma"] == 3.0 and r["horizon_minutes"] == 30)
    assert high > low                                                   # entering further out pays more


# ---------------------------------------------------------------- expectancy model

def test_features_do_not_see_the_future(universe):
    _, _, panel = universe
    day = one_session(panel)
    before = ex.features(day)
    changed = day.copy()
    changed.loc[200:, ["a_close", "b_close", "spread", "a_volume"]] *= 1.3
    after = ex.features(changed)
    pd.testing.assert_frame_equal(before.iloc[:200], after.iloc[:200])
    assert not before.iloc[201:260].equals(after.iloc[201:260])


def test_labels_use_the_future_but_the_design_matrix_does_not(universe):
    _, _, panel = universe
    table = ex.features(panel)
    events = ex.events(panel, table, "reversion")
    spec = pd.DataFrame({"side": events["side"], "target": 1.5 * events["sigma"], "stop": 2.0 * events["sigma"], "horizon": 15})
    labels = sim.label_events(panel, spec, LEG_A, LEG_B, bt.Settings(), sim.Risk())
    x = ex.design(events, table, labels)
    assert list(x.columns) == list(ex.MODEL_FEATURES) and len(x) == len(labels) > 100
    assert not {"net", "frictionless", "cost", "exit_reason"} & set(x.columns)
    assert (events.loc[labels.index, "side"] * table.loc[labels.index, "z60"] <= 0).all()   # trades against the excursion


def test_estimators_recover_a_planted_edge_and_bound_is_below_the_estimate():
    rng = np.random.default_rng(4)
    n = 1200
    x = pd.DataFrame(rng.normal(size=(n, len(ex.MODEL_FEATURES))), columns=ex.MODEL_FEATURES)
    x["abs_signal"] = rng.uniform(1, 4, n)
    x["cost_over_sigma"] = rng.uniform(0.5, 3, n)
    gross = 40_000 * (x["abs_signal"] - 2.5) + rng.normal(0, 30_000, n)
    y = pd.DataFrame({"frictionless": gross, "cost": 20_000.0, "net": gross - 20_000.0,
                      "date": [f"2026-09-{1 + i % 20:02d}" for i in range(n)]})
    train, later = sorted(y["date"].unique())[:14], sorted(y["date"].unique())[14:]
    name, info = ex.choose_estimator(x, y, train, later)
    assert name in ex.ESTIMATORS and info["candidates"][name]["rank_corr"] > 0.3
    model, bound, refits = ex.fit_with_bound(name, x, y, train, samples=30)
    mask = y["date"].isin(later)
    prediction, lower = model.predict(x[mask]), bound(x[mask])
    assert refits == 30 and (lower <= prediction + 1e-6).mean() > 0.9
    strong = x.loc[mask, "abs_signal"] > 3.5
    assert prediction[strong.to_numpy()].mean() > prediction[(~strong).to_numpy()].mean()
    few, why = ex.choose_estimator(x.iloc[:40], y.iloc[:40], train, later)
    assert few is None and "학습 사건" in why["reason"]


def test_expectancy_gate_needs_both_buffer_and_positive_bound():
    gate = adaptive.expectancy_gate()
    candidate = {"cost": {"total": 100_000.0}}
    assert gate({"expected_net": 30_000.0, "lower_bound": 1.0}, candidate) == (True, None)
    assert gate({"expected_net": 20_000.0, "lower_bound": 5_000.0}, candidate)[1] == "expected_net_below_buffer"
    assert gate({"expected_net": 90_000.0, "lower_bound": -1.0}, candidate)[1] == "conservative_bound_not_positive"
    assert gate({"expected_net": float("nan"), "lower_bound": 1.0}, candidate)[1] == "no_expectancy_estimate"


def test_conditional_table_follows_the_stated_formula():
    x = pd.DataFrame({"abs_signal": [2.1, 2.2, 2.3, 2.4]})
    y = pd.DataFrame({"net": [50.0, -70.0, 10.0, -30.0], "frictionless": [80.0, -40.0, 40.0, 0.0], "cost": 30.0})
    row = ex.conditional_table(x, y, pd.Series(0.0, index=x.index), pd.Series(-1.0, index=x.index))[0]
    assert row["p_win"] == 0.5 and row["avg_gross_gain"] == 60.0 and row["avg_gross_loss"] == 20.0
    assert row["expected_net_formula"] == pytest.approx(0.5 * 60 - 0.5 * 20 - 30)
    assert row["expected_net_formula"] == pytest.approx(row["realised_mean_net"])      # cost counted once


# ---------------------------------------------------------------- engine parity

def engine_config(**changes):
    cfg = EngineConfig(naver=Instrument("AAA", "stock", 10.0, 100.0, None, 30, fee_rate=8.5e-5),
                       index=Instrument("BBB", "index", 50_000.0, 0.02, None, 1, fee_rate=1.45e-5),
                       baseline_window=20, beta_window=20, entry_z=2.0, exit_z=0.5, rearm_z=1.0, stop_z=3.5,
                       baseline_min_coverage=0.75, max_gross_notional=1e8, max_hedge_error=0.5)
    return replace(cfg, **changes)


def live_rows(minutes, seed=6, missing=()):
    rng = np.random.default_rng(seed)
    start = datetime(2026, 11, 9, 9, 0, tzinfo=KST)
    a, b, rows = 180_000.0, 800.0, []
    for m in range(1, minutes + 1):
        market = rng.normal(0, 0.0004)
        b *= 1 + market
        a *= 1 + 1.2 * market + rng.normal(0, 0.0006)
        if m in missing:
            continue
        end = start + timedelta(minutes=m)
        now = end + timedelta(seconds=3)
        legs = [MarketLeg(symbol, end, price, 100, price - tick, price + tick, 500, 500, now)
                for symbol, price, tick in (("AAA", round(a, -2), 100.0), ("BBB", round(b, 2), 0.02))]
        rows.append(PairSnapshot(now, "synthetic", "unit_test", *legs))
    return rows


def test_engine_and_research_agree_bar_by_bar_with_gaps():
    rows = live_rows(150, missing=set(range(60, 72)) | {90, 91, 120})
    report = parity.compare(engine_config(), rows)
    assert report["status"] == "ok" and report["compared"] > 80
    assert report["max_abs_z_difference"] < 1e-9 and report["verdict_mismatches"] == 0


def test_time_window_baseline_blocks_signals_after_an_outage():
    rows = live_rows(120, missing=set(range(50, 70)))
    engine = OpportunityEngine(engine_config())
    events = {row.naver.bar_end.minute + 60 * (row.naver.bar_end.hour - 9): engine.update(row) for row in rows}
    assert events[40]["status"] != "warming_up" and "metrics" in events[40]
    assert events[72]["reason"] == "insufficient_baseline_coverage"       # 20-minute outage inside the window
    assert "metrics" in events[90]                                         # full window again
    legacy = OpportunityEngine(engine_config(baseline_min_coverage=None))
    old = {row.naver.bar_end.minute + 60 * (row.naver.bar_end.hour - 9): legacy.update(row) for row in rows}
    assert "metrics" in old[72]                                            # the old rule spans the gap silently
    with pytest.raises(ValueError):
        engine_config(baseline_min_coverage=0.2)


def test_parity_requires_the_time_window_setting():
    with pytest.raises(ValueError):
        parity.compare(engine_config(baseline_min_coverage=None), live_rows(40))


# ---------------------------------------------------------------- selection

def strategy_row(val, test, trades=10, kind="expectancy", wf=1.0, stress=1.0, dd=0.0):
    summary = lambda pnl: {"trades": trades, "net_pnl": pnl, "max_drawdown": dd, "loss_limit_breaches": 0,  # noqa: E731
                           "max_hedge_error": 0.01}
    return {"kind": kind, "validation": summary(val), "test": summary(test), "walk_forward": {"net_pnl": wf},
            "scenarios": {"today_tick_stress": {"validation": summary(stress), "test": summary(stress)}}}


def study_result(row, *, feasible=True, valid=True, trades=None):
    days = [f"2026-10-{d:02d}" for d in range(1, 11)]
    return {"feasibility": {"feasible_under_limits": feasible, "infeasible_reason": "헤지 오차"},
            "mean_reversion": {"train": {"mean_reversion_valid": valid}}, "board_problem": None,
            "splits": {"validation": days[:5], "test": days[5:]},
            "strategies": {"A_baseline_zscore": strategy_row(-10.0, -10.0, kind="baseline"), "C_cost_aware": row},
            "trades": trades if trades is not None else [
                {"strategy": "C_cost_aware", "split": "test", "date": day, "net_pnl": 50_000.0} for day in days]}


def test_a_consistently_profitable_feasible_strategy_passes_gates_one_to_four():
    passed, reasons = adaptive_report.gates(study_result(strategy_row(300.0, 400.0)), "C_cost_aware", 1, False)
    assert all(passed[f"gate{i}"] for i in range(1, 5)) and not passed["gate5"]
    assert "미검증" in reasons["gate5"][0]
    assert adaptive_report.gates(study_result(strategy_row(300.0, 400.0)), "C_cost_aware", 1, True)[0]["gate5"]


@pytest.mark.parametrize("row,kwargs,gate", [
    (strategy_row(300.0, 400.0), {"feasible": False}, "gate1"),
    (strategy_row(300.0, 400.0, trades=2), {}, "gate2"),
    (strategy_row(300.0, 400.0), {"valid": False}, "gate2"),
    (strategy_row(300.0, -5.0), {}, "gate3"),
    (strategy_row(300.0, 400.0, wf=-1.0), {}, "gate3"),
    (strategy_row(300.0, 400.0, stress=-1.0), {}, "gate3"),
    (strategy_row(-20.0, 5.0), {}, "gate3"),
    (strategy_row(300.0, 400.0, dd=5_000_000.0), {}, "gate4"),
])
def test_each_gate_can_fail_on_its_own(row, kwargs, gate):
    passed, _ = adaptive_report.gates(study_result(row, **kwargs), "C_cost_aware", 1, True)
    assert passed[gate] is False


def test_multiple_comparison_correction_rejects_a_lucky_single_day():
    lucky = [{"strategy": "C_cost_aware", "split": "test", "date": "2026-10-07", "net_pnl": 900_000.0}]
    result = study_result(strategy_row(0.0, 900_000.0), trades=lucky)
    p = adaptive_report.bootstrap_p(result, "C_cost_aware")
    assert p > 0.05
    passed, reasons = adaptive_report.gates(result, "C_cost_aware", 20, True)
    assert not passed["gate3"] and any("부트스트랩" in text for text in reasons["gate3"])
    assert adaptive_report.bootstrap_p(study_result(strategy_row(0.0, 0.0), trades=[]), "C_cost_aware") is None


def test_nearest_sizing_explains_infeasibility():
    hynix = bt.Leg("H", 10.0, 8.5e-5, 30, tick_rule="krx_stock_futures")
    assert bt.choose_quantities(1.44, 1_283_000.0, 847.0, hynix, LEG_B, bt.Settings()) is None
    nearest = adaptive.nearest_sizing(1.44, 1_283_000.0, 847.0, hynix, LEG_B)
    assert nearest["qa"] == 2 and nearest["qb"] == 1 and nearest["hedge_error"] > 0.05
    assert adaptive.nearest_sizing(float("nan"), 1.0, 1.0, hynix, LEG_B) is None
