"""Research-loop tests with a FAKE model (labelled), synthetic bars only."""
import json
from dataclasses import replace

import pytest

from week05.european_open.agentic.research_loop import Registry, run_loop
from week05.european_open.core import Proposal, read_bars, read_sessions
from week05.european_open.sample_data import make_synthetic


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    b, s = make_synthetic(tmp_path_factory.mktemp("s"), days=60)
    return read_bars(b), read_sessions(s)


class FakeModel:
    """Deterministic stand-in. Never reported as an LLM result."""

    def __init__(self):
        self.contexts = []

    def __call__(self, ctx, r):
        self.contexts.append(json.loads(json.dumps(ctx, default=str)))
        props = [Proposal("opening_breakout", break_ticks=1 + r, volume_ratio_min=0.0, stop_atr_multiplier=2.0,
                          reward_risk=1.0, holding_minutes=10, hypothesis="fake"),
                 Proposal("failed_breakout_fade", break_ticks=1, reentry_ticks=1 + r, stop_atr_multiplier=1.0,
                          reward_risk=1.0, holding_minutes=5, hypothesis="fake")]
        return props, {"provider": "FAKE_TEST_MODEL", "model": "fake", "request_sha256": "x", "response_sha256": "y"}


def test_model_sees_train_only_and_feedback(data, tmp_path):
    bars, sessions = data
    fake = FakeModel()
    out = run_loop(bars, sessions, fake, model_label="FAKE", registry=Registry(tmp_path / "r.jsonl"),
                   data_sha="d1", rounds=2)
    assert out["llm_calls"] == 2 and out["orders_sent"] == 0
    first, second = fake.contexts
    assert "validation" not in json.dumps(first).lower().replace("do_not_use_test_or_validation", "")
    assert second["prior_rounds_train_only_feedback"]
    assert first["train_period"][1] < sorted(s.london_date.isoformat() for s in sessions)[-1]


def test_validation_changes_do_not_change_prompt(data, tmp_path):
    bars, sessions = data
    a, b = FakeModel(), FakeModel()
    run_loop(bars, sessions, a, model_label="FAKE", registry=Registry(tmp_path / "a.jsonl"), data_sha="d", rounds=1)
    cut = sorted(s.london_date for s in sessions)[40]
    shifted = [replace(x, close=x.close) if x.start.date() < cut else
               type(x)(x.symbol, x.start, x.open + 5, x.high + 5, x.low + 5, x.close + 5, x.volume,
                       x.market_available_at, x.timestamp_verified) for x in bars]
    run_loop(shifted, sessions, b, model_label="FAKE", registry=Registry(tmp_path / "b.jsonl"), data_sha="e", rounds=1)
    assert a.contexts[0] == b.contexts[0]


def test_no_model_call_below_30_train(data, tmp_path):
    bars, sessions = data
    fake = FakeModel()
    out = run_loop(bars, sessions[:40], fake, model_label="FAKE", registry=Registry(tmp_path / "r.jsonl"), data_sha="d")
    assert out["status"].startswith("BLOCKED_TRAIN_LT_30") and fake.contexts == []


def test_holdout_denied_below_60_30_30_and_registry_records(data, tmp_path):
    bars, sessions = data
    reg = Registry(tmp_path / "r.jsonl")
    out = run_loop(bars, sessions, FakeModel(), model_label="FAKE", registry=reg, data_sha="d", consume_test=True)
    assert out["oos_consumed"] is False
    assert out["holdout_decision"]["reason"] in ("DENIED_SAMPLE_BELOW_60_30_30", "DENIED_VALIDATION_VETO")
    nodes = {e["node"] for e in reg.entries()}
    assert {"HYPOTHESIS", "CANDIDATE_SCHEMA", "SIGNAL_VALIDATION", "TRAIN_BACKTEST", "CRITIQUE", "HOLDOUT_ONCE"} <= nodes
    assert not any("test_once" in c for c in out.get("cohorts", {}).values())


def test_registry_blocks_second_consumption_across_folders(tmp_path):
    reg = Registry(tmp_path / "shared.jsonl")
    reg.record("run1", "HOLDOUT_ONCE", {"consumed": True, "data_sha256": "abc"})
    assert reg.holdout_consumed("abc") and not reg.holdout_consumed("other")


def test_matched_budget_between_cohorts(data, tmp_path):
    bars, sessions = data
    out = run_loop(bars, sessions, FakeModel(), model_label="FAKE", registry=Registry(tmp_path / "r.jsonl"), data_sha="d")
    if "cohorts" in out:
        sizes = {k: len(v["candidate_ids"]) for k, v in out["cohorts"].items()}
        assert len(set(sizes.values())) == 1 and out["matched_candidate_budget"] == list(sizes.values())[0]
