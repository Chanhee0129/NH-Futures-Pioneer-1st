"""Default: admission report only. --execute requires an explicit private DEMO approval file."""
import argparse
import asyncio
from datetime import datetime,timedelta,timezone,date
import json
import math
import re
from pathlib import Path
from week05.models import Instrument,Quote,EdgeEvidence,instant
from week05.data.dataset import load,write
from week05.collect_data import DemoClient
from week05.execution.nh import NHBroker
from week05.execution.journal import Journal
from week05.execution.engine import TradingEngine
from week05.execution.feed import MarketFeed
from week05.features import reaction,carry_forward_pre_bars
from week05.strategies import Parameters,candidates
from week05.backtest.costs import Costs
from week05.llm.engine import ConfiguredProvider,DecisionEngine,context
from week05.risk import Limits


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
    if not re.fullmatch(r'M6B[HMUZ]\d{2}',str(config.get('symbol',''))):
        reasons.append('RESEARCH_DEMO_M6B_SYMBOL_REQUIRED')
    try:
        date.fromisoformat(config.get('expiry_date',''))
    except (ValueError,TypeError):
        reasons.append('EXPIRY_REQUIRED')
    return reasons


TRAIN_STATS=Path(__file__).resolve().parent/'results'/'gbp48_train_stats.json'


def load_edge(config):
    path=config.get('edge_evidence_file')
    if not path:return None,'EDGE_EVIDENCE_MISSING'
    try:
        edge=EdgeEvidence(**json.loads(Path(path).read_text(encoding='utf-8')))
    except (OSError,ValueError,TypeError):
        return None,'EDGE_EVIDENCE_UNREADABLE'
    if edge.synthetic:return None,'EDGE_EVIDENCE_SYNTHETIC'
    if not edge.validation_passed or edge.independent_events<12:return None,'EDGE_NOT_VALIDATED_OOS'
    return edge,None


def llm_demo_admission(config):
    """LLM_DECISION on the NH DEMO server never inherits the research-demo edge bypass."""
    reasons=admission(config)
    if not re.fullmatch(r'M6B[HMUZ]\d{2}',str(config.get('symbol',''))):
        reasons.append('M6B_SYMBOL_REQUIRED')
    if config.get('edge_evidence_file'):
        _,reason=load_edge(config)
        if reason:reasons.append(reason)
    return sorted(set(reasons))


def load_train_stats(path=TRAIN_STATS):
    """Train-split GBP48 aggregates only; refuses files that carry validation or test data."""
    try:
        stats=json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError,ValueError):
        return None
    for key in ('existing_rule','train_selected_rule'):
        block=stats.get(key) or {}
        if block.get('split')!='train' or block.get('validation_used') or block.get('test_used'):
            raise ValueError('NON_TRAIN_STATS_FORBIDDEN_IN_MODEL_INPUT')
    return {'available_at':stats['available_at'],'source':stats['source'],'split':'train',
            'existing_rule':stats['existing_rule'],'train_selected_rule':stats['train_selected_rule'],
            'caveat':'historical train aggregates; no validated edge; not an order instruction'}


EXPLORATION_KIND='LLM_RESEARCH_EXPLORATION_DEMO'
EXPLORATION_LIMITS=Limits(max_contracts=1,entries_per_day=1)
SAFETY_RECORD=Path(__file__).resolve().parent/'runtime'/'safety_suite_record.json'


def _git_head():
    import subprocess
    root=Path(__file__).resolve().parents[1]
    head=subprocess.run(['git','rev-parse','HEAD'],cwd=root,capture_output=True,text=True).stdout.strip()
    dirty=subprocess.run(['git','status','--porcelain','--','week05'],cwd=root,capture_output=True,text=True).stdout.strip()
    return head,bool(dirty)


def exploration_admission(config,approval_path,now,*,safety_record=SAFETY_RECORD,git_head=_git_head):
    """Separate, explicit gate for UNVALIDATED-edge LLM DEMO exploration (technical E2E only).

    It never marks the edge as validated. It replaces only EDGE_EVIDENCE_MISSING, and only when a
    user-written approval file for this window and symbol exists and the safety suite passed on
    the exact committed code that is running. Every other DEMO admission condition still applies.
    """
    now=instant(now)
    reasons=[r for r in llm_demo_admission(config) if r not in ('EDGE_EVIDENCE_MISSING',)]
    try:
        approval=json.loads(Path(approval_path).read_text(encoding='utf-8-sig'))
    except (OSError,ValueError,TypeError):
        return sorted(set(reasons+['EXPLORATION_APPROVAL_MISSING'])),None
    if approval.get('kind')!=EXPLORATION_KIND:reasons.append('EXPLORATION_APPROVAL_KIND')
    if approval.get('approved') is not True or not str(approval.get('approved_by_user_statement','')).strip():
        reasons.append('EXPLORATION_NOT_APPROVED_BY_USER')
    if approval.get('acknowledges_unvalidated_edge') is not True:reasons.append('UNVALIDATED_EDGE_NOT_ACKNOWLEDGED')
    if approval.get('symbol')!=config.get('symbol'):reasons.append('EXPLORATION_SYMBOL_MISMATCH')
    if approval.get('max_contracts')!=1 or approval.get('max_entries')!=1:reasons.append('EXPLORATION_SIZE_NOT_ONE')
    try:
        start,end=instant(datetime.fromisoformat(approval['valid_from'])),instant(datetime.fromisoformat(approval['valid_until']))
        if not start<=now<=end:reasons.append('EXPLORATION_WINDOW_CLOSED')
        if end-start>timedelta(hours=4):reasons.append('EXPLORATION_WINDOW_TOO_LONG')
    except (KeyError,ValueError,TypeError):
        reasons.append('EXPLORATION_WINDOW_INVALID')
    try:
        record=json.loads(Path(safety_record).read_text(encoding='utf-8'))
        head,dirty=git_head()
        if record.get('passed') is not True or record.get('failed',1)!=0:reasons.append('SAFETY_SUITE_NOT_PASSED')
        if record.get('commit')!=head or dirty:reasons.append('SAFETY_SUITE_NOT_FOR_RUNNING_CODE')
        if now-instant(datetime.fromisoformat(record['generated_at']))>timedelta(hours=12):reasons.append('SAFETY_SUITE_STALE')
    except (OSError,ValueError,TypeError,KeyError):
        reasons.append('SAFETY_SUITE_MISSING')
    return sorted(set(reasons)),approval


async def run_llm_demo(config,args,*,event,on_status=None,provider=None,client_factory=None,broker_factory=None,
                       exploration_approval=None,now=None,safety_record=SAFETY_RECORD,git_head=_git_head):
    """LLM decides real NH DEMO orders. Blocked before any NH transport unless every gate passes.

    Default: validated OOS edge required. With ``exploration_approval`` (explicit CLI path) the
    separate exploration gate applies instead: 1 contract, 1 entry, edge stays UNVALIDATED.
    """
    exploring=exploration_approval is not None
    if exploring:
        reasons,_=exploration_admission(config,exploration_approval,now or datetime.now(timezone.utc),
                                        safety_record=safety_record,git_head=git_head)
        if reasons:raise ValueError('LLM_EXPLORATION_BLOCKED: '+', '.join(reasons))
        edge=None
    else:
        reasons=llm_demo_admission(config)
        if reasons:
            raise ValueError('LLM_DEMO_BLOCKED: '+', '.join(reasons))
        edge,reason=load_edge(config)
        if reason:raise ValueError('LLM_DEMO_BLOCKED: '+reason)
    import os
    llm=DecisionEngine(provider or ConfiguredProvider(),timeout=min(15.0,float(os.getenv('WEEK05_LLM_TIMEOUT','10'))))
    client=(client_factory or DemoClient)(args.runtime,budget=20000)
    if exploring:
        broker=(broker_factory or NHBroker)(client,config,research_demo=True,explicit_cli_approval=True)
    else:
        broker=(broker_factory or NHBroker)(client,config)
    broker.write_guard()
    if client.authenticate()!='PASS':raise RuntimeError('NH_AUTH_FAILED')
    instrument=Instrument(symbol=config['symbol'],expiry=config['expiry_date'])
    cost=Costs(float(config['commission_per_side_usd']),2,1)
    if exploring and on_status is not None:
        on_status('LLM_EXPLORATION_ADMITTED',datetime.now(timezone.utc),edge='UNVALIDATED',
                  purpose='TECHNICAL_E2E_ONLY',max_contracts=1,max_entries=1)
    return await run_session(event,broker,instrument,cost,args.seconds,args.runtime/'orders.sqlite',
                             labels_verified=config['bar_labels_verified'],edge=edge,llm=llm,on_status=on_status,
                             strategy_params=getattr(args,'strategy_params',None),
                             carry_pre_close=getattr(args,'carry_pre_close',False),
                             history_stats=load_train_stats(),research_demo=exploring,
                             limits=EXPLORATION_LIMITS if exploring else None)


async def run_paper_e2e(config,args,*,event,on_status=None,provider=None):
    """PAPER_E2E_TEST: technical end-to-end check on the NH DEMO server with a real LLM (Codex CLI).

    Only the profitability (EdgeEvidence) gate is separated. Real-account block, M6B-only risk,
    orderable-quantity check, duplicate-order block and stop/time exits stay active. One contract,
    one entry. The strategy verdict remains EXPLORATORY_NO_GO.
    """
    reasons=research_admission(config)
    if reasons:raise ValueError('PAPER_E2E_BLOCKED: '+', '.join(reasons))
    from week05.llm.codex import CodexProvider
    args.runtime.mkdir(parents=True,exist_ok=True)
    llm=DecisionEngine(provider or CodexProvider(args.runtime),timeout=90)
    client=DemoClient(args.runtime,budget=20000)
    broker=NHBroker(client,config,research_demo=True,explicit_cli_approval=True)
    broker.write_guard()
    if client.authenticate()!='PASS':raise RuntimeError('NH_AUTH_FAILED')
    instrument=Instrument(symbol=config['symbol'],expiry=config['expiry_date'])
    cost=Costs(1.0,2,1)
    if on_status is not None:
        on_status('PAPER_E2E_TEST_ASSUMPTIONS',datetime.now(timezone.utc),environment='DEMO',
                  host='https://apidemo.futures.co.kr',quantity=1,max_entries=1,
                  profitability_gate='SEPARATED_FOR_TECHNICAL_E2E',strategy_verdict='EXPLORATORY_NO_GO',
                  llm_provider='codex_cli',llm_timeout_s=90,signal_max_age_s=120)
    return await run_session(event,broker,instrument,cost,args.seconds,args.runtime/'orders.sqlite',
                             labels_verified=True,on_status=on_status,research_demo=True,llm=llm,
                             strategy_params=getattr(args,'strategy_params',None),
                             carry_pre_close=getattr(args,'carry_pre_close',False),
                             history_stats=load_train_stats(),
                             limits=Limits(max_contracts=1,entries_per_day=1,signal_max_age_seconds=120))


async def run_research_demo(config,args,*,event,on_status=None):
    """명시적 CLI 요청으로 해외 모의계좌의 연구용 1계약 매매를 실행합니다."""
    if getattr(args,'demo_orders',False) is not True:
        raise ValueError('EXPLICIT_RESEARCH_DEMO_CLI_REQUIRED')
    reasons=research_admission(config)
    if reasons:
        raise ValueError(', '.join(reasons))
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
    instrument=Instrument(symbol=config['symbol'],expiry=config['expiry_date'])
    cost=Costs(commission,2,1)
    if on_status is not None:
        on_status('RESEARCH_DEMO_ASSUMPTIONS',datetime.now(timezone.utc),
                  environment='DEMO',host='https://apidemo.futures.co.kr',quantity=1,
                  commission_per_side_usd=commission,fee_basis='RESEARCH_ASSUMPTION',
                  edge_basis='EXPERIMENTAL_UNVALIDATED',bar_timestamp_assumption='START_OF_MINUTE')
    return await run_session(event,broker,instrument,cost,args.seconds,args.runtime/'orders.sqlite',
                             labels_verified=True,on_status=on_status,research_demo=True,
                             strategy_params=getattr(args,'strategy_params',None),
                             carry_pre_close=getattr(args,'carry_pre_close',False))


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
                      strategy_params=None,carry_pre_close=False,research_demo=False,history_stats=None,limits=None):
    """Use the same signal and execution rules with either broker."""
    journal = Journal(journal_path)
    try:
        return await _drive_session(event,broker,instrument,cost,session_seconds,journal,
                                    labels_verified,edge,paper,llm,on_status,
                                    strategy_params,carry_pre_close,research_demo,history_stats,limits)
    finally:
        journal.close()


async def _drive_session(event,broker,instrument,cost,seconds,journal,labels_verified,edge,paper,llm,on_status,
                         strategy_params=None,carry_pre_close=False,research_demo=False,history_stats=None,limits=None):
    mode = 'LLM_DECISION' if llm is not None else 'QUANT_BASELINE'
    engine = TradingEngine(broker,journal,instrument,cost,mode,llm,limits or Limits(),paper=paper,research_demo=research_demo)
    feed = MarketFeed(broker,instrument.symbol)
    broker.current_quote = lambda: feed.quote
    params = strategy_params or (Parameters(holding_minutes=edge.holding_minutes) if edge else Parameters())
    if carry_pre_close:
        feed.history_start=event.event_time-timedelta(minutes=60)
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

    async def tick(feed,now):
        nonlocal connected_once,last_minute,next_bar_attempt,first_warning_minute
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
            bars = await asyncio.to_thread(feed.bars,now,labels_verified)
        except (RuntimeError,ValueError,KeyError):
            if first_warning_minute != minute:
                record('MINUTE_BARS_UNAVAILABLE',now)
                first_warning_minute = minute
            return
        decision_time = datetime.now(timezone.utc)
        try:
            if carry_pre_close:
                reaction_data = reaction(bars,event,instrument.symbol,decision_time,carry_pre_close=True)
            else:
                reaction_data = reaction(bars,event,instrument.symbol,decision_time)
            signals,status = candidates(reaction_data,event,instrument,params)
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

        packet = None
        if llm:
            evidence = {'price_reaction':{'available_at':decision_time.isoformat(),'kind':'completed_bars'},
                        'event_schedule':{'available_at':event.schedule_available_at.isoformat(),'source':event.source}}
            if carry_pre_close:
                derived = carry_forward_pre_bars(bars,event,instrument.symbol,decision_time)
                evidence['pre_window_synthetic'] = {
                    'available_at':decision_time.isoformat(),'carry_pre_close':True,
                    'synthetic_minutes':sum(1 for b in derived if getattr(b,'synthetic',False) and getattr(b,'source','')=='CAUSAL_PRE_CLOSE'),
                    'note':'carried pre-release closes are synthetic, not observed or executable prices'}
            if history_stats is not None and instant(history_stats['available_at'])<=decision_time:
                evidence['historical_train_stats'] = history_stats
            portfolio = {'position':engine.state['position'],'unrealized_usd':engine.state['unrealized'],
                         'order_status':'CLEAR','remaining_risk_usd':75+engine.state['day_pnl'],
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
    p.add_argument('--config',type=Path,default=Path('week05/config/demo.example.json'))
    p.add_argument('--mode',choices=['QUANT_BASELINE','LLM_DECISION'],default='QUANT_BASELINE')
    p.add_argument('--execute',action='store_true')
    p.add_argument('--data',type=Path,default=Path('week05/results/market_sample.json'))
    p.add_argument('--event-id',default='consumerpriceinflationukoctober2026')
    p.add_argument('--seconds',type=int,default=7200,
                   help='Bounded session length; default 7200 covers pre-event startup and exits')
    p.add_argument('--runtime',type=Path,default=Path('week05/runtime/demo'))
    p.add_argument('--report',type=Path,default=Path('week05/results/demo_admission.json'),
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
