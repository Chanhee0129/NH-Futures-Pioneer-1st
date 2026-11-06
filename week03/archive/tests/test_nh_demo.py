"""Synthetic broker responses only; these tests never authenticate or send orders."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import pytest
from week03.src.execution.nh_demo import (NHBrokerDemo, ExecutionError, UnknownOrder,
    Rejected, validate_order, safe_data, SYMBOL)
from week03.src.execution.demo_roundtrip import DemoRoundTrip, confirmed_fill, check_book, position_snapshot, account_pnl
from week03.src.common import KST


@pytest.fixture
def credentials(tmp_path):
    path=tmp_path/'credentials.yaml'
    path.write_text('paper:\n  overseas:\n    app_key: fake-demo-key\n    app_secret: fake-demo-secret\nreal:\n  overseas:\n    app_key: forbidden-real-key\n    app_secret: forbidden-real-secret\n',encoding='utf-8')
    return path


def payload(**updates):
    return {'qt_div_cd':'1','sym':SYMBOL,'trd_div_cd':'1','glb_ord_tp_cd':'1',
            'ord_qty':'1','ord_pric':'0','stop_pric':'','org_ord_no':'0',**updates}


@pytest.mark.parametrize('change',[{'sym':'MNQZ26'},{'ord_qty':'2'},{'ord_qty':'0'},
    {'glb_ord_tp_cd':'2'},{'qt_div_cd':'2'},{'org_ord_no':'1001'}, {'extra':'value'}])
def test_order_transport_restricts_scope(change):
    with pytest.raises(ExecutionError): validate_order(payload(**change))


def test_real_environment_rejected_before_reading_credentials():
    with pytest.raises(ExecutionError,match='real_account'):
        NHBrokerDemo(contract={'nh_symbol':'MESZ26','tick':.25,'tick_value':1.25,'multiplier':5},environment='REAL',credentials_path='does-not-exist')


def test_changed_demo_host_is_blocked(credentials):
    credentials.write_text('paper:\n  base_url: https://api.futures.co.kr\n',encoding='utf-8')
    with pytest.raises(ExecutionError,match='host'): NHBrokerDemo(contract={'nh_symbol':'MESZ26','tick':.25,'tick_value':1.25,'multiplier':5},credentials_path=credentials)


def test_explicit_flag_and_no_order_retry(credentials):
    calls=[]
    def wire(path,body,token):
        calls.append(path)
        raise TimeoutError()
    api=NHBrokerDemo(contract={'nh_symbol':'MESZ26','tick':.25,'tick_value':1.25,'multiplier':5},credentials_path=credentials,wire=wire,sleep=lambda _:None)
    api._token='fake-token'
    with pytest.raises(ExecutionError,match='explicit'): api.order(1)
    assert calls==[]
    api.enabled=True
    with pytest.raises(UnknownOrder): api.order(1)
    assert len(calls)==1


def test_auth_only_uses_paper_overseas_and_logs_no_secret(credentials,tmp_path):
    def wire(path,body,token):
        assert body['appkey']=='fake-demo-key' and body['appsecret']=='fake-demo-secret'
        return 200,{'access_token':'fake-access-token','token_type':'Bearer'}
    audit=tmp_path/'audit.jsonl'
    api=NHBrokerDemo(contract={'nh_symbol':'MESZ26','tick':.25,'tick_value':1.25,'multiplier':5},credentials_path=credentials,audit_path=audit,wire=wire)
    api.connect()
    text=audit.read_text(encoding='utf-8')
    for secret in ('fake-demo-key','fake-demo-secret','fake-access-token','forbidden-real-key'):
        assert secret not in text
    assert safe_data({'ac_no':'123456789','nested':{'access_token':'x'}})['ac_no']=='[REDACTED]'


def test_read_does_not_accept_order_endpoint(credentials):
    api=NHBrokerDemo(contract={'nh_symbol':'MESZ26','tick':.25,'tick_value':1.25,'multiplier':5},credentials_path=credentials)
    with pytest.raises(ExecutionError,match='read_endpoint'): api.read('order',payload())


def test_gateway_failure_after_order_is_unknown_not_rejected(credentials):
    api=NHBrokerDemo(contract={'nh_symbol':'MESZ26','tick':.25,'tick_value':1.25,'multiplier':5},credentials_path=credentials,enable_demo_orders=True,
        wire=lambda *a:(200,{'errorCode':'EGW032'}),sleep=lambda _:None)
    api._token='fake-token'
    with pytest.raises(UnknownOrder): api.order(1)


@pytest.mark.parametrize('zero',['0','00','00000','000000'])
def test_zero_padded_success_code_from_actual_demo_response(credentials,zero):
    api=NHBrokerDemo(contract={'nh_symbol':'MESZ26','tick':.25,'tick_value':1.25,'multiplier':5},credentials_path=credentials,enable_demo_orders=True,
        wire=lambda *a:(200,{'err_cd':zero,'ord_no':'0000000032'}),sleep=lambda _:None)
    api._token='fake-token'
    assert api.order(1)=='32'


def test_nonzero_business_rejection_is_preserved(credentials):
    api=NHBrokerDemo(contract={'nh_symbol':'MESZ26','tick':.25,'tick_value':1.25,'multiplier':5},credentials_path=credentials,enable_demo_orders=True,
        wire=lambda *a:(200,{'err_cd':'05033','ord_no':'0000000000'}),sleep=lambda _:None)
    api._token='fake-token'
    with pytest.raises(Rejected,match='05033'): api.order(1)


def test_read_rate_limit_retry_does_not_turn_http_200_into_success(credentials):
    replies=iter([(200,{'errorCode':'EGW036'}),(200,{'nrec':'0'})])
    api=NHBrokerDemo(contract={'nh_symbol':'MESZ26','tick':.25,'tick_value':1.25,'multiplier':5},credentials_path=credentials,wire=lambda *a:next(replies),sleep=lambda _:None)
    api._token='fake-token'
    assert api.read('open-interest',{})['nrec']=='0'


def test_missing_occurs_is_not_flat_without_zero_count(credentials):
    api=NHBrokerDemo(contract={'nh_symbol':'MESZ26','tick':.25,'tick_value':1.25,'multiplier':5},credentials_path=credentials,wire=lambda *a:(200,{'nrec':'1'}),sleep=lambda _:None)
    api._token='fake-token'
    with pytest.raises(ExecutionError,match='incomplete'): api.positions()


class Clock:
    def __init__(self): self.value=datetime(2026,11,2,0,45,tzinfo=timezone.utc)
    def __call__(self): return self.value
    def sleep(self,seconds): self.value+=timedelta(seconds=seconds)


class FakeBroker:
    identity='fake-account-fingerprint'
    def __init__(self,clock):
        self.clock=clock; self.net=0; self.history=[]; self.sent=[]; self.pending=[]
        self.fail_after_side=None; self.read_failures=0; self.send_without_effect=False
        self.bad_fill_price=False; self.crash_after_side=None
    def connect(self): pass
    def read(self,name,body):
        if name=='deposit': return {'cur_cd':'USD','ord_psb_amt':'100000','fee':'0'}
        if name=='orderable-quantity': return {'cur_cd':'USD','new_buy_ord_psb_qty':'34'}
        if name=='bid-price': return {'sym':SYMBOL,'bid_pric_1':'7644.25','ask_pric_1':'7644.50',
            'bid_qty_1':'10','ask_qty_1':'10','qt_rcv_tm':self.clock().astimezone(KST).strftime('%H%M%S')}
        raise AssertionError(name)
    def rows(self,*args): return [{'occurs1_prd_cd':'MES','occurs1_trd_tm_inf':'08:00 ~ 07:00'}]
    def orders(self,pending=False):
        if self.sent and self.read_failures:
            self.read_failures-=1
            raise ExecutionError('read_outage')
        return deepcopy(self.pending if pending else self.history)
    def positions(self):
        return [] if not self.net else [{'occurs1_sym':SYMBOL,'occurs1_trd_tp':'1' if self.net>0 else '2',
            'occurs1_opint_qty':str(abs(self.net)),'occurs1_cls_psb_qty':str(abs(self.net))}]
    def order(self,side,**kwargs):
        self.sent.append(side)
        if self.send_without_effect: raise UnknownOrder('unknown')
        self.net+=side
        oid=str(1000+len(self.sent))
        raw_time=self.clock().astimezone(KST).strftime('%Y%m%d%H%M%S')
        price='0' if self.bad_fill_price else ('7644.50' if side==1 else '7644.25')
        self.history.append({'occurs1_ord_no':oid,'occurs1_sym':SYMBOL,'occurs1_trd_tp':'1' if side==1 else '2',
            'occurs1_ord_qty':'1','occurs1_exec_qty':'1','occurs1_ord_rem_qty':'0',
            'occurs1_exec_pric':price,'occurs1_ord_avg_pric':'0','occurs1_exec_tm':raw_time,
            'occurs1_ord_rcv_tm':raw_time,'occurs1_med_div':'R','occurs1_ord_sts':'6'})
        if self.crash_after_side==side: raise KeyboardInterrupt()
        if self.fail_after_side==side: raise UnknownOrder('response_lost')
        return oid


def master():
    return {'selected_rows':[{'code':SYMBOL,'ExchName':'FCME','yymm':'202612','tsiz':'.25','tval':'1.25'}]}


def runner(tmp_path,broker,clock):
    return DemoRoundTrip(broker,tmp_path/'run',clock=clock,sleep=clock.sleep,master=master)


def test_roundtrip_confirms_both_fills_and_flat(tmp_path):
    c=Clock(); b=FakeBroker(c); r=runner(tmp_path,b,c)
    state=r.run()
    assert b.sent==[1,-1] and b.net==0
    assert state['safe_to_stop'] and state['verification']=='PASS'
    assert state['gross_pnl_usd']==-1.25 and state['net_pnl_usd'] is None
    assert state['legs']['entry']['fill']['native_execution_id'] is None
    with pytest.raises(ExecutionError,match='already_complete'): r.run(resume=True)
    assert b.sent==[1,-1]


@pytest.mark.parametrize('side',[1,-1])
def test_lost_response_reconciles_without_resubmission(tmp_path,side):
    c=Clock(); b=FakeBroker(c); b.fail_after_side=side
    state=runner(tmp_path,b,c).run()
    assert state['safe_to_stop'] and b.sent==[1,-1]


def test_unresolved_request_is_never_repeated(tmp_path):
    c=Clock(); b=FakeBroker(c); b.send_without_effect=True
    r=runner(tmp_path,b,c)
    with pytest.raises(ExecutionError,match='unresolved'): r.run()
    assert b.sent==[1] and not r.state['safe_to_stop']
    with pytest.raises(ExecutionError,match='unresolved'): runner(tmp_path,b,c).run(resume=True)
    assert b.sent==[1]


@pytest.mark.parametrize('side',[1,-1])
def test_restart_after_send_recovers_existing_position(tmp_path,side):
    c=Clock(); b=FakeBroker(c); b.crash_after_side=side
    with pytest.raises(KeyboardInterrupt): runner(tmp_path,b,c).run()
    b.crash_after_side=None
    state=runner(tmp_path,b,c).run(resume=True)
    assert state['safe_to_stop'] and b.sent==[1,-1]


def test_preexisting_position_blocks_entry(tmp_path):
    c=Clock(); b=FakeBroker(c); b.net=1
    with pytest.raises(ExecutionError,match='not_flat'): runner(tmp_path,b,c).run()
    assert not b.sent


def test_foreign_pending_order_blocks_entry(tmp_path):
    c=Clock(); b=FakeBroker(c); b.pending=[{'occurs1_ord_no':'900'}]
    with pytest.raises(ExecutionError,match='not_flat'): runner(tmp_path,b,c).run()
    assert not b.sent


def test_missing_fill_price_does_not_prevent_risk_reducing_exit(tmp_path):
    c=Clock(); b=FakeBroker(c); b.bad_fill_price=True
    state=runner(tmp_path,b,c).run()
    assert state['safe_to_stop'] and b.sent==[1,-1]
    assert state['verification']=='PARTIAL' and state['gross_pnl_usd'] is None


def test_read_outage_after_entry_recovers_then_closes(tmp_path):
    c=Clock(); b=FakeBroker(c); b.read_failures=2
    assert runner(tmp_path,b,c).run()['safe_to_stop']
    assert b.sent==[1,-1]


def test_invalid_fractional_position_is_not_rounded():
    with pytest.raises(ExecutionError,match='quantity'):
        position_snapshot([{'occurs1_opint_qty':'.5'}])


def test_quote_age_and_spread_block_entry():
    c=Clock(); b=FakeBroker(c); book=b.read('bid-price',{})
    check_book(book,c())
    c.sleep(10)
    with pytest.raises(ExecutionError,match='stale'): check_book(book,c())


def test_order_ack_is_not_fill_confirmation():
    leg={'side':1,'submitted_at':Clock()().isoformat()}
    row={'occurs1_sym':SYMBOL,'occurs1_trd_tp':'1','occurs1_ord_qty':'1','occurs1_exec_qty':'0','occurs1_ord_rem_qty':'1'}
    assert confirmed_fill(row,leg,Clock()()) is None


def test_resume_different_account_is_blocked(tmp_path):
    c=Clock(); b=FakeBroker(c); b.crash_after_side=1
    with pytest.raises(KeyboardInterrupt): runner(tmp_path,b,c).run()
    b.identity='different-account'
    with pytest.raises(ExecutionError,match='account_mismatch'): runner(tmp_path,b,c).run(resume=True)
    assert b.sent==[1]


def test_resume_prior_misclassified_success_does_not_resend_entry(tmp_path):
    c=Clock(); b=FakeBroker(c); b.crash_after_side=1
    r=runner(tmp_path,b,c)
    with pytest.raises(KeyboardInterrupt): r.run()
    r.state['legs']['entry']['status']='REJECTED'
    r.state['legs']['entry']['error']='broker_code:00000'
    r.save()
    b.crash_after_side=None
    state=runner(tmp_path,b,c).run(resume=True)
    assert b.sent==[1,-1] and state['safe_to_stop']
    assert state['legs']['entry']['resolved_errors']==['broker_code:00000']


def test_account_pnl_does_not_double_count_futures_fee():
    before={'cur_cd':'USD','fee':'0','etc_fee':'0','fut_fee':'0','cls_pl_amt':'0','dps_aset_amt':'100000'}
    after={'cur_cd':'USD','fee':'4','etc_fee':'0','fut_fee':'4','cls_pl_amt':'-6.25','dps_aset_amt':'99989.75'}
    result=account_pnl(before,after,-6.25)
    assert result['net_pnl_usd']==-10.25 and result['observed_fee_usd']==4
    assert result['fees_verified']
    after['dps_aset_amt']='100989.75'
    assert account_pnl(before,after,-6.25)['net_pnl_usd'] is None


def test_demo_roundtrip_cli_without_flag_cannot_connect(monkeypatch):
    from week03.src.main import main
    def forbidden(*a,**k): raise AssertionError('must not connect')
    monkeypatch.setattr(NHBrokerDemo,'connect',forbidden)
    assert main(['demo-roundtrip'])==2
