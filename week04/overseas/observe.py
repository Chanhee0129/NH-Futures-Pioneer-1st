"""Read-only natural-candidate observation using the unchanged OpportunityEngine.

An API smoke exposure beta is NOT an intraday strategy qualification. This
observer has no order port, and does not call Claude while qualification or
required event coverage is incomplete. It records every blocking gate.
"""
import argparse
from collections import Counter
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import time

from week03.archive.src.data.nh_stream import bar_start,OHLC
from week03.archive.src.common import digest,stamp
from week03.archive.src.execution.nh_demo import number,quantity
from .api import ReadClient
from .catalog import chart
from .market import KST,SOURCE,seed,session_date
from .demo_risk import book
from opportunity.models import Instrument,EngineConfig,MarketLeg,PairSnapshot
from opportunity.engine import OpportunityEngine


def calibrated_bars(body,c,received,evidence):
    check=dict(evidence);sha=check.pop('evidence_hash',None)
    if digest(check)!=sha or evidence.get('status')!='OBSERVED_START_KST':raise ValueError('CLOCK_UNVERIFIED')
    if not 0<=(received-stamp(evidence['verified_at'])).total_seconds()<=86400:raise ValueError('CLOCK_PIT_OR_STALE')
    if evidence.get('instruments',{}).get(c['comd'],{}).get('nh_symbol')!=c['code']:raise ValueError('CLOCK_WRONG_INSTRUMENT')
    if body.get('sym') not in ('',c['code']) or body.get('exch_cd')!=c['ExchName']:raise ValueError('CHART_IDENTITY')
    if quantity(body['nrec'])!=len(body['Occurs1']):raise ValueError('CHART_INCOMPLETE')
    today=session_date(received);out={}
    for raw in body['Occurs1']:
        start=bar_start(raw);end=start+timedelta(minutes=1)
        if end+timedelta(seconds=2)>received:continue
        try:day=session_date(start)
        except ValueError:continue
        if day!=today:continue
        if raw['occurs1_glb_biz_dt']!=day.strftime('%Y%m%d'):raise ValueError('CHART_SESSION_DATE')
        vals={k:number(raw[v]) for k,v in OHLC.items()}
        if (any(v<=0 or v%number(c['tick']) for v in vals.values()) or
                vals['low']>min(vals['open'],vals['close']) or vals['high']<max(vals['open'],vals['close'])):
            raise ValueError('CHART_OHLC')
        if end in out:raise ValueError('DUPLICATE_BAR')
        volume=quantity(raw['occurs1_cum_trd_qty'])
        if volume:out[end]=MarketLeg(c['code'],end,float(vals['close']),volume)
    return out


def run(discovery_path,roots,clock_path,destination,duration):
    if not 10<=duration<=600:raise ValueError('DURATION_10_TO_600')
    destination=Path(destination);destination.mkdir(parents=True,exist_ok=False)
    metadata=json.loads((Path(discovery_path)/'discovery.json').read_text())
    evidence=json.loads(Path(clock_path).read_text())
    contracts={r:metadata['contracts'][r]['master'] for r in roots}
    if len(contracts)!=2:raise ValueError('TWO_DISTINCT_ROOTS_REQUIRED')
    client=ReadClient();client.connect()
    if not client.authentication.get('demo_scope_confirmed'):raise ValueError('DEMO_SCOPE')
    dep=client.read('deposit',{'cur_cd':'USD','cvs_div':'1'})
    day=session_date(client.clock())
    if dep['biz_dt']!=day.strftime('%Y%m%d') or dep['cur_cd']!='USD':raise ValueError('FX_SESSION')
    fx=float(number(dep['ref_exrt']));fx_at=client.clock()
    instruments=[]
    for r in roots:
        c=contracts[r];exp=metadata['contracts'][r]['expiry'][0]['occurs1_exp_dt']
        expiry=datetime.strptime(exp,'%Y%m%d').date().isoformat()
        instruments.append(Instrument(symbol=c['code'],name=c['enam'],multiplier=c['multiplier'],tick_size=c['tick'],
            fee_per_contract=2,fee_source='NH_public_E-micro_tariff; aggregate smoke fee reconciled',max_contracts=30,
            contract_month=expiry[:7],expiry_date=expiry))
    cfg=EngineConfig(naver=instruments[0],index=instruments[1],max_gross_notional=100_000_000/fx,
        entry_start='08:15',entry_cutoff='22:50',flatten_time='23:20',max_holding_seconds=1800)
    engine=OpportunityEngine(cfg);counts=Counter();zs=[];candidates=set();expired=set();seen={r:{} for r in roots}
    finish=time.monotonic()+duration
    with (destination/'events.jsonl').open('x',encoding='utf-8') as out:
        def emit(event):out.write(json.dumps(event,default=str)+'\n');out.flush()
        while time.monotonic()<finish:
            now=client.clock()
            event=engine.advance_time(now) if engine.history else None
            if event:
                emit(event)
                if event.get('reason')=='candidate_expired':expired.add(event.get('candidate_id'))
            try:
                if session_date(now)!=day:raise ValueError('SESSION_CHANGED')
                if (now-fx_at).total_seconds()>60:
                    live=client.read('deposit',{'cur_cd':'USD','cvs_div':'1'})
                    if live['biz_dt']!=day.strftime('%Y%m%d') or float(number(live['ref_exrt']))!=fx:
                        raise ValueError('FX_CHANGED_RECONFIGURE_REQUIRED')
                    fx_at=client.clock()
                bars={};books={}
                for r,c in contracts.items():
                    raw=chart(client,c,day-timedelta(days=1),day)
                    bars[r]=calibrated_bars(raw,c,client.last_received,evidence)
                    for at,leg in bars[r].items():
                        sig=(leg.close,leg.volume)
                        if at in seen[r] and seen[r][at]!=sig:raise ValueError('CLOSED_BAR_REVISION')
                        seen[r][at]=sig
                    raw=client.read('bid-price',{'exch_cd':c['ExchName'],'sym':c['code']})
                    b=book(raw,c,client.last_received)
                    books[r]={'bid':float(b['bid']),'ask':float(b['ask']),'bid_qty':b['bid_qty'],
                              'ask_qty':b['ask_qty'],'quote_time':b['at']}
                now=client.clock();times=sorted(bars[roots[0]].keys()&bars[roots[1]].keys())
                if len(times)<62:raise ValueError('MINUTE_DATA_INSUFFICIENT')
                rows=[PairSnapshot(now,'recorded_market',SOURCE,*(bars[r][at] for r in roots)) for at in times]
                if not engine.history:emit(seed(engine,rows[:-1],now,day.isoformat()))
                legs=[MarketLeg(bars[r][times[-1]].symbol,times[-1],bars[r][times[-1]].close,
                      bars[r][times[-1]].volume,**books[r]) for r in roots]
                row=PairSnapshot(now,'live_market',SOURCE,*legs)
                if (row.stock.bar_end-engine.history[-1].stock.bar_end).total_seconds()>60:raise ValueError('MINUTE_GAP')
                result=engine.refresh_quotes(row) if row.stock.bar_end==engine.history[-1].stock.bar_end else engine.update(row)
                emit(result);counts[result['reason']]+=1
                if 'metrics' in result:zs.append(result['metrics']['z_score'])
                if result['status']=='candidate':
                    candidate=result['candidate'];candidates.add(candidate['candidate_id'])
                    emit({'candidate_id':candidate['candidate_id'],'execution_allowed':False,
                          'blocked_reasons':['INTRADAY_OOS_NOT_VERIFIED','EVENT_POLICY_INCOMPLETE'],
                          'llm_calls':0,'nh_orders':0})
            except ValueError as exc:
                counts[str(exc)]+=1;emit({'blocked_reason':str(exc),'at':client.clock().isoformat()})
                if str(exc) in ('CLOCK_UNVERIFIED','CLOCK_PIT_OR_STALE','CLOSED_BAR_REVISION','MINUTE_GAP'):break
            time.sleep(2)
    result={'pair':roots,'run_id':destination.name,'mode':'READ_ONLY_OBSERVER','execution_allowed':False,
        'beta_intraday':engine.model['beta'] if engine.model else None,
        'r_squared_intraday':engine.model['r_squared'] if engine.model else None,
        'z_first':zs[0] if zs else None,'z_last':zs[-1] if zs else None,
        'z_min':min(zs) if zs else None,'z_max':max(zs) if zs else None,
        'entry_band_observations':sum(2<=abs(z)<3.5 for z in zs),'natural_candidates':len(candidates),
        'candidate_ids':sorted(candidates),'expired_candidates_observed':len(expired),'gates':dict(counts),
        'strategy_status':'DATA_INSUFFICIENT','event_coverage':'INCOMPLETE','llm_calls':0,'nh_orders':0}
    (destination/'summary.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result,indent=2));return result


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--discovery',required=True);p.add_argument('--pair',required=True)
    p.add_argument('--bar-clock',required=True);p.add_argument('--out',required=True);p.add_argument('--duration',type=int,default=180)
    a=p.parse_args();run(a.discovery,a.pair.split('/'),a.bar_clock,a.out,a.duration)
