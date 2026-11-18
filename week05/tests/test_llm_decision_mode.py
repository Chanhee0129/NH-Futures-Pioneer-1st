"""LLM_DECISION controls the order path (FakeBroker = synthetic, never an NH DEMO fill).

Covers the 10 required cases plus run.py wiring, the strict NH DEMO gate, model-input
contents (train-only GBP48 stats, synthetic pre-close disclosure) and the GBP48 adapter.
"""
import asyncio
import json
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from week05 import run, run_demo
from week05.backtest.costs import Costs
from week05.execution.engine import TradingEngine
from week05.execution.journal import Journal
from week05.llm.engine import DecisionEngine
from week05.tests.fixtures import *

WEEK = Path(__file__).resolve().parents[1]


@pytest.fixture
def eng(tmp_path):
    j = Journal(tmp_path / 'orders.sqlite'); b = Broker()
    e = TradingEngine(b, j, I, Costs(.5, 1, 0)); e.reconcile(NOW)
    yield e, b, j
    j.close()


def llm(e, provider, timeout=.05):
    e.mode = 'LLM_DECISION'; e.llm = DecisionEngine(provider, timeout=timeout, clock=lambda: NOW)


# 1
def test_01_llm_enter_long_requests_buy(eng):
    e, b, _ = eng; llm(e, Provider(decision('ENTER_LONG')))
    assert e.on_decision(event(), [candidate()], quote(), edge(), NOW, packet()) == 'ORDER_ACKNOWLEDGED_NOT_FILLED'
    assert [o['side'] for o in b.sent] == ['LONG']


# 2
def test_02_llm_enter_short_requests_sell(eng):
    e, b, _ = eng; c = candidate('SHORT', 'reversal')
    llm(e, Provider(decision('ENTER_SHORT', side='SHORT', strategy_type='reversal', reason='REVERSAL_CONFIRMED')))
    assert e.on_decision(event(), [c], quote(), edge(c), NOW, packet(c)) == 'ORDER_ACKNOWLEDGED_NOT_FILLED'
    assert [o['side'] for o in b.sent] == ['SHORT']


# 3
def test_03_llm_no_trade_sends_nothing(eng):
    e, b, _ = eng; llm(e, Provider(decision('NO_TRADE')))
    assert e.on_decision(event(), [candidate()], quote(), edge(), NOW, packet()) == 'NO_TRADE'
    assert b.sent == []


# 4
def test_04_llm_exit_closes_existing_position(eng):
    e, b, _ = eng
    e.on_decision(event(), [candidate()], quote(), edge(), NOW)   # quant entry to create a position
    b.fill(); e.poll(NOW); assert e.state['position'] == 1
    llm(e, Provider(decision('EXIT', reason='THESIS_INVALIDATED')))
    p = packet(); p['portfolio']['position'] = 1
    assert e.on_decision(event(), [], quote(), edge(), NOW, p) == 'ORDER_ACKNOWLEDGED_NOT_FILLED'
    assert b.sent[-1]['side'] == 'SHORT' and b.sent[-1]['quantity'] == 1
    b.fill(price=1.3045); e.poll(NOW)
    assert e.state['position'] == 0


# 5
def test_05_llm_timeout_blocks_new_order(eng):
    e, b, _ = eng; llm(e, Provider(delay=.2), timeout=.03)
    assert e.on_decision(event(), [candidate()], quote(), edge(), NOW, packet()) == 'LLM_TIMEOUT'
    assert b.sent == []


def test_05b_invalid_json_and_provider_failure_block_without_quant_fallback(eng):
    e, b, _ = eng
    llm(e, Provider('{"action": "ENTER_LONG"'))
    assert e.on_decision(event(), [candidate()], quote(), edge(), NOW, packet()) == 'LLM_INVALID_RESPONSE'
    llm(e, Provider(failure=RuntimeError('down')))
    assert e.on_decision(event(), [candidate()], quote(), edge(), NOW, packet()) == 'LLM_PROVIDER_FAILURE'
    assert b.sent == []


# 6
def test_06_risk_rejection_sends_nothing(eng):
    e, b, _ = eng; e.state['day_pnl'] = -75; llm(e, Provider(decision('ENTER_LONG')))
    assert e.on_decision(event(), [candidate()], quote(), edge(), NOW, packet()) == 'DAILY_LOSS_LIMIT'
    assert b.sent == []


def test_06b_model_cannot_invent_direction_or_bypass_edge(eng):
    e, b, _ = eng
    llm(e, Provider(decision('ENTER_SHORT', side='SHORT')))      # no SHORT candidate exists
    assert e.on_decision(event(), [candidate()], quote(), edge(), NOW, packet()) == 'MODEL_DIRECTION_POLICY_BLOCKED'
    llm(e, Provider(decision('ENTER_LONG')))
    assert e.on_decision(event(), [candidate()], quote(), None, NOW, packet()) == 'UNVERIFIED_OR_INSUFFICIENT_EDGE'
    assert b.sent == []


# 7
def test_07_acknowledgement_is_not_a_fill(eng):
    e, b, _ = eng; llm(e, Provider(decision('ENTER_LONG')))
    assert e.on_decision(event(), [candidate()], quote(), edge(), NOW, packet()) == 'ORDER_ACKNOWLEDGED_NOT_FILLED'
    assert e.state['position'] == 0 and e.state['pending']['filled'] == 0
    b.fill(price=1.3041)
    assert e.poll(NOW) == 'ORDER_TERMINAL_RECONCILED'
    assert e.state['position'] == 1 and e.state['entry_price'] == 1.3041


# 8
def test_08_different_llm_decisions_change_orders(tmp_path):
    outcomes = {}
    for action in ('ENTER_LONG', 'NO_TRADE'):
        j = Journal(tmp_path / f'{action}.sqlite'); b = Broker()
        e = TradingEngine(b, j, I, Costs(.5, 1, 0)); e.reconcile(NOW); llm(e, Provider(decision(action)))
        e.on_decision(event(), [candidate()], quote(), edge(), NOW, packet())
        outcomes[action] = [o['side'] for o in b.sent]; j.close()
    assert outcomes == {'ENTER_LONG': ['LONG'], 'NO_TRADE': []}


# 9
def test_09_quant_baseline_never_calls_llm(eng, monkeypatch):
    e, b, _ = eng; e.llm = Mock()
    e.on_decision(event(), [candidate()], quote(), edge(), NOW)
    e.llm.decide.assert_not_called()
    built, started = [], []
    monkeypatch.setattr(run_demo, 'ConfiguredProvider', lambda: built.append(1))
    async def fake_start(ev, config, args):
        started.append(args.decision_mode)
    monkeypatch.setattr(run, 'start', fake_start)
    run.main(['--event-time', '23:59'])          # default decision mode = quant
    assert started == ['quant'] and built == []
    run.main(['--event-time', '23:59', '--decision-mode', 'llm'])
    assert started == ['quant', 'llm'] and built == [1]


# 10
def test_10_no_shadow_execution_path(eng):
    e, b, j = eng
    with pytest.raises(ValueError, match='INVALID_EXECUTION_MODE'):
        TradingEngine(b, j, I, Costs(.5, 1, 0), mode='LLM_SHADOW')
    with pytest.raises(SystemExit):
        run.main(['--decision-mode', 'shadow'])
    for path in [WEEK / 'run.py', WEEK / 'run_demo.py', WEEK / 'execution' / 'engine.py', WEEK / 'llm' / 'engine.py']:
        assert 'SHADOW' not in path.read_text(encoding='utf-8')


def test_llm_input_is_journaled_before_decision(eng):
    e, b, j = eng; llm(e, Provider(decision('NO_TRADE')))
    e.on_decision(event(), [candidate()], quote(), edge(), NOW, packet())
    rows = j.db.execute("select kind,payload from audit order by seq").fetchall()
    kinds = [r[0] for r in rows]
    request = json.loads(rows[kinds.index('LLM_REQUEST')][1])
    assert len(request['packet_sha256']) == 64 and request['packet']['event_id'] == event().event_id
    assert kinds.index('LLM_REQUEST') < kinds.index('LLM_DECISION') < kinds.index('NO_TRADE')


# --- NH DEMO gate (no transport) -------------------------------------------------
def test_llm_demo_gate_blocks_example_config_before_transport():
    config = json.loads((WEEK / 'config' / 'demo.example.json').read_text(encoding='utf-8-sig'))
    reasons = run_demo.llm_demo_admission(config)
    assert 'EDGE_EVIDENCE_MISSING' in reasons and 'EXPLICIT_DEMO_APPROVAL_REQUIRED' in reasons
    client_factory = Mock()
    with pytest.raises(ValueError, match='LLM_DEMO_BLOCKED'):
        asyncio.run(run_demo.run_llm_demo(config, SimpleNamespace(runtime=Path('.'), seconds=1), event=event(),
                                          provider=Provider(), client_factory=client_factory))
    client_factory.assert_not_called()


def test_llm_demo_gate_rejects_research_bypass_and_unvalidated_edge(tmp_path):
    edge_file = tmp_path / 'edge.json'
    edge_file.write_text(json.dumps({'gross_lower_bound_usd': 15, 'independent_events': 24,
                                     'trained_until': '2026-10-01T00:00:00+00:00', 'strategy': 'continuation',
                                     'side': 'LONG', 'holding_minutes': 15, 'validation_passed': False,
                                     'source': 'x', 'synthetic': False}))
    config = {'environment': 'DEMO', 'host': 'https://apidemo.futures.co.kr', 'symbol': 'M6BZ26',
              'expiry_date': '2026-12-14', 'enabled': True, 'explicit_demo_approval': True,
              'instrument_verified': True, 'fees_verified': True, 'bar_labels_verified': True,
              'commission_per_side_usd': 1.0, 'edge_evidence_file': str(edge_file)}
    assert run_demo.research_admission(config) == []          # quant research path would admit
    assert run_demo.llm_demo_admission(config) == ['EDGE_NOT_VALIDATED_OOS']   # LLM path does not


def test_run_cli_llm_demo_blocked_before_any_nh_client(monkeypatch, capsys):
    monkeypatch.setattr(run, 'DemoClient', Mock(side_effect=AssertionError('no NH transport')))
    with pytest.raises(SystemExit):
        run.main(['--demo-orders', '--decision-mode', 'llm', '--carry-pre-close'])
    assert 'EDGE_EVIDENCE_MISSING' in capsys.readouterr().err


# --- model input -----------------------------------------------------------------
def test_train_stats_loader_refuses_validation_or_test(tmp_path):
    good = {'available_at': '2026-11-18T00:00:00+00:00', 'source': 's',
            'existing_rule': {'split': 'train', 'validation_used': False, 'test_used': False, 'rows': []},
            'train_selected_rule': {'split': 'train', 'validation_used': False, 'test_used': False, 'rows': []}}
    p = tmp_path / 's.json'; p.write_text(json.dumps(good))
    assert run_demo.load_train_stats(p)['split'] == 'train'
    bad = json.loads(json.dumps(good)); bad['train_selected_rule']['test_used'] = True
    p.write_text(json.dumps(bad))
    with pytest.raises(ValueError, match='NON_TRAIN'):
        run_demo.load_train_stats(p)


def test_committed_train_stats_are_train_only():
    stats = json.loads((WEEK / 'results' / 'gbp48_train_stats.json').read_text(encoding='utf-8'))
    assert stats['test'] == 'SEALED' and stats['validation_verdict'] == 'NOT_PROVIDED_TO_MODEL'
    text = json.dumps(stats)
    assert 'validation' not in json.dumps(stats['existing_rule']['rows']) and 'event_id' not in text


def test_session_packet_carries_train_stats_and_synthetic_disclosure(tmp_path, monkeypatch):
    seen = []

    class SpyProvider(Provider):
        def complete(self, packet, timeout):
            seen.append(packet); return decision('NO_TRADE')

    class Feed:
        def __init__(self, broker, symbol):
            self.connected = True; self.quote = quote(); self.history_start = None
        def bars(self, *a):
            return [b for b in bars('continuation') if b.start != T - timedelta(minutes=20)]   # one pre gap
        async def run(self, seconds, cb):
            await cb(self, NOW)

    monkeypatch.setattr(run_demo, 'MarketFeed', Feed)
    stats = {'available_at': (T - timedelta(days=1)).isoformat(), 'split': 'train', 'rows': []}
    eng = DecisionEngine(SpyProvider(), timeout=1, clock=lambda: NOW)
    monkeypatch.setattr(run_demo, 'datetime', type('D', (), {'now': staticmethod(lambda tz=None: NOW)}))
    b = Broker()
    asyncio.run(run_demo.run_session(event(), b, I, Costs(.5, 1, 0), 1, tmp_path / 'o.sqlite',
                                     labels_verified=True, paper=True, llm=eng, carry_pre_close=True,
                                     history_stats=stats))
    assert seen, 'model was not called'
    ev = seen[0]['evidence']
    assert ev['historical_train_stats']['split'] == 'train'
    assert ev['pre_window_synthetic']['synthetic_minutes'] >= 1
    assert b.sent == []   # NO_TRADE -> no order


# --- GBP48 adapter -----------------------------------------------------------------
def test_adapter_marks_no_trade_minutes_synthetic_and_never_executable(tmp_path):
    from datetime import datetime, timezone
    from week05.data_massive import gbp48_adapter as ad
    t = datetime(2025, 1, 15, 7, tzinfo=timezone.utc)
    root = tmp_path; (root / '_private' / 'massive' / 'pages').mkdir(parents=True)
    ns = lambda m: int((t + timedelta(minutes=m)).timestamp()) * 10**9
    res = [{'window_start': ns(m), 'open': 1.25, 'high': 1.2501, 'low': 1.2499, 'close': 1.25, 'volume': 3}
           for m in range(-40, 72) if m != -10]
    (root / '_private' / 'massive' / 'pages' / 'a.json').write_text(json.dumps(
        {'url': 'https://api.massive.com/futures/v1/aggs/6BH5?resolution=1min', 'body': {'results': res}}))
    (root / '_private' / 'massive' / 'recovered_6B.json').write_text(json.dumps({
        'e1': {'event_time': t.isoformat(), 'selected': '6BH5', 'status': 'BLOCKED_MISSING_BARS',
               'gap_class': 'NO_TRADE_CONSISTENT', 'gaps_rel': [-10], 'bad_ohlcv_rel': []},
        'e2': {'event_time': t.isoformat(), 'selected': '6BH5', 'status': 'BLOCKED_MISSING_BARS',
               'gap_class': 'UNEXPLAINED', 'gaps_rel': [-10], 'bad_ohlcv_rel': []},
        'e3': {'event_time': t.isoformat(), 'selected': '6BH5', 'status': 'PRICE_WINDOW_COMPLETE',
               'gap_class': 'NONE', 'gaps_rel': [], 'bad_ohlcv_rel': []}}))
    (root / 'event_master.csv').write_text('event_id,event_type,partition\ne1,CPI,train\ne2,CPI,train\ne3,CPI,sealed_test\n')
    events, excluded, prov = ad.load(root)
    assert [g.event.event_id for g in events] == ['e1'] and excluded[0]['event_id'] == 'e2'
    carry = [b for b in events[0].bars if b.synthetic]
    assert len(carry) == 1 and carry[0].volume == 0 and carry[0].source == 'PROVEN_NO_TRADE_CARRY'
    assert all(not b.synthetic for b in ad.executable(events[0].bars))
    with pytest.raises(ValueError, match='SEALED_TEST'):
        ad.load(root, partitions=('sealed_test',))


def test_paper_e2e_cli_routes_to_e2e_runner(monkeypatch):
    seen = []
    async def fake_start(ev, config, args):
        seen.append((args.paper_e2e_test, args.decision_mode, args.demo_orders))
    monkeypatch.setattr(run, 'start', fake_start)
    monkeypatch.setattr(run_demo, 'ConfiguredProvider', Mock(side_effect=AssertionError('no API provider in E2E')))
    run.main(['--event-time', '23:59', '--demo-orders', '--decision-mode', 'llm', '--paper-e2e-test'])
    assert seen == [(True, 'llm', True)]
    with pytest.raises(SystemExit):
        run.main(['--event-time', '23:59', '--paper-e2e-test'])          # needs --demo-orders --decision-mode llm
    bad = {'environment': 'REAL', 'host': 'https://x', 'symbol': '6BZ26', 'expiry_date': 'x'}
    assert run_demo.research_admission(bad)                             # real account / 6B still blocked
