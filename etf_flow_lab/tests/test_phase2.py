"""Phase 2 tests: KRX/data.go.kr clients (no network), panels, H2-v2 events, H3 DiD/strategies, price cross-check."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from etf_flow_lab.connectors import krx_openapi
from etf_flow_lab.connectors.krx_openapi import KRXError, KRXOpenAPI
from etf_flow_lab.data.collectors import krx as krx_collect
from etf_flow_lab.data.normalizers import krx_panels
from etf_flow_lab.research import h3_reversal, phase2_flow


class _Resp:
    def __init__(self, code=200, body=None):
        self.status_code, self._body = code, body or {}

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


def test_krx_client_requires_key(monkeypatch):
    monkeypatch.setattr(krx_openapi, "load_key", lambda: None)
    with pytest.raises(KRXError, match="KRX_AUTH_KEY missing"):
        KRXOpenAPI()


def test_krx_client_sends_key_in_header_only_and_hides_it(monkeypatch):
    seen = {}

    def fake_get(url, params=None, headers=None, timeout=None):
        seen.update(url=url, params=params, headers=headers)
        return _Resp(200, {"OutBlock_1": [{"BAS_DD": "20261127"}]})

    c = KRXOpenAPI(key="SECRET-KEY-123", min_interval=0)
    monkeypatch.setattr(c.s, "get", fake_get)
    assert c.get("etf_bydd_trd", "20261127") == [{"BAS_DD": "20261127"}]
    assert seen["url"].endswith("/svc/apis/etp/etf_bydd_trd.json")
    assert seen["headers"] == {"AUTH_KEY": "SECRET-KEY-123"} and "SECRET" not in json.dumps(seen["params"])
    monkeypatch.setattr(c.s, "get", lambda *a, **k: _Resp(403, {}))
    with pytest.raises(KRXError) as e:
        c.get("etf_bydd_trd", "20261127")
    assert "SECRET" not in str(e.value)
    monkeypatch.setattr(c.s, "get", lambda *a, **k: _Resp(401, {"respMsg": "Unauthorized Key"}))
    with pytest.raises(KRXError, match="rejected the key"):
        c.get("etf_bydd_trd", "20261127")
    monkeypatch.setattr(c.s, "get", lambda *a, **k: _Resp(401, {"respMsg": "Unauthorized API Call"}))
    with pytest.raises(KRXError, match="not \\(yet\\) approved"):
        c.get("etf_bydd_trd", "20261127")
    monkeypatch.setattr(c.s, "get", lambda *a, **k: _Resp(429, {}))
    with pytest.raises(KRXError, match="429"):
        c.get("etf_bydd_trd", "20261127")


def test_krx_row_filters():
    assert krx_collect.keep("etf_bydd_trd", {"ISU_CD": "0193K0"})
    assert not krx_collect.keep("etf_bydd_trd", {"ISU_CD": "069500"})
    assert krx_collect.keep("eqsfu_stk_bydd_trd", {"ISU_NM": "삼성전자 F 202612"})
    assert not krx_collect.keep("eqsfu_stk_bydd_trd", {"ISU_NM": "카카오 F 202612"})
    assert list(krx_collect.weekdays("20261127", "20261130")) == ["20261127", "20261130"]


def test_contract_parsing_from_krx_names():
    assert krx_panels._contract_from("삼성전자 F 202612", "")[0] == "A116C000"
    assert krx_panels._contract_from("SK하이닉스 F 202701", "")[0] == "A5071000"
    assert krx_panels._contract_from("unknown name", "116C000")[0] == "A116C000"


def test_etf_daily_creation_units(tmp_path, monkeypatch):
    d = tmp_path / "etf_bydd_trd"
    d.mkdir()
    for day, shares in (("20261126", 1_000_000), ("20261127", 1_050_000)):
        (d / f"{day}.json").write_text(json.dumps({"OutBlock_1": [
            {"BAS_DD": day, "ISU_CD": "0193K0", "TDD_CLSPRC": "10,000", "NAV": "10,010",
             "INVSTASST_NETASST_TOTAMT": str(shares * 10_010), "LIST_SHRS": str(shares), "ACC_TRDVAL": "1"}]}),
            encoding="utf-8")
    monkeypatch.setattr(krx_panels, "KRX", tmp_path)
    e = krx_panels.etf_daily()
    last = e[e["date"] == "20261127"].iloc[0]
    assert last["d_shares"] == 50_000 and last["net_creation_krw"] == 50_000 * 10_010
    assert last["cu_integer"] == bool(np.isclose(50_000 / last["cu"], round(50_000 / last["cu"])))


def test_h2v2_spread_event_math():
    days = ["20261203", "20261204", "20261207", "20261208", "20261209", "20261210", "20261211"]
    rows = []
    for i, d in enumerate(days):
        if d <= "20261210":
            rows.append({"date": d, "contract": "A116C000", "ym": "202612", "close": 100_000.0, "settle": 100_000.0,
                         "volume": 1.0, "open_interest": 100.0 - 10 * i})
        rows.append({"date": d, "contract": "A1171000", "ym": "202701", "close": 100_500.0 + 100 * i,
                     "settle": 100_500.0 + 100 * i, "volume": 1.0, "open_interest": 10.0 * i})
    ev = phase2_flow.h2v2_events(pd.DataFrame(rows))
    assert len(ev) == 1
    e = ev.iloc[0]
    # D = 20261210; D-4 = 20261204 (next 100,600) ; D-1 = 20261209 (next 100,900) -> +300 KRW on 100,000 = 30 bp
    assert e["D"] == "20261210" and e["d_spread_bp"] == pytest.approx(30.0)
    assert e["treat"] == 1 and e["post"] == 1


def test_h3_did_recovers_known_interaction():
    rng = np.random.default_rng(0)
    rows = []
    for t in range(200):
        for s, tr in (("A", 1), ("B", 0), ("C", 0)):
            post = int(t >= 100)
            x = rng.normal(0, 0.01)
            y = (0.1 - 0.5 * tr * post) * x + rng.normal(0, 0.001)
            rows.append({"date": f"d{t:03d}", "stock": s, "treat": tr, "post": post, "press": x, "rev_on": y})
    r = h3_reversal.did(pd.DataFrame(rows), "rev_on", "press")
    assert r["beta_did"] == pytest.approx(-0.5, abs=0.05) and r["ci95"][1] < 0


def test_h3_strategy_signs():
    df = pd.DataFrame([{"date": "d1", "stock": "005930", "treat": 1, "post": 1, "r_sig": 0.03, "press": 0.01,
                        "f1519": 100_000.0, "auction": 101_000.0, "next_open": 100_000.0, "next_am": 99_000.0}])
    mom = h3_reversal.strategy_trades(df, "S_MOM")
    assert mom["side"].iloc[0] == 1 and mom["gross"].iloc[0] == 10_000          # (101,000 - 100,000) x 10
    h3 = h3_reversal.strategy_trades(df, "S_H3", theta=0.02)
    assert h3["side"].iloc[0] == -1 and h3["gross"].iloc[0] == 10_000           # short 101,000 -> 100,000
    assert h3_reversal.strategy_trades(df, "S_H3", theta=0.05).empty
    rev = h3_reversal.strategy_trades(df, "S_REV", exit_col="next_am")
    assert rev["gross"].iloc[0] == 20_000
    assert (rev["net_C3"] < rev["gross"]).all()


def test_phase2_runner_never_invents_numbers_without_data(monkeypatch, tmp_path):
    monkeypatch.setattr(phase2_flow, "DATA", tmp_path)
    assert phase2_flow.run_h1v2()["status"].startswith("DATA PENDING")
    assert phase2_flow.run_h2v2()["status"].startswith("DATA PENDING")


def test_designs_are_frozen():
    from etf_flow_lab.settings import CONFIGS, sha256_file
    for n in ("h3_design", "h1v2_design", "h2v2_design", "research_design", "phase3_design"):
        h = (CONFIGS / f"{n}.sha256").read_text().split()[0]
        assert sha256_file(CONFIGS / f"{n}.json") == h, n


def test_phase2_api_reports_key_presence_but_never_the_key(monkeypatch):
    from fastapi.testclient import TestClient
    from etf_flow_lab.connectors import datagokr
    from etf_flow_lab.web import app as webapp
    monkeypatch.setattr(krx_openapi, "load_key", lambda: "SECRET-KRX-999")
    monkeypatch.setattr(datagokr, "load_key", lambda: None)
    r = TestClient(webapp.app).get("/api/phase2")
    assert r.status_code == 200
    assert "SECRET-KRX-999" not in r.text
    assert r.json()["keys"] == {"krx_auth_key_present": True, "datagokr_key_present": False}
