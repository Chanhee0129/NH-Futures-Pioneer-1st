"""Full generations with the scripted offline provider (no LLM server, no NH)."""
import json

import pytest

from ai_futures_league.league import memory as mem
from ai_futures_league.league.runner import GenerationRunner
from ai_futures_league.league_manager import replay_contracts
from ai_futures_league.llm.provider import BudgetBlocked, CallGate, CostLedger, ScriptedProvider
from ai_futures_league.market_data.snapshot import ReplaySource
from ai_futures_league.tests_support import scripted_policy


@pytest.fixture(scope="module")
def two_gens(tmp_path_factory):
    from ai_futures_league.settings import league_config
    cfg = league_config()
    base = tmp_path_factory.mktemp("league")
    market = ReplaySource(replay_contracts(cfg), cfg=cfg)
    prompts = []

    def spy(system, user, seed):
        prompts.append(user)
        return scripted_policy(system, user, seed)

    out = []
    for g, day in [(1, "2026-11-25"), (2, "2026-11-26")]:
        gate = CallGate(ScriptedProvider(spy), CostLedger(base / "ledger.jsonl"), cfg["budget"], f"replay-g{g:03d}")
        out.append(GenerationRunner(base=base, cfg=cfg, generation=g, day=day, mode="REPLAY", market=market, gate=gate).run())
    return cfg, base, out, prompts


def _jsonl(p):
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def test_six_independent_accounts_and_counts(two_gens):
    cfg, base, out, _ = two_gens
    s = out[0]
    assert set(s["agents"]) == {"M-A", "M-B", "M-C", "N-A", "N-B", "N-C"}
    for a, v in s["agents"].items():
        assert v["decisions"] == 6                                         # 6 rounds, one decision each
        assert v["final_equity"] == pytest.approx(100000 + v["net_pnl"])
    assert s["llm_calls"]["decision"] == 36 and s["llm_calls"]["memory"] == 6


def test_same_snapshot_for_both_leagues(two_gens):
    cfg, base, out, _ = two_gens
    ids = {}
    for a in ["M-A", "N-A"]:
        for d in _jsonl(base / "agents" / a / "logs" / "decisions.jsonl"):
            ids.setdefault((d["generation"], d["round"]), set()).add(d["market_snapshot_id"])
    assert all(len(v) == 1 for v in ids.values())


def test_leagues_isolated_in_prompts(two_gens):
    cfg, base, out, prompts = two_gens
    for p in prompts:
        if '"league":"M"' in p:
            assert "MSG-001-N-" not in p and "MSG-002-N-" not in p and "N-A" not in p.split('"market"')[0]
        if '"league":"N"' in p:
            assert "MSG-001-M-" not in p and "MSG-002-M-" not in p


def test_messages_visible_only_from_next_round(two_gens):
    cfg, base, out, _ = two_gens
    for d in _jsonl(base / "agents" / "M-A" / "logs" / "decisions.jsonl"):
        for mid in d["visible_message_ids"]:
            r = int(mid.split("-R")[1].split("-")[0])
            assert r < d["round"] and mid.startswith(f"MSG-{d['generation']:03d}-M-")


def test_memory_inheritance_end_to_end(two_gens):
    cfg, base, out, prompts = two_gens
    for a in ["M-A", "N-A"]:
        st = mem.MemoryStore(base, a, a[0], cfg)
        assert st.path(0).exists() and st.path(1).exists() and st.path(2).exists()
    assert out[1]["memory_inputs"] == {"M-A": 1, "M-B": 1, "M-C": 1, "N-A": 0, "N-B": 0, "N-C": 0}
    m_g2 = [p for p in prompts if '"agent_id":"M-A","league":"M","generation":2' in p]
    n_g2 = [p for p in prompts if '"agent_id":"N-A","league":"N","generation":2' in p]
    assert m_g2 and all("memory_gen_001" in p and "[MEM-001]" in p for p in m_g2)
    assert n_g2 and all("memory_gen_000" in p and "[MEM-001]" not in p for p in n_g2)
    meta = json.loads((base / "agents" / "N-A" / "memory" / "memory_gen_001.meta.json").read_text(encoding="utf-8"))
    assert meta["inherited_by_next_generation"] is False and meta["validation_status"].startswith("VALID")


def test_objective_logs_hash_chained(two_gens):
    from ai_futures_league.league.logs import verify_chain
    cfg, base, out, _ = two_gens
    for a in ["M-A", "N-C"]:
        for k in ("decisions", "trades", "conversations"):
            p = base / "agents" / a / "logs" / f"{k}.jsonl"
            if p.exists():
                assert verify_chain(p)["ok"]


def test_fallback_on_bad_output_and_budget(tmp_path, cfg):
    market = ReplaySource(replay_contracts(cfg), cfg=cfg)
    gate = CallGate(ScriptedProvider(lambda s, u, seed: "garbage"), CostLedger(tmp_path / "l.jsonl"), cfg["budget"], "r")
    s = GenerationRunner(base=tmp_path, cfg=cfg, generation=1, day="2026-11-25", mode="REPLAY", market=market,
                         gate=gate).run(update_memory=False)
    assert all(v["actions"] == {"NO_TRADE": 6} and v["fallbacks"] == 6 for v in s["agents"].values())
    budget = dict(cfg["budget"], max_decision_calls_per_day=1)
    g2 = CallGate(ScriptedProvider(lambda s, u, seed: "{}"), CostLedger(tmp_path / "l2.jsonl"), budget, "r2")
    g2.call(purpose="decision", agent="M-A", generation=1, round_id="R1", attempt=0, system="s", user="u1",
            max_tokens=10, seed=1, json_mode=True)
    with pytest.raises(BudgetBlocked):
        g2.call(purpose="decision", agent="M-A", generation=1, round_id="R2", attempt=0, system="s", user="u2",
                max_tokens=10, seed=2, json_mode=True)
    # identical request is served from the duplicate cache, not re-billed
    assert g2.call(purpose="decision", agent="M-A", generation=1, round_id="R1", attempt=0, system="s", user="u1",
                   max_tokens=10, seed=1, json_mode=True).text == "{}"


def test_paid_provider_blocked_by_policy(tmp_path, cfg):
    from ai_futures_league.llm.provider import OpenAIProvider
    p = OpenAIProvider({**cfg["model"], "provider": "openai", "name": "gpt-x"}, CostLedger(tmp_path / "l.jsonl"))
    with pytest.raises(BudgetBlocked):
        p.chat("s", "u", max_tokens=10, seed=1, json_mode=True)
