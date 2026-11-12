"""Fresh deterministic gates for the isolated DEMO API smoke test.

The public fee schedule is an estimate; actual commissions require deposit/fill
reconciliation. Public margins are cross-checked with this account's orderable
quantities and available USD. The smoke path never grants a strategy permit.
"""
from datetime import datetime, timedelta, time
from decimal import Decimal
from pathlib import Path
from urllib import request, parse
import json
import time as clock_time

from week03.archive.src.execution.nh_demo import number, quantity, NoRedirect
from .catalog import account_snapshot, SPECS, fee_per_side_usd
from .market import KST, session_date
from .pair_selection import integer_allocations
from .demo_execution import positions

MARGIN_URL='https://www.futures.co.kr/DepositOsFutures/api/SGBS7108Q01.do'
FEE_URL='https://www.futures.co.kr/content/Getcontent.do?content=3000167'


def public_costs(clock):
    opener=request.build_opener(NoRedirect())
    p={'fts_opt_div_cd':'F','cmdt_grp_cd':'','exch_vcd':'','curr_cd':'USD',
       'srch_div_cd':'2','cmdt_nm':''}
    with opener.open(request.Request(MARGIN_URL,data=parse.urlencode(p).encode()),timeout=15) as r:
        data=json.loads(r.read(2_000_000))
    margins=json.loads(data['data'])
    with opener.open(FEE_URL,timeout=15) as r:html=r.read(2_000_000)
    from bs4 import BeautifulSoup
    soup=BeautifulSoup(html,'html.parser')
    def tariff(label,expected):
        found=[row for row in soup.select('tr') if row.find(['th','td']) and
               row.find(['th','td']).get_text(' ',strip=True)==label]
        if len(found)!=1 or number(found[0].find_all(['th','td'])[1].get_text())!=expected:
            raise ValueError('PUBLIC_FEE_SCHEDULE_CHANGED')
        return expected
    return {'verified_at':clock().isoformat(),'margin_source':MARGIN_URL,'fee_source':FEE_URL,
            'micro_fee_per_side_usd':tariff('온라인(E-micro)',2),
            'standard_fee_per_side_usd':tariff('온라인상품',8),'account_fee_actual':'NOT_VERIFIED',
            'margins':{r['cmdtcd']:r for r in margins if r['curr_cd']=='USD'}}


def book(raw, c, received):
    # NH requests use FCME; the actual bid-price response identifies CME.
    if raw.get('sym')!=c['code'] or raw.get('exch_cd') not in (c['ExchName'],c['ExchName'].removeprefix('F')):
        raise ValueError('BOOK_IDENTITY_MISMATCH')
    day=session_date(received)
    if raw.get('biz_dt')!=day.strftime('%Y%m%d'):raise ValueError('BOOK_SESSION_MISMATCH')
    local=received.astimezone(KST)
    wall=datetime.strptime(raw['qt_rcv_tm'],'%H%M%S').time()
    stamp=min((datetime.combine(local.date()+timedelta(days=d),wall,KST) for d in (-1,0,1)),
              key=lambda s:abs((received-s).total_seconds()))
    if not 0 <= (received-stamp).total_seconds() <= 5:raise ValueError('QUOTE_TTL')
    bid,ask=number(raw['bid_pric_1']),number(raw['ask_pric_1'])
    if not 0<bid<ask or bid%number(c['tick']) or ask%number(c['tick']):
        raise ValueError('INVALID_BOOK')
    return {'bid':bid,'ask':ask,'bid_qty':quantity(raw['bid_qty_1']),
            'ask_qty':quantity(raw['ask_qty_1']),'at':stamp}


class SmokeRisk:
    purpose='DEMO_API_SMOKE'
    # Entry budget from plan creation to the last entry leg's wire. 30 s matched the
    # 2026-11-10 evening session; the 2026-11-12 morning DEMO gateway answered each
    # REST call in about one second, so the second leg missed it. The limit price
    # envelope (10 ticks from the recorded mid) bounds fills independently of this TTL.
    entry_ttl_seconds=30
    def __init__(self,client,discovery,selection,costs,kill_path):
        self.client,self.discovery,self.selection,self.costs=client,discovery,selection,costs
        self.kill_path=Path(kill_path);self.plan=None;self.executor=None
        self.contracts={discovery['contracts'][r]['master']['code']:discovery['contracts'][r]['master']
                        for r in selection['pair']}

    def _window(self,closing):
        now=self.client.clock();day=session_date(now)
        local=now.astimezone(KST)
        if not time(8,15)<=local.time()<time(23,20):raise ValueError('OUTSIDE_DEMO_OPERATING_WINDOW')
        if not closing and local.time()>=time(22,50):raise ValueError('ENTRY_CUTOFF')
        if self.plan and self.plan['session']!=day.isoformat():raise ValueError('SESSION_CHANGED')
        return now,day

    def books(self):
        # Sparse FX updates can have asynchronous timestamps. Re-poll a bounded
        # number of times; only a genuinely fresh, <=2s-skew pair may be returned.
        for attempt in range(4):
            try:return self._books_once()
            except ValueError as exc:
                if str(exc) not in ('QUOTE_TTL','QUOTE_SKEW') or attempt==3:raise
                clock_time.sleep(.2)

    def _books_once(self):
        books={}
        for code,c in self.contracts.items():
            raw=self.client.read('bid-price',{'exch_cd':c['ExchName'],'sym':code})
            books[code]=book(raw,c,self.client.last_received)
        now=self.client.clock()
        if any(not 0<=(now-v['at']).total_seconds()<=5 for v in books.values()):raise ValueError('QUOTE_TTL')
        stamps=[v['at'] for v in books.values()]
        if (max(stamps)-min(stamps)).total_seconds()>2:raise ValueError('QUOTE_SKEW')
        return books

    def prepare(self,execution_id):
        now,day=self._window(False)
        if self.kill_path.exists():raise ValueError('KILL_SWITCH')
        # Historical quote size is a measurement, not a permanent prohibition.
        # All statistical/cap failures persist; current sizes are checked below.
        if set(self.selection['blockers'])-{'TOP_OF_BOOK_QUANTITY'}:raise ValueError('PAIR_SCREEN_FAILED')
        quant=self.selection['quant']
        if (quant.get('status')!='STABLE_EXPOSURE' or quant.get('samples',0)<80 or
                not 1<=(day-datetime.fromisoformat(quant['last']).date()).days<=5):
            raise ValueError('EXPOSURE_CALIBRATION_STALE_OR_INSUFFICIENT')
        if not self.client.authentication.get('demo_scope_confirmed'):raise ValueError('DEMO_IDENTITY_UNVERIFIED')
        snap=account_snapshot(self.client)
        if positions(snap['positions']) or snap['pending']:raise ValueError('ACCOUNT_NOT_FLAT')
        dep=snap['deposit'];fx=float(number(dep['ref_exrt']));fx_at=self.client.last_received
        quotes=self.books()
        roots=self.selection['pair'];items=self.discovery['contracts']
        notionals=[float(quotes[items[r]['master']['code']]['ask'])*SPECS[r][0] for r in roots]
        alloc=integer_allocations(*notionals,self.selection['quant']['beta'],fx,fx_at,self.client.clock())
        if not alloc:raise ValueError('NO_INTEGER_HEDGE_UNDER_CAP')
        best=alloc[0];legs=[];margin=Decimal(0)
        for i,r in enumerate(roots):
            c=items[r]['master'];code=c['code'];q=best['qty_a' if i==0 else 'qty_b'];b=quotes[code]
            expiries=[x for x in items[r]['expiry'] if x['occurs1_sym']==code]
            if len(expiries)!=1:raise ValueError('EXPIRY_UNVERIFIED')
            for field in ('occurs1_exp_dt','occurs1_fst_ntf_dt'):
                if (datetime.strptime(expiries[0][field],'%Y%m%d').date()-day).days<=7:
                    raise ValueError('EXPIRY_OR_DELIVERY_WINDOW')
            if items[r]['hours']['occurs1_trd_tm_inf']!='08:00 ~ 07:00':
                raise ValueError('CURRENT_SESSION_HOURS_UNVERIFIED')
            m=self.costs['margins'].get(r)
            if not m or datetime.strptime(m['apl_dt'],'%Y%m%d').date()>day or number(m['ctr_mrgn_amt'])<=0:
                raise ValueError('MARGIN_UNVERIFIED')
            margin+=q*number(m['ctr_mrgn_amt'])
            if min(b['bid_qty'],b['ask_qty'])<q:raise ValueError('QUOTE_SIZE')
            if (b['ask']-b['bid'])/number(c['tick'])>3:raise ValueError('SPREAD_COST')
            oq=self.client.read('orderable-quantity',{'sym':code,'glb_ord_tp_cd':'2',
                       'ord_pric':str(b['ask']),'stop_pric':''})
            if oq.get('cur_cd')!='USD' or min(quantity(oq[k]) for k in ('new_buy_ord_psb_qty','new_sel_ord_psb_qty'))<q:
                raise ValueError('BOTH_LEG_ORDERABLE_QUANTITY')
            legs.append({'root':r,'symbol':code,'side':'BUY' if i==0 else 'SELL','quantity':q,
                         'multiplier':c['multiplier'],'tick':c['tick'],
                         'anchor_mid':str((b['ask']+b['bid'])/2)})
        available=number(dep['ord_psb_amt'])
        if available<margin*2+100:raise ValueError('MARGIN_INSUFFICIENT')
        fee=2*sum(l['quantity']*number(fee_per_side_usd(l['root'],self.costs)) for l in legs)
        # Fixed order-price envelope: at most 10 ticks from each pre-recorded mid.
        price_risk=sum(2*l['quantity']*number(l['tick'])*number(l['multiplier'])*10 for l in legs)
        maximum=fee+price_risk
        if maximum>Decimal(150):raise ValueError('SMOKE_LOSS_BUDGET')
        # Less displayed liquidity first; the next leg is only sent after actual fills.
        legs.sort(key=lambda l:min(quotes[l['symbol']]['bid_qty'],quotes[l['symbol']]['ask_qty'])/l['quantity'])
        plan={'purpose':'DEMO_API_SMOKE','environment':'DEMO','execution_id':execution_id,
              'candidate_id':'smoke:'+execution_id,'session':day.isoformat(),'created_at':now.isoformat(),
              'entry_deadline':(now+timedelta(seconds=self.entry_ttl_seconds)).isoformat(),
              'exit_deadline':(now+timedelta(seconds=max(120,self.entry_ttl_seconds+90))).isoformat(),
              'entry_ttl_seconds':self.entry_ttl_seconds,
              'termination':'immediate close after two fills; partial/reject => cancel and flatten',
              'legs':legs,'beta':self.selection['quant']['beta'],'allocation':best,
              'hedge_basis':{'primary_symbol':items[roots[0]]['master']['code'],
                             'hedge_symbol':items[roots[1]]['master']['code']},
              'usdkrw':fx,'fx_at':fx_at.isoformat(),'margin_requirement_usd':str(margin),
              'public_tariff_round_trip_usd':str(fee),'max_order_envelope_loss_usd':str(maximum),
              'max_requests':12,'price_protection_ticks':10,'strategy_status':'NOT_AUTHORIZED',
              'risk_note':'Limit prices bound fills, not gap losses on unfilled positions. Unknown state stops new entry.'}
        self.plan=plan
        return plan

    def price_request(self,leg,closing):
        self._window(closing)
        q=self.exit_book(leg['symbol']) if closing else self.books()[leg['symbol']]
        c=self.contracts[leg['symbol']]
        price=q['ask']+number(c['tick']) if leg['side']=='BUY' else q['bid']-number(c['tick'])
        # The entry envelope bounds where a NEW position may be opened. Flattening an
        # existing position uses a freshly verified one-tick marketable LIMIT on the
        # exact held quantity (same rule as StrategyRisk); refusing to close because
        # the market left the entry box only prolongs the exposure (11/12 smoke).
        if not closing:self._envelope(leg['symbol'],price)
        return {'symbol':leg['symbol'],'side':leg['side'],'quantity':leg['quantity'],'limit_price':str(price)}

    def exit_book(self,symbol):
        # Closing a single held instrument must not depend on the already-flat leg.
        # Wait for actual fresh data, never relabel old data as current.
        c=self.contracts[symbol]
        deadline=clock_time.monotonic()+15
        while True:
            raw=self.client.read('bid-price',{'exch_cd':c['ExchName'],'sym':symbol})
            try:return book(raw,c,self.client.last_received)
            except ValueError as exc:
                if str(exc)!='QUOTE_TTL' or clock_time.monotonic()>=deadline:raise
                clock_time.sleep(.4)

    def _envelope(self,symbol,price):
        leg=next(l for l in self.plan['legs'] if l['symbol']==symbol)
        if abs(price-number(leg['anchor_mid']))>number(leg['tick'])*self.plan['price_protection_ticks']:
            raise ValueError('PRICE_PROTECTION_ENVELOPE')

    def authorize(self,req,closing):
        now,day=self._window(closing)
        if self.plan is None or self.plan['purpose']!=self.purpose:raise ValueError('NO_SMOKE_PLAN')
        if req.get('cancel_id'):
            return {'approved':True,'environment':'DEMO','at':self.client.clock()}
        if not closing and (self.kill_path.exists() or now>datetime.fromisoformat(self.plan['entry_deadline'])):
            raise ValueError('KILL_OR_ENTRY_TTL')
        snap=account_snapshot(self.client)
        expected=self.executor.expected_positions() if self.executor else {}
        if snap['pending'] or positions(snap['positions'])!=expected:raise ValueError('ACCOUNT_INTERFERENCE')
        if closing:
            pos=positions(snap['positions']).get(req['symbol'],0)
            if not pos or req['side']!=('SELL' if pos>0 else 'BUY') or req['quantity']>abs(pos):
                raise ValueError('EXIT_WOULD_INCREASE_EXPOSURE')
            matching=[r for r in snap['positions'] if r['occurs1_sym']==req['symbol'] and
                      str(r['occurs1_trd_tp']).strip()==('1' if pos>0 else '2')]
            if sum(quantity(r['occurs1_cls_psb_qty']) for r in matching)<req['quantity']:
                raise ValueError('POSITION_CLOSABLE_QUANTITY')
        c=self.contracts[req['symbol']]
        orderable=self.client.read('orderable-quantity',{'sym':req['symbol'],'glb_ord_tp_cd':'2',
                          'ord_pric':req['limit_price'],'stop_pric':''})
        side='buy' if req['side']=='BUY' else 'sel'
        field=(side+'_ord_psb_qty') if closing else ('new_'+side+'_ord_psb_qty')
        if orderable.get('cur_cd')!='USD' or quantity(orderable[field])<req['quantity']:
            raise ValueError('ORDERABLE_QUANTITY')
        quotes={req['symbol']:self.exit_book(req['symbol'])} if closing else self.books()
        q=quotes[req['symbol']]
        if (q['ask_qty'] if req['side']=='BUY' else q['bid_qty'])<req['quantity']:raise ValueError('QUOTE_SIZE')
        price=(q['ask']+number(c['tick'])) if req['side']=='BUY' else (q['bid']-number(c['tick']))
        if not closing:self._envelope(req['symbol'],price)
        if closing:return {'approved':True,'environment':'DEMO','at':self.client.clock(),'limit_price':str(price)}
        fx=float(number(snap['deposit']['ref_exrt']))
        legs=self.plan['legs']
        gross=sum(l['quantity']*float(quotes[l['symbol']]['ask'])*l['multiplier'] for l in legs)*fx
        byroot={l['root']:l for l in legs};a,b=[byroot[r] for r in self.selection['pair']]
        effective=(b['quantity']*float(quotes[b['symbol']]['ask'])*b['multiplier'])/(a['quantity']*float(quotes[a['symbol']]['ask'])*a['multiplier'])
        if not closing and (gross*1.02>100_000_000 or abs(effective-self.plan['beta'])/self.plan['beta']>.05):
            raise ValueError('FRESH_NOTIONAL_OR_HEDGE_FAILED')
        if not closing and number(snap['deposit']['ord_psb_amt'])<number(self.plan['margin_requirement_usd'])+100:
            raise ValueError('FRESH_MARGIN_FAILED')
        if not closing and self.client.clock()>datetime.fromisoformat(self.plan['entry_deadline']):
            raise ValueError('ENTRY_TTL')
        self.final_entry_check(req,quotes,snap)
        return {'approved':True,'environment':'DEMO','at':self.client.clock(),'limit_price':str(price)}

    def final_entry_check(self,req,quotes,account):
        """Extension point after account I/O; smoke gates above stay unchanged."""
