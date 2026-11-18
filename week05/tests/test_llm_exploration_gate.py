"""Separate research-exploration gate for UNVALIDATED-edge LLM DEMO runs, and the claude CLI provider.

No NH transport, no real model call: fakes only.
"""
import asyncio
import json
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from week05 import run, run_demo
from week05.llm import engine as llm_engine
from week05.llm.engine import ClaudeCliProvider, ConfiguredProvider, DecisionEngine
from week05.tests.fixtures import *

HEAD = 'a' * 40
WEEK = Path(__file__).resolve().parents[1]


def config(**over):
    c = {'environment': 'DEMO', 'host': 'https://apidemo.futures.co.kr', 'symbol': 'M6BZ26',
         'expiry_date': '2026-12-14', 'enabled': True, 'explicit_demo_approval': True,
         'instrument_verified': True, 'fees_verified': True, 'bar_labels_verified': True,
         'commission_per_side_usd': 1.0, 'edge_evidence_file': None}
    c.update(over); return c


def approval(tmp_path, **over):
    a = {'kind': 'LLM_RESEARCH_EXPLORATION_DEMO', 'approved': True,
         'approved_by_user_statement': 'user typed approval in chat', 'acknowledges_unvalidated_edge': True,
         'symbol': 'M6BZ26', 'max_contracts': 1, 'max_entries': 1,
         'valid_from': (NOW - timedelta(minutes=10)).isoformat(), 'valid_until': (NOW + timedelta(hours=1)).isoformat()}
    a.update(over); p = tmp_path / 'approval.json'; p.write_text(json.dumps(a)); return p


def safety(tmp_path, **over):
    r = {'generated_at': NOW.isoformat(), 'commit': HEAD, 'passed': True, 'failed': 0}
    r.update(over); p = tmp_path / 'safety.json'; p.write_text(json.dumps(r)); return p


def admit(tmp_path, cfg=None, appr=None, saf=None, head=(HEAD, False), now=NOW):
    return run_demo.exploration_admission(cfg or config(), appr or approval(tmp_path), now,
                                          safety_record=saf or safety(tmp_path), git_head=lambda: head)[0]


def test_valid_approval_and_safety_record_admit_without_validated_edge(tmp_path):
    assert run_demo.llm_demo_admission(config()) == ['EDGE_EVIDENCE_MISSING']   # strict path still blocks
    assert admit(tmp_path) == []


def test_missing_or_template_approval_blocks(tmp_path):
    assert 'EXPLORATION_APPROVAL_MISSING' in admit(tmp_path, appr=tmp_path / 'none.json')
    template = WEEK / 'config' / 'llm_exploration_approval.example.json'
    r = admit(tmp_path, appr=template)
    assert 'EXPLORATION_NOT_APPROVED_BY_USER' in r and 'UNVALIDATED_EDGE_NOT_ACKNOWLEDGED' in r


@pytest.mark.parametrize('over,reason', [
    ({'approved_by_user_statement': ''}, 'EXPLORATION_NOT_APPROVED_BY_USER'),
    ({'max_contracts': 2}, 'EXPLORATION_SIZE_NOT_ONE'),
    ({'max_entries': 3}, 'EXPLORATION_SIZE_NOT_ONE'),
    ({'symbol': '6BZ26'}, 'EXPLORATION_SYMBOL_MISMATCH'),
    ({'valid_until': (NOW - timedelta(minutes=1)).isoformat()}, 'EXPLORATION_WINDOW_CLOSED'),
    ({'valid_until': (NOW + timedelta(hours=9)).isoformat()}, 'EXPLORATION_WINDOW_TOO_LONG'),
    ({'kind': 'OTHER'}, 'EXPLORATION_APPROVAL_KIND'),
])
def test_approval_fields_are_enforced(tmp_path, over, reason):
    assert reason in admit(tmp_path, appr=approval(tmp_path, **over))


@pytest.mark.parametrize('saf,head,reason', [
    ({'passed': False, 'failed': 2}, (HEAD, False), 'SAFETY_SUITE_NOT_PASSED'),
    ({}, ('b' * 40, False), 'SAFETY_SUITE_NOT_FOR_RUNNING_CODE'),
    ({}, (HEAD, True), 'SAFETY_SUITE_NOT_FOR_RUNNING_CODE'),
    ({'generated_at': (NOW - timedelta(hours=13)).isoformat()}, (HEAD, False), 'SAFETY_SUITE_STALE'),
])
def test_safety_suite_must_pass_on_running_commit(tmp_path, saf, head, reason):
    assert reason in admit(tmp_path, saf=safety(tmp_path, **saf), head=head)
    assert 'SAFETY_SUITE_MISSING' in admit(tmp_path, saf=tmp_path / 'missing.json')


@pytest.mark.parametrize('over,reason', [
    ({'host': 'https://api.futures.co.kr'}, 'NON_DEMO_BLOCKED'),
    ({'symbol': '6BZ26'}, 'M6B_SYMBOL_REQUIRED'),
    ({'explicit_demo_approval': False}, 'EXPLICIT_DEMO_APPROVAL_REQUIRED'),
    ({'fees_verified': False}, 'FEES_VERIFIED_REQUIRED'),
    ({'commission_per_side_usd': None}, 'ACTUAL_FEE_UNKNOWN'),
    ({'enabled': False}, 'ENABLED_REQUIRED'),
])
def test_exploration_keeps_every_other_demo_gate(tmp_path, over, reason):
    assert reason in admit(tmp_path, cfg=config(**over))


def test_blocked_exploration_never_builds_nh_client(tmp_path):
    client_factory = Mock()
    with pytest.raises(ValueError, match='LLM_EXPLORATION_BLOCKED'):
        asyncio.run(run_demo.run_llm_demo(config(enabled=False), SimpleNamespace(runtime=tmp_path, seconds=1),
                                          event=event(), provider=Provider(), client_factory=client_factory,
                                          exploration_approval=approval(tmp_path), now=NOW,
                                          safety_record=safety(tmp_path), git_head=lambda: (HEAD, False)))
    client_factory.assert_not_called()


def test_admitted_exploration_uses_research_broker_one_entry_and_no_edge(tmp_path, monkeypatch):
    seen = {}

    async def fake_session(*a, **k):
        seen.update(k); return {'entries_today': 0}
    monkeypatch.setattr(run_demo, 'run_session', fake_session)
    client = Mock(); client.authenticate.return_value = 'PASS'
    broker_factory = Mock()
    asyncio.run(run_demo.run_llm_demo(config(), SimpleNamespace(runtime=tmp_path, seconds=1), event=event(),
                                      provider=Provider(), client_factory=lambda *a, **k: client,
                                      broker_factory=broker_factory, exploration_approval=approval(tmp_path),
                                      now=NOW, safety_record=safety(tmp_path), git_head=lambda: (HEAD, False)))
    assert broker_factory.call_args.kwargs == {'research_demo': True, 'explicit_cli_approval': True}
    broker_factory.return_value.write_guard.assert_called_once()
    assert seen['research_demo'] is True and seen['edge'] is None and seen['llm'] is not None
    assert seen['limits'].max_contracts == 1 and seen['limits'].entries_per_day == 1


def test_cli_exploration_flag_requires_llm_demo_orders(capsys):
    with pytest.raises(SystemExit):
        run.main(['--decision-mode', 'llm', '--research-exploration-approval', 'x.json'])
    assert '--demo-orders --decision-mode llm' in capsys.readouterr().err


def test_cli_exploration_blocked_before_nh_with_template(monkeypatch, capsys):
    monkeypatch.setattr(run, 'DemoClient', Mock(side_effect=AssertionError('no NH transport')))
    with pytest.raises(SystemExit):
        run.main(['--demo-orders', '--decision-mode', 'llm', '--research-exploration-approval',
                  str(WEEK / 'config' / 'llm_exploration_approval.example.json')])
    assert 'EXPLORATION_NOT_APPROVED_BY_USER' in capsys.readouterr().err


# --- claude CLI provider ----------------------------------------------------------------
def runner_returning(body, rc=0, seen=None):
    def run_(cmd, **kw):
        if seen is not None: seen.update(cmd=cmd, **kw)
        return SimpleNamespace(returncode=rc, stdout=json.dumps(body), stderr='')
    return run_


def test_claude_cli_provider_returns_structured_output_and_validates(monkeypatch):
    monkeypatch.setenv('CLAUDE_CODE_SESSION_ID', 'host'); monkeypatch.setenv('ANTHROPIC_BASE_URL', 'http://host')
    seen = {}
    p = ClaudeCliProvider('sonnet', runner=runner_returning(
        {'type': 'result', 'subtype': 'success', 'is_error': False, 'structured_output': decision('NO_TRADE')}, seen=seen))
    e = DecisionEngine(p, timeout=5, clock=lambda: NOW)
    value, status = e.decide(packet())
    assert status == 'VALID' and value['action'] == 'NO_TRADE'
    i = seen['cmd'].index('--tools'); assert seen['cmd'][i + 1] == ''
    assert '--json-schema' in seen['cmd'] and '--model' in seen['cmd']
    assert 'CLAUDE_CODE_SESSION_ID' not in seen['env'] and 'ANTHROPIC_BASE_URL' not in seen['env']
    assert json.loads(seen['input'])['event_id'] == packet()['event_id']


def test_claude_cli_auth_failure_is_provider_failure_no_order():
    p = ClaudeCliProvider('sonnet', runner=runner_returning(
        {'type': 'result', 'subtype': 'success', 'is_error': True, 'api_error_status': 401, 'result': 'auth'}))
    assert DecisionEngine(p, timeout=5, clock=lambda: NOW).decide(packet()) == (None, 'LLM_PROVIDER_FAILURE')


def test_configured_provider_selects_claude_cli(monkeypatch):
    monkeypatch.setenv('WEEK05_LLM_PROVIDER', 'claude_cli'); monkeypatch.setenv('CLAUDE_CLI_MODEL', 'sonnet')
    assert isinstance(ConfiguredProvider(), ClaudeCliProvider)
    monkeypatch.delenv('CLAUDE_CLI_MODEL')
    with pytest.raises(ValueError, match='LLM_NOT_CONFIGURED'):
        ConfiguredProvider()


# --- risk in LLM mode: stop works without the model, exploration allows one entry ---------
from dataclasses import replace as _replace
from week05.backtest.costs import Costs
from week05.execution.engine import TradingEngine
from week05.execution.journal import Journal


def _llm_engine(tmp_path, provider, limits=None):
    j = Journal(tmp_path / 'orders.sqlite'); b = Broker()
    e = TradingEngine(b, j, I, Costs(.5, 1, 0), 'LLM_DECISION', DecisionEngine(provider, timeout=.05, clock=lambda: NOW),
                      **({'limits': limits} if limits else {}))
    e.reconcile(NOW); return e, b, j


def test_stop_exit_fires_while_model_is_down(tmp_path):
    e, b, j = _llm_engine(tmp_path, Provider(decision('ENTER_LONG')))
    try:
        assert e.on_decision(event(), [candidate()], quote(), edge(), NOW, packet()) == 'ORDER_ACKNOWLEDGED_NOT_FILLED'
        b.fill(); e.poll(NOW); assert e.state['position'] == 1
        e.llm = DecisionEngine(Provider(failure=RuntimeError('down')), timeout=.05, clock=lambda: NOW)
        crash = _replace(quote(), bid=e.state['stop_price'] - .0002, ask=e.state['stop_price'] - .0001)
        e.manage(crash, NOW)
        assert b.sent[-1]['side'] == 'SHORT' and b.sent[-1]['quantity'] == 1
    finally:
        j.close()


def test_exploration_limits_allow_only_one_entry_per_day(tmp_path):
    e, b, j = _llm_engine(tmp_path, Provider(decision('ENTER_LONG')), limits=run_demo.EXPLORATION_LIMITS)
    try:
        e.on_decision(event(), [candidate()], quote(), edge(), NOW, packet())
        b.fill(); e.poll(NOW); e.exit(quote(), NOW, 'x', 'TEST_EXIT'); b.fill(); e.poll(NOW)
        assert e.state['position'] == 0 and e.state['entries_today'] == 1
        sent = len(b.sent)
        assert e.on_decision(event(), [candidate()], quote(), edge(), NOW, packet()) == 'DAILY_ENTRY_LIMIT'
        assert len(b.sent) == sent
    finally:
        j.close()
