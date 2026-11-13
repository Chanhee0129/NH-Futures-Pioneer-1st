"""당일 검증 캐시와 완료 웹소켓 봉만으로 재시작하는 경로를 검사한다."""
from dataclasses import replace
from datetime import timedelta
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from opportunity.bootstrap import warmup_live
from opportunity.streaming import StreamOpportunity
from tests.helpers import config, history


class Recorder:
    def __init__(self, directory):
        self.directory = directory
        directory.mkdir(parents=True)
        self.events = []

    def emit(self, name, value):
        self.events.append((name, value))

    def write_json(self, name, value):
        (self.directory / name).write_text(json.dumps(value), encoding="utf-8")


def write_rows(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row.to_dict()) + "\n" for row in rows), encoding="utf-8")


@pytest.fixture
def saved(tmp_path):
    cfg = config()
    all_rows = history(70)
    now = all_rows[-1].observed_at + timedelta(seconds=10)
    completed = now - timedelta(minutes=4)
    rows = [replace(row, data_kind="recorded_market", source="NH_DOMESTIC_DEMO_REST",
                    observed_at=completed) for row in all_rows[:65]]
    directory = tmp_path / "results" / "approved_pipeline_demo_20261109_100000_cache"
    path = directory / "warmup_history.jsonl"
    write_rows(path, rows)
    report = {"mode": "domestic_demo_history_warmup", "history_loaded": True,
              "started_at": (completed - timedelta(seconds=5)).isoformat(),
              "completed_at": completed.isoformat(),
              "history": {"status": "ready", "sufficient_samples": True},
              "seed": {"status": "history_seeded", "bars": len(rows),
                       "first_bar_end": rows[0].stock.bar_end.isoformat(),
                       "last_bar_end": rows[-1].stock.bar_end.isoformat()}}
    report_path = directory / "warmup_report.json"
    report_path.write_text(json.dumps(report), encoding="utf-8")
    refs = [replace(row, data_kind="live_market", source="NH_DOMESTIC_DEMO_WS")
            for row in all_rows[67:]]
    reference_path = tmp_path / "results" / "approved_pipeline_demo_20261109_100900_ws" / "observations.jsonl"
    write_rows(reference_path, refs)
    return SimpleNamespace(base=tmp_path, cfg=cfg, now=now, rows=rows, refs=refs,
                           path=path, report=report, report_path=report_path,
                           reference_path=reference_path)


def run_saved(saved, *, suffix="new", prepare=None, token=None):
    def forbidden(*args, **kwargs):
        raise AssertionError("캐시 준비에서 외부 조회를 호출함")

    recorder = Recorder(saved.base / "results" / suffix)
    stream = StreamOpportunity(saved.cfg, lambda event: None)
    report = warmup_live(saved.cfg, SimpleNamespace(get_access_token=token or forbidden),
                         stream, recorder, saved.base, clock=lambda: saved.now,
                         prepare=prepare or forbidden)
    return report, stream, recorder


def test_verified_same_session_cache_appends_real_websocket_without_rest_or_token(saved):
    report, stream, recorder = run_saved(saved)
    assert report["history_loaded"] is True
    assert report["source"] == "same_session_verified_cache"
    assert report["network_calls"] == 0
    assert report["history"]["websocket_bars_added"] == 3
    assert report["history"]["sufficient_samples"] is True
    assert len(stream.engine.history) == 68
    last = stream.engine.history[-1]
    assert last.data_kind == "recorded_market" and last.source == "NH_DOMESTIC_DEMO_WS"
    assert last.observed_at == saved.refs[-1].observed_at
    assert last.stock.close == saved.refs[-1].stock.close
    assert last.stock.bid is None
    assert any(value.get("status") == "history_seeded" for _, value in recorder.events)


def test_live_bar_replaces_disagreeing_cached_bar_without_loading_new_rest(saved):
    replacement = replace(saved.refs[0], naver=replace(saved.refs[0].stock,
                                                     bar_end=saved.rows[-1].stock.bar_end,
                                                     close=saved.rows[-1].stock.close + 20),
                          index=replace(saved.refs[0].index, bar_end=saved.rows[-1].index.bar_end))
    write_rows(saved.reference_path, [replacement, *saved.refs[1:]])
    report, stream, _ = run_saved(saved)
    assert report["history_loaded"] is True
    assert report["history"]["websocket_bars_replaced"] == 1
    observed = next(row for row in stream.engine.history if row.stock.bar_end == replacement.stock.bar_end)
    assert observed.stock.close == replacement.stock.close
    assert observed.source == "NH_DOMESTIC_DEMO_WS"


def test_mixed_rest_ws_cache_can_be_reused_on_next_restart(saved):
    report, _, _ = run_saved(saved, suffix="first_restart")
    assert report["history_loaded"] is True
    again, stream, _ = run_saved(saved, suffix="second_restart")
    assert again["history_loaded"] is True
    assert Path(again["cache_source"]).parent.name == "first_restart"
    assert again["history"]["websocket_bars_added"] == 0
    assert len(stream.engine.history) == 68


@pytest.mark.parametrize("invalid", ["other_day", "other_contract", "synthetic", "unverified_status",
                                     "insufficient", "wrong_count", "wrong_range", "future_report",
                                     "future_bar", "other_source", "bad_hash", "too_few"])
def test_invalid_cache_falls_back_to_existing_history_prepare(saved, invalid):
    report, rows = saved.report, saved.rows[:]
    if invalid == "other_day":
        report["started_at"] = (saved.now - timedelta(days=1)).isoformat()
    elif invalid == "other_contract":
        rows[0] = replace(rows[0], naver=replace(rows[0].stock, symbol="OTHER"))
    elif invalid == "synthetic":
        rows[0] = replace(rows[0], data_kind="synthetic")
    elif invalid == "unverified_status":
        report["history"]["status"] = "failed"
    elif invalid == "insufficient":
        report["history"]["sufficient_samples"] = False
    elif invalid == "wrong_count":
        report["seed"]["bars"] += 1
    elif invalid == "wrong_range":
        report["seed"]["last_bar_end"] = report["seed"]["first_bar_end"]
    elif invalid == "future_report":
        report["completed_at"] = (saved.now + timedelta(seconds=1)).isoformat()
    elif invalid == "future_bar":
        rows[-1] = replace(rows[-1], observed_at=saved.now + timedelta(seconds=1))
    elif invalid == "other_source":
        rows[0] = replace(rows[0], source="OTHER")
    elif invalid == "bad_hash":
        report["warmup_history_sha256"] = "mismatch"
    elif invalid == "too_few":
        rows = rows[-20:]
        report["seed"].update(bars=len(rows), first_bar_end=rows[0].stock.bar_end.isoformat())
    saved.report_path.write_text(json.dumps(report), encoding="utf-8")
    write_rows(saved.path, rows)
    called = []

    def prepare(cfg, token, refs, **kwargs):
        called.append((cfg, token))
        return saved.rows, {"status": "ready", "sufficient_samples": True}

    result, _, _ = run_saved(saved, prepare=prepare, token=lambda: "test-only-token")
    assert result["history_loaded"] is True
    assert called == [(saved.cfg, "test-only-token")]
    assert result.get("source") != "same_session_verified_cache"
