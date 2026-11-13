"""Claude HTTP 경계만 대체한 전체 판단·주문 통합 검사. 외부 요청은 없다.

모든 시세·기업 문서·계약 검증 자료는 이 파일에서 만든 시험 자료다. SHADOW
경로 자체를 검사하기 위해 테스트 안에서만 live_market/verified 형식을 부여한다.
실제 시장 데이터·실제 모델 응답·NH 모의계좌 체결을 주장하는 검사가 아니다.
"""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta, timezone
from email.message import Message
from email.utils import format_datetime
import hashlib
import io
import json
from pathlib import Path
import sys
import time

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from llm_bridge.fixtures import FixtureProvider
from opportunity.decision_providers import ConfiguredDecisionProvider
from opportunity.decision_runtime import DecisionCoordinator
from opportunity.engine import OpportunityEngine
from opportunity.execution import PairExecutor
from opportunity.execution_rehearsal import RehearsalBroker
from opportunity.execution_runtime import TradeCoordinator
from opportunity.io import RunRecorder
from opportunity.models import parse_time
from tests.helpers import config, history, shock
from week04.trading.llm_decision import anthropic_provider
from week04.trading.llm_decision.live_evidence import LiveEvidenceCollector


class HttpResponse(io.BytesIO):
    def getcode(self):
        return 200

    def geturl(self):
        return anthropic_provider.API_URL


class SourceHttpResponse(HttpResponse):
    def __init__(self, body, content_type, url):
        super().__init__(body)
        self.headers = Message()
        self.headers["Content-Type"] = content_type
        self.url = url

    def geturl(self):
        return self.url


class ClaudeHttpOnlyFixture:
    """전송기·Pydantic·두 단계 검토를 우회하지 않고 HTTP 본문만 만든다."""

    def __init__(self, scenario):
        self.scenario = scenario
        self.calls = []
        self.sources = {}
        self.source_calls = []
        self.fixture = FixtureProvider(conflict="STRONG" if scenario == "veto" else "NONE")

    def open(self, request, timeout):
        if request.full_url in self.sources:
            assert request.get_method() == "GET"
            assert 0 < timeout <= 10
            self.source_calls.append(request.full_url)
            body, content_type = self.sources[request.full_url]
            return SourceHttpResponse(body, content_type, request.full_url)
        assert request.full_url == anthropic_provider.API_URL
        assert request.get_method() == "POST"
        assert 0 < timeout <= 30
        body = json.loads(request.data)
        assert body["model"] == anthropic_provider.DEFAULT_MODEL
        assert body["output_config"]["format"]["type"] == "json_schema"
        assert not body.get("tools")
        payload = json.loads(body["messages"][0]["content"])
        stage = "reversion_validator" if "envelope" in payload else "event_analyst"
        self.calls.append((stage, deepcopy(payload)))
        if self.scenario == "timeout":
            raise TimeoutError("test-only HTTP timeout")
        if self.scenario == "invalid_json":
            return HttpResponse(b"{broken HTTP JSON")
        raw = self.fixture.complete(stage, body["system"], payload, None)
        if self.scenario == "invalid_schema" and stage == "reversion_validator":
            del raw["direct_conflict"]
        response = {"id": "msg_test_only", "type": "message", "role": "assistant",
                    "model": anthropic_provider.DEFAULT_MODEL, "stop_reason": "end_turn",
                    "content": [{"type": "text", "text": json.dumps(raw)}],
                    "usage": {"input_tokens": 100, "output_tokens": 50}}
        return HttpResponse(json.dumps(response).encode("utf-8"))

    def add_company_sources(self, now):
        """공식 URL 형식만 빌린 시험 문서. 실제 수집·본문 검증 코드는 유지한다."""
        published = now-timedelta(minutes=1)
        rss_url = "https://news.samsung.com/kr/feed/rss"
        article_url = "https://news.samsung.com/kr/test-only-article"
        title = "삼성전자 시험용 제품 발표"
        body = ("이 문서는 오프라인 통합 검사에서만 사용하는 가상의 시험 자료입니다. "
                "삼성전자는 시험용 제품을 소개했다는 예시 문장을 포함합니다. "
                "실제 기업 발표나 매매 판단 근거가 아니며 실제 수익 전망도 제시하지 않습니다.")
        rss = (f"<rss version='2.0'><channel><item><title>{title}</title>"
               f"<description>{body}</description><link>{article_url}</link>"
               f"<pubDate>{format_datetime(published)}</pubDate></item></channel></rss>")
        article = (f"<html><head><title>{title}</title>"
                   f"<meta property='article:published_time' content='{published.isoformat()}'/>"
                   f"</head><body><article><h1>{title}</h1><p>{body}</p></article></body></html>")
        self.sources = {rss_url: (rss.encode("utf-8"), "application/rss+xml"),
                        article_url: (article.encode("utf-8"), "text/html")}


def _native_candidate():
    original = config()
    cfg = replace(original,
                  naver=replace(original.stock, name="삼성전자 시험 선물", underlying_name="삼성전자",
                                contract_month="2026-11", expiry_date="2026-11-12"),
                  index=replace(original.index, name="미니코스피200 시험 선물",
                                contract_month="2026-11", expiry_date="2026-11-12"))
    engine = OpportunityEngine(cfg)
    rows = [replace(row, data_kind="live_market", source="TEST_ONLY_CLAUDE_PIPELINE") for row in history()]
    for row in rows:
        engine.update(row)
    row = replace(shock(rows), data_kind="live_market", source="TEST_ONLY_CLAUDE_PIPELINE")
    event = engine.update(row)
    assert event["status"] == "candidate", event
    assert event["candidate"]["direction"] == "SHORT_SPREAD"
    return cfg, engine, row, event


def _settings(tmp_path, cfg, candidate, now, *, corporate_evidence=False):
    env = tmp_path/"model.env"
    env.write_text("WEEK04_LLM_PROVIDER=anthropic\nANTHROPIC_API_KEY=test-only-claude-key\n", encoding="utf-8")
    documents = []
    if corporate_evidence:
        text = "TEST ONLY: verified new recurring profit guidance rose materially during this holding horizon."
        documents.append({"asset_id": "SAMSUNG_ELECTRONICS", "evidence_id": "ev_test_new_guidance",
                          "event_id": "test-guidance", "source": "TEST_ONLY", "document_type": "NEWS",
                          "published_at": now.isoformat(), "first_seen_at": now.isoformat(),
                          "content_hash": hashlib.sha256(text.encode()).hexdigest(), "content_version": 1,
                          "relevant_facts": [text], "source_reference": "fixture://company-guidance",
                          "text": text, "verified": True, "verification_reference": "fixture://verified",
                          "synthetic": False})
    evidence = {"asset_id": "SAMSUNG_ELECTRONICS", "asof": now.isoformat(),
                "knowledge_cutoff": (now-timedelta(minutes=30)).isoformat(),
                "evidence": documents, "events": [], "coverage": "COMPLETE", "missing_sources": []}
    evidence_path = tmp_path/"evidence.json"
    evidence_path.write_text(json.dumps(evidence), encoding="utf-8")
    instruments = []
    for role, instrument, quote in (("STOCK", cfg.stock, candidate["snapshot"]["naver"]),
                                    ("INDEX", cfg.index, candidate["snapshot"]["index"])):
        instruments.append({"role": role, "contract_code": instrument.symbol, "product_name": instrument.name,
                            "contract_month": "202611", "expiry_date": "2026-11-12",
                            "multiplier": instrument.multiplier, "tick_size": instrument.tick_at(quote["ask"]),
                            "verified_at": now.isoformat(), "master_reference": "fixture://master",
                            "session_reference": "fixture://session", "synthetic": False,
                            "session_open": now.replace(hour=9, minute=0, second=0).isoformat(),
                            "entry_cutoff": now.replace(hour=15, minute=0, second=0).isoformat(),
                            "force_flat_at": now.replace(hour=15, minute=30, second=0).isoformat(),
                            "session_close": now.replace(hour=15, minute=45, second=0).isoformat()})
    risk = {"max_position_loss_krw": 1000000, "min_reward_risk": 0.1, "instruments": instruments,
            "cost_verified_at": now.isoformat(), "cost_reference": "fixture://fees"}
    risk_path = tmp_path/"risk.json"
    risk_path.write_text(json.dumps(risk), encoding="utf-8")
    return dict(env_file=env, evidence_path=evidence_path, risk_path=risk_path)


@pytest.fixture
def pipeline(tmp_path, monkeypatch):
    resources = []

    def build(scenario, *, automatic_context=False, source_case=None):
        http = ClaudeHttpOnlyFixture(scenario)
        # 실제 URL open을 비롯한 상위 처리 경로는 모두 생산 코드를 사용한다.
        monkeypatch.setattr(anthropic_provider.request, "build_opener", lambda *handlers: http)
        cfg, engine, row, event = _native_candidate()
        now = row.observed_at
        if automatic_context:
            env = tmp_path/"model.env"
            env.write_text("ANTHROPIC_API_KEY=test-only-claude-key\n", encoding="utf-8")
            settings = {"env_file": env}
            http.add_company_sources(now)
            if source_case:
                import xml.etree.ElementTree as ET
                from week04.tests.test_live_evidence import newsroom_article
                feed_url, article_url = list(http.sources)
                if source_case == "future":
                    http.add_company_sources(now + timedelta(minutes=2))
                elif source_case == "partial":
                    root = ET.fromstring(http.sources[feed_url][0])
                    bad = deepcopy(root.find('./channel/item'))
                    bad.find('pubDate').text = 'invalid-date'
                    root.find('channel').append(bad)
                    http.sources[feed_url] = ET.tostring(root), 'application/rss+xml'
                elif source_case == "collision":
                    root = ET.fromstring(http.sources[feed_url][0])
                    published = now-timedelta(minutes=1)
                    root.find('./channel/item/pubDate').text = format_datetime(
                        published.replace(tzinfo=timezone.utc))
                    title = root.findtext('./channel/item/title')
                    http.sources[feed_url] = ET.tostring(root), 'application/rss+xml'
                    http.sources[article_url] = newsroom_article(title=title, published=published), 'text/html'
                else:
                    raise AssertionError('Unknown offline source case')
        else:
            settings = _settings(tmp_path, cfg, event["candidate"], now, corporate_evidence=scenario == "veto")
        provider = ConfiguredDecisionProvider(cfg, audit_dir=tmp_path/"audit", clock=lambda: now, **settings)
        assert http.calls == []  # 파일 설정만 읽으며 모델은 후보가 있을 때만 호출한다.
        recorder = RunRecorder(tmp_path/"run", tmp_path, "test_only_claude_pipeline", cfg.to_dict())
        broker = RehearsalBroker()
        broker.set_snapshot(row)
        executor = PairExecutor(cfg, broker, tmp_path/"execution.jsonl", now=lambda: now,
                                lock_path=tmp_path/"execution.lock", entry_risk_check=provider.recheck_risk)
        execution = TradeCoordinator(cfg, engine, executor, recorder, clock=lambda: now,
                                     approval_required=True, simulation=True)
        execution.update_snapshot(row)
        execution.start()
        decisions = DecisionCoordinator(cfg, engine, execution, provider, recorder, clock=lambda: now)
        resources.append((decisions, execution, provider, recorder))
        return decisions, execution, provider, broker, engine, event, http, recorder

    yield build
    for decisions, execution, provider, recorder in resources:
        assert decisions.close(timeout=3)
        execution.request_stop("test_cleanup")
        assert execution.join(timeout=6)
        execution.drain()
        provider.close()
        recorder.finish()


def _wait(decisions, execution, predicate, timeout=4):
    deadline = time.monotonic()+timeout
    events = []
    while time.monotonic() < deadline:
        events.extend(decisions.poll())
        events.extend(execution.drain())
        if predicate():
            return events
        time.sleep(0.005)
    pytest.fail(f"pipeline timeout; decision={decisions.summary()}, execution={execution.summary()}")


def _assert_new_company_packet(http, event):
    packet = next(payload["evidence_packet"] for stage, payload in http.calls
                  if stage == "reversion_validator")
    reference = parse_time(event["candidate"]["model"]["reference_time"])
    assert parse_time(packet["knowledge_cutoff"]) == reference
    corporate = [doc for doc in packet["documents"] if doc["document_type"] != "MARKET"]
    assert len(corporate) == 1
    assert parse_time(corporate[0]["published_at"]) > reference
    assert corporate[0]["novelty"] == "NEW"
    assert corporate[0]["material_status"] == "REVIEWED" and corporate[0]["verified"] is True
    return corporate[0]


def test_claude_two_stage_approval_reaches_pair_orders_and_verified_flat(pipeline):
    decisions, execution, provider, broker, engine, event, http, recorder = pipeline("approve")
    assert not execution.capture(event)  # 검토 전 정량 후보만으로 주문할 수 없다.
    assert decisions.capture(event)
    _wait(decisions, execution, lambda: execution.summary().get("phase") == "OPEN")
    assert [stage for stage, _ in http.calls] == ["event_analyst", "reversion_validator"]
    assert provider.llm_calls == 2
    assert decisions.summary()["approvals_submitted"] == 1
    assert broker.orders_sent == 2
    assert len(broker.positions()) == 2
    assert execution.summary()["approval_consumed"] is True
    assert execution.summary()["synthetic_approval_used"] is False
    assert execution.summary()["execution_mode"] == "simulated_broker"
    execution.request_stop("test_completed")
    _wait(decisions, execution, lambda: execution.summary()["worker_finished"])
    result = execution.summary()
    assert result["phase"] == "CLOSED"
    assert result["flat_verified"] is True
    assert result["recovery_required"] is False
    assert result["orders_sent"] == broker.orders_sent == 4
    assert broker.positions() == []
    assert engine.position_active is False
    assert provider.usage_summary()["reported_calls"] == 2
    assert provider.usage_summary()["input_tokens"] == 200
    assert provider.usage_summary()["output_tokens"] == 100
    log = (recorder.directory/"llm_decisions.jsonl").read_text(encoding="utf-8")
    assert '"decision":"ENTER"' in log and '"synthetic":false' in log


def test_key_only_automatically_collects_evidence_and_builds_risk_before_round_trip(pipeline, tmp_path):
    decisions, execution, provider, broker, engine, event, http, recorder = pipeline(
        "approve", automatic_context=True)
    assert provider.evidence_path is None and provider.risk_path is None
    assert not (tmp_path/"evidence.json").exists() and not (tmp_path/"risk.json").exists()
    assert isinstance(provider.collector, LiveEvidenceCollector)
    context = provider.context_summary()
    assert context["risk_basis"] == "native_quant"
    assert context["evidence"]["last_collection"]["coverage"] == "COMPLETE"
    assert context["evidence"]["last_collection"]["sources"][0]["documents_verified"] == 1
    assert http.source_calls == list(http.sources)
    collected = json.loads((tmp_path/"audit"/"evidence.latest.json").read_text(encoding="utf-8"))
    assert len(collected["evidence"]) == 1
    assert collected["evidence"][0]["verified"] is True
    assert collected["evidence"][0]["asset_id"] == "SAMSUNG_ELECTRONICS"
    assert not execution.capture(event)
    assert decisions.capture(event)
    _wait(decisions, execution, lambda: execution.summary().get("phase") == "OPEN")
    assert [stage for stage, _ in http.calls] == ["event_analyst", "reversion_validator"]
    assert provider.llm_calls == 2
    _assert_new_company_packet(http, event)
    risk = provider.reviewer.risk_policy
    assert risk.policy_basis == "native_quant"
    assert risk.max_position_loss_krw is None and risk.min_reward_risk is None
    assert risk.provenance["candidate_id"] == event["candidate"]["candidate_id"]
    assert risk.provenance["account_fee_verified"] is False
    assert risk.provenance["external_metadata_verified_by_this_builder"] is False
    rechecks = provider.log.store.records("w4_risk_recheck")
    assert len(rechecks) >= 3  # 승인 직전과 두 신규 주문 직전의 재검사 기록.
    assert all(row["payload"]["guard"]["allowed"] is True for row in rechecks)
    assert all(row["payload"]["candidate_id"] == event["candidate"]["candidate_id"] for row in rechecks)
    assert decisions.summary()["approvals_submitted"] == 1
    assert broker.orders_sent == 2 and len(broker.positions()) == 2
    execution.request_stop("test_key_only_completed")
    _wait(decisions, execution, lambda: execution.summary()["worker_finished"])
    result = execution.summary()
    assert result["phase"] == "CLOSED" and result["flat_verified"] is True
    assert result["recovery_required"] is False
    assert result["orders_sent"] == broker.orders_sent == 4
    assert broker.positions() == [] and engine.position_active is False
    assert '"decision":"ENTER"' in (recorder.directory/"llm_decisions.jsonl").read_text(encoding="utf-8")


def test_key_only_verified_new_article_can_veto_quant_candidate_without_orders(pipeline):
    decisions, execution, provider, broker, engine, event, http, recorder = pipeline(
        "veto", automatic_context=True)
    assert provider.evidence_path is None and provider.risk_path is None
    assert provider.context_summary()["evidence"]["last_collection"]["coverage"] == "COMPLETE"
    assert decisions.capture(event)
    events = _wait(decisions, execution, lambda: not decisions.summary()["decision_pending"])
    assert len(http.calls) == provider.llm_calls == 2
    document = _assert_new_company_packet(http, event)
    assert any(row.get("status") == "rejected" for row in events), events
    assert decisions.summary()["approvals_submitted"] == 0
    assert execution.summary()["candidate_attempts"] == 0
    assert broker.orders_sent == 0 and broker.positions() == []
    assert engine.position_active is False and engine.pending_candidate is None
    log = (recorder.directory/"llm_decisions.jsonl").read_text(encoding="utf-8")
    assert '"decision":"REJECT"' in log
    decision = json.loads(log.strip())
    assert decision["evidence"][0]["source"] == document["url"]


@pytest.mark.parametrize("scenario,model_calls", [("veto", 2), ("invalid_json", 1),
                                                   ("invalid_schema", 2), ("timeout", 1)])
def test_claude_rejection_or_transport_failure_never_submits_orders(pipeline, scenario, model_calls):
    decisions, execution, provider, broker, engine, event, http, recorder = pipeline(scenario)
    assert decisions.capture(event)
    events = _wait(decisions, execution, lambda: not decisions.summary()["decision_pending"])
    assert len(http.calls) == provider.llm_calls == model_calls
    assert decisions.summary()["approvals_submitted"] == 0
    assert execution.summary()["candidate_attempts"] == 0
    assert broker.orders_sent == 0 and broker.positions() == []
    assert engine.position_active is False
    if scenario == "veto":
        assert any(row.get("status") == "rejected" for row in events), events
        assert engine.pending_candidate is None
        assert '"decision":"REJECT"' in (recorder.directory/"llm_decisions.jsonl").read_text(encoding="utf-8")
    else:
        assert any(row.get("reason") == "decision_provider_failed" for row in events), events
        assert decisions.summary()["responses_blocked"] == 1


def test_recovered_official_timestamp_enters_both_claude_stages_and_rechecks(pipeline):
    decisions, execution, provider, broker, engine, event, http, recorder = pipeline(
        "follow", automatic_context=True, source_case="collision")
    evidence = provider.context_summary()["evidence"]["last_collection"]
    assert evidence["coverage"] == "COMPLETE"
    assert evidence["sources"][0]["timestamp_recovered_items"] == 1
    assert decisions.capture(event)
    events = _wait(decisions, execution, lambda: broker.orders_sent == 2)
    assert provider.llm_calls == len(http.calls) == 2
    assert decisions.summary()["approvals_submitted"] == 1
    assert provider.log.store.records("w4_risk_recheck")
    packet = next(p["evidence_packet"] for stage, p in http.calls if stage == "reversion_validator")
    docs = [d for d in packet["documents"] if d["document_type"] != "MARKET"]
    assert len(docs) == 1
    assert parse_time(docs[0]["published_at"]) < parse_time(event["candidate"]["created_at"])
    # Only RehearsalBroker receives these orders; no NH or Claude HTTP leaves the fixture.
    execution.request_stop("fixture_close")
    assert execution.join(timeout=6)
    execution.drain()
    assert broker.positions() == []
    assert all(order['remaining'] == 0 for order in broker.orders())
    assert execution.summary()["flat_verified"] is True


@pytest.mark.parametrize("source_case", ["future", "partial"])
def test_quarantined_required_news_blocks_claude_and_all_entry_orders(pipeline, source_case):
    decisions, execution, provider, broker, engine, event, http, recorder = pipeline(
        "follow", automatic_context=True, source_case=source_case)
    evidence = provider.context_summary()["evidence"]["last_collection"]
    assert evidence["coverage"] == "INCOMPLETE"
    assert evidence["sources"][0]["status"] == "PARTIAL"
    assert decisions.capture(event)
    _wait(decisions, execution, lambda: not decisions.summary()["decision_pending"])
    assert provider.llm_calls == len(http.calls) == 0
    assert decisions.summary()["approvals_submitted"] == 0
    assert execution.summary()["candidate_attempts"] == broker.orders_sent == 0
    assert not engine.position_active
