"""Track 1 domestic LLM factor discovery: frozen protocol, signal timing alignment, decile portfolio, DSL KRX
accessors, restored paper formulas, LLM cost guard and leakage checks. Synthetic data is for unit tests only."""
from __future__ import annotations

import hashlib
import json

import numpy as np
import pandas as pd
import pytest

from futures_alpha_graph.factors import dsl
from futures_alpha_graph.settings import ARTIFACTS, PKG, read_json

KRL = ARTIFACTS / "track1_dataset" / "kr_llm"


def test_protocol_frozen_and_hashes_match():
    p = read_json(PKG / "configs" / "track1_kr_protocol.json")
    assert p["version"] == "kr-protocol-1.0" and p["llm"]["model"] == "gpt-4o-2024-11-20"
    assert p["llm"]["pilot"]["cost_cap_usd"] == 1.0 and p["portfolio"]["direction"].startswith("as generated")
    fr = read_json(ARTIFACTS / "track1_dataset" / "kr_freeze" / "FREEZE.json")
    assert fr["protocol_version"] == p["version"]
    cfg = PKG / "configs" / "track1_kr_protocol.json"
    assert hashlib.sha256(cfg.read_bytes()).hexdigest() == fr["files"]["configs/track1_kr_protocol.json"]["sha256"]
    panel = ARTIFACTS / "track1_dataset" / "kr" / "kr_panel.parquet"
    if panel.exists():
        assert hashlib.sha256(panel.read_bytes()).hexdigest() == fr["files"]["artifacts/track1_dataset/kr/kr_panel.parquet"]["sha256"]


def _synthetic(n_series=20, n_days=300, seed=0):
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2021-01-04", periods=n_days, freq="B", tz="UTC")
    cols = [f"K{i:03d}" for i in range(n_series)]
    R = pd.DataFrame(rng.normal(0, 0.01, (n_days, n_series)), index=idx, columns=cols)
    Roo = R.copy()
    CK = pd.DataFrame(0.0, index=idx, columns=cols)
    notional = pd.DataFrame(1e6, index=idx, columns=cols)
    M = pd.DataFrame(True, index=idx, columns=cols)
    U = {"KR_PAPER": M, "KR_MAIN": M, "KR_NON_STOCK": M & False}
    return ({}, idx, R, Roo, CK, notional, U)


def test_primary_timing_uses_return_two_days_ahead():
    from futures_alpha_graph.track1 import kr_eval
    data = _synthetic()
    idx, R = data[1], data[2]
    per = {"full": idx}
    perfect_d2 = kr_eval.evaluate_factor(R.shift(-2), data, per)["KR_PAPER"]       # knows the D+2 return
    perfect_d1 = kr_eval.evaluate_factor(R.shift(-1), data, per)["KR_PAPER"]       # knows only the D+1 return
    assert perfect_d2["ls_primary_C0_full_sharpe"] > 10
    assert abs(perfect_d1["ls_primary_C0_full_sharpe"]) < 3                        # D+1 information is not tradable
    assert perfect_d1["ls_lag0_reference_C0_full_sharpe"] > 10                     # ... only in the non-executable reference


def test_decile_weights_top_bottom_ten_percent():
    from futures_alpha_graph.track1 import kr_eval
    sc = np.arange(30, dtype=float).reshape(1, 30)
    w = kr_eval.weights(sc, long_only=False)[0]
    assert (w[-3:] == 1 / 3).all() and (w[:3] == -1 / 3).all() and w.sum() == pytest.approx(0)
    assert kr_eval.weights(np.arange(9, dtype=float).reshape(1, 9), False).sum() == 0     # < 10 series -> no position


def test_dsl_krx_accessors_are_optional_and_additive():
    idx = pd.date_range("2024-01-01", periods=30, tz="UTC")
    base = pd.DataFrame({"start_utc": idx, "close": 100.0, "adj_close": 100.0, "volume": 10.0, "ret": 0.0})
    ev = dsl.Evaluator({"AAA": base}, idx)
    with pytest.raises(dsl.DSLError):
        ev.eval(dsl.parse('prem("AAA")'))
    kr = base.assign(spot=99.0, basis=-1.0, prem=0.0101, open_interest=5.0, close2=101.0)
    ev2 = dsl.Evaluator({"AAA": kr}, idx)
    assert ev2.eval(dsl.parse('basis("AAA") / spot("AAA")')).dropna().iloc[-1] == pytest.approx(-1 / 99)


def test_restored_b1r_formulas_use_spot_basis_premium():
    from futures_alpha_graph.factors import paper_factors
    from futures_alpha_graph.track1 import kr_factorsets
    r = kr_factorsets.b1r()
    variants = {f["factor_id"] for f in paper_factors.b1_audit() if f["status"] == "VARIANT"}
    assert len(r) == 7 and {f["restores"] for f in r} == variants
    assert all(any(a in f["expr"] for a in ("prem(", "basis(", "spot(")) for f in r)


def test_cost_guard_blocks_calls_over_the_cap(monkeypatch, tmp_path):
    from futures_alpha_graph.track1 import kr_llm

    class Boom:
        class responses:
            @staticmethod
            def create(**k):
                raise AssertionError("must not be called")
    monkeypatch.setattr(kr_llm, "_client", lambda: (Boom(), "sk-test"))
    monkeypatch.setattr(kr_llm, "PILOT_CAP", 0.0)
    monkeypatch.setattr(kr_llm, "OUTD", tmp_path)
    monkeypatch.setattr(kr_llm, "write_json", lambda *a, **k: None)
    r = kr_llm.generate(1)
    assert "cost guard" in r["stopped"] and r["turns"] == []


@pytest.mark.skipif(not (KRL / "pilot_factors.json").exists(), reason="pilot not run")
def test_pilot_outputs_budget_and_no_leakage():
    from futures_alpha_graph.track1 import kr_llm
    raw = read_json(KRL / "pilot_raw_G1.json")
    pf = read_json(KRL / "pilot_factors.json")
    assert raw["model"] == "gpt-4o-2024-11-20" and len(raw["turns"]) == 5
    assert raw["pilot_cost_usd"] <= 1.0 and raw["budget_after"]["project_total_usd"] <= 50.0
    prompt = raw["first_user"] + raw["system"] + "".join(t["user"] for t in raw["turns"])
    for banned in ("sharpe", "backtest", "rank ic", "information coefficient", "performance", "price data", "20250", "20260"):
        assert banned not in prompt.lower()
    assert all(t["user"] == "Please generate another factor." for t in raw["turns"][1:])
    assert {f["lookahead_prefix_test"] for f in pf["factors"] if f.get("dsl_valid")} == {"PASS"}
    assert "no factor was selected" in pf["selection_note"]
    text = json.dumps(raw) + json.dumps(pf) + (kr_llm.LEDGER.read_text(encoding="utf-8") if kr_llm.LEDGER.exists() else "")
    assert "sk-" not in text and "OPENAI_API_KEY" not in text


def test_backend_kr_llm_endpoint():
    from fastapi.testclient import TestClient
    from futures_alpha_graph.backend.app import app
    r = TestClient(app).get("/api/track1/kr_llm")
    assert r.status_code == 200 and r.json()["protocol"]["version"] == "kr-protocol-1.0"
