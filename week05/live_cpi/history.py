"""Independent bounded public-source audit. Never imports or authenticates an NH client."""
import argparse
from datetime import timedelta
import json
from pathlib import Path
import re
import time
from bs4 import BeautifulSoup
from week05.models import instant
from week05.live_cpi.sources import ROOT, fetch, text_of, write_json, now


def run(dataset,root=ROOT):
    root=Path(root);data=json.loads(Path(dataset).read_text(encoding='utf-8'))
    events=sorted((e for e in data['events'] if e['kind']=='CPI' and e['event_time'].startswith('2026-') and instant(e['event_time'])<now()),key=lambda e:e['event_time'],reverse=True)
    rows=[]
    for event in events[:3]:
        if now()>=instant('2026-11-18T05:30:00Z'):break  # history stops at 14:30 KST, independently of live
        row={'event_id':event['event_id'],'reference_month':event['period'],'event_time':event['event_time'],
             'actual_candidate':None,'consensus_candidate':None,'core_actual_candidate':None,'core_consensus_candidate':None,
             'first_release_verified':False,'consensus_prepublication_vintage_verified':False,'sources':[],'eligible_for_oos':False}
        try:
            html,meta=fetch(event['source'],root/'runtime'/'history_sources');text=text_of(html)
            meta['raw_path']='runtime/history_sources/'+meta['sha256']+'.html';row['sources'].append(meta)
            ref=__import__('datetime').datetime.fromisoformat(event['period']+'-01').strftime('%B %Y')
            matches={float(x) for x in re.findall(r'Consumer Prices Index \(CPI\) rose by (\d+(?:\.\d+)?)% in the 12 months to '+ref,text)}
            if len(matches)==1:row['actual_candidate']=matches.pop()
            row['dated_release_value_matches_existing_capture']=row['actual_candidate']==event['actual']
            row['historical_published_at_claim']=event['published_at']
            row['local_available_at']=meta['received_at']
            if event['period']=='2026-09':
                html,meta=fetch('https://www.cmegroup.com/education/events/econoday/674544',root/'runtime'/'history_sources')
                meta['raw_path']='runtime/history_sources/'+meta['sha256']+'.html';row['sources'].append(meta)
                if meta['http_status']==403:row['cme_direct_access']='BLOCKED_403_NO_BYPASS_ATTEMPTED'
                soup=BeautifulSoup(html,'html.parser')
                for tr in soup.find_all('tr'):
                    cells=[c.get_text(' ',strip=True) for c in tr.find_all(['td','th'])]
                    if len(cells)>=5 and cells[0] in ('Year over Year','Core CPI - Y/Y'):
                        consensus=float(cells[1].strip('%'));actual=float(cells[3].strip('%'))
                        if cells[0]=='Year over Year':row.update(consensus_candidate=consensus,cme_actual_candidate=actual)
                        else:row.update(core_consensus_candidate=consensus,core_actual_candidate=actual)
                row['cross_source_actual_agrees']=(row['cme_actual_candidate']==row['actual_candidate']) if row.get('cme_actual_candidate') is not None else None
            start=instant(event['event_time'])-timedelta(minutes=30);end=instant(event['event_time'])+timedelta(minutes=30)
            coverage={}
            for symbol in ('M6BZ26','6BZ26'):
                subset=[b for b in data['bars'] if b['symbol']==symbol and start<=instant(b['start'])<end]
                stamps={instant(b['start']) for b in subset};missing=[(start+timedelta(minutes=i)).isoformat() for i in range(60) if start+timedelta(minutes=i) not in stamps]
                coverage[symbol]={'observed_minutes':len(stamps),'expected_minutes':60,'missing_minutes':missing,
                    'label_verified':all(b['label_verified'] for b in subset) if subset else False,
                    'historical_active_contract_verified':False,'local_dataset_only':True}
            row['price_coverage']=coverage
            row['status']='PARTIAL_RECONSTRUCTION_NOT_POINT_IN_TIME'
            row['blockers']=['NO_IMMUTABLE_FIRST_RELEASE_VINTAGE','NO_TIMESTAMPED_PRE_RELEASE_CONSENSUS_VINTAGE',
                             'HISTORICAL_ACTIVE_CONTRACT_NOT_VERIFIED','INCOMPLETE_EVENT_PRICE_WINDOW']
        except Exception as exc:row.update(status='SOURCE_UNAVAILABLE',error_type=type(exc).__name__)
        rows.append(row);time.sleep(2)
    report={'captured_at':now().isoformat(),'independent_process':True,'nh_api_calls':0,
            'prior_2026_cpi_events_found':len(events),'priority_events_attempted':len(rows),'oos_eligible_events':0,
            'STRATEGY_EVIDENCE':'INSUFFICIENT','events':rows}
    write_json(root/'results'/'historical_priority_audit.json',report)
    return report


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--dataset',type=Path,required=True);p.add_argument('--root',type=Path,default=ROOT)
    args=p.parse_args();r=run(args.dataset,args.root);print(json.dumps({k:v for k,v in r.items() if k!='events'}))
