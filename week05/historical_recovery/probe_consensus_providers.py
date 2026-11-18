"""Small read-only public provider probes; no account signup or paid request."""
from pathlib import Path
from datetime import datetime,timezone
import hashlib,json,os,time
import requests
ROOT=Path(__file__).resolve().parent

def main():
    probes=[
      ('TE_PIT_DOCUMENTATION','https://docs.tradingeconomics.com/economic_calendar/point-in-time/',None),
      ('TE_PUBLIC_GUEST_UK_HISTORY','https://api.tradingeconomics.com/calendar/country/united%20kingdom/2024-11-20/2024-11-22',{'c':'guest:guest','f':'json'}),
      ('TE_PRICING','https://tradingeconomics.com/api/pricing.aspx',None),
      ('CME_DIRECT_HTTP','https://www.cmegroup.com/education/events/econoday/640138',None),
    ]
    logs=[];private=ROOT/'_private/consensus_sources';private.mkdir(parents=True,exist_ok=True)
    for name,url,params in probes:
        entry={'name':name,'url':url,'requested_at':datetime.now(timezone.utc).isoformat(),'retry_count':0,'authentication':'DOCUMENTED_PUBLIC_GUEST' if params else 'NONE'};start=time.monotonic()
        try:
            r=requests.get(url,params=params,timeout=8);entry.update(http_status=r.status_code,bytes=len(r.content),retrieved_at=datetime.now(timezone.utc).isoformat(),sha256=hashlib.sha256(r.content).hexdigest())
            path=private/(name.lower()+'.txt');path.write_bytes(r.content);entry['evidence_file']=str(path.relative_to(ROOT)).replace('\\','/')
            if name=='TE_PUBLIC_GUEST_UK_HISTORY':entry['body_summary']=r.text[:400]
        except requests.RequestException as exc:entry['failure_reason']=type(exc).__name__
        entry['elapsed_seconds']=round(time.monotonic()-start,3);logs.append(entry);time.sleep(1)
    result={'captured_at':datetime.now(timezone.utc).isoformat(),'credentials_present':{k:bool(os.environ.get(k)) for k in ('TE_API_KEY','TRADINGECONOMICS_API_KEY','ECONODAY_API_KEY')},'authenticated_licensed_pit':'BLOCKED_CREDENTIALS','paid_calls':0,'nh_calls':0,'probes':logs,'interpretation':{'TE':'Forecast and TEForecast are different fields. Documentation advertises PIT but example gives release-date range, no explicit asof/version selector. No licensed authenticated historical query available. Public guest does not establish PIT entitlements.','CME':'Direct timeout is distinct from successful Exa extraction of public archive pages. Archive consensus lacks a pre-release version timestamp.','ARTICLES':'Publisher datePublished/dateModified before release support a dated expectation; do not establish immutable archive or final consensus immediately before release. Raw copyrighted content is gitignored.'}}
    (ROOT/'consensus_provider_probe.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps({'probes':[{k:v for k,v in p.items() if k in ('name','http_status','failure_reason','elapsed_seconds','body_summary')} for p in logs]},indent=2))

if __name__=='__main__':main()
