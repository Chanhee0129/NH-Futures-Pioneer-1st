"""Offline event replay of the live retry policy; supplied OHLCV fills are hypothetical.

Supply actual timestamped evaluate_snapshot/acquire_decision outputs, not final daily
signals backdated to 08:30. No broker import, networking, interpolation or price search.
"""
from .common import *
from .flexible import eligible_decisions,preserve_waits,entry_window


def replay(attempts,bars,asof,initial='100000',margin='25000',bar_minutes=1,
           is_session_open=session_open,next_exit=None,instrument_specs=None):
    specs=ASSETS if instrument_specs is None else instrument_specs
    exit_at=next_exit or (lambda day,asset,symbol:next_session(at(day,'08:35:00')))
    entry_dates={x['date'] for x in attempts}
    pending=sorted(attempts,key=lambda x:dt(x.get('completed_at',x['frozen_at'])))
    latest={};held={};attempted=set();waits={};ledger=[];cash=D(initial);events=[];i=0
    grouped={};conflicts=set()
    for b in bars:
        t=dt(b['start']);key=(t,b['symbol'])
        if t+timedelta(minutes=bar_minutes)>asof:continue
        if key in grouped and tuple(str(grouped[key][k]) for k in ['open','high','low','close','volume'])!=tuple(str(b[k]) for k in ['open','high','low','close','volume']):conflicts.add(key)
        grouped[key]=b
    def valid(b):
        try:
            o,h,l,c,v=[D(str(b[k])) for k in ['open','high','low','close','volume']]
            return v>0 and 0<l<=min(o,c)<=max(o,c)<=h
        except Exception:return False
    timeline=sorted({k[0] for k in grouped});last_exit=None
    for t in timeline:
        day=str(t.astimezone(KST).date())
        while i<len(pending) and dt(pending[i].get('completed_at',pending[i]['frozen_at']))<=t:
            x=dict(pending[i]);i+=1
            x['decisions']=preserve_waits(x['decisions'],waits.get(x['date'],[]))
            waits[x['date']]=x['decisions'];latest[x['date']]=x
        available={symbol:b for (stamp,symbol),b in grouped.items() if stamp==t and (stamp,symbol) not in conflicts and valid(b)}
        for asset,pos in list(held.items()):
            b=available.get(pos['contract'])
            if t<dt(pos['scheduled_exit']) or not b or not is_session_open(t):continue
            gross=D(pos['direction'])*(D(b['open'])-D(pos['entry_price']))*D(specs[asset]['multiplier'])
            exit_cost=D(specs[asset]['fee_round'])/2+D(specs[asset]['tick'])*D(specs[asset]['multiplier'])
            cash+=gross-exit_cost;pos.update(exit_time=iso(t),exit_price=b['open'],gross=str(gross),net=str(gross-2*exit_cost),status='CLOSED')
            del held[asset];last_exit=t;events.append(dict(at=iso(t),kind='EXIT',asset=asset,cash=str(cash)))
        if not entry_window(t,entry_dates) or not is_session_open(t):continue
        x=latest.get(day)
        if not x:continue
        for d in eligible_decisions(x,t,entry_dates=entry_dates):
            asset=d['asset'];key=(day,asset)
            if key in attempted or asset in held or d['action'] not in ('BUY','SELL'):continue
            if any(p['date']<day for p in held.values()):continue
            if last_exit and dt(d['signal_cutoff'])<last_exit:continue
            b=available.get(d['contract'])
            if not b:continue
            if cash-D(margin)*len(held)<D(margin):events.append(dict(at=iso(t),kind='INSUFFICIENT_MARGIN',asset=asset));continue
            cost=D(specs[asset]['fee_round'])/2+D(specs[asset]['tick'])*D(specs[asset]['multiplier'])
            cash-=cost;attempted.add(key)
            pos=dict(date=day,asset=asset,contract=d['contract'],direction=1 if d['action']=='BUY' else -1,quantity=1,
                     signal_cutoff=d['signal_cutoff'],entry_time=iso(t),entry_price=b['open'],scheduled_exit=iso(exit_at(day,asset,d['contract'])),
                     exit_time=None,exit_price=None,gross=None,net=None,status='OPEN_EXIT_UNCONFIRMED',price_basis=f'{bar_minutes}MIN_OPEN_HYPOTHETICAL_NOT_BROKER_FILL')
            held[asset]=pos;ledger.append(pos);events.append(dict(at=iso(t),kind='ENTRY',asset=asset,cash=str(cash)))
    return dict(ledger=ledger,events=events,cash=str(cash),initial=initial,margin_assumption=margin,
                final_equity=None if held else str(cash),unclosed=len(held),conflicting_bars=len(conflicts),
                note='Decision/entry-window/wait rules shared with live. OHLCV fills do not verify bid/ask depth, live margin or broker execution.')
