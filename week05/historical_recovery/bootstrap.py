"""Freeze exactly the inherited historical 48, without modifying any source workspace."""
import csv
import hashlib
import json
from pathlib import Path
import shutil
from datetime import datetime, timezone

ROOT=Path(__file__).resolve().parent
SOURCE=Path('D:/PycharmProjects/nhrestapipionner/week05/data_feasibility/results')
BASE=ROOT.parent/'results/economic_events.csv'

def main():
    with BASE.open(encoding='utf-8-sig',newline='') as f:
        rows=list(csv.DictReader(f))
    rows=[r for r in rows if r['event_type'] in ('CPI','RETAIL_SALES') and r['actual_status']=='PASS']
    assert len(rows)==48 and len({r['event_id'] for r in rows})==48
    with (SOURCE/'economic_events.csv').open(encoding='utf-8-sig',newline='') as f:
        prior=[r for r in csv.DictReader(f) if r['event_type'] in ('CPI','RETAIL_SALES') and r['actual_status']=='PASS']
    assert {r['event_id'] for r in prior}=={r['event_id'] for r in rows}
    fields=['event_id','event_type','reference_month','release_date','release_time_utc','release_time_kst','source_url','status']
    with (ROOT/'events_48.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
        for r in sorted(rows,key=lambda r:r['release_datetime_utc']):
            w.writerow(dict(event_id=r['event_id'],event_type=r['event_type'],reference_month=r['reference_period'],
                            release_date=r['release_datetime_london'][:10],release_time_utc=r['release_datetime_utc'],
                            release_time_kst=r['release_datetime_kst'],source_url=r['source_url'],status='INHERITED_EVENT_ID_FROZEN'))
    cached=ROOT/'raw/ons';cached.mkdir(parents=True,exist_ok=True)
    manifest=[]
    for r in rows:
        source=SOURCE/r['source_evidence_file']
        target=cached/source.name
        shutil.copyfile(source,target)
        manifest.append({'event_id':r['event_id'],'source_url':r['source_url'],'captured_at':r['captured_at'],
                         'file':str(target.relative_to(ROOT)).replace('\\','/'),'sha256':hashlib.sha256(target.read_bytes()).hexdigest()})
    (ROOT/'input_manifest.json').write_text(json.dumps({'frozen_at':datetime.now(timezone.utc).isoformat(),
        'base_branch':'feat/week05-macro-event-trading','base_commit':'3a7520a508cd9a64136484aa633ae98dbbf7ea27',
        'event_count':48,'source_event_sha256':hashlib.sha256(BASE.read_bytes()).hexdigest(),'ons_cached':manifest},ensure_ascii=False,indent=2),encoding='utf-8')
    private=ROOT/'_private';private.mkdir(exist_ok=True)
    for name in ['sample_1min.csv','nh_api_probe.json','websocket_analysis.json','master_evidence.json']:
        shutil.copyfile(SOURCE/name,private/('initial_'+name))
    print('Frozen 48 unique historical events and 48 cached ONS bulletins; inputs copied read-only.')

if __name__=='__main__':main()
