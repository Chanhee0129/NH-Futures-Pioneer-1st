"""선정한 매매 매개변수 전달과 과거 종가 보완의 인과성 회귀 검사."""
import asyncio
from dataclasses import replace
from datetime import timedelta

import pytest

from week05_old import run, run_demo
from week05_old.backtest.costs import Costs
from week05_old.execution.feed import MarketFeed
from week05_old.features import carry_forward_pre_bars, reaction
from week05_old.strategies import Parameters
from week05_old.tests.fixtures import Broker, I, NOW, T, bars, edge, event, quote


def test_causal_pre_fill_preserves_originals_and_receipt():
    original=bars()
    seed=replace(original[0],start=T-timedelta(minutes=31),
                 received_at=T-timedelta(minutes=30),available_at=T-timedelta(minutes=30),
                 open=1.299,high=1.299,low=1.299,close=1.299)
    missing=T-timedelta(minutes=30)
    original=[b for b in original if b.start!=missing]
    augmented=carry_forward_pre_bars([seed]+original,event(),I.symbol,NOW)
    filled=next(b for b in augmented if b.start==missing)
    assert filled.open==filled.high==filled.low==filled.close==seed.close
    assert filled.volume==0 and filled.synthetic
    assert filled.received_at==seed.received_at
    assert filled.available_at==T-timedelta(minutes=29)
    assert filled.carried_from_start==seed.start
    assert all(b is original[i] for i,b in enumerate(augmented[1:len(original)+1]))
    assert [b.start for b in augmented if b.source=='CAUSAL_PRE_CLOSE']==[missing]
    assert reaction([seed]+original,event(),I.symbol,NOW,carry_pre_close=True).pre_price==original[28].close


def test_pre_fill_never_uses_a_future_seed_or_fills_post_event():
    original=bars()
    # 결측 첫 시각 이전의 관찰값이 없으면 다음 관찰값을 역으로 사용하지 않습니다.
    with pytest.raises(ValueError,match='MISSING_PRE_WINDOW_SEED'):
        reaction(original[1:],event(),I.symbol,NOW,carry_pre_close=True)
    without_post=[b for b in original if b.start!=T+timedelta(minutes=1)]
    with pytest.raises(ValueError,match='MISSING_BARS'):
        reaction(without_post,event(),I.symbol,NOW,carry_pre_close=True)


def test_future_availability_cannot_be_hidden_by_pre_fill():
    original=bars()
    original[3]=replace(original[3],available_at=NOW+timedelta(seconds=1),received_at=NOW+timedelta(seconds=1))
    with pytest.raises(ValueError,match='LOOKAHEAD_DATA'):
        reaction(original,event(),I.symbol,NOW,carry_pre_close=True)


def test_cli_validates_and_passes_research_parameters(monkeypatch):
    captured={}
    async def start(event,config,args):
        captured['params']=args.strategy_params
        captured['carry']=args.carry_pre_close
    monkeypatch.setattr(run,'start',start)
    run.main(['--event-time','23:55','--z-threshold','2.5','--holding-minutes','5',
              '--reversal-fraction','.25','--stop-vol-multiplier','6','--carry-pre-close'])
    assert captured['params']==Parameters(z_threshold=2.5,holding_minutes=5,
                                          reversal_fraction=.25,stop_vol_multiplier=6)
    assert captured['carry']
    for flag,value in [('--z-threshold','nan'),('--z-threshold','0'),
                       ('--stop-vol-multiplier','inf'),('--stop-vol-multiplier','0')]:
        with pytest.raises(SystemExit):
            run.main(['--event-time','23:55',flag,value])


@pytest.mark.parametrize('explicit,expected_hold',[(False,30),(True,5)])
def test_session_uses_explicit_parameters_or_existing_edge_defaults(tmp_path,monkeypatch,explicit,expected_hold):
    seen={}
    class Clock:
        @classmethod
        def now(cls,tz=None):return NOW
    class Feed:
        def __init__(self,broker,symbol):
            self.quote=quote(); self.connected=True
        def bars(self,*args):return bars()
        async def run(self,seconds,callback):
            seen['history_start']=getattr(self,'history_start',None)
            await callback(self,NOW)
    def features(*args,**kwargs):
        seen['carry']=kwargs.get('carry_pre_close',False)
        return object()
    def signals(features,event,instrument,params):
        seen['params']=params
        return [],'NO_TRADE'
    monkeypatch.setattr(run_demo,'datetime',Clock)
    monkeypatch.setattr(run_demo,'MarketFeed',Feed)
    monkeypatch.setattr(run_demo,'reaction',features)
    monkeypatch.setattr(run_demo,'candidates',signals)
    params=Parameters(z_threshold=2.5,holding_minutes=5,reversal_fraction=.25,stop_vol_multiplier=6) if explicit else None
    asyncio.run(run_demo.run_session(event(),Broker(),I,Costs(.5,2,1),1,tmp_path/'session.sqlite',
                                     labels_verified=True,paper=True,edge=replace(edge(),holding_minutes=30),
                                     strategy_params=params,carry_pre_close=explicit))
    assert seen['params'].holding_minutes==expected_hold
    assert seen['params'].z_threshold==(2.5 if explicit else 1.5)
    assert seen['carry']==explicit
    assert seen['history_start']==(T-timedelta(minutes=60) if explicit else None)


def test_feed_requests_seed_window_with_explicit_date_and_time():
    calls=[]
    class Query:
        def query(self,path,body):
            calls.append((path,body))
            return {'Occurs1':[]},{'received_at':NOW.isoformat()}
    feed=MarketFeed(Query(),I.symbol)
    assert feed.bars(NOW,True)==[]
    assert calls[-1][1]['strt_tm']=='000000'
    feed.history_start=T-timedelta(minutes=60)
    assert feed.bars(NOW,True)==[]
    body=calls[-1][1]
    assert body['inq_strt_dt']=='20261118'
    assert body['strt_tm']=='150000'
    assert body['inq_ed_dt']=='20261118'
    assert body['ed_tm']=='160500'
