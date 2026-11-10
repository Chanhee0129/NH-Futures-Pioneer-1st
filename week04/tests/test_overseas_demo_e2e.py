"""Offline only. Broker fixtures are never evidence of an NH DEMO fill."""
from copy import deepcopy
from datetime import datetime,timedelta,timezone
from decimal import Decimal
import json
from pathlib import Path
import pytest

from week04.overseas.demo_execution import (PairExecution,DurableExecution,DemoOrderPort,
    Rejected,UnknownOrder,history_rows,positions)
from week04.overseas.demo_risk import book,SmokeRisk
from week04.overseas.pair_selection import integer_allocations,daily_diagnostics
from week04.overseas.event_policy import assess,collect_bls_series,POLICIES,OFFICIAL_HOSTS
from week04.overseas.catalog import master_contracts,FIELDS
from week04.overseas.api import ReadClient,OverseasError

AT=datetime(2026,11,10,9,tzinfo=timezone.utc)
CONTRACT={'code':'M6EZ26','ExchName':'FCME','tick':.0001,'multiplier':12500}


def plan():
    return {'execution_id':'offline-1','candidate_id':'smoke:offline-1','environment':'DEMO',
            'purpose':'DEMO_API_SMOKE','legs':[
                {'symbol':'M6EZ26','side':'BUY','quantity':2,'multiplier':12500},
                {'symbol':'MCDZ26','side':'SELL','quantity':3,'multiplier':10000}]}


def priced(leg,closing):
    return {k:leg[k] for k in ('symbol','side','quantity')}|{'limit_price':'1.1000' if leg['symbol']=='M6EZ26' else '.7000'}


class Broker:
    clock=staticmethod(lambda:AT)
    def __init__(self):
        self.rows=[];self.pos={};self.calls=0;self.cancel_calls=0
        self.reject_second=False;self.timeout=False;self.partial=False
        self.cancel_race=False;self.read_error=False;self.cash=Decimal(100000)
        self.fee=Decimal(0);self.events=[]
    def fill(self,r,q):
        delta=q-int(r['occurs1_exec_qty']);r['occurs1_exec_qty']=str(q)
        r['occurs1_ord_rem_qty']=str(int(r['occurs1_ord_qty'])-q-int(r['occurs1_cxl_qty']))
        r['occurs1_ord_sts']='6' if q==int(r['occurs1_ord_qty']) else '4'
        r['occurs1_ord_avg_pric']=r['occurs1_ord_pric'];r['occurs1_exec_no']=r['occurs1_ord_no']+'1'
        self.pos[r['occurs1_sym']]=self.pos.get(r['occurs1_sym'],0)+(1 if r['occurs1_trd_tp']=='1' else -1)*delta
        self.fee+=2*delta;self.cash-=2*delta
    def place(self,req,closing=False,cancel_id=None):
        if cancel_id:
            self.cancel_calls+=1
            r=next(r for r in self.rows if r['occurs1_ord_no']==cancel_id)
            if self.cancel_race:self.fill(r,int(r['occurs1_ord_qty']))
            else:
                r['occurs1_cxl_qty']=r['occurs1_ord_rem_qty'];r['occurs1_ord_rem_qty']='0';r['occurs1_ord_sts']='8'
            return str(900+self.cancel_calls)
        self.calls+=1
        if self.reject_second and self.calls==2:raise Rejected('fixture_reject')
        oid=str(100+self.calls)
        r={f'occurs1_{k}':str(v) for k,v in dict(ord_no=oid,sym=req['symbol'],trd_tp='1' if req['side']=='BUY' else '2',
           ord_qty=req['quantity'],exec_qty=0,ord_rem_qty=req['quantity'],cxl_qty=0,ord_avg_pric=0,exec_no=0,
           ord_pric=req['limit_price'],ord_sts=1,qt_tp=1,org_ord_no=0,ord_rcv_tm='20261110180000',exec_tm='20261110180001').items()}
        self.rows.append(r)
        self.fill(r,1 if self.partial and not closing else req['quantity'])
        self.events.append(('fill',req['symbol']))
        if self.timeout:raise UnknownOrder('fixture_timeout')
        return oid
    def snapshot(self):
        if self.read_error:raise RuntimeError('fixture_read_down')
        return {'orders':deepcopy(self.rows),
            'pending':[deepcopy(r) for r in self.rows if int(r['occurs1_ord_rem_qty'])],
            'positions':[{'occurs1_sym':s,'occurs1_trd_tp':'1' if q>0 else '2','occurs1_opint_qty':str(abs(q))} for s,q in self.pos.items() if q],
            'deposit':{'cur_cd':'USD','fee':str(self.fee),'etc_fee':'0','cls_pl_amt':'0','dps_aset_amt':str(self.cash)}}


def setup(tmp_path,broker=None):
    b=broker or Broker();s=DurableExecution(tmp_path/'state.json',clock=lambda:AT)
    e=PairExecution(b,s,wait_seconds=0,sleep=lambda _:None)
    e.start(plan());return b,s,e


def test_mock_two_leg_full_e2e(tmp_path):
    b,s,e=setup(tmp_path)
    assert e.enter(priced)
    assert [o['state'] for o in e.data['orders']]==['FILLED','FILLED']
    r=e.close(priced)
    assert r['positions']==0 and r['pending']==0 and r['pnl_verified']
    assert Decimal(r['fees_usd'])==20 and Decimal(r['net_usd'])==-20
    assert e.data['execution_e2e_complete'] and not e.data['demo_api_e2e_success'] and not e.data['strategy_e2e_success']
    assert b.calls==4


def test_no_second_leg_before_actual_fill(tmp_path):
    b=Broker();b.partial=True;b,s,e=setup(tmp_path,b)
    assert not e.enter(priced)
    assert b.calls==1 and b.cancel_calls==1
    assert e.data['orders'][0]['filled']==1
    e.close(priced)
    assert e.data['state']=='RECONCILED' and not e.data['demo_api_e2e_success']


def test_second_leg_rejected_unwinds_first(tmp_path):
    b=Broker();b.reject_second=True;b,s,e=setup(tmp_path,b)
    assert not e.enter(priced)
    e.close(priced)
    assert b.calls==3 and not positions(b.snapshot()['positions'])
    assert not e.data['demo_api_e2e_success']


def test_timeout_after_server_acceptance_never_resends(tmp_path):
    b=Broker();b.timeout=True;b,s,e=setup(tmp_path,b)
    assert e.enter(priced);assert b.calls==2
    assert any(t.get('recovered') for t in e.data['transitions'])
    e.close(priced);assert b.calls==4


def test_timeout_without_server_acceptance_blocks(tmp_path):
    b,s,e=setup(tmp_path)
    def timeout(*a,**kw):b.calls+=1;raise UnknownOrder('fixture')
    b.place=timeout
    with pytest.raises(ValueError,match='CANCEL_STATE_UNKNOWN'):e.enter(priced)
    assert b.calls==1 and not e.data['demo_api_e2e_success']


def test_persistent_idempotency(tmp_path):
    b,s,e=setup(tmp_path);o=e.submit(priced(plan()['legs'][0],False),'entry-0')
    s2=DurableExecution(s.path);e2=PairExecution(b,s2,wait_seconds=0)
    duplicate=e2.submit(priced(plan()['legs'][0],False),'entry-0')
    assert duplicate['order_id']==o['order_id'] and b.calls==1


def test_restart_after_unknown_submission_recovers_then_flattens(tmp_path):
    b=Broker();b.timeout=True;b,s,e=setup(tmp_path,b)
    e.submit(priced(plan()['legs'][0],False),'entry-0')
    s2=DurableExecution(s.path);e2=PairExecution(b,s2,wait_seconds=0)
    e2.recover(priced)
    assert b.calls==2 and e2.data['state']=='RECONCILED'
    assert not e2.data['demo_api_e2e_success']


def test_cancel_fill_race_uses_final_quantity(tmp_path):
    b=Broker();b.partial=True;b.cancel_race=True;b,s,e=setup(tmp_path,b)
    assert not e.enter(priced)
    assert e.data['orders'][0]['filled']==2
    e.close(priced);assert e.data['orders'][-1]['quantity']==2
    assert not positions(b.snapshot()['positions'])


def test_missing_cancelled_order_is_not_confirmation(tmp_path):
    b=Broker();b.partial=True;b,s,e=setup(tmp_path,b)
    original=b.place
    def disappear(req,closing=False,cancel_id=None):
        if cancel_id:b.rows=[];return '999'
        return original(req,closing=closing)
    b.place=disappear
    with pytest.raises(ValueError,match='CANCEL_NOT_CONFIRMED'):e.enter(priced)
    assert b.calls==1


def test_duplicate_history_and_fill_ids_not_double_counted(tmp_path):
    b,s,e=setup(tmp_path);e.enter(priced)
    b.rows.append(deepcopy(b.rows[0]));e.refresh()
    assert e.data['orders'][0]['filled']==2 and len(e.data['orders'][0]['fill_ids'])==1
    e.close(priced);assert e.data['reconciliation']['positions']==0


def test_read_failure_never_declares_closed(tmp_path):
    b,s,e=setup(tmp_path);e.enter(priced);b.read_error=True
    with pytest.raises(RuntimeError):e.close(priced)
    assert e.data['state']!='RECONCILED' and not e.data['demo_api_e2e_success']


def test_reconnect_read_then_emergency_close_without_llm(tmp_path):
    b,s,e=setup(tmp_path);e.enter(priced);b.read_error=True
    with pytest.raises(RuntimeError):e.refresh()
    b.read_error=False;e.recover(priced)
    assert e.data['state']=='RECONCILED'


def test_exit_position_mismatch_is_recovery(tmp_path):
    b,s,e=setup(tmp_path);e.enter(priced);b.pos['MCLZ26']=1
    with pytest.raises(ValueError,match='EXIT_ACCOUNT_MISMATCH'):e.close(priced)
    assert b.calls==2


def test_pending_account_blocks_start(tmp_path):
    b=Broker();b.place(priced(plan()['legs'][0],False));b.partial=True
    with pytest.raises(ValueError,match='ACCOUNT_NOT_FLAT'):setup(tmp_path,b)


def test_corrupt_state_not_deleted(tmp_path):
    b,s,e=setup(tmp_path);d=json.loads(s.path.read_text());d['state']='RECONCILED';s.path.write_text(json.dumps(d))
    with pytest.raises(ValueError,match='CORRUPT'):DurableExecution(s.path)
    assert s.path.exists()


def test_existing_state_never_reopened(tmp_path):
    b,s,e=setup(tmp_path);e.enter(priced);e.close(priced)
    with pytest.raises(ValueError,match='RECOVERY_REQUIRED'):e.start(plan())


def test_order_attempt_cap(tmp_path):
    b,s,e=setup(tmp_path);e.data['request_count']=12
    with pytest.raises(ValueError,match='LIMIT'):e.submit(priced(plan()['legs'][0],False),'entry-0')
    assert b.calls==0


@pytest.mark.parametrize('value',['nan','inf','-1','1.5',None])
def test_untrusted_quantity_rejected(value):
    b=Broker();b.place(priced(plan()['legs'][0],False));b.rows[0]['occurs1_exec_qty']=value
    with pytest.raises(Exception):history_rows(b.rows)


@pytest.mark.parametrize('field',['occurs1_exec_no','occurs1_ord_avg_pric'])
def test_fill_without_price_or_server_id_rejected(field):
    b=Broker();b.place(priced(plan()['legs'][0],False));b.rows[0][field]='0'
    with pytest.raises(ValueError):history_rows(b.rows)


def raw_book():
    return {'sym':'M6EZ26','exch_cd':'CME','biz_dt':'20261110','qt_rcv_tm':'180000',
            'bid_pric_1':'1.1000','ask_pric_1':'1.1001','bid_qty_1':'10','ask_qty_1':'10'}


def test_valid_fx_tick_and_quote():
    assert book(raw_book(),CONTRACT,AT)['ask']==Decimal('1.1001')


@pytest.mark.parametrize('field,value',[
    ('sym','FAKE'),('exch_cd','REAL'),('biz_dt','20261109'),('qt_rcv_tm','175954'),
    ('qt_rcv_tm','180001'),('bid_pric_1','1.10005'),('ask_pric_1','1.1000'),('bid_qty_1','-1')])
def test_book_fail_closed(field,value):
    raw=raw_book();raw[field]=value
    with pytest.raises(Exception):book(raw,CONTRACT,AT)


def test_integer_search_both_legs_not_fixed_one():
    r=integer_allocations(14058,7087,.7318,1355.7,AT,AT)
    assert r[0]['qty_a']==2 and r[0]['qty_b']==3 and r[0]['hedge_error']<=.05


@pytest.mark.parametrize('offset',[-1,121])
def test_stale_future_fx(offset):
    with pytest.raises(ValueError):integer_allocations(10000,10000,1,1355.7,AT-timedelta(seconds=offset),AT)


@pytest.mark.parametrize('fx',[0,float('nan'),float('inf'),1])
def test_missing_invalid_fx(fx):
    with pytest.raises(ValueError):integer_allocations(10000,10000,1,fx,AT,AT)


def test_gross_cap_and_hedge_cannot_be_relaxed():
    assert not integer_allocations(55800,37800,1.49,1355.7,AT,AT)
    assert not integer_allocations(14058,8396,.773,1355.7,AT,AT)


def test_daily_data_insufficient_never_profit_prediction():
    b={'nrec':0,'Occurs1':[]}
    assert daily_diagnostics(b,b,AT.date())['status']=='DATA_INSUFFICIENT'


def test_real_environment_order_port_blocked(monkeypatch):
    with pytest.raises(ValueError,match='REAL'):DemoOrderPort(None,{},None,enabled=True,environment='REAL')
    monkeypatch.setenv('NH_ENV','REAL')
    with pytest.raises(ValueError,match='REAL'):DemoOrderPort(None,{},None,enabled=True)


def test_read_client_remains_read_only():
    c=ReadClient.__new__(ReadClient)
    with pytest.raises(OverseasError,match='read_only'):c._call('order',{})


def record(source):
    return {'source':source,'source_reference':'https://'+sorted(OFFICIAL_HOSTS[source])[0]+'/release',
            'coverage_status':'VERIFIED','published_at':(AT-timedelta(days=1)).isoformat(),
            'first_seen_at':AT.isoformat(),'verified_at':AT.isoformat(),'document_id':'real-fixture-id',
            'content_version':1,'instrument_relevance':['EUR_CAD'],'event_type':'OFFICIAL_RELEASE'}


def test_complete_product_policy():
    assert assess('EUR_CAD',[record(s) for s in POLICIES['EUR_CAD']],AT)['coverage']=='COMPLETE'


@pytest.mark.parametrize('change',[
    {'coverage_status':'UNAVAILABLE'},{'coverage_status':'NOT_APPLICABLE'},
    {'published_at':None},{'published_at':(AT+timedelta(seconds=1)).isoformat()},
    {'first_seen_at':(AT+timedelta(seconds=1)).isoformat()},
    {'verified_at':(AT-timedelta(seconds=121)).isoformat()},
    {'event_type':'HISTORICAL_SERIES'},{'instrument_relevance':['US_EQUITY']},
    {'source_reference':'https://fred.stlouisfed.org/series/CPIAUCSL'}])
def test_event_holes_never_replaced_or_exempted(change):
    rows=[record(s) for s in POLICIES['EUR_CAD']];rows[1].update(change)
    assert assess('EUR_CAD',rows,AT)['coverage']=='INCOMPLETE'


def test_no_calendar_is_incomplete():
    assert assess('US_EQUITY',[],AT)['coverage']=='INCOMPLETE'


def test_bls_api_versions_do_not_backdate(tmp_path):
    def fetch(value):
        return lambda u:(json.dumps({'status':'REQUEST_SUCCEEDED','Results':{'series':[
            {'seriesID':'CUUR0000SA0','data':[{'year':'2026','period':'M09','value':value}]}]}}).encode(),'application/json')
    p=tmp_path/'bls.json'
    a=collect_bls_series(p,fetch=fetch('123'),clock=lambda:AT)
    b=collect_bls_series(p,fetch=fetch('123'),clock=lambda:AT+timedelta(seconds=5))
    c=collect_bls_series(p,fetch=fetch('124'),clock=lambda:AT+timedelta(seconds=10))
    assert a==b and c['content_version']==2 and c['first_seen_at']!=a['first_seen_at']
    assert c['published_at'] is None and c['coverage_status']=='UNVERIFIED'
    assert c['revision_status']=='CHANGED_SINCE_COLLECTION'


def test_bls_403_remains_unavailable(tmp_path):
    from urllib.error import HTTPError
    def fail(url):raise HTTPError(url,403,'forbidden',{},None)
    r=collect_bls_series(tmp_path/'bls.json',fetch=fail)
    assert r['http_status']==403 and r['coverage_status']=='UNAVAILABLE'


def test_unknown_root_never_invented():
    assert master_contracts(b'')=={}


def test_journal_contains_no_auth_fields(tmp_path):
    b,s,e=setup(tmp_path);e.enter(priced);e.close(priced)
    text=s.path.read_text()+s.path.with_suffix('.jsonl').read_text()
    assert all(x not in text for x in ('Authorization','app_key','app_secret','access_token','ac_no'))


def port_fixture(wire=None,permit=None):
    c=ReadClient.__new__(ReadClient);c.clock=lambda:AT;c._token='SYNTHETIC_TOKEN_NOT_A_CREDENTIAL'
    c.authentication={'demo_scope_confirmed':True};c._last_call=0;c.sleep=lambda _:None
    sent=[]
    c._wire=wire or (lambda path,body,token:(sent.append((path,body)) or (200,{'err_cd':'0','ord_no':'123'})))
    p=DemoOrderPort(c,{'M6EZ26':CONTRACT},lambda req,closing:permit or
        {'approved':True,'environment':'DEMO','at':AT,'limit_price':'1.1001'},enabled=True)
    p.persist_before_send=lambda req:None
    return p,sent


def test_official_limit_order_fields_and_persistence_before_wire():
    calls=[]
    def wire(path,body,token):
        assert calls==['durable']
        assert path=='/trade/v1/overseas/order'
        assert body=={'qt_div_cd':'1','sym':'M6EZ26','trd_div_cd':'1','glb_ord_tp_cd':'2',
                      'ord_qty':'2','ord_pric':'1.1001','stop_pric':'','org_ord_no':'0'}
        return 200,{'err_cd':'00000','ord_no':'000123'}
    p,_=port_fixture(wire=wire)
    p.persist_before_send=lambda req:calls.append('durable') if req['limit_price']=='1.1001' else None
    req=priced(plan()['legs'][0],False)
    assert p.place(req)=='123' and p.wire_requests==p.wire_acks==1


def test_official_cancel_fields():
    p,sent=port_fixture();p.place(priced(plan()['legs'][0],False),cancel_id='123')
    assert sent[0][1]['qt_div_cd']=='3' and sent[0][1]['org_ord_no']=='123'


@pytest.mark.parametrize('response,exc',[
    ((500,{}),UnknownOrder),((200,{'errorCode':'EGW999'}),UnknownOrder),
    ((200,{'err_cd':'12345'}),Rejected),((200,{}),UnknownOrder),((200,[]),UnknownOrder)])
def test_wire_failures_never_retry(response,exc):
    calls=[]
    def wire(*args):calls.append(1);return response
    p,_=port_fixture(wire=wire)
    with pytest.raises(exc):p.place(priced(plan()['legs'][0],False))
    assert len(calls)==1 and p.wire_acks==0


def test_wire_timeout_never_retry():
    calls=[]
    def wire(*args):calls.append(1);raise TimeoutError()
    p,_=port_fixture(wire=wire)
    with pytest.raises(UnknownOrder):p.place(priced(plan()['legs'][0],False))
    assert calls==[1]


@pytest.mark.parametrize('permit',[
    {'approved':False,'environment':'DEMO','at':AT},
    {'approved':True,'environment':'REAL','at':AT},
    {'approved':True,'environment':'DEMO','at':AT-timedelta(seconds=2)},
    {'approved':True,'environment':'DEMO','at':AT+timedelta(seconds=1)}])
def test_bad_permit_blocks_wire(permit):
    p,sent=port_fixture(permit=permit)
    with pytest.raises(ValueError):p.place(priced(plan()['legs'][0],False))
    assert not sent


def test_no_durability_no_order():
    p,sent=port_fixture();p.persist_before_send=None
    with pytest.raises(Rejected,match='DURABLE'):p.place(priced(plan()['legs'][0],False))
    assert not sent


def test_rdf_official_feed_aware_timestamp():
    import xml.etree.ElementTree as ET
    from week04.overseas.evidence import feed_items
    from email.utils import parsedate_to_datetime
    root=ET.fromstring('''<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
        xmlns="http://purl.org/rss/1.0/" xmlns:dc="http://purl.org/dc/elements/1.1/">
        <channel/><item><title>Official statement</title><link>https://www.bankofcanada.ca/statement</link>
        <dc:date>2026-11-09T09:45:00-05:00</dc:date></item></rdf:RDF>''')
    item=feed_items(root)[0]
    assert parsedate_to_datetime(item.findtext('pubDate')).isoformat()=='2026-11-09T09:45:00-05:00'


def test_closed_leg_stale_does_not_block_remaining_leg_exit(monkeypatch):
    risk=SmokeRisk.__new__(SmokeRisk);risk.contracts={'M6EZ26':CONTRACT}
    class C:
        last_received=AT
        def read(self,name,payload):assert payload['sym']=='M6EZ26';return raw_book()
    risk.client=C()
    assert risk.exit_book('M6EZ26')['bid']==Decimal('1.1000')


def test_o1_duplicate_hint_only_refreshes_authoritative_rest(tmp_path):
    b,s,e=setup(tmp_path);e.enter(priced)
    oid=e.data['orders'][0]['order_id']
    assert e.execution_hint(oid,'500')
    assert not e.execution_hint(oid,'500')
    assert e.data['orders'][0]['filled']==2
    with pytest.raises(ValueError):e.execution_hint('99999','501')


def test_close_partial_cancel_then_remaining_quantity(tmp_path):
    b,s,e=setup(tmp_path);e.enter(priced);original=b.place;partial=[False]
    def place(req,closing=False,cancel_id=None):
        oid=original(req,closing=closing,cancel_id=cancel_id)
        if closing and not cancel_id and not partial[0] and req['quantity']>1:
            partial[0]=True;r=b.rows[-1]
            b.fill(r,1)  # test broker emits one fill and a genuine residual order
        return oid
    b.place=place;e.close(priced)
    assert b.cancel_calls==1 and e.data['state']=='RECONCILED'
    assert sum(o['filled'] for o in e.data['orders'] if o['closing'])==5


def test_entry_ttl_blocks_second_leg_but_allows_close(tmp_path):
    b,s,e=setup(tmp_path);original=b.place
    def place(req,closing=False,cancel_id=None):
        if b.calls==1 and not closing:raise Rejected('LOCAL_PRECHECK_ENTRY_TTL')
        return original(req,closing=closing,cancel_id=cancel_id)
    b.place=place
    assert not e.enter(priced);e.close(priced)
    assert b.calls==2 and e.data['state']=='RECONCILED'


def test_quote_skew_remains_two_seconds():
    risk=SmokeRisk.__new__(SmokeRisk)
    risk.contracts={'M6EZ26':CONTRACT,'MCDZ26':{**CONTRACT,'code':'MCDZ26'}}
    class C:
        clock=staticmethod(lambda:AT);last_received=AT
        def read(self,name,p):
            r=raw_book();r['sym']=p['sym'];r['qt_rcv_tm']='175957' if p['sym']=='MCDZ26' else '180000';return r
    risk.client=C()
    with pytest.raises(ValueError,match='QUOTE_SKEW'):risk._books_once()


@pytest.mark.parametrize('root', ['CLOCK_UNVERIFIED','CLOCK_PIT_OR_STALE'])
def test_clock_gate_fails_without_usable_calibration(root):
    from week04.overseas.observe import calibrated_bars
    from week03.archive.src.common import digest
    evidence={'status':'NOT_VERIFIED' if root=='CLOCK_UNVERIFIED' else 'OBSERVED_START_KST',
              'verified_at':(AT+timedelta(seconds=1)).isoformat()}
    evidence['evidence_hash']=digest(evidence)
    with pytest.raises(ValueError,match=root):calibrated_bars({},CONTRACT,AT,evidence)


def test_gross_offsetting_positions_never_declared_flat():
    rows=[{'occurs1_sym':'M2KZ26','occurs1_trd_tp':side,'occurs1_opint_qty':'1'} for side in ('1','2')]
    with pytest.raises(ValueError,match='GROSS'):positions(rows)


def test_actual_fill_hedge_failure_forces_close(tmp_path):
    b,s,e=setup(tmp_path)
    e.data['plan'].update(beta=1,usdkrw=1355.7,hedge_basis={'primary_symbol':'M6EZ26','hedge_symbol':'MCDZ26'})
    assert not e.enter(priced)
    assert e.data['state']=='PARTIAL_HEDGE'
    e.close(priced);assert e.data['state']=='RECONCILED'
    assert not e.data['execution_e2e_complete']


def test_strategy_bool_cannot_bypass_independent_gate(tmp_path):
    b=Broker();s=DurableExecution(tmp_path/'state.json');e=PairExecution(b,s)
    p=plan();p.update(purpose='STRATEGY',strategy_permit=True)
    with pytest.raises(ValueError,match='STRATEGY_PERMIT'):e.start(p)
    assert b.calls==0


def risk_fixture(tmp_path,monkeypatch):
    from week04.overseas import demo_risk
    data={'contracts':{}};quotes={}
    for root,mult,tick,bid in [('M2K',5,.1,2850),('MYM',.5,1,52650)]:
        code=root+'Z26'
        data['contracts'][root]={'master':{'code':code,'ExchName':'FCME','multiplier':mult,'tick':tick},
            'expiry':[{'occurs1_sym':code,'occurs1_exp_dt':'20261218','occurs1_fst_ntf_dt':'20261218'}],
            'hours':{'occurs1_trd_tm_inf':'08:00 ~ 07:00'}}
        quotes[code]={'bid':Decimal(str(bid)),'ask':Decimal(str(bid))+Decimal(str(tick)),
                      'bid_qty':30,'ask_qty':30,'at':AT}
    selection={'pair':['M2K','MYM'],'blockers':[],
               'quant':{'beta':.9037,'status':'STABLE_EXPOSURE','samples':85,'last':'2026-11-09'}}
    class C:
        clock=staticmethod(lambda:AT);last_received=AT;authentication={'demo_scope_confirmed':True}
        orderable=30
        def read(self,*args):return {'cur_cd':'USD','new_buy_ord_psb_qty':self.orderable,'new_sel_ord_psb_qty':self.orderable}
    dep={'cur_cd':'USD','ref_exrt':'1355.7','ord_psb_amt':'100000'}
    monkeypatch.setattr(demo_risk,'account_snapshot',lambda client:{'positions':[],'pending':[],'deposit':dep})
    costs={'micro_fee_per_side_usd':2,'margins':{r:{'apl_dt':'20261109','ctr_mrgn_amt':'1000'} for r in selection['pair']}}
    risk=SmokeRisk(C(),data,selection,costs,tmp_path/'KILL');risk.books=lambda:quotes
    return risk,dep,quotes


def test_full_smoke_precheck_plan_has_fixed_limits(tmp_path,monkeypatch):
    risk,dep,q=risk_fixture(tmp_path,monkeypatch);p=risk.prepare('fixture')
    assert p['allocation']['qty_a']==2 and p['allocation']['qty_b']==1
    assert p['public_tariff_round_trip_usd']=='12' and p['max_order_envelope_loss_usd']=='42.0'
    assert p['strategy_status']=='NOT_AUTHORIZED'


@pytest.mark.parametrize('case,reason',[
    ('margin','MARGIN_INSUFFICIENT'),('orderable','BOTH_LEG_ORDERABLE'),('quantity','QUOTE_SIZE'),
    ('expiry','EXPIRY_OR_DELIVERY'),('kill','KILL_SWITCH'),('old_beta','CALIBRATION'),('beta_unstable','CALIBRATION')])
def test_smoke_risk_failures_before_any_wire(tmp_path,monkeypatch,case,reason):
    risk,dep,q=risk_fixture(tmp_path,monkeypatch)
    if case=='margin':dep['ord_psb_amt']='100'
    if case=='orderable':risk.client.orderable=0
    if case=='quantity':q['M2KZ26']['bid_qty']=1
    if case=='expiry':risk.discovery['contracts']['M2K']['expiry'][0]['occurs1_exp_dt']='20261110'
    if case=='kill':risk.kill_path.touch()
    if case=='old_beta':risk.selection['quant']['last']='20261001'
    if case=='beta_unstable':risk.selection['quant']['status']='UNSTABLE_BETA'
    with pytest.raises(ValueError,match=reason):risk.prepare('fixture')
