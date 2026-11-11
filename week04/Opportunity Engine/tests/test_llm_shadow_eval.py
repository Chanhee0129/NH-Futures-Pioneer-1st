"""그림자 LLM 평가의 복원·묶음·시점 고정 증거·무주문 보장을 외부 연결 없이 검사한다."""
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from opportunity import llm_shadow_eval as shadow
from opportunity.engine import OpportunityEngine
from opportunity.models import Instrument
from tests.helpers import START, config, history, shock

STOCK = "TEST_SAMSUNG"


def samsung_config():
    cfg = config(cost_buffer=1e9)  # 비용 게이트가 모든 괴리를 차단하도록 한다.
    return replace(cfg, naver=Instrument(STOCK, "가상 삼성전자 주식선물", 10.0, 0.001, 0.01, 30))


def _rename(row):
    return replace(row, naver=replace(row.naver, symbol=STOCK))


def _event(observed_at, status, reason, z, **extra):
    row = {"status": status, "reason": reason, "execution_mode": "none", "orders_sent": 0,
           "metrics": {"z_score": z}, "observed_at": observed_at.isoformat()}
    row.update(extra)
    return row


@pytest.fixture
def run_dir(tmp_path):
    """합성 시세로 엔진을 실제로 돌려 차단 사건 원장을 만든다. 실제 시장 자료가 아니다."""
    cfg = samsung_config()
    rows = [_rename(r) for r in history(35)]
    previous = rows[-1]
    # 봉 A: 종가 기준 Z는 진입 구간이지만 호가 중간값은 이전 가격이어서 실행 신호가 유효하지 않다.
    a = _rename(shock(rows, direction=1, amplitude=0.006))
    a = replace(a, naver=replace(a.naver, bid=previous.naver.bid, ask=previous.naver.ask))
    # 봉 B: 호가가 종가와 일치하므로 비용 게이트(cost_buffer)가 차단한다.
    b = _rename(shock(rows + [a], direction=1, amplitude=0.012))
    engine = OpportunityEngine(cfg)
    events, observations = [], []
    for row in rows + [a, b]:
        observations.append(row.to_dict())
        # 실시간 수집기(streaming._result)처럼 사건에 관측 시각을 붙인다.
        events.append({**engine.update(row), "observed_at": row.observed_at.isoformat()})
    later = b.observed_at + timedelta(seconds=2)
    refresh = replace(b, observed_at=later, naver=replace(b.naver, quote_time=later), index=replace(b.index, quote_time=later))
    observations.append(refresh.to_dict())
    events.append({**engine.refresh_quotes(refresh), "observed_at": later.isoformat()})
    directory = tmp_path / "synthetic_run"
    directory.mkdir()
    (directory / "settings_used.json").write_text(json.dumps(cfg.to_dict(), ensure_ascii=False), encoding="utf-8")
    with (directory / "events.jsonl").open("w", encoding="utf-8") as stream:
        for event in events:
            stream.write(json.dumps(event, ensure_ascii=False) + "\n")
    with (directory / "observations.jsonl").open("w", encoding="utf-8") as stream:
        for row in observations:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    reasons = [e["reason"] for e in events if e.get("status") == "blocked" and e.get("reason") in shadow.ENTRY_BAND_REASONS]
    assert reasons == ["executable_signal_not_valid", "cost_exceeds_opportunity"], [(e["status"], e["reason"]) for e in events[-4:]]
    return directory


def _fingerprint(directory):
    return {p.name: sha256(p.read_bytes()).hexdigest() for p in sorted(directory.rglob("*")) if p.is_file()}


def test_entry_band_events_are_grouped_by_rearm_sign_and_gap():
    t = START + timedelta(hours=1)
    events = [
        _event(t, "blocked", "executable_signal_not_valid", -2.5, first_failed_gate="trade_check",
               trade_check={"ready": False, "reason": "executable_signal_not_valid", "z_score": -1.4}),
        _event(t + timedelta(minutes=1), "blocked", "cost_exceeds_opportunity", -2.8,
               trade_check={"ready": False, "reason": "cost_exceeds_opportunity", "z_score": -2.3,
                            "round_trip_cost": 266000.0, "gross_profit_if_target_reached": 70000.0}),
        _event(t + timedelta(minutes=2), "observing", "below_entry_threshold", -1.5),
        _event(t + timedelta(minutes=3), "observing", "below_entry_threshold", -0.5),
        _event(t + timedelta(minutes=4), "blocked", "executable_signal_not_valid", -2.2),
        _event(t + timedelta(minutes=5), "blocked", "cost_exceeds_opportunity", 2.3),
        _event(t + timedelta(minutes=20), "blocked", "cost_exceeds_opportunity", 2.1),
        _event(t + timedelta(minutes=21), "blocked", "stale_quote", 2.6),  # 진입 구간이지만 호가 게이트 사건은 제외
        {"status": "quote_refreshed", "reason": "latest_quotes_updated", "observed_at": (t + timedelta(minutes=22)).isoformat()},
    ]
    band = shadow.entry_band_events(events)
    assert [e["metrics"]["z_score"] for e in band] == [-2.5, -2.8, -2.2, 2.3, 2.1]
    cases = shadow.group_cases(events, rearm_z=1.0, max_gap_seconds=300)
    assert [(c["case_id"], c["direction"], c["event_count"], c["closed_by"]) for c in cases] == [
        ("C1", "LONG_SPREAD", 2, "rearm_z_reached"), ("C2", "LONG_SPREAD", 1, "sign_flip"),
        ("C3", "SHORT_SPREAD", 1, "bar_gap"), ("C4", "SHORT_SPREAD", 1, "ledger_end")]
    assert cases[0]["peak_z_score"] == -2.8 and cases[0]["events"][1]["round_trip_cost"] == 266000.0
    assert cases[0]["reasons"] == ["cost_exceeds_opportunity", "executable_signal_not_valid"]


def test_replay_restores_blocked_candidates_and_rejects_tampered_ledger(run_dir):
    ledger = shadow.load_run(run_dir)
    band = shadow.entry_band_events(ledger.events)
    assert len(band) == 2 and ledger.warmup == []
    restored = shadow.replay_candidates(ledger, {e["observed_at"]: e for e in band})
    assert sorted(restored) == sorted(e["observed_at"] for e in band)
    for event in band:
        item = restored[event["observed_at"]]
        candidate = item["candidate"]
        assert candidate["candidate_id"].startswith("shadow-") and candidate["execution_mode"] == "none"
        assert candidate["trade_estimate"]["ready"] is False
        assert candidate["trade_estimate"]["reason"] == event["reason"]
        assert candidate["trade_estimate"]["z_score"] == pytest.approx(event["trade_check"]["z_score"])
        assert candidate["signal"]["z_score"] == pytest.approx(event["metrics"]["z_score"])
        assert candidate["shadow_evaluation"]["live_candidate_created"] is False
        assert candidate["direction"] == "SHORT_SPREAD" and [l["side"] for l in candidate["legs"]] == ["SELL", "BUY"]
        assert item["history"][-1].observed_at.isoformat() == event["observed_at"]
        # 복원된 후보는 엔진의 원래 거래 검사에서 같은 이유로 다시 차단된다.
        row = item["history"][-1]
        check = OpportunityEngine(ledger.config)._trade_evaluation(candidate, row, row.observed_at)
        assert check["ready"] is False and check["reason"] == event["reason"]
    tampered = {e["observed_at"]: json.loads(json.dumps(e)) for e in band}
    next(iter(tampered.values()))["metrics"]["z_score"] += 0.1
    with pytest.raises(ValueError, match="replay_z_mismatch"):
        shadow.replay_candidates(ledger, tampered)
    with pytest.raises(ValueError, match="replay_targets_not_found"):
        shadow.replay_candidates(ledger, {"2026-11-09T10:00:00+09:00": band[0]})


def _evidence(event_id, version, published, seen, text):
    return {"asset_id": "SAMSUNG_ELECTRONICS", "evidence_id": "ev_" + sha256((event_id + str(version)).encode()).hexdigest()[:32],
            "event_id": event_id, "source": "SAMSUNG_NEWSROOM_KR", "document_type": "NEWS",
            "published_at": published.isoformat(), "first_seen_at": seen.isoformat(),
            "content_hash": sha256(text.encode()).hexdigest(), "content_version": version, "relevant_facts": [],
            "source_reference": "https://news.samsung.com/kr/test/" + event_id, "text": text, "verified": True,
            "verification_reference": "journal:test", "synthetic": False}


def test_restore_evidence_respects_decision_time_versions_and_freshness(tmp_path):
    at = START + timedelta(hours=4)
    journal = tmp_path / "run" / "llm_audit" / "source_collection" / "journal"
    journal.mkdir(parents=True)
    old = _evidence("https://example.test/a", 1, at - timedelta(days=1), at - timedelta(minutes=10), "삼성전자 기사 A v1")
    new = _evidence("https://example.test/a", 2, at - timedelta(days=1), at - timedelta(minutes=1), "삼성전자 기사 A v2")
    future = _evidence("https://example.test/b", 1, at - timedelta(days=1), at + timedelta(minutes=1), "삼성전자 기사 B")
    expired = _evidence("https://example.test/c", 1, at - timedelta(days=5), at - timedelta(minutes=10), "삼성전자 기사 C")
    rows = []
    for payload in (old, new, future, expired):
        rows.append({"kind": "w4_evidence", "created_at": payload["first_seen_at"], "payload": payload})
        rows.append({"kind": "w4_event", "created_at": payload["first_seen_at"], "payload": {
            "asset_id": "SAMSUNG_ELECTRONICS", "event_id": payload["event_id"], "expected_at": payload["published_at"],
            "observed_at": payload["first_seen_at"], "required": True, "status": "REVIEWED",
            "evidence_ids": [payload["evidence_id"]], "source_reference": payload["source_reference"],
            "version": payload["content_version"]}})
    for seconds, ids in ((-700, [old["evidence_id"]]), (-30, [new["evidence_id"]]), (90, [future["evidence_id"]])):
        rows.append({"kind": "w4_live_evidence_snapshot", "created_at": (at + timedelta(seconds=seconds)).isoformat(),
                     "payload": {"asof": (at + timedelta(seconds=seconds)).isoformat(), "coverage": "COMPLETE",
                                 "missing_sources": [], "sources": [{"evidence_ids": ids}]}})
    (journal / "test.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    reference = at - timedelta(hours=1)
    snapshot, meta = shadow.restore_evidence(tmp_path / "run", at, reference)
    assert [e.evidence_id for e in snapshot.evidence] == [new["evidence_id"]]
    assert snapshot.evidence[0].content_version == 2 and snapshot.events[0].evidence_ids == [new["evidence_id"]]
    assert snapshot.asof == at - timedelta(seconds=30) and snapshot.knowledge_cutoff == reference
    assert meta["matches_live_snapshot"] is True and meta["stale"] is False and meta["age_seconds"] == 30
    # 결정 시각이 12분 뒤면 마지막 스냅샷은 90초 뒤 것이며 문서 B도 보이지만 120초 신선도를 넘는다.
    later, later_meta = shadow.restore_evidence(tmp_path / "run", at + timedelta(minutes=12), reference)
    assert {e.event_id for e in later.evidence} == {"https://example.test/a", "https://example.test/b"}
    assert later_meta["stale"] is True
    assert shadow.restore_evidence(tmp_path / "run", at - timedelta(hours=1), reference)[0] is None
    assert shadow.restore_evidence(tmp_path / "other", at, reference)[0] is None


def test_mock_run_maps_policy_regimes_without_orders_or_ledger_writes(run_dir, tmp_path):
    from llm_bridge.fixtures import FixtureProvider
    before = _fingerprint(run_dir)
    directory, summary = shadow.run(tmp_path, run_dir=run_dir, output=tmp_path / "shadow_out",
                                    transport_factory=lambda log: FixtureProvider(conflict="STRONG"))
    assert _fingerprint(run_dir) == before, "원장 폴더는 읽기 전용이어야 한다."
    assert summary["success"] is True and summary["error"] is None
    assert summary["orders_sent"] == 0 and summary["broker_used"] is False and summary["executor_used"] is False
    assert summary["llm_calls"] == 0 and summary["synthetic_model"] is True and summary["decisions_forwarded_to_engine"] == 0
    assert summary["cases"] == 1 and summary["real_records"] == 2 and summary["synthetic_records"] == 4
    assert summary["synthetic_expectations_met"] is True
    records = [json.loads(line) for line in (directory / "shadow_cases.jsonl").read_text(encoding="utf-8").splitlines()]
    assert all(r["orders_sent"] == 0 and r["broker"] is None and r["executor"] is None and r["execution_mode"] == "none"
               for r in records)
    real = [r for r in records if not r["synthetic"]]
    assert [r["quant"]["reason"] for r in real] == ["executable_signal_not_valid", "cost_exceeds_opportunity"]
    assert [r["quant_guard"]["reasons"] for r in real] == [["NATIVE_EXECUTABLE_SIGNAL_NOT_VALID"], ["NATIVE_COST_EXCEEDS_OPPORTUNITY"]]
    # 회사 문서가 없으면 STRONG 응답이라도 새 반대 근거가 없으므로 정책은 FOLLOW_QUANT이며 ENTER로만 매핑된다.
    assert all(r["policy"]["action"] == "FOLLOW_QUANT" and r["native"]["decision"] == "ENTER" for r in real)
    assert all(r["quant"]["live_llm_calls"] == 0 and r["quant"]["live_candidate_created"] is False for r in real)
    assert real[0]["stage_a"]["cache_hit"] is False and real[1]["stage_a"]["cache_hit"] is True
    synthetic = {r["scenario_id"]: r for r in records if r["synthetic"]}
    assert set(synthetic) == set(shadow.SYNTHETIC_SCENARIOS)
    assert all(r["candidate_id"].startswith("shadow-synthetic-") and r["mode"] == "MOCK" for r in synthetic.values())
    assert synthetic["S1_structural_new"]["policy"]["action"] == "VETO"
    assert synthetic["S1_structural_new"]["native"]["decision"] == "REJECT"
    assert synthetic["S1_structural_new"]["contrary_evidence_strength"] == "STRONG"
    assert [d for d in synthetic["S1_structural_new"]["evidence"]["documents"] if d["synthetic"]][0]["novelty"] == "NEW"
    assert synthetic["S2_structural_already_known"]["policy"]["action"] == "FOLLOW_QUANT"
    assert synthetic["S2_structural_already_known"]["stage_b"]["conflict"] == "STRONG"
    assert synthetic["S3_required_event_missing"]["policy"]["action"] == "PENDING"
    assert synthetic["S3_required_event_missing"]["native"]["decision"] == "WAIT"
    assert synthetic["S3_required_event_missing"]["stage_a"]["called"] is False
    assert synthetic["S4_evidence_monitor_stale"]["review_status"] == "SYSTEM_UNAVAILABLE"
    assert synthetic["S4_evidence_monitor_stale"]["policy"] is None and synthetic["S4_evidence_monitor_stale"]["stage_b"]["called"] is False
    table = shadow.render_comparison(records, json.loads((directory / "cases.json").read_text(encoding="utf-8"))["cases"])
    assert "예 (S1_structural_new)" in table and table.count("주문 0건") == len(records)
    report = shadow.write_report_material(directory, tmp_path / "report")
    assert (report / "comparison_table.md").is_file() and (report / "shadow_cases.jsonl").is_file()
    assert not (report / "llm_audit").exists()


def test_shadow_module_has_no_order_path_and_rejects_fake_shadow_mode(run_dir, tmp_path):
    source = Path(shadow.__file__).read_text(encoding="utf-8")
    for name in ("PairExecutor", "DemoPairBroker", "TradeCoordinator", "RehearsalBroker", "submit_reviewed",
                 "accept_decision", "from .execution", "from .demo_broker", "from .pipeline_commands"):
        assert name not in source, name
    assert not hasattr(shadow.ShadowReviewer, "apply")
    from llm_bridge.fixtures import FixtureProvider
    from llm_bridge.logging import AuditLogger
    ledger = shadow.load_run(run_dir)
    band = shadow.entry_band_events(ledger.events)
    item = shadow.replay_candidates(ledger, {band[1]["observed_at"]: band[1]})[band[1]["observed_at"]]
    log = AuditLogger(tmp_path / "audit", clock=lambda: item["candidate"]["created_at"])
    try:
        reviewer = shadow.ShadowReviewer(FixtureProvider(), log, config=ledger.config)
        with pytest.raises(ValueError, match="SHADOW requires a configured model"):
            reviewer.review(item["candidate"], item["history"], None, mode="SHADOW")
        result = reviewer.review(item["candidate"], item["history"], None, mode="MOCK")
        assert result["status"] == "EVALUATED" and result["orders_sent"] == 0 and result["execution_allowed"] is False
        assert result["quant_guard"]["allowed"] is False
        assert result["native"]["mapping"] == "ENTER" and result["within_candidate_ttl"] is True
    finally:
        log.close()
    with pytest.raises(ValueError, match="stage_timeout"):
        shadow.run(tmp_path, run_dir=run_dir, output=tmp_path / "x", mock=True, stage_timeout=0)
    # 승인된 모델 설정 없이는 실제 모델을 쓰지 않고 실패로 기록한다. 가짜 승인으로 대체하지 않는다.
    _, failed = shadow.run(tmp_path, run_dir=run_dir, output=tmp_path / "y")
    assert failed["success"] is False and "environment file" in failed["error"] and failed["orders_sent"] == 0
