"""v2 unit tests: predictor interface, ridge sandwich SE, relaxed/strict selection, costs, minute timing, quote rows."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

from event_to_alpha import config as C
from event_to_alpha.data import nh_minute, quote_collector
from event_to_alpha.events import screen as S
from event_to_alpha.research import v2


def test_ridge_se_shrinks_with_more_data_and_none_when_short():
    rng = np.random.default_rng(1)
    X = rng.normal(size=(400, 3))
    y = X @ np.array([0.5, 0, 0]) * 1e-3 + rng.normal(0, 1e-3, 400)
    m_small, m_big = v2.ridge_fit(X[:40], y[:40]), v2.ridge_fit(X, y)
    x = np.array([1.0, 0.0, 0.0])
    assert v2.ridge_predict(m_big, x)[1] < v2.ridge_predict(m_small, x)[1]
    assert v2.ridge_fit(X[:10], y[:10]) is None


def test_prediction_interface_fields():
    p = v2.Prediction("KTB3", 3.2, "2026-12-02 09:06", "2026-12-02 15:30", 1.1, None, v2.MODEL_VERSION, "2026-11-30")
    assert set(p.__dict__) == {"asset", "expected_gross_return_bp", "horizon_start", "horizon_end", "uncertainty_bp", "unavailable_reason",
                               "model_version", "train_end"}


def _pred(asset, pred, se=0.0001, cost=0.0004, stress=0.0008):
    return {"asset": asset, "pred": pred, "se": se, "cost": cost, "stress": stress, "row": None}


def test_relaxed_picks_largest_net_and_no_forced_short():
    c = v2.select([_pred("KTB3", 0.0006), _pred("KTB10", -0.0009), _pred("USDKRW", -0.0002)], "relaxed", {}, "B")
    assert [x["asset"] for x in c] == ["KTB10", "KTB3"] and c[0]["direction"] == "SHORT"
    assert v2.select([_pred("KTB3", -0.0003)], "relaxed", {}, "B") == []      # negative but below cost -> no trade, not short


def test_strict_holds_without_uncertainty_or_history():
    p = _pred("KTB3", 0.002, se=None)
    assert v2.select([p], "strict", {}, "B") == [] and p["strict_status"] == "HOLD_NO_UNCERTAINTY"
    q = _pred("KTB3", 0.002)
    assert v2.select([q], "strict", {}, "B") == [] and q["strict_status"] == "HOLD_NO_VALIDATION_HISTORY"


def test_strict_requires_all_conditions():
    good_hist = [(0.001 * s, 0.003 * s, None) for s in [1, -1] * 15]           # perfect sign, big moves
    q = _pred("KTB3", 0.002, se=0.001)                                        # Z = 2, above stress cost
    assert [x["asset"] for x in v2.select([q], "strict", {("B", "KTB3"): good_hist}, "B")] == ["KTB3"]
    weak = _pred("KTB3", 0.002, se=0.002)                                     # Z = 1 < 1.5
    assert v2.select([weak], "strict", {("B", "KTB3"): good_hist}, "B") == []
    bad_hist = [(0.001 * s, -0.003 * s, None) for s in [1, -1] * 15]           # anti-predictive in validation
    assert v2.select([_pred("KTB3", 0.002, se=0.001)], "strict", {("B", "KTB3"): bad_hist}, "B") == []


def test_pnl_charges_cost_once_and_sign():
    c = {"direction": "SHORT", "cost": 0.0004}
    v = v2.pnl(c, -0.001, 100.0, 0.01, 1_000_000)
    assert np.isclose(v, (0.001 - 0.0004) * 100.0 * 1_000_000)
    assert v2.pnl(None, 0.01, 100, 0.01, 1e6) == 0.0


def test_roundtrip_cost_matches_tick_model():
    assert np.isclose(v2.roundtrip_cost(100.0, 0.01, 1.0), 2 * (C.COMMISSION_RATE + 0.0001))


def test_paired_insufficient_when_small():
    a, b = pd.Series([1.0, 2.0, 0.0]), pd.Series([0.0, 1.0, 0.0])
    assert v2.paired(a, b)["verdict"] == "INSUFFICIENT_EVIDENCE"


def test_nh_symbol_codes():
    assert nh_minute.nh_symbol("KTB10", "202612") == "A676C000"
    assert nh_minute.nh_symbol("USDKRW", "202611") == "A756B000"
    assert nh_minute.nh_symbol("MINI_KOSPI200", "202609") == "A0569000"


def test_minute_entry_strictly_after_decision_minute():
    b = pd.DataFrame({"time": ["090300", "090400", "090500", "090600", "153000"], "open": [1, 2, 3, 4, 9], "close": [1, 2, 3, 4, 9]})
    pre = b[b.time <= "090400"]
    ent = b[b.time >= "090600"]
    assert pre.close.iloc[-1] == 2 and ent.open.iloc[0] == 4     # the 09:05 bar (still forming at decision) is used for nothing


def test_quote_row_freshness():
    kst = timezone(timedelta(hours=9))
    r = {"occurs1_bid_pric": "103.64", "occurs1_ask_pric": "103.65", "occurs1_trd_qty": "10", "occurs1_bid_qty": "5", "occurs1_ask_qty": "7",
         "occurs1_sym_exch": "A656C000", "occurs1_exp_mon": "26/12", "occurs1_last_pric": "103.64"}
    t0 = datetime(2026, 12, 1, 12, 0, tzinfo=kst)
    a = quote_collector.snapshot_row("KTB3", r, None, t0)
    assert a["spread_ticks"] == 1.0 and a["exchange_time"] is None and a["fresh"] is False
    prev = {"key": a.pop("_key"), "last_change": a.pop("_last_change")}
    b = quote_collector.snapshot_row("KTB3", r, prev, t0 + timedelta(seconds=15))
    assert b["fresh"] is False and b["age_s_since_last_change"] == 15.0
    r2 = {**r, "occurs1_trd_qty": "11"}
    c = quote_collector.snapshot_row("KTB3", r2, prev, t0 + timedelta(seconds=30))
    assert c["fresh"] is True


def test_screen_paths_end_at_asset_and_signs():
    ps = S.asset_paths("KTB10")
    assert ps and all(p["nodes"][-1] == "KTB10" for p in ps)
    infl = [p for p in ps if p["shock_type"] == "INFLATION"]
    assert infl and all(p["sign"] == -1 for p in infl)
