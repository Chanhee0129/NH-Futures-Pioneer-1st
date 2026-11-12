"""Official US macro RSS + underlying page verification; failures remain incomplete.

This is a minimum macro monitor, not complete coverage of every US index constituent.
It uses the domestic PIT/version store, without the Samsung timezone exception.
"""
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime, format_datetime
import hashlib
import html
import threading
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET
from collections import deque
from week04.trading.llm_decision.evidence_builder import EvidenceBuilder, download, extract_text
from week04.trading.llm_decision.sources import snapshot_after_polls, publish_snapshot

ASSET = 'US_INDEX_SPREAD'
SOURCES = (
    ('FED_PRESS','https://www.federalreserve.gov/feeds/press_all.xml','www.federalreserve.gov'),
    ('BLS_INDICATORS','https://www.bls.gov/feed/bls_latest.rss','www.bls.gov'),
)


def feed_items(root):
    if root.tag=='rss' and root.find('channel') is not None:
        return root.findall('./channel/item')
    # Bank of Canada's official feed is RSS 1.0/RDF with an explicit dc:date.
    if root.tag=='{http://www.w3.org/1999/02/22-rdf-syntax-ns#}RDF':
        ns={'rss':'http://purl.org/rss/1.0/','dc':'http://purl.org/dc/elements/1.1/'}
        if root.find('rss:channel',ns) is None:raise ValueError('missing_rdf_channel')
        out=[]
        for raw in root.findall('rss:item',ns):
            item=ET.Element('item')
            for key in ('title','link','description'):
                ET.SubElement(item,key).text=raw.findtext('rss:'+key,'',ns)
            date=raw.findtext('dc:date','',ns)
            # Invalid per-item time stays a per-item quarantine, not a feed-wide failure.
            try:
                at=datetime.fromisoformat(date.replace('Z','+00:00'))
                date=format_datetime(at) if at.tzinfo else ''
            except ValueError:date=''
            ET.SubElement(item,'pubDate').text=date
            out.append(item)
        return out
    raise ValueError('expected_official_rss_channel')


class USMacroCollector:
    def __init__(self, logger, destination, *, fetch=download, clock=None, sources=None, asset_id=ASSET):
        self.log=logger;self.builder=EvidenceBuilder(logger);self.destination=destination
        self.fetch=fetch;self.clock=clock or (lambda:datetime.now(timezone.utc))
        self.last=None;self.results=[];self._stop=threading.Event();self._thread=None
        self._snapshots=deque(maxlen=10);self._lock=threading.Lock()
        self.sources=SOURCES if sources is None else tuple(sources)
        self.asset_id=asset_id

    def poll_once(self):
        results=[]
        for source,url,host in self.sources:
            status='COMPLETE';ids=[];quarantined=0
            try:
                raw,_=self.fetch(url);root=ET.fromstring(raw)
                for item in feed_items(root):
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
                        from bs4 import BeautifulSoup
                        speech_text=None
                        if source=='FED_SPEECHES' and host=='www.federalreserve.gov':
                            # The official feed prepends the speaker surname, while
                            # the official article h3 contains only the speech title.
                            # Verify BOTH instead of weakening generic title checks.
                            import re
                            from zoneinfo import ZoneInfo
                            speaker,separator,heading=title.partition(', ')
                            soup=BeautifulSoup(body,'html.parser')
                            matches=[h for h in soup.find_all('h3') if normalize(h.get_text(' ',strip=True))==normalize(heading)]
                            expected_date=published.astimezone(ZoneInfo('America/New_York')).strftime('%B %d, %Y').replace(' 0',' ')
                            if (not separator or not re.fullmatch('[A-Za-z]+',speaker) or len(matches)!=1 or
                                not parts.path.startswith('/newsevents/speech/'+speaker.lower()) or
                                normalize(speaker) not in normalize(text) or normalize(expected_date) not in normalize(text)):
                                raise ValueError('official_speech_identity_or_date_mismatch')
                            article=soup.select_one('#article')
                            if article is None:raise ValueError('official_speech_body_missing')
                            speech_text=article.get_text(' ',strip=True)[:8000]
                        elif normalize(title) not in normalize(text):
                            raise ValueError('official_title_mismatch')
                        description=BeautifulSoup(item.findtext('description',''),'html.parser').get_text(' ',strip=True)
                        excerpt=title+'\n'+(speech_text if speech_text is not None else description[:1500])
                        # Semantic evidence versions exclude changing site scripts;
                        # preserve the raw fetch checksum separately for audit.
                        self.log.write('official_document_fetch',{'source':source,'source_reference':link,
                            'collected_at':self.clock().isoformat(),'raw_hash':hashlib.sha256(ET.tostring(item)+body).hexdigest()})
                        evidence=self.builder.ingest(event_id=link,source=source,document_type='NEWS',
                            published_at=published,source_reference=link,text=excerpt,relevant_facts=[title],
                            verified=True,verification_reference=url+(';official_speaker_heading_date_and_body' if speech_text is not None else ';official_body_title_match;RSS_excerpt_only'),
                            asset_id=self.asset_id,raw_hash=hashlib.sha256(excerpt.encode()).hexdigest())
                        ids.append(evidence.evidence_id)
                    except Exception as exc:
                        quarantined+=1;status='PARTIAL'
                        self.log.write('live_item_quarantined',{'source':source,'error_type':type(exc).__name__})
                result={'source':source,'asset_id':self.asset_id,'required':True,'status':status,
                        'checked_at':self.clock().isoformat(),'evidence_ids':ids,'quarantined_items':quarantined}
            except Exception as exc:
                result={'source':source,'asset_id':self.asset_id,'required':True,'status':'FAILED','evidence_ids':ids,
                        'checked_at':self.clock().isoformat(),'error_type':type(exc).__name__}
                if isinstance(getattr(exc,'code',None),int):result['http_status']=exc.code
            results.append(result);self.log.write('source_poll',result)
        now=self.clock()
        snapshot=snapshot_after_polls(self.builder,now,now,results,asset_id=self.asset_id)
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
