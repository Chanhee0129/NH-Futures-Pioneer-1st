"""Re-annotate saved public definitions locally; never reconstruct historical signals."""
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from statistics import mean
from ..common import ROOT, digest, iso, git_info, code_hash, write_json, write_csv
from ..llm.local_client import LocalClient
from ..llm.local_cache import LocalAnnotationStore
from ..llm.semantic import semantic_input, validate_response


def verify_files(directory):
    directory = Path(directory)
    manifest = json.loads((directory / 'run_manifest.json').read_text(encoding='utf-8'))
    for name, expected in manifest['files_sha256'].items():
        path = directory / name
        if (Path(name).name != name or not path.is_file()
                or hashlib.sha256(path.read_bytes()).hexdigest() != expected):
            raise ValueError('llm_source_file_hash_mismatch')
    return manifest


def verify_record(record):
    check = dict(record)
    expected = check.pop('record_hash')
    if digest(check) != expected:
        raise ValueError('llm_record_hash_mismatch')


def evaluate_saved(source, output, policy, *, cache_path=None, client=None,
                   clock=lambda: datetime.now(timezone.utc)):
    if policy['provider'] != 'ollama_local':
        raise ValueError('llm_evaluation_requires_local_provider')
    source, output = Path(source), Path(output)
    manifest = verify_files(source)
    if 'llm_judgments.jsonl' not in manifest['files_sha256']:
        raise ValueError('llm_source_judgments_not_manifested')
    references = {}
    for line in (source / 'llm_judgments.jsonl').read_text(encoding='utf-8').splitlines():
        r = json.loads(line)
        verify_record(r)
        if r.get('data_kind') != 'REAL' or r.get('inference_kind') != 'REAL_LLM':
            raise ValueError('llm_real_source_required')
        candidate = {**r['input']['market'], 'received_at': r['metadata_received_at']}
        payload = semantic_input(candidate, max_description_chars=policy['max_description_chars'])
        if r['input_hash'] != digest(payload) or digest(r['input']) != digest(payload):
            raise ValueError('llm_source_input_mismatch')
        if r['input_hash'] in references:
            raise ValueError('llm_duplicate_source_definition')
        references[r['input_hash']] = (r, candidate)
    if not 1 <= len(references) <= policy['max_calls']:
        raise ValueError('llm_source_exceeds_per_run_budget')
    output.mkdir(parents=True, exist_ok=False)
    started = clock()
    write_json(output / 'policy_snapshot.json', policy)
    cache = LocalAnnotationStore(cache_path or ROOT / 'runtime/b4_local/annotations.sqlite')
    client = client or LocalClient()
    rows, events, judgments, review = [], [], [], []
    counts = Counter()
    for input_hash, (reference, candidate) in references.items():
        result = cache.evaluate(candidate, policy, client, clock=clock)
        r = result['record']
        judgments.append(r)
        events.append({k: result[k] for k in ('cache_hit', 'inference_attempted')} |
                      {'record_hash': r['record_hash'], 'observed_at': iso(clock())})
        counts['cache_hits'] += result['cache_hit']
        counts['inference_attempts'] += result['inference_attempted']
        counts['responses_' + r['status']] += 1
        local_response = r.get('response') or {}
        ref_response = reference.get('response') or {}
        valid_pair = r['status'] == reference['status'] == 'OK'
        agree = local_response.get('decision') == ref_response.get('decision') if valid_pair else None
        counts['comparable_pairs'] += valid_pair
        counts['decision_agreements'] += agree is True
        rows.append({'market_id': candidate['market_id'], 'question': candidate['question'],
                     'input_hash': input_hash, 'source_record_hash': reference['record_hash'],
                     'local_record_hash': r['record_hash'], 'reference_model': reference['model'],
                     'local_model': policy['model'], 'reference_decision': ref_response.get('decision'),
                     'local_decision': local_response.get('decision'), 'decision_agreement': agree,
                     'local_status': r['status'], 'error_code': r.get('error_code'),
                     'local_mechanism': local_response.get('mechanism'), 'cache_hit': result['cache_hit'],
                     'local_latency_ms': r['latency_ms'], 'truth_label': None,
                     'historical_signal_use': 'FORBIDDEN_RETROSPECTIVE_ANNOTATION'})
        review.append({'input_hash': input_hash, 'market_id': candidate['market_id'],
                       'question': candidate['question'], 'resolution_criteria': candidate['resolution_criteria'],
                       'follower': r.get('input', reference['input'])['follower']['description'],
                       'reviewer_decision': '', 'reviewer_rationale': '', 'reviewer_id': '',
                       'reviewed_at': ''})
    for name, records in [('llm_judgments.jsonl', judgments), ('annotation_events.jsonl', events)]:
        with (output / name).open('w', encoding='utf-8', newline='\n') as stream:
            for r in records:
                stream.write(json.dumps(r, ensure_ascii=False, allow_nan=False) + '\n')
    write_csv(output / 'model_comparison.csv', rows, [])
    write_csv(output / 'human_review.csv', review, [])
    report = [
        '# 로컬 B4 실제 추론 점검', '',
        '기존 실제 공개 시장 설명에 대한 사후 의미 평가다. 새로운 시세 수집·주문·성과 검증이 아니다.',
        '비교 모델의 답은 정답이 아니다. 3개 예제의 일치는 일반화 성능이나 선행성의 증거가 아니다.',
        f"- 로컬 모델: {policy['model']}; 양자화: {policy['quantization']}",
        f"- 실제 추론 시도: {counts['inference_attempts']}; 캐시 재사용: {counts['cache_hits']}",
        f"- 정상 / 오류: {counts['responses_OK']} / {counts['responses_ERROR']}",
        f"- 판단 일치: {counts['decision_agreements']} / {counts['comparable_pairs']}",
        '- API 이용료: USD 0 (전기·장비 비용 미측정). 주문·체결: 0. PnL: N/A.',
        '- 실증 예측력·수익성: NOT VERIFIED. 인간 검토 양식은 아직 빈칸이다.', '',
    ]
    (output / 'validation_report.md').write_text('\n'.join(report), encoding='utf-8', newline='\n')
    result = {'mode': 'LOCAL_SEMANTIC_EVALUATION', 'data_kind': 'REAL_SAVED_METADATA',
              'inference_kind': client.inference_kind, 'started_at': iso(started), 'ended_at': iso(clock()),
              **git_info(), 'code_sha256': code_hash(), 'b4_policy_hash': digest(policy),
              'model': policy['model'], 'model_digest': policy['model_digest'],
              'source_manifest_sha256': hashlib.sha256((source / 'run_manifest.json').read_bytes()).hexdigest(),
              'reference_models': sorted({r['reference_model'] for r in rows}),
              'source_cases': len(rows), 'counts': dict(counts),
              'status': 'PASS' if counts['responses_OK'] == len(rows) else 'PARTIAL',
              'mean_new_inference_latency_ms': mean(r['latency_ms'] for r, e in zip(judgments, events)
                                                    if e['inference_attempted'])
                   if counts['inference_attempts'] else None,
              'api_cost_usd': 0, 'cost_status': 'LOCAL_NO_API_FEE_EXCLUDES_ELECTRICITY_HARDWARE',
              'cloud_calls': 0, 'broker_orders_sent': 0, 'empirical_performance': 'NOT_VERIFIED',
              'reference_is_ground_truth': False, 'daily_budget_timezone': 'Asia/Seoul',
              'files_sha256': {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                               for p in sorted(output.iterdir()) if p.is_file()}}
    write_json(output / 'run_manifest.json', result)
    return result


def audit_saved(directory, policy):
    manifest = verify_files(directory)
    if manifest['b4_policy_hash'] != digest(policy):
        raise ValueError('llm_audit_policy_mismatch')
    count = 0
    for line in (Path(directory) / 'llm_judgments.jsonl').read_text(encoding='utf-8').splitlines():
        r = json.loads(line)
        verify_record(r)
        if r['policy_hash'] != digest(policy) or r['model'] != policy['model']:
            raise ValueError('llm_audit_record_policy_mismatch')
        if r['status'] == 'OK':
            if (r['model_digest'] != policy['model_digest'] or r['provider'] != 'ollama_local'
                    or r['tool_calls'] != 0 or digest(r['input']) != r['input_hash']):
                raise ValueError('llm_audit_identity_mismatch')
            validate_response(r['response'], policy)
        count += 1
    return {'status': 'PASS', 'judgments_verified': count, 'llm_calls': 0, 'orders': 0,
            'scope': 'ARTIFACT_INTEGRITY_AND_SCHEMA_NOT_MODEL_QUALITY_OR_PNL'}
