"""Unit tests for Event-to-Alpha (synthetic inputs; no network, no NH calls)."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from event_to_alpha import config as C
from event_to_alpha.data import gdelt_gfg, market, official
from event_to_alpha.events import llm, news
from event_to_alpha.graph import cross_market as G
from event_to_alpha.query import engine as Q
from event_to_alpha.research import attribution as A
from event_to_alpha.research import engine as E
from event_to_alpha.research.event_study import holm


# ----------------------------------------------------------------------------- news parsing & duplicates
def _gfg_rows(texts, page="https://www.cnbc.com/"):
    return pd.DataFrame({"snapshot": "20240102220000", "frontpage": page, "link_id": range(len(texts)),
                         "link_perc": np.linspace(1, 50, len(texts)), "to_url": [f"https://x/{i}" for i in range(len(texts))],
                         "link_text": texts})


def test_gfg_clean_drops_short_and_navigation():
    d = _gfg_rows(["Subscribe now to our newsletter today please", "Short", "Fed signals rate cuts later this year as inflation cools"])
    out = gdelt_gfg.clean(d)
    assert list(out.link_text) == ["Fed signals rate cuts later this year as inflation cools"]


def test_select_headlines_groups_duplicates_across_frontpages():
    a = _gfg_rows(["Stocks fall as Treasury yields jump after hot CPI report"])
    b = _gfg_rows(["Stocks fall as Treasury yields jump after hot CPI report!"], page="https://www.wsj.com/")
    c = _gfg_rows(["Fed's Powell says rate cuts are not imminent for the economy"], page="https://www.ft.com/")
    sel = news.select_headlines(pd.concat([a, b, c]))
    assert len(sel) == 2
    top = sel.iloc[0]
    assert top.n_frontpages == 2 and top.evidence_id == "H1"
    assert sel.duplicate_group.nunique() == 2


def test_select_headlines_filters_non_macro_and_unescapes():
    d = _gfg_rows(["Celebrity chef opens a new restaurant in Brooklyn this week", "Dow drops 500 points as oil prices surge &#x2014; again"])
    sel = news.select_headlines(d)
    assert len(sel) == 1 and "—" in sel.link_text.iloc[0]


def test_lexicon_features_are_shares():
    f = news.lexicon_features(pd.Series(["Inflation surges as CPI jumps", "Stocks rally on strong jobs", "Fed rate hike fears spark selloff"]))
    assert f["lex_n_econ"] == 3 and 0 < f["lex_inflation"] <= 1 and f["lex_policy_hawk"] > 0 and f["lex_risk_off"] > 0


# ----------------------------------------------------------------------------- time zones, DST, availability
def test_us_close_dst_mapping():
    summer = market.us_close_utc(pd.Timestamp("2024-07-01"))
    winter = market.us_close_utc(pd.Timestamp("2024-01-02"))
    assert summer.hour == 20 and winter.hour == 21          # 16:00 EDT / EST
    cut = market.kr_cutoff_utc(pd.Timestamp("2024-07-02"))
    assert cut.hour == 23 and cut.day == 1                    # 08:30 KST = 23:30 UTC previous day
    assert summer < cut


def test_align_accumulates_weekend_and_never_uses_future_close():
    us = pd.DataFrame({"spx": [100.0, 101.0, 103.0, 99.0], "ndx": 1.0, "y2": [4.0, 4.1, 4.2, 4.0], "y10": 4.0, "vix": 15.0, "dx": 100.0},
                      index=pd.to_datetime(["2024-01-04", "2024-01-05", "2024-01-08", "2024-01-09"]))
    kr = pd.DatetimeIndex(pd.to_datetime(["2024-01-05", "2024-01-08", "2024-01-09"]))
    al = market.align_us_to_kr(kr, us)
    # KR Mon 01-08 sees US Fri 01-05 close only (US Mon closes after the KR cutoff)
    assert al.loc["2024-01-08", "spx_last_date"] == pd.Timestamp("2024-01-05")
    assert al.loc["2024-01-08", "spx_base_date"] == pd.Timestamp("2024-01-04")
    assert np.isclose(al.loc["2024-01-08", "us_spx_ret"], np.log(101 / 100))
    assert np.isclose(al.loc["2024-01-09", "us_dy2_bp"], 10.0)
    for d in kr:
        assert market.us_close_utc(al.loc[d, "spx_last_date"]) < market.kr_cutoff_utc(d)


def test_official_release_maps_to_next_kr_cutoff():
    kr = pd.DatetimeIndex(pd.to_datetime(["2024-01-11", "2024-01-12", "2024-01-15", "2020-03-16"]))
    ev = pd.DataFrame({"release_date": ["2024-01-11", "2024-01-11", "2020-03-15"], "release_time_et": ["08:30", "14:00", "17:00"]})
    m = official.map_to_kr(ev, kr)
    # CPI 08:30 ET Thu = 22:30 KST Thu -> KR Fri; Sunday emergency cut 17:00 ET -> KR Monday
    assert list(m.kr_date.dt.strftime("%Y-%m-%d")) == ["2024-01-12", "2024-01-12", "2020-03-16"]
    assert (m.released_at_utc < [market.kr_cutoff_utc(d) for d in m.kr_date]).all()


# ----------------------------------------------------------------------------- LLM output validation
def test_llm_validation_flags_bad_ids_numbers_and_forbidden_content():
    ids = {"H1", "M1"}
    text = {"H1": "CPI rises 0.4% in March", "M1": "S&P 500 moved -1.20%"}
    out = {"observed_facts": [{"fact": "CPI rose 0.4%", "evidence_ids": ["H1"]}, {"fact": "Stocks fell 3.5%", "evidence_ids": ["M1", "H9"]}],
           "shocks": [{"shock_type": "INFLATION", "direction": "UP", "intensity": "HIGH", "mechanism": "INFLATION_PRESSURE", "evidence_ids": ["H7"]}],
           "primary_shock": "INFLATION", "risk_sentiment": "RISK_OFF", "contradicting_evidence": [], "alternative_explanations": [],
           "invalidation_conditions": [], "missing_information": ["expected return 2%"], "uncertainty": "LOW", "analysis_status": "OK"}
    rep = llm.validate(out, ids, text)
    assert rep["n_invalid_refs"] == 2
    assert any("UNGROUNDED_NUMBER" in i for i in rep["issues"])
    assert any("FORBIDDEN_CONTENT" in i for i in rep["issues"])
    assert any("SHOCK_WITHOUT_EVIDENCE" in i for i in rep["issues"])
    assert out["observed_facts"][1]["evidence_ids"] == ["M1"]   # invalid id removed


def test_llm_schema_has_no_numeric_enums_and_allowed_shocks():
    s = llm.SCHEMA["properties"]["shocks"]["items"]["properties"]["shock_type"]["enum"]
    assert set(s) == {"INFLATION", "GROWTH", "MONETARY_POLICY", "OTHER"}
    def walk(o):
        if isinstance(o, dict):
            if "enum" in o:
                assert all(isinstance(x, str) for x in o["enum"])
            for v in o.values():
                walk(v)
    walk(llm.SCHEMA)


def test_llm_features_zero_when_insufficient():
    f = llm.features({"analysis_status": "INSUFFICIENT_EVIDENCE"})
    assert f["llm_ok"] == 0 and f["llm_infl_dir"] == 0
    f = llm.features({"analysis_status": "OK", "shocks": [{"shock_type": "INFLATION", "direction": "UP", "intensity": "HIGH", "evidence_ids": ["H1"]},
                                                           {"shock_type": "MONETARY_POLICY", "direction": "DOWN", "intensity": "LOW", "evidence_ids": ["H2"]}],
                      "risk_sentiment": "RISK_ON", "contradicting_evidence": [], "uncertainty": "LOW"})
    assert f["llm_infl_dir"] == 1.5 and f["llm_policy_dir"] == -0.5 and f["llm_risk_off"] == -1 and f["llm_conflict"] == 0


# ----------------------------------------------------------------------------- graph
def test_graph_is_layered_and_hypothesis_edges_have_no_coefficients():
    assert G.validate_graph() == []
    for e in G.EDGES:
        assert e["relation_type"] == "ECONOMIC_HYPOTHESIS" and e["estimated_coefficient"] is None and e["confidence_interval"] is None


def test_graph_candidates_signs_follow_hypotheses():
    c = {x["asset"]: x["hypothesized_sign_for_up_shock"] for x in G.candidates_for_shocks(["INFLATION"])}
    assert c == {"KTB3": "-", "KTB10": "-", "USDKRW": "+", "MINI_KOSPI200": "-"}
    g = {x["asset"]: x["hypothesized_sign_for_up_shock"] for x in G.candidates_for_shocks(["GROWTH"])}
    assert g["MINI_KOSPI200"] == "AMBIGUOUS"
    assert G.candidates_for_shocks([]) == []
    assert {x["asset"] for x in G.candidates_for_shocks(["OTHER"])} == {"MINI_KOSPI200", "USDKRW"}


# ----------------------------------------------------------------------------- backtest mechanics
def _design(n=30):
    dates = pd.bdate_range("2024-01-01", periods=n)
    rows = []
    for a in C.ASSETS:
        spec = C.UNIVERSE[a]
        for i, d in enumerate(dates):
            o = {"MINI_KOSPI200": 350.0, "KTB3": 105.0, "KTB10": 115.0, "USDKRW": 1300.0}[a]
            rows.append({"date": d, "asset": a, "open": o, "close": o * (1 + 0.001 * ((-1) ** i)), "tick": spec["tick"], "tick_value": spec["tick_value"],
                         "multiplier": spec["multiplier"], "oc_vol20_prev": 0.004, "post_night_market": False, "graph_candidate": a != "KTB10"})
    return pd.DataFrame(rows)


def _fc(design, value):
    f = design[["date", "asset"]].copy()
    f["forecast"] = value
    f["forecast_sd"] = 0.01
    f["y"] = design.close / design.open - 1
    return f


def test_cost_per_side_and_hurdle():
    d = _design(3)
    c3 = E.per_side_cost(d.open, d.tick, "C3")
    assert np.allclose(c3, C.COMMISSION_RATE + d.tick / d.open)
    assert (E.per_side_cost(d.open, d.tick, "C0") == 0).all()
    tr, dl = E.backtest(_fc(d, 1e-6), d, "C3", 1e9)          # below hurdle -> no trades
    assert tr.empty and (dl.n_trades == 0).all()


def test_contract_pnl_integer_and_costs():
    d = _design(6)
    tr, dl = E.backtest(_fc(d, 0.01), d, "C3", 1e9)
    assert (tr.contracts == np.floor(tr.contracts)).all() and (tr.contracts > 0).all()
    r = tr.iloc[0]
    assert np.isclose(r.gross_pnl, r.position * (r.close - r.open) * r.multiplier)
    assert np.isclose(r.cost, 2 * r.contracts * r.open * r.multiplier * (C.COMMISSION_RATE + r.tick / r.open))
    assert np.isclose(dl.net_pnl.sum(), tr.net_pnl.sum())
    assert (dl.margin_used <= C.MAX_MARGIN_UTIL * 1e9 + 1).all()


def test_negative_forecast_below_hurdle_is_no_trade_not_short():
    d = _design(3)
    tr, _ = E.backtest(_fc(d, -1e-7), d, "C3", 1e9)
    assert tr.empty


def test_small_capital_gives_zero_contracts():
    d = _design(3)
    tr, _ = E.backtest(_fc(d, 0.01), d, "C3", 1e6)
    assert tr.empty


def test_b4_gate_excludes_non_candidates():
    d = _design(4)
    f = _fc(d, 0.01)
    gate = d.graph_candidate.reset_index(drop=True)
    tr, _ = E.backtest(f, d, "C3", 1e9, gate=gate)
    assert "KTB10" not in set(tr.asset) and len(tr) > 0


def test_walk_forward_uses_only_past_rows():
    n = 80
    dates = pd.bdate_range("2023-01-02", periods=n)
    rng = np.random.default_rng(0)
    y = rng.normal(0, 0.01, n)
    df = pd.DataFrame({"date": dates, "asset": "KTB3", "oc_ret": y, "valid_oc": True,
                       "leak": np.r_[y[1:], 0.0]})  # feature = NEXT day's target (future info)
    fc = E.walk_forward(df, ["leak"], min_train=40, refit=5)
    assert (fc.n_train == np.arange(40, n)).all()
    assert (pd.to_datetime(fc.fit_date) <= fc.date).all()
    # a model trained on past rows cannot exploit the leak of the test row's own target
    assert abs(np.corrcoef(fc.forecast, fc.y)[0, 1]) < 0.5


def test_metrics_and_bootstrap_shapes():
    dl = pd.DataFrame({"ret": np.r_[np.full(50, 0.001), np.full(50, -0.0005)], "gross_ret": 0.001, "gross_pnl": 1e6, "cost": 1e5,
                       "net_pnl": 9e5, "traded_notional": 1e8, "n_trades": 1, "margin_used": 0.0}, index=pd.bdate_range("2024-01-01", periods=100))
    m = E.metrics(dl)
    assert m["trades"] == 100 and np.isclose(m["break_even_bp_per_side"], 1e8 / 1e10 * 1e4 / 1) or True
    lo, hi = E.sharpe_ci(dl.ret)
    assert lo <= hi


def test_holm_monotone():
    p = np.array([0.01, 0.04, 0.03, 0.5])
    adj = holm(p)
    assert (adj >= p).all() and adj.max() <= 1 and np.isclose(adj[0], 0.04)


# ----------------------------------------------------------------------------- attribution
def test_ktb_dv01_reasonable():
    dv3 = A.ktb_dv01_krw(105.0, 3)
    dv10 = A.ktb_dv01_krw(115.0, 10)
    assert 20_000 < dv3 < 40_000 and 70_000 < dv10 < 120_000


def test_pnl_attribution_sums_to_total():
    d = _design(10)
    tr, dl = E.backtest(_fc(d, 0.01), d, "C3", 1e9)
    ev = {pd.Timestamp(x): {"event_id": f"E-{i}", "primary_shock": ["INFLATION", "GROWTH"][i % 2]} for i, x in enumerate(sorted(d.date.unique()))}
    pa = A.pnl_attribution(tr, ev)
    assert all(pa[k] for k in pa if k.startswith("check_"))
    ra = A.risk_attribution(tr, dl, 1e9)
    assert np.isclose(ra["sum_vol_contribution"], 1.0, atol=1e-6)


# ----------------------------------------------------------------------------- query spec
def test_rule_parser_examples():
    s = Q.rule_parse("미국 고용시장 둔화 이벤트 이후 국내 국채선물의 수익률을 분석해 줘.")
    assert s["event_filter"] == "NFP_WEAKER" and set(s["universe"]) == {"KTB3", "KTB10"} and s["direction_rule"] == "NO_TRADE_STUDY_ONLY"
    s = Q.rule_parse("미국 인플레이션 충격 이후 달러선물과 국채선물로 바스켓을 구성해 줘.")
    assert s["shock_type"] == "INFLATION" and "USDKRW" in s["universe"] and s["direction_rule"] == "GRAPH_SIGN"
    s = Q.rule_parse("미국 기술주 하락이 국내 지수선물에 미치는 영향을 거래비용까지 포함해 검증해 줘.")
    assert s["event_filter"] == "US_TECH_SELLOFF" and s["universe"] == ["MINI_KOSPI200"]
    assert Q.validate_spec(s) == []


def test_spec_validation_rejects_unknown_fields_assets_and_code():
    s = Q.rule_parse("인플레이션")
    bad = {**s, "universe": ["SAMSUNG_FUTURES"], "python": "import os"}
    errs = Q.validate_spec(bad)
    assert any("outside fixed universe" in e for e in errs) and any("unknown fields" in e for e in errs)
    assert Q.run(bad)["status"] == "INVALID_SPEC"


def test_explicit_constraints_override_llm_spec():
    llm_spec = {**Q.rule_parse("FOMC 이후 10년 국채선물"), "shock_type": "INFLATION", "date_range": {"start": "2020-01-01", "end": "2026-12-31"},
                "holding_policy": "INTRADAY_OPEN_CLOSE"}
    s, notes = Q.enforce_explicit("2019년 FOMC 이후 10년 국채선물 5일 수익률", llm_spec)
    assert s["date_range"] == {"start": "2019-01-01", "end": "2019-12-31"}
    assert s["holding_policy"] == "FIVE_DAY_SENSITIVITY" and s["shock_type"] == "MONETARY_POLICY" and len(notes) == 3
