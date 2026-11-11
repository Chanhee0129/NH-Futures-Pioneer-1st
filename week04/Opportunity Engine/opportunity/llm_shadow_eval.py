"""저장된 전략 실행 원장만 읽어 진입 구간 사건을 복원하고 두 단계 Claude 검토를 그림자 실행한다.

읽기 전용이다. 주문·체결·계좌·브로커·실행기 모듈을 가져오지 않으며, 실행 중인 원장의
잠금·상태·SQLite 파일을 열지 않는다(JSONL 원장만 읽는다). 그림자 판단은 어떤 주문
경로에도 전달되지 않고 별도 결과 폴더에만 기록한다.

라이브 경로(`decision_providers.ConfiguredDecisionProvider` → `llm_bridge.reversion_validator`)와
같은 구성요소를 쓴다: 시장 카드, 시점 고정 증거 패킷, Stage A 사건 분석, Stage B 후보 검토,
코드 결정 정책, 네이티브 어댑터. 의도된 차이는 하나이며 기록으로 남긴다. 실제 사건은 모두
네이티브 게이트(실행 호가 Z·비용)에서 이미 차단되어 라이브에서는 모델 호출이 0회였다.
그림자 검토는 그 게이트와 현금 스프레드 가드의 결과를 기록만 하고 Stage A·B와 결정
정책을 끝까지 실행해, 모델이 무엇을 말했을지와 근거 인용이 정확한지를 관찰한다.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta, time as dtime
from hashlib import sha256
import json
import math
from pathlib import Path
import sys
import time
from uuid import uuid4

from .engine import OpportunityEngine, identity
from .io import read_json, read_jsonl
from .models import EngineConfig, KST, PairSnapshot, parse_time
from .sizing import choose_quantities
from .statistics import describe, spread_value

ENTRY_BAND_REASONS = ("executable_signal_not_valid", "cost_exceeds_opportunity")
EVIDENCE_FRESHNESS_SECONDS = 120
EVIDENCE_LOOKBACK_HOURS = 72
DEFAULT_STAGE_TIMEOUT = 35.0  # ConfiguredProvider의 기본 한도와 같다.
MAX_STAGE_TIMEOUT = 120.0
NATIVE_ACTIONS = {"FOLLOW_QUANT": "ENTER", "VETO": "REJECT", "PENDING": "WAIT"}
# 이 모듈과 그 결과는 아래 모듈을 어떤 경로로도 가져오지 않는다. 테스트가 검사한다.
FORBIDDEN_MODULES = ("opportunity.execution", "opportunity.execution_runtime", "opportunity.demo_broker",
                     "opportunity.execution_commands", "opportunity.execution_rehearsal",
                     "opportunity.smoke_demo", "opportunity.pipeline_commands", "opportunity.decision_runtime")
SYNTHETIC_SCENARIOS = ("S1_structural_new", "S2_structural_already_known",
                       "S3_required_event_missing", "S4_evidence_monitor_stale")


def _repo_root():
    root = Path(__file__).resolve().parents[3]
    engine = Path(__file__).resolve().parents[1]
    for path in (root, engine):
        if str(path) not in sys.path:
            sys.path.insert(0, str(path))
    return root


def _jsonl(path):
    rows = []
    for _, row, error in read_jsonl(path):
        if error is None:
            rows.append(row)
    return rows


def _isclose(a, b):
    return isinstance(a, (int, float)) and isinstance(b, (int, float)) and math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)


# ---------------------------------------------------------------------------
# 1. 원장 복원
# ---------------------------------------------------------------------------

@dataclass
class RunLedger:
    directory: Path
    config: EngineConfig
    events: list
    warmup: list
    seeded_at: datetime | None
    seeded_bars: int | None


def load_run(run_dir):
    """실행 폴더의 설정·사건·과거 초기 자료를 읽는다. 잠금·상태·SQLite는 열지 않는다."""
    directory = Path(run_dir)
    if not directory.is_dir():
        raise FileNotFoundError("run_directory_missing")
    for name in ("events.jsonl", "observations.jsonl"):
        if not (directory / name).is_file():
            raise FileNotFoundError("run_ledger_missing:" + name)
    config_path = directory / "runtime_config.json"
    if not config_path.is_file():
        config_path = directory / "settings_used.json"
    config = EngineConfig.from_dict(read_json(config_path))
    events = _jsonl(directory / "events.jsonl")
    warmup_path = directory / "warmup_history.jsonl"
    warmup = [PairSnapshot.from_dict(row) for row in _jsonl(warmup_path)] if warmup_path.is_file() else []
    seeded = next((e for e in events if e.get("status") == "history_seeded"), None)
    seeded_at = parse_time(seeded["observed_at"]) if seeded else None
    seeded_bars = seeded.get("bars") if seeded else None
    return RunLedger(directory, config, events, warmup, seeded_at, seeded_bars)


def _bar_z(event):
    metrics = event.get("metrics")
    if not isinstance(metrics, dict) or not isinstance(event.get("observed_at"), str):
        return None
    z = metrics.get("z_score")
    return z if isinstance(z, (int, float)) and not isinstance(z, bool) and math.isfinite(z) else None


def entry_band_events(events, reasons=ENTRY_BAND_REASONS):
    """진입 구간에 들어왔지만 네이티브 게이트에서 차단된 봉 사건만 시간순으로 돌려준다."""
    picked = [e for e in events if e.get("status") == "blocked" and e.get("reason") in reasons
              and _bar_z(e) is not None]
    return sorted(picked, key=lambda e: parse_time(e["observed_at"]))


def _event_summary(event):
    check = event.get("trade_check") if isinstance(event.get("trade_check"), dict) else {}
    return {"observed_at": event["observed_at"], "status": event.get("status"), "reason": event.get("reason"),
            "first_failed_gate": event.get("first_failed_gate"),
            "z_score": event["metrics"]["z_score"], "spread": event["metrics"].get("spread"),
            "executable_z_score": check.get("z_score"),
            "round_trip_cost": check.get("round_trip_cost"),
            "gross_profit_if_target_reached": check.get("gross_profit_if_target_reached"),
            "net_profit_if_target_reached": check.get("net_profit_if_target_reached"),
            "gross_notional": check.get("gross_notional")}


def group_cases(events, *, rearm_z, max_gap_seconds=300, reasons=ENTRY_BAND_REASONS):
    """겹치는 진입 구간 사건을 독립 사례로 묶는다.

    엔진의 재준비 규칙을 따른다: 같은 부호의 연속 사건은 한 사례이며, 중간 봉에서
    |Z| ≤ rearm_z 로 내려오거나 부호가 바뀌거나 봉 사건 사이 간격이 max_gap_seconds를
    넘으면 사례를 닫는다. 후보가 생성되지 않았으므로 엔진은 매 봉 다시 평가했지만,
    같은 괴리 구간의 반복 평가를 별개 기회로 세지 않기 위한 묶음이다.
    """
    bars = sorted((e for e in events if _bar_z(e) is not None), key=lambda e: parse_time(e["observed_at"]))
    cases, current = [], None
    for event in bars:
        z, at = event["metrics"]["z_score"], parse_time(event["observed_at"])
        is_entry = event.get("status") == "blocked" and event.get("reason") in reasons
        if current is not None:
            same_sign = (z > 0) == (current["sign"] > 0)
            gap = (at - parse_time(current["last_at"])).total_seconds()
            if abs(z) <= rearm_z or not same_sign or gap > max_gap_seconds:
                current["closed_by"] = ("rearm_z_reached" if abs(z) <= rearm_z else
                                        "sign_flip" if not same_sign else "bar_gap")
                current["closed_at"] = event["observed_at"]
                cases.append(current)
                current = None
        if not is_entry:
            continue
        if current is None:
            current = {"case_id": f"C{len(cases) + 1}", "sign": 1 if z > 0 else -1,
                       "direction": "SHORT_SPREAD" if z > 0 else "LONG_SPREAD",
                       "first_at": event["observed_at"], "last_at": event["observed_at"],
                       "events": [], "closed_by": None, "closed_at": None}
        current["events"].append(_event_summary(event))
        current["last_at"] = event["observed_at"]
    if current is not None:
        current["closed_by"] = "ledger_end"
        cases.append(current)
    for case in cases:
        peak = max(case["events"], key=lambda s: abs(s["z_score"]))
        case["peak_observed_at"] = peak["observed_at"]
        case["peak_z_score"] = peak["z_score"]
        case["event_count"] = len(case["events"])
        case["reasons"] = sorted({s["reason"] for s in case["events"]})
    return cases


# ---------------------------------------------------------------------------
# 2. 후보 복원 (엔진 재생)
# ---------------------------------------------------------------------------

def _stats(config, history, beta, model):
    rows = history[-config.baseline_window:]
    values = [spread_value(s.naver.close, s.index.close, beta, model["reference_naver"], model["reference_index"])
              for s in rows]
    mu, sigma = describe(values)
    return {"mean": mu, "std": sigma, "samples": len(values),
            "first_bar_end": rows[0].naver.bar_end.isoformat(), "last_bar_end": rows[-1].naver.bar_end.isoformat()}


def reconstruct_candidate(config, model, history_before, row, result):
    """엔진 `_evaluate`가 차단 직전에 만들었던 후보를 같은 공식으로 복원한다.

    복원 결과의 거래 검사는 원장의 `trade_check`와 수치가 일치해야 하며 다르면 예외다.
    후보 번호에는 `shadow-` 접두사를 붙여 라이브 후보와 혼동되지 않게 한다.
    """
    cfg, now, metrics = config, row.observed_at, result["metrics"]
    if model is None or not model.get("ready"):
        raise ValueError("replay_model_not_ready")
    baseline = _stats(cfg, history_before, model["beta"], model)
    spread = spread_value(row.naver.close, row.index.close, model["beta"], model["reference_naver"], model["reference_index"])
    z = (spread - baseline["mean"]) / baseline["std"]
    if not _isclose(z, metrics["z_score"]):
        raise ValueError("replay_z_mismatch")
    sizing = choose_quantities(cfg, model["beta"], model["reference_naver"], model["reference_index"],
                               row.naver.ask, row.index.ask)
    if not sizing["ready"]:
        raise ValueError("replay_sizing_not_ready:" + sizing["reason"])
    actual = _stats(cfg, history_before, sizing["effective_beta"], model)
    direction = "SHORT_SPREAD" if z > 0 else "LONG_SPREAD"
    sign = 1 if z > 0 else -1
    coefficient = sizing["naver_quantity"] * cfg.naver.multiplier * model["reference_naver"]
    offset = 1 - sizing["effective_beta"]
    frozen = {**actual, "beta": sizing["effective_beta"],
              "reference_naver": model["reference_naver"], "reference_index": model["reference_index"],
              "cash_scale": coefficient, "cash_offset": offset,
              "target_cash_spread": coefficient * (actual["mean"] + sign * cfg.exit_z * actual["std"] + offset),
              "stop_cash_spread": coefficient * (actual["mean"] + sign * cfg.stop_z * actual["std"] + offset)}
    signal = {"beta": model["beta"], "r_squared": model["r_squared"], "beta_source": model.get("beta_source"),
              "beta_return_frequency": model.get("return_frequency"), "spread": spread, "z_score": z,
              "baseline": baseline, "model_id": model["model_id"], "return_unit": "decimal"}
    candidate = {"schema_version": "1.0", "created_at": now.isoformat(),
                 "pair_context": {"strategy": "single_stock_vs_market",
                                  "stock_name": cfg.stock.underlying_name or cfg.stock.name,
                                  "stock_symbol": cfg.stock.symbol,
                                  "index_name": cfg.index.name, "index_symbol": cfg.index.symbol,
                                  "legacy_stock_field": "naver", "legacy_field_is_not_company_identity": True},
                 "expires_at": min(now + timedelta(seconds=cfg.candidate_ttl_seconds),
                                   datetime.combine(now.date(), dtime.fromisoformat(cfg.entry_cutoff), now.tzinfo)).isoformat(),
                 "data_kind": row.data_kind, "source": row.source, "execution_mode": "none",
                 "direction": direction, "model": deepcopy(model), "signal": signal,
                 "sizing": sizing, "frozen_spread": frozen,
                 "legs": [{"symbol": cfg.naver.symbol, "name": cfg.naver.name,
                           "side": "SELL" if sign > 0 else "BUY", "quantity": sizing["naver_quantity"],
                           "multiplier": cfg.naver.multiplier, "contract_month": cfg.naver.contract_month,
                           "expiry_date": cfg.naver.expiry_date},
                          {"symbol": cfg.index.symbol, "name": cfg.index.name,
                           "side": "BUY" if sign > 0 else "SELL", "quantity": sizing["index_quantity"],
                           "multiplier": cfg.index.multiplier, "contract_month": cfg.index.contract_month,
                           "expiry_date": cfg.index.expiry_date}],
                 "risk_plan": {"max_holding_seconds": cfg.max_holding_seconds,
                               "flatten_at": datetime.combine(now.date(), dtime.fromisoformat(cfg.flatten_time), now.tzinfo).isoformat(),
                               "requires_account_margin_and_loss_checks": True,
                               "requires_two_leg_fill_management": True},
                 "snapshot": row.to_dict(),
                 "limitations": ["가상·관찰 신호이며 주문 지시가 아님", "평균회귀와 수익성 미검증",
                                 "비용 추정이며 체결·증거금 확인은 별도 필요",
                                 "그림자 평가용 복원 후보이며 라이브 실행에서는 생성되지 않았음"]}
    evaluation = OpportunityEngine(cfg)._trade_evaluation(candidate, row, now)
    check = result.get("trade_check") if isinstance(result.get("trade_check"), dict) else {}
    if evaluation.get("reason") != result.get("reason"):
        raise ValueError("replay_gate_mismatch")
    for key in ("z_score", "round_trip_cost", "gross_profit_if_target_reached", "gross_notional", "cash_spread"):
        if key in check and not _isclose(check[key], evaluation.get(key)):
            raise ValueError("replay_trade_check_mismatch:" + key)
    candidate["trade_estimate"] = evaluation
    candidate["candidate_id"] = "shadow-" + identity({"model": model["model_id"], "time": now.isoformat(),
                                                      "direction": direction, "sizing": sizing,
                                                      "config": cfg.to_dict()})
    candidate["shadow_evaluation"] = {"restored_from_blocked_event": True, "native_gate_reason": result.get("reason"),
                                      "live_candidate_created": False, "execution_allowed": False}
    return candidate


def replay_candidates(ledger, targets):
    """원장 관측을 엔진에 순서대로 다시 넣어 대상 사건 시점의 후보·이력을 복원한다.

    대상은 `observed_at` ISO 문자열 → 원장 사건. 첫 관측 행이 새 분봉이면 `update`,
    같은 분봉이면 `refresh_quotes`로 라이브 수집기와 같은 순서를 따른다.
    """
    cfg = ledger.config
    engine = OpportunityEngine(cfg)
    if ledger.warmup:
        if ledger.seeded_at is None:
            raise ValueError("warmup_without_seed_event")
        seeded = engine.seed_history(ledger.warmup, ledger.seeded_at)
        if ledger.seeded_bars is not None and seeded["bars"] != ledger.seeded_bars:
            raise ValueError("warmup_bar_count_mismatch")
    wanted, found, last_bar = dict(targets), {}, None
    for _, row_dict, error in read_jsonl(ledger.directory / "observations.jsonl"):
        if not wanted:
            break
        if error is not None:
            continue
        row = PairSnapshot.from_dict(row_dict)
        if row.naver.bar_end != last_bar:
            history_before = list(engine.history)
            result = engine.update(row)
            last_bar = row.naver.bar_end
            key = row.observed_at.isoformat()
            if key in wanted:
                target = wanted.pop(key)
                if result.get("status") != target.get("status") or result.get("reason") != target.get("reason"):
                    raise ValueError("replay_event_mismatch:" + key)
                if not _isclose(result["metrics"]["z_score"], target["metrics"]["z_score"]):
                    raise ValueError("replay_z_mismatch:" + key)
                candidate = reconstruct_candidate(cfg, deepcopy(engine.model), history_before, row, target)
                found[key] = {"candidate": candidate, "history": [deepcopy(r) for r in engine.history],
                              "replayed_event": result}
        else:
            engine.refresh_quotes(row)
    if wanted:
        raise ValueError("replay_targets_not_found:" + ",".join(sorted(wanted)))
    return found


# ---------------------------------------------------------------------------
# 3. 시점 고정 증거 복원 (수집 원장 JSONL만 읽음)
# ---------------------------------------------------------------------------

def _journal_records(journal_dir):
    records = []
    for path in sorted(Path(journal_dir).glob("*.jsonl")):
        for _, row, error in read_jsonl(path):
            if error is None and isinstance(row.get("payload"), dict) and isinstance(row.get("kind"), str):
                records.append(row)
    return records


def restore_evidence(run_dir, at, knowledge_cutoff, *, lookback_hours=EVIDENCE_LOOKBACK_HOURS,
                     freshness_seconds=EVIDENCE_FRESHNESS_SECONDS):
    """결정 시각 `at`에 수집기가 공개했을 증거 스냅샷을 수집 원장에서 복원한다.

    규칙: 스냅샷 asof는 `at` 이전의 마지막 수집 완료 시각, 문서는 `max(published_at,
    first_seen_at) ≤ asof` 이고 사건별 최신 판, 사건 상태는 asof 이전의 최신 기록이다.
    knowledge_cutoff는 라이브 제공자와 같이 `min(모델 기준 시각, asof)`를 쓴다.
    결과의 `matches_live_snapshot`은 복원된 문서 집합이 당시 수집 보고의 ID와 같은지다.
    """
    _repo_root()
    from week04.llm_decision.decision_schema import Evidence, EvidenceSnapshot, MaterialEvent
    at = parse_time(at)
    journal = Path(run_dir) / "llm_audit" / "source_collection" / "journal"
    if not journal.is_dir():
        return None, {"source": "none", "reason": "source_collection_journal_missing"}
    records = _journal_records(journal)
    reports = [r["payload"] for r in records if r["kind"] == "w4_live_evidence_snapshot"
               and isinstance(r["payload"].get("asof"), str) and parse_time(r["payload"]["asof"]) <= at]
    if not reports:
        return None, {"source": "source_collection_journal", "reason": "no_snapshot_before_decision_time"}
    report = max(reports, key=lambda p: parse_time(p["asof"]))
    asof = parse_time(report["asof"])
    floor = asof - timedelta(hours=lookback_hours)
    latest_evidence, latest_events = {}, {}
    for record in records:
        payload = record["payload"]
        if record["kind"] == "w4_evidence":
            try:
                seen, published = parse_time(payload["first_seen_at"]), parse_time(payload["published_at"])
            except (KeyError, ValueError, TypeError):
                continue
            if max(seen, published) > asof or published < floor:
                continue
            previous = latest_evidence.get(payload["event_id"])
            if previous is None or (parse_time(previous["first_seen_at"]), previous["content_version"]) < (seen, payload["content_version"]):
                latest_evidence[payload["event_id"]] = payload
        elif record["kind"] == "w4_event":
            try:
                observed = parse_time(payload["observed_at"])
            except (KeyError, ValueError, TypeError):
                continue
            if observed > asof:
                continue
            previous = latest_events.get(payload["event_id"])
            if previous is None or parse_time(previous["observed_at"]) < observed:
                latest_events[payload["event_id"]] = payload
    evidence = [Evidence.model_validate(p) for p in latest_evidence.values()]
    ids = {e.evidence_id for e in evidence}
    events = [MaterialEvent.model_validate(p) for p in latest_events.values()
              if set(p.get("evidence_ids", [])) <= ids and parse_time(p["expected_at"]) >= floor]
    asset_ids = {e.asset_id for e in evidence} | {e.asset_id for e in events}
    asset_id = next(iter(asset_ids)) if len(asset_ids) == 1 else None
    cutoff = min(parse_time(knowledge_cutoff), asof)
    snapshot = EvidenceSnapshot(asset_id=asset_id, asof=asof, knowledge_cutoff=cutoff,
                                evidence=sorted(evidence, key=lambda e: e.evidence_id), events=events,
                                coverage=report.get("coverage", "INCOMPLETE"),
                                missing_sources=list(report.get("missing_sources", [])))
    reported = set()
    for source in report.get("sources", []) if isinstance(report.get("sources"), list) else []:
        reported.update(x for x in source.get("evidence_ids", []) if isinstance(x, str))
    meta = {"source": "source_collection_journal", "snapshot_asof": asof.isoformat(),
            "decision_time": at.isoformat(), "age_seconds": (at - asof).total_seconds(),
            "stale": (at - asof).total_seconds() > freshness_seconds,
            "knowledge_cutoff": cutoff.isoformat(), "knowledge_cutoff_basis": "min(quant_model_reference_time, collection_asof)",
            "document_count": len(evidence), "event_count": len(events),
            "matches_live_snapshot": ids == reported if reported else None,
            "live_snapshot_evidence_ids": sorted(reported)}
    return snapshot, meta


# ---------------------------------------------------------------------------
# 4. 합성 시나리오 (synthetic: true, MOCK 모드)
# ---------------------------------------------------------------------------

def _synthetic_text(direction):
    """합성 문서 본문. 합성 여부는 본문이 아니라 문서의 synthetic/source 필드와 기록에 표시한다.

    본문 안에 '합성'이라고 적으면 모델이 문서를 스스로 기각해 구조적 사건 체제를 시험할 수 없다
    (2026-11-11 1차 실행에서 확인). 본문은 실제 공시처럼 쓰되 결과 기록은 모두 synthetic=true다.
    """
    if direction == "LONG_SPREAD":
        title = "삼성전자, 메모리 가격 급락 반영해 4분기 영업이익 전망 하향 조정"
        body = ("삼성전자는 11일 주요 데이터센터 고객의 HBM 주문 이연과 범용 D램 가격 급락을 반영해 "
                "4분기 연결 영업이익 전망을 종전 추정 대비 약 30% 낮춘다고 공시했다. 회사는 내년 "
                "메모리 설비투자 계획도 축소를 검토 중이며, 수정된 전망은 이날 장중 즉시 효력을 갖는다고 밝혔다.")
    else:
        title = "삼성전자, 대형 AI 반도체 장기 공급계약 체결로 연간 영업이익 전망 상향"
        body = ("삼성전자는 11일 글로벌 데이터센터 사업자와 수년간의 HBM 장기 공급계약을 체결했으며 "
                "이를 반영해 연간 연결 영업이익 전망을 종전 추정 대비 약 20% 높인다고 공시했다. "
                "수정된 전망은 이날 장중 즉시 효력을 갖는다고 밝혔다.")
    return title, title + "\n" + body


def _synthetic_document(asset_id, direction, published_at, first_seen_at, *, label):
    from week04.llm_decision.decision_schema import Evidence, MaterialEvent
    title, text = _synthetic_text(direction)
    event_id = "synthetic://scenario/" + label
    content_hash = sha256(text.encode("utf-8")).hexdigest()
    evidence = Evidence(asset_id=asset_id, evidence_id="ev_synthetic_" + sha256(event_id.encode()).hexdigest()[:24],
                        event_id=event_id, source="SYNTHETIC_SCENARIO", document_type="DISCLOSURE",
                        published_at=published_at, first_seen_at=first_seen_at, content_hash=content_hash,
                        content_version=1, relevant_facts=[title], source_reference=event_id, text=text,
                        verified=True, verification_reference="synthetic://fixture/" + label, synthetic=True)
    event = MaterialEvent(asset_id=asset_id, event_id=event_id, expected_at=published_at, observed_at=first_seen_at,
                          required=True, status="REVIEWED", evidence_ids=[evidence.evidence_id],
                          source_reference=event_id, version=1)
    return evidence, event


def synthetic_scenarios(candidate, base_snapshot, *, asset_id="SAMSUNG_ELECTRONICS"):
    """실제 시장 맥락 위에 합성 증거만 바꿔 세 가지 체제를 만든다. 모두 synthetic=True."""
    _repo_root()
    from week04.llm_decision.decision_schema import EvidenceSnapshot, MaterialEvent
    created = parse_time(candidate["created_at"])
    direction = candidate["direction"]
    if base_snapshot is not None:
        asof, cutoff = base_snapshot.asof, base_snapshot.knowledge_cutoff
        evidence, events = list(base_snapshot.evidence), list(base_snapshot.events)
        asset_id = base_snapshot.asset_id or asset_id
    else:
        asof = created - timedelta(seconds=30)
        cutoff = parse_time(candidate["model"]["reference_time"])
        evidence, events = [], []
    cutoff = min(cutoff, asof)
    scenarios = []
    new_doc, new_event = _synthetic_document(asset_id, direction, created - timedelta(minutes=6),
                                             created - timedelta(minutes=5), label="S1_structural_new")
    if new_doc.published_at > cutoff and new_doc.first_seen_at <= asof:
        scenarios.append({"scenario_id": "S1_structural_new", "synthetic": True, "mode": "MOCK",
                          "regime": "structural_event", "expected_action": "VETO",
                          "description": "모델 기준 시각 이후 공개된 회사 고유의 반대 방향 합성 공시 1건을 실제 문서에 추가",
                          "snapshot": EvidenceSnapshot(asset_id=asset_id, asof=asof, knowledge_cutoff=cutoff,
                                                       evidence=evidence + [new_doc], events=events + [new_event],
                                                       coverage="COMPLETE", missing_sources=[])})
    old_doc, old_event = _synthetic_document(asset_id, direction, cutoff - timedelta(days=1),
                                             cutoff - timedelta(hours=23), label="S2_structural_already_known")
    scenarios.append({"scenario_id": "S2_structural_already_known", "synthetic": True, "mode": "MOCK",
                      "regime": "structural_event", "expected_action": "FOLLOW_QUANT",
                      "description": "같은 합성 공시가 모델 기준 시각 이전에 이미 공개된 경우. 정책상 새 정보가 아니므로 거부 불가",
                      "snapshot": EvidenceSnapshot(asset_id=asset_id, asof=asof, knowledge_cutoff=cutoff,
                                                   evidence=evidence + [old_doc], events=events + [old_event],
                                                   coverage="COMPLETE", missing_sources=[])})
    missing = MaterialEvent(asset_id=asset_id, event_id="synthetic://scenario/S3_required_event_missing",
                            expected_at=created - timedelta(minutes=5), observed_at=min(asof, created - timedelta(minutes=4)),
                            required=True, status="RELEASED_MISSING", evidence_ids=[],
                            source_reference="synthetic://scenario/S3_required_event_missing", version=1)
    scenarios.append({"scenario_id": "S3_required_event_missing", "synthetic": True, "mode": "MOCK",
                      "regime": "insufficient_evidence", "expected_action": "PENDING",
                      "description": "필수 공시가 공개됐다고 기록됐지만 원문을 확보·검증하지 못한 경우. 모델 호출 없이 보류",
                      "snapshot": EvidenceSnapshot(asset_id=asset_id, asof=asof, knowledge_cutoff=cutoff,
                                                   evidence=evidence, events=events + [missing],
                                                   coverage="COMPLETE", missing_sources=[])})
    stale_asof = created - timedelta(seconds=EVIDENCE_FRESHNESS_SECONDS + 60)
    stale_evidence = [e for e in evidence if max(e.published_at, e.first_seen_at) <= stale_asof]
    stale_ids = {e.evidence_id for e in stale_evidence}
    stale_events = [e for e in events if e.observed_at <= stale_asof and set(e.evidence_ids) <= stale_ids]
    scenarios.append({"scenario_id": "S4_evidence_monitor_stale", "synthetic": True, "mode": "MOCK",
                      "regime": "insufficient_evidence", "expected_action": None,
                      "expected_status": "SYSTEM_UNAVAILABLE",
                      "description": "수집기의 마지막 스냅샷이 후보 시각보다 120초 넘게 오래된 경우. 모델 호출 없이 검토 불가",
                      "snapshot": EvidenceSnapshot(asset_id=asset_id, asof=stale_asof,
                                                   knowledge_cutoff=min(cutoff, stale_asof),
                                                   evidence=stale_evidence, events=stale_events,
                                                   coverage="COMPLETE", missing_sources=[])})
    return scenarios


# ---------------------------------------------------------------------------
# 5. 그림자 검토기 (주문·브로커·실행기 없음)
# ---------------------------------------------------------------------------

class _RecordingTransport:
    """단계별 지연·토큰·추정 비용을 기록한다. 응답·입력 본문은 보관하지 않는다."""

    def __init__(self, transport):
        self.transport, self.model_version, self.records = transport, transport.model_version, []

    def _usage(self):
        summary = self.transport.usage_summary() if hasattr(self.transport, "usage_summary") else None
        if not isinstance(summary, dict):
            return None
        return {key: summary.get(key, 0) for key in ("reported_calls", "input_tokens", "output_tokens",
                                                       "estimated_cost_usd", "unpriced_calls")}

    def complete(self, stage, system, payload, output_model, *, timeout=None):
        before, started = self._usage(), time.perf_counter()
        status, error = "COMPLETED", None
        try:
            return self.transport.complete(stage, system, payload, output_model, timeout=timeout)
        except Exception as exc:
            status, error = "FAILED", type(exc).__name__
            raise
        finally:
            after = self._usage()
            delta = None
            if before is not None and after is not None:
                delta = {key: (round(after[key] - before[key], 8) if isinstance(after[key], float)
                               else after[key] - before[key]) for key in before}
            self.records.append({"stage": stage, "status": status, "error_type": error,
                                 "latency_seconds": time.perf_counter() - started, "budget_seconds": timeout,
                                 "usage_delta": delta})

    def usage_summary(self):
        return self.transport.usage_summary() if hasattr(self.transport, "usage_summary") else None


class _VirtualClock:
    """사건 시각에서 시작해 실제 경과 시간만큼 진행한다. 지연을 숨기거나 늘리지 않는다."""

    def __init__(self):
        self.start, self.started = datetime.now(KST), time.monotonic()

    def reset(self, start):
        self.start, self.started = parse_time(start), time.monotonic()

    def now(self):
        return self.start + timedelta(seconds=time.monotonic() - self.started)


class ShadowReviewer:
    """라이브 검토기와 같은 구성요소로 Stage A → Stage B → 코드 정책을 실행한다.

    차이: 사전 퀀트 가드(`cash_spread_guard`)의 결과를 기록만 하고 검토를 멈추지 않는다.
    `apply()`가 없으며 엔진·실행기에 결과를 전달할 방법이 없다.
    """

    def __init__(self, transport, log, *, config, settings=None):
        _repo_root()
        from llm_bridge.event_analyst import EventAnalyst
        from llm_bridge.event_evidence import EventEvidenceBuilder
        self.transport = transport if isinstance(transport, _RecordingTransport) else _RecordingTransport(transport)
        self.log, self.config, self.settings = log, config, dict(settings or {})
        self.builders = {mode: EventEvidenceBuilder(log, mode=mode) for mode in ("MOCK", "SHADOW")}
        self.analyst = EventAnalyst(self.transport, log)
        self.model_version = self.transport.model_version

    def now(self):
        from week04.llm_decision.decision_logger import instant
        return instant(self.log.store.clock())

    def _guard(self, candidate, mode):
        from llm_bridge.risk import cash_spread_guard
        from .llm_runtime_context import build_runtime_risk
        at = parse_time(candidate["created_at"])
        try:
            policy = build_runtime_risk(self.config, candidate, at, self.settings)
        except ValueError as exc:
            return {"allowed": False, "stage": "native_quant_recheck", "reasons": [str(exc)]}
        try:
            guard = cash_spread_guard(candidate, self.config, candidate["snapshot"], at, policy, mode)
        except (ValueError, TypeError, KeyError) as exc:
            return {"allowed": False, "stage": "cash_spread_guard", "error_type": type(exc).__name__}
        return {"allowed": guard.allowed, "stage": "cash_spread_guard", "reasons": list(guard.reasons),
                "round_trip_cost_krw": guard.round_trip_cost_krw, "target_net_pnl_krw": guard.target_net_pnl_krw,
                "stop_loss_krw": guard.stop_loss_krw, "reward_risk": guard.reward_risk}

    def review(self, candidate, history, external, *, mode="SHADOW", stage_timeout=DEFAULT_STAGE_TIMEOUT):
        from llm_bridge.decision_adapter import FinalDecisionAdapter
        from llm_bridge.decision_policy import decide
        from llm_bridge.event_analyst import PROMPT_VERSION
        from llm_bridge.market_context import MarketCardBuilder
        from llm_bridge.output_schema import bind_evidence_ids
        from llm_bridge.response_normalization import normalize_response
        from llm_bridge.reversion_validator import SYSTEM as STAGE_B_SYSTEM
        from llm_bridge.schemas import ReversionAssessment
        from week04.llm_decision.decision_logger import digest, instant
        from week04.llm_decision.decision_schema import wire
        if mode not in {"MOCK", "SHADOW"}:
            raise ValueError("shadow_mode_invalid")
        if mode == "SHADOW" and self.model_version.startswith("mock:"):
            raise ValueError("SHADOW requires a configured model")
        c = deepcopy(candidate)
        created, expires = instant(c["created_at"]), instant(c["expires_at"])
        first_call = len(self.transport.records)
        result = {"candidate_id": c["candidate_id"], "candidate_fingerprint": digest(c), "mode": mode,
                  "status": "SYSTEM_UNAVAILABLE", "decision": None, "model_version": self.model_version,
                  "prompt_version": PROMPT_VERSION, "execution_allowed": False, "orders_sent": 0,
                  "shadow": True, "quant_guard": None, "event_cache_hit": None, "stage_calls": []}
        try:
            self.log.bind_candidate("shadow:" + c["candidate_id"], digest(c))
            result["quant_guard"] = self._guard(c, mode)
            result["ttl_limits_ok"] = ((expires - created).total_seconds() <= 30 and
                                       self.config.max_quote_skew_seconds <= 2 and self.config.max_quote_age_seconds <= 5)
            card = MarketCardBuilder().build(c, history, self.config)
            packet = self.builders[mode].packet(c, external)
            result.update(market_card=wire(card), evidence_packet=wire(packet), material_status=packet.material_status)
            self.log.write("market_cards", wire(card))
            if packet.material_status == "SYSTEM_UNAVAILABLE":
                result["reason_codes"] = ["EVIDENCE_MONITOR_UNAVAILABLE"]
                return result
            memo = assessment = None
            if packet.material_status != "MATERIAL_UNRESOLVED":
                memo, hit, memo_id = self.analyst.analyze(packet, card.holding_horizon_seconds, stage_timeout)
                result.update(event_cache_hit=hit, event_memo_id=memo_id,
                              ttl_remaining_before_stage_b=(expires - self.now()).total_seconds())
                payload = {"candidate": c, "market_card": wire(card), "event_memo": wire(memo),
                           "evidence_packet": wire(packet),
                           "envelope": {"candidate_id": c["candidate_id"], "as_of": card.as_of.isoformat(),
                                        "model_version": self.model_version, "prompt_version": PROMPT_VERSION}}
                raw = self.log.call(self.transport, "reversion_validator", STAGE_B_SYSTEM, payload,
                                    bind_evidence_ids(ReversionAssessment, [d.evidence_id for d in packet.documents],
                                                      as_of=card.as_of),
                                    timeout=stage_timeout, prompt_version=PROMPT_VERSION)
                assessment = ReversionAssessment.model_validate(raw)
                normalized, changes = normalize_response(assessment.model_dump(mode="json"), packet,
                                                         stage="reversion_validator")
                if changes:
                    self.log.write("response_normalization", {"stage": "reversion_validator", "changes": changes})
                assessment = ReversionAssessment.model_validate(normalized)
            decision = decide(c, card, packet, assessment, model_version=self.model_version)
            result.update(status="EVALUATED", decision=wire(decision), event_memo=wire(memo) if memo else None,
                          assessment=wire(assessment) if assessment else None, reviewed_at=self.now().isoformat())
            # 네이티브 어댑터: 라이브에서는 이 결과가 엔진 재검사로 간다. 여기서는 변환만 기록한다.
            native = {"decision": None, "adapter_error": None, "mapping": NATIVE_ACTIONS[decision.action]}
            try:
                native_payload = FinalDecisionAdapter.to_native(result, c, self.now())
                native.update(decision=native_payload["decision"], evidence=native_payload["evidence"])
            except (ValueError, TypeError, KeyError) as exc:
                native["adapter_error"] = type(exc).__name__ + ":" + str(exc)[:80]
            result["native"] = native
            return result
        except Exception as exc:
            result.update(status="EXPIRED" if self.now() >= expires else "SYSTEM_UNAVAILABLE",
                          error_type=type(exc).__name__)
            return result
        finally:
            now = self.now()
            result.update(stage_calls=deepcopy(self.transport.records[first_call:]),
                          elapsed_seconds=(now - created).total_seconds(),
                          candidate_ttl_seconds=(expires - created).total_seconds(),
                          within_candidate_ttl=now < expires)
            self.log.write("llm_decisions", {"kind": "shadow_review", "candidate_id": c["candidate_id"],
                                             "status": result["status"], "decision": result.get("decision"),
                                             "execution_allowed": False, "orders_sent": 0})
            if result["status"] != "EVALUATED":
                self.log.write("blocked_reasons", {k: v for k, v in result.items()
                                                   if k not in {"market_card", "evidence_packet"}})


# ---------------------------------------------------------------------------
# 6. 실행 조정
# ---------------------------------------------------------------------------

def _hypotheses(memo):
    if not memo:
        return None
    return [{"hypothesis": h["hypothesis"], "assessment": h["assessment"],
             "supporting_evidence_ids": h["supporting_evidence_ids"], "opposing_evidence_ids": h["opposing_evidence_ids"],
             "rationale": h["rationale"]} for h in memo.get("hypotheses", [])]


def _citations(assessment, packet):
    if not assessment:
        return []
    docs = {d["evidence_id"]: d for d in packet.get("documents", [])}
    rows = []
    for c in assessment.get("citations", []):
        doc = docs.get(c["source_id"], {})
        rows.append({"evidence_id": c["source_id"], "quote": c["quote"], "published_at": doc.get("published_at"),
                     "first_seen_at": doc.get("first_seen_at"), "novelty": doc.get("novelty"),
                     "verified": doc.get("verified"), "synthetic": doc.get("synthetic")})
    return rows


def _evidence_rows(packet):
    return [{"evidence_id": d["evidence_id"], "event_id": d["event_id"], "document_type": d["document_type"],
             "published_at": d["published_at"], "first_seen_at": d["first_seen_at"], "version": d["version"],
             "novelty": d["novelty"], "verified": d["verified"], "synthetic": d["synthetic"],
             "title": d["text"].split("\n", 1)[0][:80]}
            for d in packet.get("documents", []) if d["document_type"] != "MARKET"]


def _judgement(record):
    quant = record["quant"]["reason"]
    status = record["review_status"]
    policy = record["policy"]["action"] if record["policy"] else None
    if status != "EVALUATED":
        verdict = f"검토 불가({status})"
    elif policy == "VETO":
        verdict = "VETO → REJECT"
    elif policy == "PENDING":
        verdict = "PENDING → WAIT"
    else:
        verdict = "FOLLOW_QUANT → ENTER 매핑"
    return (f"퀀트 게이트 차단({quant}) · Claude 그림자 {verdict} · "
            "최종 결과 동일: 주문 0건(그림자 판단은 주문 경로에 전달되지 않음)")


def _record(kind, *, case_id, event_index, candidate, event, review, evidence_meta, scenario=None):
    packet = review.get("evidence_packet") or {}
    assessment = review.get("assessment")
    decision = review.get("decision")
    check = event.get("trade_check") if isinstance(event.get("trade_check"), dict) else {}
    stage_a = next((c for c in review.get("stage_calls", []) if c["stage"] == "event_analyst"), None)
    stage_b = next((c for c in review.get("stage_calls", []) if c["stage"] == "reversion_validator"), None)
    usage = {"input_tokens": 0, "output_tokens": 0, "estimated_cost_usd": 0.0, "priced": True}
    for call in review.get("stage_calls", []):
        delta = call.get("usage_delta")
        if delta is None:
            usage["priced"] = False
            continue
        usage["input_tokens"] += delta.get("input_tokens", 0)
        usage["output_tokens"] += delta.get("output_tokens", 0)
        usage["estimated_cost_usd"] = round(usage["estimated_cost_usd"] + delta.get("estimated_cost_usd", 0.0), 8)
        if delta.get("unpriced_calls"):
            usage["priced"] = False
    record = {
        "record_kind": kind, "synthetic": scenario is not None, "scenario_id": scenario["scenario_id"] if scenario else "REAL",
        "regime": scenario["regime"] if scenario else "normal_dislocation",
        "expected_action": scenario.get("expected_action") if scenario else None,
        "scenario_description": scenario.get("description") if scenario else None,
        "case_id": case_id, "event_index": event_index, "observed_at": event["observed_at"],
        "candidate_id": candidate["candidate_id"], "direction": candidate["direction"], "mode": review.get("mode"),
        "model_version": review.get("model_version"), "prompt_version": review.get("prompt_version"),
        "quant": {"status": event.get("status"), "reason": event.get("reason"),
                  "first_failed_gate": event.get("first_failed_gate"),
                  "z_score_model": event["metrics"]["z_score"], "z_score_executable": check.get("z_score"),
                  "round_trip_cost": check.get("round_trip_cost"),
                  "gross_profit_if_target_reached": check.get("gross_profit_if_target_reached"),
                  "net_profit_if_target_reached": check.get("net_profit_if_target_reached"),
                  "legs": [{"symbol": l["symbol"], "side": l["side"], "quantity": l["quantity"]} for l in candidate["legs"]],
                  "live_llm_calls": 0, "live_candidate_created": False},
        "quant_guard": review.get("quant_guard"),
        "evidence": {**(evidence_meta or {}), "documents": _evidence_rows(packet),
                     "material_status": review.get("material_status"),
                     "packet_knowledge_cutoff": packet.get("knowledge_cutoff")},
        "review_status": review["status"], "error_type": review.get("error_type"),
        "reason_codes": review.get("reason_codes"),
        "stage_a": {"called": stage_a is not None, "cache_hit": review.get("event_cache_hit"),
                    "latency_seconds": stage_a["latency_seconds"] if stage_a else None,
                    "status": stage_a["status"] if stage_a else None,
                    "usage": stage_a["usage_delta"] if stage_a else None,
                    "hypotheses": _hypotheses(review.get("event_memo")),
                    "fact_claims": [{"classification": f["classification"], "statement": f["statement"],
                                     "citations": [c["source_id"] for c in f["citations"]]}
                                    for f in (review.get("event_memo") or {}).get("fact_claims", [])],
                    "counterarguments": (review.get("event_memo") or {}).get("counterarguments"),
                    "unknowns": (review.get("event_memo") or {}).get("unknowns")},
        "stage_b": {"called": stage_b is not None,
                    "latency_seconds": stage_b["latency_seconds"] if stage_b else None,
                    "status": stage_b["status"] if stage_b else None,
                    "usage": stage_b["usage_delta"] if stage_b else None,
                    "conflict": assessment.get("conflict") if assessment else None,
                    "material": assessment.get("material") if assessment else None,
                    "direct_conflict": assessment.get("direct_conflict") if assessment else None,
                    "direction_effect": assessment.get("direction_effect") if assessment else None,
                    "causal_attribution": assessment.get("causal_attribution") if assessment else None,
                    "reason_code": assessment.get("reason_code") if assessment else None,
                    "reversion_argument": assessment.get("reversion_argument") if assessment else None,
                    "persistence_argument": assessment.get("persistence_argument") if assessment else None,
                    "horizon": {k: assessment.get(k) for k in ("horizon_start", "horizon_end", "horizon_rationale")} if assessment else None,
                    "citations": _citations(assessment, packet)},
        "contrary_evidence_strength": (assessment.get("conflict") if assessment else
                                       "NOT_REVIEWED" if review["status"] != "EVALUATED" else "NONE"),
        "policy": ({"action": decision["action"], "reason_code": decision["reason_code"],
                    "evidence_ids": decision["evidence_ids"], "explanation": decision["explanation"]}
                   if decision else None),
        "native": review.get("native"),
        "timing": {"elapsed_seconds": review.get("elapsed_seconds"), "candidate_ttl_seconds": review.get("candidate_ttl_seconds"),
                   "within_candidate_ttl": review.get("within_candidate_ttl"),
                   "ttl_remaining_before_stage_b": review.get("ttl_remaining_before_stage_b")},
        "usage": usage, "stage_calls": review.get("stage_calls", []),
        "execution_mode": "none", "orders_sent": 0, "broker": None, "executor": None,
    }
    record["expected_action_matched"] = (None if not scenario or scenario.get("expected_action") is None else
                                         bool(decision) and decision["action"] == scenario["expected_action"])
    if scenario and scenario.get("expected_status"):
        record["expected_status_matched"] = review["status"] == scenario["expected_status"]
    record["final_judgement"] = _judgement(record)
    return record


def _output_dir(base, output):
    if output:
        directory = Path(output)
    else:
        stamp = datetime.now(KST).strftime("%Y%m%d_%H%M%S")
        directory = Path(base) / "results" / f"llm_shadow_{stamp}_{uuid4().hex[:6]}"
    directory.mkdir(parents=True, exist_ok=False)
    return directory


def _write_jsonl(path, rows):
    with Path(path).open("w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")


def run(base, *, run_dir, output=None, env_file=None, mock=False, transport_factory=None,
        stage_timeout=DEFAULT_STAGE_TIMEOUT, events="all", synthetic="all", max_gap_seconds=300):
    """원장 복원 → 후보 재구성 → 그림자 검토 → 기록. 브로커·실행기·주문 경로 없음."""
    _repo_root()
    from llm_bridge.logging import AuditLogger
    if isinstance(stage_timeout, bool) or not isinstance(stage_timeout, (int, float)) or not 0 < stage_timeout <= MAX_STAGE_TIMEOUT:
        raise ValueError("stage_timeout must be within (0, 120] seconds")
    if events not in {"all", "peak", "none"} or synthetic not in {"all", "none"}:
        raise ValueError("events must be all|peak|none and synthetic must be all|none")
    if events == "none" and synthetic == "none":
        raise ValueError("nothing to evaluate: choose real events, synthetic scenarios or both")
    ledger = load_run(run_dir)
    band = entry_band_events(ledger.events)
    cases = group_cases(ledger.events, rearm_z=ledger.config.rearm_z, max_gap_seconds=max_gap_seconds)
    directory = _output_dir(base, output)
    clock = _VirtualClock()
    log = AuditLogger(directory / "llm_audit", clock=lambda: clock.now().isoformat())
    settings = {}
    transport = reviewer = None
    records, failure = [], None
    replay_report = {"targets": 0, "restored": 0}
    try:
        if transport_factory is not None:
            transport = transport_factory(log)
        elif mock:
            from llm_bridge.fixtures import FixtureProvider
            transport = FixtureProvider()
        else:
            from week04.llm_decision.environment import llm_settings, provider_name
            from week04.llm_decision.providers import ConfiguredProvider
            if not env_file:
                raise ValueError("Explicit approved model environment file required (--env-file) or --mock")
            settings = llm_settings(env_file)
            if provider_name(settings) != "anthropic":
                raise ValueError("shadow evaluation expects WEEK04_LLM_PROVIDER=anthropic")
            transport = ConfiguredProvider(log, config=settings, timeout=stage_timeout)
        reviewer = ShadowReviewer(transport, log, config=ledger.config, settings=settings)
        synthetic_model = reviewer.model_version.startswith("mock:")
        real_mode = "MOCK" if synthetic_model else "SHADOW"
        # events=none: 실제 사건은 검토하지 않고 합성 시나리오의 바탕이 될 최대 |Z| 사건만 복원한다.
        selected = {}
        for case in cases:
            chosen = case["events"] if events == "all" else [s for s in case["events"] if s["observed_at"] == case["peak_observed_at"]]
            for index, summary in enumerate(case["events"]):
                if summary in chosen:
                    selected[summary["observed_at"]] = (case["case_id"], index)
        targets = {e["observed_at"]: e for e in band if e["observed_at"] in selected}
        replay_report["targets"] = len(targets)
        restored = replay_candidates(ledger, targets) if targets else {}
        replay_report["restored"] = len(restored)
        base_for_synthetic = None
        for observed_at in sorted(restored, key=parse_time):
            case_id, index = selected[observed_at]
            item, event = restored[observed_at], targets[observed_at]
            candidate = item["candidate"]
            snapshot, meta = restore_evidence(ledger.directory, candidate["created_at"], candidate["model"]["reference_time"])
            if snapshot is None and real_mode == "MOCK":
                meta = {**meta, "mock_default": "empty COMPLETE snapshot (MOCK)"}
            if events != "none":
                clock.reset(candidate["created_at"])
                review = reviewer.review(candidate, item["history"], snapshot, mode=real_mode, stage_timeout=stage_timeout)
                records.append(_record("real_event", case_id=case_id, event_index=index, candidate=candidate,
                                       event=event, review=review, evidence_meta=meta))
            if base_for_synthetic is None or abs(event["metrics"]["z_score"]) > abs(base_for_synthetic[1]["metrics"]["z_score"]):
                base_for_synthetic = (item, event, snapshot, case_id, index)
        if synthetic == "all" and base_for_synthetic is not None:
            item, event, snapshot, case_id, index = base_for_synthetic
            for scenario in synthetic_scenarios(item["candidate"], snapshot):
                candidate = deepcopy(item["candidate"])
                candidate["candidate_id"] = "shadow-synthetic-" + scenario["scenario_id"].lower() + "-" + candidate["candidate_id"][7:27]
                candidate["shadow_evaluation"]["synthetic_scenario"] = scenario["scenario_id"]
                clock.reset(candidate["created_at"])
                review = reviewer.review(candidate, item["history"], scenario["snapshot"], mode=scenario["mode"],
                                         stage_timeout=stage_timeout)
                meta = {"source": "synthetic_scenario", "snapshot_asof": scenario["snapshot"].asof.isoformat(),
                        "knowledge_cutoff": scenario["snapshot"].knowledge_cutoff.isoformat(),
                        "base_real_event": event["observed_at"]}
                records.append(_record("synthetic_scenario", case_id=case_id, event_index=index, candidate=candidate,
                                       event=event, review=review, evidence_meta=meta, scenario=scenario))
    except Exception as exc:
        failure = type(exc).__name__ + ": " + str(exc)[:160]
    finally:
        log.close()
    _write_jsonl(directory / "shadow_cases.jsonl", records)
    stage_calls = [c for r in records for c in r["stage_calls"]]
    real_calls = 0 if (reviewer is None or reviewer.model_version.startswith("mock:")) else len(stage_calls)
    usage = transport.usage_summary() if transport is not None and hasattr(transport, "usage_summary") else None
    real_records = [r for r in records if not r["synthetic"]]
    synthetic_records = [r for r in records if r["synthetic"]]
    summary = {"mode": "llm_shadow_evaluation", "execution_mode": "none", "orders_sent": 0, "fills_generated": 0,
               "broker_used": False, "executor_used": False, "decisions_forwarded_to_engine": 0,
               # 사용자 경로가 보고서에 남지 않도록 폴더 이름만 기록한다.
               "run_directory": ledger.directory.name, "run_directory_modified": False,
               "model_version": reviewer.model_version if reviewer else None,
               "synthetic_model": reviewer.model_version.startswith("mock:") if reviewer else None,
               "stage_timeout_seconds": stage_timeout, "events_selection": events,
               "entry_band_events": len(band), "cases": len(cases), "replay": replay_report,
               "real_records": len(real_records), "synthetic_records": len(synthetic_records),
               "stage_calls": len(stage_calls), "llm_calls": real_calls,
               "stage_a_calls": sum(1 for c in stage_calls if c["stage"] == "event_analyst"),
               "stage_b_calls": sum(1 for c in stage_calls if c["stage"] == "reversion_validator"),
               "llm_usage": usage,
               "policy_actions": {kind: {action: sum(1 for r in rows if r["policy"] and r["policy"]["action"] == action)
                                         for action in ("FOLLOW_QUANT", "VETO", "PENDING")}
                                  for kind, rows in (("real", real_records), ("synthetic", synthetic_records))},
               "review_statuses": {status: sum(1 for r in records if r["review_status"] == status)
                                   for status in sorted({r["review_status"] for r in records})},
               "synthetic_expectations_met": all(r.get("expected_action_matched", True) in (True, None) and
                                                 r.get("expected_status_matched", True) for r in synthetic_records),
               "within_candidate_ttl": {"true": sum(1 for r in records if r["timing"]["within_candidate_ttl"]),
                                        "false": sum(1 for r in records if r["timing"]["within_candidate_ttl"] is False)},
               "error": failure,
               "success": failure is None and replay_report["restored"] == replay_report["targets"] and bool(records),
               "notice": ("읽기 전용 그림자 평가다. 실제 사건은 모두 네이티브 게이트에서 차단되어 라이브 모델 호출·주문이 "
                          "0건이었고, 그림자 판단은 주문 경로에 전달되지 않는다. 성과 개선 주장 근거가 아니다.")}
    assert summary["orders_sent"] == 0 and summary["broker_used"] is False and summary["executor_used"] is False
    (directory / "cases.json").write_text(json.dumps({"cases": cases, "entry_band_events": [_event_summary(e) for e in band]},
                                                     ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8")
    (directory / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, allow_nan=False, indent=2) + "\n",
                                            encoding="utf-8")
    return directory, summary


# ---------------------------------------------------------------------------
# 7. 발표 자료용 비교표
# ---------------------------------------------------------------------------

def _fmt(value, digits=2):
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "예" if value else "아니오"
    if isinstance(value, float):
        return f"{value:,.{digits}f}"
    return str(value)


def render_comparison(records, cases):
    """`shadow_cases.jsonl`과 `cases.json`에서 Markdown 비교표를 만든다."""
    lines = ["## 사례 묶음", "", "| 사례 | 방향 | 구간(KST) | 봉 수 | 최대 |Z| | 차단 사유 | 종료 이유 |", "| --- | --- | --- | ---: | ---: | --- | --- |"]
    for case in cases:
        lines.append(f"| {case['case_id']} | {case['direction']} | {case['first_at'][11:19]}–{case['last_at'][11:19]} | "
                     f"{case['event_count']} | {abs(case['peak_z_score']):.2f} | {', '.join(case['reasons'])} | {case['closed_by']} |")
    lines += ["", "## 사건별 Quant-only 대 Quant + Claude(그림자)", "",
              "| 사례 | 시각(KST) | 합성 | Z(모델) | Z(실행 호가) | 퀀트 게이트 | 목표 도달 시 총이익(원) | 왕복 비용(원) | Claude 반대 근거 | 정책 | 네이티브 | Stage A(s) | Stage B(s) | 토큰(입력/출력) | 비용(USD) | TTL 내 | 최종 |",
              "| --- | --- | --- | ---: | ---: | --- | ---: | ---: | --- | --- | --- | ---: | ---: | --- | ---: | --- | --- |"]
    for r in records:
        q, a, b, t, u = r["quant"], r["stage_a"], r["stage_b"], r["timing"], r["usage"]
        policy = r["policy"]["action"] if r["policy"] else r["review_status"]
        native = (r["native"] or {}).get("decision") or ((r["native"] or {}).get("adapter_error") and "adapter_error") or "-"
        stage_a = "cache" if a["cache_hit"] else _fmt(a["latency_seconds"], 1)
        lines.append(f"| {r['case_id']} | {r['observed_at'][11:19]} | {'예 (' + r['scenario_id'] + ')' if r['synthetic'] else '아니오'} | "
                     f"{q['z_score_model']:.2f} | {_fmt(q['z_score_executable'])} | {q['reason']} | "
                     f"{_fmt(q['gross_profit_if_target_reached'], 0)} | {_fmt(q['round_trip_cost'], 0)} | "
                     f"{r['contrary_evidence_strength']} | {policy} | {native} | {stage_a} | {_fmt(b['latency_seconds'], 1)} | "
                     f"{u['input_tokens']}/{u['output_tokens']} | {_fmt(u['estimated_cost_usd'], 4)} | "
                     f"{_fmt(t['within_candidate_ttl'])} | 주문 0건 |")
    lines += ["", "모든 행의 최종 주문 수는 0이다. 실제 사건은 퀀트 게이트에서 차단되어 라이브 경로에서는 Claude가 호출되지 않았고, "
              "그림자 판단은 주문 경로에 전달되지 않는다."]
    return "\n".join(lines) + "\n"


def write_report_material(output_dir, report_dir):
    """결과 폴더의 기록을 발표 자료 폴더로 옮긴다. 모델 입력·응답 원문 원장은 복사하지 않는다."""
    output_dir, report_dir = Path(output_dir), Path(report_dir)
    report_dir.mkdir(parents=True, exist_ok=True)
    records = _jsonl(output_dir / "shadow_cases.jsonl")
    cases = read_json(output_dir / "cases.json")["cases"]
    (report_dir / "comparison_table.md").write_text(render_comparison(records, cases), encoding="utf-8")
    for name in ("shadow_cases.jsonl", "cases.json", "summary.json"):
        (report_dir / name).write_bytes((output_dir / name).read_bytes())
    return report_dir
