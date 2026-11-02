"""Offline tests only: injected Ollama transport, real saved public metadata, no model calls."""
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import json
import sqlite3
from urllib.request import Request
import pytest
from week03.src.common import ROOT, digest, iso
from week03.src.llm.local_client import LocalClient, NoRedirect, validate_local_policy
from week03.src.llm.local_cache import LocalAnnotationStore
from week03.src.llm.semantic import load_policy, annotate, semantic_input, judgment_reason, b4_decision
from week03.src.research.b4_local_eval import evaluate_saved, audit_saved
from week03.src.research.b4_observe import run_observation, audit_replay
from week03.src.common import load_config
from week03.src.main import main
from week03.tests.test_b4 import candidate, AT, ALLOW, b3, FakePublic, FakeFeed


def policy():
    return load_policy(ROOT / 'config/b4_local.yaml')


class Transport:
    def __init__(self, p, *, mutation=None):
        self.policy, self.calls, self.mutation = p, [], mutation

    def __call__(self, url, body, timeout):
        self.calls.append((url, body, timeout))
        assert url.startswith('http://127.0.0.1:11435/')
        if url.endswith('/api/tags'):
            return {'models': [{'name': self.policy['model'], 'digest': self.policy['model_digest'],
                                'details': {'quantization_level': 'Q4_K_M'}}]}
        if url.endswith('/api/version'):
            return {'version': 'TEST'}
        if url.endswith('/api/show'):
            return {'capabilities': ['completion', 'thinking']}
        assert url.endswith('/api/chat')
        result = {'model': self.policy['model'], 'done': True, 'done_reason': 'stop',
                  'message': {'role': 'assistant', 'content': json.dumps(ALLOW)},
                  'prompt_eval_count': 100, 'eval_count': 30}
        if self.mutation:
            self.mutation(result)
        return result


def client(p=None, **kwargs):
    p = p or policy()
    transport = Transport(p, **kwargs)
    c = LocalClient(transport=transport)
    c.inference_kind = 'MOCK'
    return c, transport


@pytest.mark.parametrize('url', [
    'https://api.example.org', 'http://localhost:11435', 'http://127.0.0.1:11435/remote',
    'http://127.0.0.1:11435?redirect=evil', 'http://user:pass@127.0.0.1:11435',
    'http://0.0.0.0:11435', 'http://[::1]:11435', 'http://127.0.0.1'])
def test_local_endpoint_rejects_remote_ambiguous_hosts_and_credentials(url):
    p = {**policy(), 'base_url': url}
    with pytest.raises(ValueError, match='loopback'):
        validate_local_policy(p)


def test_redirects_cannot_escape_loopback():
    with pytest.raises(ValueError, match='redirect'):
        NoRedirect().redirect_request(Request('http://127.0.0.1:11435'), None, 302, '',
                                      {}, 'https://example.org')


def test_inference_pins_model_bounds_context_and_records_identity():
    p = policy()
    c, t = client(p)
    r = annotate(candidate(), p, c, clock=lambda: AT)
    assert r['status'] == 'OK' and r['model_digest'] == p['model_digest']
    assert r['inference_kind'] == 'MOCK' and r['cost_usd'] == 0
    requests = [body for url, body, _ in t.calls if url.endswith('/api/chat')]
    assert len(requests) == 1
    body = requests[0]
    assert body['think'] is False and body['stream'] is False and 'tools' not in body
    assert body['format'] == p['_schema'] and body['options']['num_predict'] == 512
    assert body['options']['seed'] == 7
    assert len([url for url, _, _ in t.calls if url.endswith('/api/tags')]) == 2


def test_changed_digest_blocks_before_inference():
    p = policy()
    c, t = client({**p, 'model_digest': 'f'*64})
    r = annotate(candidate(), p, c, clock=lambda: AT)
    assert r['error_code'] == 'llm_model_digest_mismatch'
    assert not any(url.endswith('/api/chat') for url, _, _ in t.calls)


def test_tag_change_during_inference_invalidates_response():
    p = policy()
    t = Transport(p)
    reads = 0
    def transport(url, body, timeout):
        nonlocal reads
        result = t(url, body, timeout)
        if url.endswith('/api/tags'):
            reads += 1
            if reads == 2:
                result['models'][0]['digest'] = 'f'*64
        return result
    c = LocalClient(transport=transport)
    r = annotate(candidate(), p, c, clock=lambda: AT)
    assert r['status'] == 'ERROR' and r['error_code'] == 'llm_model_digest_mismatch'


def test_concurrent_duplicate_requests_only_infer_once(tmp_path):
    p = policy()
    c, t = client(p)
    db = tmp_path/'cache.sqlite'
    cache1, cache2 = LocalAnnotationStore(db), LocalAnnotationStore(db)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(cache.evaluate, candidate(), p, c, clock=lambda: AT)
                   for cache in (cache1, cache2)]
        results = [f.result() for f in futures]
    assert sum(r['inference_attempted'] for r in results) == 1
    assert sum(url.endswith('/api/chat') for url, _, _ in t.calls) == 1


@pytest.mark.parametrize('mutation', [
    lambda r: r.update(done=False),
    lambda r: r.update(done_reason='length'),
    lambda r: r.update(model='cloud-model'),
    lambda r: r['message'].update(tool_calls=[{'name': 'trade'}]),
    lambda r: r['message'].update(thinking='unrequested reasoning'),
    lambda r: r['message'].update(content='not JSON'),
    lambda r: r['message'].update(content=json.dumps({**ALLOW, 'reverse_causality_risk': 'HIGH'})),
])
def test_bad_local_responses_fail_closed_without_retry(mutation):
    p = policy()
    c, t = client(p, mutation=mutation)
    r = annotate(candidate(), p, c, clock=lambda: AT)
    assert r['status'] == 'ERROR' and r['response'] is None
    assert len([url for url, _, _ in t.calls if url.endswith('/api/chat')]) == 1
    assert not b4_decision(b3(), AT, candidate(), r, p)['valid']


def test_long_input_rejected_without_silent_truncation():
    p = policy()
    c, t = client(p)
    item = {**candidate(), 'resolution_criteria': 'x'*7000}
    r = annotate(item, p, c, clock=lambda: AT)
    assert r['error_code'] == 'llm_input_exceeds_context_budget'
    assert not any(url.endswith('/api/chat') for url, _, _ in t.calls)


def test_restart_cache_reuses_original_record_and_does_not_renew_timestamp(tmp_path):
    p, item = policy(), candidate()
    c, t = client(p)
    db = tmp_path / 'cache.sqlite'
    first = LocalAnnotationStore(db).evaluate(item, p, c, clock=lambda: AT)
    second = LocalAnnotationStore(db).evaluate(
        {**item, 'received_at': iso(AT)}, p, c, clock=lambda: AT+timedelta(seconds=10))
    assert first['inference_attempted'] and second['cache_hit']
    assert first['record'] == second['record']
    assert sum(url.endswith('/api/chat') for url, _, _ in t.calls) == 1
    assert judgment_reason(second['record'], item, p, AT-timedelta(seconds=1)) is not None


def test_daily_budget_covers_different_definitions_and_survives_restart(tmp_path):
    p = {**policy(), 'daily_max_calls': 1}
    c, t = client(p)
    db = tmp_path / 'cache.sqlite'
    LocalAnnotationStore(db).evaluate(candidate(), p, c, clock=lambda: AT)
    r = LocalAnnotationStore(db).evaluate(
        {**candidate(), 'question': 'Different case?'}, p, c, clock=lambda: AT)
    assert not r['inference_attempted']
    assert r['record']['error_code'] == 'llm_daily_call_budget_exhausted'
    assert sum(url.endswith('/api/chat') for url, _, _ in t.calls) == 1


def test_timeout_consumes_slot_and_does_not_repeat_after_restart(tmp_path):
    p = policy()
    c, _ = client(p)
    def fail(payload, policy):
        raise ValueError('llm_timeout_no_retry')
    c.infer = fail
    db = tmp_path / 'cache.sqlite'
    first = LocalAnnotationStore(db).evaluate(candidate(), p, c, clock=lambda: AT)
    second = LocalAnnotationStore(db).evaluate(candidate(), p, c, clock=lambda: AT)
    assert first['record']['error_code'] == 'llm_timeout_no_retry'
    assert second['record']['error_code'] == 'llm_attempt_already_reserved_today'


def test_cache_expiry_and_prompt_change_require_new_annotations(tmp_path):
    p = policy()
    c, t = client(p)
    cache = LocalAnnotationStore(tmp_path/'cache.sqlite')
    cache.evaluate(candidate(), p, c, clock=lambda: AT)
    later = cache.evaluate(candidate(), p, c, clock=lambda: AT+timedelta(days=2))
    assert not later['cache_hit'] and later['inference_attempted']
    changed = {**p, '_prompt_file': p['_prompt_file']+'\nChanged.'}
    changed['_prompt_hash'] = digest(changed['_prompt_file'])
    result = cache.evaluate(candidate(), changed, c, clock=lambda: AT+timedelta(days=2))
    assert result['inference_attempted'] and not result['cache_hit']


def test_cache_tampering_and_future_cache_never_approve(tmp_path):
    p = policy()
    c, _ = client(p)
    db = tmp_path/'cache.sqlite'
    cache = LocalAnnotationStore(db)
    cache.evaluate(candidate(), p, c, clock=lambda: AT)
    result = cache.evaluate(candidate(), p, c, clock=lambda: AT-timedelta(seconds=1))
    assert result['record']['error_code'] == 'llm_cache_from_future'
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE judgments SET record='{}'")
    result = cache.evaluate(candidate(), p, c, clock=lambda: AT)
    assert result['record']['error_code'] == 'llm_cache_integrity_failed'


def test_local_allow_never_changes_B3_risk_or_orders():
    p = policy()
    c, _ = client(p)
    r = annotate(candidate(), p, c, clock=lambda: AT)
    parent = {**b3(), 'valid': False, 'reason': 'daily_loss_limit'}
    before = deepcopy(parent)
    result = b4_decision(parent, AT, candidate(), r, p)
    assert parent == before and not result['valid']
    assert result['direction'] == parent['direction'] and not result['broker_orders_allowed']


def test_local_observation_uses_persistent_cache_and_replays(tmp_path):
    p = policy()
    c, t = client(p)
    kwargs = dict(cycles=1, interval=2, probability=FakePublic(), futures=FakeFeed(),
                  client=c, clock=lambda: AT, sleep=lambda _: None, cache_path=tmp_path/'cache.sqlite')
    run_observation(load_config(), p, tmp_path/'first', **kwargs)
    r = run_observation(load_config(), p, tmp_path/'second', **kwargs)
    assert r['counts']['llm_cache_hits'] == 1 and r['counts']['llm_inference_attempts'] == 0
    assert r['llm_usage']['input_tokens'] == 0
    assert audit_replay(tmp_path/'second', p)['assessments_replayed'] == 1
    assert r['counts']['B3_valid'] == r['counts']['B4_valid'] == 0


def test_saved_real_metadata_comparison_and_audit_are_explicit_about_mock(tmp_path):
    p = policy()
    c, _ = client(p)
    out = tmp_path/'evaluation'
    r = evaluate_saved(ROOT/'results/b4_observation_20261102', out, p,
                       cache_path=tmp_path/'cache.sqlite', client=c, clock=lambda: AT)
    assert r['status'] == 'PASS' and r['source_cases'] == 3 and r['inference_kind'] == 'MOCK'
    assert not r['reference_is_ground_truth'] and r['broker_orders_sent'] == 0
    assert audit_saved(out, p)['judgments_verified'] == 3
    with (out/'model_comparison.csv').open('a') as f:
        f.write('tamper')
    with pytest.raises(ValueError, match='hash_mismatch'):
        audit_saved(out, p)


@pytest.mark.parametrize('mode', [['--enable-demo-orders'], ['--mode', 'BROKER_DEMO']])
def test_local_cli_rejects_orders_before_reading_files(tmp_path, mode):
    assert main([*mode, 'b4-local-evaluate', '--source', 'missing',
                 '--output', str(tmp_path/'never')]) == 2
    assert not (tmp_path/'never').exists()
