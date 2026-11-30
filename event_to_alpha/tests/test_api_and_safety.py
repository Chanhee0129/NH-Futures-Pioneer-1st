"""API responses (needs local data_local/ + outputs/; skipped otherwise) and NH order blocking."""
from __future__ import annotations

import pytest

from event_to_alpha import config as C
from event_to_alpha.nh import readiness as R

HAVE_DATA = (C.DATA / "design.parquet").exists() and (C.DATA / "official_events.parquet").exists()
META = {"data_sources", "analysis_cutoff", "model_version", "protocol_version", "validation_status", "missing", "generated_at"}


def test_order_functions_raise():
    for f in (R.place_order, R.modify_order, R.cancel_order):
        with pytest.raises(R.OrderBlocked):
            f("A056C000", 1)


def test_readonly_client_has_no_order_endpoints():
    g = R.assert_no_order_endpoints()
    assert g["ok"] and not any("order" == a or a.endswith("-order") for a in g["allowlisted_apis"])


def test_no_order_route_in_api():
    from event_to_alpha.api.app import app
    paths = {r.path for r in app.routes}
    assert not any(k in p for p in paths for k in ("order", "trade/", "execute"))


@pytest.mark.skipif(not HAVE_DATA, reason="local data not built")
class TestAPI:
    @pytest.fixture(scope="class")
    @classmethod
    def client(cls):
        from fastapi.testclient import TestClient
        from event_to_alpha.api.app import app
        return TestClient(app)

    def test_all_endpoints_have_meta(self, client):
        for path in ["/events", "/graph", "/signals", "/attribution", "/data-quality", "/system/status"]:
            r = client.get(path)
            assert r.status_code == 200, path
            assert META <= set(r.json()["meta"]), path

    def test_graph_for_date_and_edge(self, client):
        g = client.get("/graph?date=2024-04-04").json()["data"]
        assert g["day"]["date"] == "2024-04-04" and len(g["nodes"]) == 19
        e = client.get("/graph/edges/US_2Y->KTB3").json()["data"]["edge"]
        assert e["relation_type"] == "ECONOMIC_HYPOTHESIS"
        assert client.get("/graph?date=2024-04-06").status_code == 404   # Saturday

    def test_event_detail_has_evidence(self, client):
        evs = client.get("/events").json()["data"]
        if not evs:
            pytest.skip("no events")
        d = client.get("/events/" + evs[0]["event_id"]).json()["data"]
        ids = {e["evidence_id"] for e in d["evidence"]}
        for s in d["shocks"]:
            assert set(s["evidence_ids"]) <= ids

    def test_signals_never_fake(self, client):
        d = client.get("/signals").json()
        sig = d["data"]["signals"]
        assert sig == "NO_SIGNAL" or all(x["decision"] in ("LONG", "SHORT") for x in sig)
        if d["meta"]["validation_status"] != "TRADEABLE_CANDIDATE":
            assert d["data"]["tradeable"] is False

    def test_query_data_unavailable_and_ok(self, client):
        r = client.post("/research/query", json={"question": "2019년 FOMC 이후 국채선물", "use_llm": False}).json()
        assert r["data"]["result"]["status"] in ("DATA_UNAVAILABLE", "OK")
        r = client.post("/research/query", json={"spec": {"event_filter": "CPI", "shock_type": "INFLATION", "universe": ["KTB10"],
                                                           "date_range": {"start": "2018-01-01", "end": "2019-06-30"}, "entry_policy": "KRX_OPEN_AUCTION",
                                                           "holding_policy": "INTRADAY_OPEN_CLOSE", "direction_rule": "NO_TRADE_STUDY_ONLY",
                                                           "cost_model": "C3", "portfolio_policy": "EQUAL_RISK"}}).json()
        assert r["data"]["result"]["status"] == "DATA_UNAVAILABLE"
        r = client.post("/research/query", json={"question": "미국 인플레이션 충격 이후 달러선물과 국채선물로 바스켓을 구성해 줘.", "use_llm": False}).json()
        assert r["data"]["result"]["status"] == "OK" and r["meta"]["validation_status"] == "EXPLORATORY_USER_QUERY"

    def test_basket_integer_contracts(self, client):
        b = client.get("/baskets?date=2024-04-04&capital=1000000000").json()["data"]
        for a in b["assets"]:
            if "contracts" in a:
                assert float(a["contracts"]).is_integer()
            assert a["decision"] in ("LONG", "SHORT", "NO_TRADE", "EXCLUDED", "NO_SIGNAL")
