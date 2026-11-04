"""평가가 생략된 세 번째 거래를 당시 입력으로 한 번만 사후 평가한다. 주문 없음."""
from __future__ import annotations

import argparse
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import uuid


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("week03_replay_runner", ROOT / "run_new.py")
run = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(run)
SOURCE_CASE = ROOT / "results/new_run_20261104_091326_c18107/llm_cases/fa5051ed19d96b02a79bb6ea.json"


def prepare(case_path=SOURCE_CASE):
    case_path = Path(case_path).resolve()
    source_bytes = case_path.read_bytes()
    case = json.loads(source_bytes.decode("utf-8"))
    payload = case["payload"]
    if (case.get("status") != "SKIPPED_DATA" or case.get("decision") is not None
            or case.get("inference_requested") is not False
            or case.get("error") != "election_context_unusable"
            or payload["election"].get("unavailable_reason") != "ELECTION_STALE_RELAY_OR_RECEIPT"):
        raise ValueError("개표 자료 경과 시간 때문에 평가가 생략된 입력만 재평가할 수 있습니다.")
    if (run.digest(payload) != case.get("input_sha256")
            or run.digest(run.INLINE_LLM_PROMPT) != case.get("prompt_sha256")
            or run.digest(run.LLM_SCHEMA) != case.get("schema_sha256")):
        raise ValueError("원본 입력·프롬프트·스키마 해시가 일치하지 않습니다.")
    at = run.as_time(payload["input_captured_at"])
    if at != run.as_time(case["captured_at"]):
        raise ValueError("원본 입력의 판단 시각이 일치하지 않습니다.")
    election = payload["election"]
    received = run.as_time(election["received_at"])
    snapshot_path = case_path.parent.parent / "election_snapshots" / (received.strftime("%Y%m%dT%H%M%S%f") + ".json")
    snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
    # 저장 요약을 그대로 신뢰하지 않고 당시 원문을 다시 검증한다.
    snapshot["summary"] = run.inspect_election(snapshot["raw"])
    checked = run.election_context(snapshot, None, at, max_age_seconds=0)
    if (not checked.get("usable") or checked["received_at"] != election["received_at"]
            or checked["relay_data_as_of"] != election["relay_data_as_of"]
            or checked["counts"] != election["counts"]):
        raise ValueError("당시 개표 원문과 입력의 관측 사실을 확인할 수 없습니다.")
    replay = copy.deepcopy(payload)
    replay["election"].update(usable=True, max_age_seconds=0, age_filter_enabled=False,
                               freshness_scope=checked["freshness_scope"])
    replay["election"].pop("unavailable_reason")
    run._llm_validate_input(replay)
    report = {
        "kind": "RETROSPECTIVE_REPLAY", "original_trading_decision": False,
        "order_authority": False, "orders_generated": 0,
        "note": "거래 당시 자료만 사용하는 사후 평가입니다. 당시 LLM 판단이나 실제 승인 기록으로 취급하지 않습니다.",
        "source_case": str(case_path), "source_case_sha256": hashlib.sha256(source_bytes).hexdigest(),
        "source_snapshot": str(snapshot_path),
        "source_snapshot_sha256": hashlib.sha256(snapshot_path.read_bytes()).hexdigest(),
        "original_status": case["status"], "original_input_sha256": case["input_sha256"],
        "input_sha256": run.digest(replay), "original_input_captured_at": payload["input_captured_at"],
        "changed_fields": ["election.usable", "election.max_age_seconds", "election.age_filter_enabled",
                           "election.freshness_scope", "election.unavailable_reason (removed)"],
        "future_election_or_trade_outcome_added": False,
        "prompt": run.INLINE_LLM_PROMPT, "prompt_sha256": run.digest(run.INLINE_LLM_PROMPT),
        "schema": run.LLM_SCHEMA, "schema_sha256": run.digest(run.LLM_SCHEMA),
        "model": run.LLM_MODEL, "model_digest": run.LLM_MODEL_DIGEST,
        "options": run.LLM_OPTIONS, "think": False,
        "runner_code_sha256": hashlib.sha256((ROOT / "run_new.py").read_bytes()).hexdigest(),
        "replay_code_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "prepared_at": run.now_utc().isoformat(), "inference_requested": False,
        "status": "PREPARED", "response": None,
    }
    return replay, report


def replay_once(*, prepare_only=False, timeout=120, case_path=SOURCE_CASE):
    payload, report = prepare(case_path)
    directory = ROOT / "results" / ("llm_replay_" + run.now_utc().astimezone(run.KST).strftime("%Y%m%d_%H%M%S")
                                   + "_" + uuid.uuid4().hex[:6])
    directory.mkdir(parents=True)
    run.atomic_json(directory / "input.json", payload)
    run.atomic_json(directory / "report.json", report)
    if not prepare_only:
        report.update(status="RUNNING", inference_requested=True)
        run.atomic_json(directory / "report.json", report)
        response = run.QwenLocal(timeout=timeout).infer(payload)
        report.update(status=response["status"], response=response)
        run.atomic_json(directory / "report.json", report)
        print("사후 재평가:", response["status"],
              (response.get("decision") or {}).get("semantic_decision"), response.get("error") or "")
        if response.get("decision"):
            print(response["decision"]["reason"])
    else:
        print("당시 입력 준비 완료. 모델·주문 호출 없음.")
    print("원래 판단 시각:", run.as_time(payload["input_captured_at"]).astimezone(run.KST))
    print("실제 주문 발생: 0건 / 원본 거래 기록 수정 없음")
    print("기록:", directory)
    return directory, report


def main(argv=None):
    parser = argparse.ArgumentParser(description="세 번째 거래 한 건을 당시 자료로 사후 평가. 주문 없음.")
    parser.add_argument("--prepare-only", action="store_true", help="입력만 준비하며 모델을 호출하지 않음")
    parser.add_argument("--timeout", type=int, default=120, help="모델 1회 응답 제한 초")
    args = parser.parse_args(argv)
    if not 1 <= args.timeout <= 300:
        parser.error("응답 제한은 1~300초입니다.")
    _, report = replay_once(prepare_only=args.prepare_only, timeout=args.timeout)
    return 0 if report["status"] in ("PREPARED", "OK") else 2


if __name__ == "__main__":
    raise SystemExit(main())
