"""Overnight multi-track phase: integrity, LLM block, timing, costs, universes, frozen artifacts, website."""
from __future__ import annotations

import hashlib
import json

import numpy as np
import pandas as pd
import pytest

from futures_alpha_graph.settings import ARTIFACTS, CONFIGS, PKG, read_json


def test_llm_policy_blocks_new_calls(monkeypatch):
    from futures_alpha_graph.research import llm
    called = {"n": 0}

    class Boom:  # any real client construction would be a failure of the block
        def __init__(self, *a, **k):
            called["n"] += 1
    monkeypatch.setattr(llm.anthropic, "Anthropic", Boom)
    monkeypatch.setattr(llm, "BLOCKED_LOG", ARTIFACTS / "llm" / "_test_blocked.jsonl")
    with pytest.raises(llm.LLMBlocked):
        llm.call_json(purpose="test", system="s", user="u", schema={"type": "object"})
    assert called["n"] == 0
    (ARTIFACTS / "llm" / "_test_blocked.jsonl").unlink(missing_ok=True)
    assert read_json(CONFIGS / "llm_policy.json")["new_calls_allowed"] is False


def test_cagr_bounded_while_arithmetic_can_go_below_minus_100():
    from futures_alpha_graph.backtest import portfolio as pf
    r = pd.Series([-0.03] * 26)
    p = pf.perf(r, 252)
    assert p["ann_return"] < -1.0          # arithmetic annualisation
    assert -1.0 <= p["cagr"] < 0           # compounded, bounded
    assert p["total_compound"] == pytest.approx((0.97 ** 26) - 1)


def test_simple_return_aggregation():
    from futures_alpha_graph.backtest import portfolio as pf
    idx = pd.date_range("2026-01-01", periods=5, freq="D", tz="UTC")
    sc = pd.DataFrame({f"P{i}": np.arange(5.0) + i for i in range(10)}, index=idx)
    fwd = pd.DataFrame(np.log(1.1), index=idx, columns=sc.columns)
    df, _ = pf.run_portfolio(sc, fwd, pd.Series(0.0, index=sc.columns), long_only=True, simple=True)
    assert df["gross"].iloc[0] == pytest.approx(0.1)


def test_track_c_uses_only_completed_sessions():
    from futures_alpha_graph.research.track_c import score_date_for
    didx = pd.DatetimeIndex(pd.to_datetime(["2026-11-24", "2026-11-25", "2026-11-26"]).tz_localize("UTC"))
    assert score_date_for(didx, pd.Timestamp("2026-11-26")) == didx[1]     # same-day session excluded
    assert score_date_for(didx, pd.Timestamp("2026-11-27")) == didx[2]
    assert score_date_for(didx, pd.Timestamp("2026-11-24")) is None


def test_liquidity_tier_costs():
    from futures_alpha_graph.data.integrity import liquidity_ticks
    assert liquidity_ticks(500) == 1.0 and liquidity_ticks(20) == 2.0 and liquidity_ticks(3) == 3.0
    assert liquidity_ticks(0) == 3.0 and liquidity_ticks(float("nan")) == 3.0


def test_point_in_time_daily_membership_excludes_same_day():
    from futures_alpha_graph.data.universe_v2 import pit_daily_mask
    idx = pd.date_range("2026-01-01", periods=10, freq="D", tz="UTC")
    fr = pd.DataFrame({"start_utc": idx, "volume": [500.0] * 10})
    m = pit_daily_mask({"A": fr}, idx, {"window_sessions": 3, "min_sessions_volume_ge_100": 3})
    assert not m["A"].iloc[2] and m["A"].iloc[3]          # needs 3 PRIOR sessions


def test_universe_v2_structure():
    u = read_json(ARTIFACTS / "universe" / "universe_v2.json")
    st = {s["code"]: s for s in read_json(ARTIFACTS / "universe" / "audit" / "universe_status.json")["products"]}
    for c in u["TRACK_C"]:
        assert st[c]["daily_track_eligible"] and st[c]["intraday_15_18_eligible"]
    assert not set(u["KR_DAILY"]) & set(u["OV_DAILY"])            # domestic and overseas kept apart
    fams = [st[c]["exposure_family"] for c in u["OV_DAILY"]]
    assert len(fams) == len(set(fams))                            # one product per exposure family


def test_frozen_snapshots_unchanged():
    from futures_alpha_graph.research import freeze
    for run in ("v1_20261129_0250", "v2_retrospective_20261129", "forward_protocol_20261130"):
        assert freeze.verify(run)["ok"], run
    pre = read_json(ARTIFACTS / "overnight" / "preregistration.json")
    for rel in ("configs/frozen_design.json", "runs/forward_protocol_20261130/MANIFEST.json", "configs/overnight_tracks.json"):
        assert hashlib.sha256((PKG / rel).read_bytes()).hexdigest() == pre["sha256"][rel], rel


def test_website_endpoints_and_budget_consistency():
    from fastapi.testclient import TestClient
    from futures_alpha_graph.backend.app import app
    from futures_alpha_graph.research import llm
    c = TestClient(app)
    for path in ("/api/overview", "/api/universe?limit=5", "/api/graph?view=economic", "/api/factors",
                 "/api/backtest/summary", "/api/paper/summary", "/api/live", "/api/library", "/api/tracks/summary"):
        assert c.get(path).status_code == 200, path
    o = c.get("/api/overview").json()
    assert o["llm_usage"]["spent_usd"] == pytest.approx(llm.spent_usd())
    live = c.get("/api/live").json()
    assert live["approval"]["valid"] is False                     # no approved strategy -> orders stay blocked


def test_track_c_cost_models():
    from futures_alpha_graph.research.track_c import cost_usd
    prods = {"X": {"multiplier_quote": 10.0, "tick_size_quote": 0.1}}
    row = {"code": "X", "entry": 100.0, "exit": 101.0, "entry_vol": 500.0, "exit_vol": 5.0, "fx": 1.0,
           "entry_ohlc4": 100.5, "exit_ohlc4": 100.8}
    assert cost_usd(row, 1, prods, "C0")[0] == 0.0
    c1a, c1b = cost_usd(row, 1, prods, "C1a")[0], cost_usd(row, 1, prods, "C1b")[0]
    assert c1a == pytest.approx(0.00025 * (1000 + 1010)) and c1a == pytest.approx(2 * c1b)
    assert cost_usd(row, 1, prods, "C3")[0] == pytest.approx(2 * 2.5 + 2 * 1.0)          # $2.5/side + 1 tick ($1)/side
    assert cost_usd(row, 1, prods, "C3L")[0] == pytest.approx(2 * 2.5 + (1 + 3) * 1.0)   # liquid entry, thin exit
    c4l, pe, px = cost_usd(row, 1, prods, "C4L")
    assert c4l == pytest.approx(2 * 3.75 + (2 + 6) * 1.0)
    assert pe >= row["entry"] and px <= row["exit"]                                       # adverse fill for a long


def test_lowturn_holds_same_direction_signal_and_exits_by_window_end():
    from futures_alpha_graph.backtest import engine
    from futures_alpha_graph.research.track_b import run_lowturn
    idx = pd.date_range("2026-09-01 00:00", "2026-09-02 12:00", freq="5min", tz="UTC")
    sig = pd.Series(np.sin(np.arange(len(idx)) * 2 * np.pi / 24), index=idx)   # |z| <= 1.42 < entry 1.5
    kst = idx.tz_convert("Asia/Seoul")
    day2 = (kst.date == pd.Timestamp("2026-09-02").date()) & (kst.hour >= 15) & (kst.hour < 18)
    sig[day2] += np.arange(day2.sum()) * 0.5 + 5.0                                # strong, persistent signal
    px = pd.Series(100.0, index=idx)

    class Leg:
        open, close, symbol = px, px, pd.Series("XZ26", index=idx)
        mult, tick_value = 10.0, 1.0

        def usd_rate(self, t):
            return 1.0
    cfg = engine.Config(horizon=2, threshold=1.0, direction=1, z_lookback=60)
    tr = run_lowturn(sig, [Leg()], cfg, None)
    assert len(tr) == 1                                                         # one held position, no re-entries
    t = tr.iloc[0]
    assert t["hold_min"] > cfg.horizon * 5                                      # extended beyond one horizon
    assert t["exit_time"].tz_convert("Asia/Seoul").hour < 18                    # flat by window end
    assert t["net_C3"] == pytest.approx(t["gross"] - (2 * 2.5 + 2 * 1.0))      # one round trip charged once


def test_track_c_arms_share_execution_rules_and_use_prior_scores():
    tr = read_json(ARTIFACTS / "track_c" / "trades_selected.json")
    assert {t["arm"] for t in tr} == {"C0", "C1", "C2", "C3"}
    for t in tr:
        assert t["score_date"] < t["d"]                                       # completed daily sessions only
        assert t["hold_min"] <= 180.0                                         # same 15:00 -> 18:00 window
        assert t["k"] == max(1, int(np.floor(0.1 * t["n"])))                  # same decile rule for every arm


def test_tracks_summary_matches_artifacts():
    from fastapi.testclient import TestClient
    from futures_alpha_graph.backend.app import app
    from futures_alpha_graph.research import llm
    s = TestClient(app).get("/api/tracks/summary").json()
    c = read_json(ARTIFACTS / "track_c" / "summary.json")
    assert s["track_c"]["arms"]["C0"]["filters"]["none"]["dev_C3L"]["total"] == pytest.approx(
        c["arms"]["C0"]["filters"]["none"]["dev_C3L"]["total"])
    a = read_json(ARTIFACTS / "track_a" / "OV" / "summary.json")
    assert s["track_a"]["OV"]["summary"]["dsr_validation"]["B2"]["dsr"] == pytest.approx(a["dsr_validation"]["B2"]["dsr"])
    cmp_ = read_json(ARTIFACTS / "overnight" / "cross_track.json")
    assert s["comparison"]["verdict"] == cmp_["verdict"] == "NO_TRACK_VALIDATED"
    assert cmp_["llm"]["new_calls_this_phase"] == 0 and cmp_["nh_orders"] == {"real": 0, "demo": 0}
    assert cmp_["llm"]["spent_usd"] == pytest.approx(llm.spent_usd(), abs=1e-4)
