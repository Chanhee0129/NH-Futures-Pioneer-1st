"""Connect reviewed native candidates to the existing overseas executor.

One execution worker owns its broker and journal. The Quant owner publishes
immutable snapshots and receives completion events; neither Claude nor broker
network calls run in the websocket callback. Entry capabilities are bound to
native candidate + actual provider response + qualified OOS + current evidence.
"""
from collections import Counter
from copy import deepcopy
from datetime import datetime,timedelta,time
from decimal import Decimal
from queue import Queue,Empty
from pathlib import Path
import threading
import time as wall

from week03.archive.src.common import digest,stamp
from week03.archive.src.execution.nh_demo import number,quantity
from .demo_risk import SmokeRisk
from .demo_execution import DemoOrderPort,DurableExecution,PairExecution,positions,history_rows
from .catalog import account_snapshot,fee_per_side_usd
from .market import KST,session_date,SOURCE
from .qualification import require_qualification
from opportunity.engine import OpportunityEngine
from opportunity.models import MarketLeg,PairSnapshot


def exit_reason(candidate,row,config,opened,now):
    # Same cash-spread rules as native PairExecutor._exit_signal. The domestic
    # WS-source gate is handled by this adapter's verified overseas provenance.
    if now>=stamp(candidate['risk_plan']['flatten_at']):return 'session_flatten'
    if (now-opened).total_seconds()>=config.max_holding_seconds:return 'max_holding_time'
    if row is None or row.source!=SOURCE or row.data_kind!='live_market':return None
    if OpportunityEngine(config)._quote_problem(row,now):return None
    short=candidate['direction']=='SHORT_SPREAD'
    a,b=row.stock,row.index;pa,pb=(a.ask,b.bid) if short else (a.bid,b.ask)
    qa,qb=[l['quantity'] for l in candidate['legs']]
    cash=qa*config.stock.multiplier*pa-qb*config.index.multiplier*pb;f=candidate['frozen_spread']
    if (cash<=f['target_cash_spread']) if short else (cash>=f['target_cash_spread']):return 'spread_target'
    if (cash>=f['stop_cash_spread']) if short else (cash<=f['stop_cash_spread']):return 'spread_stop'
    return None


def verify_review(candidate,provider,now,max_ttl=30):
    """max_ttl is the configured candidate_ttl_seconds; a candidate may never outlive it."""
    if provider.synthetic or 'claude-sonnet-5-5' not in provider.model_version:raise ValueError('ACTUAL_SONNET_REQUIRED')
    if candidate.get('data_kind')!='live_market' or candidate.get('source')!=SOURCE:raise ValueError('REAL_NATIVE_CANDIDATE_REQUIRED')
    ctx=provider.approval_contexts.get(candidate['candidate_id'])
    if not ctx or ctx['response']['decision']!='ENTER':raise ValueError('PROVIDER_APPROVAL_MISSING')
    if not stamp(candidate['created_at'])<=now<stamp(candidate['expires_at']):raise ValueError('ENTRY_TTL')
    if not 1<=max_ttl<=300:raise ValueError('TTL_LIMIT_INVALID')
    if (stamp(candidate['expires_at'])-stamp(candidate['created_at'])).total_seconds()>max_ttl:raise ValueError('TTL_CHANGED')
    if any(candidate[k]!=ctx['original'][k] for k in ('candidate_id','created_at','expires_at','model','direction','legs','frozen_spread','risk_plan','sizing')):
        raise ValueError('APPROVED_CANDIDATE_CHANGED')
    if candidate.get('llm_decision',{}).get('decision_id')!=ctx['response']['decision_id']:
        raise ValueError('DECISION_BINDING_MISMATCH')
    return ctx


def pair_roots(discovery,config):
    """Roots of the configured contracts, resolved from the discovery's selected symbols."""
    roots=[]
    for symbol in (config.stock.symbol,config.index.symbol):
        match=[r for r,item in discovery['contracts'].items() if (item.get('master') or {}).get('code')==symbol]
        if len(match)!=1:raise ValueError('PAIR_NOT_IN_DISCOVERY')
        roots.append(match[0])
    return roots


NO_OOS='COMPETITION_MODE_NO_OOS'


class StrategyRisk(SmokeRisk):
    purpose='STRATEGY'
    def __init__(self,client,discovery,costs,kill_path,config,candidate,provider,oos,collector):
        super().__init__(client,discovery,{'pair':pair_roots(discovery,config)},costs,kill_path)
        self.config,self.candidate,self.provider,self.oos,self.collector=config,candidate,provider,oos,collector
        self.closing=False;self.initial_plan_hash=None

    def _window(self,closing):
        now=self.client.clock();day=session_date(now);local=now.astimezone(KST)
        if not closing:
            if not time.fromisoformat(self.config.entry_start)<=local.time()<time.fromisoformat(self.config.entry_cutoff):
                raise ValueError('STRATEGY_ENTRY_WINDOW')
            if now+timedelta(seconds=self.config.max_holding_seconds)>stamp(self.candidate['risk_plan']['flatten_at']):
                raise ValueError('INSUFFICIENT_EXIT_WINDOW')
        if self.plan and self.plan['session']!=day.isoformat():raise ValueError('SESSION_CHANGED')
        return now,day

    def fresh_row(self,quotes):
        row=PairSnapshot.from_dict(self.candidate['snapshot']);now=self.client.clock()
        legs=[]
        for leg in (row.stock,row.index):
            b=quotes[leg.symbol]
            legs.append(MarketLeg(leg.symbol,leg.bar_end,leg.close,leg.volume,float(b['bid']),float(b['ask']),
                b['bid_qty'],b['ask_qty'],b['at']))
        return PairSnapshot(now,'live_market',SOURCE,*legs)

    def gate(self,row,now):
        verify_review(self.candidate,self.provider,now,self.config.candidate_ttl_seconds)
        # Competition mode (oos None, collector None) is an explicit run option recorded
        # in the plan and summary; it never happens by a missing file.
        if self.oos is not None:require_qualification(self.oos,self.config,now)
        if self.collector is not None:
            snapshot=self.collector.select_snapshot(now)
            if snapshot is None or snapshot.coverage!='COMPLETE':raise ValueError('CURRENT_EVIDENCE_INCOMPLETE')
            # New document versions after the approval require a new review, never
            # silently use the former FOLLOW_QUANT with changed macro information.
            old=self.collector.select_snapshot(stamp(self.candidate['created_at']))
            if old is None or [(e.evidence_id,e.content_hash) for e in old.evidence]!=[(e.evidence_id,e.content_hash) for e in snapshot.evidence]:
                raise ValueError('EVIDENCE_CHANGED_SINCE_REVIEW')
        check=OpportunityEngine(self.config)._trade_evaluation(self.candidate,row,now)
        if not check['ready']:raise ValueError('FINAL_QUANT_'+check['reason'].upper())
        if not self.provider.recheck_risk(self.candidate,row,now):raise ValueError('FINAL_POLICY_RISK')
        sign=1 if self.candidate['direction']=='SHORT_SPREAD' else -1
        loss=sign*(self.candidate['frozen_spread']['stop_cash_spread']-check['cash_spread'])+check['round_trip_cost']
        if not 0<loss<=150:raise ValueError('MAX_POSITION_LOSS_USD')
        return check,loss

    def prepare(self,execution_id):
        now,day=self._window(False)
        if self.kill_path.exists():raise ValueError('KILL_SWITCH')
        if not self.client.authentication.get('demo_scope_confirmed'):raise ValueError('DEMO_SCOPE')
        if not 0<=(now-stamp(self.discovery['at'])).total_seconds()<=86400:raise ValueError('CONTRACT_DISCOVERY_STALE')
        if not 0<=(now-stamp(self.costs['verified_at'])).total_seconds()<=120:raise ValueError('COST_METADATA_STALE')
        snap=account_snapshot(self.client)
        if positions(snap['positions']) or snap['pending']:raise ValueError('ACCOUNT_NOT_FLAT')
        quotes=self.books();check,loss=self.gate(self.fresh_row(quotes),self.client.clock())
        dep=snap['deposit'];fx=float(number(dep['ref_exrt']));margin=Decimal(0);legs=[]
        if abs(self.config.max_gross_notional*fx-100000000)>1:raise ValueError('FX_CHANGED_RECONFIGURE')
        for source in self.candidate['legs']:
            c=self.contracts[source['symbol']];root=c['comd'];item=self.discovery['contracts'][root]
            if item['status']!='READ_VERIFIED' or item['hours']['occurs1_trd_tm_inf']!='08:00 ~ 07:00':raise ValueError('PRODUCT_SESSION_UNVERIFIED')
            expiry=next(x for x in item['expiry'] if x['occurs1_sym']==source['symbol'])
            for field in ('occurs1_exp_dt','occurs1_fst_ntf_dt'):
                if (datetime.strptime(expiry[field],'%Y%m%d').date()-day).days<=7:raise ValueError('EXPIRY_OR_DELIVERY_WINDOW')
            m=self.costs['margins'].get(root)
            if not m or datetime.strptime(m['apl_dt'],'%Y%m%d').date()>day or number(m['ctr_mrgn_amt'])<=0:raise ValueError('MARGIN_UNVERIFIED')
            margin+=source['quantity']*number(m['ctr_mrgn_amt'])
            configured=self.config.stock.fee_per_contract if source['symbol']==self.config.stock.symbol else self.config.index.fee_per_contract
            if number(fee_per_side_usd(root,self.costs))!=number(configured):
                raise ValueError('FEE_CHANGED_RECONFIGURE')
            b=quotes[source['symbol']]
            if (b['ask']-b['bid'])/number(c['tick'])>3:raise ValueError('SPREAD_COST')
            legs.append({**source,'root':root,'tick':c['tick'],'anchor_mid':str((b['ask']+b['bid'])/2)})
        if number(dep['ord_psb_amt'])<margin*2+100:raise ValueError('MARGIN_INSUFFICIENT')
        legs.sort(key=lambda l:min(quotes[l['symbol']]['bid_qty'],quotes[l['symbol']]['ask_qty'])/l['quantity'])
        self.plan={'purpose':'STRATEGY','environment':'DEMO','execution_id':execution_id,
            'candidate_id':self.candidate['candidate_id'],'session':day.isoformat(),
            'created_at':self.candidate['created_at'],'entry_deadline':self.candidate['expires_at'],
            'exit_deadline':self.candidate['risk_plan']['flatten_at'],'legs':legs,
            'beta':self.candidate['model']['beta'],'usdkrw':fx,'fx_at':self.client.clock().isoformat(),
            'hedge_basis':{'primary_symbol':self.config.stock.symbol,'hedge_symbol':self.config.index.symbol},
            'margin_requirement_usd':str(margin),'max_requests':12,'price_protection_ticks':10,
            'max_position_loss_usd':150,'projected_stop_loss_usd':loss,'round_trip_cost_usd':check['round_trip_cost'],
            'candidate_hash':digest(self.candidate),'oos_report_hash':self.oos['report_hash'] if self.oos is not None else NO_OOS,
            'gates_disabled':[g for g,off in (('intraday_oos_qualification',self.oos is None),('macro_event_evidence',self.collector is None)) if off],
            'model_version':self.provider.model_version,'decision_id':self.candidate['llm_decision']['decision_id']}
        self.initial_plan_hash=digest(self.plan)
        return self.plan

    def validate_plan(self,plan):
        return digest(plan)==self.initial_plan_hash and verify_review(self.candidate,self.provider,self.client.clock(),self.config.candidate_ttl_seconds) is not None

    def _envelope(self,symbol,price):
        # Long holding periods cannot use the smoke test's fixed entry-price box
        # for liquidation. Close orders still use a freshly verified one-tick
        # marketable LIMIT and exact held quantity, never an unbounded market order.
        if not self.closing:super()._envelope(symbol,price)

    def price_request(self,leg,closing):
        self.closing=closing
        return super().price_request(leg,closing)

    def authorize(self,req,closing):
        self.closing=closing
        result=super().authorize(req,closing)
        return result

    def final_entry_check(self,req,quotes,account):
        # Account/orderable requests can consume several seconds. Re-run Quant,
        # evidence, costs and TTL on exactly the final quote pair used by the port.
        if digest(self.plan)!=self.initial_plan_hash:raise ValueError('STRATEGY_PLAN_CHANGED')
        leg=next((l for l in self.plan['legs'] if l['symbol']==req['symbol']),None)
        if not leg or any(req[k]!=leg[k] for k in ('side','quantity')):
            raise ValueError('STRATEGY_REQUEST_CHANGED')
        self.gate(self.fresh_row(quotes),self.client.clock())


from .paper_smoke import PaperSmokeBroker


class StrategyPaperBroker(PaperSmokeBroker):
    """Use the same final strategy checks without granting an NH write port."""
    def _place_checked(self,req,closing=False,cancel_id=None):
        self.risk.closing=closing
        if not closing and not cancel_id:
            self.risk.final_entry_check(req,self.risk.books(),None)
        return super()._place_checked(req,closing,cancel_id)


class StrategyRecoveryRisk(SmokeRisk):
    """Restart capability: cancel and reduce saved strategy exposure only."""
    purpose='STRATEGY'

    def _window(self,closing):
        if not closing:raise ValueError('RECOVERY_CANNOT_ENTER')
        now=self.client.clock()
        return now,session_date(now)

    def _envelope(self,symbol,price):
        # Fresh, one-tick LIMIT and actual closable quantity are checked by
        # SmokeRisk.authorize; an expired entry anchor must not prevent flattening.
        if symbol not in self.contracts:raise ValueError('RECOVERY_PAIR_MISMATCH')

    def authorize(self,req,closing):
        if not closing:raise ValueError('RECOVERY_CANNOT_ENTER')
        return super().authorize(req,True)


class O1Reconciler:
    """Event notifications trigger REST reads; mismatches stop new entry."""
    def __init__(self):
        self.queue=Queue(maxsize=1000);self.seen=set();self.mismatch=False;self.counts=Counter();self.filled_orders=set()
    def receive(self,body,at,epoch):
        # Vendor O1 field mapping is validated, never infer qty from an ack.
        try:self.queue.put_nowait((deepcopy(body),at,epoch))
        except Exception:self.mismatch=True
    def drain(self,executor):
        while True:
            try:body,at,epoch=self.queue.get_nowait()
            except Empty:break
            self.counts['received']+=1
            oid=str(body.get('ord_no','')).strip();fid=str(body.get('exec_no',body.get('ccld_no',''))).strip()
            if not oid.isdigit() or int(oid)==0:self.mismatch=True;continue
            oid=str(int(oid));key=(oid,fid,body.get('ord_sts'),body.get('exec_qty'))
            if key in self.seen:self.counts['duplicate']+=1;continue
            self.seen.add(key)
            if executor is None:self.mismatch=True;continue
            own=[o for o in executor.data['orders'] if o.get('order_id')==oid]
            if len(own)!=1:self.mismatch=True;continue
            order=own[0]
            if (body.get('sym')!=order['symbol'] or body.get('trd_div')!=('1' if order['side']=='BUY' else '2') or
                    quantity(body.get('ord_qty'))!=order['quantity']):
                self.mismatch=True;continue
            snap=executor.refresh();matches=[r for r in history_rows(snap['orders']) if r['order_id']==oid]
            if not matches:self.mismatch=True;continue
            observed=body.get('exec_qty')
            if observed is not None and max(r['filled'] for r in matches)<quantity(observed):self.mismatch=True
            if (body.get('ord_sts')=='6' and quantity(observed)==order['quantity'] and
                fid.isdigit() and int(fid)>0 and max(r['filled'] for r in matches)==order['quantity']):
                self.filled_orders.add(oid)
            self.counts['rest_confirmed']+=1
            executor.store.event('O1_REST_RECHECK',epoch=epoch,mismatch=self.mismatch)
        return not self.mismatch


class StrategyExecutionController:
    def __init__(self,config,engine,provider,collector,report,discovery,client,state_dir,kill_path,recorder,*,demo=False,stream=None,run_id='strategy'):
        self.config,self.engine,self.provider,self.collector,self.report=config,engine,provider,collector,report
        self.discovery,self.client,self.state_dir,self.kill_path=discovery,client,Path(state_dir),kill_path
        self.recorder,self.demo,self.stream,self.run_id=recorder,demo,stream,run_id
        self.simulation=not demo;self.jobs=Queue(maxsize=1);self.completed=Queue();self.latest=None
        self.lock=threading.Lock();self.stop=threading.Event();self.worker=None;self.busy=False;self.results=[]
        self.o1=O1Reconciler();self.executor=None

    def update(self,row):
        with self.lock:self.latest=deepcopy(row)

    def submit_reviewed(self,candidate,now):
        if self.busy or self.stop.is_set():return False
        self.o1.drain(None)
        if self.o1.mismatch:raise ValueError('PREENTRY_O1_ACCOUNT_INTERFERENCE')
        if self.report is not None:require_qualification(self.report,self.config,now)
        verify_review(candidate,self.provider,now,self.config.candidate_ttl_seconds)
        if self.demo and (not self.stream or not self.stream.connected or ('O1','') not in self.stream.acknowledged):
            raise ValueError('O1_NOT_CONNECTED')
        self.busy=True;self.engine.set_position_active(True,now)
        self.jobs.put_nowait(deepcopy(candidate))
        self.worker=threading.Thread(target=self._execute,name='overseas-strategy-execution',daemon=False);self.worker.start()
        return True

    def _execute(self):
        candidate=self.jobs.get();cid=candidate['candidate_id'];risk=port=executor=None;error=None
        try:
            from .demo_risk import public_costs
            costs=public_costs(self.client.clock)
            risk=StrategyRisk(self.client,self.discovery,costs,self.kill_path,self.config,candidate,self.provider,self.report,self.collector)
            plan=risk.prepare(self.run_id+'-'+cid)
            if self.demo:port=DemoOrderPort(self.client,risk.contracts,risk.authorize,enabled=True)
            else:
                port=StrategyPaperBroker(risk)
            port.validate_strategy_permit=risk.validate_plan
            def certify(data):
                return (data['candidate_id']==cid and data.get('quant_exit_reason') in
                        ('spread_target','spread_stop','max_holding_time','session_flatten') and
                        data.get('position_monitor_ticks',0)>0 and not self.o1.mismatch and
                        {o['order_id'] for o in data['orders'] if o.get('filled')}<=self.o1.filled_orders and
                        data['plan']['oos_report_hash']==(self.report['report_hash'] if self.report is not None else NO_OOS))
            port.certify_strategy_completion=certify
            store=DurableExecution(self.state_dir/('execution-'+plan['execution_id']+'.json'),clock=self.client.clock)
            from .demo_run import DEMO_FILL_WAIT_SECONDS
            executor=PairExecution(port,store,clock=self.client.clock);risk.executor=executor;self.executor=executor
            if executor.wait_seconds:executor.wait_seconds=max(executor.wait_seconds,DEMO_FILL_WAIT_SECONDS)
            executor.start(plan);hedged=executor.enter(risk.price_request)
            opened=self.client.clock();reason='partial_hedge_recovery';epoch=self.stream.epoch if self.stream else None
            while hedged:
                now=self.client.clock();self.o1.drain(executor)
                with self.lock:row=deepcopy(self.latest)
                reason=exit_reason(candidate,row,self.config,opened,now)
                executor.data['position_monitor_ticks']=executor.data.get('position_monitor_ticks',0)+1
                if reason:break
                if self.stop.is_set() or Path(self.kill_path).exists():reason='operational_shutdown';break
                if self.o1.mismatch:reason='O1_REST_MISMATCH';break
                if self.demo and (not self.stream.connected or ('O1','') not in self.stream.acknowledged):reason='O1_DISCONNECTED';break
                if self.demo and self.stream.epoch!=epoch:reason='O1_RECONNECTED_RECOVERY';break
                if row is None or (now-row.observed_at).total_seconds()>5:reason='STALE_POSITION_FEED';break
                wall.sleep(.1)
            executor.data['quant_exit_reason']=reason;executor.store.event('POSITION_EXIT_SIGNAL',reason=reason)
            executor.close(risk.price_request);self.o1.drain(executor)
            # O1 can arrive after the final REST fill query. Re-certify only after drain.
            if self.demo and executor.data['state']=='RECONCILED':executor.reconcile()
        except Exception as exc:
            error=str(exc) if type(exc) is ValueError else type(exc).__name__
            if executor and executor.data:
                executor.store.event('RECOVERY_REQUIRED',reason=error)
                try:executor.recover(risk.price_request)
                except Exception as recovery:executor.store.event('RECOVERY_REQUIRED',reason=type(recovery).__name__)
        finally:
            from .demo_run import summary
            result=summary(executor,port,error);result.update(candidate_id=cid,mode='NH_DEMO_STRATEGY' if self.demo else 'PAPER_STRATEGY',
                STRATEGY_E2E_SUCCESS=bool(executor and executor.data and executor.data.get('strategy_e2e_success')),
                o1=dict(self.o1.counts))
            self.completed.put(result)

    def poll(self,now):
        while not self.completed.empty():
            result=self.completed.get_nowait();self.results.append(result);self.recorder.emit('execution',result)
            self.busy=False
            if result['state']=='RECONCILED':self.engine.set_position_active(False,now)
            else:self.stop.set()  # Unknown states retain the engine's active-position block.

    def shutdown(self):self.stop.set()
