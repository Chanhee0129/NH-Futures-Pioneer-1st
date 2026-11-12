"""Overseas DEMO-only sequential pair execution. No LLM or market orders here.

Wire, numeric parsers and fsync/atomic writes reuse Week03. REST snapshots are
authoritative; absence of an order never proves cancellation or a fill. Unknown
responses are reconciled, never retried. A shared account lock is held by runner.
"""
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import time

from week03.run import atomic_json
from week03.archive.src.execution.nh_demo import number, quantity, order_id, Rejected, UnknownOrder
from .api import ReadClient
from .catalog import account_snapshot

UTC = timezone.utc


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


class DemoOrderPort:
    """Write capability is separate from ReadClient and requires fresh authorization.

    authorize(request, closing) performs current account/quote/risk checks. It
    returns a time-limited permit. No arbitrary URL, market order or REAL config.
    """
    environment = 'DEMO'
    is_simulated = False
    def __init__(self, client, contracts, authorize, *, enabled=False, environment='DEMO'):
        if environment != 'DEMO' or os.environ.get('NH_ENV', 'DEMO') != 'DEMO':
            raise ValueError('REAL_FORBIDDEN')
        if not isinstance(client, ReadClient):
            raise ValueError('FIXED_DEMO_CLIENT_REQUIRED')
        self.client, self.contracts, self.authorize = client, contracts, authorize
        self.enabled = enabled is True
        self.clock = client.clock
        self.wire_requests=0
        self.wire_acks=0
        self.persist_before_send=None

    def snapshot(self):
        return account_snapshot(self.client)

    def place(self, req, *, closing=False, cancel_id=None):
        if (not self.enabled or not self.client.authentication.get('demo_scope_confirmed')
                or not self.client._token or os.environ.get('NH_ENV', 'DEMO') != 'DEMO'):
            raise ValueError('DEMO_ORDER_DISABLED')
        c = self.contracts.get(req['symbol'])
        if not c or req['side'] not in ('BUY', 'SELL') or type(req['quantity']) is not int or not 1 <= req['quantity'] <= 30:
            raise ValueError('INVALID_ORDER_IDENTITY')
        price = number(req['limit_price'])
        if price <= 0 or price % number(c['tick']):
            raise ValueError('INVALID_LIMIT_PRICE')
        try:
            permit = self.authorize({**req, 'cancel_id': cancel_id}, closing or cancel_id is not None)
        except ValueError as exc:
            code=str(exc)
            raise Rejected('LOCAL_PRECHECK_'+(code if code.replace('_','').isalnum() else 'FAILED')) from None
        if (permit.get('approved') is not True or permit.get('environment') != 'DEMO'
                or not 0 <= (self.clock()-permit['at']).total_seconds() <= 1):
            raise ValueError('FRESH_ORDER_PERMIT_REQUIRED')
        # Account checks take time. The final protected limit uses the last quote,
        # and is durably stored before the wire call, with no quantity/direction change.
        if 'limit_price' in permit:
            price=number(permit['limit_price'])
            if price<=0 or price%number(c['tick']):raise Rejected('INVALID_FINAL_LIMIT')
            req['limit_price']=str(price)
        if self.persist_before_send is None:raise Rejected('DURABLE_WRITE_HOOK_REQUIRED')
        self.persist_before_send(req)
        payload = {'qt_div_cd': '3' if cancel_id else '1', 'sym': req['symbol'],
            'trd_div_cd': '1' if req['side']=='BUY' else '2', 'glb_ord_tp_cd': '2',
            'ord_qty': str(req['quantity']), 'ord_pric': format(price,'f'),
            'stop_pric': '', 'org_ord_no': order_id(cancel_id) if cancel_id else '0'}
        wait = .4-(time.monotonic()-self.client._last_call)
        if wait > 0:self.client.sleep(wait)
        # Permit and TTL also apply after rate limiting.
        if (self.clock()-permit['at']).total_seconds() > 1:
            raise ValueError('ORDER_PERMIT_EXPIRED')
        self.client._last_call = time.monotonic()
        try:
            self.wire_requests+=1
            status, body = self.client._wire('/trade/v1/overseas/order',payload,self.client._token)
        except Exception:
            raise UnknownOrder('ORDER_TRANSPORT_UNKNOWN') from None
        if not isinstance(body,dict):raise UnknownOrder('ORDER_RESPONSE_SHAPE_UNKNOWN')
        business = str(body.get('err_cd') or '').strip()
        if business.isdigit() and int(business):raise Rejected('ORDER_BUSINESS_REJECTED_'+business[:24])
        codes = [str(body.get(k) or '').strip() for k in ('errorCode','msg_cd','err_cd')]
        if status != 200 or any(c not in ('','EGW002') and not (c.isdigit() and int(c)==0) for c in codes):
            raise UnknownOrder('ORDER_GATEWAY_UNKNOWN')
        try:
            result=order_id(body.get('ord_no'))
            self.wire_acks+=1
            return result
        except Exception:raise UnknownOrder('ACK_WITHOUT_ORDER_NUMBER') from None


def history_rows(raw):
    """Allowlisted normalized rows, including exact server fill identifiers."""
    out=[]
    for r in raw:
        def v(k):return r.get('occurs1_'+k)
        oid=order_id(v('ord_no'))
        q,filled,remaining,cancelled=[quantity(v(k)) for k in ('ord_qty','exec_qty','ord_rem_qty','cxl_qty')]
        if filled+remaining+cancelled > q:raise ValueError('ORDER_QUANTITY_INCONSISTENT')
        avg=number(v('ord_avg_pric')) if filled else Decimal(0)
        fid=str(v('exec_no') or '').strip()
        if filled and (avg <= 0 or not fid or not fid.isdigit() or int(fid)==0):
            raise ValueError('FILL_PRICE_OR_ID_UNVERIFIED')
        out.append({'order_id':oid,'symbol':str(v('sym')).strip(),
                    'side':{'1':'BUY','2':'SELL'}.get(str(v('trd_tp')).strip()),
                    'quantity':q,'filled':filled,'remaining':remaining,'cancelled':cancelled,
                    'average_price':str(avg),'fill_id':fid,'status':str(v('ord_sts')).strip(),
                    'kind':str(v('qt_tp')).strip(),'original_id':str(v('org_ord_no')).strip(),
                    'limit_price':str(number(v('ord_pric'))),
                    'server_received_at':str(v('ord_rcv_tm')).strip(),
                    'server_filled_at':str(v('exec_tm')).strip()})
    return out


def positions(raw):
    out={}
    for r in raw:
        symbol=str(r['occurs1_sym']).strip()
        side={'1':1,'2':-1}.get(str(r['occurs1_trd_tp']).strip())
        if side is None:raise ValueError('POSITION_SIDE_UNKNOWN')
        q=quantity(r['occurs1_opint_qty'])
        if q and symbol in out and out[symbol]*side<0:
            raise ValueError('OPPOSING_GROSS_POSITIONS')
        out[symbol]=out.get(symbol,0)+side*q
    return {k:v for k,v in out.items() if v}


class DurableExecution:
    def __init__(self, path, *, clock=None):
        self.path=Path(path);self.clock=clock or (lambda:datetime.now(UTC))
        self.data=None
        if self.path.exists():
            doc=json.loads(self.path.read_text(encoding='utf-8'));signature=doc.pop('checksum')
            if signature != digest(doc):raise ValueError('EXECUTION_STATE_CORRUPT')
            self.data=doc

    def save(self):
        atomic_json(self.path,{**self.data,'checksum':digest(self.data)})

    def event(self,state,**fields):
        self.data['state']=state
        row={'at':self.clock().isoformat(),'state':state,'execution_id':self.data['execution_id'],**fields}
        self.data['transitions'].append(row)
        self.save()  # durable state before any next side effect
        with self.path.with_suffix('.jsonl').open('a',encoding='utf-8') as f:
            f.write(json.dumps(row,allow_nan=False)+'\n');f.flush();os.fsync(f.fileno())


class PairExecution:
    """One bounded execution. Restarts recover this execution; never reopen it."""
    def __init__(self, broker, store, *, clock=None, sleep=time.sleep, wait_seconds=10):
        self.broker,self.store=broker,store
        self.clock=clock or broker.clock;self.sleep=sleep;self.wait_seconds=wait_seconds
        if isinstance(broker,DemoOrderPort):
            broker.persist_before_send=lambda req:self.store.event('SUBMITTING',key=req['key'],final_limit_price=req['limit_price'])

    @property
    def data(self):return self.store.data

    def start(self, plan):
        if self.data is not None:raise ValueError('EXISTING_EXECUTION_RECOVERY_REQUIRED')
        if plan['purpose'] not in ('DEMO_API_SMOKE','STRATEGY') or plan['environment']!='DEMO':
            raise ValueError('INVALID_EXECUTION_PURPOSE')
        if plan['purpose']=='STRATEGY':
            validator=getattr(self.broker,'validate_strategy_permit',None)
            if not callable(validator) or validator(plan) is not True:
                raise ValueError('STRATEGY_PERMIT_REQUIRED')
        if (len(plan['legs'])!=2 or len({l['symbol'] for l in plan['legs']})!=2 or
                {l['side'] for l in plan['legs']}!={'BUY','SELL'}):
            raise ValueError('TWO_OPPOSITE_LEGS_REQUIRED')
        snap=self.broker.snapshot()
        if positions(snap['positions']) or snap['pending']:raise ValueError('ACCOUNT_NOT_FLAT')
        self.store.data={'version':1,'execution_id':plan['execution_id'],'candidate_id':plan['candidate_id'],
            'plan':plan,'state':'CREATED','orders':[],'transitions':[],
            'baseline_order_ids':[r['order_id'] for r in history_rows(snap['orders'])],
            'baseline_deposit':self._cash(snap['deposit']), 'max_requests':12,
            'request_count':0,'demo_api_e2e_success':False,'strategy_e2e_success':False}
        self.store.event('CREATED',purpose=plan['purpose'])
        self.store.event('PRECHECK_PASSED')

    @staticmethod
    def _cash(dep):
        if dep.get('cur_cd')!='USD':raise ValueError('DEPOSIT_CURRENCY_UNKNOWN')
        return {k:str(number(dep[k])) for k in ('fee','etc_fee','cls_pl_amt','dps_aset_amt')}

    def expected_positions(self):
        out={}
        for o in self.data['orders']:
            q=o.get('filled',0)*(1 if o['side']=='BUY' else -1)
            out[o['symbol']]=out.get(o['symbol'],0)+q
        return {s:q for s,q in out.items() if q}

    def execution_hint(self,order_number,fill_number):
        """Optional O1 hint: deduplicate, then query REST. Never trust a hint as a fill.

        The current runner polls REST; this is the narrow integration surface for
        an authenticated O1 consumer. A different account/order is not accepted.
        """
        oid=order_id(order_number);fid=order_id(fill_number)
        if not any(o.get('order_id')==oid for o in self.data['orders']):
            raise ValueError('UNKNOWN_EXECUTION_HINT_ORDER')
        key=oid+':'+fid
        hints=self.data.setdefault('execution_hints',[])
        if key in hints:return False
        self.refresh();hints.append(key);self.store.save();return True

    def refresh(self):
        snap=self.broker.snapshot();rows=history_rows(snap['orders'])
        known=set(self.data['baseline_order_ids']) | {o['order_id'] for o in self.data['orders'] if o.get('order_id')}
        for o in self.data['orders']:
            if not o.get('order_id') and o['state']=='UNKNOWN_ORDER_STATE':
                # Timeout recovery requires one unique new order matching all fields and time.
                choices=[r for r in rows if r['order_id'] not in known and r['kind']=='1'
                         and all(r[k]==o[k] for k in ('symbol','side','quantity'))
                         and number(r['limit_price'])==number(o['limit_price'])
                         and r['server_received_at']>=o['sent_kst']]
                if len(choices)==1:
                    o['order_id']=choices[0]['order_id'];o['state']='ACKNOWLEDGED'
                    self.store.event('ACKNOWLEDGED',idempotency_key=o['key'],recovered=True)
            if o.get('order_id'):
                known.add(o['order_id'])
                candidates=[r for r in rows if r['order_id']==o['order_id']]
                if not candidates:
                    if o['state'] not in ('FILLED','REJECTED','CANCELLED'):
                        o['state']='UNKNOWN_ORDER_STATE'
                    continue
                r=max(candidates,key=lambda r:r['filled'])
                if any(r[k]!=o[k] for k in ('symbol','side','quantity')) or r['filled']<o.get('filled',0):
                    raise ValueError('ORDER_RECONCILIATION_MISMATCH')
                o.update(filled=r['filled'],remaining=r['remaining'],cancelled=r['cancelled'],
                         average_price=r['average_price'],server_received_at=r['server_received_at'],
                         server_filled_at=r['server_filled_at'])
                o['fill_ids']=sorted(set(o.get('fill_ids',[]))|{x['fill_id'] for x in candidates if x['filled']})
                previous=o['state']
                if r['filled']==o['quantity'] and r['remaining']==0:o['state']='FILLED'
                elif r['cancelled']+r['filled']==o['quantity'] and r['remaining']==0:o['state']='CANCELLED'
                elif r['status']=='9' and r['filled']==0:o['state']='REJECTED'
                elif r['filled']>0:o['state']='PARTIALLY_FILLED'
                else:o['state']='ACKNOWLEDGED'
                if previous!=o['state']:self.store.event(o['state'],key=o['key'],filled=o['filled'])
        # Cancel records reference a known original; unrelated new orders are interference.
        if any(r['order_id'] not in known and not (r['kind']=='3' and str(int(r['original_id'] or '0')) in known) for r in rows):
            raise ValueError('OTHER_ACCOUNT_ORDER_DETECTED')
        self.store.save()
        return snap

    def submit(self, request, key, *, closing=False):
        existing=[o for o in self.data['orders'] if o['key']==key]
        if existing:return existing[0]  # persistent local idempotency
        if self.data['request_count']>=self.data['max_requests']:raise ValueError('ORDER_REQUEST_LIMIT')
        from .market import KST
        o={**request,'limit_price':str(number(request['limit_price'])),'key':key,'closing':closing,
           'state':'SUBMITTING','filled':0,'remaining':request['quantity'],'cancelled':0,
           'sent_at':self.clock().isoformat(),'sent_kst':self.clock().astimezone(KST).strftime('%Y%m%d%H%M%S')}
        self.data['orders'].append(o);self.data['request_count']+=1
        self.store.event('SUBMITTING',key=key,closing=closing)
        try:
            oid=self.broker.place(o,closing=closing)
            o.update(order_id=oid,state='SUBMITTED')
            self.store.event('SUBMITTED',key=key)
            o['state']='ACKNOWLEDGED';self.store.event('ACKNOWLEDGED',key=key)
        except Rejected as exc:
            o['state']='REJECTED';o['remaining']=0
            o['reject_reason']=str(exc)
            self.store.event('REJECTED',key=key,reason=str(exc))
        except UnknownOrder:
            o['state']='UNKNOWN_ORDER_STATE';self.store.event('UNKNOWN_ORDER_STATE',key=key)
        except Exception:
            # A local precheck error never reaches the wire in DemoOrderPort. Unknown
            # broker implementations are conservatively treated as possibly submitted.
            o['state']='UNKNOWN_ORDER_STATE';self.store.event('UNKNOWN_ORDER_STATE',key=key)
            raise
        return o

    def wait(self,o):
        deadline=time.monotonic()+self.wait_seconds
        while True:
            self.refresh()
            if o['state'] in ('FILLED','CANCELLED','REJECTED'):return o['state']
            if time.monotonic()>=deadline:return o['state']
            self.sleep(.4)

    def cancel(self,o):
        if o['state'] in ('FILLED','CANCELLED','REJECTED'):return
        if not o.get('order_id') or o.get('cancel_attempted'):
            raise ValueError('CANCEL_STATE_UNKNOWN')
        if self.data['request_count']>=self.data['max_requests']:raise ValueError('ORDER_REQUEST_LIMIT')
        o['cancel_attempted']=True;self.data['request_count']+=1
        self.store.event('CANCEL_PENDING',key=o['key'])
        try:
            o['cancel_order_id']=self.broker.place({**o,'quantity':o['remaining']},closing=True,cancel_id=o['order_id'])
        except (Rejected,UnknownOrder):pass  # a racing fill is resolved by inquiry
        self.store.save();self.wait(o)
        if o['state'] not in ('FILLED','CANCELLED','REJECTED'):
            raise ValueError('CANCEL_NOT_CONFIRMED')

    def enter(self, price_request):
        for index,leg in enumerate(self.data['plan']['legs']):
            if index:self.store.event('HEDGE_PENDING')
            req=price_request(leg,False)
            o=self.submit(req,'entry-'+str(index))
            state=self.wait(o)
            if state!='FILLED':
                if state!='REJECTED':self.cancel(o)
                self.store.event('PARTIAL_HEDGE')
                return False
            snap=self.refresh()
            if positions(snap['positions'])!=self.expected_positions():
                raise ValueError('ENTRY_POSITION_MISMATCH')
        entries={o['symbol']:o for o in self.data['orders'] if not o['closing']}
        basis=self.data['plan'].get('hedge_basis')
        if basis:
            mult={l['symbol']:number(l['multiplier']) for l in self.data['plan']['legs']}
            exposures={s:o['filled']*number(o['average_price'])*mult[s] for s,o in entries.items()}
            beta=number(self.data['plan']['beta'])
            error=abs(exposures[basis['hedge_symbol']]/exposures[basis['primary_symbol']]-beta)/beta
            gross=sum(exposures.values())*number(self.data['plan']['usdkrw'])
            self.data['actual_hedge_error']=str(error);self.data['actual_gross_notional_krw']=str(gross)
            if error>Decimal('.05') or gross>100_000_000:
                self.data['filled_exposure_limit_failed']=True
                self.store.event('PARTIAL_HEDGE',reason='FILLED_EXPOSURE_LIMIT');return False
            self.store.save()
        self.store.event('HEDGED')
        return True

    def close(self, price_request):
        self.store.event('EXIT_REQUESTED')
        for o in list(self.data['orders']):
            if o['state'] not in ('FILLED','CANCELLED','REJECTED'):self.cancel(o)
        # Exit every actual position; never submit the originally intended quantity blindly.
        for attempt in range(2):
            snap=self.refresh()
            current=positions(snap['positions'])
            if snap['pending'] or current!=self.expected_positions():
                raise ValueError('EXIT_ACCOUNT_MISMATCH')
            if not current:return self.reconcile()
            for index,leg in enumerate(self.data['plan']['legs']):
                q=current.get(leg['symbol'],0)
                if not q:continue
                req=price_request({**leg,'side':'SELL' if q>0 else 'BUY','quantity':abs(q)},True)
                self.store.event('CLOSING')
                # A locally rejected or cancelled close must not block a fresh close of the
                # same leg through key reuse after restart (11/12 smoke recovery).
                prior=sum(1 for x in self.data['orders'] if x['closing'] and x['symbol']==leg['symbol'])
                o=self.submit(req,f'close-{attempt}-{index}'+(f'-r{prior}' if prior else ''),closing=True)
                if self.wait(o)!='FILLED':self.cancel(o)
        return self.reconcile()

    def reconcile(self):
        snap=self.refresh()
        if (positions(snap['positions']) or snap['pending'] or self.expected_positions()
                or any(o['state'] not in ('FILLED','CANCELLED','REJECTED') for o in self.data['orders'])):
            raise ValueError('ACCOUNT_NOT_RECONCILED')
        cash=self._cash(snap['deposit']);before=self.data['baseline_deposit']
        gross=Decimal(0)
        multipliers={leg['symbol']:number(leg['multiplier']) for leg in self.data['plan']['legs']}
        for o in self.data['orders']:
            if o['filled']:
                gross+=(1 if o['side']=='SELL' else -1)*number(o['average_price'])*o['filled']*multipliers[o['symbol']]
        fee=number(cash['fee'])-number(before['fee'])
        pnl_ok=(fee>=0 and number(cash['etc_fee'])==number(before['etc_fee']) and
            number(cash['cls_pl_amt'])-number(before['cls_pl_amt'])==gross and
            number(cash['dps_aset_amt'])-number(before['dps_aset_amt'])==gross-fee)
        self.data['reconciliation']={'positions':0,'pending':0,'fill_quantity_balanced':True,
            'scope':'PAPER' if getattr(self.broker,'is_simulated',True) else 'NH_DEMO',
            'pnl_verified':pnl_ok,'gross_usd':str(gross) if pnl_ok else None,
            'fees_usd':str(fee) if pnl_ok else None,'net_usd':str(gross-fee) if pnl_ok else None}
        self.store.event('CLOSED');self.store.event('RECONCILED')
        entries=[o for o in self.data['orders'] if not o['closing']]
        success=(len(entries)==2 and all(o['filled']==o['quantity'] for o in entries)
                 and not self.data.get('filled_exposure_limit_failed',False))
        self.data['execution_e2e_complete']=success
        actual=getattr(self.broker,'is_simulated',True) is False
        self.data['demo_api_e2e_success']=success and actual and self.data['plan']['purpose']=='DEMO_API_SMOKE'
        certify=getattr(self.broker,'certify_strategy_completion',None)
        self.data['strategy_e2e_success']=bool(success and actual and pnl_ok and self.data['plan']['purpose']=='STRATEGY'
            and callable(certify) and certify(self.data) is True)
        self.store.save()
        return self.data['reconciliation']

    def recover(self, price_request):
        """Never resume entry after restart. Resolve unknown orders then flatten."""
        if self.data is None:raise ValueError('NO_RECOVERY_STATE')
        for o in self.data['orders']:
            if o['state']=='SUBMITTING':o['state']='UNKNOWN_ORDER_STATE'
        self.store.event('RECOVERY_REQUIRED')
        snap=self.refresh()
        # NH DEMO drops cancelled overseas orders from every order-history view (audit
        # finding F36). Absence alone never proves a cancel; it is accepted only when
        # the cancel was actually requested, nothing is pending, and the account's
        # positions equal exactly the fills this journal already knows about.
        rows={r['order_id'] for r in history_rows(snap['orders'])}
        for o in self.data['orders']:
            if (o['state']=='UNKNOWN_ORDER_STATE' and o.get('cancel_attempted') and o.get('order_id')
                    and o['order_id'] not in rows and not snap['pending']
                    and positions(snap['positions'])==self.expected_positions()):
                o['state']='CANCELLED';o['cancelled']=o['remaining'];o['remaining']=0
                self.store.event('CANCELLED',key=o['key'],reason='VANISHED_AFTER_CANCEL_POSITIONS_CONSISTENT')
        return self.close(price_request)
