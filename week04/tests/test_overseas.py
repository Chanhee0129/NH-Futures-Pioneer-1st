"""Overseas integration tests. All prices, documents and fills here are synthetic."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime,timedelta,timezone
import json
from math import floor,ceil
from pathlib import Path
from unittest.mock import Mock
import pytest

from week04.overseas.api import ReadClient,OverseasError
from week04.overseas.market import (session_date,operational_window,make_config,parse_book,
    pair_rows,seed,gate_diagnostics,verified_fees,KST,SOURCE)
from week04.overseas.evidence import USMacroCollector,ASSET
from week04.overseas.provider import IndexScopedTransport
from week04.overseas.run import BlockedPaperSession,UnavailableProvider
from opportunity.engine import OpportunityEngine
from opportunity.models import MarketLeg,PairSnapshot
from opportunity.synthetic import demo_snapshots
from opportunity.execution import PairExecutor
from opportunity.execution_rehearsal import RehearsalBroker
from opportunity.llm_runtime_context import build_runtime_risk
from llm_bridge.logging import AuditLogger
from llm_bridge.fixtures import FixtureProvider
from llm_bridge.reversion_validator import MarketGroundedValidator
from llm_bridge.decision_adapter import FinalDecisionAdapter
from week04.trading.llm_decision.assets import candidate_identity
from week04.trading.llm_decision.decision_schema import EvidenceSnapshot
from week04.trading.llm_decision.evidence_builder import EvidenceBuilder

AT=datetime(2026,11,10,17,tzinfo=KST)


def metadata():
    return {'usdkrw':1355.7,'contracts':{
        'MNQ':{'code':'MNQZ26','name':'Micro E-mini Nasdaq-100','multiplier':2,'tick':.25,'expiry':'2026-12-18'},
        'MES':{'code':'MESZ26','name':'Micro E-mini S&P 500','multiplier':5,'tick':.25,'expiry':'2026-12-18'}}}


def configured():
    return make_config(metadata(),fees={r:{'usd_per_side':1,'source':'SYNTHETIC_TEST_ONLY'} for r in ('MES','MNQ')})


def synthetic_pair():
    cfg=configured();engine=OpportunityEngine(cfg)
    for original in demo_snapshots():
        stamp=original.stock.bar_end+timedelta(days=1,hours=7)
        now=stamp+timedelta(seconds=1)
        legs=[]
        for instrument,price in ((cfg.stock,original.stock.close/25),(cfg.index,original.index.close*16)):
            legs.append(MarketLeg(instrument.symbol,stamp,round(price*4)/4,100,
                (floor(price*4)-1)/4,(ceil(price*4)+1)/4,50,50,now))
        row=PairSnapshot(now,'synthetic','overseas_test_fixture',*legs)
        result=engine.update(row)
        if result['status']=='candidate':return engine,result['candidate'],now
    raise AssertionError('Synthetic test trajectory produced no valid candidate')


@pytest.mark.parametrize('stamp,day',[
    ('2026-11-10T08:01:00+09:00','2026-11-10'),
    ('2026-11-11T02:00:00+09:00','2026-11-10'),
    ('2026-07-07T07:01:00+09:00','2026-07-07'),
    ('2026-07-08T02:00:00+09:00','2026-07-07')])
def test_exchange_session_dst_and_midnight(stamp,day):
    assert session_date(datetime.fromisoformat(stamp)).isoformat()==day


@pytest.mark.parametrize('stamp',[
    '2026-11-10T07:30:00+09:00','2026-11-14T10:00:00+09:00',
    '2026-11-11T06:20:00+09:00','2026-11-09T07:30:00+09:00'])
def test_maintenance_weekend_and_equity_halt(stamp):
    with pytest.raises(ValueError):session_date(datetime.fromisoformat(stamp))


@pytest.mark.parametrize('stamp',['2026-11-11T02:00:00+09:00','2026-11-10T23:00:00+09:00'])
def test_unattended_overnight_forbidden(stamp):
    with pytest.raises(ValueError):operational_window(datetime.fromisoformat(stamp),'2026-11-10')


def book(at=AT):
    return {'sym':'MESZ26','exch_cd':'CME','biz_dt':session_date(at).strftime('%Y%m%d'),
        'qt_rcv_tm':at.strftime('%H%M%S'),'bid_pric_1':'7580','ask_pric_1':'7580.25','bid_qty_1':'5','ask_qty_1':'4'}


def test_quote_uses_exchange_day_at_kst_midnight():
    at=datetime(2026,11,11,2,tzinfo=KST)
    parsed=parse_book(book(at),'MESZ26',at,'2026-11-10')
    assert parsed['quote_time']==at


@pytest.mark.parametrize('change',[
    {'sym':'MNQZ26'},{'biz_dt':'20261109'},{'qt_rcv_tm':'165954'},
    {'qt_rcv_tm':'170001'},{'bid_pric_1':'7580.25'},
    {'ask_pric_1':'7580.3'},{'bid_qty_1':'-1'}])
def test_bad_quotes_fail_closed(change):
    with pytest.raises(Exception):parse_book({**book(),**change},'MESZ26',AT,'2026-11-10')


def test_unchanged_krw_cap_and_unknown_fee():
    cfg=make_config(metadata())
    assert cfg.stock.multiplier==2 and cfg.index.multiplier==5
    assert cfg.max_gross_notional*1355.7==pytest.approx(100000000)
    assert cfg.index.max_contracts==1 and cfg.stock.max_contracts==30
    assert cfg.candidate_ttl_seconds==30 and cfg.max_quote_age_seconds==5 and cfg.max_quote_skew_seconds==2
    assert cfg.stock.fee_per_contract is None
    legs=[MarketLeg('MNQZ26',AT,28000,10,27999.75,28000.25,10,10,AT),
          MarketLeg('MESZ26',AT,7600,10,7599.75,7600.25,10,10,AT)]
    report=gate_diagnostics(cfg,PairSnapshot(AT,'synthetic','fixture',*legs),1355.7)
    assert set(report['reasons'])=={'MINIMUM_PAIR_EXCEEDS_UNCHANGED_KRW_CAP','ACCOUNT_COMMISSIONS_UNVERIFIED'}


def test_seed_requires_complete_current_session_without_old_quotes():
    engine,candidate,now=synthetic_pair()
    records=[]
    for row in engine.history[:-1]:
        legs=[MarketLeg(x.symbol,x.bar_end,x.close,x.volume) for x in (row.stock,row.index)]
        records.append(PairSnapshot(now,'recorded_market',SOURCE,*legs))
    fresh=OpportunityEngine(engine.config)
    result=seed(fresh,records,now,'2026-11-10')
    assert result['calibration']['ready']
    with pytest.raises(ValueError):seed(fresh,records,now,'2026-11-10')
    with pytest.raises(ValueError):seed(OpportunityEngine(engine.config),records[:60],now,'2026-11-10')
    with pytest.raises(ValueError):seed(OpportunityEngine(engine.config),records,now,'2026-11-09')


def client(tmp_path,body):
    path=tmp_path/'config.yaml'
    path.write_text('paper:\n  overseas:\n    app_key: TEST_PRIVATE_KEY\n    app_secret: TEST_PRIVATE_SECRET\n',encoding='utf-8')
    audit=[]
    wire=Mock(return_value=(200,body))
    c=ReadClient(credentials_path=path,wire=wire,audit=audit.append)
    c.sleep=lambda _:None;c._token='TEST_PRIVATE_TOKEN'
    return c,wire,audit


@pytest.mark.parametrize('zero',['0','0000','00000'])
def test_padded_empty_account_snapshot(tmp_path,zero):
    c,_,_=client(tmp_path,{'nrec':zero,'nxt_key':''})
    assert c.positions()==[]


@pytest.mark.parametrize('name',['order','cancel','domestic/order','https://real.example/order'])
def test_order_endpoints_never_reachable(tmp_path,name):
    c,wire,_=client(tmp_path,{})
    with pytest.raises(OverseasError):c.read(name,{})
    wire.assert_not_called()


def test_secret_free_failure_audit(tmp_path):
    c,_,audit=client(tmp_path,{'errorCode':'TEST_PRIVATE_KEY','message':'TEST_PRIVATE_SECRET','account':'PRIVATE_ACCOUNT'})
    with pytest.raises(OverseasError):c.read('deposit',{})
    assert all(s not in json.dumps(audit) for s in ('TEST_PRIVATE_SECRET','TEST_PRIVATE_KEY','TEST_PRIVATE_TOKEN','PRIVATE_ACCOUNT'))


def test_real_scope_rejected(tmp_path):
    c,_,_=client(tmp_path,{'token_type':'Bearer','access_token':'TEST_PRIVATE_TOKEN','scopes':'P'})
    with pytest.raises(OverseasError):c.connect()


@pytest.mark.parametrize('status',['fail','future','body_mismatch','complete','empty'])
def test_macro_coverage_and_pit(tmp_path,status):
    log=AuditLogger(tmp_path/'audit',clock=lambda:AT.isoformat())
    published='Tue, 10 Nov 2026 09:00:00 GMT' if status=='future' else 'Mon, 09 Nov 2026 09:00:00 GMT'
    def fetch(url):
        if status=='fail':raise TimeoutError('private_error')
        host='www.bls.gov' if 'bls.gov' in url else 'www.federalreserve.gov'
        if url.endswith(('.xml','.rss')):
            item='' if status=='empty' else f'<item><title>Fixture US macro update</title><link>https://{host}/fixture</link><pubDate>{published}</pubDate><description>Test only.</description></item>'
            return ('<rss><channel>'+item+'</channel></rss>').encode(),'text/xml'
        return (b'<html>Mismatch</html>' if status=='body_mismatch' else b'<html>Fixture US macro update</html>'),'text/html'
    try:
        collector=USMacroCollector(log,tmp_path/'latest.json',fetch=fetch,clock=lambda:AT)
        first=collector.poll_once();second=collector.poll_once()
        assert first.coverage==('COMPLETE' if status in ('complete','empty') else 'INCOMPLETE')
        assert [e.evidence_id for e in first.evidence]==[e.evidence_id for e in second.evidence]
        assert all(e.first_seen_at==AT and e.published_at<=AT for e in first.evidence)
        assert len(first.evidence)==(2 if status=='complete' else 0)
    finally:log.close()


@pytest.mark.parametrize('coverage',['COMPLETE','INCOMPLETE'])
def test_index_candidate_full_validator_adapter_and_native_accept(tmp_path,coverage):
    engine,c,now=synthetic_pair();original=deepcopy(c)
    assert candidate_identity(c)['asset_id']==ASSET
    log=AuditLogger(tmp_path/'llm',clock=lambda:now.isoformat())
    fixture=FixtureProvider();scoped=IndexScopedTransport(fixture)
    reviewer=MarketGroundedValidator(scoped,log,mode='MOCK',risk_policy=build_runtime_risk(engine.config,c,now))
    snapshot=EvidenceSnapshot(asset_id=ASSET,asof=now,knowledge_cutoff=c['model']['reference_time'],
        evidence=[],events=[],coverage=coverage,missing_sources=[] if coverage=='COMPLETE' else ['BLS_INDICATORS'])
    try:
        result=reviewer.review(c,engine.config,engine.history,snapshot)
        if coverage=='INCOMPLETE':
            assert result['status']=='SYSTEM_UNAVAILABLE' and fixture.calls==[];return
        assert result['decision']['action']=='FOLLOW_QUANT',result
        assert len(fixture.calls)==2
        assert fixture.calls[0][1]['asset_context']['analysis_scope']=='US_MACRO_INDEX_PAIR'
        assert 'candidate' not in fixture.calls[0][1]
        native=FinalDecisionAdapter.to_native(result,c,now)
        accepted=engine.accept_decision(native,now)
        assert accepted['status']=='reviewed_candidate'
        assert accepted['candidate']['execution_allowed'] is False
        assert c==original
        # Original pair state machine, USD test prices, strictly in-memory fills.
        broker=RehearsalBroker();broker.set_snapshot(engine.latest)
        with PairExecutor(engine.config,broker,tmp_path/'execution.jsonl',now=lambda:now,
                          lock_path=tmp_path/'paper.lock') as executor:
            assert executor.enter(accepted['candidate'])['phase']=='ENTERING'
            executor.step(engine.latest);assert executor.phase=='OPEN'
            executor.force_exit('test_session_end');executor.step(engine.latest)
            assert executor.phase=='CLOSED' and not broker.positions()
            assert broker.orders_sent==4 and all(o['remaining']==0 for o in broker.orders())
    finally:log.close()


def test_unknown_fee_observer_does_not_mutate_bootstrap_or_authorize(tmp_path):
    engine=OpportunityEngine(make_config(metadata()));rec=Mock()
    session=BlockedPaperSession(engine,UnavailableProvider(),rec,lambda:AT)
    session.poll();assert engine.last_seen is None
    assert session.summary()['execution_allowed'] is False
    with pytest.raises(ValueError):session.capture({'type':'engine','result':{'status':'candidate'}})


def test_cross_expiry_pair_not_identified():
    _,c,_=synthetic_pair();c['legs'][1]['symbol']='MESH27'
    with pytest.raises(ValueError):candidate_identity(c)


@pytest.mark.parametrize('scenario,expected',[
    ('weak','FOLLOW_QUANT'),('unknown','FOLLOW_QUANT'),('strong','VETO'),('pending','PENDING')])
def test_us_event_policy_preserves_quant_first(tmp_path,scenario,expected):
    engine,c,now=synthetic_pair();log=AuditLogger(tmp_path/'policy',clock=lambda:now.isoformat())
    fixture=FixtureProvider(conflict=scenario.upper() if scenario!='pending' else 'NONE')
    reviewer=MarketGroundedValidator(IndexScopedTransport(fixture),log,mode='MOCK',
        risk_policy=build_runtime_risk(engine.config,c,now))
    builder=EvidenceBuilder(log)
    try:
        if scenario=='pending':
            builder.event(event_id='synthetic-release',expected_at=now,required=True,status='RELEASED_MISSING',
                          source_reference='fixture://macro',asset_id=ASSET)
        else:
            builder.ingest(event_id='synthetic-release',source='TEST_ONLY',document_type='NEWS',published_at=now,
                source_reference='fixture://macro',text='TEST ONLY: verified hypothetical relative index repricing.',
                relevant_facts=[],verified=True,verification_reference='fixture://verified',synthetic=True,asset_id=ASSET)
        ext=builder.snapshot(now,c['model']['reference_time'],asset_id=ASSET)
        result=reviewer.review(c,engine.config,engine.history,ext)
        assert result['decision']['action']==expected,result
        native=FinalDecisionAdapter.to_native(result,c,now)
        applied=engine.accept_decision(native,now)
        if expected=='VETO':assert applied['status']=='rejected' and not engine.armed
        if expected=='PENDING':
            assert not fixture.calls and engine.pending_candidate
            engine.advance_time(now+timedelta(seconds=30));assert not engine.pending_candidate
    finally:log.close()


@pytest.mark.parametrize('delay',[30,31])
def test_delayed_model_cannot_enter_after_ttl(tmp_path,delay):
    engine,c,now=synthetic_pair();at=[now]
    log=AuditLogger(tmp_path/'delay',clock=lambda:at[0].isoformat())
    def hook(stage,raw,payload):
        if stage=='reversion_validator':at[0]+=timedelta(seconds=delay)
        return raw
    fixture=FixtureProvider(hook=hook)
    reviewer=MarketGroundedValidator(IndexScopedTransport(fixture),log,mode='MOCK',
        risk_policy=build_runtime_risk(engine.config,c,now))
    ext=EvidenceSnapshot(asset_id=ASSET,asof=now,knowledge_cutoff=now,evidence=[],events=[],coverage='COMPLETE',missing_sources=[])
    try:assert reviewer.review(c,engine.config,engine.history,ext)['status']=='EXPIRED'
    finally:log.close()


@pytest.mark.parametrize('kind',['stale','skew','expired'])
def test_native_quote_and_ttl_checks_remain_hard(kind):
    engine,c,now=synthetic_pair();row=engine.latest
    if kind=='stale':row=replace(row,naver=replace(row.stock,quote_time=now-timedelta(seconds=6)))
    if kind=='skew':row=replace(row,naver=replace(row.stock,quote_time=now-timedelta(seconds=3)))
    if kind=='expired':now+=timedelta(seconds=30)
    engine.refresh_quotes(row)
    decision={'candidate_id':c['candidate_id'],'decision':'ENTER','reason':'fixture',
        'evidence':[{'source':'fixture://market','published_at':c['created_at'],'collected_at':c['created_at']}]}
    assert engine.accept_decision(decision,now)['status']!='reviewed_candidate'


@pytest.mark.parametrize('outcome',['rejected','unknown'])
def test_foreign_paper_one_leg_recovery_without_unbounded_resend(tmp_path,outcome):
    engine,c,now=synthetic_pair()
    class FaultBroker(RehearsalBroker):
        attempts=0
        def send_order(self,symbol,side,quantity=1):
            self.attempts+=1
            if self.attempts==2:
                exc=RuntimeError('fixture failure');exc.outcome=outcome;raise exc
            return super().send_order(symbol,side,quantity)
    broker=FaultBroker();broker.set_snapshot(engine.latest)
    with PairExecutor(engine.config,broker,tmp_path/'state.jsonl',now=lambda:now,lock_path=tmp_path/'lock') as executor:
        executor.enter(c)
        if outcome=='unknown':
            assert executor.phase=='RECOVERY_REQUIRED'
            executor.step(engine.latest);assert broker.attempts==2
        else:
            assert executor.phase=='CANCELLING'
            executor.step(engine.latest);executor.step(engine.latest)
            assert executor.phase=='CLOSED' and not broker.positions() and broker.attempts==3


@pytest.mark.parametrize('changed',[
    {'currency':'KRW'},{'scope':'real.overseas'},{'account_verified':False},
    {'verified_at':'2026-11-09T17:00:00+09:00'},
    {'fees':{'MES':0,'MNQ':1}},{'fees':{'MES':1}},
    {'evidence_reference':''}])
def test_fee_provenance_fail_closed(tmp_path,changed):
    data={'scope':'paper.overseas','currency':'USD','account_verified':True,
        'verified_at':AT.isoformat(),'evidence_reference':'fixture://account-fees','fees':{'MES':1,'MNQ':1},**changed}
    p=tmp_path/'fees.json';p.write_text(json.dumps(data),encoding='utf-8')
    with pytest.raises(ValueError):verified_fees(p,AT)


def test_fee_manifest_preserves_units(tmp_path):
    data={'scope':'paper.overseas','currency':'USD','account_verified':True,
        'verified_at':AT.isoformat(),'evidence_reference':'fixture://account-fees','fees':{'MES':1,'MNQ':2}}
    p=tmp_path/'fees.json';p.write_text(json.dumps(data),encoding='utf-8')
    cfg=make_config(metadata(),fees=verified_fees(p,AT))
    assert cfg.stock.fee_per_contract==2 and cfg.index.fee_per_contract==1


def test_collector_selects_candidate_time_snapshot_not_future_refresh(tmp_path):
    at=[AT];log=AuditLogger(tmp_path/'pit',clock=lambda:at[0].isoformat())
    collector=USMacroCollector(log,tmp_path/'latest.json',clock=lambda:at[0],
        fetch=lambda url:(b'<rss><channel/></rss>','text/xml'))
    try:
        first=collector.poll_once();at[0]+=timedelta(seconds=60);second=collector.poll_once()
        assert collector.select_snapshot(AT+timedelta(seconds=30)).asof==first.asof
        assert collector.select_snapshot(at[0]).asof==second.asof
        assert collector.select_snapshot(AT-timedelta(seconds=1)) is None
        assert collector.select_snapshot(at[0]+timedelta(seconds=121)) is None
    finally:log.close()


def test_public_cash_fields_usd_without_relabeling_krw_risk_cap():
    from week04.overseas.reporting import usd_report
    assert usd_report({'net_pnl_krw':-8.75,'max_gross_krw':100000000})=={
        'net_pnl_usd':-8.75,'max_gross_krw':100000000}


def test_slow_index_provider_keeps_owner_loop_receiving(tmp_path):
    from threading import Event
    import time
    from opportunity.pipeline_commands import PipelineSession
    from opportunity.decision_providers import MockDecisionProvider
    engine,c,now=synthetic_pair();entered=Event();release=Event()
    class SlowProvider(MockDecisionProvider):
        def review(self,request):
            entered.set();assert release.wait(2)
            return super().review(request)
    class Recorder:
        directory=tmp_path
        def emit(self,*args):pass
    provider=SlowProvider(clock=lambda:now)
    session=PipelineSession(engine.config,engine,RehearsalBroker(),provider,Recorder(),
        base=tmp_path,mode='rehearsal',clock=lambda:now)
    try:
        session.start();session.capture({'type':'snapshot','snapshot':engine.latest.to_dict()})
        session.capture({'type':'engine','result':{'status':'candidate','candidate':c}})
        assert entered.wait(1)
        start=time.monotonic()
        for _ in range(10):
            session.capture({'type':'snapshot','snapshot':engine.latest.to_dict()});session.poll()
        assert time.monotonic()-start<.5
        assert not release.is_set() and session.broker.orders_sent==0
        release.set()
        deadline=time.monotonic()+2
        while time.monotonic()<deadline and session.broker.orders_sent<2:
            session.poll();time.sleep(.005)
        assert session.broker.orders_sent==2
    finally:
        release.set();session.close()
