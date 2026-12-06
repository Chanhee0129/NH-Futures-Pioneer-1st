"""Single-owner finite-state execution. Virtual ledgers never receive this object."""
from .common import *
from .nh import quote_price

def entry_gate(decision,t,preflight,halt=False):
    local=t.astimezone(KST);clock=local.strftime('%H:%M:%S')
    if str(local.date()) not in ENTRY_DATES:return 'NOT_ENTRY_DATE'
    if not '08:35:00'<=clock<'08:36:00':return 'ENTRY_EXPIRED_OR_EARLY'
    if halt:return 'EMERGENCY_STOP_NEW_ENTRIES'
    if decision.get('strategy')!=EXECUTION_STRATEGY:return 'NON_GLOBAL_STRATEGY_BLOCKED'
    if not session_open(t):return 'SESSION_CLOSED'
    if decision.get('action') not in ('BUY','SELL'):return decision.get('reason','NO_TRADE')
    if not preflight.get('binding',{}).get('account_identity_verified'):return 'ACCOUNT_IDENTITY_UNVERIFIED'
    if preflight.get('scope')!='S':return 'DEMO_SCOPE_UNVERIFIED'
    if not preflight.get('at') or not 0<=(t-dt(preflight['at'])).total_seconds()<=120:return 'PREFLIGHT_STALE'
    if preflight.get('clock_skew_seconds') is None or preflight['clock_skew_seconds']>2:return 'CLOCK_SKEW'
    if decision['contract']!=contract(decision['asset'],str(local.date())):return 'WRONG_CONTRACT'
    if not preflight.get('products',{}).get(decision['asset'],{}).get('master_match'):return 'MASTER_UNVERIFIED'
    if not preflight['products'][decision['asset']].get('eligible'):return 'PRODUCT_PREFLIGHT_NOT_READY'
    return None

class Engine:
    def __init__(self,store,broker,clock=now,event_callback=None):
        self.s,self.b,self.clock=store,broker,clock;self.callback=event_callback or (lambda kind:None)
    def emit(self,kind,**data):
        self.s.event(kind,**data);self.callback(kind)
    def reconcile(self):
        snap=self.b.reconcile();intents=self.s.intents();positions=self.s.positions()
        for intent in intents:
            if intent['state'] not in ('SENT_UNKNOWN','ACCEPTED','PARTIAL','CANCEL_UNKNOWN','PREPARED'):continue
            if not intent.get('broker_id'):continue # NEVER guess ownership from symbol/side/quantity.
            matches=[r for r in snap['orders'] if str(r.get('occurs1_ord_no','')).strip()==intent['broker_id']]
            if len(matches)!=1:continue
            r=matches[0]
            if r.get('occurs1_sym')!=intent['contract']:self.emit('RECONCILIATION_BLOCKED',reason='SYMBOL_MISMATCH');continue
            filled=D(str(r.get('occurs1_exec_qty','0')));remaining=D(str(r.get('occurs1_ord_rem_qty','0')))
            if filled==1:
                price=r.get('occurs1_ord_avg_pric') or r.get('occurs1_exec_pric')
                if not price or D(price)<=0:continue
                if intent['kind']=='ENTRY':
                    self.s.position(intent['asset'],dict(asset=intent['asset'],contract=intent['contract'],direction=intent['direction'],quantity=1,
                        price=str(D(price)),broker_id=intent['broker_id'],entry_key=intent['key'],entry_time=r.get('occurs1_exec_tm'),
                        next_exit=next_session(at(intent['date'],'08:35:00')).isoformat()))
                elif intent['kind']=='EXIT':
                    pos=positions.get(intent['asset'])
                    if not pos:continue
                    gross=D(pos['direction'])*(D(price)-D(pos['price']))*D(ASSETS[intent['asset']]['multiplier'])
                    self.s.position(intent['asset'],None)
                    self.emit('EXIT_FILLED',date=intent['date'],asset=intent['asset'],contract=intent['contract'],price=str(D(price)),gross=str(gross),commission=None,net=None,fee_status='BROKER_FEE_UNCONFIRMED')
                self.s.update_intent(intent['key'],'FILLED');self.emit('FILLED',date=intent['date'],asset=intent['asset'],kind_of_order=intent['kind'],price=str(D(price)),quantity=1)
            elif filled>0:self.s.update_intent(intent['key'],'PARTIAL')
            elif D(str(r.get('occurs1_cxl_qty','0')))==1 and remaining==0:
                self.s.update_intent(intent['key'],'CANCELLED');self.emit('CANCELLED',date=intent['date'],asset=intent['asset'])
            elif r.get('occurs1_rejt_rsn') or r.get('occurs1_err_cd') not in (None,'','0','0000','00000'):
                self.s.update_intent(intent['key'],'REJECTED');self.emit('REJECTED',date=intent['date'],asset=intent['asset'],reason='BROKER_REJECTED')
        return snap
    def unresolved(self):return [x for x in self.s.intents() if x['state'] in ('PREPARED','SENT_UNKNOWN','ACCEPTED','PARTIAL','CANCEL_UNKNOWN')]
    def submit(self,intent):
        key=digest([EXPERIMENT,self.b.binding['credential_hash'],intent['date'],intent['asset'],intent['contract'],intent['kind']])
        try:self.s.intent(key,intent)
        except sqlite3.IntegrityError:return 'DUPLICATE_BLOCKED'
        # Persist before transmit. A crash at any point blocks re-send until reconciliation.
        self.s.update_intent(key,'SENT_UNKNOWN');self.emit('ORDER_REQUEST',date=intent['date'],asset=intent['asset'],order_kind=intent['kind'],quantity=1)
        try:r=self.b.send(intent,self.clock())
        except Exception as e:self.emit('ORDER_UNKNOWN',date=intent['date'],asset=intent['asset'],reason=type(e).__name__);return 'UNKNOWN'
        if str(r.get('err_cd','')).strip() not in ('','0','0000','00000'):
            self.s.update_intent(key,'REJECTED');self.emit('REJECTED',date=intent['date'],asset=intent['asset'],reason=str(r.get('err_cd')));return 'REJECTED'
        oid=str(r.get('ord_no','')).strip()
        if not oid or r.get('sym')!=intent['contract']:return 'UNKNOWN'
        self.s.update_intent(key,'ACCEPTED',oid);self.emit('ACCEPTED',date=intent['date'],asset=intent['asset'],order_kind=intent['kind']);return 'ACCEPTED'
    def execute_entries(self,decisions,preflight):
        t=self.clock();day=str(t.astimezone(KST).date());reasons={};eligible=[]
        try:snap=self.reconcile()
        except Exception as e:
            self.emit('ACCOUNT_RECONCILE_FAILED',date=day,reason=type(e).__name__);return
        if self.unresolved() or self.s.positions():
            for d in decisions:self.emit('ENTRY_BLOCKED',date=day,asset=d['asset'],reason='PRIOR_POSITION_OR_UNRESOLVED_ORDER')
            return
        if snap['positions'] or any(D(str(o.get('occurs1_ord_rem_qty','0')))>0 for o in snap['orders']):
            for d in decisions:self.emit('ENTRY_BLOCKED',date=day,asset=d['asset'],reason='FOREIGN_POSITION_OR_ORDER')
            return
        for d in decisions:
            reason=entry_gate(d,t,preflight,(RUN/'STOP_NEW_ENTRIES').exists())
            if not reason and not getattr(self.b,'allow_orders',True):reason='TRANSPORT_ACTIVATION_UNVERIFIED'
            if reason:self.emit('WAIT' if d['action']=='WAIT' else 'ENTRY_BLOCKED',date=day,asset=d['asset'],reason=reason);continue
            try:
                direction=1 if d['action']=='BUY' else -1;q=self.b.quote(d['contract']);received=self.clock();p=quote_price(q,d['contract'],direction,received,received)
                cap=self.b.orderable(d['contract'],p);field='new_buy_ord_psb_qty' if direction==1 else 'new_sel_ord_psb_qty'
                if cap.get('cur_cd')!='USD' or D(cap[field])<1:raise ValueError('CAPACITY_BELOW_ONE')
                specs=preflight['products'][d['asset']]['specs'];margin=D(specs[0]['occurs1_ctr_mrgn_amt'])
                if margin<=0:raise ValueError('LIVE_MARGIN_UNKNOWN')
                eligible.append(dict(strategy=EXECUTION_STRATEGY,date=day,asset=d['asset'],contract=d['contract'],kind='ENTRY',direction=direction,quantity=1,price=str(p),margin=margin,quote=q))
            except Exception as e:self.emit('ENTRY_BLOCKED',date=day,asset=d['asset'],reason='QUOTE_OR_CAPACITY_OR_MARGIN_UNVERIFIED:'+type(e).__name__)
        available=D(str(snap['deposit'].get('ord_psb_amt','0')))
        if sum(x['margin'] for x in eligible)>available:
            for x in eligible:self.emit('ENTRY_BLOCKED',date=day,asset=x['asset'],reason='COMBINED_FUNDS_INSUFFICIENT')
            return
        for x in eligible:
            # Re-read account/capacity AND quote immediately before each send.
            try:
                if self.unresolved():raise ValueError('UNCONFIRMED_OTHER_ORDER')
                q=self.b.quote(x['contract']);t=self.clock();p=quote_price(q,x['contract'],x['direction'],t,t)
                # No chase: a changed top-of-book abandons this single opportunity.
                if p!=D(x['price']):raise ValueError('QUOTE_CHANGED_NO_CHASE')
                cap=self.b.orderable(x['contract'],p)
                if D(cap['new_buy_ord_psb_qty' if x['direction']==1 else 'new_sel_ord_psb_qty'])<1:raise ValueError('CAPACITY_CHANGED')
                if entry_gate(dict(strategy=EXECUTION_STRATEGY,asset=x['asset'],contract=x['contract'],action='BUY' if x['direction']==1 else 'SELL'),self.clock(),preflight,(RUN/'STOP_NEW_ENTRIES').exists()):raise ValueError('ENTRY_GATE_CHANGED')
                x.pop('quote');x['margin']=str(x['margin']);self.submit(x);self.reconcile()
            except Exception as e:self.emit('ENTRY_BLOCKED',date=day,asset=x['asset'],reason=type(e).__name__)
    def exit_owned(self):
        t=self.clock();day=str(t.astimezone(KST).date())
        try:snap=self.reconcile()
        except Exception as e:self.emit('EXIT_RECONCILE_FAILED',date=day,reason=type(e).__name__);return
        for asset,pos in self.s.positions().items():
            if t<dt(pos['next_exit']) or not session_open(t):continue
            if not getattr(self.b,'allow_orders',True):self.emit('EXIT_BLOCKED',date=day,asset=asset,reason='TRANSPORT_ACTIVATION_UNVERIFIED');continue
            if self.unresolved():self.emit('EXIT_BLOCKED',date=day,asset=asset,reason='UNRESOLVED_ORDER');continue
            broker_pos=[p for p in snap['positions'] if p.get('occurs1_sym')==pos['contract']]
            if len(broker_pos)!=1 or D(str(broker_pos[0].get('occurs1_opint_qty','0')))!=1 or str(broker_pos[0].get('occurs1_trd_tp'))!=('1' if pos['direction']==1 else '2'):
                self.emit('EXIT_BLOCKED',date=day,asset=asset,reason='OWNERSHIP_OR_POSITION_MISMATCH');continue
            try:
                direction=-pos['direction'];q=self.b.quote(pos['contract']);received=self.clock();price=quote_price(q,pos['contract'],direction,received,received)
                self.submit(dict(date=day,asset=asset,contract=pos['contract'],kind='EXIT',direction=direction,quantity=1,price=str(price),owned_order_confirmed=True));self.reconcile()
            except Exception as e:self.emit('EXIT_BLOCKED',date=day,asset=asset,reason=type(e).__name__)
    def cancel_due(self):
        t=self.clock()
        for x in self.unresolved():
            if not x.get('broker_id') or x['state'] not in ('ACCEPTED','PARTIAL'):continue
            due=(t>=at(x['date'],'08:35:59') or (RUN/'STOP_NEW_ENTRIES').exists()) if x['kind']=='ENTRY' else True
            if not due:continue
            self.s.update_intent(x['key'],'CANCEL_UNKNOWN')
            try:self.b.send(dict(x,kind='CANCEL',owned_order_confirmed=True),t);self.reconcile()
            except Exception as e:self.emit('CANCEL_UNKNOWN',date=x['date'],asset=x['asset'],reason=type(e).__name__)
            # Missing history alone is NOT a confirmed cancellation; keep blocking.
