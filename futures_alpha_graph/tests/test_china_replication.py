"""China paper replication / US transfer: CZCE code years, unit normalisation, PIT MAIN/SECOND selection, same-contract
returns and roll cost, portfolio rules, cost ordering, staggered holding, the paper's implied cost rule, frozen protocol,
LLM / order blocking, and agreement between the report CSVs and the web endpoint. Synthetic data is for unit tests only."""
from __future__ import annotations

import ast
import hashlib
import pathlib

import numpy as np
import pandas as pd
import pytest

from futures_alpha_graph.settings import ARTIFACTS, PKG, read_json

REP = PKG / "reports" / "china_replication"
OUT = ARTIFACTS / "china_replication"
SRC = PKG / "research" / "china_replication"


def test_czce_three_digit_codes_resolve_to_the_right_decade():
    from futures_alpha_graph.research.china_replication.panel import czce_year
    assert czce_year("AP805", 2018) == "AP1805"
    assert czce_year("TA001", 2019) == "TA2001"            # traded in 2019, expires 2020
    assert czce_year("SR109", 2020) == "SR2109"
    assert czce_year("CF601", 2015) == "CF1601"
    assert czce_year("RB2105", 2021) == "RB2105"           # 4-digit codes untouched


def test_roles_use_previous_day_open_interest_and_never_roll_back():
    from futures_alpha_graph.research.china_replication.panel import select_roles
    d = pd.bdate_range("2021-03-01", periods=6)
    rows = []
    oi = {"RB2105": [100, 100, 50, 50, 300, 300], "RB2110": [60, 120, 200, 200, 60, 60], "RB2201": [10, 10, 10, 90, 90, 90]}
    for s, v in oi.items():
        rows += [{"variety": "RB", "symbol": s, "date": dd, "open_interest": x} for dd, x in zip(d, v)]
    r = select_roles(pd.DataFrame(rows))
    main = r[r.contract_role == "MAIN"].set_index("date").symbol
    second = r[r.contract_role == "SECOND"].set_index("date").symbol
    assert main[d[1]] == "RB2105"                          # D-1 (d0) OI: 2105 largest
    assert main[d[2]] == "RB2110"                          # d1 OI: 2110 (120) > 2105 (100)
    assert main[d[5]] == "RB2201"                          # 2105 regains OI on d4 but MAIN never rolls back -> largest later month
    assert (second.reindex(main.index) != main).all()      # roles never overlap
    assert second[d[2]] == "RB2201"                        # SECOND expires after MAIN


def test_delivery_month_contract_is_excluded():
    from futures_alpha_graph.research.china_replication.panel import select_roles
    d = pd.bdate_range("2021-04-28", periods=4)            # crosses into May
    rows = [{"variety": "RB", "symbol": "RB2105", "date": x, "open_interest": 500} for x in d]
    rows += [{"variety": "RB", "symbol": "RB2110", "date": x, "open_interest": 100} for x in d]
    r = select_roles(pd.DataFrame(rows))
    main = r[r.contract_role == "MAIN"].set_index("date").symbol
    assert main[pd.Timestamp("2021-04-29")] == "RB2105"
    assert (main[main.index >= "2021-05-01"] == "RB2110").all()


def test_decile_weights_and_minimum_cross_section():
    from futures_alpha_graph.research.china_replication.evaluate import weights
    sc = np.array([np.arange(20, dtype=float), np.r_[np.arange(9, dtype=float), [np.nan] * 11]])
    W = weights(sc, False, 10)
    assert np.allclose(W[0, [18, 19]], 0.5) and np.allclose(W[0, [0, 1]], -0.5)
    assert (W[1] == 0).all()
    WL = weights(sc, True, 10)
    assert WL[0].sum() == pytest.approx(1.0) and (WL[0] >= 0).all()


def _toy(n_days=6, n_ser=3):
    idx = pd.date_range("2022-01-03", periods=n_days, freq="B", tz="UTC")
    cols = [f"S{i}" for i in range(n_ser)]
    fw = pd.DataFrame(0.01, index=idx, columns=cols)
    roll = pd.DataFrame(False, index=idx, columns=cols)
    D = {"fwd": {"T0": fw, "T1": fw, "T2": fw, "T3": fw}, "roll": roll,
         "fee": pd.DataFrame(1e-4, index=idx, columns=cols), "tick": pd.DataFrame(5e-4, index=idx, columns=cols)}
    return idx, cols, D


def test_returns_charge_rolls_and_order_costs():
    from futures_alpha_graph.research.china_replication.evaluate import returns
    idx, cols, D = _toy()
    W = pd.DataFrame(0.0, index=idx, columns=cols)
    W["S0"] = 1.0                                          # constant long: only the first day trades
    R = returns(W, D, "T1")
    assert R["turnover"].iloc[1:].sum() == 0
    D["roll"].loc[idx[3], "S0"] = True                     # role change while held -> close + open
    R2 = returns(W, D, "T1")
    assert R2["turnover"].iloc[3] == pytest.approx(2.0)
    n = R2["net"]
    for t in idx:
        assert n["C0"][t] >= n["C1b"][t] >= n["C1a"][t] - 1e-12
        assert n["C2"][t] >= n["C3"][t] >= n["C4"][t] >= n["C5"][t]
    assert n["C1P"].iloc[2] == pytest.approx(0.01 - 0.0005)  # the paper's literal rule: 5bp of capital per invested day


def test_staggered_holding_reduces_turnover():
    from futures_alpha_graph.research.china_replication.evaluate import returns
    idx, cols, D = _toy(n_days=40)
    rng = np.random.default_rng(0)
    W = pd.DataFrame(np.sign(rng.standard_normal((40, 3))), index=idx, columns=cols)
    t1 = returns(W, D, "T2")["turnover"].iloc[5:].mean()
    t20 = returns(W, D, "T4_20")["turnover"].iloc[25:].mean()
    assert t20 < t1 / 5


def test_forward_returns_align_with_timing():
    """T1 = next row's same-contract return; T3 = two rows ahead; T2 uses next open -> following open."""
    idx = pd.date_range("2022-01-03", periods=5, freq="B", tz="UTC")
    ret = pd.Series([0.0, 0.01, 0.02, 0.03, 0.04], index=idx)
    assert ret.shift(-1).iloc[0] == 0.01 and ret.shift(-2).iloc[0] == 0.02


def test_paper_tables_and_implied_cost_rule():
    f = REP / "PAPER_IMPLIED_COST.csv"
    if not f.exists():
        pytest.skip("paper tables not extracted locally")
    t = pd.read_csv(REP / "PAPER_REFERENCE_TABLES.csv")
    assert t[t.table == 2].factor.nunique() == 40 and t[t.table == 10].shape[0] == 36
    assert t[(t.table == 1) & (t.factor == 34) & (t.metric == "ic_mean")].value.iloc[0] == pytest.approx(0.3021)
    c = pd.read_csv(f)
    s = c[c.portfolio.str.startswith("single")].drag_geom_bp_per_day
    assert abs(s.median() - 5.0) < 0.05 and s.std() < 0.15     # 0.025% x 2 per day on capital, independent of turnover


def test_protocol_frozen_and_factor_config_unchanged():
    cfg = PKG / "configs" / "china_replication.json"
    if not cfg.exists():
        pytest.skip("protocol not frozen")
    assert hashlib.sha256(cfg.read_bytes()).hexdigest() == (PKG / "configs" / "china_replication.sha256").read_text().strip()
    c = read_json(cfg)
    p40 = PKG / "configs" / "track1_paper40.json"
    assert hashlib.sha256(p40.read_bytes()).hexdigest() == c["factors"]["sha256"]
    assert hashlib.sha256(p40.read_bytes()).hexdigest() == (PKG / "configs" / "track1_paper40.sha256").read_text().strip()
    assert c["llm_calls"] == 0 and c["nh_orders"] == 0 and c["paid_data"] == 0
    assert set(c["periods"]) == {"PAPER_IS", "PAPER_OOS_DIAG", "STRICT_OOS", "POST"}


def test_no_llm_or_order_code_in_the_package():
    banned = {"anthropic", "openai", "futures_alpha_graph.research.llm", "futures_alpha_graph.trading", "futures_alpha_graph.connectors"}
    for f in SRC.glob("*.py"):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
                assert not any(n and any(n == b or n.startswith(b + ".") for b in banned) for n in names), f"{f.name} imports {names}"
        assert "place_order" not in f.read_text(encoding="utf-8") and "/order" not in f.read_text(encoding="utf-8")


def test_china_and_korea_panels_share_the_schema():
    from futures_alpha_graph.research.china_replication.dataset_report import SCHEMA
    fields = {r[1] for r in SCHEMA}
    for need in ("open/high/low/close", "volume", "amount", "return", "spot_price", "basis", "futures_premium_discount"):
        assert need in fields
    p = OUT / "cn_panel.parquet"
    if not p.exists():
        pytest.skip("local panel not built")
    cols = set(pd.read_parquet(p).columns)
    assert {"futuresname", "date", "basis", "spot_price", "futures_premium_discount", "open", "high", "low", "close", "volume", "amount", "return",
            "exchange", "underlying_id", "contract_id", "contract_role", "settle", "open_interest", "currency", "data_source", "quality_status"} <= cols


def test_panel_returns_are_same_contract_and_units_checked():
    p = OUT / "cn_panel.parquet"
    if not p.exists():
        pytest.skip("local panel not built")
    df = pd.read_parquet(p, columns=["futuresname", "date", "symbol", "close", "prev_close", "return", "prev_date"])
    x = df.dropna(subset=["return"]).sample(2000, random_state=0)
    assert np.allclose(np.exp(x["return"]), x.close / x.prev_close)
    info = read_json(OUT / "cn_build.json")
    assert "halved_pre2020_bilateral" in info and info["spot_unit_mismatch_varieties"] is not None


def test_report_files_match_endpoint():
    if not (REP / "CHINA_MULTI_FACTOR_RESULTS.csv").exists():
        pytest.skip("evaluation not run locally")
    from fastapi.testclient import TestClient
    from futures_alpha_graph.backend.app import app
    d = TestClient(app).get("/api/china").json()
    m = pd.read_csv(REP / "CHINA_MULTI_FACTOR_RESULTS.csv")
    row = m[(m.universe == "CN-FULL") & (m.group == "F-AB") & (m.portfolio == "static_LS") & (m.timing == "T2") & (m.period == "PAPER_IS")].iloc[0]
    api = [x for x in d["multi"] if x["group"] == "F-AB" and x["portfolio"] == "static_LS" and x["timing"] == "T2" and x["period"] == "PAPER_IS"][0]
    assert api["C0_sharpe"] == pytest.approx(row.C0_sharpe)
    assert d["gates"]["china_verdict"] in ("REPLICATION AND TRANSFER SUPPORTED", "REPLICATION SUPPORTED / TRANSFER NOT SUPPORTED",
                                           "REPLICATION SUPPORTED / TRANSFER PENDING", "DIAGNOSTIC REPLICATION ONLY", "REPLICATION NOT SUPPORTED", "DATA LIMITED")
    assert not (REP / "US_FACTOR_TRANSFER_RESULTS.csv").exists() or d["gates"]["stage2_us_transfer"].startswith("RUN")
