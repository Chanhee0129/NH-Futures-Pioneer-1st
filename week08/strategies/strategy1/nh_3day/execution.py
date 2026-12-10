"""Single-owner finite-state execution. Virtual ledgers never receive this object."""
from .common import *
from .nh import quote_price
from .recovery import recover,row_matches,today_halted
from .flexible import entry_window,settings,signal_fresh
from .admin_policy import approval_for

def entry_gate(decision,t,preflight,halt=False):
    local=t.astimezone(KST);clock=local.strftime('%H:%M:%S')
    if str(local.date()) not in ENTRY_DATES:return 'NOT_ENTRY_DATE'
    if not entry_window(t):return 'ENTRY_EXPIRED_OR_EARLY'
    if not signal_fresh(decision,t):return 'SIGNAL_STALE'
    if halt:return 'EMERGENCY_STOP_NEW_ENTRIES'
    if today_halted(t):return 'DATE_SPECIFIC_ENTRY_HALT'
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
        self.s.event(kind,**data)
        try:self.callback(kind)
        except Exception as e:self.s.event('CAPTURE_DISPATCH_FAILED',source_event=kind,reason=type(e).__name__)
    def reconcile(self):
        snap=self.b.reconcile();recover(self.s,self.b);intents=self.s.intents();positions=self.s.positions()
        for intent in intents:
            if intent['state'] not in ('SENT_UNKNOWN','ACCEPTED','PARTIAL','CANCEL_UNKNOWN','PREPARED'):continue
            if not intent.get('broker_id'):continue # NEVER guess ownership from symbol/side/quantity.
            matches=[r for r in snap['orders'] if str(r.get('occurs1_ord_no','')).strip()==intent['broker_id']]
            if len(matches)!=1:continue
            r=matches[0]
            if not row_matches(intent,r):self.emit('RECONCILIATION_BLOCKED',reason='ORDER_FINGERPRINT_MISMATCH');continue
            filled=D(str(r.get('occurs1_exec_qty','0')));remaining=D(str(r.get('occurs1_ord_rem_qty','0')))
            if filled>1 or filled<0 or remaining<0 or filled+remaining>1:
                self.emit('RECONCILIATION_BLOCKED',asset=intent['asset'],reason='INVALID_ORDER_QUANTITY');continue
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
                    self.s.set('entry-after-exit:'+intent['asset'],dict(at=iso(self.clock())))
                    self.s.set('entry-after-any-exit',dict(at=iso(self.clock())))
                    self.emit('EXIT_FILLED',date=intent['date'],asset=intent['asset'],contract=intent['contract'],price=str(D(price)),gross=str(gross),commission=None,net=None,fee_status='BROKER_FEE_UNCONFIRMED')
                self.s.update_intent(intent['key'],'FILLED');self.emit('FILLED',date=intent['date'],asset=intent['asset'],kind_of_order=intent['kind'],price=str(D(price)),quantity=1)
            elif filled>0:self.s.update_intent(intent['key'],'PARTIAL')
            elif D(str(r.get('occurs1_cxl_qty','0')))==1 and remaining==0:
                self.s.update_intent(intent['key'],'CANCELLED');self.emit('CANCELLED',date=intent['date'],asset=intent['asset'])
            elif str(r.get('occurs1_ord_sts','')).strip()=='9' or r.get('occurs1_rejt_rsn') or r.get('occurs1_err_cd') not in (None,'','0','0000','00000'):
                self.s.update_intent(intent['key'],'REJECTED');self.emit('REJECTED',date=intent['date'],asset=intent['asset'],reason='BROKER_REJECTED')
        self.s.set('broker_account',dict(at=iso(self.clock()),positions=[{k:p.get(k) for k in ['occurs1_sym','occurs1_opint_qty','occurs1_trd_tp']} for p in snap['positions']],pending=sum(D(str(o.get('occurs1_ord_rem_qty','0')))>0 for o in snap['orders']),consistent=self.account_consistent(snap),account={k:snap['deposit'].get(k) for k in ['cur_cd','dps_tot_amt','ord_psb_amt','init_mrgn','mtn_mrgn','pl_amt','cls_pl_amt']}))
        return snap
    def account_consistent(self,snap):
        local=self.s.positions();known={i.get('broker_id') for i in self.s.intents() if i.get('broker_id')}
        for p in snap['positions']:
            matches=[v for v in local.values() if v.get('contract')==p.get('occurs1_sym')]
            if len(matches)!=1:return False
            v=matches[0]
            if D(str(p.get('occurs1_opint_qty','0')))!=D(str(v.get('quantity',0))) or str(p.get('occurs1_trd_tp'))!=('1' if v.get('direction')==1 else '2'):return False
        for v in local.values():
            if not any(p.get('occurs1_sym')==v.get('contract') for p in snap['positions']):return False
        return not any(D(str(o.get('occurs1_ord_rem_qty','0')))>0 and str(o.get('occurs1_ord_no','')) not in known for o in snap['orders'])
    def retry_allowed(self,intent):
        prior=[i for i in self.s.intents() if all(i.get(k)==intent.get(k) for k in ['date','asset','contract','kind'])]
        if not prior:return True
        if any(i['state'] not in ('NOT_SENT','REJECTED','CANCELLED') for i in prior):return False
        last=max(dt(i.get('submitted_at',iso(at(i['date'],'08:35:00')))) for i in prior)
        return (self.clock()-last).total_seconds()>=(60 if intent['kind']=='ENTRY' else 5)
    def unresolved(self):return [x for x in self.s.intents() if x['state'] in ('PREPARED','SENT_UNKNOWN','ACCEPTED','PARTIAL','CANCEL_UNKNOWN')]
    def submit(self,intent):
        key=digest([EXPERIMENT,self.b.binding['credential_hash'],intent['date'],intent['asset'],intent['contract'],intent['kind']])
        if intent.get('admin_approval_id') and intent['kind']=='ENTRY':key=digest([key,intent['admin_approval_id'],intent.get('admin_prepare_seq',0)])
        if not intent.get('admin_approval_id'):
            if not self.retry_allowed(intent):return 'DUPLICATE_BLOCKED'
            previous=[i for i in self.s.intents() if all(i.get(k)==intent.get(k) for k in ['date','asset','contract','kind'])]
            if previous:key=digest([key,'confirmed-terminal-retry',len(previous)])
        intent=dict(intent,submitted_at=iso(self.clock()))
        try:self.s.intent(key,intent)
        except sqlite3.IntegrityError:return 'DUPLICATE_BLOCKED'
        # Persist before transmit. A crash at any point blocks re-send until reconciliation.
        self.emit('ORDER_REQUEST',date=intent['date'],asset=intent['asset'],order_kind=intent['kind'],quantity=1)
        try:r=self.b.send(dict(intent,intent_key=key),self.clock())
        except Exception as e:
            proof=getattr(self.b,'last_order_transport',None)
            reason=str(e) if re.fullmatch(r'[A-Z0-9_:]+',str(e)) else type(e).__name__
            if proof is not None and proof.get('http_started') is False:
                self.s.update_intent(key,'NOT_SENT');self.emit('ORDER_NOT_SENT',date=intent['date'],asset=intent['asset'],reason=reason,http_started=False);return 'NOT_SENT'
            self.s.update_intent(key,'SENT_UNKNOWN')
            self.emit('ORDER_UNKNOWN',date=intent['date'],asset=intent['asset'],reason=reason,http_started=None if proof is None else proof.get('http_started'));return 'UNKNOWN' 
        if str(r.get('err_cd','')).strip() not in ('','0','0000','00000'):
            self.s.update_intent(key,'REJECTED');self.emit('REJECTED',date=intent['date'],asset=intent['asset'],reason=str(r.get('err_cd')));return 'REJECTED'
        oid=str(r.get('ord_no','')).strip()
        if not oid or r.get('sym')!=intent['contract']:
            self.s.update_intent(key,'SENT_UNKNOWN');return 'UNKNOWN'
        self.s.update_intent(key,'ACCEPTED',oid);self.emit('ACCEPTED',date=intent['date'],asset=intent['asset'],order_kind=intent['kind']);return 'ACCEPTED'
    def execute_entries(self,decisions,preflight):
        t=self.clock();day=str(t.astimezone(KST).date());reasons={};eligible=[]
        try:snap=self.reconcile()
        except Exception as e:
            self.emit('ACCOUNT_RECONCILE_FAILED',date=day,reason=type(e).__name__);return
        if not self.account_consistent(snap):
            for d in decisions:self.emit('ENTRY_BLOCKED',date=day,asset=d['asset'],reason='BROKER_LOCAL_ACCOUNT_MISMATCH')
            return
        # Any due owned exit takes priority over all new entries, even if data collection fails.
        if any(not p.get('next_exit') or t>=dt(p['next_exit']) for p in self.s.positions().values()):
            for d in decisions:self.emit('ENTRY_BLOCKED',date=day,asset=d['asset'],reason='DUE_EXIT_NOT_COMPLETE')
            return
        for d in decisions:
            if d['asset'] in self.s.positions() or any(i['asset']==d['asset'] for i in self.unresolved()):
                self.emit('ENTRY_BLOCKED',date=day,asset=d['asset'],reason='SAME_ASSET_POSITION_OR_UNRESOLVED');continue
            if not self.retry_allowed(dict(d,kind='ENTRY')):continue
            barrier=self.s.get('entry-after-any-exit') or self.s.get('entry-after-exit:'+d['asset'])
            if barrier and (not d.get('signal_cutoff') or dt(d['signal_cutoff'])<dt(barrier['at'])):
                self.emit('ENTRY_BLOCKED',date=day,asset=d['asset'],reason='FRESH_DECISION_AFTER_EXIT_REQUIRED');continue
            reason=entry_gate(d,t,preflight,(RUN/'STOP_NEW_ENTRIES').exists())
            if not reason and not getattr(self.b,'allow_orders',True):reason='TRANSPORT_ACTIVATION_UNVERIFIED'
            if reason:self.emit('WAIT' if d['action']=='WAIT' else 'ENTRY_BLOCKED',date=day,asset=d['asset'],reason=reason);continue
            try:
                direction=1 if d['action']=='BUY' else -1;q=self.b.quote(d['contract']);received=self.clock();p=quote_price(q,d['contract'],direction,received,received)
                cap=self.b.orderable(d['contract'],p);field='new_buy_ord_psb_qty' if direction==1 else 'new_sel_ord_psb_qty'
                if cap.get('cur_cd')!='USD' or D(cap[field])<1:raise ValueError('CAPACITY_BELOW_ONE')
                specs=preflight['products'][d['asset']]['specs'];margin=D(specs[0]['occurs1_ctr_mrgn_amt'])
                if margin<=0:raise ValueError('LIVE_MARGIN_UNKNOWN')
                eligible.append(dict(date=day,asset=d['asset'],contract=d['contract'],kind='ENTRY',direction=direction,quantity=1,price=str(p),margin=margin,quote=q,signal_cutoff=d.get('signal_cutoff'),initial_frozen=d.get('initial_frozen',False)))
            except Exception as e:self.emit('ENTRY_BLOCKED',date=day,asset=d['asset'],reason='QUOTE_OR_CAPACITY_OR_MARGIN_UNVERIFIED:'+type(e).__name__)
        available=D(str(snap['deposit'].get('ord_psb_amt','0')))
        reserve=sum(max(D('25000'),D(str(i.get('margin','25000')))) for i in self.unresolved())
        if sum(x['margin'] for x in eligible)+reserve>available:
            for x in eligible:self.emit('ENTRY_BLOCKED',date=day,asset=x['asset'],reason='COMBINED_FUNDS_INSUFFICIENT')
            return
        for x in eligible:
            # Re-read account/capacity AND quote immediately before each send.
            try:
                fresh=self.reconcile()
                if not self.account_consistent(fresh):raise ValueError('BROKER_LOCAL_ACCOUNT_MISMATCH')
                if any(i['asset']==x['asset'] for i in self.unresolved()) or x['asset'] in self.s.positions():raise ValueError('SAME_ASSET_UNCONFIRMED')
                reserve=sum(max(D('25000'),D(str(i.get('margin','25000')))) for i in self.unresolved())
                if D(str(fresh['deposit'].get('ord_psb_amt','0')))<x['margin']+reserve:raise ValueError('FUNDS_CHANGED')
                q=self.b.quote(x['contract']);t=self.clock();p=quote_price(q,x['contract'],x['direction'],t,t)
                # No chase: a changed top-of-book abandons this single opportunity.
                if p!=D(x['price']):raise ValueError('QUOTE_CHANGED_NO_CHASE')
                cap=self.b.orderable(x['contract'],p)
                if D(cap['new_buy_ord_psb_qty' if x['direction']==1 else 'new_sel_ord_psb_qty'])<1:raise ValueError('CAPACITY_CHANGED')
                if entry_gate(dict(asset=x['asset'],contract=x['contract'],action='BUY' if x['direction']==1 else 'SELL',signal_cutoff=x.get('signal_cutoff'),initial_frozen=x.get('initial_frozen',False)),self.clock(),preflight,(RUN/'STOP_NEW_ENTRIES').exists()):raise ValueError('ENTRY_GATE_CHANGED')
                x.pop('quote');x['margin']=str(x['margin']);self.submit(x);self.reconcile()
            except Exception as e:self.emit('ENTRY_BLOCKED',date=day,asset=x['asset'],reason=type(e).__name__)
    def exit_owned(self):
        t=self.clock();day=str(t.astimezone(KST).date())
        try:snap=self.reconcile()
        except Exception as e:self.emit('EXIT_RECONCILE_FAILED',date=day,reason=type(e).__name__);return
        for asset,pos in self.s.positions().items():
            if t<dt(pos['next_exit']) or not session_open(t):continue
            if not getattr(self.b,'allow_orders',True):self.emit('EXIT_BLOCKED',date=day,asset=asset,reason='TRANSPORT_ACTIVATION_UNVERIFIED');continue
            if any(i['asset']==asset for i in self.unresolved()):self.emit('EXIT_BLOCKED',date=day,asset=asset,reason='UNRESOLVED_ORDER');continue
            broker_pos=[p for p in snap['positions'] if p.get('occurs1_sym')==pos['contract']]
            if len(broker_pos)!=1 or D(str(broker_pos[0].get('occurs1_opint_qty','0')))!=1 or str(broker_pos[0].get('occurs1_trd_tp'))!=('1' if pos['direction']==1 else '2'):
                self.emit('EXIT_BLOCKED',date=day,asset=asset,reason='OWNERSHIP_OR_POSITION_MISMATCH');continue
            try:
                direction=-pos['direction'];q=self.b.quote(pos['contract']);received=self.clock();price=quote_price(q,pos['contract'],direction,received,received)
                self.submit(dict(date=day,asset=asset,contract=pos['contract'],kind='EXIT',direction=direction,quantity=1,price=str(price),owned_order_confirmed=True));self.reconcile()
            except Exception as e:self.emit('EXIT_BLOCKED',date=day,asset=asset,reason=str(e) if re.fullmatch(r'[A-Z0-9_:.-]+',str(e)) else type(e).__name__)
    def cancel_due(self):
        t=self.clock();snap=self.reconcile()
        for x in self.unresolved():
            if not x.get('broker_id') or x['state'] not in ('ACCEPTED','PARTIAL'):continue
            admin=approval_for(x,t,(self.b.binding or {}).get('account_hash'))
            deadline=dt(admin['expires_at']) if admin else at(x['date'],settings()['deadline_kst'])
            due=(t>=min(deadline,dt(x.get('submitted_at',iso(at(x['date'],'08:35:00'))))+timedelta(seconds=59)) or (RUN/'STOP_NEW_ENTRIES').exists()) if x['kind']=='ENTRY' else t>=dt(x.get('submitted_at',iso(t)))+timedelta(seconds=59)
            if not due:continue
            matches=[o for o in snap['orders'] if str(o.get('occurs1_ord_no',''))==x['broker_id'] and row_matches(x,o)]
            if len(matches)!=1 or D(str(matches[0].get('occurs1_ord_rem_qty','0')))!=1 or D(str(matches[0].get('occurs1_exec_qty','0')))!=0:continue
            last=self.s.get('cancel-attempt:'+x['key'])
            if last and (t-dt(last['at'])).total_seconds()<60:continue
            self.s.set('cancel-attempt:'+x['key'],dict(at=iso(t)))
            self.s.update_intent(x['key'],'CANCEL_UNKNOWN')
            try:self.b.send(dict(x,kind='CANCEL',owned_order_confirmed=True),t);self.reconcile()
            except Exception as e:
                proof=getattr(self.b,'last_order_transport',None)
                if proof is not None and proof.get('http_started') is False:self.s.update_intent(x['key'],x['state'])
                self.emit('CANCEL_NOT_SENT' if proof is not None and proof.get('http_started') is False else 'CANCEL_UNKNOWN',date=x['date'],asset=x['asset'],reason=type(e).__name__)
            # Missing history alone is NOT a confirmed cancellation; keep blocking.
