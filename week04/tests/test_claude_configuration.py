"""모델 설정과 간단 실행 명령의 경계를 외부 접속 없이 검증한다."""
import importlib.util
from pathlib import Path
import sys
from unittest.mock import patch

import pytest
from pydantic import BaseModel, Field, ValidationError

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT/'week04'/'trading'/'Opportunity Engine'))

from llm_bridge.logging import AuditLogger
from week04.trading.llm_decision.anthropic_provider import AnthropicResult
from week04.trading.llm_decision.environment import llm_settings, provider_name
from week04.trading.llm_decision.providers import ConfiguredProvider
from week04 import run


def test_env_quotes_comments_empty_values_and_nh_isolation(tmp_path, monkeypatch):
    env = tmp_path/'settings.env'
    env.write_text('\ufeffANTHROPIC_API_KEY="test-private-key" # note\n'
                   'ANTHROPIC_MODEL=claude-sonnet-5-5 # model\n'
                   'WEEK04_MIN_REWARD_RISK=\nNH_APP_SECRET=nh-private-test\n', encoding='utf-8')
    monkeypatch.setenv('OPENAI_API_KEY', 'other-provider-secret')
    values = llm_settings(env)
    assert values == {'ANTHROPIC_API_KEY': 'test-private-key', 'ANTHROPIC_MODEL': 'claude-sonnet-5-5',
                      'WEEK04_MIN_REWARD_RISK': ''}
    assert provider_name(values) == 'anthropic'


@pytest.mark.parametrize('content', ['ANTHROPIC_API_KEY="unterminated',
                                    'ANTHROPIC_API_KEY=a\nANTHROPIC_API_KEY=b', 'bad line'])
def test_malformed_env_rejected_without_echoing_content(tmp_path, content):
    env = tmp_path/'settings.env'
    env.write_text(content, encoding='utf-8')
    with pytest.raises(ValueError) as caught:
        llm_settings(env)
    assert content not in str(caught.value)


def test_key_only_selects_sonnet_and_records_tokens_with_local_schema_validation(tmp_path):
    class Output(BaseModel):
        reason: str = Field(min_length=3)

    logger = AuditLogger(tmp_path/'audit')
    try:
        provider = ConfiguredProvider(logger, config={'ANTHROPIC_API_KEY': 'test-private-key'})
        assert provider.model_version == 'anthropic:claude-sonnet-5-5'
        value = AnthropicResult({'reason': 'ok!'}, 'claude-sonnet-5-5',
                                {'input_tokens': 100, 'output_tokens': 30}, .2, .0005)
        with patch('week04.trading.llm_decision.anthropic_provider.complete_messages', return_value=value) as send:
            assert provider.complete('test', 'system', {'key_echo': 'test-private-key'}, Output, timeout=2) == {'reason': 'ok!'}
            assert send.call_args.kwargs['timeout'] == 2
            assert send.call_args.kwargs['payload']['key_echo'] != 'test-private-key'
        summary = provider.usage_summary()
        assert summary['input_tokens'] == 100 and summary['output_tokens'] == 30
        assert summary['estimated_cost_usd'] == .0005
        invalid = AnthropicResult({'reason': 'x'}, value.model, value.usage, .2, .0005)
        with patch('week04.trading.llm_decision.anthropic_provider.complete_messages', return_value=invalid):
            with pytest.raises(ValidationError):
                provider.complete('test', 'system', {}, Output)
    finally:
        logger.close()
    for path in (tmp_path/'audit').rglob('*.jsonl'):
        assert 'test-private-key' not in path.read_text(encoding='utf-8')


def test_missing_key_and_invalid_options_stop_before_network(tmp_path):
    logger = AuditLogger(tmp_path/'audit')
    try:
        with patch('urllib.request.build_opener', side_effect=AssertionError('network forbidden')):
            with pytest.raises(ValueError, match='ANTHROPIC_API_KEY'):
                ConfiguredProvider(logger, config={'WEEK04_LLM_PROVIDER': 'anthropic'})
            with pytest.raises(ValueError):
                ConfiguredProvider(logger, config={'ANTHROPIC_API_KEY': 'test', 'ANTHROPIC_EFFORT': 'invalid'})
    finally:
        logger.close()


def test_launcher_defaults_and_explicit_demo_permission():
    paper = run.pipeline_arguments(run.arguments([]))
    assert paper[paper.index('--mode')+1] == 'paper'
    assert paper[paper.index('--duration')+1] == '23400'
    assert '--demo-orders' not in paper and '--warmup' in paper
    assert paper[paper.index('--llm-provider')+1] == 'configured'
    assert '--llm-risk-config' not in paper and '--llm-evidence' not in paper
    demo = run.pipeline_arguments(run.arguments(['--demo-orders']))
    assert demo[demo.index('--mode')+1] == 'demo' and '--demo-orders' in demo
    assert '--use-app-token' not in paper and '--use-app-token' not in demo
    app_demo = run.pipeline_arguments(run.arguments(['--demo-orders', '--use-app-token']))
    assert '--use-app-token' in app_demo and '--demo-orders' in app_demo


def test_launcher_configuration_check_never_connects(tmp_path, capsys):
    env, cfg = tmp_path/'local.env', tmp_path/'config.json'
    env.write_text('ANTHROPIC_API_KEY=\n', encoding='utf-8')
    cfg.write_text('{}', encoding='utf-8')
    with patch('urllib.request.build_opener', side_effect=AssertionError('network forbidden')):
        assert run.main(['--env-file', str(env), '--config', str(cfg), '--check-config']) == 1
    assert '"network_calls": 0' in capsys.readouterr().out
