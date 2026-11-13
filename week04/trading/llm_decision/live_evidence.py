"""Bounded public-source collection; source coverage is never market-wide coverage.

The default RSS URL is linked by https://news.samsung.com/kr/ (Press Tools).
DART is deliberately not guessed: an independently checked company RSS may be
supplied as a SourceSpec. No model, brokerage, API key or subscription is used.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import hashlib
import json
import re
import threading
import time
from types import SimpleNamespace
from urllib import error, parse, request
import xml.etree.ElementTree as ET

from week04.trading.riskcollector.llm import NoRedirect
from .decision_logger import digest, instant
from .decision_schema import EvidenceSnapshot
from .evidence_builder import EvidenceBuilder
from .sources import poll_rss, publish_snapshot, snapshot_after_polls

ASSET_ID = 'SAMSUNG_ELECTRONICS'
KST = timezone(timedelta(hours=9))
FRESHNESS_SECONDS = 120
_COMPANY = re.compile(
    r'(?<![A-Za-z0-9가-힣])삼성전자(?=$|[^A-Za-z0-9가-힣]|'
    r'(?:는|가|의|를|에|와|로|에서|에게|에도|에서도)(?=$|[^A-Za-z0-9가-힣]))'
    r'|(?<![A-Za-z])Samsung\s+Electronics(?![A-Za-z])', re.I)


@dataclass(frozen=True)
class SourceSpec:
    name: str
    url: str
    document_type: str = 'NEWS'
    allowed_hosts: tuple[str, ...] = ('news.samsung.com',)
    scope: str = '삼성전자 공식 뉴스룸 한국어 RSS에 포함된 최근 72시간 기사와 해당 원문'
    required: bool = True


DEFAULT_SOURCES = (SourceSpec('SAMSUNG_NEWSROOM_KR', 'https://news.samsung.com/kr/feed/rss'),)


def _aware(value):
    result = instant(value) if isinstance(value, str) else value
    if not isinstance(result, datetime) or result.tzinfo is None:
        raise ValueError('An aware collection timestamp is required')
    return result.astimezone(timezone.utc)


def _company(text):
    return bool(_COMPANY.search(text))


def _url(url, source):
    parts = parse.urlsplit(url)
    if (parts.scheme != 'https' or parts.hostname not in source.allowed_hosts
            or parts.username or parts.password or parts.port not in (None, 443)):
        raise ValueError('source_url_not_allowed')
    return parse.urlunsplit((parts.scheme, parts.netloc,
        parse.quote(parse.unquote(parts.path), safe='/:@-._~'),
        parse.quote(parse.unquote(parts.query), safe='=&/:@-._~'), ''))


def _plain(value):
    from bs4 import BeautifulSoup
    return BeautifulSoup(value, 'html.parser').get_text(' ', strip=True)


def _newsroom_publication(soup, header, item, source):
    """Reconcile only the verified official feed's exact UTC/KST label collision."""
    def declared(value):
        try:
            result = datetime.fromisoformat(value.strip().replace('Z', '+00:00'))
        except (ValueError, AttributeError, TypeError):
            raise ValueError('article_publication_time_unverified') from None
        if result.tzinfo is None or result.utcoffset() is None:
            raise ValueError('article_publication_time_unverified')
        return result

    dates = header.select('.single_atc_box > p.single-date')
    if len(dates) != 1:
        raise ValueError('article_publication_date_unverified')
    metadata = soup.find_all('meta', attrs={'name': 'date'})
    if len(metadata) != 1:
        raise ValueError('article_publication_time_unverified')
    html_time = declared(metadata[0].get('content'))
    display_date = dates[0].get_text(' ', strip=True)
    if display_date != html_time.strftime('%Y/%m/%d'):
        raise ValueError('article_publication_date_unverified')

    # 같은 기사에 있는 다른 명시적 발행 시각도 일치해야 한다.
    for node in soup.find_all('meta', attrs={'property': 'article:published_time'}):
        if declared(node.get('content')) != html_time:
            raise ValueError('article_publication_time_mismatch')
    linked_data = soup.find_all('script', type='application/ld+json')
    article_times = []
    for script in linked_data:
        try:
            pending = [json.loads(script.string or script.get_text())]
        except (ValueError, TypeError):
            raise ValueError('article_publication_time_unverified') from None
        inspected = 0
        while pending:
            node = pending.pop()
            inspected += 1
            if inspected > 500:
                raise ValueError('article_publication_time_unverified')
            if isinstance(node, list):
                pending.extend(node)
            elif isinstance(node, dict):
                if '@graph' in node:
                    pending.append(node['@graph'])
                kinds = node.get('@type', [])
                kinds = [kinds] if isinstance(kinds, str) else kinds
                if not isinstance(kinds, list) or not {'Article', 'NewsArticle'}.intersection(kinds):
                    continue
                document_url = node.get('url', node.get('mainEntityOfPage'))
                if isinstance(document_url, dict):
                    document_url = document_url.get('@id')
                if (not isinstance(document_url, str) or
                        _url(document_url, source) != _url(item['source_reference'], source)):
                    continue
                article_times.append(declared(node.get('datePublished')))
    if linked_data and (len(article_times) != 1 or article_times[0] != html_time):
        raise ValueError('article_publication_time_mismatch')

    rss_time = item['published_at']
    difference = (rss_time - html_time).total_seconds()
    conflict = difference != 0
    feed = parse.urlsplit(source.url)
    document = parse.urlsplit(item['source_reference'])
    if conflict and not (source.name == 'SAMSUNG_NEWSROOM_KR'
                         and source.document_type == 'NEWS'
                         and feed.scheme == document.scheme == 'https'
                         and feed.hostname == 'news.samsung.com'
                         and document.hostname == 'news.samsung.com'
                         and document.path.startswith('/kr/')
                         and feed.path.rstrip('/') in ('/kr/feed', '/kr/feed/rss')
                         and not feed.query
                         and rss_time.utcoffset() == timedelta(0)
                         and html_time.utcoffset() == timedelta(hours=9)
                         and rss_time.replace(tzinfo=None) == html_time.replace(tzinfo=None)
                         and difference == 9 * 60 * 60):
        raise ValueError('article_publication_time_mismatch')
    return ('rss_timezone_collision_verified' if conflict else
            'official_rss_and_html_timestamp'), {
        'rss_published_at': rss_time.isoformat(), 'html_published_at': html_time.isoformat(),
        'html_display_date': display_date, 'publication_time_conflict': conflict,
        'time_difference_seconds': difference,
        'published_at_basis': 'verified_official_html' if conflict else 'rss_html_agree',
    }


class _Discovery:
    """RSS snippets remain discovery records, not verified document revisions."""
    def __init__(self, builder):
        self.log, self.store = builder.log, builder.store
        self.items = []

    def ingest(self, **item):
        if item.get('verified') is not False:
            raise ValueError('Discovery cannot certify a document')
        self.items.append(item)
        return SimpleNamespace(evidence_id='discovery_' + hashlib.sha256(
            item['source_reference'].encode()).hexdigest()[:24])


class LiveEvidenceCollector:
    """Poll once before start(), then refresh in a stoppable background worker.

    select_snapshot returns the latest available snapshot at/before the candidate,
    including INCOMPLETE snapshots. It never falls back past a failed collection.
    The caller owns logger and must close this worker before closing that logger.
    """
    def __init__(self, logger, *, destination=None, sources=None, interval_seconds=60,
                 max_documents=20, cycle_timeout_seconds=30, fetch=None, clock=None,
                 lookback_hours=72, history_size=120, monotonic=time.monotonic):
        self.log, self.builder = logger, EvidenceBuilder(logger)
        self.clock = clock or logger.store.clock
        self.sources = tuple(DEFAULT_SOURCES if sources is None else sources)
        if not self.sources or len({s.name for s in self.sources}) != len(self.sources):
            raise ValueError('At least one uniquely named source is required')
        for source in self.sources:
            if source.document_type not in ('NEWS', 'DISCLOSURE') or not source.name or not source.scope:
                raise ValueError('Unsupported evidence source')
            _url(source.url, source)
        if (not 1 <= interval_seconds <= 3600 or not 1 <= cycle_timeout_seconds <= 30
                or type(max_documents) is not int or not 1 <= max_documents <= 100
                or not 1 <= lookback_hours <= 168 or type(history_size) is not int
                or not 2 <= history_size <= 1440):
            raise ValueError('Invalid collector bounds')
        self.destination, self.fetch = destination, fetch
        self.interval_seconds, self.max_documents = interval_seconds, max_documents
        self.cycle_timeout_seconds, self.lookback_hours = cycle_timeout_seconds, lookback_hours
        self.monotonic = monotonic
        self._snapshots = deque(maxlen=history_size)
        self._lock, self._poll_lock = threading.RLock(), threading.Lock()
        self._stop, self._thread = threading.Event(), None
        self._last = None
        self._cycles = 0

    def _now(self):
        return _aware(self.clock())

    def _remaining(self, deadline):
        remaining = deadline - self.monotonic()
        if self._stop.is_set() or remaining <= 0:
            raise TimeoutError('collection_deadline')
        return remaining

    def _get(self, url, source, deadline):
        url = _url(url, source)
        resolved_url, redirect_count = url, 0
        remaining = self._remaining(deadline)
        if self.fetch is not None:
            raw, mime = self.fetch(url)
        else:
            # Keep the shared NoRedirect policy intact. Public GET redirects
            # are checked here, before issuing a fresh unauthenticated request.
            opener = request.build_opener(NoRedirect())
            visited = {url}
            while True:
                remaining = self._remaining(deadline)
                public_request = request.Request(resolved_url, method='GET', headers={
                    'User-Agent': 'NH-Pioneer-Public-Evidence/1.0',
                    'Accept': 'application/rss+xml, application/xml, text/html'})
                try:
                    response = opener.open(public_request, timeout=min(10, remaining))
                    break
                except error.HTTPError as exc:
                    try:
                        if exc.code not in (301, 302, 303, 307, 308):
                            raise
                        if redirect_count >= 3:
                            raise ValueError('source_redirect_limit') from None
                        location = exc.headers.get('Location') if exc.headers is not None else None
                        if not isinstance(location, str) or not location.strip():
                            raise ValueError('source_redirect_location_missing') from None
                        target = _url(parse.urljoin(resolved_url, location), source)
                        if parse.urlsplit(target).hostname != parse.urlsplit(url).hostname:
                            raise ValueError('source_redirect_host_changed') from None
                        if target in visited:
                            raise ValueError('source_redirect_loop') from None
                    finally:
                        exc.close()
                    self._remaining(deadline)
                    visited.add(target)
                    resolved_url, redirect_count = target, redirect_count + 1
            with response:
                mime, chunks, size = response.headers.get_content_type(), [], 0
                read = getattr(response, 'read1', response.read)
                while True:
                    self._remaining(deadline)
                    chunk = read(65536)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > 8_000_000:
                        raise ValueError('source_size_limit')
                    chunks.append(chunk)
                raw = b''.join(chunks)
        self._remaining(deadline)
        if not isinstance(raw, bytes) or not isinstance(mime, str) or len(raw) > 8_000_000:
            raise ValueError('source_payload_invalid')
        sha = hashlib.sha256(raw).hexdigest()
        archive = self.log.store.root / 'source_documents' / (sha + '.bin')
        archive.parent.mkdir(parents=True, exist_ok=True)
        if not archive.exists():
            archive.write_bytes(raw)
        self.log.write('live_source_document', {'source': source.name, 'url': url,
            'resolved_url': resolved_url, 'redirect_count': redirect_count,
            'received_at': self._now().isoformat(), 'sha256': sha, 'bytes': len(raw),
            'content_type': mime, 'archive': 'source_documents/' + archive.name})
        return raw, mime

    def _feed(self, source, deadline, now):
        raw, _ = self._get(source.url, source, deadline)
        root = ET.fromstring(raw)
        channel = root.find('channel')
        if root.tag != 'rss' or channel is None:
            raise ValueError('rss_schema_invalid')
        items = list(channel.findall('item'))
        if len(items) > 500:
            raise ValueError('rss_item_limit')
        relevant, older, unrelated = 0, 0, 0
        floor = now - timedelta(hours=self.lookback_hours)
        audit = {'source': source.name, 'quarantined_items': 0, 'future_dated_items': 0,
                 'timestamp_recovered_items': 0}
        for index, item in enumerate(items):
            text = _plain(item.findtext('title', '') + '\n' + item.findtext('description', ''))
            # Missing title cannot establish that an item is irrelevant.
            if not _plain(item.findtext('title', '')):
                self._quarantine(audit, source, {'item_index': index},
                                 ValueError('rss_required_field_missing'))
                channel.remove(item)
                continue
            if not _company(text):
                channel.remove(item)
                unrelated += 1
                continue
            try:
                try:
                    published = parsedate_to_datetime(item.findtext('pubDate', ''))
                    if published.tzinfo is None or published.utcoffset() is None:
                        raise ValueError()
                except (ValueError, TypeError, OverflowError):
                    raise ValueError('rss_publication_time_invalid') from None
                if published > now:
                    # Discovery only: the document verifier must establish an
                    # exact official collision or quarantine the future item.
                    audit['future_dated_items'] += 1
                link = item.findtext('link', '')
                if not link:
                    raise ValueError('rss_required_field_missing')
                _url(link, source)
            except Exception as exc:
                self._quarantine(audit, source, {'item_index': index}, exc)
                channel.remove(item)
                continue
            if published < floor:
                channel.remove(item)
                older += 1
                continue
            relevant += 1
        discovery = _Discovery(self.builder)
        result = poll_rss(discovery, url=source.url, source=source.name,
            document_type=source.document_type, required=source.required, asset_id=ASSET_ID,
            fetch=lambda _: (ET.tostring(root, encoding='utf-8'), 'application/rss+xml'))
        if result['status'] == 'FAILED':
            raise ValueError('rss_discovery_failed')
        # Discovery IDs identify RSS snippets, never verified article evidence.
        result['discovery_ids'] = result.pop('evidence_ids', [])
        result['evidence_ids'] = []
        result.update(audit)
        result.update(status='PARTIAL' if audit['quarantined_items'] else 'COMPLETE',
            url=source.url, scope=source.scope, feed_items=len(items),
            relevant_items=relevant, excluded_older=older, excluded_other_company=unrelated,
            window_start=floor.isoformat(), window_end=now.isoformat(), documents_verified=0)
        return discovery.items, result

    def _verify_document(self, item, source, deadline):
        raw, mime = self._get(item['source_reference'], source, deadline)
        if 'html' not in mime:
            raise ValueError('underlying_document_not_html')
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(raw, 'html.parser')
        newsroom_header = None
        if source.document_type == 'DISCLOSURE':
            # The DART navigation shell is not the disclosure. Only follow an
            # explicit official iframe; unknown dynamic viewers fail closed.
            if parse.urlsplit(item['source_reference']).path.endswith('/main.do'):
                frames = [parse.urljoin(item['source_reference'], f.get('src', ''))
                          for f in soup.find_all('iframe', src=True)
                          if '/report/viewer.do' in f.get('src', '')]
                if len(frames) != 1:
                    raise ValueError('disclosure_body_unavailable')
                raw, mime = self._get(frames[0], source, deadline)
                soup = BeautifulSoup(raw, 'html.parser')
            body = soup.find('body')
        else:
            parts = parse.urlsplit(item['source_reference'])
            newsroom = (soup.select('main#main .single_container')
                        if parts.hostname == 'news.samsung.com' and parts.path.startswith('/kr/')
                        else [])
            if newsroom:
                # 공식 한국어 뉴스룸의 기사 컨테이너만 허용한다. 연관 기사·푸터는 포함하지 않는다.
                if len(newsroom) != 1:
                    raise ValueError('article_body_unavailable')
                contents = newsroom[0].find_all('div', class_='single_contents', recursive=False)
                headers = newsroom[0].find_all('div', class_='single_top_box', recursive=False)
                if len(contents) != 1 or len(headers) != 1:
                    raise ValueError('article_body_unavailable')
                body, newsroom_header = contents[0], headers[0]
            else:
                body = (soup.find(class_='article-content') or soup.find(class_='article_content')
                        or soup.find(class_='entry-content') or soup.find('article'))
        if body is None:
            raise ValueError('article_body_unavailable')
        for tag in body.find_all(['script', 'style', 'nav', 'footer', 'aside']):
            tag.decompose()
        text = body.get_text(' ', strip=True)
        if len(text) < 80 or not _company(text):
            raise ValueError('article_company_or_body_unverified')
        title = _plain(item['relevant_facts'][0]) if item['relevant_facts'] else ''
        title_core = re.sub(r'^\([^)]*\)\s*삼성전자\s*[-:]\s*', '', title)
        if newsroom_header is not None:
            title_nodes = newsroom_header.select('.single_top_title_box > h1.single-title')
            if len(title_nodes) != 1:
                raise ValueError('article_title_unverified')
        else:
            title_nodes = soup.find_all(['h1', 'title'])
        titles = [node.get_text(' ', strip=True) for node in title_nodes]
        normalized = lambda value: re.sub(r'\s+', '', value)
        title_candidates = titles if newsroom_header is not None else titles + [text]
        if not title_core or not any(normalized(title_core) in normalized(t)
                                    for t in title_candidates):
            raise ValueError('article_title_unverified')
        published = item['published_at'].astimezone(KST)
        publication_details = {}
        metadata = soup.find('meta', attrs={'property': 'article:published_time'})
        if newsroom_header is not None:
            date_method, publication_details = _newsroom_publication(soup, newsroom_header, item, source)
            if publication_details['publication_time_conflict']:
                # Substring agreement is insufficient to repair a publication time.
                if not any(normalized(title) == normalized(t) for t in titles):
                    raise ValueError('article_title_unverified')
                published = _aware(publication_details['html_published_at'])
        elif metadata and metadata.get('content'):
            doc_time = _aware(metadata['content'])
            if doc_time != item['published_at']:
                raise ValueError('article_publication_time_mismatch')
            date_method = 'official_rss_and_html_timestamp'
        else:
            # Day-level HTML is checked against official RSS's aware timestamp;
            # this does not claim that the page independently proves its time.
            date_nodes = body.find_all('time')
            if not date_nodes:
                # An explicit article publication field may sit beside the
                # article body. Dates in related links/footer are not evidence.
                date_nodes = soup.select('[itemprop="datePublished"], .article-date, '
                                         '.article_date, .post-date, .entry-date')
            if len(date_nodes) != 1:
                raise ValueError('article_publication_date_unverified')
            date_node = date_nodes[0]
            full_text = ' '.join((date_node.get('datetime', ''),
                                  date_node.get('content', ''), date_node.get_text(' ', strip=True)))
            day = published.date()
            dates = [f'{day.year}/{day.month:02}/{day.day:02}',
                     f'{day.year}-{day.month:02}-{day.day:02}',
                     f'{day.year}.{day.month:02}.{day.day:02}',
                     f'{day.year}년 {day.month}월 {day.day}일']
            if not any(value in full_text for value in dates):
                raise ValueError('article_publication_date_unverified')
            date_method = 'official_rss_timestamp_and_html_date'
        if published > self._now():
            raise ValueError('rss_publication_time_invalid')
        extracted = (title + '\n' + text).encode('utf-8')
        verification = {'source': source.name, 'feed_url': source.url,
            'document_url': item['source_reference'], 'published_at': published.isoformat(),
            'timestamp_basis': date_method, 'raw_sha256': hashlib.sha256(raw).hexdigest(),
            'extracted_sha256': hashlib.sha256(extracted).hexdigest(),
            'company': ASSET_ID, 'title': title, **publication_details}
        verification_id = self.log.write('live_document_verification', verification,
            record_id='verification_' + digest(verification))
        # Only the checked article text is certified. The original full page
        # remains in the raw archive and is linked by its verification hash.
        spec = {k: item[k] for k in ('event_id', 'source', 'document_type',
                                     'published_at', 'source_reference', 'asset_id')}
        spec.update(published_at=published, expected_at=published, required=source.required,
                    verified=True, relevant_facts=[],
                    verification_reference='journal:' + verification_id)
        self._remaining(deadline)
        event = self.builder.collect(spec, fetch=lambda _: (extracted, 'text/plain'))
        if event.status != 'REVIEWED':
            raise ValueError('underlying_document_collection_failed')
        evidence = self.log.store.get(event.evidence_ids[0])['payload']
        self.log.write('live_item_verified', {
            'source': source.name, 'source_reference': item['source_reference'],
            'evidence_id': evidence['evidence_id'], 'content_version': evidence['content_version'],
            'published_at': evidence['published_at'], 'first_seen_at': evidence['first_seen_at'],
            'timestamp_basis': date_method, 'status': 'VERIFIED'})
        return {'evidence_id': evidence['evidence_id'],
                'timestamp_recovered': date_method == 'rss_timezone_collision_verified'}

    @staticmethod
    def _failure_reason(exc):
        # Never expose arbitrary exception messages or HTTP response bodies.
        allowed = {'rss_schema_invalid', 'rss_item_limit', 'rss_publication_time_invalid',
            'rss_required_field_missing', 'rss_discovery_failed', 'source_url_not_allowed',
            'source_size_limit', 'source_redirect_limit', 'source_redirect_location_missing',
            'source_redirect_host_changed', 'source_redirect_loop', 'source_payload_invalid',
            'collection_deadline', 'document_count_limit', 'underlying_document_not_html',
            'disclosure_body_unavailable', 'article_body_unavailable',
            'article_company_or_body_unverified', 'article_title_unverified',
            'article_publication_time_mismatch', 'article_publication_time_unverified',
            'article_publication_date_unverified', 'underlying_document_collection_failed'}
        return str(exc) if str(exc) in allowed else 'source_collection_failed'

    def _quarantine(self, result, source, item, exc):
        reason = self._failure_reason(exc)
        result['quarantined_items'] += 1
        result.update(status='PARTIAL', source_status='PARTIAL')
        result.setdefault('reason', reason)
        published = item.get('published_at')
        self.log.write('live_item_quarantined', {
            'source': source.name, 'status': 'QUARANTINED', 'source_status': 'PARTIAL',
            'reason': reason, 'error_type': type(exc).__name__,
            'item_index': item.get('item_index'),
            'source_reference': item.get('source_reference'),
            'rss_published_at': published.isoformat() if published else None,
            'observed_at': self._now().isoformat(), 'timestamp_basis': 'UNVERIFIED'})

    def poll_once(self):
        with self._poll_lock:
            start = self._now()
            deadline = self.monotonic() + self.cycle_timeout_seconds
            polls, attempted = [], 0
            for source in self.sources:
                result = {'source': source.name, 'asset_id': ASSET_ID, 'required': source.required,
                          'url': source.url, 'scope': source.scope, 'status': 'FAILED',
                          'checked_at': start.isoformat(), 'documents_verified': 0,
                          'quarantined_items': 0, 'future_dated_items': 0,
                          'timestamp_recovered_items': 0}
                feed_collected = False
                try:
                    items, result = self._feed(source, deadline, start)
                    feed_collected = True
                    for item in items:
                        try:
                            if attempted >= self.max_documents:
                                raise ValueError('document_count_limit')
                            attempted += 1
                            verified = self._verify_document(item, source, deadline)
                            result['documents_verified'] += 1
                            if verified:
                                result['evidence_ids'].append(verified['evidence_id'])
                                if verified['timestamp_recovered']:
                                    result['timestamp_recovered_items'] += 1
                        except Exception as exc:
                            self._quarantine(result, source, item, exc)
                    self._remaining(deadline)
                except Exception as exc:
                    result.update(status='PARTIAL' if feed_collected else 'FAILED',
                                  error_type=type(exc).__name__, reason=self._failure_reason(exc))
                result['source_status'] = result['status']
                polls.append(result)
                self.log.write('live_source_poll', result)
            finished = self._now()
            floor = finished - timedelta(hours=self.lookback_hours)
            snapshot = snapshot_after_polls(self.builder, finished, floor, polls, asset_id=ASSET_ID)
            evidence = [e for e in snapshot.evidence if e.published_at >= floor]
            ids = {e.evidence_id for e in evidence}
            events = [e for e in snapshot.events if e.expected_at >= floor and set(e.evidence_ids) <= ids]
            snapshot = EvidenceSnapshot.model_validate({**snapshot.model_dump(),
                'evidence': evidence, 'events': events})
            if self.destination is not None:
                publish_snapshot(snapshot, self.destination)
            report = {'asof': finished.isoformat(), 'coverage': snapshot.coverage,
                'snapshot_coverage': snapshot.coverage,
                'missing_sources': list(snapshot.missing_sources), 'sources': polls,
                'coverage_scope': '설정된 공개 RSS의 최근 수집 범위이며 전체 언론·공시 정보의 완비를 뜻하지 않음',
                'document_attempts': attempted, 'freshness_seconds': FRESHNESS_SECONDS,
                'lookback_hours': self.lookback_hours,
                'knowledge_cutoff_basis': 'collection_window_start',
                'knowledge_cutoff': floor.isoformat()}
            self.log.write('live_evidence_snapshot', report)
            with self._lock:
                self._snapshots.append(snapshot)
                self._last, self._cycles = report, self._cycles + 1
            return snapshot

    def select_snapshot(self, candidate_created_at):
        cutoff = _aware(candidate_created_at)
        with self._lock:
            eligible = [s for s in self._snapshots if s.asof <= cutoff]
            if not eligible:
                return None
            snapshot = max(eligible, key=lambda s: s.asof)
            if (cutoff - snapshot.asof).total_seconds() > FRESHNESS_SECONDS:
                return None
            return snapshot.model_copy(deep=True)

    def start(self):
        with self._lock:
            if self._thread is not None:
                raise RuntimeError('Collector has already started')
            if self._stop.is_set():
                raise RuntimeError('Collector has already stopped')
            self._thread = threading.Thread(target=self._run, name='public-evidence', daemon=True)
            self._thread.start()
        return self

    def _run(self):
        while not self._stop.wait(self.interval_seconds):
            try:
                self.poll_once()
            except Exception as exc:
                # Persistence failures cannot produce a fresh usable snapshot.
                # Old snapshots become unusable under the same 120s threshold.
                with self._lock:
                    self._last = {'coverage': 'INCOMPLETE', 'error_type': type(exc).__name__,
                                  'reason': 'collector_persistence_failed'}
                    self._snapshots.clear()

    def close(self, timeout=35):
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(max(0, min(float(timeout), 60)))
        return thread is None or not thread.is_alive()

    def summary(self):
        from copy import deepcopy
        with self._lock:
            return {'cycles': self._cycles, 'running': bool(self._thread and self._thread.is_alive()),
                    'interval_seconds': self.interval_seconds,
                    'sources': [{'name': s.name, 'url': s.url, 'scope': s.scope,
                                 'document_type': s.document_type, 'required': s.required}
                                for s in self.sources],
                    'last_collection': deepcopy(self._last)}
