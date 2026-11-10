"""Strategy permit, contemporaneous replay and native worker failure paths."""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
import threading
import time

import pytest

from week04.tests.test_overseas_strategy_e2e import AT,CONTRACT,raw,body,evidence,candidate_fixture
from week04.overseas.market_data import verify_clock,normalize
from week04.overseas.market import KST,CT,SOURCE,session_date
from week04.overseas.quote_replay import run as quote_replay
from week04.overseas.qualification import qualify,require_qualification,replay
from week04.overseas.strategy_execution import StrategyRisk,StrategyPaperBroker,verify_review
from week04.overseas.demo_risk import SmokeRisk
from week03.archive.src.common import digest,stamp
from opportunity.models import PairSnapshot,MarketLeg
from opportunity.decision_runtime import DecisionCoordinator
from opportunity.decision_providers import MockDecisionProvider
from opportunity.engine import OpportunityEngine


def calibration_records():
    records=[]
    for minute in range(3):
        start=AT+timedelta(minutes=minute)
        for sec,vol in ((10,1),(40,3),(65,3),(70,3)):
            at=start+timedelta(seconds=sec)
            records.append({'api':'chart-minute','symbol':'M2KZ26','received_at':at.isoformat(),'raw':body([raw(start,str(vol))])})
        at=start+timedelta(seconds=30);ct=at.astimezone(CT)
        records.append({'api':'FA','symbol':'M2KZ26','received_at':at.isoformat(),
            'raw':{'ko_trd_dt':at.strftime('%Y%m%d'),'ko_exec_tm':at.strftime('%H%M%S'),
            'ref_dt':ct.strftime('%Y%m%d'),'exch_tm':ct.strftime('%H%M%S'),
            'biz_dt':session_date(at).strftime('%Y%m%d'),'last_pric':'2800.0'}})
    return records


def test_empirical_calibration_accepts_lagged_last_label():
    r=verify_clock(calibration_records(),{'M2K':CONTRACT},AT+timedelta(minutes=5))
    assert r['status']=='VERIFIED_START_KST'
    assert r['instruments']['M2K']['delayed_or_no_trade_latest_labels']==6


@pytest.mark.parametrize('fault',['no_fa','fa_mismatch','revision','future','no_mutation'])
def test_calibration_requires_independent_stabilized_and_fa_evidence(fault):
    rows=calibration_records()
    if fault=='no_fa':rows=[r for r in rows if r['api']!='FA']
    if fault=='fa_mismatch':rows[-1]['raw']['exch_tm']='235959'
    if fault=='revision':rows[3]['raw']['Occurs1'][0]['occurs1_cum_trd_qty']='4'
    if fault=='future':rows[0]['raw']=body([raw(AT+timedelta(minutes=1))])
    if fault=='no_mutation':
        for r in rows:
            if r['api']=='chart-minute':r['raw']['Occurs1'][0]['occurs1_cum_trd_qty']='3'
    assert verify_clock(rows,{'M2K':CONTRACT},AT+timedelta(minutes=5))['status']=='NOT_VERIFIED'


def test_empty_calibration_cannot_approve():
    with pytest.raises(ValueError):verify_clock([],{},AT)


def quote_records():
    engine,c,now=candidate_fixture();records=[]
    for row in engine.history:
        at=row.stock.bar_end+timedelta(seconds=3)
        legs=[MarketLeg(l.symbol,l.bar_end,l.close,l.volume,l.bid,l.ask,l.bid_qty,l.ask_qty,at) for l in (row.stock,row.index)]
        live=PairSnapshot(at,'live_market',SOURCE,*legs)
        records.append({**live.to_dict(),'account_fx':{'source':'NH_DEMO_ACCOUNT_REFERENCE_FX','usdkrw':1355.7,'verified_at':at.isoformat()},
            'market_provenance':{'clock_evidence_hash':'fixture-clock',
            'bars':{l.symbol:{'bar_end':l.bar_end.isoformat(),'first_seen_at':at.isoformat(),
                 'received_at':at.isoformat(),'completed':True} for l in legs}},
            'cost_metadata':{'source':'https://www.futures.co.kr/content/Getcontent.do?content=3000167',
                'verified_at':at.isoformat(),'fees':{i.symbol:i.fee_per_contract for i in (engine.config.stock,engine.config.index)}}})
    cfg=replace(engine.config,naver=replace(engine.config.stock,expiry_date='2026-12-18',contract_month='2026-12'),
        index=replace(engine.config.index,expiry_date='2026-12-18',contract_month='2026-12'))
    return records,cfg,stamp(records[-1]['observed_at'])


def test_quote_replay_uses_archived_provenance_and_never_claims_enough_samples():
    rows,cfg,now=quote_records();r=quote_replay(rows,cfg,now)
    assert r['quality']['historical_first_availability_verified']
    assert r['quality']['historical_costs_verified'] and r['qualification']['status']=='DATA_INSUFFICIENT'
    assert r['nh_orders']==0


@pytest.mark.parametrize('missing',['market_provenance','cost_metadata','account_fx'])
def test_replay_does_not_infer_pit_or_costs(missing):
    rows,cfg,now=quote_records();rows[0].pop(missing)
    r=quote_replay(rows,cfg,now)
    assert r['qualification']['status']=='DATA_INSUFFICIENT'
    assert {'market_provenance':'HISTORICAL_PIT_UNVERIFIED','cost_metadata':'HISTORICAL_COSTS_UNVERIFIED',
            'account_fx':'HISTORICAL_FX_UNVERIFIED'}[missing] in r['qualification']['blockers']


@pytest.mark.parametrize('fault',['future','unsorted','uncompleted','wrong_source','asymmetric'])
def test_replay_rejects_unusable_market_rows(fault):
    rows,cfg,now=quote_records()
    if fault=='future':now-=timedelta(seconds=1)
    if fault=='unsorted':rows=list(reversed(rows))
    if fault=='uncompleted':rows[-1]['observed_at']=rows[-1]['naver']['bar_end']
    if fault=='wrong_source':rows[0]['source']='fabricated'
    if fault=='asymmetric':rows[0]['index']['bar_end']=(stamp(rows[0]['index']['bar_end'])-timedelta(minutes=1)).isoformat()
    with pytest.raises(ValueError):quote_replay(rows,cfg,now)


def test_walk_forward_prefix_invariant():
    rows,cfg,now=quote_records();prefix=rows[:65]
    a=quote_replay(prefix,cfg,now);b=quote_replay(rows,cfg,now)
    assert a['observations']==b['observations'][:len(a['observations'])]
    assert a['observations']


def test_unobserved_quote_interval_censors_replay_episode():
    rows,cfg,now=quote_records();last=deepcopy(rows[-1]);at=now+timedelta(seconds=6)
    last['observed_at']=at.isoformat()
    for key in ('naver','index'):last[key]['quote_time']=at.isoformat()
    r=quote_replay(rows+[last],cfg,at)
    assert any(e['outcome']=='CENSORED_GAP' for e in r['episodes'])
    assert r['qualification']['independent_executable_episodes']==0


def approved_fixture():
    engine,c,now=candidate_fixture();c=deepcopy(c)
    c['data_kind']='live_market';c['source']=SOURCE;c['llm_decision']={'decision_id':'actual-provider-fixture'}
    p=SimpleNamespace(synthetic=False,model_version='anthropic:claude-sonnet-5-5:russell-dow-v1',
        approval_contexts={c['candidate_id']:{'original':deepcopy(c),'response':{'decision':'ENTER','decision_id':'actual-provider-fixture'}}})
    return engine,c,now,p


@pytest.mark.parametrize('field,value',[('direction','LONG_SPREAD'),('legs',[]),('sizing',{}),('risk_plan',{})])
def test_approval_binds_native_economics(field,value):
    e,c,now,p=approved_fixture()
    if field=='direction':value='LONG_SPREAD' if c[field]=='SHORT_SPREAD' else 'SHORT_SPREAD'
    c[field]=value
    with pytest.raises(ValueError,match='CHANGED'):verify_review(c,p,now)


@pytest.mark.parametrize('seconds',[30,31,90])
def test_approved_candidate_ttl_cannot_restart(seconds):
    _,c,now,p=approved_fixture()
    with pytest.raises(ValueError,match='TTL'):verify_review(c,p,now+timedelta(seconds=seconds))


def test_actual_model_name_does_not_replace_response_binding():
    _,c,now,p=approved_fixture();p.approval_contexts={}
    with pytest.raises(ValueError,match='APPROVAL'):verify_review(c,p,now)


@pytest.mark.parametrize('age,skew',[(6,0),(0,3)])
def test_native_final_check_rejects_old_or_skewed_quotes(age,skew):
    engine,c,now=candidate_fixture();r=engine.latest
    stock=replace(r.stock,quote_time=now-timedelta(seconds=age+skew))
    index=replace(r.index,quote_time=now-timedelta(seconds=age))
    row=PairSnapshot(now,'live_market',SOURCE,stock,index)
    assert not engine._trade_evaluation(c,row,now)['ready']


def test_final_strategy_check_occurs_after_account_reads():
    calls=[];risk=StrategyRisk.__new__(StrategyRisk);risk.closing=False
    risk.client=SimpleNamespace(clock=lambda:AT);risk.plan={'legs':[{'symbol':'M2KZ26','side':'BUY','quantity':2}]}
    risk.initial_plan_hash=digest(risk.plan);risk.fresh_row=lambda q:('fresh',q)
    risk.gate=lambda row,at:calls.append((row,at))
    req={'symbol':'M2KZ26','side':'BUY','quantity':2};quotes={'proof':'last books'}
    def parent(self,request,closing):
        calls.append('account complete');self.final_entry_check(request,quotes,None)
        return {'approved':True}
    with patch.object(SmokeRisk,'authorize',parent):assert risk.authorize(req,False)['approved']
    assert calls==['account complete',(('fresh',quotes),AT)]


@pytest.mark.parametrize('mutate',['plan','side','quantity','symbol'])
def test_plan_and_order_request_cannot_change_after_approval(mutate):
    risk=StrategyRisk.__new__(StrategyRisk);risk.plan={'legs':[{'symbol':'M2KZ26','side':'BUY','quantity':2}]}
    risk.initial_plan_hash=digest(risk.plan);req={'symbol':'M2KZ26','side':'BUY','quantity':2}
    if mutate=='plan':risk.plan['legs'][0]['quantity']=3
    else:req[mutate]={'side':'SELL','quantity':3,'symbol':'MYMZ26'}[mutate]
    with pytest.raises(ValueError,match='CHANGED'):risk.final_entry_check(req,{},None)


def test_paper_does_not_skip_strategy_final_check():
    risk=SimpleNamespace(client=SimpleNamespace(clock=lambda:AT),books=lambda:{},
        final_entry_check=lambda *a:(_ for _ in ()).throw(ValueError('blocked')))
    broker=StrategyPaperBroker(risk)
    with pytest.raises(ValueError,match='blocked'):broker._place_checked({'symbol':'M2KZ26'})
    assert broker.wire_requests==0 and not broker.orders


def test_native_owner_loop_blocks_late_llm_without_blocking_feed():
    engine,c,now=candidate_fixture();started=threading.Event();release=threading.Event();current=[now]
    provider=MockDecisionProvider('ENTER',clock=lambda:current[0]);original=provider.review
    def review(request):started.set();release.wait(2);return original(request)
    provider.review=review;submitted=[]
    execution=SimpleNamespace(simulation=True,submit_reviewed=lambda *a,**kw:submitted.append(a))
    coordinator=DecisionCoordinator(engine.config,engine,execution,provider,clock=lambda:current[0])
    try:
        assert coordinator.capture({'status':'candidate','candidate':c});assert started.wait(1)
        for _ in range(10):engine.refresh_quotes(engine.latest)
        current[0]+=timedelta(seconds=31);release.set()
        deadline=time.monotonic()+2;events=[]
        while not events and time.monotonic()<deadline:
            time.sleep(.005);events=coordinator.poll()
        assert not submitted and coordinator.summary()['responses_blocked']==1
    finally:release.set();coordinator.close(2)


def qualified_report(cfg,now):
    episodes=[{'outcome':'TARGET','net_usd':10+i%3,'executable':True} for i in range(30)]
    quality={'historical_first_availability_verified':True,'historical_bid_ask_available':True,'historical_costs_verified':True,'historical_fx_verified':True}
    r={'created_at':now.isoformat(),'data_cutoff':now.isoformat(),'config_hash':digest(cfg.to_dict()),
       'mode':'ARCHIVED_LIVE_QUOTE_REPLAY_NO_ORDERS','episodes':episodes,'oos_bars':1200,'exchange_sessions':5,'quality':quality,
       'qualification':qualify(episodes,1200,range(5),quality)}
    r['report_hash']=digest(r);return r


@pytest.mark.parametrize('fault',['hash','future','old','config','prices_only','losses','missing_costs'])
def test_qualification_fail_closed(fault):
    e,c,now=candidate_fixture();r=qualified_report(e.config,now)
    if fault=='hash':r['report_hash']='bad'
    else:
        if fault=='future':r['created_at']=(now+timedelta(seconds=1)).isoformat()
        if fault=='old':r['data_cutoff']=(now-timedelta(days=2)).isoformat()
        if fault=='config':r['config_hash']='different model'
        if fault=='prices_only':r['mode']='HISTORICAL_PRICE_RESEARCH_NO_ORDERS'
        if fault=='losses':r['episodes'][0]['net_usd']=-1000
        if fault=='missing_costs':r['quality']['historical_costs_verified']=False
        r.pop('report_hash');r['report_hash']=digest(r)
    with pytest.raises(ValueError):require_qualification(r,e.config,now)


def test_qualification_requires_positive_net_edge():
    e,c,now=candidate_fixture();r=qualified_report(e.config,now)
    assert require_qualification(r,e.config,now)
    q=qualify([{'outcome':'STOP','executable':True,'net_usd':-1}]*30,1200,range(5),r['quality'])
    assert q['status']=='DATA_INSUFFICIENT' and 'NET_EDGE_NOT_ESTABLISHED' in q['blockers']


def test_strategy_recovery_cannot_resume_entry():
    from week04.overseas.strategy_execution import StrategyRecoveryRisk
    r=StrategyRecoveryRisk.__new__(StrategyRecoveryRisk);r.client=SimpleNamespace(clock=lambda:AT)
    with pytest.raises(ValueError,match='RECOVERY_CANNOT_ENTER'):r.authorize({},False)
    with pytest.raises(ValueError,match='RECOVERY_CANNOT_ENTER'):r.price_request({},False)
    assert r._window(True)[0]==AT


@pytest.mark.parametrize('margin',['0','-10','NaN'])
def test_strategy_rejects_invalid_current_margin(tmp_path,margin):
    from week03.archive.src.execution.ledger import ExecutionError
    e,c,now,p=approved_fixture();discovery={'at':now.isoformat(),'contracts':{}}
    for root,i in (('M2K',e.config.stock),('MYM',e.config.index)):
        discovery['contracts'][root]={'status':'READ_VERIFIED','master':{'code':i.symbol,'comd':root,'tick':i.tick_size,'multiplier':i.multiplier},
            'hours':{'occurs1_trd_tm_inf':'08:00 ~ 07:00'},'expiry':[{'occurs1_sym':i.symbol,'occurs1_exp_dt':'20261218','occurs1_fst_ntf_dt':'20261218'}]}
    costs={'verified_at':now.isoformat(),'micro_fee_per_side_usd':2,
        'margins':{r:{'apl_dt':'20261110','ctr_mrgn_amt':margin} for r in ('M2K','MYM')}}
    client=SimpleNamespace(clock=lambda:now,authentication={'demo_scope_confirmed':True})
    risk=StrategyRisk(client,discovery,costs,tmp_path/'KILL',e.config,c,p,{},None)
    risk.books=lambda:{l.symbol:{'bid':Decimal(str(l.bid)),'ask':Decimal(str(l.ask)),'bid_qty':50,'ask_qty':50,'at':now} for l in (e.latest.stock,e.latest.index)}
    risk.gate=lambda *a:({'round_trip_cost':12},50)
    with patch('week04.overseas.strategy_execution.account_snapshot',return_value={'positions':[],'pending':[],'deposit':{'ref_exrt':'1355.7','ord_psb_amt':'1000000'}}):
        with pytest.raises(ExecutionError if margin=='NaN' else ValueError):risk.prepare('test')


@pytest.mark.parametrize('failure',['none','partial','reject_second','timeout','cancel_race'])
def test_strategy_worker_uses_existing_execution_and_reconciles(tmp_path,failure):
    from week04.overseas.strategy_execution import StrategyExecutionController
    from week04.tests.test_overseas_demo_e2e import Broker,plan,priced
    from week04.overseas.demo_execution import positions,PairExecution
    engine,c,now=candidate_fixture();b=Broker();b.is_simulated=True;b.wire_requests=b.wire_acks=0
    if failure!='none':setattr(b,failure,True)
    if failure=='cancel_race':b.partial=True
    class Risk:
        def __init__(self,*a):self.contracts={}
        def prepare(self,eid):
            p=plan();p.update(purpose='STRATEGY',candidate_id=c['candidate_id'],oos_report_hash='fixture');return p
        def validate_plan(self,p):return True
        def price_request(self,leg,closing):return priced(leg,closing)
    rec=SimpleNamespace(emit=lambda *a:None);client=SimpleNamespace(clock=lambda:now)
    ctl=StrategyExecutionController(engine.config,engine,None,None,{'report_hash':'fixture'},{},client,tmp_path,tmp_path/'KILL',rec)
    ctl.jobs.put(c)
    with patch('week04.overseas.strategy_execution.StrategyRisk',Risk), \
         patch('week04.overseas.demo_risk.public_costs',return_value={}), \
         patch('week04.overseas.strategy_execution.StrategyPaperBroker',return_value=b), \
         patch('week04.overseas.strategy_execution.exit_reason',return_value='spread_target'):
        # Waits are bounded; filled fixtures return immediately. Partial fixtures
        # use the existing cancellation and exact-quantity recovery implementation.
        with patch('week04.overseas.strategy_execution.PairExecution',side_effect=lambda port,store,**kw:PairExecution(port,store,wait_seconds=0,**kw)):
            ctl._execute()
    ctl.poll(now)
    assert not positions(b.snapshot()['positions']) and not b.snapshot()['pending']
    assert ctl.results[0]['state']=='RECONCILED' and not ctl.results[0]['STRATEGY_E2E_SUCCESS']
    assert b.calls<=4
