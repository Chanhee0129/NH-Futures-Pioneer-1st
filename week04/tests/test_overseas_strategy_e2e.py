"""Offline regression; none of these tests transmits an NH or Claude request."""
import asyncio
from copy import deepcopy
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from week04.overseas.market_data import raw_start,fa_time,normalize,align,verify_clock,snapshot
from week04.overseas.market import KST,CT,session_date,SOURCE
from week04.overseas.qualification import replay,qualify,require_qualification
from week04.overseas.strategy_events import fred_schedule,event_state,StrategyEvents
from week04.overseas.strategy_execution import exit_reason,verify_review,O1Reconciler
from week04.overseas.strategy_rehearsal import candidate_fixture,run as rehearsal
from week04.overseas.demo_execution import PairExecution,DurableExecution,DemoOrderPort
from week04.overseas.stream import DemoStream
from week03.archive.src.common import digest,stamp
from week04.trading.llm_decision.decision_schema import EvidenceSnapshot,MaterialEvent
from week04.trading.llm_decision.decision_logger import DecisionLogger
from week04.trading.llm_decision.evidence_builder import EvidenceBuilder
from llm_bridge.fixtures import FixtureProvider
from llm_bridge.logging import AuditLogger
from llm_bridge.reversion_validator import MarketGroundedValidator
from llm_bridge.decision_adapter import FinalDecisionAdapter
from opportunity.llm_runtime_context import build_runtime_risk
from opportunity.models import MarketLeg,PairSnapshot
from opportunity.decision_runtime import DecisionCoordinator
from opportunity.decision_providers import MockDecisionProvider
from week04.tests.test_overseas_demo_e2e import Broker,plan,priced

AT=datetime(2026,11,10,18,tzinfo=KST)
CONTRACT={'code':'M2KZ26','comd':'M2K','ExchName':'FCME','tick':.1,'multiplier':5}


def evidence(at=AT):
    e={'status':'VERIFIED_START_KST','verified_at':(at-timedelta(minutes=1)).isoformat(),
       'instruments':{'M2K':{'nh_symbol':'M2KZ26'}}}
    e['evidence_hash']=digest(e);return e


def raw(at=AT,volume='5'):
    return {'occurs1_ref_dt':at.strftime('%Y%m%d'),'occurs1_exch_tm':at.strftime('%H%M%S'),
        'occurs1_glb_biz_dt':session_date(at).strftime('%Y%m%d'),'occurs1_cum_trd_qty':volume,
        **{f'occurs1_{k}_pric':'2800.0' for k in ('open','high','low','close')}}


def body(rows):return {'sym':'M2KZ26','exch_cd':'FCME','nrec':str(len(rows)),'Occurs1':rows}


def test_complete_and_progressing_bars():
    at=AT+timedelta(seconds=65)
    rows,counts=normalize(body([raw(),raw(AT+timedelta(minutes=1))]),CONTRACT,at,evidence())
    assert len(rows)==1 and counts['in_progress']==1
    assert next(iter(rows.values()))['first_seen_at']==at.isoformat()


@pytest.mark.parametrize('volume',['-1','1.5','nan','inf',None])
def test_invalid_volume(volume):
    with pytest.raises(Exception):normalize(body([raw(volume=volume)]),CONTRACT,AT+timedelta(seconds=65),evidence())


def test_zero_volume_not_forward_filled():
    rows,counts=normalize(body([raw(volume='0')]),CONTRACT,AT+timedelta(seconds=65),evidence())
    assert not rows and counts['zero_volume']==1


def test_identical_duplicate_deduplicated_but_revision_rejected():
    rows,counts=normalize(body([raw(),raw()]),CONTRACT,AT+timedelta(seconds=65),evidence())
    assert len(rows)==1 and counts['duplicate']==1
    changed=raw(volume='6')
    with pytest.raises(ValueError,match='REVISION'):
        normalize(body([changed]),CONTRACT,AT+timedelta(seconds=70),evidence(),first_seen=rows)


def test_first_seen_never_backdated_on_duplicate():
    seen={}
    normalize(body([raw()]),CONTRACT,AT+timedelta(seconds=65),evidence(),first_seen=seen)
    rows,_=normalize(body([raw()]),CONTRACT,AT+timedelta(seconds=70),evidence(),first_seen=seen)
    assert next(iter(rows.values()))['first_seen_at']==(AT+timedelta(seconds=65)).isoformat()


@pytest.mark.parametrize('change,reason',[
    (lambda b:b.update(nrec='2'),'INCOMPLETE'),(lambda b:b.update(sym='OTHER'),'IDENTITY'),
    (lambda b:b['Occurs1'][0].update(occurs1_glb_biz_dt='20261109'),'SESSION'),
    (lambda b:b['Occurs1'][0].update(occurs1_close_pric='2800.01'),'TICK'),
    (lambda b:b['Occurs1'][0].update(occurs1_high_pric='2799.0'),'OHLC'),
])
def test_bar_validation(change,reason):
    b=body([raw()]);change(b)
    with pytest.raises(ValueError,match=reason):normalize(b,CONTRACT,AT+timedelta(seconds=65),evidence())


def test_future_bar_blocked():
    with pytest.raises(ValueError,match='FUTURE_BAR'):
        normalize(body([raw(AT+timedelta(minutes=2))]),CONTRACT,AT+timedelta(seconds=65),evidence())


def test_clock_future_and_tampered_evidence():
    with pytest.raises(ValueError,match='CLOCK_PIT'):
        normalize(body([raw()]),CONTRACT,AT+timedelta(seconds=65),evidence(AT+timedelta(hours=1)))
    e=evidence();e['verified_at']=AT.isoformat()
    with pytest.raises(ValueError,match='CLOCK_UNVERIFIED'):
        normalize(body([raw()]),CONTRACT,AT+timedelta(seconds=65),e)


@pytest.mark.parametrize('iso,session',[
    ('2026-11-10T23:59:00+09:00','2026-11-10'),('2026-11-11T00:01:00+09:00','2026-11-10'),
    ('2026-11-10T17:00:00-06:00','2026-11-11'),('2026-07-14T17:00:00-05:00','2026-07-15'),
    ('2026-03-08T17:00:00-05:00','2026-03-09'),('2026-11-01T17:00:00-06:00','2026-11-02')])
def test_dst_and_session_boundary(iso,session):assert session_date(stamp(iso)).isoformat()==session


@pytest.mark.parametrize('iso',['2026-11-10T16:30:00-06:00','2026-11-10T15:20:00-06:00','2026-11-07T10:00:00-06:00'])
def test_cme_breaks(iso):
    with pytest.raises(ValueError):session_date(stamp(iso))


def test_naive_time_rejected():
    with pytest.raises(ValueError):session_date(datetime(2026,11,10,18))


@pytest.mark.parametrize('iso',['2026-07-14T18:00:00+09:00','2026-11-10T18:00:00+09:00','2026-11-11T00:01:00+09:00'])
def test_fa_explicit_korean_and_chicago_fields(iso):
    t=datetime.fromisoformat(iso);ct=t.astimezone(CT)
    r={'ko_trd_dt':t.strftime('%Y%m%d'),'ko_exec_tm':t.strftime('%H%M%S'),
       'ref_dt':ct.strftime('%Y%m%d'),'exch_tm':ct.strftime('%H%M%S'),'biz_dt':session_date(t).strftime('%Y%m%d')}
    assert fa_time(r)==t
    r['exch_tm']='235959'
    with pytest.raises(ValueError):fa_time(r)


def test_alignment_never_fabricates_missing_leg():
    a={};b={}
    for i in (0,1,3):
        t=(AT+timedelta(minutes=i)).isoformat();a[t]={'exchange_session':'2026-11-10'}
    for i in (0,2,3):
        t=(AT+timedelta(minutes=i)).isoformat();b[t]={'exchange_session':'2026-11-10'}
    pairs,q=align(a,b)
    assert len(pairs)==2 and q['missing_a']==q['missing_b']==1 and q['gaps'][0]['seconds']==180


def fred_html(time='7:30 am',updated=False):
    return f'''<input id="rc-vs" value="2026-11-01"><table><tbody>
    <tr><td colspan="2"><span>Tuesday November 10, 2026</span>{'Updated' if updated else ''}</td></tr>
    <tr><td>{time}</td><td><a href="/release?rid=10">Consumer Price Index</a></td></tr>
    </tbody></table>Releases 1 - 1 of 1 All times are US Central Time.'''.encode()


@pytest.mark.parametrize('updated',[False,True])
def test_fred_schedule_is_not_data_availability(updated):
    rows=fred_schedule(fred_html(updated=updated),10,2026,11)
    assert stamp(rows[0]['scheduled_at']).astimezone(KST).hour==22
    assert 'not FRED data availability' in rows[0]['time_basis']


def test_fred_date_only_unknown_not_midnight():
    row=fred_schedule(fred_html('N/A'),10,2026,11)[0]
    row['source_status']='VERIFIED'
    assert row['scheduled_at'] is None and event_state(row,AT)[0]=='UNKNOWN'


def test_fred_truncation_not_no_event():
    with pytest.raises(ValueError,match='TRUNCATED'):fred_schedule(fred_html().replace(b'of 1',b'of 2'),10,2026,11)


@pytest.mark.parametrize('status,scheduled,expected',[
    ('VERIFIED',AT+timedelta(minutes=1),'SCHEDULED'),('VERIFIED',AT,'RELEASED_MISSING'),
    ('SOURCE_UNAVAILABLE',AT,'SOURCE_UNAVAILABLE'),('VERIFIED',None,'UNKNOWN')])
def test_release_states(status,scheduled,expected):
    r={'source_status':status,'scheduled_at':scheduled.isoformat() if scheduled else None,'title':'CPI','event_type':'CPI'}
    assert event_state(r,AT)[0]==expected


def test_future_release_document_never_verified(tmp_path):
    log=DecisionLogger(tmp_path,clock=lambda:(AT+timedelta(minutes=1)).isoformat())
    d=EvidenceBuilder(log).ingest(event_id='cpi',source='BLS_INDICATORS',document_type='NEWS',published_at=AT,
        source_reference='https://www.bls.gov/news.release/cpi.htm',text='Consumer Price Index',relevant_facts=['Consumer Price Index'],
        verified=True,verification_reference='fixture',asset_id='US_RUSSELL_DOW_SPREAD')
    event={'source_status':'VERIFIED','scheduled_at':AT.isoformat(),'event_type':'CPI','title':'Consumer Price Index'}
    assert event_state(event,AT,[d])[0]=='RELEASED_MISSING'
    assert event_state(event,AT+timedelta(minutes=1),[d])[0]=='RELEASED_VERIFIED';log.close()


def test_calendar_semantic_cache_preserves_first_seen(tmp_path):
    current=[AT];log=DecisionLogger(tmp_path/'log',clock=lambda:current[0].isoformat())
    c=StrategyEvents(log,tmp_path/'latest.json',clock=lambda:current[0]);events=[{'title':'CPI','scheduled_at':AT.isoformat()}]
    a=c._record('CPI','https://fred.stlouisfed.org',b'original',events)
    current[0]+=timedelta(seconds=30);b=c._record('CPI','https://fred.stlouisfed.org',b'changed site script',events)
    assert a['first_seen_at']==b['first_seen_at'] and a['document_version']==b['document_version']
    events[0]['scheduled_at']=current[0].isoformat();d=c._record('CPI','https://fred.stlouisfed.org',b'new',events)
    assert d['document_version']==2 and d['first_seen_at']==current[0].isoformat();log.close()


def test_cached_scheduled_snapshot_expires_at_release(tmp_path):
    log=DecisionLogger(tmp_path/'log');c=StrategyEvents(log,tmp_path/'latest.json')
    e=MaterialEvent(asset_id='US_RUSSELL_DOW_SPREAD',event_id='cpi',expected_at=AT+timedelta(seconds=30),
        observed_at=AT,required=True,status='SCHEDULED',evidence_ids=[],source_reference='https://fred.stlouisfed.org')
    s=EvidenceSnapshot(asset_id='US_RUSSELL_DOW_SPREAD',asof=AT,knowledge_cutoff=AT,evidence=[],events=[e],coverage='COMPLETE',missing_sources=[])
    c.snapshots.append(s)
    assert c.select_snapshot(AT+timedelta(seconds=29)) is s
    assert c.select_snapshot(AT+timedelta(seconds=30)) is None;log.close()


def test_zero_independent_executable_episodes_is_unknown():
    q=qualify([],1500,range(10),{'historical_first_availability_verified':False,'historical_bid_ask_available':False})
    assert q['status']=='DATA_INSUFFICIENT' and q['target_first_rate'] is None and q['net_expectancy_usd'] is None


def test_price_episodes_cannot_approve_execution():
    es=[{'outcome':'TARGET','executable':False,'net_usd':None} for _ in range(40)]
    q=qualify(es,2000,range(10),{})
    assert q['status']=='DATA_INSUFFICIENT' and q['independent_executable_episodes']==0


@pytest.mark.parametrize('conflict,expected',[('NONE','FOLLOW_QUANT'),('WEAK','FOLLOW_QUANT'),('UNKNOWN','FOLLOW_QUANT')])
def test_uncertainty_is_not_veto_or_pending(tmp_path,conflict,expected):
    engine,c,now=candidate_fixture();log=AuditLogger(tmp_path,clock=lambda:now.isoformat());p=FixtureProvider(conflict=conflict)
    reviewer=MarketGroundedValidator(p,log,mode='MOCK',risk_policy=build_runtime_risk(engine.config,c,now))
    s=EvidenceSnapshot(asset_id='US_RUSSELL_DOW_SPREAD',asof=now,knowledge_cutoff=c['model']['reference_time'],evidence=[],events=[],coverage='COMPLETE',missing_sources=[])
    result=reviewer.review(c,engine.config,engine.history,s)
    assert result['decision']['action']==expected
    assert {h['hypothesis'] for h in result['event_memo']['hypotheses']}=={'H1','H2','H3'}
    payload=p.calls[0][1];assert not any(k in payload for k in ('candidate','direction','prices','market_card'))
    assert result['assessment']['causal_attribution']=='NOT_ESTABLISHED'
    assert reviewer.review(c,engine.config,engine.history,s)['cache_hit'] and len(p.calls)==2;log.close()


def test_public_material_missing_pending_no_llm(tmp_path):
    engine,c,now=candidate_fixture();log=AuditLogger(tmp_path,clock=lambda:now.isoformat());p=FixtureProvider()
    reviewer=MarketGroundedValidator(p,log,mode='MOCK',risk_policy=build_runtime_risk(engine.config,c,now))
    e=MaterialEvent(asset_id='US_RUSSELL_DOW_SPREAD',event_id='cpi',expected_at=now,observed_at=now,
        required=True,status='RELEASED_MISSING',evidence_ids=[],source_reference='https://www.bls.gov')
    s=EvidenceSnapshot(asset_id='US_RUSSELL_DOW_SPREAD',asof=now,knowledge_cutoff=c['model']['reference_time'],evidence=[],events=[e],coverage='COMPLETE',missing_sources=[])
    result=reviewer.review(c,engine.config,engine.history,s)
    assert result['decision']['action']=='PENDING' and not p.calls
    native=FinalDecisionAdapter.to_native(result,c,now);assert native['decision']=='WAIT'
    assert engine.accept_decision(native,now)['reason']=='llm_wait'
    assert engine.pending_candidate and not engine.armed
    assert engine.advance_time(now+timedelta(seconds=30))['reason']=='candidate_expired';log.close()


@pytest.mark.parametrize('failure',[TimeoutError,ValueError,RuntimeError])
def test_model_errors_fail_closed(tmp_path,failure):
    engine,c,now=candidate_fixture();log=AuditLogger(tmp_path,clock=lambda:now.isoformat())
    def fail(*a):raise failure('fixture')
    p=FixtureProvider(hook=fail);v=MarketGroundedValidator(p,log,mode='MOCK',risk_policy=build_runtime_risk(engine.config,c,now))
    r=v.review(c,engine.config,engine.history)
    assert r['decision'] is None and r['status']=='SYSTEM_UNAVAILABLE';log.close()


def test_hallucinated_source_rejected(tmp_path):
    engine,c,now=candidate_fixture();log=AuditLogger(tmp_path,clock=lambda:now.isoformat())
    def hook(stage,raw,payload):
        if stage=='event_analyst':raw['hypotheses'][0]['supporting_evidence_ids']=['invented']
        return raw
    p=FixtureProvider(hook=hook);v=MarketGroundedValidator(p,log,mode='MOCK',risk_policy=build_runtime_risk(engine.config,c,now))
    assert v.review(c,engine.config,engine.history)['status']=='SYSTEM_UNAVAILABLE';log.close()


def test_synthetic_to_existing_overseas_executor(tmp_path):
    r=rehearsal(tmp_path/'run')
    assert r['action']=='FOLLOW_QUANT' and r['native_decision']=='ENTER' and r['paper_orders']==4
    assert r['paper_reconciliation']['positions']==0 and not r['STRATEGY_E2E_SUCCESS'] and r['nh_order_requests']==0


@pytest.mark.parametrize('delta,reason',[(3600,'max_holding_time'),(8*3600,'session_flatten')])
def test_time_exits_need_no_llm(delta,reason):
    engine,c,now=candidate_fixture()
    assert exit_reason(c,None,engine.config,now,now+timedelta(seconds=delta))==reason


@pytest.mark.parametrize('short',[True,False])
@pytest.mark.parametrize('target',[True,False])
def test_directional_cash_target_stop(short,target):
    engine,c,now=candidate_fixture();c['direction']='SHORT_SPREAD' if short else 'LONG_SPREAD'
    row=engine.latest;qa,qb=[l['quantity'] for l in c['legs']]
    pa,pb=(row.stock.ask,row.index.bid) if short else (row.stock.bid,row.index.ask)
    cash=qa*engine.config.stock.multiplier*pa-qb*engine.config.index.multiplier*pb
    c['frozen_spread']['target_cash_spread']=cash if target else cash+(-100 if short else 100)
    c['frozen_spread']['stop_cash_spread']=cash+(100 if short else -100) if target else cash
    live=PairSnapshot(now,'live_market',SOURCE,row.stock,row.index)
    assert exit_reason(c,live,engine.config,now,now)==('spread_target' if target else 'spread_stop')


@pytest.mark.parametrize('age',[5.01,30])
def test_stale_quote_cannot_trigger_price_exit(age):
    engine,c,now=candidate_fixture();row=engine.latest
    live=PairSnapshot(now,'live_market',SOURCE,row.stock,row.index)
    assert exit_reason(c,live,engine.config,now,now+timedelta(seconds=age)) is None


def test_mock_cannot_mint_strategy_permit():
    _,c,now=candidate_fixture();p=SimpleNamespace(synthetic=True,model_version='mock',approval_contexts={})
    with pytest.raises(ValueError,match='SONNET'):verify_review(c,p,now)


def test_strategy_completion_requires_certificate(tmp_path):
    b=Broker();b.is_simulated=False;b.validate_strategy_permit=lambda p:True
    e=PairExecution(b,DurableExecution(tmp_path/'s.json'),wait_seconds=0)
    p=plan();p['purpose']='STRATEGY';e.start(p);e.enter(priced);e.close(priced)
    assert not e.data['strategy_e2e_success']


def test_o1_dedup_and_rest_disagreement(tmp_path):
    b=Broker();e=PairExecution(b,DurableExecution(tmp_path/'s.json'),wait_seconds=0)
    e.start(plan());e.enter(priced);o=e.data['orders'][0];r=O1Reconciler()
    body={'ord_no':o['order_id'],'exec_no':'900','sym':o['symbol'],'trd_div':'1','ord_qty':str(o['quantity']),
          'ord_sts':'6','exec_qty':str(o['quantity'])}
    r.receive(body,AT,1);r.receive(body,AT,1);assert r.drain(e)
    assert r.counts['duplicate']==1 and o['order_id'] in r.filled_orders
    body['exec_qty']='99';r.receive(body,AT,1);assert not r.drain(e)


def test_o1_other_account_activity_blocks():
    r=O1Reconciler();r.receive({'ord_no':'100','exec_no':'9'},AT,1)
    assert not r.drain(None)


def test_stream_log_redacts_account_fields():
    rows=[];s=DemoStream(SimpleNamespace(),['M2KZ26'],rows.append)
    s.data({'header':{'action_code':'O1'},'body':{'ord_no':'123','account':'PRIVATE','token':'SECRET','exec_qty':'1'}},AT)
    assert 'PRIVATE' not in json.dumps(rows) and 'SECRET' not in json.dumps(rows)


def test_websocket_callback_never_waits_for_llm():
    async def scenario():
        rows=[];s=DemoStream(SimpleNamespace(),['M2KZ26'],rows.append)
        task=asyncio.create_task(asyncio.to_thread(__import__('time').sleep,.1))
        for i in range(100):
            s.data({'header':{'action_code':'FB','action_sym':'M2KZ26'},'body':{'sym':'M2KZ26'}},AT)
            await asyncio.sleep(0)
        assert len(rows)==100 and not task.done();await task
    asyncio.run(scenario())


@pytest.mark.parametrize('env',['REAL','LIVE','production'])
def test_real_order_port_blocked(env):
    with pytest.raises(ValueError):DemoOrderPort(SimpleNamespace(),{},lambda *a:True,enabled=True,environment=env)


def test_verified_new_macro_contradiction_vetoes_native_candidate(tmp_path):
    engine,c,now=candidate_fixture();logger=DecisionLogger(tmp_path/'evidence',clock=lambda:now.isoformat())
    doc=EvidenceBuilder(logger).ingest(event_id='synthetic-fed-release',source='FED_PRESS',document_type='NEWS',
        published_at=now,source_reference='https://www.federalreserve.gov/newsevents/pressreleases/fixture.htm',
        text='Synthetic test: a verified new measure directly benefits small firms relative to large firms.',
        relevant_facts=['a verified new measure directly benefits small firms relative to large firms.'],verified=True,verification_reference='offline fixture',
        asset_id='US_RUSSELL_DOW_SPREAD',synthetic=True)
    def hook(stage,raw,payload):
        if stage!='event_analyst':raw['direction_effect']='UP' if c['direction']=='SHORT_SPREAD' else 'DOWN'
        return raw
    log=AuditLogger(tmp_path/'llm',clock=lambda:now.isoformat());p=FixtureProvider(conflict='STRONG',hook=hook)
    validator=MarketGroundedValidator(p,log,mode='MOCK',risk_policy=build_runtime_risk(engine.config,c,now))
    snap=EvidenceSnapshot(asset_id='US_RUSSELL_DOW_SPREAD',asof=now,knowledge_cutoff=c['model']['reference_time'],
        evidence=[doc],events=[],coverage='COMPLETE',missing_sources=[])
    result=validator.review(c,engine.config,engine.history,snap)
    assert result['decision']['action']=='VETO'
    assert FinalDecisionAdapter.to_native(result,c,now)['decision']=='REJECT'
    log.close();logger.close()


@pytest.mark.parametrize('state',['SCHEDULED','RELEASED_MISSING','NO_RELEVANT_RELEASE','SOURCE_UNAVAILABLE'])
def test_bls_failure_is_not_silently_normalized(tmp_path,state):
    from week04.overseas.strategy_events import RELEASES
    log=DecisionLogger(tmp_path/'log',clock=lambda:AT.isoformat())
    def fetch(url):
        if 'fred' in url:
            if state=='SOURCE_UNAVAILABLE':raise ConnectionError('fixture')
            from urllib.parse import urlparse,parse_qs
            rid=int(parse_qs(urlparse(url).query)['rid'][0]);r=fred_html().replace(b'rid=10',f'rid={rid}'.encode())
            if state=='RELEASED_MISSING':r=r.replace(b'7:30 am',b'12:00 am')
            if state=='NO_RELEVANT_RELEASE':r=r.replace(b'Tuesday November 10',b'Wednesday November 11')
            return r,url
        if url.endswith('calendar.htm'):return b'<a href="/newsevents/2026-november.htm">November 2026</a>',url
        return b'''<div id="article" class="cal-nojs">November 2026<div class="panel-body"><div class="row">
        <div class="col-xs-2">3:00 p.m.</div><div class="col-xs-7">Speech Waller</div><div class="col-xs-3">11</div>
        </div></div></div>''',url
    c=StrategyEvents(log,tmp_path/'latest.json',fetch=fetch,clock=lambda:AT)
    c.collector.results=[{'source':s,'status':'COMPLETE','checked_at':AT.isoformat()} for s in ('FED_PRESS','FED_SPEECHES')]
    c.collector.results.append({'source':'BLS_INDICATORS','status':'FAILED','http_status':403})
    snap=EvidenceSnapshot(asset_id='US_RUSSELL_DOW_SPREAD',asof=AT,knowledge_cutoff=AT,evidence=[],events=[],coverage='INCOMPLETE',missing_sources=['BLS_INDICATORS'])
    with patch.object(c.collector,'poll_once',return_value=snap):result=c.poll_once()
    assert result.coverage==('COMPLETE' if state in ('SCHEDULED','NO_RELEVANT_RELEASE') else 'INCOMPLETE')
    assert c.summary()['news_sources'][-1]['http_status']==403
    if state!='SOURCE_UNAVAILABLE':assert state in {e['state'] for e in c.summary()['events']}
    log.close()
