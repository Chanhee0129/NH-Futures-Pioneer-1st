"""Phase 3 tests: data.go.kr futures client/collector (no network), name parsing incl. truncated names, futures
normalizer, no-lookahead rules, AUM alignment check, H1-v2 extension trade rule, /api/phase3 key hygiene."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from etf_flow_lab.connectors import datagokr
from etf_flow_lab.connectors.datagokr import DataGoKr, DataGoKrError
from etf_flow_lab.data.collectors import krx as krx_collect
from etf_flow_lab.data.normalizers import krx_panels
from etf_flow_lab.research import phase3


class _Resp:
    def __init__(self, code=200, body=None):
        self.status_code, self._body = code, body or {}

    def json(self):
        return self._body


def _page(items, total):
    return {"response": {"header": {"resultCode": "00", "resultMsg": "NORMAL SERVICE."},
                         "body": {"items": {"item": items}, "totalCount": total}}}


def test_datagokr_futures_range_paginates_and_hides_key(monkeypatch):
    calls = []

    def fake_get(url, params=None, timeout=None):
        calls.append(params)
        page = params["pageNo"]
        return _Resp(200, _page([{"itmsNm": f"row{page}-{i}"} for i in range(1000 if page == 1 else 5)], 1005))

    c = DataGoKr(key="SECRET-DG-KEY", min_interval=0)
    monkeypatch.setattr(c.s, "get", fake_get)
    rows = c.stock_futures_range("삼성전자", "20260101", "20261128")
    assert len(rows) == 1005 and [p["pageNo"] for p in calls] == [1, 2]
    assert calls[0]["likeItmsNm"] == "삼성전자" and calls[0]["endBasDt"] == "20261128"
    monkeypatch.setattr(c.s, "get", lambda *a, **k: _Resp(500, {}))
    with pytest.raises(DataGoKrError) as e:
        c.stock_futures_range("삼성전자", "20260101", "20261128")
    assert "SECRET" not in str(e.value)
    monkeypatch.setattr(c.s, "get", lambda *a, **k: _Resp(200, {"response": {"header": {"resultCode": "30"}}}))
    with pytest.raises(DataGoKrError, match="resultCode"):
        c.stock_futures_range("삼성전자", "20260101", "20261128")


@pytest.mark.parametrize("name,base", [("삼성전자   F 202612 (  10)", "삼성전자"),
                                       ("SK하이닉스 SP 2611-2612 (  10)", "SK하이닉스"),
                                       ("POSCO 홀딩 F 202612 (  10)", "POSCO홀딩"),
                                       ("LG에너지솔 F 202701 (  10)", "LG에너지솔"),
                                       ("기아차     F 202103 (  10)", "기아차")])
def test_futures_base_name_and_aliases(name, base):
    assert krx_collect.futures_base_name(name) == base
    assert any(base in names for names in krx_collect.FUT_ALIASES.values())


def test_aliases_reject_other_issuers():
    # likeItmsNm='POSCO' / '기아' / '삼성전자' can return other names; only exact aliases are kept
    for other in ("포스코퓨처", "삼성전기", "기아자동", "삼성SDS"):
        assert not any(other in names for names in krx_collect.FUT_ALIASES.values())


def test_contract_from_datagokr_names():
    assert krx_panels._contract_dg("삼성전자   F 202612 (  10)") == ("A116C000", "202612")
    assert krx_panels._contract_dg("POSCO 홀딩 F 202612 (  10)")[0].startswith("A13")
    assert krx_panels._contract_dg("LG에너지솔 F 202701 (  10)")[0].startswith("AF5")
    assert krx_panels._contract_dg("삼성전자   SP 2611-2612 (  10)") == (None, None)


def test_futures_normalizer_drops_spreads(tmp_path, monkeypatch):
    d = tmp_path / "datagokr_futures"
    d.mkdir()
    items = [{"basDt": "20261126", "itmsNm": "삼성전자   F 202612 (  10)", "prdCtg": "파생 선물 삼성전자", "srtnCd": "x",
              "clpr": "172000", "stmPrc": "172000", "sptPrc": "171000", "trqu": "5", "opnint": "9"},
             {"basDt": "20261126", "itmsNm": "삼성전자   SP 2612-2701 (  10)", "prdCtg": "파생 선물 삼성전자",
              "srtnCd": "y", "clpr": "-5900", "stmPrc": "0", "sptPrc": "0", "trqu": "1", "opnint": "0"}]
    (d / "005930_2026.json").write_text(json.dumps({"items": items}, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(krx_panels, "KRX", tmp_path)
    f = krx_panels.futures_daily()
    assert len(f) == 1 and f.iloc[0]["contract"] == "A116C000" and f.iloc[0]["settle"] == 172000


def test_aum_alignment_detects_next_day_listing():
    # AUM_t = shares_{t+1} x NAV_t (creations of t listed on t+1)
    sh = [100, 120, 120, 90, 90]
    nav = [10.0, 11.0, 9.0, 9.5, 10.0]
    rows = [{"etf_code": "X", "date": f"2026060{i + 1}", "shares": sh[i], "nav": nav[i],
             "aum": (sh[i + 1] if i + 1 < len(sh) else sh[i]) * nav[i]} for i in range(len(sh))]
    a = phase3.aum_alignment(pd.DataFrame(rows))
    assert a["shares_t+1 x nav_t"]["within_0.5pct"] == 1.0
    assert a["shares_t x nav_t"]["within_0.5pct"] < 1.0


def test_extension_threshold_uses_past_days_only():
    n = 80
    f = pd.DataFrame({"date": [f"d{i:03d}" for i in range(n)], "r_T": np.linspace(-0.03, 0.03, n),
                      "entry": 100000.0, "exit": 100100.0, "p_E2_disclosed": np.r_[np.ones(n - 1), 100.0]})
    t1 = phase3._trades(f, "E2_disclosed")
    f2 = f.copy()
    f2.loc[n - 1, "p_E2_disclosed"] = 1e9                  # a huge last value must not change earlier decisions
    t2 = phase3._trades(f2, "E2_disclosed")
    assert list(t1["date"]) == list(t2["date"])
    assert set(np.sign(phase3._trades(f, "E0_momentum")["side"])) <= {-1.0, 1.0}


def test_reset_demand_sign_equals_return_sign():
    # L(L-1) > 0 for +2x and -2x, so aggregate demand always has the sign of r_T (documented key fact)
    for L in (2, -2):
        assert L * (L - 1) > 0


def test_phase3_api_reports_key_presence_but_never_the_key(monkeypatch):
    from fastapi.testclient import TestClient
    from etf_flow_lab.connectors import krx_openapi
    from etf_flow_lab.web import app as webapp
    monkeypatch.setattr(krx_openapi, "load_key", lambda: "SECRET-KRX-111")
    monkeypatch.setattr(datagokr, "load_key", lambda: "SECRET-DG-222")
    r = TestClient(webapp.app).get("/api/phase3")
    assert r.status_code == 200
    assert "SECRET-KRX-111" not in r.text and "SECRET-DG-222" not in r.text
    assert r.json()["keys"] == {"krx_auth_key_present": True, "datagokr_key_present": True}
    assert "items" not in r.text                           # no raw data.go.kr rows are served
