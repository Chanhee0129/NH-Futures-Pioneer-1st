import inspect

import pytest

from etf_flow_lab.connectors import nh_readonly
from etf_flow_lab.trading import order_guard


def test_guard_always_blocks(tmp_path, monkeypatch):
    monkeypatch.setattr(order_guard, "LOG", tmp_path / "blocked.jsonl")
    for env in ("REAL", "DEMO", None):
        d = order_guard.check({"symbol": "A116C000", "side": "BUY", "qty": 1, "env": env})
        assert d["decision"] == "BLOCKED"
    assert len((tmp_path / "blocked.jsonl").read_text(encoding="utf-8").splitlines()) == 3


def test_nh_client_has_no_order_endpoints():
    apis = set().union(*nh_readonly.MARKET_APIS.values(), *nh_readonly.ACCOUNT_READ_APIS.values())
    assert not any(k in a for a in apis for k in ("order-new", "modify", "cancel", "new-order"))
    assert "apidemo.futures.co.kr" in nh_readonly.DEMO_HOST


def test_web_order_endpoint_returns_403(tmp_path, monkeypatch):
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient
    monkeypatch.setattr(order_guard, "LOG", tmp_path / "blocked.jsonl")
    from etf_flow_lab.web.app import app
    c = TestClient(app)
    r = c.post("/api/orders", json={"symbol": "A116C000", "side": "BUY", "qty": 1, "env": "DEMO"})
    assert r.status_code == 403 and r.json()["decision"] == "BLOCKED"
    r = c.post("/api/orders", content=b"not json")
    assert r.status_code == 403


def test_guard_module_cannot_send_orders():
    src = inspect.getsource(order_guard)
    assert "NHReadOnly" not in src and "requests" not in src
