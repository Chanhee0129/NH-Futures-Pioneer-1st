"""Official US macro RSS + underlying page verification; failures remain incomplete.

This is a minimum macro monitor, not complete coverage of every US index constituent.
It uses the domestic PIT/version store, without the Samsung timezone exception.
"""
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import hashlib
import html
import threading
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET
from collections import deque
from week04.llm_decision.evidence_builder import EvidenceBuilder, download, extract_text
from week04.llm_decision.sources import snapshot_after_polls, publish_snapshot

ASSET = 'US_INDEX_SPREAD'
SOURCES = (
    ('FED_PRESS','https://www.federalreserve.gov/feeds/press_all.xml','www.federalreserve.gov'),
    ('BLS_INDICATORS','https://www.bls.gov/feed/bls_latest.rss','www.bls.gov'),
)


class USMacroCollector:
    def __init__(self, logger, destination, *, fetch=download, clock=None):
        self.log=logger;self.builder=EvidenceBuilder(logger);self.destination=destination
        self.fetch=fetch;self.clock=clock or (lambda:datetime.now(timezone.utc))
        self.last=None;self.results=[];self._stop=threading.Event();self._thread=None
        self._snapshots=deque(maxlen=10);self._lock=threading.Lock()

    def poll_once(self):
        results=[]
        for source,url,host in SOURCES:
            status='COMPLETE';ids=[];quarantined=0
            try:
                raw,_=self.fetch(url);root=ET.fromstring(raw)
                if root.tag!='rss' or root.find('channel') is None:
                    raise ValueError('expected_rss_channel')
                for item in root.findall('./channel/item'):
                    try:
                        title=html.unescape(item.findtext('title','')).strip()
                        link=item.findtext('link','').strip()
                        published=parsedate_to_datetime(item.findtext('pubDate',''))
                        if not title or published.tzinfo is None or published>self.clock():
                            raise ValueError('publication_unverified_or_future')
                        parts=urlsplit(link)
                        if parts.scheme!='https' or parts.hostname!=host or parts.username or parts.password:
                            raise ValueError('nonofficial_document')
                        # Old background is outside this explicitly documented monitoring window.
                        if published<self.clock()-timedelta(days=30):continue
                        body,mime=self.fetch(link);text=extract_text(body,mime)
                        normalize=lambda s:' '.join(html.unescape(s).split()).casefold()
                        if normalize(title) not in normalize(text):
                            raise ValueError('official_title_mismatch')
                        from bs4 import BeautifulSoup
                        description=BeautifulSoup(item.findtext('description',''),'html.parser').get_text(' ',strip=True)
                        excerpt=title+'\n'+description[:1500]
                        evidence=self.builder.ingest(event_id=link,source=source,document_type='NEWS',
                            published_at=published,source_reference=link,text=excerpt,relevant_facts=[title],
                            verified=True,verification_reference=url+';official_body_title_match;RSS_excerpt_only',
                            asset_id=ASSET,raw_hash=hashlib.sha256(ET.tostring(item)+body).hexdigest())
                        ids.append(evidence.evidence_id)
                    except Exception as exc:
                        quarantined+=1;status='PARTIAL'
                        self.log.write('live_item_quarantined',{'source':source,'error_type':type(exc).__name__})
                result={'source':source,'asset_id':ASSET,'required':True,'status':status,
                        'checked_at':self.clock().isoformat(),'evidence_ids':ids,'quarantined_items':quarantined}
            except Exception as exc:
                result={'source':source,'asset_id':ASSET,'required':True,'status':'FAILED','evidence_ids':ids,
                        'checked_at':self.clock().isoformat(),'error_type':type(exc).__name__}
                if isinstance(getattr(exc,'code',None),int):result['http_status']=exc.code
            results.append(result);self.log.write('source_poll',result)
        now=self.clock()
        snapshot=snapshot_after_polls(self.builder,now,now,results,asset_id=ASSET)
        publish_snapshot(snapshot,self.destination)
        with self._lock:
            self.last=snapshot;self.results=results;self._snapshots.append(snapshot)
        return snapshot

    def select_snapshot(self, candidate_at):
        with self._lock:
            candidates=[s for s in self._snapshots if 0<=(candidate_at-s.asof).total_seconds()<=120]
        return candidates[-1] if candidates else None

    def start(self):
        if self._thread is not None:raise ValueError('collector_already_started')
        def run():
            while not self._stop.wait(60):
                try:self.poll_once()
                except Exception as exc:self.log.write('collector_error',{'error_type':type(exc).__name__})
        self._thread=threading.Thread(target=run,name='overseas-macro',daemon=True);self._thread.start()

    def close(self):
        self._stop.set()
        if self._thread:self._thread.join(timeout=35)
        return self._thread is None or not self._thread.is_alive()

    def summary(self):
        return {'coverage':self.last.coverage if self.last else 'INCOMPLETE','sources':self.results,
                'evidence_count':len(self.last.evidence) if self.last else 0,
                'coverage_scope':'official_US_macro_last_30_days;index_constituent_news_not_exhaustive'}
