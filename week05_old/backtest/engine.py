"""Event-grouped simulation; signal close never fills at that close."""
from dataclasses import asdict
from datetime import timedelta
import math
import random
import statistics
from week05_old.models import KST, instant
from week05_old.features import reaction
from week05_old.strategies import candidates, Parameters
from week05_old.data.quality import window


def simulate(candidate,bars,instrument,cost,*,quote=None):
    eligible=sorted((b for b in bars if b.symbol==instrument.symbol and b.start>candidate.signal_time),key=lambda b:b.start)
    if not eligible:
        raise ValueError('NO_NEXT_EXECUTABLE_BAR')
    first=eligible[0]
    if first.start-candidate.signal_time>timedelta(minutes=2):
        raise ValueError('ENTRY_DATA_GAP')
    if quote is not None and (quote.symbol!=instrument.symbol or not quote.valid(first.start)):
        raise ValueError('INVALID_ENTRY_QUOTE')
    sign=1 if candidate.side=='LONG' else -1
    entry=cost.fill(first.open,candidate.side,instrument,quote)
    stop=entry-sign*candidate.stop_ticks*instrument.tick
    take=entry+sign*candidate.target_ticks*instrument.tick
    deadline=first.start+timedelta(minutes=candidate.holding_minutes)
    session_end=first.start.astimezone(KST).replace(hour=17,minute=55,second=0,microsecond=0)
    deadline=min(deadline,session_end)
    if deadline<=first.start:
        raise ValueError('SESSION_ENDED')
    rows=window(bars,instrument.symbol,first.start,deadline,max(b.available_at for b in eligible))
    mae=mfe=0.0; raw_exit=None; reason='MAX_HOLD'; exit_time=deadline
    # Excursions in the exit bar are unknowable in OHLC, so excluded from MAE/MFE.
    for bar in rows:
        stop_hit=bar.low<=stop if sign>0 else bar.high>=stop
        take_hit=bar.high>=take if sign>0 else bar.low<=take
        if stop_hit:
            raw_exit=min(stop,bar.open) if sign>0 else max(stop,bar.open)
            reason='STOP_FIRST_AMBIGUOUS' if take_hit else 'STOP'
            exit_time=bar.end; break
        if take_hit:
            raw_exit=take; reason='TARGET'; exit_time=bar.end; break
        unfavorable=(bar.low-entry)*sign if sign>0 else (bar.high-entry)*sign
        favorable=(bar.high-entry)*sign if sign>0 else (bar.low-entry)*sign
        mae=min(mae,unfavorable*instrument.multiplier); mfe=max(mfe,favorable*instrument.multiplier)
        broken=candidate.strategy=='continuation' and sign*(bar.close-candidate.structure_price)<=0
        if broken:
            # Structural close is known only after this bar; exit at a later bar open.
            next_rows=[b for b in eligible if b.start>bar.end and b.start<=deadline]
            if not next_rows:
                raise ValueError('STRUCTURE_EXIT_DATA_GAP')
            raw_exit=next_rows[0].open; exit_time=next_rows[0].start; reason='STRUCTURE_BREAK'; break
    if raw_exit is None:
        ending=[b for b in eligible if b.start==deadline]
        if not ending:
            raise ValueError('TIME_EXIT_DATA_GAP')
        raw_exit=ending[0].open
    exit_price=cost.fill(raw_exit,'SHORT' if sign>0 else 'LONG',instrument)
    fill_pnl=sign*(exit_price-entry)*instrument.multiplier
    mae=min(mae,fill_pnl);mfe=max(mfe,fill_pnl)
    # Gross is benchmark-open/raw-exit P&L; spread/slippage live only in fill prices.
    gross=sign*(raw_exit-first.open)*instrument.multiplier
    return {'strategy':candidate.strategy,'side':candidate.side,'signal_time':candidate.signal_time.isoformat(),
            'entry_time':first.start.isoformat(),'exit_time':exit_time.isoformat(),'entry_price':entry,'exit_price':exit_price,
            'gross_usd':gross,'net_usd':fill_pnl-2*cost.commission_per_side,'commission_usd':2*cost.commission_per_side,
            'spread_slippage_usd':gross-fill_pnl,'entry_deviation':entry-first.open,'exit_reason':reason,
            'mae_usd':mae,'mfe_usd':mfe,'excursion_scope':'completed_pre_exit_bars_plus_exit_fill; intrabar_extreme_unknown',
            'holding_minutes':(exit_time-first.start).total_seconds()/60,'fill_kind':'SIMULATED_NEXT_OPEN',
            'real_fill_rate':None}


def replay(events,bars,instrument,cost,params=Parameters(),baseline='B2',edge=None,research=False):
    if baseline not in ('B0','B1','B2'):
        raise ValueError('B3_REQUIRES_TIMESTAMPED_VALIDATED_MODEL_DECISIONS')
    trades=[]; excluded=[]; signal_count=0; accepted=[]; seen=set()
    for event in sorted(events,key=lambda e:e.event_time):
        if event.group in seen:
            continue
        seen.add(event.group)
        if baseline=='B0':
            accepted.append(event.group); continue
        try:
            # All features/outcomes required by the research horizon must be present.
            window(bars,instrument.symbol,event.event_time-timedelta(minutes=30),event.event_time+timedelta(minutes=65),
                   max((b.available_at for b in bars),default=event.event_time))
            for minute in range(3,31):
                decision=event.event_time+timedelta(minutes=minute,milliseconds=1)
                if decision.astimezone(KST).time().replace(tzinfo=None)>=__import__('datetime').time(17,30):
                    break
                f=reaction(bars,event,instrument.symbol,decision)
                cs,_=candidates(f,event,instrument,params,baseline)
                if not cs: continue
                signal_count+=1; c=cs[0]
                if not research and (edge is None or not edge.permits(c,cost.round_trip(instrument),1,decision)):
                    break
                trade=simulate(c,bars,instrument,cost)
                trade.update(event_id=event.event_id,event_group=event.group,event_type=event.kind)
                trades.append(trade); break
            accepted.append(event.group)
        except ValueError as exc:
            excluded.append({'event_id':event.event_id,'reason':str(exc)})
    return {'mode':'RESEARCH_UNVALIDATED' if research else 'VALIDATED_POLICY_REPLAY','baseline':baseline,
            'eligible_groups':accepted,'excluded':excluded,'signal_count':signal_count,'trades':trades,
            'metrics':metrics(trades,accepted,signal_count)}


def metrics(trades,groups,signals=0):
    net=[t['net_usd'] for t in trades]; equity=peak=drawdown=0.0
    for pnl in net:
        equity+=pnl; peak=max(peak,equity); drawdown=max(drawdown,peak-equity)
    wins=sum(v for v in net if v>0); losses=-sum(v for v in net if v<0)
    by_event={g:sum(t['net_usd'] for t in trades if t['event_group']==g) for g in groups}
    def grouped(key):
        return {v:sum(t['net_usd'] for t in trades if str(t[key])==v) for v in sorted({str(t[key]) for t in trades})}
    return {'independent_events':len(set(groups)),'signals':signals,'trades':len(trades),
            'no_trade_events':len(set(groups)-{t['event_group'] for t in trades}),
            'gross_usd':sum(t['gross_usd'] for t in trades),'net_usd':sum(net),
            'mean_usd':statistics.mean(net) if net else None,'median_usd':statistics.median(net) if net else None,
            'win_rate':sum(v>0 for v in net)/len(net) if net else None,'profit_factor':wins/losses if losses else None,
            'mdd_usd':drawdown,'commission_usd':sum(t['commission_usd'] for t in trades),
            'spread_slippage_usd':sum(t['spread_slippage_usd'] for t in trades),
            'event_pnl':by_event,'by_type':grouped('event_type'),'by_holding_minutes':grouped('holding_minutes'),
            'by_kst_entry_hour':{h:sum(t['net_usd'] for t in trades if instant(t['entry_time']).astimezone(KST).strftime('%H')==h)
                                 for h in sorted({instant(t['entry_time']).astimezone(KST).strftime('%H') for t in trades})},
            'event_bootstrap_mean_95ci':bootstrap(list(by_event.values())),'real_fill_rate':None}


def bootstrap(values,draws=2000,seed=51):
    if len(values)<2:return None
    rng=random.Random(seed)
    means=sorted(statistics.mean(rng.choices(values,k=len(values))) for _ in range(draws))
    return [means[int(draws*.025)],means[int(draws*.975)]]
