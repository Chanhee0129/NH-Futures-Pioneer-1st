"""Minute retry coordinator. One owner lock is held by service.loop."""
from .common import *
from .flexible import acquire_decision,preserve_waits,preserve_initial_valid,eligible_decisions,data_window,entry_window,settings


def tick(store,broker,engine,capture):
    t=now();day=str(t.astimezone(KST).date())
    if not data_window(t):return
    original=read(RUN/'signals'/f'{day}.json')
    prior=read(RUN/'latest_signals'/f'{day}.json') or original
    if prior:
        for d in prior['decisions']:
            d.setdefault('signal_cutoff',prior['cutoff'])
            d.setdefault('initial_frozen',dt(prior['cutoff'])==at(day))
    intents=store.intents()
    done={i['asset'] for i in intents if i['date']==day and i['kind']=='ENTRY' and i['state'] not in ('NOT_SENT','REJECTED','CANCELLED')}
    if prior:done.update(d['asset'] for d in prior['decisions'] if d['strategy']=='per_product' and d['action'] in ('WAIT','INACTIVE'))
    if done>=set(ASSETS):return
    ready=bool(prior and all(d['action']!='UNDETERMINED' for d in prior['decisions'] if d['strategy']=='per_product'))
    exit_barrier=store.get('entry-after-any-exit')
    post_exit_today=bool(exit_barrier and dt(exit_barrier['at']).astimezone(KST).date()==t.astimezone(KST).date())
    # Following an early exit, refresh up to entry time without reusing pre-exit data.
    if ready and t<at(day,'08:35:00') and not post_exit_today:return
    last=store.get('flexible-last-start:'+day)
    if last and (t-dt(last['at'])).total_seconds()<settings()['retry_seconds']:return
    # Claim durable wall-clock minute before acquiring, preventing duplicate retries.
    slot=int(t.timestamp())//settings()['retry_seconds']
    if not store.claim('flexible-attempt:'+day+':'+str(slot),dict(at=iso(t))):return
    store.set('flexible-last-start:'+day,dict(at=iso(t)))
    store.event('DECISION_RETRY_STARTED',date=day,cutoff=iso(t),status='COLLECTING_POINT_IN_TIME')
    try:
        cutoff=at(day) if original is None and t<at(day)+timedelta(minutes=1) else t
        initial_ready=ready and all(d.get('initial_frozen') for d in prior['decisions'] if d['strategy']=='per_product' and d['action'] in ('BUY','SELL'))
        barrier=any(store.get('entry-after-exit:'+a) for a in ASSETS)
        if initial_ready and t<at(day,'08:36:00') and not barrier:
            x=prior
        else:
            x=acquire_decision(day,cutoff)
            if prior:
                x['decisions']=preserve_waits(x['decisions'],prior['decisions'])
                if not barrier:x['decisions']=preserve_initial_valid(x['decisions'],prior['decisions'],t)
        x['decision_hash']=digest(x['decisions'])
        stamp=t.astimezone(KST).strftime('%H%M%S_%f')
        write(RUN/'signal_attempts'/day/(stamp+'.json'),x)
        write(RUN/'latest_signals'/f'{day}.json',x)
        if original is None:
            write(RUN/'signals'/f'{day}.json',x)
            from .service import child
            for asset in ASSETS:child('nh_3day.reviewer',day,asset)
        for d in x['decisions']:
            if d['strategy']=='per_product':store.event('DECISION_RETRY_RESULT',date=day,asset=d['asset'],status=d['action'],reason=d['reason'],cutoff=x['cutoff'],price_scenario_count=len(d.get('price_scenarios',[])),wait_preserved=d.get('wait_preserved',False))
        for r in x.get('conflict_resolution',[]):
            store.event('PRICE_CONFLICT_CHECK',date=day,ticker=r['ticker'],status=r['status'],reason=r['resolution'],possible_prices=r['possible_prices'],confirmed_price=r['price'])
        capture('decision_retry',day)
        if not broker or not engine:return
        had_positions=bool(store.positions())
        engine.exit_owned()
        # Any exit completed after this decision requires a fresh decision in the next minute.
        if had_positions and not store.positions():
            store.event('ENTRY_REVALIDATION_REQUIRED',date=day,reason='EXIT_COMPLETED_AFTER_SIGNAL');return
        ds=eligible_decisions(x,now(),settings()['max_signal_age_seconds'])
        ds=[d for d in ds if d['asset'] not in done]
        if ds:engine.execute_entries(ds,read(RUN/'nh_preflight.json',{}))
        elif entry_window(now()):store.event('ENTRY_BLOCKED',date=day,reason='LATEST_SIGNAL_NOT_READY_OR_STALE')
    except Exception as e:
        store.event('DECISION_RETRY_FAILED',date=day,reason=str(e) if re.fullmatch(r'[A-Z0-9_:.-]+',str(e)) else type(e).__name__,status='UNDETERMINED_RETRY_NEXT_MINUTE')
        capture('decision_retry_failed',day)
