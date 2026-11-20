"""Thin overseas adapter over the existing read-only collector's DEMO authentication.

Wire mapping follows the inspected overseas_futureoption_functions.py and NH SDK.
Write requests are never automatically retried. This module is not a fill simulator.
"""
from datetime import datetime,timezone
import json
import math
import re
from pathlib import Path
import time
from week05_old.collect_data import DemoClient,ALLOWED,response_rows,account_probe
from week05_old.models import Quote,instant,KST

HOST='https://apidemo.futures.co.kr'
ALLOWED.update(('POST','/trade/v1/overseas/'+p) for p in ('open-interest','order-history','deposit'))


def count(value):
    number=float(value)
    if not math.isfinite(number) or number<0 or not number.is_integer():raise ValueError('BAD_ACCOUNT_QUANTITY')
    return int(number)


def failed_code(value):
    code=str(value or '').strip()
    return bool(code) and set(code)!={'0'}


class NHMarketData:
    """Read-only requests shared by the market feed and the NH broker."""

    def __init__(self, client):
        self.client = client

    def query(self,name,body):
        data,rec=self.client.call('/trade/v1/overseas/'+name,body,label='engine_read:'+name)
        if rec['http_status']==401:
            # Safe read may refresh once; order submission has no such retry.
            if self.client.authenticate()!='PASS':raise RuntimeError('TOKEN_REFRESH_FAILED')
            data,rec=self.client.call('/trade/v1/overseas/'+name,body,label='engine_read_retry:'+name)
        if rec['http_status']!=200 or failed_code(data.get('errorCode')) or failed_code(data.get('err_cd')):
            raise RuntimeError('NH_READ_UNAVAILABLE')
        return data,rec


class NHBroker(NHMarketData):
    synthetic=False
    def __init__(self,client,approval=None,*,research_demo=False,explicit_cli_approval=False):
        super().__init__(client)
        self.approval=approval or {}; self.owned=set()
        self.host=HOST
        self.research_demo=research_demo is True
        self.explicit_cli_approval=explicit_cli_approval is True

    def write_guard(self):
        a=self.approval
        if a.get('environment')!='DEMO' or a.get('host')!=HOST or self.host!=HOST:
            raise ValueError('NON_DEMO_ACCOUNT_BLOCKED')
        if self.research_demo:
            if not self.explicit_cli_approval:
                raise ValueError('EXPLICIT_RESEARCH_DEMO_CLI_REQUIRED')
            if re.fullmatch(r'(M6B|6B)[HMUZ]\d{2}',str(a.get('symbol',''))) is None:
                raise ValueError('RESEARCH_DEMO_GBP_SYMBOL_REQUIRED')
            return
        if a.get('enabled') is not True or a.get('explicit_demo_approval') is not True:
            raise ValueError('DEMO_APPROVAL_REQUIRED')
        if not a.get('instrument_verified') or not a.get('fees_verified'):
            raise ValueError('DEMO_PREFLIGHT_NOT_VERIFIED')

    def pages(self,name,body):
        rows=[]; key=''; seen=set()
        for _ in range(20):
            data,_=self.query(name,{**body,'nxt_key':key}); rows+=response_rows(data)
            new=str(data.get('nxt_key') or '').strip()
            if not new or set(new)=={'9'}:return rows
            if new in seen or new==key:raise ValueError('ACCOUNT_PAGINATION_REPEATED')
            seen.add(new); key=new
        raise ValueError('ACCOUNT_PAGINATION_INCOMPLETE')

    def snapshot(self,symbol,owned_order=None):
        positions=self.pages('open-interest',{})
        orders=self.pages('order-history',{'inq_div':'0','trd_div_cd':'0','prd_cd':''})
        position=0; foreign=False
        for row in positions:
            if row.get('occurs1_sym')==symbol:
                side=str(row['occurs1_trd_tp']).strip()
                if side not in ('1','2'):raise ValueError('UNKNOWN_POSITION_SIDE')
                position+=(1 if side=='1' else -1)*count(row['occurs1_opint_qty'])
        owned=self.owned|({owned_order} if owned_order else set())
        for row in orders:
            if row.get('occurs1_sym')==symbol and count(row['occurs1_ord_rem_qty'])>0:
                foreign |= str(row['occurs1_ord_no']).strip() not in owned
        return {'position':position,'foreign_orders':foreign}

    def order(self,order_id):
        self.owned.add(order_id)
        rows=self.pages('order-history',{'inq_div':'0','trd_div_cd':'0','prd_cd':''})
        row=next((r for r in rows if str(r['occurs1_ord_no']).strip()==order_id),None)
        if row is None:raise ValueError('ORDER_NOT_YET_VISIBLE')
        statuses={'1':'ACCEPTED','3':'ACCEPTED','4':'PARTIAL','6':'FILLED','8':'CANCELLED','9':'REJECTED'}
        filled=count(row['occurs1_exec_qty']); avg=row.get('occurs1_ord_avg_pric')
        return {'status':statuses.get(str(row['occurs1_ord_sts']).strip(),'UNKNOWN'),'filled':filled,
                'remaining':count(row['occurs1_ord_rem_qty']),'average_price':float(avg) if avg else None}

    def _write(self,body):
        self.write_guard()
        if body['sym']!=self.approval.get('symbol'):raise ValueError('UNAPPROVED_SYMBOL')
        # Query object never gets an order allowlist entry. No auth body, token or account in audit.
        time.sleep(max(0,.8-(time.monotonic()-self.client.last)))
        self.client.last=time.monotonic()
        # Recheck stream after the preceding account reads/rate-limit delay, before an order POST.
        # Cancellation remains allowed without a valid market quote.
        if body.get('qt_div_cd')!='3' and hasattr(self,'current_quote'):
            quote=self.current_quote()
            if quote is None or not quote.valid(datetime.now(timezone.utc)):
                raise ValueError('MARKET_STREAM_NOT_FRESH')
        response=self.client.session.post(HOST+'/trade/v1/overseas/order',json=body,
            headers={'Authorization':'Bearer '+self.client.token},timeout=(5,10),allow_redirects=False)
        if response.status_code!=200:raise RuntimeError('ORDER_OUTCOME_UNKNOWN')
        data=response.json()
        oid=str(data.get('ord_no') or '').strip()
        failed=failed_code(data.get('errorCode')) or failed_code(data.get('err_cd'))
        valid_oid=bool(oid) and set(oid)!={'0'}
        if failed:
            business=str(data.get('err_cd') or '').strip()
            if business.isdecimal() and int(business)!=0 and not valid_oid:
                return {'rejected':True}
            raise RuntimeError('ORDER_OUTCOME_UNKNOWN')
        if not valid_oid:raise RuntimeError('ORDER_ACK_UNVERIFIED')
        self.owned.add(oid)
        return {'order_id':oid}

    def submit(self,symbol,side,quantity,price,decision_id):
        if quantity!=1:raise ValueError('MAX_ONE_CONTRACT')
        self.write_guard()
        data,_=self.query('orderable-quantity',{'sym':symbol,'glb_ord_tp_cd':'2','ord_pric':str(price),'stop_pric':''})
        # A sell that closes an owned long may have no NEW sell capacity. Ownership is checked by engine.
        snapshot=self.snapshot(symbol)
        reducing=(snapshot['position']>0 and side=='SHORT') or (snapshot['position']<0 and side=='LONG')
        key='new_buy_ord_psb_qty' if side=='LONG' else 'new_sel_ord_psb_qty'
        if not reducing and count(data.get(key,'0'))<quantity:return {'rejected':True}
        return self._write({'qt_div_cd':'1','sym':symbol,'trd_div_cd':'1' if side=='LONG' else '2',
            'glb_ord_tp_cd':'2','ord_qty':str(quantity),'ord_pric':str(price),'stop_pric':'','org_ord_no':'0'})

    def cancel(self,order_id,symbol,side,remaining,price):
        if order_id not in self.owned:raise ValueError('UNOWNED_CANCELLATION')
        return self._write({'qt_div_cd':'3','sym':symbol,'trd_div_cd':'1' if side=='LONG' else '2',
            'glb_ord_tp_cd':'2','ord_qty':str(remaining),'ord_pric':str(price),'stop_pric':'','org_ord_no':order_id})

    def quote(self,symbol):
        data,rec=self.query('bid-price',{'exch_cd':'FCME','sym':symbol})
        # REST book timestamp fields need empirical proof; receipt alone cannot prove freshness.
        stamp=data.get('ko_exec_tm') or data.get('trd_tm')
        if not stamp:raise ValueError('REST_BOOK_TIMESTAMP_NOT_VERIFIED_USE_WS')
        received=instant(rec['received_at']); day=received.astimezone(KST).strftime('%Y%m%d')
        observed=datetime.strptime(day+str(stamp).zfill(6),'%Y%m%d%H%M%S').replace(tzinfo=KST)
        return Quote(symbol,float(data['bid_pric_1']),float(data['ask_pric_1']),observed,received)
