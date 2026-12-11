"""User-scoped read-only Team collector. No broker SDK, login or order functions."""
import argparse
from datetime import datetime
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import shutil
import time

from portfolio_sync import (closing, connect, digest, KST, local_lock, marks, merge,
                            performance, read, request, require, save, URL, validate_payload)
from operations_public import event

ROOT=Path(os.environ.get('LOCALAPPDATA',Path.home()/'.local/share'))/'SemanticAlpha'/'collector'
STATE=ROOT/'private'
APP=ROOT/'app'
DEMO='https://apidemo.futures.co.kr'
FILES=('collector.py fee_reconciliation.py portfolio_sync.py operations_public.py export_public.py history_public.py '
       'network_public.py thesis_public.py incidents_public.py validate_public.py personal_sync.py '
       'publish.py site.json incident_reports.json reviewed_notes.json').split()

def identity(source):
    binding=read(source/'private/account_binding.json')
    preflight=read(source/'runtime/nh_preflight.json')
    pin=binding['account_hash']
    require(binding.get('source_verified') is True and binding['host']==DEMO and binding['scope']=='S')
    require(bool(pin) and preflight['scope']=='S' and preflight['binding']['account_identity_verified'] is True)
    require(preflight['binding']['account_hash']==pin)
    return digest(['NH-DEMO',pin])

def install(source,private):
    # Only the Team publishing capability is copied. No NH credentials or ledger files.
    pin=identity(source)
    existing=read(STATE/'identity.json',{})
    require(not existing or existing['pin']==pin)
    config=read(private/'team_connection.json')
    require(config['server']==URL and re.fullmatch(r'sa_w_[a-f0-9]{64}',config['write_key']))
    APP.mkdir(parents=True,exist_ok=True)
    for name in FILES:
        src=Path(__file__).parent/name
        if src.resolve()!=(APP/name).resolve():shutil.copyfile(src,APP/name)
    save(STATE/'identity.json',dict(pin=pin))
    save(STATE/'team_connection.json',dict(server=URL,write_key=config['write_key']))

def register(source,freeze=None,since=None,state=STATE):
    source=source.resolve()
    require(identity(source)==read(state/'identity.json')['pin'])
    require((source/'runtime/ledger.sqlite3').is_file())
    dates=read(source/'runtime/operation_public.json',{}).get('entry_dates',[])
    start=since or (min(dates) if dates else None)
    require(start and datetime.strptime(start,'%Y-%m-%d').date().isoformat()==start)
    spec=dict(source=str(source),freeze=str((freeze or source/'frozen').resolve()),since=start)
    name=digest(os.path.normcase(str(source)))[:24]
    file=state/'sources'/(name+'.json')
    if read(file,{})!=spec:save(file,spec)
    return name

def auto_register(source):
    # Do not block an operator when the observer isn't installed or the account is unverified.
    if not (STATE/'identity.json').exists():return
    try:
        if not (STATE/'sources'/(digest(os.path.normcase(str(source.resolve())))[:24]+'.json')).exists():
            register(source)
    except Exception:
        print('Team 10 동기화 미등록 · 모의계좌 확인 및 수집 경로 점검 필요')

def owned(source):
    with closing(connect(source/'runtime/ledger.sqlite3')) as db:
        return {(str(number).strip(),json.loads(body)['contract'],json.loads(body)['date'].replace('-','')) for number,body in
                db.execute("SELECT broker_id,body FROM intents WHERE broker_id IS NOT NULL AND broker_id<>''")}

def broker_events(rows,known,since):
    """Unattributed account activity is evidence, never a strategy fill or invented round trip."""
    out=[]
    for r in rows:
        symbol=str(r.get('occurs1_sym','')).strip()
        if not re.fullmatch(r'[A-Z0-9]{1,12}[FGHJKMNQUVXZ][0-9]{2}',symbol):continue
        number=str(r.get('occurs1_ord_no','')).strip()
        day=str(r.get('occurs1_ord_dt','')).strip()
        if not number or not re.fullmatch('[0-9]{8}',day) or (number,symbol,day) in known:continue
        direction={'1':'매수','2':'매도'}.get(str(r.get('occurs1_trd_tp')))
        if not direction:continue
        for field,qty,kind,label in [('ord_rcv_tm','ord_qty','NH_UNLINKED_ORDER','주문 접수'),
                                      ('exec_tm','exec_qty','NH_UNLINKED_FILL','누적 체결')]:
            raw=str(r.get('occurs1_'+field,'')).strip()
            count=str(r.get('occurs1_'+qty,'')).strip()
            if not re.fullmatch('[0-9]{14}',raw) or not re.fullmatch('[0-9]{1,7}',count) or not int(count):continue
            try:at=datetime.strptime(raw,'%Y%m%d%H%M%S').replace(tzinfo=KST).isoformat()
            except ValueError:continue
            if at[:10]<since:continue
            msg=f'{symbol} · {direction} {int(count)}계약'
            if field=='exec_tm':
                price=str(r.get('occurs1_ord_avg_pric','')).strip()
                if re.fullmatch(r'[0-9]{1,12}(?:\.[0-9]{1,10})?',price) and Decimal(price)>0:
                    msg+=f' · 평균 {Decimal(price):f}'
            out.append(event(at,kind,'NH 전략 미귀속 · '+label,msg,symbol[:-3]))
    return out

def observed_orders(source,known,since,state):
    # Cursor points only to responses already acknowledged by the public readback.
    path=source/'private/transport_audit.sqlite3'
    cursor=state/('orders-'+digest(str(source))[:16]+'.json')
    if not path.exists():return [],None
    prev=read(cursor,{}).get('seq',0)
    found={}
    with closing(connect(path)) as db:
        end=db.execute('SELECT max(seq) FROM audit').fetchone()[0] or 0
        if prev>end:prev=0
        for raw, in db.execute("""SELECT body FROM audit WHERE seq>? AND seq<=? AND phase='READ_RESPONSE'
              AND body LIKE '%/overseas/order-history%' ORDER BY seq""",(prev,end)):
            b=json.loads(raw);r=b.get('response')
            if b.get('path')!='/trade/v1/overseas/order-history' or b.get('http_status')!=200 or not isinstance(r,dict) or r.get('errorCode'):continue
            rows=r.get('Occurs1')
            if not isinstance(rows,list) or str(r.get('nrec','')).lstrip('0')!=str(len(rows)).lstrip('0'):continue
            for e in broker_events(rows,known,since):found[digest(e)]=e
    return list(found.values()),(cursor,dict(seq=end))

def collect(state=STATE,dry=False):
    pin=read(state/'identity.json')['pin']
    cfg=read(state/'team_connection.json')
    require(cfg['server']==URL)
    status,remote=request(URL,'team')
    require(status==200)
    base=remote['payload'];x=base
    active=[];errors={};known=set();cursors=[];extra={}
    for path in sorted((state/'sources').glob('*.json')):
        try:
            spec=read(path);src=Path(spec['source'])
            require(identity(src)==pin)
            known.update(owned(src))
            active.append((path.stem,src,spec))
        except Exception as exc:errors[path.stem]=type(exc).__name__
    require(active)
    candidates=[]
    for name,src,spec in active:
        try:
            x=merge(x,src,Path(spec['freeze']),state,since=spec['since'])
            candidates.append(src)
        except Exception as exc:errors[name]=type(exc).__name__
    # Never mistake a missing/unreadable strategy's orders for manual activity.
    if not errors:
        for name,src,spec in active:
            try:
                rows,checkpoint=observed_orders(src,known,spec['since'],state)
                for e in rows:extra[digest(e)]=e
                if checkpoint:cursors.append(checkpoint)
            except Exception as exc:errors[name]=type(exc).__name__
    if errors:extra.clear();cursors.clear()
    if extra:
        import copy
        x=copy.deepcopy(x)
        extra.update({digest(e):e for e in x['events']})
        x['events']=sorted(extra.values(),key=lambda e:e['at'])
        x['dates']=sorted(set(x['dates'])|{e['date'] for e in x['events']})
        x['performance']=performance(x['trades'],x['dates'])
        if x!=base:
            x['published_at']=datetime.now(KST).isoformat(timespec='seconds')
            x['source_updated_at']=max(x['source_updated_at'],x['events'][-1]['at'])
    import copy
    from fee_reconciliation import reconcile
    x=copy.deepcopy(x)
    reconcile(x,candidates,state)
    if x!=base and x['published_at']==base['published_at']:
        x['published_at']=datetime.now(KST).isoformat(timespec='seconds')
    validate_payload(x)
    if x!=base and not dry:
        status,_=request(URL,'data','PUT',dict(payload=x,revision=remote['revision']),cfg['write_key'])
        require(status==200)
        status,remote=request(URL,'team')
        require(status==200 and remote['payload']==x)
    if not dry:
        for file,v in cursors:save(file,v)
    live=None
    if any(t['status']=='OPEN' for t in x['trades']):
        for src in candidates:
            try:
                value=marks(src,state,x)
                age=(datetime.now(KST)-datetime.fromisoformat(value['observed'])).total_seconds()
                if 0<=age<=120 and (not live or value['observed']>live['observed']):live=value
            except Exception:continue
        if not live:errors['valuation']='NoFreshReconciledAccount'
    if live and not dry and live!=remote.get('mark'):
        status,_=request(URL,'team-mark','PUT',dict(mark=live,revision=remote['revision']),cfg['write_key'])
        require(status==200)
        status,remote=request(URL,'team')
        require(status==200 and remote['mark']==live)
    return dict(ok=not errors,errors=errors,sources=len(active),changed=x!=base,revision=remote['revision'],
                observed=live and live['observed'],fills=len(x['trades']),unlinked_events=sum(e['kind'].startswith('NH_UNLINKED') for e in x['events']))

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('command',choices=['install','register','status','check','watch'])
    parser.add_argument('--source',type=Path)
    parser.add_argument('--freeze',type=Path)
    parser.add_argument('--since')
    parser.add_argument('--private',type=Path)
    args=parser.parse_args()
    if args.command=='status':
        print(read(STATE/'portfolio-health.json',{'ok':False}));return
    if args.command in ('install','register'):
        if not args.source:parser.error('--source required')
        if args.command=='install':
            if not args.private:parser.error('--private required')
            install(args.source,args.private)
        print('registered',register(args.source,args.freeze,args.since));return
    if args.command=='check':
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)
            for name in ['identity.json','team_connection.json']:shutil.copyfile(STATE/name,state/name)
            shutil.copytree(STATE/'sources',state/'sources')
            print(collect(state,dry=True))
        return
    with local_lock(STATE/'portfolio-sync.lock') as acquired:
        if not acquired:return
        while True:
            start=time.monotonic()
            try:result=collect()
            except Exception as exc:result=dict(ok=False,error=type(exc).__name__)
            save(STATE/'portfolio-health.json',dict(at=datetime.now(KST).isoformat(),**result))
            time.sleep(max(1,35-time.monotonic()+start))

if __name__=='__main__':main()
