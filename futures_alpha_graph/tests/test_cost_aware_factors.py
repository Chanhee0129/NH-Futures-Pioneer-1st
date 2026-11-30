"""Tests for the cost-aware factor study (caf-1.0). Pure-unit tests run without data; data-dependent tests skip when
the local (git-ignored) feature cache is absent."""
from __future__ import annotations

import ast
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from futures_alpha_graph.research.cost_aware_factors import cdsl, engine, features, prompts, protocol, validate
from futures_alpha_graph.settings import ARTIFACTS, PKG

HAVE_DATA = (ARTIFACTS / "cost_aware_factors" / "features.pkl").exists()
REP = PKG / "reports" / "cost_aware_factors"


# ---------------------------------------------------------------- units / time
def test_ktb_yield_round_trip():
    # price of the KRX notional bond (5% coupon, semi-annual) at 3% for 3 years, then invert
    y, n = 0.03, 6
    disc = (1 + y / 2) ** -np.arange(1, n + 1)
    price = 2.5 * disc.sum() + 100 * disc[-1]
    assert abs(features.ktb_yield(np.array([price]), 3)[0] - 3.0) < 1e-6
    assert features.ktb_yield(np.array([100.0]), 10)[0] == pytest.approx(5.0, abs=1e-6)   # par at the coupon


def test_price_yield_inverse():
    p = np.array([100.0, 105.0, 110.0])
    y = features.ktb_yield(p, 10)
    assert y[0] > y[1] > y[2]


def test_expiry_rules():
    assert features.rule_expiry("EQUITY_INDEX", "202612") == pd.Timestamp("2026-12-10")   # 2nd Thursday
    assert features.rule_expiry("RATES", "202612") == pd.Timestamp("2026-12-15")          # 3rd Tuesday
    assert features.rule_expiry("FX", "202612") == pd.Timestamp("2026-12-21")             # 3rd Monday


def test_fred_point_in_time_lag(tmp_path, monkeypatch):
    d = tmp_path / "fred"
    d.mkdir()
    (d / "TEST.csv").write_text("observation_date,TEST\n2026-01-05,1\n2026-01-06,2\n2026-01-07,3\n", encoding="utf-8")
    monkeypatch.setattr(features, "RAW", tmp_path)
    s = features.fred_series("TEST", 2, pd.DatetimeIndex(["2026-01-06", "2026-01-07", "2026-01-08", "2026-01-09"]))
    assert math.isnan(s.iloc[0])          # 01-05 obs first usable on 01-07
    assert s.iloc[1] == 1 and s.iloc[2] == 2 and s.iloc[3] == 3


# ---------------------------------------------------------------- DSL and validation
def test_extended_accessors_parse_and_original_dsl_untouched():
    p = cdsl.parse('zscore(carry("X") - lag(carry("X"), 5), 60) + yld("X") - ktb3y("X")', allowed_products={"X"})
    assert {"carry", "yld", "ktb3y"} <= set(p.accessors)
    from futures_alpha_graph.factors import dsl
    assert "carry" not in dsl.ACCESSORS and "yld" not in dsl.ACCESSORS


def test_dsl_rejects_python_and_future():
    for bad in ['__import__("os")', 'lag(cl("X"), -1)', 'cl("X").shift(-1)', 'open("f")', 'net_buying_foreign("X")']:
        with pytest.raises(cdsl.DSLError):
            cdsl.parse(bad, allowed_products={"X"})


def test_placeholder_conversion_only_quotes_X():
    assert prompts.to_dsl("zscore(cl(X) / ts_mean(cl( X ), 20), 60)") == 'zscore(cl("X") / ts_mean(cl("X"), 20), 60)'
    assert prompts.to_dsl('cumret("X", 5)') == 'cumret("X", 5)'
    assert prompts.to_dsl("cumret(X, 5) + XYZ") == 'cumret("X", 5) + XYZ'


def test_unit_dimension_checker():
    assert validate.dims('cl("X") + vol("X")')[1]
    assert validate.dims('us10y("X") - ktb10y("X") + usdkrw("X")')[1]
    assert not validate.dims('ktb10y("X") - ktb3y("X")')[1]
    assert not validate.dims('basis("X") / spot("X")')[1]
    assert not validate.dims('zscore(cl("X"), 20) + zscore(vol("X"), 20)')[1]


def test_arms_differ_only_in_manipulated_blocks():
    a, b, c = (prompts.build(arm, "B", 5, [])[1]["content"] for arm in ("B2", "B3", "B4"))
    assert prompts.VARIABLES in a and prompts.VARIABLES in b and prompts.VARIABLES in c
    assert "FINANCIAL KNOWLEDGE" not in a and "FINANCIAL KNOWLEDGE" in b and "FINANCIAL KNOWLEDGE" in c
    assert "MEASURED TRADING CONDITIONS" not in b and "MEASURED TRADING CONDITIONS" in c and "COST-AWARE INSTRUCTION" in c
    kb = json.loads(prompts.KB_FILE.read_text(encoding="utf-8"))
    for v in kb.values():
        assert len(v.split()) <= 450
        for banned in ("tick", "turnover", "Sharpe", "backtest", " bp"):
            assert banned.lower() not in v.lower()


def test_protocol_frozen_and_unchanged():
    cfg = protocol.load(require_frozen=True)
    assert cfg["version"] == "caf-1.0"
    assert cfg["generation"]["arms"] == ["B2", "B3", "B4"]
    assert cfg["llm_api_cost_usd"] == 0 and cfg["nh_orders"] == 0


# ---------------------------------------------------------------- positions, costs, turnover (synthetic)
class _Fake:
    """Minimal stand-in for engine.Data for accounting tests."""
    def __init__(self, T=6, cols=("K1", "K2")):
        idx = pd.date_range("2024-01-01", periods=T, tz="UTC")
        self.idx, self.dates = idx, idx.tz_localize(None)
        R = pd.DataFrame(0.01, index=idx, columns=list(cols))
        self.fwd = {k: R.copy() for k in ("E0", "E1", "E2", "E3")}
        self.cost = {k: pd.DataFrame(v, index=idx, columns=list(cols)) for k, v in
                     (("C0", 0.0), ("C1", 0.0001), ("C2", 0.0002), ("C3", 0.0003), ("C4", 0.0005))}
        self.roll = pd.DataFrame(False, index=idx, columns=list(cols))


def test_held_positions_pay_no_cost_and_turnover():
    D = _Fake()
    W = pd.DataFrame({"K1": [0.5, 0.5, 0.5, 0.0, 0.0, 0.0], "K2": [-0.5] * 6}, index=D.idx)
    o = engine.pnl(D, W, "E2")
    assert o["turnover"].tolist() == [1.0, 0.0, 0.0, 0.5, 0.0, 0.0]
    cost = (o["gross"] - o["C3"]).round(10).tolist()
    assert cost == [0.0003, 0.0, 0.0, 0.00015, 0.0, 0.0]


def test_roll_cost_charged_on_roll_day():
    D = _Fake()
    D.roll.iloc[3, 0] = True
    W = pd.DataFrame({"K1": [0.5] * 6, "K2": [0.0] * 6}, index=D.idx)
    o = engine.pnl(D, W, "E2")
    c = (o["gross"] - o["C3"]).round(10).tolist()
    assert c[2] == pytest.approx(2 * 0.5 * 0.0003)      # position held into the roll pays 2|w| cost


def test_ts_policies_buffer_and_periodic():
    s = np.array([[1.5], [0.5], [0.1], [-1.2], [-0.5], [0.3]])
    assert engine.ts_positions(s, "P0").ravel().tolist() == [1, 1, 1, -1, -1, 1]
    assert engine.ts_positions(s, "P2").ravel().tolist() == [1, 1, 0, -1, -1, 0]
    assert engine.ts_positions(s, "P4").ravel().tolist() == [1, 0, 0, -1, 0, 0]
    assert engine.ts_positions(s, "P1_5").ravel().tolist() == [1, 1, 1, 1, 1, 1]


def test_vol_scaled_sizing_cap():
    P = np.array([[1.0, -1.0]])
    W = engine.size_ts(P, np.array([[0.05, 0.01]]), np.array([[True, True]]))
    assert W[0, 0] == pytest.approx(2.0 / 2) and W[0, 1] == pytest.approx(-4.0 / 2)    # 0.10/0.05 = 2; 0.10/0.01 capped at 4


def test_cs_weights_gross_one_and_buffer():
    rng = np.random.default_rng(0)
    s = rng.normal(size=(5, 40))
    W = engine.cs_weights(s, np.ones_like(s, bool), "P0")
    assert np.allclose(np.abs(W).sum(axis=1), 1.0)
    assert np.allclose(W.sum(axis=1), 0.0)
    W2 = engine.cs_weights(s, np.ones_like(s, bool), "P2")
    assert (np.abs(np.diff(W2, axis=0)).sum() <= np.abs(np.diff(W, axis=0)).sum() + 1e-12)


def test_integer_contract_rounding():
    w, cap, notional = 0.12, 100_000_000, 36_335_000
    n = round(w * cap / notional)
    assert n == 0 and round(0.3 * cap / notional) == 1


def test_forward_returns_alignment():
    idx = pd.date_range("2024-01-01", periods=6, tz="UTC")

    class DD:
        logfwd = {"E2": pd.DataFrame({"K": [0.0, 1, 2, 3, 4, 5]}, index=idx)}
        logfwd["E1"] = logfwd["E2"]
        logfwd["E3"] = logfwd["E2"]
    f = engine.fwd_h(DD, "E2", 2)
    assert f.iloc[0, 0] == 2 + 3     # decided at D=0: open D+1->D+2 is row 2, then row 3


def test_no_order_code_in_study():
    src = Path(engine.__file__).parent
    for p in src.glob("*.py"):
        t = p.read_text(encoding="utf-8")
        assert "place_order" not in t and "order_cash" not in t and "/uapi/" not in t, p.name


# ---------------------------------------------------------------- data-dependent
@pytest.mark.skipif(not HAVE_DATA, reason="local feature cache not present")
def test_prefix_truncation_on_real_data():
    D = engine.Data()
    expr = 'zscore(carry("X"), 60) - cumret("X", 20)'
    full = D.score(expr, "C")
    assert validate.prefix_test(D, expr, "C", full) == "PASS"


@pytest.mark.skipif(not HAVE_DATA, reason="local feature cache not present")
def test_same_day_relation_is_not_used_by_primary_timing():
    D = engine.Data()
    # a factor equal to today's return correlates perfectly with E0 but E2 starts tomorrow
    s = D.score('ret("X")', "D")
    E = D.elig["D"].reindex(columns=s.columns).fillna(False)
    rows = D.idx[-300:]
    e0 = engine.ic_stats(engine.cs_z(s, E), D.logfwd["E1"].reindex(columns=s.columns), E, rows, "D")["rank_ic"]
    e2 = engine.ic_stats(engine.cs_z(s, E), engine.fwd_h(D, "E2", 1), E, rows, "D")["rank_ic"]
    assert e0 > 0.8 and abs(e2) < 0.2


@pytest.mark.skipif(not (REP / "FACTOR_VALIDATION_RESULTS.csv").exists(), reason="results not built")
def test_site_api_matches_reports():
    from fastapi.testclient import TestClient
    from futures_alpha_graph.backend.app import app
    r = TestClient(app).get("/api/cost_aware").json()
    v = pd.read_csv(REP / "FACTOR_VALIDATION_RESULTS.csv")
    assert len(r["validation"]) == len(v)
    assert sum(1 for x in r["validation"] if x["valid"] == "True") == int(v.valid.sum())
    if (REP / "EXPERIMENT_GROUP_COMPARISON.csv").exists():
        g = pd.read_csv(REP / "EXPERIMENT_GROUP_COMPARISON.csv")
        b4 = g[(g.experiment_group == "B4") & (g.policy == "P0")].iloc[0]
        api = next(x for x in r["groups"] if x["experiment_group"] == "B4" and x["policy"] == "P0")
        assert api["valid"] == b4.valid
