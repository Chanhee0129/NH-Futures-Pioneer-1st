"""Event-specific US macro policy. A calendar proves a schedule, not a release.

FRED is an official alternative for release SCHEDULES only. BLS API observations
never substitute for verified publication text. Due releases missing verified
documents block entry. All monitoring snapshots expire after 120 seconds.
"""
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
import hashlib
import json
import re
import threading
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from week03.archive.src.common import stamp
from week03.run import atomic_json
from week04.trading.llm_decision.decision_schema import EvidenceSnapshot, MaterialEvent
from week04.trading.llm_decision.sources import publish_snapshot
from .event_policy import official_download
from .evidence import USMacroCollector

ASSET='US_RUSSELL_DOW_SPREAD'
ET=ZoneInfo('America/New_York')
CT=ZoneInfo('America/Chicago')
RELEASES={10:('CPI','Consumer Price Index'),46:('PPI','Producer Price Index'),
          50:('EMPLOYMENT','Employment Situation'),53:('GDP','Gross Domestic Product'),
          54:('PCE','Personal Income and Outlays'),180:('CLAIMS','Unemployment Insurance Weekly Claims Report'),
          9:('RETAIL','Advance Monthly Sales for Retail and Food Services')}
STATES={'SCHEDULED','RELEASED_VERIFIED','RELEASED_MISSING','NO_RELEVANT_RELEASE','SOURCE_UNAVAILABLE','UNKNOWN'}
FED_URL='https://www.federalreserve.gov/newsevents/calendar.htm'


def fred_schedule(raw,rid,year,month):
    soup=BeautifulSoup(raw,'html.parser');text=soup.get_text(' ',strip=True)
    if 'All times are US Central Time.' not in text:raise ValueError('FRED_TIMEZONE_UNKNOWN')
    form=soup.find('input',id='rc-vs')
    if not form or form.get('value')!=f'{year:04}-{month:02}-01':raise ValueError('FRED_RANGE_MISMATCH')
    count=re.search(r'Releases\s+(\d+)\s*-\s*(\d+)\s+of\s+(\d+)',text)
    if count is None:raise ValueError('FRED_COVERAGE_UNVERIFIED')
    if int(count[1])!=1 or int(count[2])!=int(count[3]):raise ValueError('FRED_TRUNCATED_CALENDAR')
    links=soup.find_all('a',href='/release?rid='+str(rid))
    if len(links)!=int(count[3]):raise ValueError('FRED_COUNT_MISMATCH')
    out=[]
    for link in links:
        tr=link.find_parent('tr');heading=tr.find_previous_sibling('tr')
        while heading and not heading.find('td',colspan='2'):heading=heading.find_previous_sibling('tr')
        if heading is None:raise ValueError('FRED_DATE_MISSING')
        label=heading.find('span')
        if label is None:raise ValueError('FRED_DATE_LABEL_MISSING')
        day=datetime.strptime(label.get_text(' ',strip=True),'%A %B %d, %Y').date()
        wall=tr.find('td').get_text(' ',strip=True)
        try:at=datetime.combine(day,datetime.strptime(wall,'%I:%M %p').time(),CT)
        except ValueError:at=None  # N/A is not midnight and not proof of release.
        out.append({'event_type':RELEASES[rid][0],'title':link.get_text(' ',strip=True),
                    'scheduled_at':at.isoformat() if at else None,'scheduled_date':day.isoformat(),
                    'release_reference':'https://fred.stlouisfed.org/release?rid='+str(rid),
                    'time_basis':'official_FRED_schedule_US_Central; not FRED data availability'})
    return out


def fed_schedule(raw,year,month):
    soup=BeautifulSoup(raw,'html.parser');article=soup.select_one('#article.cal-nojs')
    if article is None or datetime(year,month,1).strftime('%B %Y') not in article.get_text(' ',strip=True):
        raise ValueError('FED_CALENDAR_SCHEMA')
    out=[]
    for row in article.select('.panel-body > .row'):
        when,body,days=(row.select_one('.col-xs-'+n) for n in ('2','7','3'))
        if any(x is None for x in (when,body,days)):raise ValueError('FED_EVENT_SCHEMA')
        title=body.get_text(' ',strip=True)
        # Predeclared pair-relevant subset. Routine daily reference tables and
        # holidays are not all economic events requiring document verification.
        if not any(k in title for k in ('Speech','Discussion','Testimony','FOMC','Beige Book','G.17','H.4.1','SLOOS')):continue
        wall=when.get_text(' ',strip=True).replace('a.m.','AM').replace('p.m.','PM')
        for day in re.findall(r'\b\d{1,2}\b',days.get_text(' ',strip=True)):
            try:at=datetime.combine(datetime(year,month,int(day)).date(),datetime.strptime(wall,'%I:%M %p').time(),ET)
            except ValueError:at=None
            out.append({'event_type':'FED_EVENT','title':title,'scheduled_at':at.isoformat() if at else None,
                        'scheduled_date':datetime(year,month,int(day)).date().isoformat(),
                        'release_reference':None,'time_basis':'Federal Reserve calendar; US Eastern'})
    if not out:raise ValueError('EMPTY_FED_CALENDAR')
    return out


def event_state(event,now,documents=()):
    if event.get('source_status')!='VERIFIED':return 'SOURCE_UNAVAILABLE',[]
    scheduled=event.get('scheduled_at')
    if scheduled is None:return 'UNKNOWN',[]
    at=stamp(scheduled)
    if at>now:return 'SCHEDULED',[]
    # Match the actual publisher, event title/person and publication DATE. No
    # FRED time/date alone, historical API value or a generic macro story suffices.
    matching=[]
    for d in documents:
        if not d.verified or max(d.published_at,d.first_seen_at)>now:continue
        title=event['title'].casefold();facts=' '.join(d.relevant_facts).casefold()
        day=d.published_at.astimezone(ET).date()
        if day!=at.astimezone(ET).date() or not at<=d.published_at<at+timedelta(hours=1):continue
        if event['event_type']=='FED_EVENT':
            person=next((s for s in ('waller','bowman','barr','jefferson','powell','cook','miran') if s in title),None)
            match=d.source=='FED_SPEECHES' and person is not None and person in (facts+' '+d.source_reference.casefold())
            if 'FOMC' in event['title']:match=d.source=='FED_PRESS' and 'fomc' in facts
        else:
            match=d.source=='BLS_INDICATORS' and any(term in facts for term in {
                'CPI':('consumer price index',),'PPI':('producer price',),'EMPLOYMENT':('employment situation',)
            }.get(event['event_type'],()))
        if match:matching.append(d.evidence_id)
    return ('RELEASED_VERIFIED',matching) if matching else ('RELEASED_MISSING',[])


class StrategyEvents:
    def __init__(self,logger,destination,*,fetch=official_download,clock=None):
        self.log=logger;self.destination=Path(destination);self.fetch=fetch
        self.clock=clock or (lambda:datetime.now(timezone.utc));self.results=[];self.snapshots=deque(maxlen=10)
        self.lock=threading.Lock();self.versions={};self._stop=threading.Event();self._thread=None
        versions_path=self.destination.with_name('calendar_versions.json')
        if versions_path.exists():self.versions=json.loads(versions_path.read_text(encoding='utf-8'))
        self.collector=USMacroCollector(logger,self.destination.with_name('news.latest.json'),fetch=fetch,clock=self.clock,
            asset_id=ASSET,sources=(('FED_PRESS','https://www.federalreserve.gov/feeds/press_all.xml','www.federalreserve.gov'),
                ('FED_SPEECHES','https://www.federalreserve.gov/feeds/speeches.xml','www.federalreserve.gov'),
                ('BLS_INDICATORS','https://www.bls.gov/feed/bls_latest.rss','www.bls.gov')))

    def _record(self,source,url,raw,events):
        now=self.clock();sha=hashlib.sha256(json.dumps(events,sort_keys=True).encode()).hexdigest();prior=self.versions.get(source)
        version=prior['document_version'] if prior and prior['content_hash']==sha else (prior['document_version']+1 if prior else 1)
        seen=prior['first_seen_at'] if prior and prior['content_hash']==sha else now.isoformat()
        r={'source_id':source,'source_reference':url,'content_hash':sha,'first_seen_at':seen,
           'verified_at':now.isoformat(),'document_version':version,'published_at':None,
           'publication_basis':'schedule publisher publication instant UNKNOWN; collected availability is known',
           'source_status':'VERIFIED','events':events}
        self.versions[source]=r
        self.log.write('calendar_fetch',{'source_id':source,'raw_hash':hashlib.sha256(raw).hexdigest(),
            'semantic_hash':sha,'verified_at':now.isoformat(),'document_version':version})
        atomic_json(self.destination.with_name('calendar_versions.json'),self.versions)
        return r

    def poll_once(self):
        now=self.clock();day=now.astimezone(ET).date();records=[]
        # Revalidate calendar coverage every poll. The same version retains first_seen.
        for rid in RELEASES:
            source='FRED_'+RELEASES[rid][0]
            url=f'https://fred.stlouisfed.org/releases/calendar?rid={rid}&y={day.year}&m={day.month}'
            try:
                raw,_=self.fetch(url);events=fred_schedule(raw,rid,day.year,day.month)
                records.append(self._record(source,url,raw,events))
            except Exception as exc:
                records.append({'source_id':source,'source_reference':url,'source_status':'SOURCE_UNAVAILABLE',
                    'error_type':type(exc).__name__,'http_status':getattr(exc,'code',None),'events':[]})
        try:
            raw,_=self.fetch(FED_URL);soup=BeautifulSoup(raw,'html.parser')
            link=soup.find('a',string=datetime(day.year,day.month,1).strftime('%B %Y'))
            if not link:raise ValueError('FED_MONTH_LINK_MISSING')
            url=urljoin(FED_URL,link['href'])
            if not url.startswith('https://www.federalreserve.gov/newsevents/'):raise ValueError('FED_LINK_IDENTITY')
            raw,_=self.fetch(url);records.append(self._record('FED_CALENDAR',url,raw,fed_schedule(raw,day.year,day.month)))
        except Exception as exc:records.append({'source_id':'FED_CALENDAR','source_status':'SOURCE_UNAVAILABLE','events':[],
                                                'error_type':type(exc).__name__})
        news=self.collector.poll_once();cutoff=self.clock();events=[];material=[];missing=[]
        for record in records:
            if record['source_status']!='VERIFIED':missing.append(record['source_id']);continue
            if not 0<=(cutoff-stamp(record['verified_at'])).total_seconds()<=120:
                missing.append(record['source_id']+':STALE');continue
            relevant=[e for e in record['events'] if datetime.fromisoformat(e['scheduled_date']).date()==day]
            if not relevant:
                events.append({**{k:v for k,v in record.items() if k!='events'},'state':'NO_RELEVANT_RELEASE',
                    'event_id':record['source_id']+':'+day.isoformat(),'snapshot_cutoff':cutoff.isoformat(),
                    'relevance':'verified calendar has no scheduled release today within declared event family'})
            for e in relevant:
                eid=record['source_id']+':'+e['scheduled_date']+':'+hashlib.sha256(e['title'].encode()).hexdigest()[:16]
                item={**e,**{k:v for k,v in record.items() if k!='events'},'event_id':eid}
                state,ids=event_state(item,cutoff,news.evidence)
                item.update(state=state,evidence_ids=ids,snapshot_cutoff=cutoff.isoformat(),
                            relevance='US small versus large equity; rates, growth, funding and risk repricing')
                events.append(item)
                if state in ('RELEASED_MISSING','UNKNOWN','SOURCE_UNAVAILABLE'):missing.append(eid)
                if e['scheduled_at']:
                    # Existing MaterialEvent insists evidence and event IDs match.
                    # Verified documents remain separately in the evidence array;
                    # only unresolved/scheduled events need this gating contract.
                    if state!='RELEASED_VERIFIED':
                        material.append(MaterialEvent(asset_id=ASSET,event_id=eid,expected_at=stamp(e['scheduled_at']),
                            observed_at=stamp(record['first_seen_at']) if state=='SCHEDULED' else cutoff,
                            required=True,status=state if state in ('SCHEDULED','RELEASED_MISSING') else 'PARSE_FAILED',
                            evidence_ids=[],source_reference=record['source_reference']))
        # Failure of an unscheduled Fed monitor is never hidden by calendar caches.
        for r in self.collector.results:
            if r['source'] in ('FED_PRESS','FED_SPEECHES') and (r['status']!='COMPLETE' or
                    not 0<=(cutoff-stamp(r['checked_at'])).total_seconds()<=120):missing.append(r['source'])
        # BLS RSS is a release collector. Its failure is recorded explicitly; it
        # blocks any due CPI/PPI/jobs release. Verified not-yet-due schedules do not
        # imply the nonexistent release should already have been downloaded.
        snapshot=EvidenceSnapshot(asset_id=ASSET,asof=cutoff,knowledge_cutoff=cutoff,evidence=news.evidence,
            events=material,coverage='INCOMPLETE' if missing else 'COMPLETE',missing_sources=sorted(set(missing)))
        audit={'asof':cutoff.isoformat(),'coverage':snapshot.coverage,'events':events,'sources':records,
               'news_sources':self.collector.results,'missing_sources':snapshot.missing_sources,
               'scope':'FRED CPI/PPI/jobs/GDP/PCE/claims/retail + Fed calendar/press/speeches; no exhaustive constituent coverage'}
        publish_snapshot(snapshot,self.destination);atomic_json(self.destination.with_name('event_states.json'),audit)
        self.log.write('event_states',audit)
        with self.lock:self.snapshots.append(snapshot);self.results=audit
        return snapshot

    def select_snapshot(self,at):
        with self.lock:available=[s for s in self.snapshots if 0<=(at-s.asof).total_seconds()<=120]
        if not available:return None
        s=available[-1]
        # A cached SCHEDULED state cannot outlive the release time.
        if any(e.status=='SCHEDULED' and e.expected_at<=at for e in s.events):return None
        return s

    def start(self):
        def worker():
            while not self._stop.wait(60):
                try:self.poll_once()
                except Exception as exc:self.log.write('collector_error',{'error_type':type(exc).__name__})
        self._thread=threading.Thread(target=worker,daemon=True);self._thread.start()

    def close(self):
        self._stop.set()
        if self._thread:self._thread.join(35)
        return self._thread is None or not self._thread.is_alive()

    def summary(self):return self.results


if __name__=='__main__':
    import argparse
    from week04.trading.llm_decision.decision_logger import DecisionLogger
    p=argparse.ArgumentParser();p.add_argument('--out',required=True);a=p.parse_args()
    out=Path(a.out);out.mkdir(parents=True,exist_ok=False);log=DecisionLogger(out/'store')
    collector=StrategyEvents(log,out/'evidence.latest.json');collector.poll_once()
    print(json.dumps({k:v for k,v in collector.summary().items() if k not in ('sources',)},default=str,indent=2))
    log.close()
