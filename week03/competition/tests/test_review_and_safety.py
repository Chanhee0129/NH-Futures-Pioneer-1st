"""Advisory LLM reviewer, readiness signature, real-account guards, masking, CLI surface."""
from datetime import datetime, timedelta
from decimal import Decimal
import json
import os
import time

import pytest

from week03.competition import cli, preflight
from week03.competition.common import KST, UTC, demo_only, load_config, mask, sha
from week03.competition.execution.broker import PaperBroker
from week03.competition.execution.machine import TradeMachine
from week03.competition.execution.runner import EventFeed, smoke_signal
from week03.competition.market.contracts import instruments as resolve
from week03.competition.review import llm
from .fakes import Clock, config, instruments, signal


def payload(review_id='r1'):
    return {'review_id': review_id, 'as_of': '2026-11-12T06:30:00+00:00', 'kind': 'SIGNAL_REVIEW',
            'evidence': [{'evidence_id': 'MGC:rsi', 'value': 61.0}, {'evidence_id': 'MGC:ema9', 'value': 4000.1}],
            'event': {'status': 'EVENT_UNVERIFIED'}}


def answer(p, **over):
    base = {'review_id': p['review_id'], 'as_of': p['as_of'],
            'roles': [{'role': r, 'stance': 'NEUTRAL', 'summary': 's', 'evidence_ids': ['MGC:rsi']} for r in ('Indicator', 'Pattern', 'Trend', 'Risk')],
            'hypotheses': [{'statement': 'h', 'falsifier': 'f', 'horizon_minutes': 15}],
            'event_researcher': {'status': 'EVENT_UNVERIFIED', 'note': 'n'},
            'decision_reviewer': {'advice': 'CAUTION', 'confidence': .4, 'rationale': 'r'},
            'support': [{'evidence_id': 'MGC:rsi', 'statement': 's'}], 'contradiction': [], 'unknown': ['u']}
    base.update(over)
    return base


class Transport:
    model_version = 'fake:model'

    def __init__(self, *, delay=0, fail=False, mutate=None):
        self.delay, self.fail, self.mutate, self.calls = delay, fail, mutate or {}, 0

    def complete(self, stage, system, p, model, *, timeout=None):
        self.calls += 1
        time.sleep(self.delay)
        if self.fail:
            raise TimeoutError('provider down')
        return model.model_validate(answer(p, **self.mutate)).model_dump(mode='json')


def wait_rows(reviewer, n=1, seconds=3):
    rows, deadline = [], time.monotonic() + seconds
    while len(rows) < n and time.monotonic() < deadline:
        rows += reviewer.drain()
        time.sleep(.01)
    return rows


def test_review_is_asynchronous_and_never_blocks_the_caller():
    reviewer = llm.Reviewer(config(), Transport(delay=.4))
    started = time.monotonic()
    assert reviewer.submit('k1', payload()) == 'QUEUED'
    assert time.monotonic() - started < .1                              # the order loop does not wait for the model
    assert reviewer.drain() == []
    rows = wait_rows(reviewer)
    assert rows[0]['status'] == 'OK' and rows[0]['mode'] == 'SHADOW' and rows[0]['latency_seconds'] >= .3
    reviewer.close()


def test_duplicate_cache_rate_limit_and_budget():
    cfg = config()
    cfg['llm'].update(min_interval_seconds=60, max_calls=2)
    transport = Transport(delay=.2)
    reviewer = llm.Reviewer(cfg, transport)
    assert reviewer.submit('a', payload('a')) == 'QUEUED'
    assert reviewer.submit('a', payload('a')) == 'DUPLICATE_SUPPRESSED'
    assert reviewer.submit('b', payload('b')) == 'RATE_LIMITED'
    assert reviewer.submit('b', payload('b'), priority=True) == 'QUEUED'      # a trade signal bypasses the interval, not the budget
    wait_rows(reviewer, 2)
    assert reviewer.submit('a', payload('a'), priority=True) == 'CACHED'
    assert reviewer.submit('c', payload('c'), priority=True) == 'CALL_BUDGET_EXHAUSTED'
    assert transport.calls == 2
    reviewer.close()


def test_provider_failure_is_recorded_not_replaced_by_a_fake_answer():
    reviewer = llm.Reviewer(config(), Transport(fail=True))
    reviewer.submit('k', payload())
    row = wait_rows(reviewer)[0]
    assert row['status'] == 'FAILED' and row['review'] is None and row['error_type'] == 'TimeoutError'
    assert llm.Reviewer(config(), None).submit('k', payload()) == 'LLM_UNAVAILABLE'
    reviewer.close()


def test_review_validation_catches_invented_evidence_and_baseless_oppose():
    p = payload()
    assert llm.validate(answer(p), p) == []
    bad = answer(p, support=[{'evidence_id': 'NEWS:fed', 'statement': 'x'}])
    assert 'UNKNOWN_EVIDENCE_ID:NEWS:fed' in llm.validate(bad, p)
    oppose = answer(p, decision_reviewer={'advice': 'OPPOSE', 'confidence': .9, 'rationale': 'no confirmation'})
    assert 'OPPOSE_WITHOUT_CONTRADICTION' in llm.validate(oppose, p)
    claimed = answer(p, event_researcher={'status': 'EVENT_VERIFIED', 'note': 'x'})
    assert 'EVENT_CLAIMED_VERIFIED_WITHOUT_INPUT' in llm.validate(claimed, p)
    assert 'AS_OF_MISMATCH' in llm.validate(answer(p, as_of='2030-01-01T00:00:00+00:00'), p)


def test_review_schema_has_no_order_fields():
    """The model cannot return price, quantity, stop, margin or order identifiers."""
    fields = json.dumps(llm.Review.model_json_schema()).lower()
    for forbidden in ('price', 'quantity', 'stop_', 'margin', 'order_id', 'limit', 'contracts'):
        assert forbidden not in fields


def test_event_feed_failure_leaves_h3_unverified(tmp_path, monkeypatch):
    from week03.competition.research import polymarket

    def boom(*a, **k):
        raise OSError('network down')
    monkeypatch.setattr(polymarket, 'research', boom)
    cfg = config()
    cfg['events']['refresh_seconds'] = 0.01
    feed = EventFeed(cfg, tmp_path, lambda: {})
    time.sleep(.2)
    feed.stop.set()
    assert feed.last['status'] == 'EVENT_API_UNAVAILABLE'
    assert feed.for_root('MGC') == {'status': 'EVENT_UNVERIFIED', 'modifier': None}


# ---- real-account guards and readiness -------------------------------------------------
def test_real_environment_is_refused_everywhere(monkeypatch):
    ok, evidence = preflight.real_path_blocked()
    assert ok and evidence['fixed_host'] == 'https://apidemo.futures.co.kr' and evidence['order_port_real'] == 'REAL_FORBIDDEN'
    monkeypatch.setenv('NH_ENV', 'REAL')
    with pytest.raises(ValueError, match='REAL_FORBIDDEN'):
        demo_only()
    assert cli.main(['recover']) == 2 and cli.main(['health', '--account']) == 2


def test_roundtrip_requires_explicit_order_flag(capsys):
    assert cli.main(['demo', '--roundtrip', 'MGC']) == 2
    assert 'ROUNDTRIP_REQUIRES_DEMO_ORDERS_FLAG' in capsys.readouterr().out


def test_readiness_is_valid_only_for_its_own_day_status_and_config(tmp_path):
    cfg = load_config()
    now = datetime(2026, 11, 12, 15, 0, tzinfo=KST)
    body = {'run_id': 'p', 'status': 'PASS', 'kst_date': '2026-11-12', 'config_hash': sha(cfg), 'tradable_roots': ['MGC']}
    body['signature'] = sha({'body': {k: v for k, v in body.items()}, 'date': '2026-11-12', 'strategy': cfg['strategy_id']})
    path = tmp_path / 'readiness.json'
    path.write_text(json.dumps(body))
    assert preflight.load_signed(cfg, now, path)['status'] == 'PASS'
    with pytest.raises(ValueError, match='READINESS_NOT_SIGNED_FOR_TODAY'):
        preflight.load_signed(cfg, now + timedelta(days=1), path)                 # yesterday's file never authorises today
    tampered = dict(body, tradable_roots=['MGC', 'MCL'])
    path.write_text(json.dumps(tampered))
    with pytest.raises(ValueError, match='READINESS_NOT_SIGNED_FOR_TODAY'):
        preflight.load_signed(cfg, now, path)
    changed = json.loads(json.dumps(cfg))
    changed['risk']['max_contracts'] = 2
    path.write_text(json.dumps(body))
    with pytest.raises(ValueError):
        preflight.load_signed(changed, now, path)                                 # limits changed after preflight
    with pytest.raises(ValueError, match='READINESS_MISSING'):
        preflight.load_signed(cfg, now, tmp_path / 'none.json')


def discovery(symbol='MGCZ26', status='READ_VERIFIED', hours='08:00 ~ 07:00'):
    master = {'code': symbol, 'ExchName': 'FCME', 'yymm': '202612', 'tick': 0.1, 'tick_value': 1, 'multiplier': 10}
    return {'contracts': {'MGC': {'status': status, 'master': master, 'nh_delivery_division': '2',
                                  'expiry': [{'occurs1_sym': symbol, 'occurs1_exp_dt': '20261130', 'occurs1_fst_ntf_dt': '20261130'}],
                                  'hours': {'occurs1_trd_tm_inf': hours}}}}


def test_contract_identity_comes_from_discovery_and_mismatch_blocks():
    cfg = load_config()
    insts, blocks = resolve(discovery(), cfg)
    assert insts['MGC']['symbol'] == 'MGCZ26' and insts['MGC']['delivery'] == 'PHYSICAL' and 'MGC' not in blocks
    assert blocks['MCL'] == ['NH_DISCOVERY_MISSING']                              # absent root is blocked, not guessed
    insts, blocks = resolve(discovery('MGCG27'), cfg)
    assert 'RESOLVED_SYMBOL_MGCG27_DIFFERS_FROM_EXPECTED_MGCZ26' in blocks['MGC']
    _, blocks = resolve(discovery(status='UNVERIFIED'), cfg)
    assert blocks['MGC'][0].startswith('NH_DISCOVERY_UNVERIFIED')
    _, blocks = resolve(discovery(hours='09:00 ~ 15:00'), cfg)
    assert any(b.startswith('TRADING_HOURS_UNVERIFIED') for b in blocks['MGC'])


def test_masking_hides_order_and_account_identifiers():
    row = {'order_id': '123456', 'fill_ids': ['77'], 'nested': [{'ord_no': '9', 'price': 1.5}], 'symbol': 'MGCZ26', 'account': 'A-1'}
    out = mask(row)
    text = json.dumps(out)
    assert '123456' not in text and '"77"' not in text and 'A-1' not in text
    assert out['symbol'] == 'MGCZ26' and out['nested'][0]['price'] == 1.5 and out['order_id'].startswith('masked:')


# ---- paper broker and CLI --------------------------------------------------------------
def test_paper_broker_round_trip_is_labelled_simulated(tmp_path):
    clock = Clock()
    quotes = {'bid': Decimal('4000.0'), 'ask': Decimal('4000.2')}
    book = lambda s, w: {**quotes, 'bid_qty': 3, 'ask_qty': 3, 'at': clock()}
    broker = PaperBroker(book, instruments(), config(), clock=clock)
    m = TradeMachine(broker, tmp_path, config(), instruments(), clock=clock, sleep=lambda s: None, run_id='p')
    m.start()
    assert m.open(signal(), 1) and m.trade['entry_price'] == 4000.2
    quotes.update(bid=Decimal('4001.8'), ask=Decimal('4002.0'))
    t = m.close('TARGET')
    assert t['gross_usd'] == 16.0 and m.data['scope'] == 'PAPER' and broker.is_simulated
    orders = [json.loads(line) for line in (tmp_path / 'orders.jsonl').read_text().splitlines()]
    assert {o['scope'] for o in orders} == {'PAPER'}                              # never reported as an NH DEMO fill


def test_paper_broker_blocks_entries_outside_the_window(tmp_path):
    clock = Clock(datetime(2026, 11, 12, 17, 51, tzinfo=KST).astimezone(UTC))
    book = lambda s, w: {'bid': Decimal('4000.0'), 'ask': Decimal('4000.2'), 'bid_qty': 3, 'ask_qty': 3, 'at': clock()}
    broker = PaperBroker(book, instruments(), config(), clock=clock)
    m = TradeMachine(broker, tmp_path, config(), instruments(), clock=clock, sleep=lambda s: None, run_id='p')
    m.start()
    assert m.open(signal(), 1) is False
    assert 'ENTRY_WINDOW_CLOSED' in m.data['trades'][0]['exit_reason']


def test_smoke_signal_is_labelled_as_a_test_not_a_strategy_signal():
    s = smoke_signal(instruments()['MGC'], {'ask': Decimal('4000.2')}, config())
    assert s['hypothesis'] == 'ROUNDTRIP_TEST' and s['signal_id'].startswith('ROUNDTRIP-TEST-')


def test_cli_exposes_every_documented_command():
    help_text = cli.parser().format_help()
    for command in ('check', 'preflight', 'research', 'backtest', 'paper', 'demo', 'recover', 'report', 'health'):
        assert command in help_text
    args = cli.parser().parse_args(['demo'])
    assert args.demo_orders is False and args.edge_mode == 'VERIFIED_ONLY'       # defaults never send orders
    with pytest.raises(SystemExit):
        cli.parser().parse_args(['demo', '--real'])


def test_state_write_retries_a_transient_windows_sharing_violation(tmp_path, monkeypatch):
    """os.replace can fail for a moment while another process holds the file; that must not end a run."""
    import week03.run as legacy
    from week03.competition import common
    real, calls = legacy.atomic_json, {'n': 0}

    def flaky(path, data):
        calls['n'] += 1
        if calls['n'] <= 3:
            raise PermissionError(5, 'access denied')
        return real(path, data)
    monkeypatch.setattr(legacy, 'atomic_json', flaky)
    common.durable_json(tmp_path / 'state.json', {'a': 1}, delay=0)
    assert calls['n'] == 4 and json.loads((tmp_path / 'state.json').read_text()) == {'a': 1}
    monkeypatch.setattr(legacy, 'atomic_json', lambda path, data: (_ for _ in ()).throw(PermissionError(5, 'locked')))
    with pytest.raises(PermissionError):
        common.durable_json(tmp_path / 'state.json', {'a': 2}, attempts=3, delay=0)      # a persistent failure is not hidden
