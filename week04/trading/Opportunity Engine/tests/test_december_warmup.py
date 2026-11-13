"""12월물의 조회 전용 시세 수집과 통합 실행 참조 재사용을 검사한다."""
from dataclasses import replace
from datetime import timedelta
import importlib.util
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch

import pytest

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

from opportunity.bootstrap import find_reference
from tests.helpers import config, history


def december_fixture():
    original = config()
    cfg = replace(original,
                  naver=replace(original.stock, symbol="A116C000", contract_month="2026-12", expiry_date="2026-12-10"),
                  index=replace(original.index, symbol="A056C000", contract_month="2026-12", expiry_date="2026-12-10"))
    rows = [replace(row, data_kind="live_market", source="NH_DOMESTIC_DEMO_WS",
                    naver=replace(row.stock, symbol=cfg.stock.symbol),
                    index=replace(row.index, symbol=cfg.index.symbol)) for row in history()]
    return cfg, rows, rows[-1].observed_at + timedelta(seconds=10)


def save_rows(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row.to_dict()) + "\n" for row in rows), encoding="utf-8")


def load_entrypoint():
    spec = importlib.util.spec_from_file_location("december_live_entrypoint_test", BASE / "run.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_pipeline_market_observations_are_reusable_but_other_contracts_and_synthetic_are_not(tmp_path):
    cfg, rows, now = december_fixture()
    paper = tmp_path / "results/approved_pipeline_paper_20261109_093000/observations.jsonl"
    demo = tmp_path / "results/approved_pipeline_demo_20261109_094000/observations.jsonl"
    wrong = tmp_path / "results/domestic_demo_websocket_20261109_095000/observations.jsonl"
    synthetic = tmp_path / "results/approved_pipeline_demo_20261109_095500/observations.jsonl"
    save_rows(paper, rows[:2])
    save_rows(demo, rows[2:4])
    save_rows(wrong, [replace(row, naver=replace(row.stock, symbol="A116B000"),
                              index=replace(row.index, symbol="A056B000")) for row in rows])
    save_rows(synthetic, [replace(row, data_kind="synthetic") for row in rows])
    paths, found = find_reference(tmp_path, cfg, now)
    assert paths == [demo, paper]
    assert len(found) == 4
    with pytest.raises(ValueError, match="insufficient_reference_bars"):
        find_reference(tmp_path, cfg, now, explicit_path=paper)


def test_latest_twenty_are_selected_by_datetime_across_execution_prefixes(tmp_path):
    cfg, rows, now = december_fixture()
    recent = tmp_path / "results/approved_pipeline_paper_20261109_093000/observations.jsonl"
    save_rows(recent, rows[:3])
    for number in range(20):
        old = tmp_path / f"results/domestic_demo_websocket_20261106_{number:06d}/observations.jsonl"
        save_rows(old, rows[3:6])
    paths, _ = find_reference(tmp_path, cfg, now)
    assert paths[0] == recent
    assert len(paths) == 20


def test_live_app_token_uses_cache_provider_and_never_constructs_automatic_provider(tmp_path):
    entrypoint = load_entrypoint()
    cfg, _, _ = december_fixture()
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps(cfg.to_dict()), encoding="utf-8")
    selected = []

    class AppProvider:
        authentication_metadata = {"source": "app_cache", "token_obtained": True}

        def __init__(self, *, environ):
            self.environ = environ
            self.reads = 0
            selected.append(self)

        def get_access_token(self):
            self.reads += 1
            return "FAKE_LOCAL_TOKEN_NEVER_SENT"

    class WebSocket:
        def __init__(self, symbols, *, session_provider):
            assert symbols == ["A116C000", "A056C000"]
            assert session_provider is selected[0]

        def run(self, *args, **kwargs):
            assert kwargs["duration"] == 240
            return "offline-receiver"

    args = SimpleNamespace(config=str(cfg_path), env_file="unused.env", output=str(tmp_path / "live"),
                           duration=240, use_app_token=True, llm_shadow=False, warmup=False)
    with patch("opportunity.environment.load_live_environment", return_value={"NH_ENV": "DEMO"}), \
            patch("opportunity.app_token.AppTokenSessionProvider", AppProvider), \
            patch("opportunity.nh_websocket.DemoSessionProvider", side_effect=AssertionError("자동 발급 금지")), \
            patch("opportunity.nh_websocket.NHWebSocketClient", WebSocket), \
            patch.object(entrypoint.asyncio, "run", return_value={}) as run:
        directory, summary = entrypoint.execute_live(args)
    assert selected[0].reads == 1
    run.assert_called_once_with("offline-receiver")
    assert summary["orders_sent"] == 0
    text = (directory / "events.jsonl").read_text(encoding="utf-8")
    assert '"source":"app_cache"' in text
    assert "FAKE_LOCAL_TOKEN_NEVER_SENT" not in text


def test_live_parser_exposes_app_token_without_starting_the_receiver():
    entrypoint = load_entrypoint()
    seen = []

    def fake_live(args):
        seen.append(args)
        return Path("offline"), {"orders_sent": 0, "statuses": {}}

    with patch.object(entrypoint, "execute_live", side_effect=fake_live), patch("builtins.print"):
        assert entrypoint.main(["live", "--config", "unused.json", "--duration", "240", "--use-app-token"]) == 0
    assert seen[0].use_app_token is True
    assert seen[0].duration == 240
