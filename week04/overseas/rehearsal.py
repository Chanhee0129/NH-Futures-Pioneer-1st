"""Explicit synthetic two-index E2E. Does not read credentials or contact NH/Claude."""
import argparse
from datetime import timedelta
import json
from math import floor,ceil
from pathlib import Path
from .market import make_config,MarketLeg,PairSnapshot
from .provider import IndexScopedTransport
from .reporting import usd_report
from opportunity.engine import OpportunityEngine
from opportunity.synthetic import demo_snapshots
from opportunity.execution import PairExecutor
from opportunity.execution_rehearsal import RehearsalBroker
from opportunity.llm_runtime_context import build_runtime_risk
from llm_bridge.logging import AuditLogger
from llm_bridge.fixtures import FixtureProvider
from llm_bridge.reversion_validator import MarketGroundedValidator
from llm_bridge.decision_adapter import FinalDecisionAdapter
from week04.trading.llm_decision.decision_schema import EvidenceSnapshot


def fixture_candidate():
    metadata={'usdkrw':1355.7,'contracts':{
        'MNQ':{'code':'MNQZ26','name':'Micro E-mini Nasdaq-100','multiplier':2,'tick':.25,'expiry':'2026-12-18'},
        'MES':{'code':'MESZ26','name':'Micro E-mini S&P 500','multiplier':5,'tick':.25,'expiry':'2026-12-18'}}}
    cfg=make_config(metadata,fees={r:{'usd_per_side':1,'source':'SYNTHETIC_TEST_ONLY'} for r in ('MES','MNQ')})
    engine=OpportunityEngine(cfg)
    for original in demo_snapshots():
        stamp=original.stock.bar_end+timedelta(days=1,hours=7);now=stamp+timedelta(seconds=1)
        legs=[]
        for instrument,price in ((cfg.stock,original.stock.close/25),(cfg.index,original.index.close*16)):
            legs.append(MarketLeg(instrument.symbol,stamp,round(price*4)/4,100,
                (floor(price*4)-1)/4,(ceil(price*4)+1)/4,50,50,now))
        result=engine.update(PairSnapshot(now,'synthetic','overseas_test_fixture',*legs))
        if result['status']=='candidate':return engine,result['candidate'],now
    raise ValueError('fixture_candidate_not_generated')


def run(output):
    output=Path(output);output.mkdir(parents=True,exist_ok=False)
    engine,c,now=fixture_candidate()
    log=AuditLogger(output/'llm_audit',clock=lambda:now.isoformat())
    fixture=FixtureProvider();reviewer=MarketGroundedValidator(IndexScopedTransport(fixture),log,mode='MOCK',
        risk_policy=build_runtime_risk(engine.config,c,now))
    snapshot=EvidenceSnapshot(asset_id='US_INDEX_SPREAD',asof=now,knowledge_cutoff=c['model']['reference_time'],
        evidence=[],events=[],coverage='COMPLETE',missing_sources=[])
    try:
        result=reviewer.review(c,engine.config,engine.history,snapshot)
        native=FinalDecisionAdapter.to_native(result,c,now);accepted=engine.accept_decision(native,now)
        if accepted['status']!='reviewed_candidate':raise ValueError('fixture_review_not_accepted')
        broker=RehearsalBroker();broker.set_snapshot(engine.latest)
        with PairExecutor(engine.config,broker,output/'execution.jsonl',now=lambda:now,lock_path=output/'paper.lock') as executor:
            executor.enter(accepted['candidate']);executor.step(engine.latest)
            if executor.phase!='OPEN':raise ValueError('fixture_open_failed')
            executor.force_exit('synthetic_end_of_run');executor.step(engine.latest)
            summary={'kind':'SYNTHETIC_REHEARSAL_ONLY','cash_currency':'USD','candidate_id':c['candidate_id'],
                'decision':result['decision'],'review_status':accepted['status'],'execution':usd_report(executor.summary()),
                'model':'mock:final-v1:us-index-v1','actual_claude_calls':0,'mock_model_calls':len(fixture.calls),
                'nh_orders_sent':0,'paper_orders':broker.orders_sent,'paper_positions':len(broker.positions()),
                'paper_remaining':sum(o['remaining'] for o in broker.orders()),'nh_pair_status':'NOT_VERIFIED'}
        for filename,value in [('candidate.json',c),('assessment.json',result),('reviewed_candidate.json',accepted),
                               ('summary.json',summary)]:
            (output/filename).write_text(json.dumps(usd_report(value),ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(summary,ensure_ascii=False,indent=2));return summary
    finally:log.close()


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',required=True)
    run(p.parse_args().output)
