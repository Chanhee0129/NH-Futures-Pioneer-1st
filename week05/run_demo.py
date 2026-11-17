"""Default: admission report only. --execute requires an explicit private DEMO approval file."""
import argparse
import asyncio
from dataclasses import asdict
from datetime import datetime,timezone
import json
from pathlib import Path
from week05.models import Instrument,Quote,EdgeEvidence,instant
from week05.data.dataset import load,write
from week05.collect_data import DemoClient
from week05.execution.nh import NHBroker
from week05.execution.journal import Journal
from week05.execution.engine import TradingEngine
from week05.execution.feed import MarketFeed
from week05.features import reaction
from week05.strategies import Parameters,candidates
from week05.backtest.costs import Costs
from week05.llm.engine import ConfiguredProvider,DecisionEngine,context


def admission(config):
    reasons=[]
    if config.get('environment')!='DEMO' or config.get('host')!='https://apidemo.futures.co.kr':reasons.append('NON_DEMO_BLOCKED')
    for flag in ('enabled','explicit_demo_approval','instrument_verified','fees_verified','bar_labels_verified'):
        if config.get(flag) is not True:reasons.append(flag.upper()+'_REQUIRED')
    if config.get('commission_per_side_usd') is None:reasons.append('ACTUAL_FEE_UNKNOWN')
    if not config.get('edge_evidence_file'):reasons.append('EDGE_EVIDENCE_MISSING')
    if not config.get('expiry_date'):reasons.append('EXPIRY_NOT_VERIFIED')
    return reasons


async def run(config,args):
    data,_,events=load(args.data)
    event=next(e for e in events if e.event_id==args.event_id)
    if data['synthetic']:raise ValueError('SYNTHETIC_INPUT_FORBIDDEN_IN_NH_MODE')
    edge=EdgeEvidence(**json.loads(Path(config['edge_evidence_file']).read_text(encoding='utf-8')))
    if edge.synthetic or not edge.validation_passed:raise ValueError('UNVALIDATED_EDGE')
    client=DemoClient(args.runtime,budget=20000)
    if client.authenticate()!='PASS':raise RuntimeError('NH_AUTH_FAILED')
    broker=NHBroker(client,config);broker.write_guard()
    journal=Journal(args.runtime/'orders.sqlite')
    instrument=Instrument(symbol=config['symbol'],expiry=config['expiry_date'])
    cost=Costs(config['commission_per_side_usd'],2,1)
    llm=DecisionEngine(ConfiguredProvider()) if args.mode=='LLM_DECISION' else None
    engine=TradingEngine(broker,journal,instrument,cost,args.mode,llm)
    engine.reconcile(datetime.now(timezone.utc))
    feed=MarketFeed(broker,instrument.symbol);last_minute=None
    broker.current_quote=lambda:feed.quote
    async def tick(feed,now):
        nonlocal last_minute
        quote=feed.quote or Quote(instrument.symbol,0,0,now,now)
        if not feed.connected:
            engine.state['blocked']=True;engine.record('WS_DISCONNECTED_ENTRIES_HALTED')
        engine.manage(quote,now)
        if engine.state['blocked'] or engine.state['pending'] or not quote.valid(now):return
        if now<event.event_time or now.date()!=event.event_time.date():return
        minute=now.replace(second=0,microsecond=0)
        if minute==last_minute:return
        last_minute=minute
        # REST/model I/O runs off the socket loop; fresh quotes continue arriving.
        bars=await asyncio.to_thread(feed.bars,now,config['bar_labels_verified'])
        decision_time=datetime.now(timezone.utc)
        try:
            f=reaction(bars,event,instrument.symbol,decision_time)
            cs,_=candidates(f,event,instrument,Parameters(holding_minutes=edge.holding_minutes))
        except ValueError as exc:
            engine.record(str(exc));return
        q=feed.quote
        if q is None or not q.valid(decision_time):engine.record('STALE_BOOK');return
        packet=None
        if llm:
            evidence={'price_reaction':{'available_at':decision_time.isoformat(),'kind':'completed_bars'},
                      'event_schedule':{'available_at':event.schedule_available_at.isoformat(),'source':event.source}}
            portfolio={'position':engine.state['position'],'unrealized_usd':engine.state['unrealized'],
                       'order_status':'CLEAR','remaining_risk_usd':75+engine.state['day_pnl'],
                       'entries_today':engine.state['entries_today'],'entry_cutoff':'17:30 Asia/Seoul'}
            packet=context(event,f,q,portfolio,cs,evidence,decision_time)
        # Engine remains sole order owner. It rejects stale post-model quotes.
        await asyncio.to_thread(engine.on_decision,event,cs,q,edge,decision_time,packet)
    try:await feed.run(args.seconds,tick)
    finally:
        if engine.state['position'] or engine.state['pending']:
            now=datetime.now(timezone.utc)
            q=feed.quote or Quote(instrument.symbol,0,0,now,now)
            engine.exit(q,now,'shutdown-'+now.isoformat(),'PROCESS_SHUTDOWN_EXIT')
            for _ in range(15):
                if not engine.state['pending']:break
                await asyncio.sleep(2)
                engine.poll(datetime.now(timezone.utc))
            engine.record('SHUTDOWN_RECONCILIATION_REQUIRED' if engine.state['position'] or engine.state['pending'] else 'SHUTDOWN_FLAT_CONFIRMED')
        journal.close()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config',type=Path,default=Path('week05/config/demo.example.json'))
    p.add_argument('--mode',choices=['QUANT_BASELINE','LLM_DECISION'],default='QUANT_BASELINE')
    p.add_argument('--execute',action='store_true')
    p.add_argument('--data',type=Path,default=Path('week05/results/market_sample.json'))
    p.add_argument('--event-id',default='consumerpriceinflationukoctober2026')
    p.add_argument('--seconds',type=int,default=300)
    p.add_argument('--runtime',type=Path,default=Path('week05/runtime/demo'))
    args=p.parse_args();config=json.loads(args.config.read_text(encoding='utf-8'));reasons=admission(config)
    report={'mode':args.mode,'status':'BLOCKED' if reasons else 'ADMITTED_NOT_EXECUTED','reasons':reasons,
            'orders_sent':0,'actual_demo_fills':0,'checked_at':datetime.now(timezone.utc).isoformat()}
    write(Path('week05/results/demo_admission.json'),report)
    print(json.dumps(report,ensure_ascii=False,indent=2))
    if not args.execute:return
    if reasons:raise SystemExit('DEMO execution blocked before order transport')
    if not 1<=args.seconds<=7200:raise SystemExit('Use a bounded runtime of 1..7200 seconds')
    asyncio.run(run(config,args))


if __name__=='__main__':main()
