"""Default: admission report only. --execute requires an explicit private DEMO approval file."""
import argparse
import asyncio
from dataclasses import replace
from datetime import datetime,timedelta,timezone,date
import json
import math
import re
from pathlib import Path
from week05_old.models import Instrument,Quote,EdgeEvidence,gbp_instrument
from week05_old.data.dataset import load,write
from week05_old.collect_data import DemoClient
from week05_old.execution.nh import NHBroker
from week05_old.execution.journal import Journal
from week05_old.execution.engine import TradingEngine
from week05_old.execution.feed import MarketFeed
from week05_old.features import reaction
from week05_old.strategies import Parameters,candidates
from week05_old.backtest.costs import Costs
from week05_old.risk import limits_for_instrument
from week05_old.llm.engine import ConfiguredProvider,DecisionEngine,context


def resolve_signal_symbol(execution_symbol,requested):
    if requested is None or requested==execution_symbol:
        return execution_symbol
    if re.fullmatch(r'M6B[HMUZ]\d{2}',execution_symbol) and requested=='6B'+execution_symbol[3:]:
        return requested
    raise ValueError('INVALID_SIGNAL_SYMBOL')


def execution_pre_reference(bars,event,symbol,as_of):
    from week05_old.data.quality import canonical
    from week05_old.models import instant
    as_of=instant(as_of)
    rows,_=canonical(b for b in bars if b.symbol==symbol and not b.synthetic and b.label_verified and
                     event.event_time-timedelta(minutes=60)<=b.start<event.event_time and
                     b.end<=event.event_time and b.available_at<=as_of)
    if not rows:
        raise ValueError('MISSING_EXECUTION_PRE_REFERENCE')
    return rows[-1].close,rows[-1].start


def map_execution_structure(signals,reference_price):
    return [replace(signal,structure_price=reference_price) for signal in signals]


def admission(config):
    reasons=[]
    if config.get('environment')!='DEMO' or config.get('host')!='https://apidemo.futures.co.kr':reasons.append('NON_DEMO_BLOCKED')
    for flag in ('enabled','explicit_demo_approval','instrument_verified','fees_verified','bar_labels_verified'):
        if config.get(flag) is not True:reasons.append(flag.upper()+'_REQUIRED')
    if config.get('commission_per_side_usd') is None:reasons.append('ACTUAL_FEE_UNKNOWN')
    if not config.get('edge_evidence_file'):reasons.append('EDGE_EVIDENCE_MISSING')
    if not config.get('expiry_date'):reasons.append('EXPIRY_NOT_VERIFIED')
    return reasons


def research_admission(config):
    reasons=[]
    if config.get('environment')!='DEMO' or config.get('host')!='https://apidemo.futures.co.kr':
        reasons.append('NON_DEMO_BLOCKED')
    if not re.fullmatch(r'(M6B|6B)[HMUZ]\d{2}',str(config.get('symbol',''))):
        reasons.append('RESEARCH_DEMO_GBP_SYMBOL_REQUIRED')
    try:
        date.fromisoformat(config.get('expiry_date',''))
    except (ValueError,TypeError):
        reasons.append('EXPIRY_REQUIRED')
    return reasons


async def run_research_demo(config,args,*,event,on_status=None):
    """명시적 CLI 요청으로 해외 모의계좌의 연구용 1계약 매매를 실행합니다."""
    if getattr(args,'demo_orders',False) is not True:
        raise ValueError('EXPLICIT_RESEARCH_DEMO_CLI_REQUIRED')
    reasons=research_admission(config)
    if reasons:
        raise ValueError(', '.join(reasons))
    signal_symbol=resolve_signal_symbol(config['symbol'],getattr(args,'signal_symbol',None))
    commission=getattr(args,'commission_per_side',None)
    if commission is None:
        commission=config.get('commission_per_side_usd')
    if commission is None:
        commission=1.0
    try:
        commission=float(commission)
    except (ValueError,TypeError):
        raise ValueError('INVALID_RESEARCH_COMMISSION') from None
    if not math.isfinite(commission) or commission<0:
        raise ValueError('INVALID_RESEARCH_COMMISSION')
    client=DemoClient(args.runtime,budget=20000)
    broker=NHBroker(client,config,research_demo=True,explicit_cli_approval=True)
    broker.write_guard()
    if client.authenticate()!='PASS':raise RuntimeError('NH_AUTH_FAILED')
    instrument=gbp_instrument(config['symbol'],config['expiry_date'])
    cost=Costs(commission,2,1)
    if on_status is not None:
        on_status('RESEARCH_DEMO_ASSUMPTIONS',datetime.now(timezone.utc),
                  environment='DEMO',host='https://apidemo.futures.co.kr',quantity=1,
                  commission_per_side_usd=commission,fee_basis='RESEARCH_ASSUMPTION',
                  edge_basis='EXPERIMENTAL_UNVALIDATED',bar_timestamp_assumption='START_OF_MINUTE')
    if signal_symbol!=instrument.symbol or instrument.product=='6B':
        check_feed=MarketFeed(broker,instrument.symbol)
        check_feed.signal_symbol=signal_symbol
        check_feed.history_start=event.event_time-timedelta(minutes=60)
        checked_bars=await asyncio.to_thread(check_feed.bars,datetime.now(timezone.utc),True)
        checked_at=datetime.now(timezone.utc)
        known=[bar for bar in checked_bars if bar.available_at<=checked_at and bar.end<=checked_at]
        if not known:
            raise RuntimeError('SIGNAL_DATA_UNAVAILABLE')
        if on_status is not None:
            on_status('SIGNAL_DATA_READY',checked_at,signal_symbol=signal_symbol,
                      execution_symbol=instrument.symbol,completed_bars=len(known),
                      latest_bar_start=max(bar.start for bar in known).isoformat())
    return await run_session(event,broker,instrument,cost,args.seconds,args.runtime/'orders.sqlite',
                             labels_verified=True,on_status=on_status,research_demo=True,
                             strategy_params=getattr(args,'strategy_params',None),
                             carry_pre_close=getattr(args,'carry_pre_close',False),signal_symbol=signal_symbol,
                             rules_only=getattr(args,'rules_only',False))


async def run(config,args,*,event=None,on_status=None):
    data,_,events=load(args.data)
    if event is None:
        event=next(e for e in events if e.event_id==args.event_id)
    if data['synthetic']:raise ValueError('SYNTHETIC_INPUT_FORBIDDEN_IN_NH_MODE')
    edge=EdgeEvidence(**json.loads(Path(config['edge_evidence_file']).read_text(encoding='utf-8')))
    if edge.synthetic or not edge.validation_passed:raise ValueError('UNVALIDATED_EDGE')
    client=DemoClient(args.runtime,budget=20000)
    if client.authenticate()!='PASS':raise RuntimeError('NH_AUTH_FAILED')
    broker=NHBroker(client,config);broker.write_guard()
    instrument=Instrument(symbol=config['symbol'],expiry=config['expiry_date'])
    cost=Costs(config['commission_per_side_usd'],2,1)
    llm=DecisionEngine(ConfiguredProvider()) if args.mode=='LLM_DECISION' else None
    return await run_session(event,broker,instrument,cost,args.seconds,args.runtime/'orders.sqlite',
                             labels_verified=config['bar_labels_verified'],edge=edge,llm=llm,on_status=on_status,
                             strategy_params=getattr(args,'strategy_params',None),
                             carry_pre_close=getattr(args,'carry_pre_close',False))


async def run_session(event,broker,instrument,cost,session_seconds,journal_path,*,
                      labels_verified,edge=None,paper=False,llm=None,on_status=None,
                      strategy_params=None,carry_pre_close=False,research_demo=False,signal_symbol=None,rules_only=False):
    """Use the same signal and execution rules with either broker."""
    journal = Journal(journal_path)
    try:
        return await _drive_session(event,broker,instrument,cost,session_seconds,journal,
                                    labels_verified,edge,paper,llm,on_status,
                                    strategy_params,carry_pre_close,research_demo,signal_symbol,rules_only)
    finally:
        journal.close()


async def _drive_session(event,broker,instrument,cost,seconds,journal,labels_verified,edge,paper,llm,on_status,
                         strategy_params=None,carry_pre_close=False,research_demo=False,signal_symbol=None,rules_only=False):
    signal_symbol=resolve_signal_symbol(instrument.symbol,signal_symbol)
    proxy_signal=signal_symbol!=instrument.symbol
    if proxy_signal and llm is not None:
        raise ValueError('PROXY_SIGNAL_REQUIRES_QUANT_BASELINE')
    mode = 'LLM_DECISION' if llm is not None else 'QUANT_BASELINE'
    limits=limits_for_instrument(instrument)
    engine = TradingEngine(broker,journal,instrument,cost,mode,llm,limits=limits,paper=paper,
                           research_demo=research_demo,rules_only=rules_only)
    feed = MarketFeed(broker,instrument.symbol)
    feed.signal_symbol=signal_symbol
    broker.current_quote = lambda: feed.quote
    params = strategy_params or (Parameters(holding_minutes=edge.holding_minutes) if edge else Parameters())
    if carry_pre_close or proxy_signal:
        feed.history_start=event.event_time-timedelta(minutes=60)
    execution_reference=None
    last_minute = None
    next_bar_attempt = first_warning_minute = None
    connected_once = False
    first_decision = event.event_time + timedelta(minutes=3)
    last_decision = event.event_time + timedelta(minutes=30)

    def emit(status,when,**fields):
        if on_status is not None:
            on_status(status,when,**fields)

    def record(status,when,**fields):
        engine.record(status,**fields)
        emit(status,when,**fields)

    now = datetime.now(timezone.utc)
    emit(await asyncio.to_thread(engine.reconcile,now),now)
    record('STRATEGY_PARAMETERS',now,z_threshold=params.z_threshold,holding_minutes=params.holding_minutes,
           reversal_fraction=params.reversal_fraction,stop_vol_multiplier=params.stop_vol_multiplier,
           carry_pre_close=carry_pre_close)
    record('SIGNAL_SOURCE',now,signal_symbol=signal_symbol,execution_symbol=instrument.symbol,
           structure_reference='EXECUTION_PRE_EVENT_CLOSE' if proxy_signal else 'SIGNAL_PRE_EVENT_CLOSE')
    record('CONTRACT_RISK_PROFILE',now,symbol=instrument.symbol,product=instrument.product,
           tick=instrument.tick,tick_value_usd=instrument.tick_value,multiplier=instrument.multiplier,
           loss_per_trade_usd=limits.loss_per_trade,loss_per_day_usd=limits.loss_per_day,
           max_notional_usd=limits.max_notional,max_contracts=limits.max_contracts)
    record('ENTRY_FILTER_POLICY',now,rules_only=rules_only,
           disabled_filters=['target_cost','spread','notional','trade_loss','daily_entry_loss','entry_count','edge']
           if rules_only else [])

    async def tick(feed,now):
        nonlocal connected_once,last_minute,next_bar_attempt,first_warning_minute,execution_reference
        if feed.connected:
            connected_once = True
        elif connected_once and not engine.state['blocked']:
            engine.state['blocked'] = True
            record('WS_DISCONNECTED_ENTRIES_HALTED',now)

        quote = feed.quote or Quote(instrument.symbol,0,0,now,now)
        status = await asyncio.to_thread(engine.manage,quote,now)
        if status:
            emit(status,now,position=engine.state['position'])
        if engine.state['blocked'] or engine.state['pending'] or not first_decision <= now <= last_decision:
            return
        minute = now.replace(second=0,microsecond=0)
        if minute == last_minute or (next_bar_attempt is not None and now < next_bar_attempt):
            return
        if not feed.connected or not quote.valid(now):
            if first_warning_minute != minute:
                record('WAITING_FOR_FRESH_QUOTE',now)
                first_warning_minute = minute
            return
        next_bar_attempt = now + timedelta(seconds=15)
        try:
            if proxy_signal and execution_reference is None:
                execution_bars=await asyncio.to_thread(feed.bars,now,labels_verified,symbol=instrument.symbol)
                execution_reference=execution_pre_reference(execution_bars,event,instrument.symbol,
                                                           datetime.now(timezone.utc))
                record('EXECUTION_PRE_REFERENCE',datetime.now(timezone.utc),symbol=instrument.symbol,
                       price=execution_reference[0],bar_start=execution_reference[1].isoformat())
            bars = await asyncio.to_thread(feed.bars,now,labels_verified)
        except (RuntimeError,ValueError,KeyError) as exc:
            if first_warning_minute != minute:
                record('MISSING_EXECUTION_PRE_REFERENCE' if str(exc)=='MISSING_EXECUTION_PRE_REFERENCE'
                       else 'MINUTE_BARS_UNAVAILABLE',now)
                first_warning_minute = minute
            return
        decision_time = datetime.now(timezone.utc)
        try:
            if carry_pre_close:
                reaction_data = reaction(bars,event,signal_symbol,decision_time,carry_pre_close=True)
            else:
                reaction_data = reaction(bars,event,signal_symbol,decision_time)
            signals,status = candidates(reaction_data,event,instrument,params)
            if proxy_signal:
                signals=map_execution_structure(signals,execution_reference[0])
        except ValueError as exc:
            if first_warning_minute != minute:
                record(str(exc),decision_time)
                first_warning_minute = minute
            if str(exc) != 'MISSING_BARS':
                last_minute = minute
            return
        last_minute = minute
        if not signals and llm is None:
            record(status,decision_time)
            return
        quote = feed.quote
        if not feed.connected or quote is None or not quote.valid(decision_time):
            record('STALE_BOOK',decision_time)
            return
        if proxy_signal and signals and signals[0].strategy=='continuation':
            side_price=quote.bid if signals[0].side=='LONG' else quote.ask
            sign=1 if signals[0].side=='LONG' else -1
            if sign*(side_price-execution_reference[0])<=0:
                record('EXECUTION_STRUCTURE_NOT_CONFIRMED',decision_time)
                return

        packet = None
        if llm:
            evidence = {'price_reaction':{'available_at':decision_time.isoformat(),'kind':'completed_bars'},
                        'event_schedule':{'available_at':event.schedule_available_at.isoformat(),'source':event.source}}
            portfolio = {'position':engine.state['position'],'unrealized_usd':engine.state['unrealized'],
                         'order_status':'CLEAR','remaining_risk_usd':limits.loss_per_day+engine.state['day_pnl'],
                         'entries_today':engine.state['entries_today'],'entry_cutoff':'17:30 Asia/Seoul'}
            packet = context(event,reaction_data,quote,portfolio,signals,evidence,decision_time)
        if signals:
            emit('SIGNAL',decision_time,strategy=signals[0].strategy,side=signals[0].side)
        status = await asyncio.to_thread(engine.on_decision,event,signals,quote,edge,decision_time,packet)
        emit(status,decision_time,position=engine.state['position'])

    async def settle_pending():
        for _ in range(15):
            if not engine.state['pending'] or not engine.state['pending']['server_id']:
                break
            now = datetime.now(timezone.utc)
            status = await asyncio.to_thread(engine.poll,now)
            emit(status,now,position=engine.state['position'])
            if engine.state['pending']:
                await asyncio.sleep(2)

    try:
        await feed.run(seconds,tick)
    finally:
        if engine.state['pending'] or engine.state['position']:
            await settle_pending()
            if engine.state['position'] and not engine.state['pending']:
                now = datetime.now(timezone.utc)
                quote = feed.quote or Quote(instrument.symbol,0,0,now,now)
                status = await asyncio.to_thread(engine.exit,quote,now,'shutdown-'+now.isoformat(),'PROCESS_SHUTDOWN_EXIT')
                emit(status,now,position=engine.state['position'])
                await settle_pending()
            outcome = 'SHUTDOWN_RECONCILIATION_REQUIRED' if engine.state['position'] or engine.state['pending'] else 'SHUTDOWN_FLAT_CONFIRMED'
            record(outcome,datetime.now(timezone.utc))
    return engine.state.copy()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config',type=Path,default=Path('week05_old/config/demo.example.json'))
    p.add_argument('--mode',choices=['QUANT_BASELINE','LLM_DECISION'],default='QUANT_BASELINE')
    p.add_argument('--execute',action='store_true')
    p.add_argument('--data',type=Path,default=Path('week05_old/results/market_sample.json'))
    p.add_argument('--event-id',default='consumerpriceinflationukoctober2026')
    p.add_argument('--seconds',type=int,default=7200,
                   help='Bounded session length; default 7200 covers pre-event startup and exits')
    p.add_argument('--runtime',type=Path,default=Path('week05_old/runtime/demo'))
    p.add_argument('--report',type=Path,default=Path('week05_old/results/demo_admission.json'),
                   help='Admission report destination; use runtime/ to preserve collected evidence')
    args=p.parse_args();config=json.loads(args.config.read_text(encoding='utf-8'));reasons=admission(config)
    report={'mode':args.mode,'status':'BLOCKED' if reasons else 'ADMITTED_NOT_EXECUTED','reasons':reasons,
            'orders_sent':0,'actual_demo_fills':0,'checked_at':datetime.now(timezone.utc).isoformat()}
    write(args.report,report)
    print(json.dumps(report,ensure_ascii=False,indent=2))
    if not args.execute:return
    if reasons:raise SystemExit('DEMO execution blocked before order transport')
    if not 1<=args.seconds<=7200:raise SystemExit('Use a bounded runtime of 1..7200 seconds')
    asyncio.run(run(config,args))


if __name__=='__main__':main()
