"""Observed NH timestamp semantics, CME sessions and strict two-leg alignment.

The REST field name exch_tm alone is NOT a timezone declaration. Calibration
requires mutable current bars, stable closes, and FA's explicit Korean date/time
cross-checked with its Chicago wall time. Delayed/no-trade labels are distinct
from clock errors. No clock tolerance, quote TTL or candidate TTL is enlarged.
"""
from collections import defaultdict, Counter
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path

from week03.archive.src.common import digest, stamp
from week03.archive.src.data.nh_stream import OHLC, signature
from week03.archive.src.execution.nh_demo import number, quantity
from .market import KST, CT, SOURCE, session_date
from opportunity.models import MarketLeg, PairSnapshot


def raw_start(raw):
    # Used only to test the KST hypothesis, or after verify_clock has approved it.
    value=datetime.strptime(raw['occurs1_ref_dt']+raw['occurs1_exch_tm'],'%Y%m%d%H%M%S').replace(tzinfo=KST)
    if value.second: raise ValueError('BAR_BOUNDARY')
    return value


def fa_time(raw):
    at=datetime.strptime(raw['ko_trd_dt']+raw['ko_exec_tm'],'%Y%m%d%H%M%S').replace(tzinfo=KST)
    ct=at.astimezone(CT)
    if ct.strftime('%H%M%S')!=raw['exch_tm'] or ct.strftime('%Y%m%d')!=raw['ref_dt']:
        raise ValueError('FA_TIMEZONE_CONTRADICTION')
    if session_date(at).strftime('%Y%m%d')!=raw['biz_dt']: raise ValueError('FA_SESSION_DATE')
    return at


def verify_clock(records, contracts, verified_at):
    if not contracts:raise ValueError('CALIBRATION_NO_CONTRACTS')
    result={'status':'NOT_VERIFIED','semantics':'START_KST','verified_at':verified_at.isoformat(),
            'scope':'OBSERVED_NH_DEMO_1MIN','instruments':{},'clock_tolerance_seconds':2,
            'source_timezone_field':'ABSENT_IN_REST; empirically matched to FA.ko_trd_dt/ko_exec_tm',
            'capture_hash':digest(records)}
    for root,c in contracts.items():
        samples=sorted([r for r in records if r['api']=='chart-minute' and r['symbol']==c['code']],key=lambda r:r['received_at'])
        mutable,stable,closed_count=defaultdict(set),defaultdict(set),Counter()
        delays=future=0;labels=set();observed={}
        for s in samples:
            at=stamp(s['received_at']);body=s['raw']
            if at>verified_at: raise ValueError('CALIBRATION_FUTURE')
            if body.get('sym') not in ('',c['code']) or body.get('exch_cd')!=c['ExchName']:
                raise ValueError('CHART_IDENTITY')
            if quantity(body['nrec'])!=len(body['Occurs1']):raise ValueError('CHART_INCOMPLETE')
            starts=[raw_start(r) for r in body['Occurs1']]
            if not starts:continue
            latest=max(starts);labels.add(latest)
            if latest>at+timedelta(seconds=2):future+=1
            if latest<at.replace(second=0,microsecond=0):delays+=1
            for raw,start in zip(body['Occurs1'],starts):
                if start<=at<start+timedelta(minutes=1):mutable[start].add(signature(raw))
                if start+timedelta(seconds=62)<=at:
                    stable[start].add(signature(raw));closed_count[start]+=1;observed[start]=raw
        stabilized=[s for s,v in mutable.items() if len(v)>=2 and len(stable[s])==1 and closed_count[s]>=2]
        revisions=[s.isoformat() for s,v in stable.items() if len(v)>1]
        matches=contradictions=0;examples=[]
        for r in records:
            if r['api']!='FA' or r['symbol']!=c['code']:continue
            try:
                at=fa_time(r['raw']);received=stamp(r['received_at'])
                if received>verified_at:raise ValueError('CALIBRATION_FUTURE')
                if not -2<=(received-at).total_seconds()<=5:raise ValueError('FA_RECEIPT_SKEW')
                raw=observed.get(at.replace(second=0,microsecond=0))
                if raw is None:continue
                if not number(raw[OHLC['low']])<=number(r['raw']['last_pric'])<=number(raw[OHLC['high']]):
                    raise ValueError('FA_OUTSIDE_REST_BAR')
                matches+=1
                if len(examples)<3:examples.append({'utc':at.astimezone(timezone.utc).isoformat(),
                    'chicago':at.astimezone(CT).isoformat(),'kst':at.isoformat(),
                    'session':session_date(at).isoformat(),'received_at':r['received_at']})
            except (ValueError,KeyError):contradictions+=1
        ok=len(samples)>=6 and len(labels)>=3 and len(stabilized)>=2 and not revisions and not future and matches>=2 and contradictions==0
        result['instruments'][root]={'nh_symbol':c['code'],'snapshot_count':len(samples),
            'stabilized_bars':len(stabilized),'closed_bar_revisions':revisions,
            'delayed_or_no_trade_latest_labels':delays,'future_labels':future,
            'FA_matches':matches,'FA_contradictions':contradictions,'time_examples':examples,'verified':ok}
    if all(r['verified'] for r in result['instruments'].values()):result['status']='VERIFIED_START_KST'
    result['evidence_hash']=digest(result)
    return result


def verify_evidence(evidence,c,received,*,historical_research=False):
    check=dict(evidence);sha=check.pop('evidence_hash',None)
    if digest(check)!=sha or evidence.get('status')!='VERIFIED_START_KST':raise ValueError('CLOCK_UNVERIFIED')
    if evidence['instruments'].get(c['comd'],{}).get('nh_symbol')!=c['code']:raise ValueError('CLOCK_SYMBOL')
    age=(received-stamp(evidence['verified_at'])).total_seconds()
    if not historical_research and not 0<=age<=86400:raise ValueError('CLOCK_PIT_OR_STALE')


def normalize(body,c,received,evidence,*,first_seen=None,historical_research=False):
    verify_evidence(evidence,c,received,historical_research=historical_research)
    if body.get('sym') not in ('',c['code']) or body.get('exch_cd')!=c['ExchName']:raise ValueError('CHART_IDENTITY')
    if quantity(body['nrec'])!=len(body['Occurs1']):raise ValueError('CHART_INCOMPLETE')
    out={};counts=Counter();first_seen={} if first_seen is None else first_seen
    for raw in body['Occurs1']:
        start=raw_start(raw);end=start+timedelta(minutes=1)
        if start>received+timedelta(seconds=2):raise ValueError('FUTURE_BAR')
        if end+timedelta(seconds=2)>received:counts['in_progress']+=1;continue
        try:day=session_date(start)
        except ValueError:counts['session_break']+=1;continue
        if raw['occurs1_glb_biz_dt']!=day.strftime('%Y%m%d'):raise ValueError('BAR_SESSION_DATE')
        values={k:number(raw[v]) for k,v in OHLC.items()}
        if (any(v<=0 or v%number(c['tick']) for v in values.values()) or
            values['low']>min(values['open'],values['close']) or values['high']<max(values['open'],values['close'])):
            raise ValueError('BAR_OHLC_OR_TICK')
        volume=quantity(raw['occurs1_cum_trd_qty'])
        if not volume:counts['zero_volume']+=1;continue
        key=end.isoformat();sig=signature(raw)
        old=first_seen.get(key)
        if old and tuple(old['signature'])!=sig:raise ValueError('CLOSED_BAR_REVISION')
        if key in out:
            if out[key]['signature']!=list(sig):raise ValueError('DUPLICATE_BAR_CONFLICT')
            counts['duplicate']+=1;continue
        seen=old['first_seen_at'] if old else received.isoformat()
        row={'symbol':c['code'],'bar_start':start.isoformat(),'bar_end':end.isoformat(),
             'exchange_session':day.isoformat(),'received_at':received.isoformat(),'first_seen_at':seen,
             'completed':True,'signature':list(sig),'volume':volume,**{k:float(v) for k,v in values.items()},
             'clock_evidence_hash':evidence['evidence_hash'],'historical_availability_verified':False}
        first_seen[key]=row;out[key]=row
    return out,dict(counts)


def align(a,b):
    common=sorted(a.keys()&b.keys());rows=[];gaps=[];previous=None
    for key in common:
        x,y=a[key],b[key];at=stamp(key)
        if x['exchange_session']!=y['exchange_session']:raise ValueError('PAIR_SESSION_MISMATCH')
        if previous is not None and (at-previous).total_seconds()!=60:
            gaps.append({'before':previous.isoformat(),'after':at.isoformat(),'seconds':(at-previous).total_seconds()})
        rows.append((x,y));previous=at
    return rows,{'aligned_bars':len(rows),'missing_a':len(b.keys()-a.keys()),'missing_b':len(a.keys()-b.keys()),'gaps':gaps}


def snapshot(pair,observed,books=None,*,kind='recorded_market'):
    return PairSnapshot(observed,kind,SOURCE,*(MarketLeg(r['symbol'],r['bar_end'],r['close'],r['volume'],
         **((books or {}).get(r['symbol']) or {})) for r in pair))


def download_history(client,contracts,destination,days=14,max_pages=100):
    if type(days) is not int or not 1<=days<=120 or type(max_pages) is not int or not 1<=max_pages<=400:
        raise ValueError('HISTORY_BOUNDS')
    destination=Path(destination);destination.mkdir(parents=True,exist_ok=False)
    now=client.clock().astimezone(KST);summary={}
    for root,c in contracts.items():
        cursor='99999999';seen=set();total=0
        with (destination/(root+'.jsonl')).open('x',encoding='utf-8') as f:
            for page in range(max_pages):
                body=client.read('chart-minute',{'exch_cd':c['ExchName'],'sym':c['code'],
                    'inq_strt_dt':(now-timedelta(days=days)).strftime('%Y%m%d'),'inq_ed_dt':now.strftime('%Y%m%d'),
                    'strt_tm':'000000','ed_tm':'235959','req_qty':'300','dcnt':'1','cidx_yn':'0','nxt_key':cursor})
                f.write(json.dumps({'api':'chart-minute','symbol':c['code'],'raw':body,
                    'sent_at':client.last_sent,'received_at':client.last_received.isoformat()})+'\n');f.flush()
                total+=quantity(body['nrec']);new=str(body.get('nxt_key') or '')
                if not new or set(new)<=set('09'):break
                if new in seen:raise ValueError('CHART_CURSOR_CYCLE')
                seen.add(new);cursor=new
            else:raise ValueError('CHART_PAGE_LIMIT')
        summary[root]={'pages':page+1,'raw_rows':total}
    (destination/'summary.json').write_text(json.dumps(summary,indent=2),encoding='utf-8')
    return summary


if __name__=='__main__':
    import argparse
    from .api import ReadClient
    from .catalog import fetch_catalog
    p=argparse.ArgumentParser();p.add_argument('command',choices=['calibrate','history']);p.add_argument('--out',required=True)
    p.add_argument('--capture');p.add_argument('--days',type=int,default=14)
    p.add_argument('--max-pages',type=int,default=100)
    p.add_argument('--roots',default='M2K,MYM');p.add_argument('--discovery',help='discovery.json with the selected contract months')
    a=p.parse_args();roots=tuple(a.roots.split(','))
    if a.discovery:
        discovery=json.loads(Path(a.discovery).read_text(encoding='utf-8'));contracts={r:discovery['contracts'][r]['master'] for r in roots}
    else:catalog,_=fetch_catalog();contracts={r:catalog[r] for r in roots}
    if a.command=='history':
        client=ReadClient();client.connect();result=download_history(client,contracts,a.out,days=a.days,max_pages=a.max_pages)
    else:
        records=[json.loads(line) for line in Path(a.capture).read_text(encoding='utf-8').splitlines()]
        result=verify_clock(records,contracts,datetime.now(timezone.utc))
        Path(a.out).write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result,indent=2))
