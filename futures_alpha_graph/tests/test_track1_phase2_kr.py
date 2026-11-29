"""Track 1 Phase 2 (overseas roll/settlement audit, Databento quote) and the domestic KRX re-scope (data.go.kr):
exchange calendars, role selection without look-ahead, no return across contracts, stale rows, classification,
key handling, gates, licences (no raw data tracked), backend endpoints. Synthetic data is for unit tests only."""
from __future__ import annotations

import json
import subprocess

import numpy as np
import pandas as pd
import pytest

from futures_alpha_graph.settings import ARTIFACTS, PKG, REPO, read_json
from futures_alpha_graph.track1 import roll_calendar as rc

REP = PKG / "reports" / "track1_dataset_audit"
KR = ARTIFACTS / "track1_dataset" / "kr"


# ------------------------------------------------------------------ exchange calendars (overseas roll prediction)
def test_anchor_rules_on_known_dates():
    cal = pd.bdate_range("2024-01-01", "2026-12-31")
    assert rc.anchor("LTD3F", 2025, 3, cal) == pd.Timestamp("2025-03-21")       # 3rd Friday
    assert rc.anchor("FX3W2", 2025, 3, cal) == pd.Timestamp("2025-03-17")       # 2 business days before 3rd Wed (19th)
    assert rc.anchor("FND", 2025, 3, cal) == pd.Timestamp("2025-02-28")         # last business day of previous month
    assert rc.anchor("CL25", 2025, 2, cal) == pd.Timestamp("2025-01-21")        # 3 business days before Jan 25 (Sat -> Fri 24)
    assert rc.anchor("NG1", 2025, 2, cal) == pd.Timestamp("2025-01-29")         # 3 business days before Feb 1
    assert rc.anchor("FND_METAL", 2025, 4, cal) == rc.anchor("FND", 2025, 4, cal)   # split families share the anchor


def test_predicted_rolls_match_massive_ground_truth_for_es():
    ev = pd.read_csv(REP / "NH_ROLL_EVENTS.csv")
    rules = pd.read_csv(REP / "NH_ROLL_RULES.csv").set_index("product")
    es = ev[(ev["product"] == "ES") & (ev.source == "G1_MASSIVE")]
    sessions = pd.bdate_range("2024-06-01", "2026-12-31")
    pr = rc.predicted_rolls("ES", sessions, int(rules.loc["ES", "k"]), "2024-12-01", "2026-11-27").set_index("to")
    hits = [abs((pr.loc[t, "roll_session"] - pd.Timestamp(d)).days) <= 3 for t, d in zip(es["to"], es.roll_session) if t in pr.index]
    assert len(hits) >= 7 and np.mean(hits) >= 0.95


def test_roll_audit_integrity_flags_and_exclusions():
    ra = read_json(ARTIFACTS / "track1_dataset" / "quality" / "roll_audit.json")
    assert ra["I1_settlement"]["pass"] and ra["I1_settlement"]["min_matched_share_non_roll"] >= 0.95
    assert ra["I4_cross_endpoint"]["pass"]
    rules = pd.read_csv(REP / "NH_ROLL_RULES.csv")
    ver = set(rules.loc[rules.status == "VERIFIED", "product"])
    assert {"ES", "ZN", "6E"} <= ver
    assert "CL" not in ver and "LE" not in ver                     # volume-driven rolls stay excluded
    fe = read_json(ARTIFACTS / "track1_dataset" / "factor_eval" / "summary.json")
    used = set(fe["integrity_gate"]["I2_verified_products"])
    assert used <= ver and not (used & set(ra["I4_cross_endpoint"]["products_below_0_99"]))
    assert fe["llm_calls"] == 0 and fe["nh_calls"] == 0
    # committed events CSV carries no price-derived columns from the personal-use Massive bars
    assert not {"nh_logret_roll_day", "to_contract_logret", "roll_jump"} & set(pd.read_csv(REP / "NH_ROLL_EVENTS.csv").columns)


def test_factor_eval_masks_roll_sessions_and_reports_no_flipped_signs():
    df = pd.read_csv(REP / "TRACK1_FACTOR_REEVALUATION.csv")
    ev = df[df.state == "EVALUATED"]
    assert set(ev.regime) == {"FULL", "CLOSE"} and set(ev.universe) == {"ALL", "COMMODITY"}
    assert (df.loc[df.state == "SKIPPED_NEEDS_OHLC_OR_AMOUNT", "regime"] == "CLOSE").all()
    assert ev.bh_q.between(0, 1).all()


# ------------------------------------------------------------------ Databento quote (no key, no purchase)
def test_databento_quote_mapping_and_no_key():
    from futures_alpha_graph.track1 import databento_quote as dq
    assert dq.NH_TO_GLOBEX == {"KW": "KE", "DA": "DC", "FF": "ZQ", "MSI": "SIL"}
    q = read_json(ARTIFACTS / "track1_dataset" / "quality" / "databento_quote.json")
    assert "no API key" in q["source"] and q["standard_plan_cost_all_requests_usd"] == 0.0
    agg = pd.read_csv(REP / "DATABENTO_COST_ESTIMATE.csv").set_index(["universe", "period"])
    a = agg.loc[("NH_CME_ALL", "2011-2026")]
    assert 0 < a.cont_v01_total_usd < a.all_contracts_total_usd


# ------------------------------------------------------------------ data.go.kr client: key handling
def test_key_is_decoded_once_and_redacted(tmp_path, monkeypatch):
    from futures_alpha_graph.track1 import datagokr as dg
    f = tmp_path / "k.env"
    f.write_text("DATA_GO_KR_SERVICE_KEY=abc%2Bdef%3D%3D\n", encoding="utf-8")
    monkeypatch.setattr(dg, "KEY_FILE", f)
    assert dg._key() == "abc+def=="                                   # percent-encoded key decoded before requests encodes it
    c = dg.Client()
    assert "abc" not in c._redact("https://x?serviceKey=abc%2Bdef%3D%3D&a=1 abc+def==")
    f.write_text("DATA_GO_KR_SERVICE_KEY=\n", encoding="utf-8")
    with pytest.raises(RuntimeError):
        dg._key()


def test_key_file_is_git_ignored_and_untracked():
    r = subprocess.run(["git", "check-ignore", "-q", "secrets/data_go_kr.env"], cwd=REPO, capture_output=True)
    assert r.returncode == 0
    tracked = subprocess.run(["git", "ls-files", "secrets", "futures_alpha_graph/artifacts/track1_dataset/kr",
                              "futures_alpha_graph/artifacts/track1_dataset/raw"], cwd=REPO, capture_output=True, text=True).stdout
    assert not [x for x in tracked.splitlines() if x.endswith((".env", ".parquet", ".jsonl", ".json.gz"))]


# ------------------------------------------------------------------ KRX panel rules (synthetic)
def _rows():
    """Two contracts of one product: A expires 2025-03 (OI falls), B expires 2025-06 (OI rises)."""
    dates = pd.bdate_range("2025-02-03", periods=30)
    out = []
    for i, d in enumerate(dates):
        for c, exp, oi, px in (("1X1A", "202503", 1000 - 30 * i, 100 + i), ("1X1B", "202506", 100 + 40 * i, 200 + 2 * i)):
            if c == "1X1A" and i > 25:
                continue
            out.append({"product": "TEST", "date": d, "srtnCd": c, "isinCd": c, "expiry_ym": exp, "asset_class": "SINGLE_STOCK",
                        "exp_period": pd.Period(exp[:4] + "-" + exp[4:], "M"), "clpr": float(px), "mkp": float(px), "hipr": px + 1.0,
                        "lopr": px - 1.0, "trqu": 50.0, "trPrc": 50.0 * px * 10, "sptPrc": float(px), "stmPrc": float(px), "opnint": float(oi)})
    return pd.DataFrame(out)


def test_roles_use_previous_day_oi_and_never_roll_back():
    from futures_alpha_graph.track1 import kr_dataset as kd
    d = _rows()
    ct = kd.contract_table(d)
    roles = kd.select_roles(d, ct)
    oi = d.pivot_table(index="date", columns="srtnCd", values="opnint")
    first_b = roles.loc[roles.MAIN == "1X1B", "date"].min()
    prev = oi.index[oi.index.get_loc(first_b) - 1]
    assert oi.loc[prev, "1X1B"] > oi.loc[prev, "1X1A"]              # switch decided on t-1 information
    m = roles.MAIN.tolist()
    assert m == sorted(m, key=lambda c: c[-1])                     # A ... A B ... B (never back)
    assert roles.loc[roles.MAIN == "1X1A", "SECOND"].eq("1X1B").all()


def test_returns_never_span_two_contracts():
    from futures_alpha_graph.track1 import kr_dataset as kd
    d = _rows()
    ct = kd.contract_table(d)
    p = kd.build_panel(d, kd.select_roles(d, ct), ct)
    main = p[p.contract_role == "MAIN"].sort_values("date")
    roll = main[main.roll_day].iloc[0]
    own = d[(d.srtnCd == roll.contract_id)].set_index("date").clpr
    prev = own.index[own.index.get_loc(roll.date) - 1]
    assert roll["return"] == pytest.approx(np.log(own[roll.date] / own[prev]))   # new contract's own return
    assert abs(roll["return"]) < 0.05                                           # not the A->B price gap (~ln 2)
    assert (p.amount == d.set_index(["srtnCd", "date"]).trPrc.reindex(list(zip(p.contract_id, p.date))).to_numpy()).all()


def test_stale_rows_after_last_trade_are_dropped():
    from futures_alpha_graph.track1 import kr_dataset as kd
    d = _rows()
    stale = d[d.srtnCd == "1X1A"].tail(1).assign(date=pd.Timestamp("2026-01-05"), trqu=0.0)
    d2 = pd.concat([d, stale], ignore_index=True)
    ct = kd.contract_table(d2)
    assert ct.loc["1X1A", "stale_rows_after_last_trade"] == 1
    p = kd.build_panel(d2, kd.select_roles(d2, ct), ct)
    assert not ((p.contract_id == "1X1A") & (p.date == pd.Timestamp("2026-01-05"))).any()


def test_asset_class_uses_multiplier():
    from futures_alpha_graph.track1 import kr_dataset as kd
    assert kd.classify("엔켐", 10.0) == "SINGLE_STOCK"              # name starts like '엔' (JPY) but is a stock
    assert kd.classify("엔", 10000.0) == "FX"
    assert kd.classify("ETF TIGER 나스닥100", 100.0) == "ETF"
    assert kd.classify("바이오 TOP 10", 1000.0) == "EQUITY_INDEX"
    assert kd.classify("10년국채", 1e6) == "RATES" and kd.classify("금", 100.0) == "PRECIOUS_METALS"


# ------------------------------------------------------------------ KRX artifacts (skip when the local data is absent)
@pytest.mark.skipif(not (KR / "kr_summary.json").exists(), reason="local KRX build not present")
def test_kr_summary_audit_and_gates():
    s, a, g = read_json(KR / "kr_summary.json"), read_json(KR / "kr_audit.json"), read_json(KR / "kr_gates.json")
    assert s["first_date"] >= "2020-01-02" and s["series_ever_eligible"] >= s["main_ever_eligible"]
    checks = {c["check"]: c["value"] for c in a["checks"]}
    assert checks["K3 MAIN backward rolls"] == 0 and checks["K3 stale rows inside the panel"] == 0
    assert checks["K6 MAIN identical under prefix truncation"] == 1.0
    assert checks["K5 share of rows where amount equals volume x close x multiplier exactly"] < 0.5   # measured, not derived
    assert g["verdict"] in {"PAPER-LEVEL GO", "ADAPTED GO (KRX)", "DATA NO-GO"}
    assert g["llm_calls"] == 0 and g["nh_orders"] == 0 and g["payments"] == 0
    assert g["verdict"] != "PAPER-LEVEL GO" or all(v["pass"] for v in g["gate_a"].values())


def test_backend_track1_kr_and_phase2_endpoints():
    from fastapi.testclient import TestClient
    from futures_alpha_graph.backend.app import app
    c = TestClient(app)
    for path in ("/api/track1/kr", "/api/track1/phase2", "/api/track1/summary"):
        r = c.get(path)
        assert r.status_code == 200
    body = c.get("/api/track1/kr").json()
    assert not any(k in body for k in ("panel", "raw_rows"))
