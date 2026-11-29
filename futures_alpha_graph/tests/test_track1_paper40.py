"""Track 1 Paper-40 fidelity: frozen definitions, classification, FCSR, parse limits, E1/E2/E3 return alignment,
dynamic-polarity lag, multi-factor outputs and engine consistency. Synthetic data is for unit tests only."""
from __future__ import annotations

import hashlib

import numpy as np
import pandas as pd
import pytest

from futures_alpha_graph.factors import dsl
from futures_alpha_graph.settings import ARTIFACTS, PKG, read_json

REP = PKG / "reports" / "track1_dataset_audit"


def test_frozen_config_hash_and_classes():
    cfg = PKG / "configs" / "track1_paper40.json"
    assert hashlib.sha256(cfg.read_bytes()).hexdigest() == (PKG / "configs" / "track1_paper40.sha256").read_text().strip()
    c = read_json(cfg)
    f = {x["abbr"]: x for x in c["factors"]}
    assert len(f) == 40
    assert {k: sum(1 for x in c["factors"] if x["class"] == k) for k in "ABCD"} == {"A": 3, "B": 23, "C": 13, "D": 1}
    assert f["FCSR"]["class"] == "A" and f["FCSR"]["expr"] == 'prem("X")'
    assert f["DMP"]["class"] == "D" and f["DMP"]["expr"] is None
    for abbr in ("FBVI", "BVS", "BAVO", "BMVI", "SFCD", "ABMI"):
        assert f[abbr]["class"] == "B" and f[abbr]["expr"]


def test_definitions_parse_and_llm_limits_unchanged():
    from futures_alpha_graph.track1 import paper40
    defs = paper40.definitions()
    assert sum(1 for d in defs if d["expr"]) == 39
    alows = next(d for d in defs if d["abbr"] == "ALOWS")["expr"].replace('"X"', '"AAA"')
    with pytest.raises(dsl.DSLError):
        dsl.parse(alows)                              # default (LLM-safe) limits still reject large expressions
    paper40.parse(alows)


def test_fcsr_equals_close_over_spot_minus_one():
    panel = ARTIFACTS / "track1_dataset" / "kr" / "kr_panel.parquet"
    if not panel.exists():
        pytest.skip("local KRX panel not present")
    p = pd.read_parquet(panel, columns=["close", "spot_price", "futures_premium_discount"]).dropna()
    assert np.allclose(p.futures_premium_discount, p.close / p.spot_price - 1, rtol=1e-9, atol=1e-12)


def test_condition_alignment_on_synthetic_returns():
    from futures_alpha_graph.track1 import kr_eval
    from futures_alpha_graph.track1.paper40_eval import LAG, forwards
    rng = np.random.default_rng(3)
    idx = pd.date_range("2022-01-03", periods=500, freq="B", tz="UTC")
    cols = [f"K{i:03d}" for i in range(30)]
    R = pd.DataFrame(rng.normal(0, 0.02, (500, 30)), index=idx, columns=cols)
    Roo = pd.DataFrame(rng.normal(0, 0.02, (500, 30)), index=idx, columns=cols)
    fw = forwards(R, Roo)

    def sharpe(score, target):
        W = pd.DataFrame(kr_eval.weights(score.to_numpy(float), False), index=idx, columns=cols)
        r = (W * np.expm1(target.fillna(0))).sum(axis=1)[(W != 0).any(axis=1)]
        return r.mean() / r.std() * np.sqrt(252)
    assert sharpe(R.shift(-1), fw["E1"]) > 10 and abs(sharpe(R.shift(-1), fw["E3"])) < 3     # D+1 info only helps E1
    assert sharpe(Roo.shift(-2), fw["E2"]) > 10 and sharpe(R.shift(-2), fw["E3"]) > 10
    assert sharpe(-R.shift(-2), fw["E3"]) < -10                                             # sign is respected
    assert LAG == {"E1": 1, "E2": 2, "E3": 2}                                               # dynamic polarity uses realised returns only


@pytest.mark.skipif(not (REP / "PAPER40_MULTI_FACTOR_E1_E4.csv").exists(), reason="evaluation not run")
def test_outputs_and_engine_consistency():
    s = pd.read_csv(REP / "PAPER40_SINGLE_FACTOR_E1_E4.csv")
    m = pd.read_csv(REP / "PAPER40_MULTI_FACTOR_E1_E4.csv")
    assert s.factor_id.nunique() == 39 and set(s.condition) == {"E1", "E2", "E3", "E4", "E4_NH", "E4_PAPER"}
    assert not s.loc[s.condition == "E1", "executable"].any() and s.loc[s.condition != "E1", "executable"].all()
    assert set(m.portfolio) == {"static_LS", "static_LO", "dynamic_LS_refLS", "dynamic_LS_refLO", "dynamic_LO_refLO", "dynamic_LO_refLS"}
    summ = read_json(ARTIFACTS / "track1_dataset" / "paper40" / "summary.json")
    cc = summ["consistency_check"]
    assert cc["paper40_P40-03_E3_full_sharpe"] == pytest.approx(cc["kr_eval_B1-03_primary_C0_full_sharpe"], abs=1e-9)
    v = pd.read_csv(REP / "PAPER40_RECLASSIFICATION.csv")
    assert (v.loc[v.computable, "lookahead_prefix_test"] == "PASS").all()
    assert summ["llm_calls"] == 0 and summ["nh_orders"] == 0


def test_backend_paper40_endpoint():
    from fastapi.testclient import TestClient
    from futures_alpha_graph.backend.app import app
    r = TestClient(app).get("/api/track1/paper40")
    assert r.status_code == 200 and len(r.json()["factors"]) == 40
