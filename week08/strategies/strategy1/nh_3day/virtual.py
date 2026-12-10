"""Two paper ledgers. This module accepts data; no order client exists here."""
from .common import *

def choose_bar(bars,symbol,target,asof):
    session=(target.astimezone(CT)+timedelta(hours=7)).date()
    valid=[]
    for b in bars:
        t=dt(b['start']);end=t+timedelta(minutes=5)
        if b['symbol']!=symbol or t<target or end>asof or not session_open(t):continue
        if (t.astimezone(CT)+timedelta(hours=7)).date()!=session:continue
        o,h,l,c,v=[D(str(b[k])) for k in ['open','high','low','close','volume']]
        if v>0 and 0<l<=min(o,c)<=max(o,c)<=h:valid.append(b)
    return min(valid,key=lambda b:dt(b['start'])) if valid else None

def evaluate(signals,bars,asof):
    result=[];held={}
    for day in sorted(signals):
        for d in signals[day]['decisions']:
            key=(d['strategy'],d['asset']);base=dict(date=day,asset=d['asset'],contract=d['contract'],strategy=d['strategy'],action=d['action'],ledger='THEORY_PRODUCT' if d['strategy']=='per_product' else 'VIRTUAL_GLOBAL',
                 quantity=0 if d['action']=='WAIT' else 1,entry_time=None,exit_time=None,entry_price=None,exit_price=None,gross=None,commission=None,slippage=None,net=None)
            if d['action']=='WAIT':result.append(dict(base,status='WAIT',gross='0',commission='0',slippage='0',net='0'));continue
            if d['action'] not in ('BUY','SELL'):result.append(dict(base,status='UNDETERMINED',reason=d['reason']));continue
            target=at(day,'08:35:00')
            if not session_open(target):result.append(dict(base,status='CLOSED_NO_CARRY'));continue
            entry=choose_bar(bars,d['contract'],target,asof)
            if not entry:result.append(dict(base,status='ENTRY_PRICE_UNCONFIRMED'));continue
            et=dt(entry['start'])
            if key in held and (held[key] is None or held[key]>et):result.append(dict(base,status='PRIOR_POSITION_NOT_CLOSED'));continue
            xt=next_session(et);exit=choose_bar(bars,d['contract'],xt,asof)
            base.update(entry_time=entry['start'],entry_price=entry['open'],entry_delay_minutes=str(D(str((et-target).total_seconds()))/60),scheduled_exit=iso(xt),price_basis='COMPLETED_5MIN_OPEN_THEORETICAL_NOT_EXECUTION',quantity=1)
            held[key]=dt(exit['start']) if exit else None
            if not exit:result.append(dict(base,status='OPEN_EXIT_UNCONFIRMED'));continue
            base.update(exit_time=exit['start'],exit_price=exit['open'],exit_delay_minutes=str(D(str((dt(exit['start'])-xt).total_seconds()))/60))
            result.append(dict(base,status='CLOSED',**theoretical_pnl(d['asset'],1 if d['action']=='BUY' else -1,entry['open'],exit['open'])))
    return result

def existing_bars():
    import pandas as pd
    p=REPLAY/'private/replay_min5.parquet';data=pd.read_parquet(p);out=[]
    for x in data[data.valid].to_dict('records'):
        out.append({k:str(x[k]) for k in ['symbol','start','open','high','low','close','volume']})
    for p in (PRIVATE/'bars').glob('*.json'):
        d=read(p);symbol=d['symbol'];received=dt(d['received_at'])
        for b in d['response'].get('Occurs1',[]):
            s=str(b.get('occurs1_ref_dt',''))+str(b.get('occurs1_exch_tm','')).zfill(6)
            try:t=datetime.strptime(s,'%Y%m%d%H%M%S').replace(tzinfo=KST)
            except ValueError:continue
            if t+timedelta(minutes=5)>received:continue
            out.append(dict(symbol=symbol,start=iso(t),**{k:str(b['occurs1_'+k+'_pric']) for k in ['open','high','low','close']},volume=str(b['occurs1_cum_trd_qty'])))
    # Reject inconsistent duplicate bars instead of arbitrarily picking a source.
    merged={};bad=set()
    for b in out:
        k=(b['symbol'],dt(b['start']));norm=tuple(D(b[x]) for x in ['open','high','low','close','volume'])
        if k in merged and tuple(D(merged[k][x]) for x in ['open','high','low','close','volume'])!=norm:bad.add(k)
        merged[k]=b
    return [b for k,b in merged.items() if k not in bad]

def export():
    live={p.stem:read(p) for p in (RUN/'signals').glob('*.json')}
    bars=existing_bars();data=evaluate(live,bars,now());write(RUN/'virtual_ledgers.json',data);csvout(RUN/'virtual_ledgers.csv',data)
    history={p.stem:read(p) for p in (OUT/'replay').glob('*.json')};historical=evaluate(history,bars,now());write(OUT/'HISTORICAL_THEORY_LEDGERS.json',historical);csvout(OUT/'HISTORICAL_THEORY_LEDGERS.csv',historical)
    return data

def acquire(broker,day):
    # Read-only transport injected by worker. Never contains a send reference.
    symbols=set()
    for p in (RUN/'signals').glob('*.json'):
        if p.stem<=day:symbols.update(d['contract'] for d in read(p)['decisions'])
    if day in ENTRY_DATES or not symbols:symbols.update(contract(a,day) for a in ASSETS)
    # In particular, on Dec10 fetch held MESZ26, not only newly rolled MESH27.
    for symbol in sorted(symbols):
        key='999999999999999999999999999999';seen=set()
        for page in range(4):
            body=dict(exch_cd='FCME',sym=symbol,inq_strt_dt=day.replace('-',''),inq_ed_dt=day.replace('-',''),strt_tm='000000',ed_tm='235959',req_qty='9999',dcnt='5',cidx_yn='0',nxt_key=key)
            response=broker.read('chart-minute',body)
            write(PRIVATE/'bars'/f'{day}_{symbol}_{page:02}.json',dict(symbol=symbol,received_at=iso(),request=body,response=response))
            key=response.get('nxt_key','')
            if not key or set(key)=={'9'}:break
            if key in seen or not response.get('Occurs1'):raise RuntimeError('CHART_PAGINATION_INCOMPLETE')
            seen.add(key)
        else:raise RuntimeError('CHART_PAGE_LIMIT_INCOMPLETE')
    return export()

if __name__=='__main__':print('virtual_rows',len(export()))
