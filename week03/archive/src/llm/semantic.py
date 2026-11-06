"""B4 is a veto on B3, never a replacement signal or a relaxation of hard risk."""
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import time
import yaml
from ..common import ROOT, digest, stamp, iso


def load_policy(path=None):
    path = Path(path or ROOT / 'config/b4.yaml')
    policy = yaml.safe_load(path.read_text(encoding='utf-8'))
    if (policy.get('mode') != 'OBSERVE_ONLY' or policy.get('provider') not in ('codex_exec', 'ollama_local')
            or not isinstance(policy.get('model'), str) or not policy['model'].strip()
            or policy.get('require_immediate_horizon') is not True
            or policy.get('require_low_reverse_causality_risk') is not True):
        raise ValueError('b4_observation_policy_required')
    if policy['provider'] == 'ollama_local':
        from .local_client import validate_local_policy
        validate_local_policy(policy)
    for key, lower, upper in [('timeout_seconds', 5, 120), ('judgment_ttl_seconds', 1, 86400),
                              ('max_calls', 1, 10), ('max_description_chars', 100, 20000)]:
        value = policy.get(key)
        if type(value) is not int or not lower <= value <= upper:
            raise ValueError('invalid_b4_' + key)
    for key in ('prompt_file', 'schema_file'):
        target = (path.parent / policy[key]).resolve()
        if target.parent != path.parent.resolve():
            raise ValueError('b4_policy_file_outside_config')
        policy['_' + key] = target.read_text(encoding='utf-8')
    policy['_schema'] = json.loads(policy['_schema_file'])
    policy['_prompt_hash'] = digest(policy['_prompt_file'])
    policy['_schema_hash'] = digest(policy['_schema'])
    return policy


def semantic_input(candidate, *, max_description_chars=12000):
    """Explicit allowlist: never forward a raw broker/Gamma response or price outcomes."""
    fields = ('market_id', 'event_id', 'question', 'token_id', 'outcome',
              'resolution_criteria', 'source', 'data_kind', 'received_at')
    if any(not candidate.get(k) for k in fields):
        raise ValueError('incomplete_semantic_metadata')
    if candidate['data_kind'] not in ('REAL', 'SYNTHETIC') or candidate['outcome'] != 'Yes':
        raise ValueError('invalid_semantic_provenance_or_outcome')
    if len(candidate['resolution_criteria']) > max_description_chars:
        raise ValueError('semantic_description_too_long_no_silent_truncation')
    if len(candidate['question']) > 1000:
        raise ValueError('semantic_question_too_long')
    stamp(candidate['received_at'])
    market = {k: candidate[k] for k in fields if k != 'received_at'}
    market.update(condition_id=candidate.get('condition_id'),
                  resolution_source=candidate.get('resolution_source'))
    for k in ('active', 'closed', 'accepting_orders'):
        if type(candidate.get(k)) is not bool:
            raise ValueError('semantic_market_status_missing')
        market[k] = candidate[k]
    return {'market': market, 'follower': {
        'symbol': 'MCLZ26', 'description': 'NYMEX Micro WTI crude-oil futures, December 2026, USD per barrel.',
        'horizon_minutes': [1, 3, 5, 10]},
        'scope': 'SEMANTIC_PLAUSIBILITY_ONLY_NOT_STATISTICAL_SCREENING'}


def validate_response(value, policy):
    schema = policy['_schema']
    if not isinstance(value, dict) or set(value) != set(schema['required']):
        raise ValueError('llm_response_schema')
    for key in ('decision', 'horizon_fit', 'reverse_causality_risk'):
        if value[key] not in schema['properties'][key]['enum']:
            raise ValueError('llm_response_enum')
    for key in ('mechanism', 'uncertainty'):
        if not isinstance(value[key], str) or not 1 <= len(value[key].strip()) <= 1600:
            raise ValueError('llm_response_rationale')
    refs = value['evidence_fields']
    allowed = schema['properties']['evidence_fields']['items']['enum']
    if (not isinstance(refs, list) or not 1 <= len(refs) <= len(allowed)
            or any(not isinstance(r, str) or r not in allowed for r in refs)
            or len(set(refs)) != len(refs)):
        raise ValueError('llm_response_evidence')
    if value['decision'] == 'ALLOW' and (
            value['horizon_fit'] != 'IMMEDIATE_1_10M' or value['reverse_causality_risk'] != 'LOW'):
        raise ValueError('llm_inconsistent_allow')
    return value


def annotate(candidate, policy, client, *, clock=lambda: datetime.now(timezone.utc)):
    """Single bounded attempt; failures remain explicit records, not invented judgments."""
    started = clock()
    record = {'market_id': candidate.get('market_id'), 'data_kind': candidate.get('data_kind'),
              'metadata_received_at': candidate.get('received_at'), 'started_at': iso(started),
              'provider': client.provider, 'model': policy['model'],
              'inference_kind': getattr(client, 'inference_kind', 'MOCK'),
              'policy_hash': digest(policy), 'prompt_hash': policy['_prompt_hash'],
              'schema_hash': policy['_schema_hash'], 'status': 'ERROR', 'response': None,
              'usage': None, 'cost_usd': None, 'cost_status': 'NOT_REPORTED_BY_CLI',
              'tool_calls': 0, 'empirical_alpha': 'NOT_VERIFIED'}
    if client.provider == 'ollama_local':
        record.update(cost_usd=0, cost_status='LOCAL_NO_API_FEE_EXCLUDES_ELECTRICITY_HARDWARE')
    begin = time.monotonic()
    try:
        if client.provider != policy['provider']:
            raise ValueError('llm_provider_mismatch')
        payload = semantic_input(candidate, max_description_chars=policy['max_description_chars'])
        if stamp(candidate['received_at']) > stamp(started):
            raise ValueError('metadata_not_yet_available')
        record.update(input=payload, input_hash=digest(payload))
        result = client.infer(payload, policy)
        record.update({k: result.get(k) for k in ('usage', 'cli_version', 'tool_calls')})
        if client.provider == 'ollama_local':
            for key in ('runtime_version', 'model_digest', 'quantization', 'inference_options',
                        'timings_ns', 'cost_usd', 'cost_status'):
                record[key] = result.get(key)
            if record['model_digest'] != policy['model_digest']:
                raise ValueError('llm_model_digest_mismatch')
        record['raw_response'] = result['text']
        if result.get('tool_calls') != 0:
            raise ValueError('llm_tool_use_forbidden')
        record['response'] = validate_response(json.loads(result['text']), policy)
        record['status'] = 'OK'
    except Exception as exc:
        # Never persist arbitrary transport stderr, tokens, user paths, or exception messages.
        code = str(exc) if isinstance(exc, ValueError) and str(exc).startswith(
            ('llm_', 'metadata_', 'semantic_', 'incomplete_', 'invalid_semantic_')) else type(exc).__name__
        record['error_code'] = code[:100]
        record['response'] = None
    record['completed_at'] = iso(clock())
    record['latency_ms'] = round((time.monotonic() - begin) * 1000, 3)
    if stamp(record['completed_at']) < stamp(record['started_at']):
        record.update(status='ERROR', error_code='llm_clock_reversal', response=None)
    record['record_hash'] = digest(record)
    return record


def judgment_reason(record, candidate, policy, at, *, require_primary=True):
    if not candidate:
        return 'llm_current_metadata_missing'
    if require_primary and candidate.get('market_id') != str(policy['primary_market_id']):
        return 'llm_not_B3_primary_market'
    if not record:
        return 'llm_judgment_missing'
    try:
        check = dict(record)
        expected = check.pop('record_hash')
        if digest(check) != expected:
            return 'llm_record_hash_mismatch'
        if record['status'] != 'OK' or record['provider'] != policy['provider']:
            return 'llm_unverified_provider_or_response'
        if policy['provider'] == 'ollama_local' and record.get('model_digest') != policy['model_digest']:
            return 'llm_model_digest_mismatch'
        if candidate['data_kind'] == 'REAL' and record.get('inference_kind') != 'REAL_LLM':
            return 'llm_mock_not_real_inference'
        if (record['policy_hash'] != digest(policy) or record['model'] != policy['model']
                or record['prompt_hash'] != policy['_prompt_hash']
                or record['schema_hash'] != policy['_schema_hash']):
            return 'llm_policy_mismatch'
        if record.get('tool_calls') != 0:
            return 'llm_tool_use_forbidden'
        current = semantic_input(candidate, max_description_chars=policy['max_description_chars'])
        if digest(current) != record['input_hash'] or digest(record['input']) != record['input_hash']:
            return 'llm_market_definition_changed'
        if candidate['data_kind'] != record['data_kind']:
            return 'llm_provenance_mismatch'
        if not (candidate['active'] and not candidate['closed'] and candidate['accepting_orders']):
            return 'llm_market_inactive'
        received, started, completed = (stamp(record[k]) for k in
                                      ('metadata_received_at', 'started_at', 'completed_at'))
        if not received <= started <= completed <= stamp(at) or stamp(candidate['received_at']) > stamp(at):
            return 'llm_not_available_at_decision'
        if (stamp(at) - received).total_seconds() > policy['judgment_ttl_seconds']:
            return 'llm_judgment_stale'
        response = validate_response(record['response'], policy)
        if response['decision'] != 'ALLOW':
            return 'llm_' + response['decision'].lower()
    except (ValueError, KeyError, TypeError):
        return 'llm_invalid_record'
    return None


def b4_decision(b3, at, candidate, record, policy, *, additional_blockers=()):
    """Pure function: B3 is preserved byte-for-byte, and LLM can only veto."""
    if b3.get('strategy') != 'B3' or stamp(b3['decision_timestamp']) != stamp(at):
        raise ValueError('b4_requires_same_time_B3')
    row = deepcopy(b3)
    why = judgment_reason(record, candidate, policy, at)
    blockers = list(dict.fromkeys(x for x in [
        *b3.get('blocking_reasons', []), b3.get('reason'), *additional_blockers, why] if x))
    if not b3.get('valid') and not blockers:
        blockers.append('B3_not_valid')
    row.update(strategy='B4', parent_signal_id=b3['signal_id'], b3_valid=bool(b3['valid']),
               signal_id=digest(['B4', b3['signal_id'], digest(policy)])[:24],
               valid=bool(b3['valid']) and not blockers, blocking_reasons=blockers,
               reason=blockers[0] if blockers else None, llm_reason=why,
               llm_record_hash=record.get('record_hash') if record else None,
               llm_decision=record.get('response', {}).get('decision') if record and record.get('response') else None,
               b4_policy_hash=digest(policy), execution_mode='OBSERVE_ONLY',
               broker_orders_allowed=False)
    return row
