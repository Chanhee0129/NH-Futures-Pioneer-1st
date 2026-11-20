from dataclasses import replace
from datetime import timedelta
import json
from unittest.mock import Mock
import pytest
from week05_old.execution.engine import TradingEngine
from week05_old.execution.journal import Journal
from week05_old.execution.nh import NHBroker
from week05_old.llm.engine import DecisionEngine,validate,context
from week05_old.risk import check_entry,Limits,limit_price
from week05_old.backtest.costs import Costs
from week05_old.tests.fixtures import *


@pytest.fixture
def setup(tmp_path):
    j=Journal(tmp_path/'orders.sqlite');b=Broker();engine=TradingEngine(b,j,I,Costs(.5,1,0))
    engine.reconcile(NOW)
    yield engine,b,j
    j.close()


def enter(engine):return engine.on_decision(event(),[candidate()],quote(),edge(),NOW)

def model(engine,provider):
    engine.mode='LLM_DECISION';engine.llm=DecisionEngine(provider,timeout=.04,clock=lambda:NOW)


def test_15_websocket_disconnect_halts_entries_and_safety_stays(setup):
    e,b,j=setup;e.state['blocked']=True;e.record('WS_DISCONNECTED_ENTRIES_HALTED')
    assert enter(e)=='ORDER_STATE_UNKNOWN' and not b.sent


def test_websocket_disconnect_reauth_and_resubscription_budget(monkeypatch):
    import asyncio
    from week05_old.execution.feed import MarketFeed
    client=Mock();client.token='synthetic';client.call.return_value=({'access_key':'synthetic'}, {'http_status':200})
    client.authenticate.return_value='PASS'
    class FailedSocket:
        async def __aenter__(self):raise ConnectionError('synthetic disconnect')
        async def __aexit__(self,*args):return False
    monkeypatch.setattr('week05_old.execution.feed.websockets.connect',lambda *a,**k:FailedSocket())
    original_sleep=asyncio.sleep
    async def fast_sleep(seconds):await original_sleep(0)
    monkeypatch.setattr('week05_old.execution.feed.asyncio.sleep',fast_sleep)
    feed=MarketFeed(NHBroker(client),I.symbol);seen=[]
    async def callback(feed,now):seen.append(feed.connected)
    asyncio.run(feed.run(1,callback))
    assert feed.failures==3 and feed.quote is None and seen and not any(seen)
    assert client.authenticate.call_count==2

def test_16_token_expiry_refresh_read_only():
    client=Mock();client.call.side_effect=[({}, {'http_status':401}),({'Occurs1':[]},{'http_status':200})]
    client.authenticate.return_value='PASS'
    broker=NHBroker(client);assert broker.query('open-interest',{})[0]=={'Occurs1':[]}
    assert client.authenticate.call_count==1 and client.call.call_count==2

def test_17_order_response_timeout_is_unknown_not_retried(setup):
    e,b,j=setup;b.failure=TimeoutError()
    assert enter(e)=='ORDER_STATE_UNKNOWN'
    assert enter(e)=='ORDER_STATE_UNKNOWN' and len(b.sent)==1

def test_18_unfilled_order_is_cancelled_once(setup):
    e,b,j=setup;enter(e)
    assert e.poll(NOW+timedelta(seconds=11))=='CANCEL_PENDING_CONFIRMATION'
    assert not e.state['position'] and len(b.cancelled)==1
    e.poll(NOW+timedelta(seconds=12));assert len(b.cancelled)==1


def test_unfilled_cancel_terminal_has_no_phantom_position(setup):
    e,b,j=setup;enter(e);e.poll(NOW+timedelta(seconds=11))
    b.order_state={'status':'CANCELLED','filled':0,'remaining':0,'average_price':None}
    assert e.poll(NOW+timedelta(seconds=12))=='ORDER_TERMINAL_RECONCILED'
    assert e.state['position']==0 and e.state['entries_today']==0

def test_19_partial_contract_is_invalid_not_assumed_full(setup):
    e,b,j=setup;enter(e);b.fill(.5)
    assert e.poll(NOW)=='ORDER_STATE_UNKNOWN' and e.state['position']==0

def test_20_duplicate_decision_persistent(setup):
    e,b,j=setup
    assert j.claim('same') and not j.claim('same')
    enter(e);enter(e);assert len(b.sent)==1

def test_21_restart_recovers_fill_during_downtime(tmp_path):
    path=tmp_path/'recovery.sqlite';j=Journal(path);b=Broker();e=TradingEngine(b,j,I,Costs(.5,1,0));e.reconcile(NOW);enter(e)
    j.close();b.fill()
    j2=Journal(path)
    try:
        e2=TradingEngine(b,j2,I,Costs(.5,1,0))
        assert e2.reconcile(NOW)=='ORDER_TERMINAL_RECONCILED'
        assert e2.state['position']==1 and len(b.sent)==1
    finally:j2.close()

def test_22_daily_loss_limit(setup):
    e,b,j=setup;e.state['day_pnl']=-75
    assert enter(e)=='DAILY_LOSS_LIMIT' and not b.sent

def test_23_llm_timeout(setup):
    e,b,j=setup;model(e,Provider(delay=.15))
    assert e.on_decision(event(),[candidate()],quote(),edge(),NOW,packet())=='LLM_TIMEOUT'
    assert not b.sent

def test_24_llm_schema_error(setup):
    e,b,j=setup;model(e,Provider({'action':'ENTER_LONG'}))
    assert e.on_decision(event(),[candidate()],quote(),edge(),NOW,packet())=='LLM_INVALID_RESPONSE' and not b.sent

def test_25_llm_excess_quantity(setup):
    e,b,j=setup;model(e,Provider(decision(quantity=2)))
    assert e.on_decision(event(),[candidate()],quote(),edge(),NOW,packet())=='LLM_INVALID_RESPONSE' and not b.sent

def test_26_live_account_blocked_before_transport():
    client=Mock();b=NHBroker(client,{'environment':'REAL','enabled':True,'explicit_demo_approval':True})
    with pytest.raises(ValueError,match='NON_DEMO'):b.submit(I.symbol,'LONG',1,1.3,'id')
    client.session.post.assert_not_called();client.call.assert_not_called()

def test_27_exit_timeout_never_resubmits(setup):
    e,b,j=setup;enter(e);b.fill();e.poll(NOW);b.failure=TimeoutError()
    assert e.exit(quote(),NOW,'exit1','MODEL_EXIT')=='EXIT_STATE_UNKNOWN'
    e.exit(quote(),NOW,'exit2','MODEL_EXIT');assert len(b.sent)==2

def test_29_llm_action_owns_real_order_route_to_fake_broker(setup):
    e,b,j=setup;model(e,Provider(decision('NO_TRADE')))
    assert e.on_decision(event(),[candidate()],quote(),edge(),NOW,packet())=='NO_TRADE' and not b.sent
    e.llm.provider=Provider(decision())
    assert e.on_decision(event(),[candidate()],quote(),edge(),NOW,packet())=='ORDER_ACKNOWLEDGED_NOT_FILLED'
    assert b.sent[0]['side']=='LONG' and e.state['position']==0

def test_30_llm_failure_never_falls_back_to_quant(setup):
    e,b,j=setup;model(e,Provider(failure=RuntimeError()))
    assert e.on_decision(event(),[candidate()],quote(),edge(),NOW,packet())=='LLM_PROVIDER_FAILURE'
    assert not b.sent

def test_quant_mode_never_calls_llm(setup):
    e,b,j=setup;e.llm=Mock();enter(e);e.llm.decide.assert_not_called()

def test_llm_opposite_direction_blocks_quant_long(setup):
    e,b,j=setup;model(e,Provider(decision('ENTER_SHORT',side='SHORT')))
    assert e.on_decision(event(),[candidate()],quote(),edge(),NOW,packet())=='MODEL_DIRECTION_POLICY_BLOCKED' and not b.sent

def test_validated_short_model_action_submits_short(setup):
    e,b,j=setup;c=candidate('SHORT','reversal');model(e,Provider(decision('ENTER_SHORT',side='SHORT',strategy_type='reversal',reason='REVERSAL_CONFIRMED')))
    assert e.on_decision(event(),[c],quote(),edge(c),NOW,packet(c))=='ORDER_ACKNOWLEDGED_NOT_FILLED'
    assert b.sent[0]['side']=='SHORT'

def test_llm_exit_controls_position(setup):
    e,b,j=setup;enter(e);b.fill();e.poll(NOW)
    model(e,Provider(decision('EXIT',reason='THESIS_INVALIDATED')));p=packet();p['portfolio']['position']=1
    assert e.on_decision(event(),[],quote(),edge(),NOW,p)=='ORDER_ACKNOWLEDGED_NOT_FILLED'
    assert b.sent[-1]['side']=='SHORT'

def test_missing_llm_safety_exits_max_hold(setup):
    e,b,j=setup;enter(e);b.fill();e.poll(NOW);model(e,Provider(failure=TimeoutError()))
    now=NOW+timedelta(minutes=16)
    assert e.on_decision(event(),[],quote(now),None,now,packet())=='ORDER_ACKNOWLEDGED_NOT_FILLED'
    assert b.sent[-1]['side']=='SHORT' and e.llm.provider.calls==0

def test_model_unknown_news_reference_fails():
    with pytest.raises(ValueError,match='UNKNOWN_OR_FUTURE'):validate(decision(evidence_refs=['unknown_news']),packet(),NOW)

def test_model_reason_cannot_invent_news():
    import jsonschema
    with pytest.raises(jsonschema.ValidationError):validate(decision(reason='BoE unexpectedly raised rates'),packet(),NOW)

def test_late_model_response_cannot_trade():
    with pytest.raises(ValueError,match='EXPIRED'):validate(decision(),packet(),NOW+timedelta(seconds=11))


def test_disconnect_during_model_response_has_no_old_quote_fallback(setup):
    e,b,j=setup;model(e,Provider(decision()));b.current_quote=lambda:None
    assert e.on_decision(event(),[candidate()],quote(),edge(),NOW,packet())=='WS_DISCONNECTED_ENTRIES_HALTED'
    assert not b.sent

def test_foreign_position_blocks_ownership(setup):
    e,b,j=setup;b.position=1
    assert e.reconcile(NOW)=='OWNERSHIP_OR_POSITION_MISMATCH';enter(e);assert not b.sent

def test_foreign_pending_order_blocks_ownership(setup):
    e,b,j=setup;b.foreign=True
    assert e.reconcile(NOW)=='OWNERSHIP_OR_POSITION_MISMATCH'

def test_ack_is_not_fill(setup):
    e,b,j=setup;assert enter(e)=='ORDER_ACKNOWLEDGED_NOT_FILLED'
    assert e.state['position']==0 and e.state['entries_today']==0

def test_actual_fill_and_exit_net_reconcile(setup):
    e,b,j=setup;enter(e);b.fill();e.poll(NOW)
    e.exit(quote(),NOW,'exit','TEST_EXIT');b.fill(price=1.3051);e.poll(NOW)
    assert e.state['position']==0 and e.state['day_pnl']==pytest.approx(5.25)

def test_6b_has_no_unconditional_fallback(setup):
    e,b,j=setup;e.instrument=Instrument('6BZ26','6B',.0001,6.25,62500)
    assert enter(e)=='UNVALIDATED_INSTRUMENT_RISK'

def test_stale_book_and_notional_blocks(setup):
    e,b,j=setup
    assert e.on_decision(event(),[candidate()],quote(NOW-timedelta(seconds=4)),edge(),NOW)=='INVALID_OR_STALE_QUOTE'
    e.limits=Limits(max_notional=100)
    assert enter(e)=='NOTIONAL_LIMIT'

def test_tick_rounding():
    q=replace(quote(),ask=1.30411,bid=1.30409)
    assert limit_price(q,'LONG',I)==pytest.approx(1.3043)
    assert limit_price(q,'SHORT',I)==pytest.approx(1.3039)

def test_journal_excludes_concurrent_owner(tmp_path):
    j=Journal(tmp_path/'orders.sqlite')
    try:
        with pytest.raises((RuntimeError,OSError)):Journal(tmp_path/'orders.sqlite')
    finally:j.close()

def test_day_entry_count_survives_restart(setup):
    e,b,j=setup;enter(e);b.fill();e.poll(NOW)
    assert j.load()['entries_today']==1

def test_non_demo_approval_disabled_preflight():
    from week05_old.run_demo import admission
    assert 'EXPLICIT_DEMO_APPROVAL_REQUIRED' in admission({'environment':'DEMO','host':'https://apidemo.futures.co.kr'})
