"""Walk-forward native replay of contemporaneously archived quotes and bars.

This is executable-price simulation, never a historical fill assertion. No
minute-close is converted to a bid/ask. Fees must have an archived, earlier
verification time; estimated slippage remains the original one tick per fill.
"""
from collections import Counter
from dataclasses import replace
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path

from .market import SOURCE,session_date
from .qualification import qualify
from .strategy_execution import exit_reason
from opportunity.engine import OpportunityEngine
from opportunity.models import PairSnapshot
from week03.archive.src.common import digest,stamp


def run(records,config,now):
    engine=OpportunityEngine(config);active=None;episodes=[];observations=[];gates=Counter();sessions=set()
    previous=None;verified_costs=True;verified_fx=True;previous_bar=None;last_quote=None;historical_pit=True;clock_verified=True
    for record in records:
        raw={k:v for k,v in record.items() if k in ('observed_at','data_kind','source','naver','index')}
        row=PairSnapshot.from_dict(raw);at=row.observed_at
        if at>now or previous and at<previous:raise ValueError('REPLAY_FUTURE_OR_OUT_OF_ORDER')
        if row.source!=SOURCE or row.data_kind!='live_market':raise ValueError('RECORDED_LIVE_PROVENANCE_REQUIRED')
        if row.stock.bar_end!=row.index.bar_end:raise ValueError('REPLAY_ALIGNMENT')
        if at<row.stock.bar_end+timedelta(seconds=2):raise ValueError('REPLAY_INCOMPLETE_BAR')
        provenance=record.get('market_provenance',{})
        try:
            if not provenance.get('clock_evidence_hash'):raise ValueError()
            for leg in (row.stock,row.index):
                meta=provenance['bars'][leg.symbol]
                if (not meta['completed'] or stamp(meta['bar_end'])!=leg.bar_end or
                    not leg.bar_end<=stamp(meta['first_seen_at'])<=stamp(meta['received_at'])<=at):
                    raise ValueError()
        except (KeyError,ValueError,TypeError):historical_pit=False;clock_verified=False
        day=session_date(at);sessions.add(day.isoformat())
        try:
            fx=record['account_fx'];value=float(fx['usdkrw']);fx_time=stamp(fx['verified_at'])
            if (fx.get('source')!='NH_DEMO_ACCOUNT_REFERENCE_FX' or not 100<value<10000 or
                not 0<=(at-fx_time).total_seconds()<=86400 or session_date(fx_time)!=day):raise ValueError()
            # Historical sizing must use the then-known FX conversion, never the
            # latest discovery's exchange rate applied backwards to old signals.
            engine.config=replace(config,max_gross_notional=100000000/value)
        except (KeyError,ValueError,TypeError):verified_fx=False
        if session_date(row.stock.bar_end-timedelta(seconds=1))!=day:raise ValueError('REPLAY_SESSION_MISMATCH')
        gap=(previous_bar is not None and row.stock.bar_end!=previous_bar and (row.stock.bar_end-previous_bar).total_seconds()!=60)
        quote_gap=previous is not None and (at-previous).total_seconds()>config.max_quote_age_seconds
        if (gap or quote_gap) and active:
            active.update(outcome='CENSORED_GAP',net_usd=None,executable=False);episodes.append(active);active=None
            engine.set_position_active(False,at)
        quality=OpportunityEngine(config)._quote_problem(row,at)
        if quality:
            gates[quality]+=1
            if active:
                active.update(outcome='CENSORED_QUOTE',net_usd=None,executable=False);episodes.append(active);active=None
                engine.set_position_active(False,at)
            previous=at;previous_bar=row.stock.bar_end;continue
        cost=record.get('cost_metadata',{})
        try:
            if (cost.get('source')!='https://www.futures.co.kr/content/Getcontent.do?content=3000167' or
                not 0<=(at-stamp(cost['verified_at'])).total_seconds()<=120 or
                [cost['fees'][i.symbol] for i in (config.stock,config.index)]!=[config.stock.fee_per_contract,config.index.fee_per_contract]):
                raise ValueError()
        except (KeyError,ValueError,TypeError):verified_costs=False
        if active:
            if any((q.bid_qty if l['side']=='BUY' else q.ask_qty)<l['quantity']
                   for l,q in zip(active['candidate']['legs'],(row.stock,row.index))):
                active.update(outcome='CENSORED_LIQUIDITY',net_usd=None,executable=False)
                episodes.append(active);active=None;engine.set_position_active(False,at)
        if active:
            reason=exit_reason(active['candidate'],row,config,stamp(active['entry_time']),at)
            if reason:
                c=active['candidate'];cash=0;fees=0
                for l,q,i in zip(c['legs'],(row.stock,row.index),(config.stock,config.index)):
                    price=(q.bid-config.slippage_ticks*i.tick_at(q.bid)) if l['side']=='BUY' else (q.ask+config.slippage_ticks*i.tick_at(q.ask))
                    cash+=(1 if l['side']=='BUY' else -1)*l['quantity']*i.multiplier*price
                    fees+=l['quantity']*i.fee_at(q.ask)
                active.update(outcome={'spread_target':'TARGET','spread_stop':'STOP','max_holding_time':'TIME','session_flatten':'SESSION'}[reason],
                    exit_time=at.isoformat(),hold_seconds=(at-stamp(active['entry_time'])).total_seconds(),
                    net_usd=cash-active['entry_cash']-fees-active['entry_fees'] if verified_costs else None,
                    executable=verified_costs)
                episodes.append(active);active=None;engine.set_position_active(False,at)
        if engine.history and row.stock.bar_end==engine.history[-1].stock.bar_end:result=engine.refresh_quotes(row)
        else:result=engine.update(row)
        gates[result['reason']]+=1
        if 'metrics' in result:
            observations.append({'at':at.isoformat(),'bar_end':row.stock.bar_end.isoformat(),'signal_z':result['metrics']['z_score'],
                'beta':result['metrics']['beta'],'baseline':result['metrics']['baseline']})
            if stamp(result['metrics']['baseline']['last_bar_end'])>=row.stock.bar_end:raise ValueError('REPLAY_LOOKAHEAD')
        if result['status']=='candidate' and active is None:
            c=result['candidate'];cash=fees=0
            for l,q,i in zip(c['legs'],(row.stock,row.index),(config.stock,config.index)):
                price=(q.ask+config.slippage_ticks*i.tick_at(q.ask)) if l['side']=='BUY' else (q.bid-config.slippage_ticks*i.tick_at(q.bid))
                cash+=(1 if l['side']=='BUY' else -1)*l['quantity']*i.multiplier*price
                fees+=l['quantity']*i.fee_at(q.ask)
            active={'candidate':c,'candidate_id':c['candidate_id'],'entry_time':at.isoformat(),'entry_cash':cash,
                    'entry_fees':fees,'executable':verified_costs,'net_usd':None}
            engine.set_position_active(True,at)
        previous=at;previous_bar=row.stock.bar_end;last_quote=at
    if active:
        active.update(outcome='CENSORED_END',net_usd=None,executable=False);episodes.append(active)
    quality={'historical_first_availability_verified':historical_pit,'historical_bid_ask_available':True,
             'historical_costs_verified':verified_costs,'historical_fx_verified':verified_fx,
             'slippage':'configured assumption, not measured fill'}
    qualification=qualify(episodes,len(observations),sessions,quality)
    report={'schema_version':1,'pair':[config.stock.symbol,config.index.symbol],
        'created_at':now.isoformat(),'config_hash':digest(config.to_dict()),
        'data_cutoff':last_quote.isoformat() if last_quote else now.isoformat(),
        'clock_semantics_verified':clock_verified,'mode':'ARCHIVED_LIVE_QUOTE_REPLAY_NO_ORDERS',
        'dataset_hash':digest(records),'oos_bars':len(observations),'exchange_sessions':len(sessions),
        'episodes':episodes,'observations':observations,'quality':quality,'qualification':qualification,
        'gate_counts':dict(gates),'nh_orders':0}
    report['report_hash']=digest(report);return report


if __name__=='__main__':
    import argparse
    from .qualification import config_for
    p=argparse.ArgumentParser();p.add_argument('--observations',nargs='+',required=True)
    p.add_argument('--discovery',required=True);p.add_argument('--out',required=True);a=p.parse_args()
    discovery=json.loads(Path(a.discovery).read_text());cfg=config_for(discovery,{'M2K':2,'MYM':2})
    records=[json.loads(line) for path in a.observations for line in Path(path).read_text(encoding='utf-8').splitlines()]
    report=run(records,cfg,datetime.now(timezone.utc));Path(a.out).write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k not in ('observations','episodes')},indent=2))
