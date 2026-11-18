"""Bounded public-source consensus recovery; never imports or contacts NH.

Raw copyrighted article/calendar content stays in the ignored _private directory.
Default rebuild is offline. --collect downloads two public WordPress API pages.
Historical archive forecast columns are deliberately not treated as PIT proof.
"""
from __future__ import annotations
import argparse,csv,hashlib,json,re,time,html
from pathlib import Path
from datetime import datetime,timezone,timedelta
from collections import Counter
import requests
from bs4 import BeautifulSoup

ROOT=Path(__file__).resolve().parent
RAW=ROOT/'_private/consensus_sources'
FIELDS=['event_id','metric','consensus_value','consensus_unit','source','source_url','published_at','modified_at','retrieved_at','confidence','verification_status','pre_release_verified','consensus_definition_verified','final_snapshot_verified','forecast_kind','source_hash','evidence_file','failure_reason','release_time_utc','reference_month','source_event_date','source_previous_value','source_actual_value','source_consensus_range','notes']
METRICS={'CPI':[('CPI_HEADLINE_YOY','Inflation Rate YoY'),('CPI_CORE_YOY','Core Inflation Rate YoY')], 'RETAIL_SALES':[('RETAIL_VOLUME_MOM','Retail Sales MoM'),('RETAIL_VOLUME_YOY','Retail Sales YoY')]}

def now():return datetime.now(timezone.utc).isoformat()
def dt(value):
    # FXStreet emits .NET seven-digit fractions. Strip only padding zeros, never
    # silently truncate actual precision when comparing publication with t=0.
    from week05.historical_recovery.integrate import timestamp
    return timestamp(value)
def sha(data):return hashlib.sha256(data).hexdigest()
def read_csv(path):
    with path.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def write_csv(path,rows):
    with path.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=FIELDS,extrasaction='ignore');w.writeheader();w.writerows(rows)
def collect_kaohoon():
    RAW.mkdir(parents=True,exist_ok=True); logs=[]
    for page in (1,2):
        url='https://www.kaohooninternational.com/wp-json/wp/v2/posts'
        params={'search':'Economic Calendar','after':'2024-11-01T00:00:00','before':'2026-11-01T00:00:00','per_page':100,'page':page,'_fields':'id,date_gmt,modified_gmt,link,title,content'}
        record={'provider':'KAOHOON','requested_at':now(),'url':url,'params':params,'retry_count':0}
        start=time.monotonic()
        try:
            r=requests.get(url,params=params,timeout=20)
            record.update(http_status=r.status_code,bytes=len(r.content),elapsed_seconds=round(time.monotonic()-start,3),retrieved_at=now(),sha256=sha(r.content))
            if len(r.content)>15_000_000:raise ValueError('Response exceeds public-source limit')
            if r.status_code==200:
                file=RAW/f'kaohoon_api_page{page}.json';file.write_bytes(r.content)
                record['file']=str(file.relative_to(ROOT)).replace('\\','/')
            else:record['failure_reason']='HTTP_'+str(r.status_code)
            logs.append(record)
            if r.status_code in (403,429):break
        except requests.RequestException as e:
            record.update(failure_reason=type(e).__name__,elapsed_seconds=round(time.monotonic()-start,3));logs.append(record);break
        time.sleep(1.2)
    (ROOT/'consensus_http_probe.json').write_text(json.dumps(logs,indent=2),encoding='utf-8')

def collect_articles():
    candidates=json.loads((ROOT/'consensus_article_candidates.json').read_text(encoding='utf-8'));assert len(candidates)<=30
    logs=[]
    for index,c in enumerate(candidates):
        url=c['url'];assert any(url.startswith('https://'+host+'/') for host in ('www.mnimarkets.com','www.fxstreet.com','www.rttnews.com','www.sharecast.com','www.newsquawk.com'))
        file=RAW/f'article_{index:02d}.html';record={**c,'requested_at':now(),'retry_count':0}
        start=time.monotonic()
        try:
            if file.exists():
                payload=file.read_bytes();record.update(http_status=200,cached=True,retrieved_at=datetime.fromtimestamp(file.stat().st_mtime,timezone.utc).isoformat())
            else:
                r=requests.get(url,timeout=12);payload=r.content;record.update(http_status=r.status_code,retrieved_at=now())
                if len(payload)>15_000_000:raise ValueError('Response limit')
                if r.status_code==200:file.write_bytes(payload)
                else:record['failure_reason']='HTTP_'+str(r.status_code)
            record.update(bytes=len(payload),elapsed_seconds=round(time.monotonic()-start,3),source_hash=sha(payload),evidence_file=str(file.relative_to(ROOT)).replace('\\','/'))
            if record['http_status']==200:
                soup=BeautifulSoup(payload,'html.parser');ld=[]
                for item in soup.find_all('script',type='application/ld+json'):
                    try:
                        obj=json.loads(item.string or item.get_text());ld.extend(obj if isinstance(obj,list) else obj.get('@graph',[obj]))
                    except (json.JSONDecodeError,TypeError):continue
                articles=[x for x in ld if x.get('@type') in ('NewsArticle','Article','BlogPosting')]
                record['publication_metadata']=[{k:a.get(k) for k in ('@type','headline','datePublished','dateModified')} for a in articles]
                text=soup.get_text(' ',strip=True)
                (RAW/f'article_{index:02d}.txt').write_text(text,encoding='utf-8')
        except requests.RequestException as exc:record.update(failure_reason=type(exc).__name__,elapsed_seconds=round(time.monotonic()-start,3))
        logs.append(record)
        (ROOT/'consensus_article_probe.json').write_text(json.dumps(logs,indent=2,ensure_ascii=False),encoding='utf-8')
        time.sleep(.8)

def table_grid(table):
    """Expand HTML rowspan/colspan so blank country/day cells cannot leak across nations."""
    output=[];pending={}
    for tr in table.find_all('tr'):
        row={c:v for c,(v,remaining) in pending.items() if remaining>0}
        pending={c:(v,n-1) for c,(v,n) in pending.items() if n>1}
        col=0
        for cell in tr.find_all(['td','th'],recursive=False):
            while col in row:col+=1
            val=cell.get_text(' ',strip=True)
            rs=int(cell.get('rowspan',1));cs=int(cell.get('colspan',1))
            for off in range(cs):
                row[col+off]=val
                if rs>1:pending[col+off]=(val,rs-1)
            col+=cs
        if row:output.append([row.get(i,'') for i in range(max(row)+1)])
    return output

def numeric(text):
    match=re.fullmatch(r'\s*([+-]?\d+(?:\.\d+)?)\s*%?\s*',text.replace('−','-'))
    return match.group(1) if match else ''

def calendar_week(title):
    title=html.unescape(title)
    m=re.search(r'(\d{1,2})\s*[–—-]\s*(\d{1,2})\s+([A-Za-z]+)\s+(20\d{2})',title)
    if not m:return None
    for pattern in ('%d %B %Y','%d %b %Y'):
        try:
            first=datetime.strptime(f'{m[1]} {m[3]} {m[4]}',pattern).date()
            last=datetime.strptime(f'{m[2]} {m[3]} {m[4]}',pattern).date()
            if 0<=(last-first).days<=6:return first,last
        except ValueError:pass
    return None

def base_row(event,metric,source,url):
    return dict(event_id=event['event_id'],metric=metric,source=source,source_url=url,release_time_utc=event['release_time_utc'],reference_month=event['reference_month'],consensus_unit='percent',pre_release_verified=False,consensus_definition_verified=False,final_snapshot_verified=False)

def kaohoon_rows(events):
    rows=[];posts={};files={}
    logs=json.loads((ROOT/'consensus_http_probe.json').read_text()) if (ROOT/'consensus_http_probe.json').exists() else []
    retrieved={r.get('file'):r.get('retrieved_at') for r in logs}
    for file in sorted(RAW.glob('kaohoon_api_page*.json')):
        for p in json.loads(file.read_text(encoding='utf-8')):
            posts[p['id']]=p;files[p['id']]=file
    for event in events:
        release=dt(event['release_time_utc']);ref=event['reference_month'];month=datetime.strptime(ref,'%Y-%m').strftime('%b').upper()
        match_count=0
        for ident,p in posts.items():
            title=html.unescape(p['title']['rendered'])
            if not title.lower().startswith('economic calendar'):continue
            week=calendar_week(title)
            if not week or not week[0]<=release.date()<=week[1]:continue
            published=dt(p['date_gmt']+'+00:00');modified=dt(p['modified_gmt']+'+00:00')
            if not release-timedelta(days=9)<published<release+timedelta(days=1):continue
            soup=BeautifulSoup(p['content']['rendered'],'html.parser')
            for table in soup.find_all('table'):
                country='';weekday='';header=''
                for cells in table_grid(table):
                    if len(cells)<5:continue
                    if 'Consensus' in ' '.join(cells):header=' '.join(cells)
                    if cells[0]:weekday=cells[0]
                    if cells[1]:country=cells[1]
                    if country.strip().upper() not in ('UK','GB','UNITED KINGDOM'):continue
                    if weekday.strip().lower() not in (release.strftime('%A').lower(),):continue
                    label=cells[2].strip()
                    for metric,expected in METRICS[event['event_type']]:
                        if not re.fullmatch(re.escape(expected)+r'\s*\('+month+r'\)',label,re.I):continue
                        row=base_row(event,metric,'KAOHOON_WEEKLY_CALENDAR',p['link']);file=files[ident]
                        val=numeric(cells[4]);before=published<release and modified<release
                        source_date=week[0]+timedelta(days=(release.weekday()-week[0].weekday())%7)
                        assert source_date==release.date()
                        row.update(consensus_value=val,published_at=published.isoformat(),modified_at=modified.isoformat(),retrieved_at=retrieved.get(str(file.relative_to(ROOT)).replace('\\','/'),datetime.fromtimestamp(file.stat().st_mtime,timezone.utc).isoformat()),source_hash=sha(file.read_bytes()),evidence_file=str(file.relative_to(ROOT)).replace('\\','/'),confidence='MEDIUM_PRE_RELEASE_ARTICLE' if before and val else 'LOW',verification_status='PRE_RELEASE_EXPECTATION_PUBLISHED' if before and val else ('EMPTY_EXPECTATION' if not val else 'POST_RELEASE_MODIFICATION'),pre_release_verified=before and bool(val),forecast_kind='CONSENSUS_OR_FORECAST_UNSPECIFIED',source_event_date=source_date.isoformat(),source_previous_value=numeric(cells[3]),failure_reason='' if before and val else ('No numeric expectation in the pre-release article' if not val else 'Current article modification timestamp is not before release'),notes='Publisher states Consensus /Forecast; no poll provider or respondent count. Exact source title week and weekday verified. This is a dated expectation, not verified last-moment consensus. Last-modified is publisher metadata, not independently archived proof.')
                        rows.append(row);match_count+=1
        if not match_count:
            for metric,_ in METRICS[event['event_type']]:
                row=base_row(event,metric,'KAOHOON_WEEKLY_CALENDAR','https://www.kaohooninternational.com/wp-json/wp/v2/posts')
                row.update(verification_status='NOT_FOUND',failure_reason='No exact country/metric/reference month/weekday table found in bounded two-page search',confidence='NONE',retrieved_at=now())
                rows.append(row)
    return rows

def cme_rows(events):
    rows=[];idx=ROOT/'consensus_cme_sources.json'
    if not idx.exists():return rows
    mapping={(e['event_type'],e['reference_month']):e for e in events}
    for source in json.loads(idx.read_text(encoding='utf-8')):
        if not source.get('event_type') or not source.get('reference_month'):continue
        event=mapping.get((source['event_type'],source['reference_month']))
        if not event:continue
        file=ROOT/source['evidence_file'];text=file.read_text(encoding='utf-8')
        table=[]
        for line in text.splitlines():
            if line.startswith('|'):
                table.append([c.strip() for c in line.strip().strip('|').split('|')])
            elif table:break
        header=table[0] if table else []
        lookups={}
        for cells in table[2:]:
            if cells:lookups[cells[0]]=dict(zip(header,cells))
        metric_labels=({'CPI_HEADLINE_YOY':'Year over Year','CPI_CORE_YOY':'Core CPI - Y/Y'} if event['event_type']=='CPI' else {'RETAIL_VOLUME_MOM':'Month over Month','RETAIL_VOLUME_YOY':'Year over Year'})
        for metric,label in metric_labels.items():
            data=lookups.get(label,{})
            row=base_row(event,metric,'CME_ECONODAY_ARCHIVE',source['source_url']);value=numeric(data.get('Consensus',''))
            row.update(consensus_value=value,consensus_definition_verified=bool(value),forecast_kind='ECONODAY_CONSENSUS',published_at='',retrieved_at=source['retrieved_at'],confidence='MEDIUM_ARCHIVE_ONLY' if value else 'NONE',verification_status='PIT_UNVERIFIED_ARCHIVE' if value else 'ARCHIVE_NO_CONSENSUS',source_hash=sha(file.read_bytes()),evidence_file=source['evidence_file'],source_actual_value=numeric(data.get('Actual','')),source_previous_value=numeric(data.get('Previous','')),source_consensus_range=data.get('Consensus Range',''),failure_reason='Archive exposes no pre-release snapshot/published-at/version timestamp' if value else 'Historical table contains no consensus value',notes='The provider labels Market Consensus Before Announcement, but present-day archive retrieval does not independently prove the value/version existed before release.')
            rows.append(row)
    return rows

def validate_cme_identity(rows):
    source=ROOT/'ons_first_release.csv'
    if not source.exists():return []
    ons={(r['event_id'],r['metric']):r for r in read_csv(source)};out=[]
    for r in rows:
        if r['source']!='CME_ECONODAY_ARCHIVE':continue
        counterpart=ons.get((r['event_id'],r['metric']),{});value=counterpart.get('actual_value','')
        text=(ROOT/r['evidence_file']).read_text(encoding='utf-8')
        out.append(dict(event_id=r['event_id'],metric=r['metric'],reference_month=r['reference_month'],source_url=r['source_url'],cme_actual=r['source_actual_value'],ons_dated_actual=value,actual_matches=bool(r['source_actual_value'] and value and float(r['source_actual_value'])==float(value)),source_month_found_in_narrative=datetime.strptime(r['reference_month'],'%Y-%m').strftime('%B').lower() in text.lower(),source_year_found_in_narrative=r['reference_month'][:4] in text,mapping_note='Month narrative and paired headline/core or MoM/YoY actual crosschecked against ONS; missing explicit year remains inferred from provider event sequence. This does not verify PIT.'))
    if out:
        with (ROOT/'consensus_cme_validation.csv').open('w',encoding='utf-8-sig',newline='') as f:
            w=csv.DictWriter(f,fieldnames=list(out[0]));w.writeheader();w.writerows(out)
    return out

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--collect',action='store_true');ap.add_argument('--collect-articles',action='store_true');args=ap.parse_args()
    if args.collect:collect_kaohoon()
    if args.collect_articles:collect_articles()
    events=read_csv(ROOT/'events_48.csv');assert len(events)==48 and len({e['event_id'] for e in events})==48
    rows=cme_rows(events)+kaohoon_rows(events)
    extra=ROOT/'consensus_article_sources.json'
    if extra.exists():rows.extend(json.loads(extra.read_text(encoding='utf-8')))
    rows.sort(key=lambda r:(r['release_time_utc'],r['metric'],r['source'],r['source_url']))
    write_csv(ROOT/'consensus_pit.csv',rows)
    cme_identity=validate_cme_identity(rows)
    searches={}
    for file in RAW.glob('article_search_batch*.json'):
        for search in json.loads(file.read_text(encoding='utf-8')):
            searches[search['event_id']]={k:search[k] for k in ('event_id','query_count','num_results_requested','retrieved_at')}
            searches[search['event_id']].update(evidence_file=str(file.relative_to(ROOT)).replace('\\','/'),sha256=sha(file.read_bytes()),response_is_error=bool(search['result'].get('isError')))
    (ROOT/'consensus_search_audit.json').write_text(json.dumps(list(searches.values()),indent=2),encoding='utf-8')
    audit=[]
    for event in events:
        subset=[r for r in rows if r['event_id']==event['event_id']]
        numeric_rows=[r for r in subset if r.get('consensus_value') not in ('',None)]
        pre=[r for r in numeric_rows if r.get('pre_release_verified')]
        good=[r for r in pre if r.get('consensus_definition_verified')]
        audit.append(dict(event_id=event['event_id'],event_type=event['event_type'],reference_month=event['reference_month'],cme_archive_found=any(r['source']=='CME_ECONODAY_ARCHIVE' for r in subset),article_search_executed=event['event_id'] in searches,article_search_results_requested=searches.get(event['event_id'],{}).get('num_results_requested',0),numeric_expectation_rows=len(numeric_rows),dated_pre_release_rows=len(pre),explicit_consensus_rows=len(good),final_pre_release_snapshot_verified=False,status='DATED_CONSENSUS_RECOVERED_FINAL_SNAPSHOT_MISSING' if good else 'DATED_EXPECTATION_ONLY' if pre else 'ARCHIVE_ONLY',missing_reason='No verified final pre-release snapshot or immutable version. '+('No explicit pre-release consensus source recovered.' if not good else ''),additional_path='Licensed survey-vintage archive with provider timestamps; retrieve historical forecast update sequence and receipt latency.'))
    with (ROOT/'consensus_event_audit.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(audit[0]));w.writeheader();w.writerows(audit)
    summary={'generated_at':now(),'events_investigated':48,'rows':len(rows),'events_with_any_numeric_expectation':len({r['event_id'] for r in rows if r.get('consensus_value')!='' and r.get('consensus_value') is not None}),'events_with_dated_pre_release_expectation':len({r['event_id'] for r in rows if r.get('pre_release_verified')}),'events_with_verified_pre_release_consensus':len({r['event_id'] for r in rows if r.get('pre_release_verified') and r.get('consensus_definition_verified')}),'status_counts':dict(Counter(r.get('verification_status') for r in rows)),'paid_api_credentials_used':False,'nh_calls':0,'raw_data_location':'_private/consensus_sources (gitignored)','limitations':['Publisher timestamps are not immutable third-party archives.','A weekly expectation is not necessarily the final consensus immediately before release.','CME present-day archive values lack an as-of version stamp.','Kaohoon Consensus /Forecast does not identify an economist survey or provider.']}
    summary.update(individual_event_searches_executed=len(searches),individual_event_search_results_requested=sum(x['num_results_requested'] for x in searches.values()),cme_archived_events_retrieved=len({r['event_id'] for r in rows if r['source']=='CME_ECONODAY_ARCHIVE'}),cme_actual_cells_checked=len(cme_identity),cme_actual_cells_matching_ons=sum(r['actual_matches'] for r in cme_identity),final_pre_release_snapshots_verified=0)
    (ROOT/'consensus_recovery_summary.json').write_text(json.dumps(summary,indent=2),encoding='utf-8');print(json.dumps(summary,indent=2))

if __name__=='__main__':main()
