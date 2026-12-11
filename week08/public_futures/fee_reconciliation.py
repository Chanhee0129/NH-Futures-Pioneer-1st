"""Reconcile only isolated NH fills. No credential, broker or order API access."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import re
import sqlite3

from export_public import KST, performance, read
from personal_sync import save

TARIFF='https://www.futures.co.kr/content/Getcontent.do?content=3000167'


def window(db, at):
    # The append-only audit has a monotonic sequence PK, but no timestamp index.
    lo,hi=db.execute('SELECT min(seq),max(seq) FROM audit').fetchone()
    if not lo:return []
    start=(at-timedelta(seconds=18)).astimezone(timezone.utc).isoformat()
    end=(at+timedelta(seconds=12)).astimezone(timezone.utc).isoformat()
    while lo<hi:
        mid=(lo+hi)//2
        row=db.execute('SELECT at FROM audit WHERE seq>=? ORDER BY seq LIMIT 1',(mid,)).fetchone()
        if row[0]<start:lo=mid+1
        else:hi=mid
    rows=[]
    for ts,raw in db.execute("SELECT at,body FROM audit WHERE seq>=? AND phase='READ_RESPONSE' ORDER BY seq LIMIT 600",(lo,)):
        if ts>end:break
        if ts<start:continue
        b=json.loads(raw)
        if b.get('http_status')!=200 or not isinstance(b.get('response'),dict) or b['response'].get('errorCode'):continue
        rows.append((datetime.fromisoformat(ts),b['path'].split('/')[-1],b['response']))
    return rows


def isolated(rows,trade,leg):
    at=datetime.fromisoformat(trade[leg+'_at'])
    side='1' if (trade['direction']=='BUY')==(leg=='entry') else '2'
    deposits=[];orders=[]
    for ts,api,r in rows:
        if api=='deposit' and r.get('cur_cd')=='USD' and r.get('biz_dt') and r.get('fee'):
            deposits.append((ts,r['biz_dt'],Decimal(r['fee'])))
        if api!='order-history':continue
        data=r.get('Occurs1') or []
        if str(r.get('nxt_key','')).strip() or int(r.get('nrec',-1))!=len(data):return None
        fills={}
        for a in data:
            qty=int(a['occurs1_exec_qty'])
            if not qty:continue
            key=(a['occurs1_ord_dt'],a['occurs1_ord_no'],a['occurs1_sym'])
            if key in fills:return None
            fills[key]=(qty,a['occurs1_exec_tm'],a['occurs1_trd_tp'],Decimal(a['occurs1_ord_avg_pric']))
        orders.append((ts,fills))
    if len(orders)<2:return None
    before=orders[0][1];after=orders[-1][1]
    if not all(after.get(k)==v for k,v in before.items()):return None
    added=set(after)-set(before)
    if len(added)!=1:return None
    key=added.pop();qty,stamp,direction,price=after[key]
    if key[2]!=trade['contract'] or qty!=trade['quantity'] or direction!=side:return None
    if abs(price-Decimal(str(trade[leg+'_price'])))>Decimal('0.0000001'):return None
    actual=datetime.strptime(stamp,'%Y%m%d%H%M%S').replace(tzinfo=KST)
    if not -1<=(at-actual).total_seconds()<=12:return None
    if orders[0][0]>=actual or orders[-1][0]<actual:return None
    if any(f!=before and f!=after for _,f in orders):return None
    # Require a stable post-fill fee, a single increase, and no session reset.
    fees=[(ts,v) for ts,day,v in deposits if day==key[0]]
    if len(fees)<3 or fees[0][0]>=actual or fees[-2][0]<actual:return None
    changes=[(ts,b-a) for (_,a),(ts,b) in zip(fees,fees[1:]) if a!=b]
    if len(changes)!=1:return None
    ts,amount=changes[0]
    if amount<=0 or not 0<=(ts-actual).total_seconds()<=10:return None
    if fees[-1][1]!=fees[-2][1] or fees[-1][0]<orders[-1][0]-timedelta(seconds=5):return None
    return amount


def actual_fee(sources,t,leg):
    amounts=set()
    for source in sources:
        path=source/'private/transport_audit.sqlite3'
        if not path.exists():continue
        try:
            with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=2)) as db:
                value=isolated(window(db,datetime.fromisoformat(t[leg+'_at'])),t,leg)
                if value is not None:amounts.add(value)
        except (ValueError,KeyError,TypeError,ArithmeticError,sqlite3.Error):continue
    return amounts.pop() if len(amounts)==1 else None


def official_rates(state):
    file=state/'nh-tariff.json'
    today=datetime.now(KST).date().isoformat()
    prior=read(file,{})
    if prior.get('date')==today and prior.get('url')==TARIFF:return prior['usd']
    import requests
    from bs4 import BeautifulSoup
    response=requests.get(TARIFF,timeout=(3,5),allow_redirects=False)
    response.raise_for_status()
    for table in BeautifulSoup(response.content,'html.parser').select('table'):
        cells=[[c.get_text(strip=True) for c in row.select('th,td')] for row in table.select('tr')]
        if not cells or 'USD' not in cells[0] or 'JPY' not in cells[0]:continue
        i=cells[0].index('USD')
        rates={row[0]:row[i] for row in cells[1:] if len(row)>i and row[0] in ('온라인상품','온라인(E-micro)','온라인(E-nano)') and re.fullmatch(r'[0-9]+(?:\.[0-9]+)?',row[i]) and Decimal(row[i])>0}
        if rates:
            save(file,dict(date=today,url=TARIFF,usd=rates))
            return rates
    return {}


def estimate(sources,t,state):
    for src in sources:
        for product in read(src/'private/master.json',{}).get('contracts',[]):
            if product['symbol']!=t['contract'] or product['asset']!=t['asset']:continue
            fields=product['fields']
            if fields[6]!='F' or product['exchange'] not in ('FCME','FCBT','FNYM','FCOM'):continue
            name=' '.join(fields[3:5]).lower()
            category='온라인(E-micro)' if 'micro' in name or '마이크로' in name else '온라인(E-nano)' if 'nano' in name or '나노' in name else '온라인상품'
            rate=official_rates(state).get(category)
            if rate:return Decimal(rate)*t['quantity']
    return None


def reconcile(payload,sources,state):
    for t in payload['trades']:
        if t['status']!='CLOSED' or t['fees_usd'] is not None:continue
        legs=[actual_fee(sources,t,k) for k in ('entry','exit')]
        if None not in legs:
            fee=sum(legs)
            t.update(fees_usd=float(fee),net_usd=float(Decimal(str(t['gross_usd']))-fee),fee_status='NH_RECONCILED')
            t.pop('estimated_fees_usd',None)
        elif not t.get('estimated_fees_usd'):
            try:rate=estimate(sources,t,state)
            except Exception:rate=None
            if rate:
                t['estimated_fees_usd']=float(sum(rate if x is None else x for x in legs))
                t['fee_status']='NH_TARIFF_ESTIMATE'
    payload['performance']=performance(payload['trades'],payload['dates'])
