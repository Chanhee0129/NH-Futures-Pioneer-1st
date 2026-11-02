"""Collect real observations and actual LLM annotations, with zero order capability.

B3's functions/config remain unchanged. B4 annotations are exploratory until the
market, statistical screen, prompt and code have been prospectively frozen.
"""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
from statistics import mean
import time
from ..common import ROOT, digest, iso, stamp, git_info, code_hash, write_json, write_csv
from ..data.align import MarketStore
from ..data.b4_observations import ProbabilityObservations, MCLReadOnlySource, utcnow
from ..data.http import ReadError
from ..execution.nh_demo import NHBrokerDemo
from ..execution.ledger import ExecutionError
from ..instruments import trade_spec
from ..strategy.signals import decision
from ..llm.semantic import annotate, semantic_input, b4_decision
from ..llm.local_client import make_client
from ..llm.local_cache import LocalAnnotationStore


class Journal:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=False)

    def append(self, name, value):
        with (self.directory / name).open('a', encoding='utf-8', newline='\n') as stream:
            stream.write(json.dumps(value, ensure_ascii=False, allow_nan=False) + '\n')
            stream.flush()
            os.fsync(stream.fileno())


def assess(store, at, candidate, judgment, policy, *, blockers=()):
    b3 = decision(store, at, 'B3')
    reasons = list(dict.fromkeys(x for x in [b3['reason'], *blockers] if x))
    b3.update(valid=b3['valid'] and not reasons, reason=reasons[0] if reasons else None,
              blocking_reasons=reasons, broker_orders_allowed=False, execution_mode='OBSERVE_ONLY',
              risk_scope='SIGNAL_RULES_ONLY_NO_BROKER_POSITION_OR_ORDER_VALIDATION')
    b4 = b4_decision(b3, at, candidate, judgment, policy)
    return {'at': iso(at), 'current_metadata': candidate, 'B3': b3, 'B4': b4}


def run_observation(config, policy, output, *, evidence=None, cycles=12, interval=5,
                    probability=None, futures=None, client=None, clock=utcnow, sleep=time.sleep,
                    cache_path=None):
    if type(cycles) is not int or not 1 <= cycles <= 120 or not 2 <= interval <= 30:
        raise ValueError('b4_requires_bounded_cycles_and_interval')
    selected = config.get('_selection')
    primary = str(selected['market_id'] if selected else policy['primary_market_id'])
    if primary != str(policy['primary_market_id']):
        raise ValueError('b4_primary_must_match_B3_selection')
    journal = Journal(output)
    started = clock()
    store, counts, errors = MarketStore(config), Counter(), Counter()
    probability = probability or ProbabilityObservations()
    annotations, pending, submitted, signals = {}, {}, set(), []
    usage_records = []
    cache = (LocalAnnotationStore(cache_path or ROOT / 'runtime/b4_local/annotations.sqlite')
             if policy['provider'] == 'ollama_local' else None)
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='eist-semantic')
    manifest = {'mode': 'B4_OBSERVE_ONLY', 'data_kind': 'REAL', 'started_at': iso(started),
        **git_info(), 'code_sha256': code_hash(), 'config_hash': digest(config),
        'b4_policy_hash': digest(policy), 'prompt_hash': policy['_prompt_hash'],
        'model': policy['model'], 'provider': policy['provider'], 'primary_market_id': primary,
        'selection_frozen': bool(selected), 'broker_orders_sent': 0, 'real_account_orders_sent': 0,
        'execution_capability': 'NONE', 'empirical_performance': 'NOT_VERIFIED',
        'statistical_screen': 'NOT_IMPLEMENTED_IN_THIS_OBSERVATION_STAGE',
        'parameters_changed': False, 'cycles_requested': cycles, 'interval_seconds': interval}
    write_json(Path(output) / 'run_manifest.json', {**manifest, 'status': 'RUNNING'})
    write_json(Path(output) / 'policy_snapshot.json', policy)

    def evaluate_candidate(candidate):
        if cache:
            return cache.evaluate(candidate, policy, client, clock=clock)
        return {'record': annotate(candidate, policy, client, clock=clock),
                'cache_hit': False, 'inference_attempted': True}

    def enqueue(candidate):
        if not client or len(submitted) >= policy['max_calls']:
            return
        try:
            key = digest(semantic_input(candidate, max_description_chars=policy['max_description_chars']))
        except ValueError:
            errors['llm_input_rejected'] += 1
            return
        if key not in submitted:
            submitted.add(key)
            pending[pool.submit(evaluate_candidate, candidate)] = key
            counts['llm_calls_submitted'] += 1

    def drain(wait=False):
        for future, key in list(pending.items()):
            if wait or future.done():
                result = future.result()
                record = result['record']
                counts['llm_cache_hits'] += int(result['cache_hit'])
                counts['llm_inference_attempts'] += int(result['inference_attempted'])
                if result['inference_attempted']:
                    usage_records.append(record)
                annotations[key] = record
                journal.append('llm_judgments.jsonl', record)
                counts['llm_calls_completed'] += 1
                counts['llm_response_' + record['status']] += 1
                if record['status'] == 'OK':
                    counts['llm_' + record['response']['decision']] += 1
                else:
                    errors[record['error_code']] += 1
                del pending[future]

    fatal = None
    try:
        if client is None:
            try:
                client = make_client(policy)
            except ValueError:
                errors['llm_provider_unavailable'] += 1
        if futures is None:
            try:
                api = NHBrokerDemo(enable_demo_orders=False, contract=trade_spec(config),
                                   audit_path=ROOT / 'runtime/b4_private/nh_read_audit.jsonl')
                api.connect()
                futures = MCLReadOnlySource(api.reader(), config, evidence, clock=clock)
            except (ExecutionError, OSError):
                errors['NH_read_connection_failed'] += 1
        # Priority is fixed: the B3 market, then one active binary market per query.
        try:
            candidate = probability.metadata(primary)
            journal.append('metadata.jsonl', candidate)
            enqueue(candidate)
        except (ReadError, ValueError, KeyError, TypeError):
            errors['primary_metadata_unavailable'] += 1
        for query in policy['discovery_queries']:
            try:
                discovery = probability.discover(query)
                journal.append('discovery.jsonl', discovery)
                for candidate in discovery['candidates']:
                    if candidate['market_id'] != primary:
                        journal.append('metadata.jsonl', candidate)
                        enqueue(candidate)
                        break
            except (ReadError, ValueError, KeyError, TypeError):
                errors['discovery_failed'] += 1
        for cycle in range(cycles):
            begin = time.monotonic()
            candidate, events, blockers = None, [], []
            try:
                candidate = probability.metadata(primary)
                if candidate['data_kind'] != 'REAL':
                    raise ValueError('real_metadata_required')
                journal.append('metadata.jsonl', candidate)
                counts['primary_metadata_observations'] += 1
                event, status = probability.probability(candidate)
                journal.append('probability_observations.jsonl', status)
                if event:
                    events.append(event)
                else:
                    blockers.append(status['reason'])
                enqueue(candidate)
            except (ReadError, ValueError, KeyError, TypeError):
                candidate = None
                blockers.append('primary_metadata_unavailable')
            if futures:
                raw, normalized, feed_errors = futures.sample()
                for record in raw:
                    journal.append('market_observations.jsonl', record)
                    counts['raw_' + record['api']] += 1
                events.extend(normalized)
                blockers.extend(feed_errors)
            else:
                blockers.append('NH_read_connection_failed')
            for event in sorted(events, key=lambda e: stamp(e['received_at'])):
                if event.get('data_kind') != 'REAL':
                    raise ValueError('b4_live_rejects_synthetic_or_missing_provenance')
                journal.append('market_events.jsonl', event)
                counts['normalized_' + event['kind']] += 1
                reason = store.ingest(event)
                if reason and reason != 'duplicate_update':
                    blockers.append(reason)
            drain()
            key = digest(semantic_input(candidate, max_description_chars=policy['max_description_chars'])) if candidate else None
            record = annotations.get(key)
            at = clock()
            assessment = assess(store, at, candidate, record, policy, blockers=blockers)
            journal.append('assessments.jsonl', assessment)
            signals.extend([assessment['B3'], assessment['B4']])
            counts['cycles'] += 1
            for variant in ('B3', 'B4'):
                row = assessment[variant]
                counts[variant + '_valid'] += int(row['valid'])
                for reason in row['blocking_reasons']:
                    errors[variant + ':' + reason] += 1
            if cycle % 3 == 0:
                print(json.dumps({'cycle': cycle + 1, 'llm_completed': counts['llm_calls_completed'],
                    'B3_valid': assessment['B3']['valid'], 'B4_valid': assessment['B4']['valid'],
                    'llm_reason': assessment['B4']['llm_reason'], 'orders': 0}), flush=True)
            if cycle + 1 < cycles:
                sleep(max(0, interval - (time.monotonic() - begin)))
        drain(wait=True)  # Completed after the final decision: recorded, never backdated into signals.
    except (Exception, KeyboardInterrupt) as exc:
        fatal = type(exc).__name__
        errors['run_interrupted_' + fatal] += 1
    finally:
        pool.shutdown(wait=True, cancel_futures=False)
        drain(wait=True)
        write_csv(Path(output) / 'signal_log.csv', signals, ['strategy', 'decision_timestamp', 'valid', 'reason'])
        write_json(Path(output) / 'data_quality.json', {'counts': dict(counts), 'errors': dict(errors),
                                                      'store_quality': dict(store.quality)})
        comparison = [{'strategy': variant, 'assessments': counts['cycles'],
            'valid_signal_assessments': counts[variant + '_valid'], 'orders': 0, 'fills': 0,
            'net_pnl': None, 'status': 'OBSERVATIONS_ONLY_NO_TRADING'}
            for variant in ('B3', 'B4')]
        write_csv(Path(output) / 'strategy_comparison.csv', comparison, [])
        manifest.update(ended_at=iso(clock()), counts=dict(counts), errors=dict(errors),
            fatal_error=fatal, status='PARTIAL' if fatal or not counts['llm_response_OK'] else 'OBSERVATION_COMPLETED',
            alpha_evaluation='NOT_VERIFIED', cost_usd=None, cost_status='NOT_REPORTED_BY_CLI',
            llm_completed_after_last_assessment=sum(stamp(r['completed_at']) > stamp(signals[-1]['decision_timestamp'])
                for r in annotations.values()) if signals else len(annotations))
        if policy['provider'] == 'ollama_local':
            manifest.update(cost_usd=0, cost_status='LOCAL_NO_API_FEE_EXCLUDES_ELECTRICITY_HARDWARE',
                            model_digest=policy['model_digest'], daily_budget_timezone='Asia/Seoul')
        manifest['llm_usage'] = {key: sum((r.get('usage') or {}).get(key, 0) for r in usage_records)
                                for key in ('input_tokens', 'output_tokens', 'cached_input_tokens')}
        manifest['llm_mean_latency_ms'] = mean(r['latency_ms'] for r in usage_records) if usage_records else None
        manifest['full_B4_trading_validation'] = 'NOT_VERIFIED_OBSERVATION_ONLY'
        report = [
            '# B4 실제 관측 실행 보고', '',
            '주문 기능 없는 관측 실행이다. LLM의 의미 평가는 예측력·인과관계·수익성의 증거가 아니다.',
            f"- 실행 상태: {manifest['status']}",
            f"- 관측 판단 주기: {counts['cycles']}",
            f"- 실제 NH 정규화 호가: {counts['normalized_quote']}",
            f"- LLM 응답 정상 / 오류: {counts['llm_response_OK']} / {counts['llm_response_ERROR']}",
            f"- B3 / B4 유효 신호 판단: {counts['B3_valid']} / {counts['B4_valid']}",
            '- 주문 / 체결: 0 / 0. 손익: N/A.',
            '- Granger 검정·LLM 후보 재순위·실제 매매성과 검증은 이번 단계의 범위 밖이다.',
            '- 감사 재생은 저장된 B3→B4 필터 판단만 검증하며 전체 시세 백테스트가 아니다.',
            '', '## LLM 응답', '',
        ]
        for r in annotations.values():
            response = r.get('response') or {}
            report.append(f"- 시장 {r['market_id']}: {response.get('decision', r['status'])}; "
                          f"{response.get('mechanism', r.get('error_code', ''))}")
        (Path(output) / 'validation_report.md').write_text('\n'.join(report) + '\n', encoding='utf-8')
        manifest['files_sha256'] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(Path(output).iterdir()) if p.is_file() and p.name != 'run_manifest.json'}
        write_json(Path(output) / 'run_manifest.json', manifest)
    return manifest


def audit_replay(directory, policy):
    """Re-evaluate saved B3 -> B4 gates. This is an audit replay, not a PnL backtest."""
    directory = Path(directory)
    manifest = json.loads((directory / 'run_manifest.json').read_text(encoding='utf-8'))
    if manifest['b4_policy_hash'] != digest(policy):
        raise ValueError('audit_policy_mismatch')
    for name, expected in manifest['files_sha256'].items():
        if Path(name).name != name or hashlib.sha256((directory / name).read_bytes()).hexdigest() != expected:
            raise ValueError('audit_file_hash_mismatch')
    judgments = {}
    path = directory / 'llm_judgments.jsonl'
    if path.exists():
        judgments = {r['record_hash']: r for r in
                     (json.loads(s) for s in path.read_text(encoding='utf-8').splitlines())}
    count = 0
    for line in (directory / 'assessments.jsonl').read_text(encoding='utf-8').splitlines():
        a = json.loads(line)
        record = judgments.get(a['B4']['llm_record_hash'])
        result = b4_decision(a['B3'], a['at'], a['current_metadata'], record, policy)
        if result != a['B4']:
            raise ValueError('audit_B4_decision_mismatch')
        count += 1
    return {'status': 'PASS', 'assessments_replayed': count, 'llm_calls': 0,
            'broker_orders_sent': 0, 'scope': 'SAVED_B3_TO_B4_GATE_ONLY_NOT_FULL_BACKTEST'}
