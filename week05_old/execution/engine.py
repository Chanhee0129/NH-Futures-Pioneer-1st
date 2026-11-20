from dataclasses import asdict
from datetime import timedelta,time
import hashlib
import json
from week05_old.models import instant,KST
from week05_old.risk import check_entry,limit_price,Limits
from week05_old.execution.nh import NHBroker


class TradingEngine:
    def __init__(self,broker,journal,instrument,costs,mode='QUANT_BASELINE',llm=None,limits=Limits(),*,paper=False,research_demo=False,rules_only=False):
        if mode not in ('QUANT_BASELINE','LLM_DECISION'):raise ValueError('INVALID_EXECUTION_MODE')
        if paper and not getattr(broker, 'synthetic', False):
            raise ValueError('PAPER_MODE_REQUIRES_SIMULATED_BROKER')
        if research_demo:
            if paper or not isinstance(broker,NHBroker) or broker.synthetic or not broker.research_demo:
                raise ValueError('RESEARCH_DEMO_REQUIRES_AUTHORIZED_NH_DEMO_BROKER')
            broker.write_guard()
        if rules_only and not research_demo:
            raise ValueError('RULES_ONLY_REQUIRES_AUTHORIZED_RESEARCH_DEMO')
        self.broker,self.journal,self.instrument,self.costs=broker,journal,instrument,costs
        self.mode,self.llm,self.limits=mode,llm,limits
        self.paper=paper
        self.research_demo=research_demo
        self.rules_only=rules_only
        self.state=journal.load()

    def record(self,kind,**data):
        self.journal.save(self.state,kind,data)
        return kind

    def reconcile(self,now):
        if self.state['pending']:
            return self.poll(now)
        try: snapshot=self.broker.snapshot(self.instrument.symbol)
        except Exception:
            self.state.update(blocked=True,reconciled=False)
            return self.record('ORDER_STATE_UNKNOWN')
        if snapshot['foreign_orders'] or snapshot['position']!=self.state['position']:
            self.state.update(blocked=True,reconciled=False,ownership_ok=False)
            return self.record('OWNERSHIP_OR_POSITION_MISMATCH')
        day=instant(now).astimezone(KST).date().isoformat()
        if self.state['day']!=day:
            if self.state['position']:
                self.state['blocked']=True; return self.record('OVERNIGHT_POSITION_REQUIRES_EXIT')
            self.state.update(day=day,day_pnl=0.,entries_today=0)
        self.state.update(reconciled=True,ownership_ok=True)
        # A prior unknown state is deliberately sticky; a flat snapshot cannot prove no delayed order.
        return self.record('ACCOUNT_RECONCILED')

    def on_decision(self,event,candidates,quote,edge,now,packet=None):
        now=instant(now)
        # Safety exit always runs, including when the model is unavailable.
        safety=self.manage(quote,now)
        if safety:return safety
        if self.state['pending'] or self.state['blocked']:return self.record('ORDER_STATE_UNKNOWN')
        if self.mode=='LLM_DECISION':
            if self.llm is None or packet is None:return self.record('LLM_UNAVAILABLE_NO_ENTRY')
            decision,status=self.llm.decide(packet)
            if decision is None:return self.record(status)
            now=max(now,instant(decision['decision_time']),instant(self.llm.clock()))
            if hasattr(self.broker,'current_quote'):
                latest=self.broker.current_quote()
                if latest is None:
                    self.state['blocked']=True
                    return self.record('WS_DISCONNECTED_ENTRIES_HALTED')
                quote=latest
            safety=self.manage(quote,now)
            if safety:return safety
            action=decision['action']; decision_id=decision['decision_id']
            self.record('LLM_DECISION',decision=decision)
            if action in ('HOLD','NO_TRADE'):return self.record(action)
            if action=='EXIT':return self.exit(quote,now,decision_id,'MODEL_EXIT')
            selected=[c for c in candidates if c.side==decision['side'] and c.strategy==decision['strategy_type'] and c.holding_minutes==decision['expected_holding_minutes']]
            if len(selected)!=1:return self.record('MODEL_DIRECTION_POLICY_BLOCKED')
            c=selected[0]
        else:
            # This branch never invokes or instantiates an LLM provider.
            if len(candidates)!=1:return self.record('SIGNAL_CONFLICT' if candidates else 'NO_TRADE')
            c=candidates[0]
            decision_id=hashlib.sha256((event.event_id+str(c)).encode()).hexdigest()
        if len(candidates)>1:return self.record('SIGNAL_CONFLICT')
        if self.rules_only:
            if self.state['position']:
                return self.record('POSITION_ALREADY_OPEN')
            if not self.state.get('reconciled') or not self.state.get('ownership_ok'):
                return self.record('ACCOUNT_NOT_RECONCILED')
            if quote.symbol!=self.instrument.symbol or not quote.valid(now):
                return self.record('INVALID_OR_STALE_QUOTE')
            if c.signal_time>now or now-c.signal_time>timedelta(seconds=15):
                return self.record('STALE_OR_FUTURE_SIGNAL')
            self.record('RULES_ONLY_SIGNAL_ACCEPTED',strategy=c.strategy,side=c.side,
                        target_ticks=c.target_ticks,stop_ticks=c.stop_ticks)
            return self.submit(c.side,1,quote,now,decision_id,False,c)
        # Model latency must not reuse the old quote or pre-response clock for risk checks.
        # Use the current spread plus both marketable-limit protection ticks, not a stale two-tick assumption.
        spread=max(self.costs.spread_ticks,(quote.ask-quote.bid)/self.instrument.tick)
        estimated_cost=2*self.costs.commission_per_side+(spread+2*self.costs.slippage_ticks_per_side+2)*self.instrument.tick_value
        check=check_entry(c,event,self.instrument,quote,self.state,edge,estimated_cost,now,self.limits,
                          allow_synthetic=bool(getattr(self.broker,'synthetic',False)),
                          require_edge=not (self.paper or self.research_demo),
                          allow_research_demo=self.research_demo,
                          allow_standard_gbp=self.paper or self.research_demo)
        if check!='PASS':return self.record(check)
        return self.submit(c.side,1,quote,now,decision_id,False,c)

    def submit(self,side,quantity,quote,now,decision_id,is_exit,candidate=None):
        if not self.journal.claim(decision_id):return self.record('DUPLICATE_DECISION')
        pending={'id':decision_id,'server_id':None,'side':side,'quantity':quantity,'filled':0,'is_exit':is_exit,
                 'submitted_at':instant(now).isoformat(),'limit_price':limit_price(quote,side,self.instrument),
                 'candidate':{**asdict(candidate),'signal_time':candidate.signal_time.isoformat()} if candidate else None}
        self.state['pending']=pending
        self.record('ORDER_REQUEST_DURABLE',side=side,quantity=quantity,is_exit=is_exit)
        try:
            ack=self.broker.submit(self.instrument.symbol,side,quantity,pending['limit_price'],decision_id)
            if ack.get('rejected'):
                self.state['pending']=None
                if is_exit:self.state['blocked']=True
                return self.record('EXIT_REJECTED' if is_exit else 'ORDER_REJECTED')
            if not ack.get('order_id'):raise ValueError('ACK_ID_MISSING')
            pending['server_id']=ack['order_id']
            return self.record('ORDER_ACKNOWLEDGED_NOT_FILLED')
        except Exception:
            self.state['blocked']=True
            return self.record('EXIT_STATE_UNKNOWN' if is_exit else 'ORDER_STATE_UNKNOWN')

    def poll(self,now):
        p=self.state['pending']
        if not p:return self.reconcile(now)
        if not p['server_id']:
            self.state['blocked']=True; return self.record('ORDER_STATE_UNKNOWN')
        try:
            order=self.broker.order(p['server_id'])
            filled=order['filled']; remaining=order['remaining']
            if type(filled)!=int or type(remaining)!=int or not 0<=filled<=p['quantity'] or filled+remaining>p['quantity']:
                raise ValueError('INVALID_FILL_QUANTITY')
            if order['status'] not in ('ACCEPTED','PARTIAL','FILLED','CANCELLED','REJECTED'):
                raise ValueError('UNKNOWN_ORDER_STATUS')
            if filled<p['filled']:raise ValueError('NONMONOTONIC_FILL')
            delta=filled-p['filled']; sign=1 if p['side']=='LONG' else -1
            expected=self.state['position']+sign*delta
            snapshot=self.broker.snapshot(self.instrument.symbol,owned_order=p['server_id'])
            if snapshot['foreign_orders'] or snapshot['position']!=expected:raise ValueError('FILL_POSITION_MISMATCH')
            if delta:
                price=order['average_price']
                if price is None or price<=0:raise ValueError('FILL_PRICE_UNKNOWN')
                if p['is_exit']:
                    entry=self.state['entry_price']; entrysign=1 if self.state['position']>0 else -1
                    self.state['day_pnl']+=entrysign*(price-entry)*self.instrument.multiplier*delta-self.costs.commission_per_side*delta
                else:
                    c=p['candidate']
                    self.state.update(entry_price=price,entry_time=instant(now).isoformat(),
                          stop_price=price-sign*c['stop_ticks']*self.instrument.tick,
                          take_price=price+sign*c['target_ticks']*self.instrument.tick,
                          holding_minutes=c['holding_minutes'],structure_price=c['structure_price'],strategy=c['strategy'])
                    if p['filled']==0:self.state['entries_today']+=1
                    self.state['day_pnl']-=self.costs.commission_per_side*delta
                self.state['position']=expected; p['filled']=filled
                if expected==0:self.state['unrealized']=0.
                self.record('FILL_RECONCILED',quantity=delta,price=price,is_exit=p['is_exit'])
            if remaining==0 and order['status'] in ('FILLED','CANCELLED','REJECTED'):
                self.state['pending']=None
                if p['is_exit'] and self.state['position']:
                    self.state['blocked']=True; return self.record('EXIT_INCOMPLETE')
                return self.record('ORDER_TERMINAL_RECONCILED')
            if (instant(now)-instant(p['submitted_at'])).total_seconds()>10 and not p.get('cancel_sent'):
                # Persist before cancellation; timeout never resubmits the cancellation blindly.
                p['cancel_sent']=True; self.record('CANCEL_REQUEST_DURABLE')
                self.broker.cancel(p['server_id'],self.instrument.symbol,p['side'],remaining,p['limit_price'])
                return self.record('CANCEL_PENDING_CONFIRMATION')
            if (instant(now)-instant(p['submitted_at'])).total_seconds()>30:
                self.state['blocked']=True; return self.record('ORDER_STATE_UNKNOWN')
            return self.record('WAITING_FOR_FILL')
        except Exception:
            self.state['blocked']=True
            return self.record('ORDER_STATE_UNKNOWN')

    def exit(self,quote,now,decision_id,reason):
        if not self.state['position']:return self.record('NO_POSITION_TO_EXIT')
        if self.state['pending']:return self.record('EXIT_WAIT_ORDER_RECONCILIATION')
        if quote.symbol!=self.instrument.symbol or not quote.valid(now):
            self.state['blocked']=True; return self.record('EXIT_BLOCKED_STALE_QUOTE_ATTENTION')
        try:
            snap=self.broker.snapshot(self.instrument.symbol)
            if snap['foreign_orders'] or snap['position']!=self.state['position']:raise ValueError()
        except Exception:
            self.state['blocked']=True; return self.record('EXIT_OWNERSHIP_UNKNOWN_ATTENTION')
        self.record(reason)
        return self.submit('SHORT' if self.state['position']>0 else 'LONG',abs(self.state['position']),quote,now,decision_id,True)

    def manage(self,quote,now):
        now=instant(now)
        if self.state['pending']:return self.poll(now)
        qty=self.state['position']
        if not qty:return None
        due=now>=instant(self.state['entry_time'])+timedelta(minutes=min(self.state['holding_minutes'],30))
        due=due or now.astimezone(KST).time().replace(tzinfo=None)>=time(17,55)
        reason='TIME_EXIT' if due else None
        if quote.valid(now):
            price=quote.bid if qty>0 else quote.ask
            sign=1 if qty>0 else -1
            self.state['unrealized']=sign*(price-self.state['entry_price'])*self.instrument.multiplier*abs(qty)
            if sign*(price-self.state['stop_price'])<=0:reason='STOP_EXIT'
            if sign*(price-self.state['take_price'])>=0:reason='TARGET_EXIT'
            if self.state['day_pnl']+self.state['unrealized']<=-self.limits.loss_per_day:reason='DAILY_RISK_EXIT'
            if self.state['strategy']=='continuation' and sign*(price-self.state['structure_price'])<=0:reason='STRUCTURE_EXIT'
        else:
            self.state['blocked']=True; self.record('DATA_UNAVAILABLE_ENTRIES_HALTED')
        if reason:
            return self.exit(quote,now,'safety-'+reason+'-'+self.state['entry_time'],reason)
        return None
