import pytest
from fastapi.testclient import TestClient

from ai_futures_league.league.runner import GenerationRunner
from ai_futures_league.league_manager import replay_contracts
from ai_futures_league.llm.provider import CallGate, CostLedger, ScriptedProvider
from ai_futures_league.market_data.snapshot import ReplaySource
from ai_futures_league.tests_support import scripted_policy


@pytest.fixture(scope="module")
def app_client(tmp_path_factory):
    from ai_futures_league.settings import league_config
    from ai_futures_league.web import server
    cfg = league_config()
    base = tmp_path_factory.mktemp("web")
    market = ReplaySource(replay_contracts(cfg), cfg=cfg)
    for g, day in [(1, "2026-11-25"), (2, "2026-11-26")]:
        gate = CallGate(ScriptedProvider(scripted_policy), CostLedger(base / "database" / "llm_cost_ledger.jsonl"),
                        cfg["budget"], f"r{g}")
        GenerationRunner(base=base, cfg=cfg, generation=g, day=day, mode="REPLAY", market=market, gate=gate).run()
    rt = tmp_path_factory.mktemp("rt")
    server.RUNTIME = rt
    return TestClient(server.create_app(base)), rt


def test_pages_and_apis(app_client):
    c, _ = app_client
    assert c.get("/").status_code == 200
    runs = c.get("/api/runs").json()
    assert len(runs["runs"]) == 2
    rid = runs["runs"][-1]["run_id"]
    for path in ["/api/meta", f"/api/run/{rid}/state", f"/api/run/{rid}/events", f"/api/run/{rid}/market",
                 f"/api/run/{rid}/bars/MGC", f"/api/run/{rid}/equity", "/api/decisions", "/api/trades",
                 "/api/conversations", "/api/memory/M-A", "/api/memory/M-A/1", "/api/memory/N-A/2", "/api/experiments",
                 "/api/system"]:
        r = c.get(path)
        assert r.status_code == 200, path
    d = c.get("/api/memory/M-A/2").json()
    assert d["diff_base_generation"] == 1 and d["inherited_next"] is True
    n = c.get("/api/memory/N-A/2").json()
    assert n["meta"]["parent_generation"] == 0 and n["inherited_next"] is False
    assert c.get("/api/run/../../etc/state").status_code == 404
    decs = c.get(f"/api/decisions?run={rid}").json()["decisions"]
    assert len(decs) == 36 and {d["decision"]["action"] for d in decs} >= {"NO_TRADE"}


def test_controls_are_safe_direction_only(app_client):
    c, rt = app_client
    assert c.post("/api/control/stop").json()["stop_flag"] is True and (rt / "STOP").exists()
    assert c.post("/api/control/kill", json={"confirm": "yes"}).status_code == 400
    assert not (rt / "KILL").exists()
    assert c.post("/api/control/flatten", json={}).status_code == 400
    for bad in ["approve", "enable-orders", "demo", "resume"]:
        assert c.post(f"/api/control/{bad}").status_code == 404
