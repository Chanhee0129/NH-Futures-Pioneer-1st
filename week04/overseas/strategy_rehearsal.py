"""Explicit synthetic M2K/MYM pipeline; no credentials or network capability."""
from copy import deepcopy
from datetime import timedelta
import json
from pathlib import Path
from types import SimpleNamespace

from .market import MarketLeg,PairSnapshot
from .demo_execution import PairExecution,DurableExecution
from .paper_smoke import PaperSmokeBroker
from opportunity.models import EngineConfig,Instrument
from opportunity.engine import OpportunityEngine
from opportunity.synthetic import demo_snapshots
from opportunity.llm_runtime_context import build_runtime_risk
from llm_bridge.fixtures import FixtureProvider
from llm_bridge.logging import AuditLogger
from llm_bridge.reversion_validator import MarketGroundedValidator
from llm_bridge.decision_adapter import FinalDecisionAdapter
from week04.trading.llm_decision.decision_schema import EvidenceSnapshot
from week03.archive.src.execution.nh_demo import number


def candidate_fixture():
    cfg=EngineConfig(naver=Instrument('M2KZ26','Synthetic Micro Russell 2000',5,.1,2,30),
        index=Instrument('MYMZ26','Synthetic Micro Dow Jones',.5,1,2,30),
        max_gross_notional=100000000/1355.7,entry_start='08:15',entry_cutoff='22:20',flatten_time='23:20')
    engine=OpportunityEngine(cfg)
    for source in demo_snapshots():
        end=source.stock.bar_end+timedelta(days=1,hours=7);now=end+timedelta(seconds=1)
        legs=[]
        for instrument,value in ((cfg.stock,source.stock.close/80),(cfg.index,source.index.close*125)):
            price=round(value/instrument.tick_size)*instrument.tick_size
            legs.append(MarketLeg(instrument.symbol,end,price,100,round(price-instrument.tick_size,4),
                round(price+instrument.tick_size,4),50,50,now))
        result=engine.update(PairSnapshot(now,'synthetic','explicit_overseas_fixture',*legs))
        if result['status']=='candidate':return engine,result['candidate'],now
    raise ValueError('SYNTHETIC_FIXTURE_NO_CANDIDATE')


class OfflineClient:
    def __init__(self,at):self.clock=lambda:at
    def rows(self,name,args):return []
    def read(self,name,args):
        if name!='deposit':raise ValueError('OFFLINE_READ_NOT_IMPLEMENTED')
        return {'biz_dt':self.clock().strftime('%Y%m%d'),'cur_cd':'USD'}


def run(out):
    out=Path(out);out.mkdir(parents=True,exist_ok=False)
    engine,c,now=candidate_fixture();provider=FixtureProvider();log=AuditLogger(out/'audit',clock=lambda:now.isoformat())
    reviewer=MarketGroundedValidator(provider,log,mode='MOCK',risk_policy=build_runtime_risk(engine.config,c,now))
    evidence=EvidenceSnapshot(asset_id='US_RUSSELL_DOW_SPREAD',asof=now,knowledge_cutoff=c['model']['reference_time'],
        evidence=[],events=[],coverage='COMPLETE',missing_sources=[])
    review=reviewer.review(c,engine.config,engine.history,evidence)
    native=FinalDecisionAdapter.to_native(review,c,now);accepted=engine.accept_decision(native,now)
    if accepted['status']!='reviewed_candidate':raise ValueError('MOCK_NATIVE_RECHECK_FAILED')
    quotes={l.symbol:{'bid':number(l.bid),'ask':number(l.ask),'bid_qty':50,'ask_qty':50,'at':now} for l in (engine.latest.stock,engine.latest.index)}
    contracts={i.symbol:{'multiplier':i.multiplier} for i in (engine.config.stock,engine.config.index)}
    risk=SimpleNamespace(client=OfflineClient(now),contracts=contracts,books=lambda:quotes,
        exit_book=lambda s:quotes[s],_window=lambda _:None,_envelope=lambda s,p:None)
    broker=PaperSmokeBroker(risk)
    broker.validate_strategy_permit=lambda plan:plan['candidate_id']==c['candidate_id'] and plan.get('fixture') is True
    plan={'purpose':'STRATEGY','environment':'DEMO','execution_id':'synthetic-rehearsal','candidate_id':c['candidate_id'],
          'legs':deepcopy(c['legs']),'fixture':True}
    def price(leg,closing):return {k:leg[k] for k in ('symbol','side','quantity')}|{'limit_price':str(quotes[leg['symbol']]['ask' if leg['side']=='BUY' else 'bid'])}
    execution=PairExecution(broker,DurableExecution(out/'paper-state.json',clock=lambda:now),wait_seconds=0)
    execution.start(plan);execution.enter(price);execution.close(price)
    result={'mode':'SYNTHETIC_MOCK_ONLY','candidate_id':c['candidate_id'],'action':review['decision']['action'],
        'native_decision':native['decision'],'reviewed_candidate':accepted['status'],
        'mock_model_calls':len(provider.calls),'actual_claude_calls':0,'nh_order_requests':0,
        'paper_orders':len(broker.orders),'paper_reconciliation':execution.data['reconciliation'],
        'evidence_ids':review['decision']['evidence_ids'],'STRATEGY_E2E_SUCCESS':False}
    for name,value in [('candidate',c),('assessment',review),('summary',result)]:
        (out/(name+'.json')).write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
    log.close();return result


if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('--out',required=True);a=p.parse_args();print(json.dumps(run(a.out),indent=2))
