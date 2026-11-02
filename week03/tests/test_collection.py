from copy import deepcopy
from datetime import timedelta
import json
from pathlib import Path
from types import SimpleNamespace
import pytest
from week03.src.common import stamp, digest, ROOT
from week03.src.data.collection import (Collector, MarketOnlyNH, nh_window, quote_quality,
    chart_request, identity, gamma_quality, load_settings)
from week03.src.data.collection_store import Store, process_lock
from week03.src.data.http import ReadError
from week03.src.execution.ledger import ExecutionError

AT=stamp('2026-11-02T07:00:00+00:00')


@pytest.fixture
def store(tmp_path):
    db=Store(tmp_path)
    yield db
    db.close()


def test_receipt_dedup_and_restart(tmp_path):
    db=Store(tmp_path)
    assert db.append('quote','MCLZ26',AT,AT,{'bid':100})
    assert not db.append('quote','MCLZ26',AT,AT,{'bid':100})
    assert db.append('quote','MCLZ26',AT,AT+timedelta(seconds=5),{'bid':100})
    db.put('circuit',{'blocked':True});db.close()
    db=Store(tmp_path)
    assert db.get('circuit')=={'blocked':True}
    assert db.summary()['counts'][0]['rows']==2
    db.close()


def test_process_lock_prevents_duplicate_and_releases(tmp_path):
    with process_lock(tmp_path):
        with pytest.raises(OSError):
            with process_lock(tmp_path):pass
    with process_lock(tmp_path):pass


@pytest.mark.parametrize('at,expected',[
    ('2026-11-02T08:00:00+09:00',True),
    ('2026-11-02T07:45:00+09:00',False),
    ('2026-11-03T01:00:00+09:00',False),
    ('2026-11-07T10:00:00+09:00',False),
    ('2026-11-01T20:00:00+09:00',False),
    ('2026-10-30T07:30:00+09:00',True), # pre-DST exchange reopening
])
def test_session_and_dst(at,expected):
    assert nh_window(stamp(at)) is expected


def book(symbol='MCLZ26',**changes):
    return {'sym':symbol,'exch_cd':'CME','biz_dt':'20261102','qt_rcv_tm':'160000',
            'bid_pric_1':'100.00','ask_pric_1':'100.01',**changes}


@pytest.mark.parametrize('changes,quality',[
    ({},'FRESH_OBSERVED_KST_QUOTE'),
    ({'sym':'MESZ26'},'WRONG_INSTRUMENT'),
    ({'qt_rcv_tm':'155900'},'STALE_OR_DATE_SEMANTICS_UNVERIFIED'),
    ({'qt_rcv_tm':'160100'},'FUTURE_PROVIDER_CLOCK'),
    ({'bid_pric_1':'NaN'},'INVALID_BOOK'),
    ({'ask_pric_1':'99'},'INVALID_BOOK'),
    ({'biz_dt':'20261101'},'STALE_OR_DATE_SEMANTICS_UNVERIFIED'),
])
def test_quote_quality(changes,quality):
    assert quote_quality(book(**changes),'MCLZ26',AT)[0]==quality


def test_next_contract_not_labeled_as_old():
    assert quote_quality(book('MCLF27'),'MCLF27',AT)[0]=='FRESH_OBSERVED_KST_QUOTE'
    assert quote_quality(book('MCLF27'),'MCLZ26',AT)[0]=='WRONG_INSTRUMENT'


def test_chart_spans_midnight_without_future_reconstruction():
    r=chart_request('MCLF27',stamp('2026-11-03T00:00:03+09:00'))
    assert (r['inq_strt_dt'],r['inq_ed_dt'])==('20261102','20261103')
    assert r['dcnt']=='1' and r['cidx_yn']=='0'


def metadata():
    return {'id':'123','question':'Test?','description':'Original definition','resolutionSource':'source',
        'conditionId':'cond','clobTokenIds':'["1","2"]','outcomes':'["Yes","No"]',
        'version':None,'active':True,'closed':False,'acceptingOrders':True}


def test_gamma_is_never_executable_or_quote_timestamp():
    raw=metadata();member={'definition_hash':digest(identity(raw))}
    assert gamma_quality(raw,member)=='INDEXED_METADATA_NOT_EXECUTABLE'
    raw['bestBid']=.7
    assert gamma_quality(raw,member)=='INDEXED_METADATA_NOT_EXECUTABLE'
    raw['description']='changed'
    assert gamma_quality(raw,member)=='DEFINITION_CHANGED_QUARANTINED'


def test_gamma_changed_token_and_closed_market_quarantine(store):
    raw=metadata();member={'market_id':'123','definition_hash':digest(identity(raw))}
    raw['clobTokenIds']='["3","4"]'
    http=SimpleNamespace(get=lambda url:[raw])
    c=Collector({},[member],store,http=http,clock=lambda:AT)
    c.gamma_sample()
    assert store.get('quarantine:123')['reason']=='DEFINITION_CHANGED_QUARANTINED'
    http.get=lambda url: (_ for _ in ()).throw(AssertionError('quarantine must survive'))
    c.gamma_sample()
    raw=metadata();raw['closed']=True
    assert gamma_quality(raw,member)=='CLOSED_OR_PAUSED'


@pytest.mark.parametrize('code',[403,451])
def test_access_circuit_never_retries_and_survives_restart(store,code):
    calls=[]
    def get(url):
        calls.append(url);raise ReadError(f'public_http_{code}:gamma-api.polymarket.com/markets')
    c=Collector({},[{'market_id':'123'}],store,http=SimpleNamespace(get=get),clock=lambda:AT)
    c.gamma_loop();assert len(calls)==1
    c=Collector({},[{'market_id':'123'}],store,http=SimpleNamespace(get=get),clock=lambda:AT)
    c.gamma_loop();assert len(calls)==1


def test_no_order_account_or_real_api_through_reader():
    api=object.__new__(MarketOnlyNH);api.enabled=False
    for endpoint in ('order','deposit','open-interest','order-history','cancel','price'):
        with pytest.raises(ExecutionError,match='collection_endpoint_forbidden'):
            api._call(endpoint,{})
    with pytest.raises(ExecutionError):MarketOnlyNH(enable_demo_orders=True)
    with pytest.raises(ExecutionError):MarketOnlyNH(environment='REAL')


def test_real_settings_pin_panel_and_no_llm_or_orders(tmp_path):
    cfg,panel=load_settings(ROOT/'config/collection.yaml')
    assert len(panel)==13 and not cfg['clob_enabled'] and not cfg['orders_enabled'] and not cfg['llm_enabled']
    assert set(cfg['contracts'])=={'MCLZ26','MCLF27'}
    assert cfg['contracts']['MCLZ26']['stop_collect_at'] < cfg['end_at']


def test_raw_charts_not_marked_completed_and_gaps_persist(store):
    cfg,panel=load_settings(ROOT/'config/collection.yaml')
    api=SimpleNamespace(_secrets=[],last_sent=AT,last_received=AT)
    api.read=lambda name,payload: book(payload['sym']) if name=='bid-price' else {'Occurs1':[]}
    c=Collector(cfg,panel,store,clock=lambda:AT)
    c.nh_sample(api,charts=True)
    chart=[r for r in store.summary()['counts'] if r['stream']=='chart-minute']
    assert len(chart)==2 and all(r['quality']=='RAW_BAR_TIME_NOT_VERIFIED' for r in chart)
    api.last_sent=api.last_received=AT+timedelta(minutes=1)
    c=Collector(cfg,panel,store,clock=lambda:AT+timedelta(minutes=1))
    c.nh_sample(api)
    assert sum(r['rows'] for r in store.summary()['counts'] if r['stream']=='collection_gap')==2


def test_expired_contract_stops_without_stitching(store):
    cfg,panel=load_settings(ROOT/'config/collection.yaml');calls=[]
    at=stamp('2026-11-20T07:00:00Z')
    api=SimpleNamespace(_secrets=[],last_sent=at,last_received=at)
    def read(name,payload):calls.append(payload['sym']);return book(payload['sym'])
    api.read=read
    Collector(cfg,panel,store,clock=lambda:at).nh_sample(api)
    assert calls==['MCLF27'] and store.get('MCLZ26')['status']=='CONTRACT_COLLECTION_ENDED'


def test_failed_contract_has_backoff_and_does_not_starve_other(store):
    cfg,panel=load_settings(ROOT/'config/collection.yaml');calls=[]
    api=SimpleNamespace(_secrets=[],last_sent=AT,last_received=AT)
    def read(name,payload):
        calls.append(payload['sym'])
        if payload['sym']=='MCLZ26':raise ExecutionError('read_failed')
        return book(payload['sym'])
    api.read=read
    c=Collector(cfg,panel,store,clock=lambda:AT)
    c.nh_sample(api);c.nh_sample(api)
    assert calls==['MCLZ26','MCLF27','MCLF27']
    assert store.get('NH')['status']=='READ_CYCLE_PARTIAL'
    assert store.get('retry:MCLZ26:bid-price')['failures']==1
