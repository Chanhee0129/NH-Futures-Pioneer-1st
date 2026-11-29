"""Track 1 dataset audit: mapping, point-in-time rules, regimes, roll/bad prints, missing data, spot units, look-ahead,
frozen artifacts, no LLM calls, no NH orders. Synthetic data here is for unit tests only."""
from __future__ import annotations

import csv
import json

import numpy as np
import pandas as pd
import pytest

from futures_alpha_graph.settings import ARTIFACTS, CONFIGS, PKG, read_json

REP = PKG / "reports" / "track1_dataset_audit"


def _panel(n=120, vol=500.0, spike_day=None):
    dates = pd.bdate_range("2024-01-01", periods=n)
    v = np.full(n, vol)
    if spike_day is not None:
        v[:spike_day] = 10.0
        v[spike_day] = 1e6
    return pd.DataFrame({"market": "overseas", "futuresname": "AAA", "asset_class": "ENERGY", "ohlc_regime": "FULL",
                         "date": dates, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5, "volume": v,
                         "quality_status": "OK", "amount_proxy": v * 100.0})


def test_family_mapping_dedupes_mini_micro_and_cross_market():
    cat = pd.read_parquet(REP / "NH_UNIVERSE_CATALOG.parquet")
    fam = dict(zip(cat.market + ":" + cat.code, cat.underlying_id))
    assert fam["overseas:ES"] == fam["overseas:MES"]
    assert fam["overseas:CL"] == fam["overseas:MCL"] == fam["overseas:QM"]
    assert fam["overseas:KU"] == fam["domestic:USD"] == "USDKRW"       # same economic exposure across markets
    sc = dict(zip(cat.market + ":" + cat.code, cat.size_class))
    assert sc["overseas:ES"] == "STANDARD" and sc["overseas:MES"] in ("MINI", "MICRO")


def test_pit_liquidity_uses_only_prior_information():
    from futures_alpha_graph.track1.dataset import pit_masks
    p = _panel(n=120, spike_day=100)          # illiquid for 100 days, one huge-volume day at t=100
    base, nprior, _ = pit_masks(p, "D1_OV_FULL")
    t = p.date.iloc[100]
    assert not bool(base.loc[t].iloc[0])      # the spike itself cannot make day t liquid (shift(1))
    assert nprior.loc[p.date.iloc[0]].iloc[0] == 0 and nprior.loc[p.date.iloc[10]].iloc[0] == 10


def test_pit_history_requirement_and_invalid_rows():
    from futures_alpha_graph.track1.dataset import pit_masks
    p = _panel(n=130)
    p.loc[70, "volume"] = 0                   # no trade -> not valid that day
    p.loc[80, "high"] = 98.0                  # OHLC violation -> not valid in full-schema variants
    base, nprior, _ = pit_masks(p, "D1_OV_FULL")
    elig = base & (nprior >= 60)
    assert not elig.iloc[59].iloc[0] and not elig.iloc[70].iloc[0] and not elig.iloc[80].iloc[0]
    assert elig.iloc[100].iloc[0]


def test_regime_detection_finds_ohlc_switch():
    from futures_alpha_graph.track1.dataset import regimes
    d = pd.DataFrame({"date": pd.bdate_range("2021-01-01", periods=200)})
    d["close"], d["low"], d["high"] = 100.0, 99.0, 101.0
    d["open"] = np.where(np.arange(200) < 120, d["high"], 100.2)       # degenerate (open == high) before row 120
    r = regimes(d)
    switch = pd.Timestamp(r["ohlc_valid_from"])
    # the 40-row window rule is conservative: it dates the switch at or after the true change (lag < 30 rows)
    assert d.date.iloc[120] <= switch <= d.date.iloc[150]


def test_bad_print_and_stale_carry_flags(tmp_path, monkeypatch):
    from futures_alpha_graph.track1 import dataset as D
    raw = pd.DataFrame({"date": pd.bdate_range("2024-01-01", periods=10), "open": 50.0, "high": 51.0, "low": 49.0,
                        "close": [50, 50.5, 51, 5e12, 51.2, 51.0, 51.0, 51.0, 52.0, 52.5], "volume": [10, 10, 10, 10, 10, 10, 0, 0, 10, 10]})
    (tmp_path / "overseas").mkdir()
    raw.to_parquet(tmp_path / "overseas" / "ZZZ.parquet", index=False)
    monkeypatch.setattr(D, "RAWC", tmp_path)
    row = {"exchange": "X", "asset_class": "ENERGY", "currency": "USD", "multiplier": 10.0, "tick_size": 0.01, "tick_value": 0.1}
    d = D.product_frame("overseas", "ZZZ", "ZZZ", row, {"ohlc_valid_from": "2024-01-01"}, {})
    assert d.loc[3, "quality_status"] == "BAD_PRINT" and np.isnan(d.loc[3, "close"])
    assert (d.loc[[6, 7], "quality_status"] == "STALE_CARRY").all()
    assert d["amount"].isna().all()                                    # unavailable data is NaN, never 0
    assert (d["available_at"] > d["date"]).all()                       # overseas settlement usable only next day


def test_spot_units_orientation_and_scale(monkeypatch):
    from futures_alpha_graph.track1 import dataset as D
    idx = pd.bdate_range("2014-01-01", periods=800)
    spot = pd.Series(np.linspace(1000, 1300, 800), index=idx)          # KRW per USD
    monkeypatch.setattr(D, "fred_series", lambda sid: spot)
    fut_inverse = 1e3 / spot * 1.0005                                  # quoted as USD per 1,000 KRW
    r = D.spot_check("KU", "USDKRW", fut_inverse)
    assert r["spot_orientation"] == "inverse" and r["price_scale_vs_spot"] == pytest.approx(1000.0)
    fut_scaled = spot * 100                                            # quoted x100
    r2 = D.spot_check("XX", "USDKRW", fut_scaled)
    assert r2["spot_orientation"] == "same" and r2["price_scale_vs_spot"] == pytest.approx(100.0)


def test_factor_pilot_passed_lookahead_and_counts_are_recorded():
    pilot = pd.read_csv(ARTIFACTS / "track1_dataset" / "quality" / "factor_pilot.csv")
    comp = pilot[pilot.pilot_status == "COMPUTED"]
    assert len(comp) == 43 and (comp.lookahead_prefix_test == "PASS").all()
    cc = pd.read_csv(REP / "DAILY_CROSS_SECTION_COUNTS.csv")
    assert {"D1_OV_FULL", "D1_OVKR_FULL", "D1_OV_CLOSE", "D1_KR_STOCK", "PAPER_LISTING_UPPER_BOUND"} <= set(cc.variant)
    assert (cc.n_underlyings_eligible <= cc.n_series_eligible).all()


def test_paper_reference_and_gate_config():
    a1 = list(csv.DictReader(open(REP / "PAPER_UNIVERSE_REFERENCE.csv", encoding="utf-8")))
    assert len(a1) == 52                                               # 52 products x (leading, secondary) = 104
    cfg = read_json(CONFIGS / "track1_dataset.json")
    assert cfg["gate_minimum_targets"]["futures_series_min"] == 60 and cfg["gate_minimum_targets"]["history_years_min"] == 5


def test_no_llm_calls_and_no_orders():
    from futures_alpha_graph.connectors.nh_readonly import ACCOUNT_READ_APIS, MARKET_APIS
    from futures_alpha_graph.research import llm
    assert read_json(CONFIGS / "llm_policy.json")["new_calls_allowed"] is False
    assert len((ARTIFACTS / "llm" / "calls.jsonl").read_text(encoding="utf-8").splitlines()) == 9
    assert llm.spent_usd() == pytest.approx(1.9617, abs=1e-3)
    allowed = set().union(*MARKET_APIS.values(), *ACCOUNT_READ_APIS.values())
    assert not any(k in a for a in allowed for k in ("order-new", "order-modify", "order-cancel", "new-order"))
    summ = json.loads((ARTIFACTS / "track1_dataset" / "quality" / "track1_summary.json").read_text(encoding="utf-8"))
    assert summ["nh_orders"] == 0 and summ["llm_new_calls_track1"] == 0 and summ["payments"] == 0


def test_frozen_artifacts_untouched_by_track1():
    from futures_alpha_graph.research import freeze
    for run in ("v1_20261129_0250", "v2_retrospective_20261129", "forward_protocol_20261130"):
        assert freeze.verify(run)["ok"], run


def test_track1_website_endpoint_matches_reports():
    from fastapi.testclient import TestClient
    from futures_alpha_graph.backend.app import app
    r = TestClient(app).get("/api/track1/summary")
    assert r.status_code == 200
    d = r.json()
    assert d["verdict"] == "DATA_NO_GO"
    s = json.loads((ARTIFACTS / "track1_dataset" / "quality" / "track1_summary.json").read_text(encoding="utf-8"))
    assert d["summary"]["variants"]["D1_OV_FULL"]["median_underlyings"] == s["variants"]["D1_OV_FULL"]["median_underlyings"]
    assert len(d["factor_recovery"]) == 40
