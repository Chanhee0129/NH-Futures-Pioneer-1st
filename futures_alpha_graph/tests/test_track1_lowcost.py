"""Track 1 low-cost universe: pre-registration hash, NH commission rates, traded-price tick fix, portfolio rules
(decile / band / time-series), cost application, universe rules, report outputs and the web endpoint.
Synthetic data is for unit tests only."""
from __future__ import annotations

import hashlib

import numpy as np
import pandas as pd
import pytest

from futures_alpha_graph.settings import ARTIFACTS, PKG, read_json

REP = PKG / "reports" / "track1_lowcost"
OUT = ARTIFACTS / "track1_dataset" / "lowcost"


def test_preregistered_config_hash_and_content():
    from futures_alpha_graph.track1.lowcost_eval import check_lowcost
    cfg = PKG / "configs" / "track1_lowcost.json"
    assert hashlib.sha256(cfg.read_bytes()).hexdigest() == (PKG / "configs" / "track1_lowcost.sha256").read_text().strip()
    c = check_lowcost()
    assert c["version"] == "lowcost-1.0"
    assert {k for k in c["universes"] if k.startswith("U")} == {f"U{i}" for i in range(9)}
    assert c["min_series_per_day"] == {"P0": 10, "P1": 5, "P2": 1, "P3": 5}
    assert c["llm_calls"] == 0 and c["nh_orders"] == 0


def test_nh_commission_rates_and_assumed_flag():
    from futures_alpha_graph.track1.lowcost_matrix import commission
    assert commission("코스피200", "EQUITY_INDEX") == (0.000097974, "NH_OFFICIAL")
    assert commission("미니코스피200", "EQUITY_INDEX")[0] == 0.000097974
    assert commission("코스닥 글로벌", "EQUITY_INDEX")[0] == 0.000097974
    assert commission("삼성전자", "SINGLE_STOCK") == (0.000095216, "NH_OFFICIAL")
    assert commission("변동성지수", "VOLATILITY")[0] == 0.00014
    assert commission("KRX 반도체", "EQUITY_INDEX") == (0.0001, "NH_OFFICIAL (sector/value-up row)")
    for prod, cls in (("3년국채", "RATES"), ("미국달러", "FX"), ("금", "PRECIOUS_METALS"), ("ETF TIGER 나스닥100", "ETF")):
        rate, src = commission(prod, cls)
        assert rate == 0.000097974 and src.startswith("ASSUMED")


def test_tick_uses_traded_prices_only():
    from futures_alpha_graph.track1.lowcost_matrix import min_trade_step
    traded = [725.00, 725.02, 725.06, 726.10]                # mini KOSPI200 trades on a 0.02 grid
    assert min_trade_step(traded) == pytest.approx(0.02)
    assert min_trade_step(traded + [725.01]) == pytest.approx(0.01)   # an off-grid settlement price would halve it
    assert min_trade_step([100.0, 100.0, 100.05]) is None             # fewer than 3 distinct prices


def test_tick_correction_artifact_and_matrix_ticks():
    tc = OUT / "tick_correction.json"
    mat = REP / "KR_PRODUCT_COST_MATRIX.csv"
    if not tc.exists() or not mat.exists():
        pytest.skip("local low-cost outputs not present")
    t = read_json(tc)
    assert t["changed"] < 0.01 * t["product_months_compared"] and t["median_ratio_new_over_old_changed"] == 2.0
    m = pd.read_csv(mat).set_index("product")
    assert m.loc["코스피200", "tick_latest"] == pytest.approx(0.05)
    assert m.loc["미니코스피200", "tick_latest"] == pytest.approx(0.02)


def test_decile_portfolio_paper_rule():
    from futures_alpha_graph.track1.lowcost_eval import decile
    sc = np.array([np.arange(20, dtype=float), np.r_[np.arange(9, dtype=float), [np.nan] * 11]])
    W = decile(sc, 0.1, 10, long_only=False)
    assert np.allclose(W[0, [18, 19]], 0.5) and np.allclose(W[0, [0, 1]], -0.5)
    assert np.isclose(W[0].sum(), 0) and np.isclose(np.abs(W[0]).sum(), 2)
    assert (W[1] == 0).all()                                  # 9 valid series < min 10 -> flat
    WL = decile(sc, 0.1, 10, long_only=True)
    assert np.allclose(WL[0, [18, 19]], 0.5) and (WL[0] >= 0).all()
    W1 = decile(np.array([np.arange(12, dtype=float)]), 0.1, 10, long_only=False)
    assert np.isclose(W1[0, 11], 1.0) and np.isclose(W1[0, 0], -1.0)   # k = max(1, floor(0.1 n))


def test_band_portfolio_holds_until_30pct():
    from futures_alpha_graph.track1.lowcost_eval import band
    n = 20
    s0 = np.arange(n, dtype=float)                            # series 19 enters long (top 10%)
    s1 = s0.copy()
    s1[19], s1[16] = 16.0, 19.0                               # 19 drops to rank 17/20 (85th pct): kept
    s2 = s1.copy()
    s2[19] = 5.0                                              # 19 falls below the 70th pct: dropped
    W = band(np.vstack([s0, s1, s2]), 5, long_only=False)
    assert W[0, 19] > 0
    assert W[1, 19] > 0 and W[1, 16] > 0
    assert W[2, 19] == 0
    assert (W[:, :2] < 0).any()


def test_time_series_positions_thresholds():
    from futures_alpha_graph.track1.lowcost_eval import ts_positions
    comp = np.array([[0.6, 0.4, -0.7, -0.2, 1.2]])
    W = ts_positions(comp, long_only=False)
    assert np.allclose(W[0], [0.5, 0, -1.0, 0, 0.5])
    WL = ts_positions(comp, long_only=True)
    assert np.allclose(WL[0], [0.5, 0, 0, 0, 0.5])


def test_cost_models_and_status_reason():
    from types import SimpleNamespace as NS
    from futures_alpha_graph.track1.lowcost_matrix import status_reason
    com, tick_bp = 0.97974, 0.53                              # KOSPI200: commission + 1 tick ~ 1.51bp
    assert com + 1 * tick_bp == pytest.approx(1.50974)
    base = dict(last_date="2026-11-26", volume_median_60d=1000.0, in_U0_last_session=True, base_eligible_last_session=True,
                nh_orderable_qty_read=True, family="X")
    assert status_reason(NS(**base), "2026-11-26").startswith("TRADABLE")
    assert status_reason(NS(**{**base, "in_U0_last_session": False}), "2026-11-26").startswith("FAMILY_DEDUPED")
    assert status_reason(NS(**{**base, "in_U0_last_session": False, "base_eligible_last_session": False}), "2026-11-26").startswith("LISTED_ILLIQUID")
    assert status_reason(NS(**{**base, "last_date": "2025-01-03", "volume_median_60d": float("nan")}), "2026-11-26").startswith("NOT_LISTED")
    assert status_reason(NS(**{**base, "last_date": "2026-11-24"}), "2026-11-26").startswith("NOT_TRADED_LAST_SESSION")
    assert status_reason(NS(**{**base, "nh_orderable_qty_read": float("nan")}), "2026-11-26").startswith("LISTED_U0_NH_UNMAPPED")


def test_universe_masks_family_dedupe_and_cost_rules():
    um, cd = OUT / "universe_masks.parquet", OUT / "cost_daily.parquet"
    if not um.exists() or not cd.exists():
        pytest.skip("local low-cost outputs not present")
    m = pd.read_parquet(um)
    c = pd.read_parquet(cd, columns=["futuresname", "date", "family", "asset_class", "cost_C3_bp"])
    j = m.merge(c, on=["futuresname", "date"], how="left")
    assert not j.duplicated(["u", "date", "family"]).any()          # one series per underlying per day
    assert (j[j.u == "U1"].cost_C3_bp <= 2.5 + 1e-9).all()
    assert (j[j.u == "U3"].cost_C3_bp <= 8.7 + 1e-9).all()
    assert not (j[j.u == "U5"].asset_class == "SINGLE_STOCK").any()
    assert set(j[j.u == "U6"].asset_class) <= {"EQUITY_INDEX", "RATES", "FX"}


def test_backtest_outputs_and_cost_ordering():
    bt = REP / "LOW_COST_UNIVERSE_BACKTEST.csv"
    if not bt.exists():
        pytest.skip("local backtest output not present")
    b = pd.read_csv(bt)
    assert len(b) == 9 * 3 * 3 * 4 * 4
    x = b[b.timing == "E2"].dropna(subset=["gross_sharpe_eval", "net_sharpe_C1", "net_sharpe_C3", "net_sharpe_C4"])
    assert (x.net_sharpe_C1 <= x.gross_sharpe_eval + 1e-9).all()
    assert (x.net_sharpe_C3 <= x.net_sharpe_C1 + 1e-9).all() and (x.net_sharpe_C4 <= x.net_sharpe_C3 + 1e-9).all()
    s = pd.read_csv(REP / "TRANSACTION_COST_SENSITIVITY.csv")
    for _, g in s.groupby(["universe", "method", "portfolio", "timing"]):
        v = g.sort_values("cost_per_side_bp").net_sharpe_eval.dropna().to_numpy()
        assert (np.diff(v) <= 1e-9).all()                    # more cost never helps


def test_reports_present_and_honest():
    for f in ("KR_FUTURES_COST_AUDIT.md", "LOW_COST_FACTOR_REPORT.md", "NH_EXECUTION_FEASIBILITY.md", "FINAL_RECOMMENDATION.md",
              "KR_PRODUCT_COST_MATRIX.csv", "LOW_COST_UNIVERSE_COUNTS.csv", "LOW_COST_UNIVERSE_BACKTEST.csv", "TRANSACTION_COST_SENSITIVITY.csv"):
        assert (REP / f).exists(), f
    fin = (REP / "FINAL_RECOMMENDATION.md").read_text(encoding="utf-8")
    assert "NO-GO" in fin and "UNVERIFIED" in fin


def test_lowcost_endpoint():
    if not (REP / "LOW_COST_UNIVERSE_BACKTEST.csv").exists():
        pytest.skip("local backtest output not present")
    from fastapi.testclient import TestClient
    from futures_alpha_graph.backend.app import app
    r = TestClient(app).get("/api/track1/lowcost")
    assert r.status_code == 200
    d = r.json()
    assert len(d["counts"]) == 9 and d["config"]["version"] == "lowcost-1.0"
    assert {x["group"] for x in d["backtest"]} == {"MULTI_AB", "MULTI_AB_NH"}
    assert all("status_reason" in p for p in d["products"][:5])
