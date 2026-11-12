"""Bounded real-feed/Paper owner loop. This module cannot transmit NH orders."""
import argparse
from collections import Counter
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import time
from .api import ReadClient
from .preflight import inspect
from .market import (make_config, closed_bars, parse_book, pair_rows, seed,
                     operational_window, gate_diagnostics, verified_fees, KST)
from .evidence import USMacroCollector
from .provider import OverseasDecisionProvider
from .reporting import usd_report
from opportunity.engine import OpportunityEngine
from opportunity.io import RunRecorder
from opportunity.pipeline_commands import PipelineSession
from opportunity.execution_rehearsal import RehearsalBroker
from opportunity.decision_providers import DecisionProviderError
from week04.trading.llm_decision.decision_logger import DecisionLogger


class UnavailableProvider:
    synthetic=False
    model_version='unconfigured:fail-closed'
    llm_calls=0
    def review(self,request):raise DecisionProviderError('configured_model_required')
    def close(self):pass


class BlockedPaperSession:
    """Collect statistics when unknown fees prevent constructing an executor.

    Never replace unknown fees with zero just to start the Paper broker.
    """
    def __init__(self,engine,provider,recorder,clock):
        self.engine=engine;self.provider=provider;self.recorder=recorder;self.clock=clock
    def start(self):pass
    def poll(self):
        event=self.engine.advance_time(self.clock()) if self.engine.history else None
        if event:self.recorder.emit('events',event)
    def raise_if_failed(self):pass
    def capture(self,event):
        if event['type']=='snapshot':self.recorder.emit('observations',event['snapshot'])
        else:
            result=event['result'];self.recorder.emit('events',result)
            if result['status']=='candidate':raise ValueError('unexpected_candidate_without_fee_metadata')
    def disconnect(self,reason):self.engine.invalidate_feed(self.clock(),reason)
    def close(self):self.provider.close()
    def summary(self):
        return {'pipeline_mode':'PAPER_BLOCKED_OBSERVATION','reason':'ACCOUNT_COMMISSIONS_UNVERIFIED',
                'llm_calls':0,'simulated_orders':0,'orders_sent':0,'model_provider':self.provider.model_version,
                'execution_allowed':False}


def paper(args):
    if not 10<=args.duration<=600:raise ValueError('bounded_paper_duration_10_to_600')
    clock=lambda:datetime.now(timezone.utc)
    client=ReadClient()
    metadata=inspect(client)
    config=make_config(metadata,fees=verified_fees(getattr(args,'fee_manifest',None),clock()))
    day=metadata['exchange_session'];operational_window(clock(),day)
    evidence=json.loads(Path(args.bar_clock).read_text(encoding='utf-8'))
    if not 0<=(clock()-datetime.fromisoformat(evidence['verified_at'])).total_seconds()<=86400:
        raise ValueError('bar_clock_evidence_expired')
    rec=RunRecorder(args.output,Path(__file__).parents[1],'overseas_paper',
        {'engine':config.to_dict(),'currency':'USD','original_max_gross_krw':100000000,
         'usdkrw':metadata['usdkrw'],'execution_allowed':False})
    rec.write_json('preflight.json',metadata)
    log=DecisionLogger(rec.directory/'macro_store')
    collector=USMacroCollector(log,rec.directory/'evidence.latest.json')
    session=None;engine=None;summary={};error=None;counts=Counter();zs=[];diagnostics=None
    seen={r:{} for r in ('MES','MNQ')}
    try:
        collector.poll_once();collector.start()
        provider=(OverseasDecisionProvider(config,evidence_path=rec.directory/'evidence.latest.json',
                    collector=collector,audit_dir=rec.directory/'llm_audit',env_file=args.llm_env,clock=clock)
                  if args.llm_env else UnavailableProvider())
        engine=OpportunityEngine(config)
        if any(i.fee_per_contract is None for i in (config.stock,config.index)):
            session=BlockedPaperSession(engine,provider,rec,clock)
        else:
            session=PipelineSession(config,engine,RehearsalBroker(),provider,rec,base=rec.directory,mode='paper',clock=clock)
        session.start()
        started=time.monotonic();next_sample=0
        while time.monotonic()-started<args.duration:
            operational_window(clock(),day)
            if engine.history:session.poll()
            session.raise_if_failed()
            if time.monotonic()<next_sample:
                time.sleep(.05);continue
            bars={};books={}
            for root in ('MNQ','MES'):
                code=metadata['contracts'][root]['code'];at=clock().astimezone(KST)
                raw=client.chart(code,at-timedelta(days=1),at)
                bars[root]=closed_bars(raw,root,client.last_received,evidence,day)
                for stamp,leg in bars[root].items():
                    signature=(leg.close,leg.volume)
                    if stamp in seen[root] and seen[root][stamp]!=signature:
                        raise ValueError('closed_bar_revision')
                    seen[root][stamp]=signature
            quote_error=None
            for root in ('MNQ','MES'):
                code=metadata['contracts'][root]['code']
                raw=client.read('bid-price',{'exch_cd':'FCME','sym':code})
                try:books[root]=parse_book(raw,code,client.last_received,day)
                except ValueError as exc:
                    quote_error=str(exc)
                    rec.emit('events',{'status':'quote_blocked','reason':quote_error,'symbol':code,
                        'received_at':client.last_received.isoformat(),'vendor_quote_time':raw.get('qt_rcv_tm'),
                        'vendor_business_date':raw.get('biz_dt')})
                    break
            if quote_error:
                counts[quote_error]+=1
                if not isinstance(session,BlockedPaperSession):raise ValueError(quote_error)
                # No executor exists in this observation-only branch. Invalidate all
                # old quotes, then permit later valid observations; never approve.
                if engine.history:engine.invalidate_feed(clock(),quote_error)
                next_sample=time.monotonic()+1
                continue
            now=clock();history=pair_rows(bars,now);live=pair_rows(bars,now,books=books)
            if not live:raise ValueError('no_aligned_closed_bars')
            row=live[-1]
            if not engine.history:rec.emit('events',seed(engine,history[:-1],now,day))
            # A missed minute cannot be silently compressed into a consecutive return.
            if (row.stock.bar_end-engine.history[-1].stock.bar_end).total_seconds()>60:
                raise ValueError('live_bar_gap_requires_new_session')
            result=(engine.refresh_quotes(row) if row.stock.bar_end==engine.history[-1].stock.bar_end else engine.update(row))
            diagnostics=gate_diagnostics(config,row,metadata['usdkrw'])
            counts[result['reason']]+=1
            if 'metrics' in result:
                zs.append(result['metrics']['z_score'])
                rec.emit('events',{'status':'overseas_gates','observed_at':now.isoformat(),
                    'metrics':result['metrics'],'gates':diagnostics})
            session.capture({'type':'snapshot','snapshot':row.to_dict()})
            session.capture({'type':'engine','result':result})
            session.poll()
            next_sample=time.monotonic()+1
    except Exception as exc:
        error=type(exc).__name__
        # Locally generated errors are fixed codes; API exceptions never carry response bodies.
        rec.emit('events',{'status':'overseas_run_blocked','error_type':error,
                          'reason':str(exc) if type(exc) is ValueError else 'runtime_failure'})
        if session:session.disconnect('overseas_feed_or_runtime_failed')
    finally:
        summary.update(beta=engine.model['beta'] if engine and engine.model else None,
            r_squared=engine.model['r_squared'] if engine and engine.model else None,
            z_first=zs[0] if zs else None,z_last=zs[-1] if zs else None,
            z_min=min(zs) if zs else None,z_max=max(zs) if zs else None,
            z_entry_band_observations=sum(2<=abs(z)<3.5 for z in zs),
            aligned_history_bars=len(engine.history) if engine else 0,gate_counts=dict(counts),
            natural_candidates=counts.get('spread_excursion',0),independent_gates=diagnostics)
        if session:
            session.close();summary['pipeline']=usd_report(session.summary())
        joined=collector.close()
        summary.update(evidence=collector.summary(),collector_joined=joined,error_type=error,
            currency='USD',execution_mode='PAPER',nh_orders_sent=0,nh_fills=0,nh_closes=0,
            pair_demo_status='NOT_VERIFIED',pair_demo_blockers=['PAIR_ORDER_ADAPTER_NOT_VERIFIED',
                'ACCOUNT_COMMISSION_AND_MARGIN_UNVERIFIED'],bar_clock_status=evidence.get('status'))
        if joined:log.close()
        # Read-only post-run reconciliation is distinct from simulated execution.
        try:
            summary['nh_account_after']={'positions':len(client.positions()),'pending_orders':len(client.orders(pending=True)),
                                        'orders_today':len(client.orders())}
        except Exception as exc:summary['nh_account_after']={'status':'NOT_VERIFIED','error_type':type(exc).__name__}
        rec.write_json('overseas_summary.json',summary)
        rec.finish(error=error,execution=summary)
    print(json.dumps(summary,ensure_ascii=False,indent=2))
    return summary


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('command',choices=['check','paper','demo'])
    p.add_argument('--duration',type=int,default=300)
    p.add_argument('--output')
    p.add_argument('--bar-clock')
    p.add_argument('--llm-env',help='Approved existing Claude env file; never used for NH auth')
    p.add_argument('--fee-manifest',help='Optional current-session account-confirmed USD commissions; no defaults')
    args=p.parse_args()
    if args.command=='demo':
        p.error('overseas two-leg DEMO adapter/account fees/margin/fill recovery NOT VERIFIED; no orders sent')
    if args.command=='check':
        print(json.dumps(inspect(ReadClient()),ensure_ascii=False,indent=2));return
    if not args.bar_clock:p.error('--bar-clock is required after live clock calibration')
    paper(args)


if __name__=='__main__':
    try:main()
    except Exception as exc:
        # YAML/HTTP exceptions can contain credentials. Never print their values.
        print(json.dumps({'status':'BLOCKED','error_type':type(exc).__name__,'orders_sent':0}))
        raise SystemExit(1) from None
