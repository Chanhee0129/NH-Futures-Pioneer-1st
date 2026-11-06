"""Synthetic failure cases and injected transports; no network, LLM, or orders."""
from copy import deepcopy
from datetime import timedelta
import json
import subprocess
from types import SimpleNamespace
import pytest
from week03.src.common import ROOT, digest, iso, load_config, stamp
from week03.src.llm.semantic import load_policy, semantic_input, annotate, judgment_reason, b4_decision
from week03.src.llm.codex_client import CodexClient
from week03.src.data.b4_observations import candidate_metadata, ProbabilityObservations, MCLReadOnlySource
from week03.src.data.http import ReadError
from week03.src.execution.ledger import ExecutionError
from week03.src.research.b4_observe import run_observation, audit_replay
from week03.src.strategy.signals import decision, VARIANTS
from week03.src.main import main
from week03.tests.test_commodity import ready_mcl

AT = stamp('2026-11-04T00:20:00+00:00')
ALLOW = {'decision': 'ALLOW', 'horizon_fit': 'IMMEDIATE_1_10M',
         'reverse_causality_risk': 'LOW', 'mechanism': 'Synthetic supply-information channel.',
         'uncertainty': 'Plausibility only; no predictive evidence.',
         'evidence_fields': ['market.resolution_criteria']}


def candidate(kind='SYNTHETIC'):
    return {'market_id': '562793', 'event_id': 'test-event', 'token_id': 'test-yes',
            'outcome': 'Yes', 'question': 'Synthetic supply disruption?',
            'resolution_criteria': 'Synthetic definition, not a real event.',
            'received_at': iso(AT-timedelta(seconds=5)), 'active': True,
            'closed': False, 'accepting_orders': True, 'source': 'TEST_FIXTURE', 'data_kind': kind}


class Stub:
    provider = 'codex_exec'
    inference_kind = 'MOCK'

    def __init__(self, response=ALLOW):
        self.response = response

    def infer(self, payload, policy):
        return {'text': json.dumps(self.response), 'usage': {'input_tokens': 1, 'output_tokens': 1},
                'cli_version': 'MOCK', 'tool_calls': 0}


def record(c=None, policy=None, response=ALLOW):
    return annotate(c or candidate(), policy or load_policy(), Stub(response), clock=lambda: AT)


def rehash(r):
    r.pop('record_hash', None)
    r['record_hash'] = digest(r)
    return r


def b3(at=AT):
    return {'strategy': 'B3', 'decision_timestamp': iso(at), 'signal_id': 'synthetic-signal',
            'config_hash': 'fixture', 'valid': True, 'direction': -1, 'reason': None, 'stop_ticks': 12}


def test_B3_functions_config_and_variants_remain_unmodified():
    config = load_config()
    store, at = ready_mcl(config)
    before = decision(store, at, 'B3')
    policy, c = load_policy(), candidate()
    b4_decision(before, at, c, record(), policy)
    assert before == decision(store, at, 'B3')
    assert VARIANTS == ('B0', 'B1', 'B2', 'B3')
    assert digest(config) == '51c3a9ae9383a3596115c6b93af565182e5a8f90e1b0093e4427c53813d2b7bd'


def test_allow_preserves_direction_stop_and_B3_object():
    parent = b3()
    original = deepcopy(parent)
    result = b4_decision(parent, AT, candidate(), record(), load_policy())
    assert result['valid'] and result['direction'] == -1 and result['stop_ticks'] == 12
    assert result['parent_signal_id'] == parent['signal_id'] and result['signal_id'] != parent['signal_id']
    assert parent == original and not result['broker_orders_allowed']


@pytest.mark.parametrize('reason', ['daily_loss_limit', 'emergency_stop', 'stale_probability', 'bar_clock_not_verified'])
def test_LLM_cannot_override_B3_hard_block(reason):
    parent = {**b3(), 'valid': False, 'reason': reason}
    result = b4_decision(parent, AT, candidate(), record(), load_policy())
    assert not result['valid'] and result['reason'] == reason


@pytest.mark.parametrize('response,expected', [
    ({**ALLOW, 'decision': 'BLOCK'}, 'llm_block'),
    ({**ALLOW, 'decision': 'ABSTAIN'}, 'llm_abstain')])
def test_model_veto_and_abstention(response, expected):
    result = b4_decision(b3(), AT, candidate(), record(response=response), load_policy())
    assert not result['valid'] and result['llm_reason'] == expected


def test_missing_and_future_response_never_approve():
    p, c = load_policy(), candidate()
    assert judgment_reason(None, c, p, AT) == 'llm_judgment_missing'
    r = record()
    r['completed_at'] = iso(AT+timedelta(seconds=1))
    rehash(r)
    assert judgment_reason(r, c, p, AT) == 'llm_not_available_at_decision'
    assert judgment_reason(r, c, p, AT+timedelta(seconds=2)) is None


def test_changed_definition_or_outcome_invalidates_cache():
    p, c, r = load_policy(), candidate(), record()
    c['resolution_criteria'] = 'Different resolution criterion.'
    assert judgment_reason(r, c, p, AT) == 'llm_market_definition_changed'
    c = candidate()
    c['outcome'] = 'No'
    assert judgment_reason(r, c, p, AT) == 'llm_invalid_record'


def test_allowed_discovery_candidate_cannot_replace_B3_market():
    p, c = load_policy(), candidate()
    c['market_id'] = 'other-oil-related-market'
    r = record(c)
    assert r['response']['decision'] == 'ALLOW'
    assert judgment_reason(r, c, p, AT) == 'llm_not_B3_primary_market'


def test_raw_collection_survives_invalid_bar_clock_without_promoting_bars():
    class Port:
        enabled = False
        last_received = AT
        def read(self, name, payload):
            assert name in ('market-operations', 'bid-price', 'chart-minute')
            if name == 'market-operations':
                assert payload['prd_cd'] == ''
                return {'nrec': '1', 'Occurs1': [
                    {'occurs1_prd_cd': 'MCL', 'occurs1_trd_tm_inf': '08:00 ~ 07:00'}]}
            if name == 'chart-minute':
                return {'sym': 'MCLZ26', 'exch_cd': 'FCME', 'nrec': '0', 'Occurs1': []}
            return {'sym': 'MCLZ26', 'exch_cd': 'FCME', 'biz_dt': '20261104',
                    'qt_rcv_tm': '092000', 'bid_pric_1': '80.01', 'ask_pric_1': '80.02'}
    source = MCLReadOnlySource(Port(), load_config(), clock=lambda: AT)
    raw, events, errors = source.sample()
    assert len(raw) == 3 and len(events) == 1 and events[0]['kind'] == 'quote'
    assert events[0]['session_open']
    assert errors == ['bar_clock_not_verified']
    assert raw[1]['normalization'] == 'BLOCKED:bar_clock_not_verified'


def test_observed_tool_use_invalidates_model_response():
    class ToolStub(Stub):
        def infer(self, payload, policy):
            return {**super().infer(payload, policy), 'tool_calls': 1}
    r = annotate(candidate(), load_policy(), ToolStub(), clock=lambda: AT)
    assert r['status'] == 'ERROR' and r['error_code'] == 'llm_tool_use_forbidden'


def test_changed_resolution_source_invalidates_semantic_cache():
    c, p = candidate(), load_policy()
    r = record(c)
    c['resolution_source'] = 'different-source'
    assert judgment_reason(r, c, p, AT) == 'llm_market_definition_changed'


def test_closed_market_and_old_judgment_block():
    p, c = load_policy(), candidate()
    c['closed'] = True
    assert judgment_reason(record(c), c, p, AT) == 'llm_market_inactive'
    c = candidate()
    assert judgment_reason(record(), c, p, AT+timedelta(days=2)) == 'llm_judgment_stale'


def test_tamper_policy_model_and_hash_block():
    p, c, r = load_policy(), candidate(), record()
    r['response']['decision'] = 'BLOCK'
    assert judgment_reason(r, c, p, AT) == 'llm_record_hash_mismatch'
    r = record()
    r['model'] = 'different'
    rehash(r)
    assert judgment_reason(r, c, p, AT) == 'llm_policy_mismatch'


@pytest.mark.parametrize('response', [
    {**ALLOW, 'horizon_fit': 'SLOW'},
    {**ALLOW, 'reverse_causality_risk': 'HIGH'},
    {**ALLOW, 'decision': 'BUY'},
    {**ALLOW, 'evidence_fields': ['made_up_news']},
    {**ALLOW, 'trade_quantity': 99},
    {**ALLOW, 'mechanism': ''}])
def test_invalid_model_json_never_becomes_allow(response):
    r = record(response=response)
    assert r['status'] == 'ERROR' and r['response'] is None
    assert judgment_reason(r, candidate(), load_policy(), AT) is not None


def test_mock_cannot_be_labeled_real_inference():
    c = candidate('REAL')
    r = record(c)
    assert r['inference_kind'] == 'MOCK'
    assert judgment_reason(r, c, load_policy(), AT) == 'llm_mock_not_real_inference'


def test_future_metadata_and_clock_reversal_block():
    c = candidate()
    c['received_at'] = iso(AT+timedelta(seconds=1))
    assert record(c)['error_code'] == 'metadata_not_yet_available'
    ticks = iter([AT, AT-timedelta(seconds=1)])
    r = annotate(candidate(), load_policy(), Stub(), clock=lambda: next(ticks))
    assert r['error_code'] == 'llm_clock_reversal'


def test_input_whitelist_drops_prices_credentials_and_future_labels():
    c = {**candidate(), 'account': 'secret', 'access_token': 'secret', 'future_pnl': 10,
         'outcomePrices': '[1,0]', 'position': 1}
    payload = semantic_input(c)
    assert 'secret' not in json.dumps(payload) and 'future_pnl' not in json.dumps(payload)
    c['resolution_criteria'] = 'X'*12001
    with pytest.raises(ValueError, match='too_long'):
        semantic_input(c)


def test_cli_tools_disabled_stdin_no_shell_and_usage_retained():
    calls = []
    def fake(args, **kwargs):
        calls.append((args, kwargs))
        if '--version' in args:
            return SimpleNamespace(stdout='codex-cli TEST', returncode=0)
        stdout = '\n'.join(json.dumps(x) for x in [
            {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': json.dumps(ALLOW)}},
            {'type': 'turn.completed', 'usage': {'input_tokens': 10, 'output_tokens': 5}}])
        return SimpleNamespace(stdout=stdout, returncode=0)
    client = CodexClient(executable='test-codex', run=fake)
    result = client.infer(semantic_input(candidate()), load_policy())
    args, kw = calls[-1]
    assert '--ephemeral' in args and '--ignore-user-config' in args and 'read-only' in args
    assert 'features.shell_tool=false' in args and 'features.apps=false' in args
    assert 'features.multi_agent=false' in args and 'web_search="disabled"' in args
    assert 'shell' not in kw and args[-1] == '-' and 'INPUT:' in kw['input']
    assert result['usage']['input_tokens'] == 10 and result['tool_calls'] == 0


def test_cli_timeout_and_incomplete_response_have_no_retry():
    calls = []
    def timeout(args, **kw):
        calls.append(args)
        if '--version' in args:
            return SimpleNamespace(stdout='TEST')
        raise subprocess.TimeoutExpired(args, 60)
    with pytest.raises(ValueError, match='llm_timeout'):
        CodexClient(executable='test', run=timeout).infer({}, load_policy())
    assert len(calls) == 2


def raw_market():
    return {'id': '562793', 'question': 'Synthetic Senate 2026 control?',
            'description': 'Synthetic explicit settlement definition.', 'conditionId': 'fixture',
            'outcomes': '["Yes","No"]', 'clobTokenIds': '["1","2"]',
            'events': [{'id': '1'}], 'active': True, 'closed': False, 'acceptingOrders': True}


def test_public_metadata_does_not_promote_gamma_prices_to_probability():
    item = candidate_metadata({**raw_market(), 'outcomePrices': '["0.99","0.01"]'}, received_at=AT)
    assert 'midpoint' not in item and 'outcomePrices' not in item


def test_451_opens_circuit_no_repeated_requests_or_proxy():
    class Public:
        calls = 0
        def book(self, item):
            self.calls += 1
            raise ReadError('public_http_451:clob.polymarket.com/book')
    client = Public()
    source = ProbabilityObservations(client, clock=lambda: AT)
    assert source.probability(candidate())[1]['request_sent']
    assert not source.probability(candidate())[1]['request_sent']
    assert client.calls == 1


def test_enabled_broker_rejected_before_collection():
    with pytest.raises(ExecutionError, match='orders_disabled'):
        MCLReadOnlySource(SimpleNamespace(enabled=True), load_config())


def test_CLI_rejects_demo_and_real_mode_before_network(tmp_path):
    assert main(['--enable-demo-orders', 'b4-observe', '--output', str(tmp_path/'none')]) == 2
    assert main(['--mode', 'BROKER_DEMO', 'b4-observe', '--output', str(tmp_path/'none')]) == 2
    assert not (tmp_path/'none').exists()


class FakePublic:
    def metadata(self, market_id):
        c = candidate_metadata(raw_market(), received_at=AT-timedelta(seconds=5))
        return c
    def discover(self, query):
        return {'candidates': [], 'data_kind': 'SYNTHETIC_TEST', 'query': query}
    def probability(self, c):
        return None, {'reason': 'public_http_451:fixture', 'status': 'BLOCKED', 'request_sent': False}


class FakeFeed:
    def sample(self):
        return [], [], ['bar_clock_not_verified']


def test_collector_keeps_blockers_records_LLM_and_audit_replays(tmp_path):
    output = tmp_path/'observed'
    result = run_observation(load_config(), load_policy(), output, cycles=2, interval=2,
        probability=FakePublic(), futures=FakeFeed(), client=Stub(), clock=lambda: AT, sleep=lambda _: None)
    assert result['counts']['cycles'] == 2 and result['counts']['llm_calls_submitted'] == 1
    assert result['counts']['B3_valid'] == result['counts']['B4_valid'] == 0
    assert result['broker_orders_sent'] == 0
    assert audit_replay(output, load_policy())['assessments_replayed'] == 2
    with (output/'llm_judgments.jsonl').open('a') as f:
        f.write('{}')
    with pytest.raises(ValueError, match='file_hash'):
        audit_replay(output, load_policy())


def test_actual_loop_rejects_synthetic_price_events(tmp_path):
    class BadFeed:
        def sample(self):
            return [], [{'received_at': iso(AT), 'data_kind': 'SYNTHETIC'}], []
    result = run_observation(load_config(), load_policy(), tmp_path/'bad', cycles=1, interval=2,
        probability=FakePublic(), futures=BadFeed(), client=Stub(), clock=lambda: AT)
    assert result['status'] == 'PARTIAL' and result['fatal_error'] == 'ValueError'
    assert result['broker_orders_sent'] == 0
