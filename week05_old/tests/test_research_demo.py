"""명시적 연구 모의계좌 경로의 권한·도메인·리스크 경계 검사."""
import asyncio
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from week05_old import run,run_demo
from week05_old.backtest.costs import Costs
from week05_old.execution.engine import TradingEngine
from week05_old.execution.journal import Journal
from week05_old.execution.nh import HOST,NHBroker
from week05_old.risk import check_entry
from week05_old.tests.fixtures import Broker,I,NOW,candidate,event,quote


def config():
    return {'environment':'DEMO','host':HOST,'symbol':I.symbol,'expiry_date':I.expiry,
            'enabled':False,'explicit_demo_approval':False,'instrument_verified':False,
            'fees_verified':False,'bar_labels_verified':False,'commission_per_side_usd':None,
            'edge_evidence_file':None}


def test_research_admission_preserves_strict_mode_and_config():
    value=config(); before=dict(value)
    assert run_demo.research_admission(value)==[]
    assert 'EDGE_EVIDENCE_MISSING' in run_demo.admission(value)
    assert 'FEES_VERIFIED_REQUIRED' in run_demo.admission(value)
    assert value==before


@pytest.mark.parametrize('environment,host',[('REAL',HOST),('DEMO','https://api.futures.co.kr')])
def test_research_broker_rejects_real_domain_before_transport(environment,host):
    client=Mock()
    broker=NHBroker(client,{**config(),'environment':environment,'host':host},
                    research_demo=True,explicit_cli_approval=True)
    with pytest.raises(ValueError,match='NON_DEMO'):
        broker.submit(I.symbol,'LONG',1,1.3,'test')
    client.call.assert_not_called()
    client.session.post.assert_not_called()


def test_research_broker_requires_explicit_flag_and_keeps_strict_guard():
    client=Mock()
    with pytest.raises(ValueError,match='CLI_REQUIRED'):
        NHBroker(client,config(),research_demo=True).write_guard()
    with pytest.raises(ValueError,match='APPROVAL_REQUIRED'):
        NHBroker(client,config()).write_guard()
    broker=NHBroker(client,config(),research_demo=True,explicit_cli_approval=True)
    assert broker.synthetic is False
    assert broker.write_guard() is None
    with pytest.raises(ValueError,match='MAX_ONE_CONTRACT'):
        broker.submit(I.symbol,'LONG',2,1.3,'test')
    client.session.post.assert_not_called()


def test_engine_edge_exemption_is_bound_to_authorized_nh_demo_broker(tmp_path):
    journal=Journal(tmp_path/'session.sqlite')
    try:
        with pytest.raises(ValueError,match='AUTHORIZED_NH_DEMO'):
            TradingEngine(NHBroker(Mock(),config()),journal,I,Costs(1,2,1),research_demo=True)
        broker=NHBroker(Mock(),config(),research_demo=True,explicit_cli_approval=True)
        engine=TradingEngine(broker,journal,I,Costs(1,2,1),research_demo=True)
        assert engine.research_demo and not engine.paper
        state={'position':0,'pending':None,'blocked':False,'reconciled':True,'ownership_ok':True,
               'day_pnl':0.,'unrealized':0.,'entries_today':0}
        assert check_entry(candidate(),event(),I,quote(),state,None,4.5,NOW,
                           require_edge=False,allow_research_demo=True)=='PASS'
        assert check_entry(candidate(),event(),I,quote(),state,None,4.5,NOW,
                           require_edge=False)=='UNVERIFIED_OR_INSUFFICIENT_EDGE'
        assert check_entry(replace(candidate(),target_ticks=1),event(),I,quote(),state,None,4.5,NOW,
                           require_edge=False,allow_research_demo=True)=='TARGET_BELOW_COST_BUFFER'
        assert check_entry(candidate(),event(),I,quote(),{**state,'day_pnl':-80},None,4.5,NOW,
                           require_edge=False,allow_research_demo=True)=='DAILY_LOSS_LIMIT'
        assert check_entry(candidate(),event(),I,quote(),{**state,'pending':{'id':'existing'}},None,4.5,NOW,
                           require_edge=False,allow_research_demo=True)=='ORDER_STATE_UNKNOWN'
    finally:
        journal.close()


def test_research_runner_requires_cli_before_authentication(tmp_path,monkeypatch):
    client=Mock()
    monkeypatch.setattr(run_demo,'DemoClient',client)
    args=SimpleNamespace(runtime=tmp_path,demo_orders=False,seconds=1)
    with pytest.raises(ValueError,match='CLI_REQUIRED'):
        asyncio.run(run_demo.run_research_demo(config(),args,event=event()))
    client.assert_not_called()


def test_research_runner_passes_unvalidated_assumptions_to_common_session(tmp_path,monkeypatch):
    client=Mock(); client.authenticate.return_value='PASS'
    monkeypatch.setattr(run_demo,'DemoClient',lambda *args,**kwargs:client)
    seen={}
    async def session(event_arg,broker,instrument,cost,*args,**kwargs):
        assert broker.synthetic is False
        assert broker.research_demo and broker.explicit_cli_approval
        assert cost.commission_per_side==1.0
        seen.update(kwargs)
        return {'entries_today':0,'position':0,'pending':None,'day_pnl':0}
    statuses=[]
    monkeypatch.setattr(run_demo,'run_session',session)
    args=SimpleNamespace(runtime=tmp_path,demo_orders=True,seconds=1,carry_pre_close=True)
    value=config(); before=dict(value)
    asyncio.run(run_demo.run_research_demo(value,args,event=event(),
                on_status=lambda status,when,**fields:statuses.append((status,fields))))
    assert seen['research_demo'] and seen['carry_pre_close']
    assert statuses[0][0]=='RESEARCH_DEMO_ASSUMPTIONS'
    assert statuses[0][1]['fee_basis']=='RESEARCH_ASSUMPTION'
    assert value==before
    client.session.post.assert_not_called()


def test_cli_accepts_research_demo_with_unverified_fee_flags(monkeypatch):
    seen={}
    async def start(event_arg,value,args):
        seen['demo_orders']=args.demo_orders
        seen['config']=value
    monkeypatch.setattr(run,'start',start)
    run.main(['--demo-orders','--event-time','23:55','--z-threshold','1.5','--carry-pre-close'])
    assert seen['demo_orders']
    assert seen['config']['fees_verified'] is False


def test_research_runner_reconciles_fake_nh_entry_and_exit_without_edge(tmp_path,monkeypatch):
    instances=[]
    class Clock:
        @classmethod
        def now(cls,tz=None):return NOW
    class FakeClient:
        def __init__(self,*args,**kwargs):pass
        def authenticate(self):return 'PASS'
    class FakeNHBroker(NHBroker,Broker):
        synthetic=False
        def __init__(self,client,approval,**kwargs):
            NHBroker.__init__(self,client,approval,**kwargs)
            Broker.__init__(self)
            instances.append(self)
        def snapshot(self,*args,**kwargs):return Broker.snapshot(self,*args,**kwargs)
        def order(self,*args):return Broker.order(self,*args)
        def submit(self,*args):
            self.write_guard()
            ack=Broker.submit(self,*args)
            if args[1]=='SHORT':self.fill(price=1.304)
            return ack
    class Feed:
        def __init__(self,broker,symbol):
            self.broker=broker;self.quote=quote();self.connected=True
        def bars(self,*args):return []
        async def run(self,seconds,callback):
            await callback(self,NOW)
            self.broker.fill()
            await callback(self,NOW)
    monkeypatch.setattr(run_demo,'datetime',Clock)
    monkeypatch.setattr(run_demo,'DemoClient',FakeClient)
    monkeypatch.setattr(run_demo,'NHBroker',FakeNHBroker)
    monkeypatch.setattr(run_demo,'MarketFeed',Feed)
    monkeypatch.setattr(run_demo,'reaction',lambda *args,**kwargs:object())
    monkeypatch.setattr(run_demo,'candidates',lambda *args:([candidate()],'CANDIDATE'))
    args=SimpleNamespace(runtime=tmp_path,demo_orders=True,seconds=1)
    state=asyncio.run(run_demo.run_research_demo(config(),args,event=event()))
    assert instances[0].synthetic is False
    assert [order['side'] for order in instances[0].sent]==['LONG','SHORT']
    assert state['position']==0 and state['pending'] is None
    assert state['entries_today']==1
