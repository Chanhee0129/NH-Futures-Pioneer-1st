"""Summarise actual captures; private raw responses are never copied to Git."""
import argparse
from collections import Counter,defaultdict
from dataclasses import asdict
from datetime import timedelta
import hashlib
import json
from pathlib import Path
import sys
from week05_old.models import Bar,instant
from week05_old.data.dataset import write,import_event_rows
from week05_old.collect_data import response_rows
from week05_old.data.feasibility.validate_event_windows import canonical_bars,analyze_live


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--captures',type=Path,nargs='+',default=[Path('week05_old/runtime/inherited'),Path('week05_old/runtime/fresh')])
    p.add_argument('--out',type=Path,default=Path('week05_old/results'))
    args=p.parse_args(); calls=[]; metadata=[]; live={}; events=[]; summaries=[]
    for directory in args.captures:
        path=directory/'nh_api_probe.json'
        if not path.exists():continue
        raw=path.read_bytes(); probe=json.loads(raw)
        part=probe['calls']; base=len(calls)
        # Probe IDs are local to each capture, so namespace them before combining.
        for c in part:c['id']=base+c['id']
        calls+=part
        metadata.append({'capture':directory.name,'bytes':len(raw),'sha256':hashlib.sha256(raw).hexdigest(),'calls':len(part)})
        _,bs,_=canonical_bars(part)
        if (directory/'websocket_market.jsonl').exists():
            analysis=analyze_live(directory,part,bs)
            write(args.out/('websocket_'+directory.name+'.json'),analysis)
            for sym,row in analysis.get('products',{}).items():
                if sym not in live or row['bar_label_status']=='EMPIRICAL_START_KST':live[sym]=row
        if (directory/'economic_events.csv').exists():events=import_event_rows(directory/'economic_events.csv')
        if (directory/'extended_backfill.json').exists():summaries+=json.loads((directory/'extended_backfill.json').read_text(encoding='utf-8'))
    observations,bars,conflicts=canonical_bars(calls)
    # Reconstruct all symbols' cumulative pagination summaries, including older overwritten checkpoints.
    summaries=[]
    for sym in sorted({c.get('request',{}).get('sym') for c in calls if c.get('label','').startswith('extended:')}):
        page_calls=[c for c in calls if c.get('label','').startswith('extended:'+sym+':')]
        last=page_calls[-1];last_rows=response_rows(last.get('response',{}))
        oldest=min((str(r['occurs1_ref_dt'])+str(r['occurs1_exch_tm']).zfill(6) for r in last_rows),default=None)
        nxt=str(last.get('response',{}).get('nxt_key') or '').strip()
        target=last['request']['inq_strt_dt']
        reason='TARGET_REACHED' if oldest and oldest[:8]<=target else 'SERVER_CURSOR_END' if not nxt or set(nxt)=={'9'} else 'PAGE_BUDGET_REACHED'
        summaries.append({'symbol':sym,'pages':len(page_calls),'rows':sum(len(response_rows(c.get('response',{}))) for c in page_calls),
                          'oldest_raw':oldest,'stop_reason':reason,'retention_maximum':'NOT_VERIFIED'})
    clean=[]; quality={}; groups=defaultdict(list)
    for b in bars:groups[b['symbol']].append(b)
    for sym,rows in groups.items():
        verified=live.get(sym,{}).get('bar_label_status')=='EMPIRICAL_START_KST'
        quality[sym]={'unique_bars':len(rows),'first_utc':rows[0]['timestamp_utc'],'last_utc':rows[-1]['timestamp_utc'],
            'bar_label_verified':verified,'closed_version_conflicts':sum(r['closed_version_conflict'] for r in rows),
            'incomplete':sum(not r['closed_at_capture'] for r in rows),'zero_volume':sum(r['volume']==0 for r in rows),
            'missing_volume':sum(r['volume'] is None for r in rows)}
        for r in rows:
            if not r['closed_at_capture'] or r['closed_version_conflict']:continue
            start=instant(r['timestamp_utc']); received=instant(r['captured_at'])
            clean.append(Bar(sym,start,*(r[k] for k in ('open','high','low','close','volume')),received,max(received,start+timedelta(minutes=1)),
                       'NH_DEMO_CAPTURE:'+str(r['probe_id']),label_verified=verified))
    # Audit only public fields, no full account/order/auth records.
    audit=[]
    for c in calls:
        d=c.get('response',{}); req=c.get('request'); req=req if isinstance(req,dict) else {}
        row={'id':c['id'],'path':c['path'],'label':c['label'],'http_status':c.get('http_status'),
             'received_at':c['received_at'],'elapsed_ms':c['elapsed_ms'],'rows':len(response_rows(d)),
             'error_code':d.get('errorCode'),'symbol':req.get('sym')}
        if c['path'].endswith('orderable-quantity'):
            row.update(new_buy_qty=d.get('new_buy_ord_psb_qty'),new_sell_qty=d.get('new_sel_ord_psb_qty'))
        if c['path'].endswith('chart-minute') and response_rows(d):
            ts=sorted(str(r.get('occurs1_ref_dt',''))+str(r.get('occurs1_exch_tm','')).zfill(6) for r in response_rows(d))
            row.update(first_raw=ts[0],last_raw=ts[-1],next_cursor_present=bool(str(d.get('nxt_key') or '').strip()))
            row['bar_minutes']=req.get('dcnt')
        if c['path'].endswith('product-expiry'):
            row['expiry_fields']=[{k:v for k,v in r.items() if k in ('occurs1_sym','occurs1_lst_trd_dt','occurs1_exp_dt','occurs1_last_trd_dt')} for r in response_rows(d)]
        audit.append(row)
    write(args.out/'api_audit.json',audit)
    write(args.out/'data_inventory.json',{'captures':metadata,'raw_observations':len(observations),'quality':quality,
        'extended_backfill':summaries,'historical_target_events':sum(e.actual is not None for e in events),
        'verified_first_actual':sum(e.first_release_verified for e in events),'verified_consensus':sum(e.consensus is not None for e in events),
        'historical_contract_selection':'NOT_VERIFIED','decision_time_receipts':'NOT_AVAILABLE_FOR_HISTORICAL_DOWNLOADS',
        'orders_sent':0})
    # Small real event-window extract for audit/reproducibility; full capture remains private.
    selected=[b for b in clean if any(e.event_time-timedelta(minutes=30)<=b.start<e.event_time+timedelta(minutes=66) for e in events)]
    write(args.out/'market_sample.json',{'schema_version':1,'synthetic':False,'scope':'REAL_EVENT_WINDOW_EXTRACT',
          'historical_active_contract_verified':False,'controls_screened':False,
          'events':[asdict(e) for e in events],'bars':[asdict(b) for b in selected]})
    write(Path('week05_old/runtime/dataset.json'),{'schema_version':1,'synthetic':False,'historical_active_contract_verified':False,
          'controls_screened':False,'events':[asdict(e) for e in events],'bars':[asdict(b) for b in clean]})
    print(json.dumps({'bars':len(clean),'sample_bars':len(selected),'events':len(events),'quality':quality},indent=2))


if __name__=='__main__':main()
