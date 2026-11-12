"""Public evidence collection using local RSS/HTML fixtures only."""
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from email.message import Message
from io import BytesIO
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
import xml.etree.ElementTree as ET

from week04.trading.llm_decision.decision_logger import DecisionLogger
from week04.trading.llm_decision.live_evidence import DEFAULT_SOURCES, LiveEvidenceCollector, SourceSpec


NOW = datetime(2026, 11, 9, 1, 0, tzinfo=timezone.utc)
PUB = NOW - timedelta(minutes=10)
FEED = DEFAULT_SOURCES[0].url
URL = 'https://news.samsung.com/kr/example-report'
TITLE = '삼성전자, 새로운 사업 계획 발표'


def rss(items=None):
    root = ET.Element('rss', version='2.0')
    channel = ET.SubElement(root, 'channel')
    ET.SubElement(channel, 'title').text = '삼성전자 뉴스룸'
    for item in ([] if items is None else items):
        node = ET.SubElement(channel, 'item')
        for key, value in item.items():
            ET.SubElement(node, key).text = value
    return ET.tostring(root, encoding='utf-8')


def item(url=URL, title=TITLE, published=PUB):
    return {'title': title, 'description': title, 'link': url, 'guid': url,
            'pubDate': format_datetime(published)}


def article(title=TITLE, published=PUB, *, metadata=True, company='삼성전자', body=True):
    meta = (f'<meta property="article:published_time" content="{published.isoformat()}">'
            if metadata else '')
    content = (f'<article><h1>{title}</h1>'
               f'<time>{published.astimezone(timezone(timedelta(hours=9))):%Y/%m/%d}</time>'
               f'<p>{company}는 새로운 사업 계획을 발표했다. '
               + '공식 발표에 따르면 이번 계획은 기술 개발과 제품 운영에 관한 구체적인 설명을 담고 있다. ' * 4
               + '</p></article>') if body else '<div>navigation shell</div>'
    return (f'<html><head>{meta}<title>{title}</title></head><body>'
            f'{content}</body></html>').encode()


def newsroom_article(title=TITLE, published=PUB, *, company='삼성전자'):
    html_time = published.astimezone(timezone(timedelta(hours=9)))
    day = html_time.strftime('%Y/%m/%d')
    text = f'{company}는 연구 개발 계획을 공식 발표했다. ' + '검증용 가상 기사 본문이며 실제 기업 발표 내용이 아니다. ' * 5
    return (f'<html><head><title>{title}</title>'
            f'<meta name="date" content="{html_time.isoformat()}"></head><body><main id="main">'
            '<div id="container"><div class="single_container">'
            '<div class="single_top_box"><div class="single_top_title_box">'
            f'<h1 class="single-title">{title}</h1></div><div class="single_atc_box">'
            f'<p class="single-date">{day}</p></div></div>'
            f'<div class="single_contents"><p>{text}</p></div>'
            '<div class="contents_inner">UNVERIFIED_RELATED_ARTICLE 2026/11/09</div>'
            '</div></div></main><footer>UNVERIFIED_FOOTER 2026/11/09</footer>'
            '</body></html>').encode()


def redirect(url, location, status=301):
    headers = Message()
    if location is not None:
        headers['Location'] = location
    return HTTPError(url, status, 'redirect', headers, BytesIO(b''))


class PublicResponse(BytesIO):
    def __init__(self, raw):
        super().__init__(raw)
        self.headers = Message()
        self.headers['Content-Type'] = 'application/rss+xml'


class LiveEvidenceTests(unittest.TestCase):
    def setUp(self):
        base = Path(__file__).resolve().parents[1] / 'results'
        base.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix='test-evidence-', dir=base)
        self.now = NOW
        self.logger = DecisionLogger(Path(self.temp.name) / 'journal', clock=lambda: self.now.isoformat())
        self.responses = {FEED: (rss([item()]), 'application/rss+xml'), URL: (article(), 'text/html')}
        self.calls = []
        self.collectors = []

    def tearDown(self):
        for collector in self.collectors:
            self.assertTrue(collector.close())
        self.logger.close()
        self.temp.cleanup()

    def fetch(self, url):
        self.calls.append(url)
        value = self.responses[url]
        if isinstance(value, BaseException):
            raise value
        return value

    def collector(self, **kwargs):
        collector = LiveEvidenceCollector(self.logger, fetch=self.fetch, **kwargs)
        self.collectors.append(collector)
        return collector

    def test_default_is_official_newsroom_and_explicitly_limited(self):
        with patch('urllib.request.OpenerDirector.open', side_effect=AssertionError('network forbidden')):
            collector = self.collector()
        self.assertEqual(collector.summary()['sources'][0]['url'], 'https://news.samsung.com/kr/feed/rss')
        self.assertIn('뉴스룸', collector.summary()['sources'][0]['scope'])
        self.assertEqual(collector.summary()['cycles'], 0)
        self.assertFalse(self.calls)

    def test_document_is_fetched_verified_and_raw_provenance_is_saved(self):
        collector = self.collector(destination=Path(self.temp.name) / 'snapshot.json')
        snapshot = collector.poll_once()
        self.assertEqual(snapshot.coverage, 'COMPLETE')
        self.assertEqual(self.calls, [FEED, URL])
        self.assertEqual(len(snapshot.evidence), 1)
        evidence = snapshot.evidence[0]
        self.assertTrue(evidence.verified)
        self.assertEqual(evidence.asset_id, 'SAMSUNG_ELECTRONICS')
        self.assertEqual(evidence.published_at, PUB)
        self.assertEqual(evidence.first_seen_at, NOW)
        self.assertTrue(evidence.verification_reference.startswith('journal:'))
        self.assertEqual(snapshot.events[0].status, 'REVIEWED')
        self.assertEqual(len(list((self.logger.store.root / 'source_documents').glob('*.bin'))), 2)
        verification = self.logger.store.records('w4_live_document_verification')[0]['payload']
        self.assertEqual(verification['timestamp_basis'], 'official_rss_and_html_timestamp')
        self.assertTrue((Path(self.temp.name) / 'snapshot.json').exists())
        self.assertIn('전체 언론', collector.summary()['last_collection']['coverage_scope'])
        self.assertEqual(snapshot.knowledge_cutoff, NOW-timedelta(hours=72))
        self.assertEqual(collector.summary()['last_collection']['knowledge_cutoff_basis'],
                         'collection_window_start')

    def test_official_rss_time_and_html_date_basis_are_distinguished(self):
        self.responses[URL] = (article(metadata=False), 'text/html')
        snapshot = self.collector().poll_once()
        self.assertTrue(snapshot.evidence[0].verified)
        record = self.logger.store.records('w4_live_document_verification')[0]['payload']
        self.assertEqual(record['timestamp_basis'], 'official_rss_timestamp_and_html_date')

    def test_korean_newsroom_template_verifies_body_and_scoped_publication_date(self):
        self.responses[URL] = (newsroom_article(), 'text/html')
        collector = self.collector()
        with patch('urllib.request.OpenerDirector.open', side_effect=AssertionError('network forbidden')):
            snapshot = collector.poll_once()
        self.assertEqual(snapshot.coverage, 'COMPLETE')
        self.assertEqual(len(snapshot.evidence), 1)
        self.assertTrue(snapshot.evidence[0].verified)
        self.assertNotIn('UNVERIFIED_RELATED_ARTICLE', snapshot.evidence[0].text)
        self.assertNotIn('UNVERIFIED_FOOTER', snapshot.evidence[0].text)
        self.assertEqual(collector.summary()['last_collection']['sources'][0]['documents_verified'], 1)
        record = self.logger.store.records('w4_live_document_verification')[0]['payload']
        self.assertEqual(record['timestamp_basis'], 'official_rss_and_html_timestamp')

    def test_korean_newsroom_wrong_body_company_title_and_date_remain_blocked(self):
        values = [
            newsroom_article(company='삼성전자서비스'),
            newsroom_article(title='다른 기사 제목').replace(
                '<p>삼성전자는'.encode(), f'<p>{TITLE} 삼성전자는'.encode()),
            newsroom_article(published=PUB-timedelta(days=1)),
        ]
        for raw in values:
            with self.subTest(raw=raw):
                self.responses[URL] = (raw, 'text/html')
                snapshot = self.collector().poll_once()
                self.assertEqual(snapshot.coverage, 'INCOMPLETE')
                self.assertEqual(snapshot.evidence, [])

    def test_korean_newsroom_date_from_related_content_cannot_verify_article(self):
        day = PUB.astimezone(timezone(timedelta(hours=9))).strftime('%Y/%m/%d')
        raw = newsroom_article().replace(f'<p class="single-date">{day}</p>'.encode(), b'')
        raw = raw.replace(b'</main>', f'<p class="single-date">{day}</p></main>'.encode())
        self.responses[URL] = (raw, 'text/html')
        collector = self.collector()
        self.assertEqual(collector.poll_once().coverage, 'INCOMPLETE')
        self.assertEqual(collector.summary()['last_collection']['sources'][0]['reason'],
                         'article_publication_date_unverified')

    def test_korean_newsroom_template_is_not_applied_to_other_hosts(self):
        source = SourceSpec('OTHER_OFFICIAL_SITE', 'https://other.example/feed',
                            allowed_hosts=('other.example',))
        url = 'https://other.example/kr/example-report'
        self.responses[source.url] = (rss([item(url=url)]), 'application/rss+xml')
        self.responses[url] = (newsroom_article(), 'text/html')
        collector = self.collector(sources=[source])
        self.assertEqual(collector.poll_once().coverage, 'INCOMPLETE')
        self.assertEqual(collector.summary()['last_collection']['sources'][0]['reason'],
                         'article_body_unavailable')

    def test_verified_newsroom_timezone_collision_uses_html_and_retains_first_seen(self):
        self.now = datetime(2026, 11, 10, 1, 0, tzinfo=timezone.utc)
        rss_time = datetime(2026, 11, 9, 17, 0, tzinfo=timezone.utc)
        html_time = rss_time.replace(tzinfo=timezone(timedelta(hours=9)))
        self.responses[FEED] = (rss([item(published=rss_time)]), 'text/xml')
        self.responses[URL] = (newsroom_article(published=html_time), 'text/html')
        snapshot = self.collector().poll_once()
        self.assertEqual(snapshot.coverage, 'COMPLETE')
        self.assertEqual(snapshot.evidence[0].published_at, html_time)
        self.assertEqual(snapshot.evidence[0].first_seen_at, self.now)
        record = self.logger.store.records('w4_live_document_verification')[0]['payload']
        self.assertEqual(record['timestamp_basis'], 'rss_timezone_collision_verified')
        self.assertTrue(record['publication_time_conflict'])
        self.assertEqual(record['time_difference_seconds'], 32400)
        self.assertEqual(record['rss_published_at'], rss_time.isoformat())
        self.assertEqual(record['html_published_at'], html_time.isoformat())

    def test_other_newsroom_time_conflicts_are_not_normalized_or_accepted(self):
        self.now = datetime(2026, 11, 10, 1, 0, tzinfo=timezone.utc)
        rss_time = datetime(2026, 11, 9, 17, 0, tzinfo=timezone.utc)
        html_time = rss_time.replace(tzinfo=timezone(timedelta(hours=9)))
        cases = [
            (rss_time, html_time.replace(hour=18)),
            (rss_time.replace(tzinfo=timezone(timedelta(hours=1))), html_time),
            (rss_time.replace(hour=8), html_time.replace(hour=18)),
            (rss_time, html_time-timedelta(days=1)),
        ]
        for feed_time, document_time in cases:
            with self.subTest(feed=feed_time, document=document_time):
                self.responses[FEED] = (rss([item(published=feed_time)]), 'text/xml')
                self.responses[URL] = (newsroom_article(published=document_time), 'text/html')
                self.assertEqual(self.collector().poll_once().coverage, 'INCOMPLETE')
        wrong_offset = newsroom_article(published=html_time).replace(
            html_time.isoformat().encode(),
            html_time.replace(tzinfo=timezone(timedelta(hours=8))).isoformat().encode())
        self.responses[FEED] = (rss([item(published=rss_time)]), 'text/xml')
        self.responses[URL] = (wrong_offset, 'text/html')
        self.assertEqual(self.collector().poll_once().coverage, 'INCOMPLETE')

    def test_newsroom_timezone_exception_requires_known_source_and_article_template(self):
        self.now = datetime(2026, 11, 10, 1, 0, tzinfo=timezone.utc)
        rss_time = datetime(2026, 11, 9, 17, 0, tzinfo=timezone.utc)
        html_time = rss_time.replace(tzinfo=timezone(timedelta(hours=9)))
        self.responses[FEED] = (rss([item(published=rss_time)]), 'text/xml')
        self.responses[URL] = (article(published=html_time), 'text/html')
        self.assertEqual(self.collector().poll_once().coverage, 'INCOMPLETE')
        source = SourceSpec('SECOND_OFFICIAL_SOURCE', 'https://news.samsung.com/kr/second-feed')
        self.responses[source.url] = self.responses[FEED]
        self.responses[URL] = (newsroom_article(published=html_time), 'text/html')
        self.assertEqual(self.collector(sources=[source]).poll_once().coverage, 'INCOMPLETE')
        different_feed = SourceSpec('SAMSUNG_NEWSROOM_KR', 'https://news.samsung.com/kr/other-feed')
        self.responses[different_feed.url] = self.responses[FEED]
        self.assertEqual(self.collector(sources=[different_feed]).poll_once().coverage, 'INCOMPLETE')

    def test_newsroom_html_metadata_and_article_linked_data_must_agree(self):
        linked = {'@type': 'NewsArticle', 'url': URL,
                  'datePublished': (PUB+timedelta(hours=1)).isoformat()}
        raw = newsroom_article().replace(b'</head>',
            ('<script type="application/ld+json">'+json.dumps(linked)+'</script></head>').encode())
        self.responses[URL] = (raw, 'text/html')
        self.assertEqual(self.collector().poll_once().coverage, 'INCOMPLETE')

    def test_newsroom_template_requires_an_aware_html_publication_timestamp(self):
        raw = newsroom_article()
        html_time = PUB.astimezone(timezone(timedelta(hours=9))).isoformat()
        raw = raw.replace(html_time.encode(), PUB.replace(tzinfo=None).isoformat().encode())
        self.responses[URL] = (raw, 'text/html')
        collector = self.collector()
        self.assertEqual(collector.poll_once().coverage, 'INCOMPLETE')
        self.assertEqual(collector.summary()['last_collection']['sources'][0]['reason'],
                         'article_publication_time_unverified')

    def test_rss_snippet_alone_never_becomes_verified_evidence(self):
        self.responses[URL] = RuntimeError('body unavailable')
        snapshot = self.collector().poll_once()
        self.assertEqual(snapshot.coverage, 'INCOMPLETE')
        self.assertEqual(snapshot.evidence, [])
        self.assertEqual(snapshot.missing_sources, ['SAMSUNG_NEWSROOM_KR'])

    def test_sidebar_text_is_not_certified_and_its_date_cannot_verify_the_article(self):
        raw = article(metadata=False).replace(b'</body>',
            b'<aside>UNVERIFIED_SIDEBAR_CONTENT 2026/11/09</aside></body>')
        self.responses[URL] = (raw, 'text/html')
        snapshot = self.collector().poll_once()
        self.assertEqual(snapshot.coverage, 'COMPLETE')
        self.assertNotIn('UNVERIFIED_SIDEBAR_CONTENT', snapshot.evidence[0].text)
        self.responses[URL] = (raw.replace(b'<time>2026/11/09</time>',
                                          b'<time>2026/11/08</time>'), 'text/html')
        self.assertEqual(self.collector().poll_once().coverage, 'INCOMPLETE')

    def test_empty_success_and_failed_feed_have_different_coverage(self):
        collector = self.collector()
        self.responses[FEED] = (rss(), 'application/rss+xml')
        self.assertEqual(collector.poll_once().coverage, 'COMPLETE')
        self.responses[FEED] = TimeoutError('secret token=never-log-this')
        self.now += timedelta(seconds=60)
        snapshot = collector.poll_once()
        self.assertEqual(snapshot.coverage, 'INCOMPLETE')
        self.assertNotIn('never-log-this', str(collector.summary()))
        self.assertEqual(collector.summary()['last_collection']['sources'][0]['reason'],
                         'source_collection_failed')

    def test_other_samsung_affiliates_and_naver_are_excluded(self):
        self.responses[FEED] = (rss([item(title='삼성전자서비스, 서비스 개선'),
                                    item(title='삼성전자로지텍, 물류 계획'),
                                    item(title='삼성물산, 건설 계획'),
                                    item(title='네이버, 검색 서비스 개선'), item()]), 'text/xml')
        collector = self.collector()
        snapshot = collector.poll_once()
        self.assertEqual(len(snapshot.evidence), 1)
        self.assertEqual(self.calls, [FEED, URL])
        self.assertEqual(collector.summary()['last_collection']['sources'][0]['excluded_other_company'], 4)

    def test_bad_feed_schema_missing_time_and_future_time_fail_closed(self):
        values = [b'<html>not RSS</html>', rss([{**item(), 'pubDate': ''}]),
                  rss([item(published=NOW + timedelta(seconds=1))])]
        for raw in values:
            with self.subTest(raw=raw):
                self.responses[FEED] = (raw, 'text/xml')
                snapshot = self.collector().poll_once()
                self.assertEqual(snapshot.coverage, 'INCOMPLETE')
                self.assertEqual(snapshot.evidence, [])

    def test_off_domain_document_is_not_fetched(self):
        self.responses[FEED] = (rss([item(url='https://unapproved.example/report')]), 'text/xml')
        self.assertEqual(self.collector().poll_once().coverage, 'INCOMPLETE')
        self.assertEqual(self.calls, [FEED])

    def test_no_body_wrong_title_wrong_date_and_wrong_company_are_rejected(self):
        values = [article(body=False), article(title='다른 제목'),
                  article(published=PUB - timedelta(days=1)),
                  article(company='삼성전자서비스', title='다른 제목').replace(
                      '다른 제목'.encode(), TITLE.encode(), 1)]
        for raw in values:
            with self.subTest(raw=raw):
                self.responses[URL] = (raw, 'text/html')
                self.assertEqual(self.collector().poll_once().coverage, 'INCOMPLETE')

    def test_old_feed_items_are_outside_the_declared_window(self):
        self.responses[FEED] = (rss([item(published=NOW-timedelta(hours=73))]), 'text/xml')
        collector = self.collector()
        snapshot = collector.poll_once()
        self.assertEqual(snapshot.coverage, 'COMPLETE')
        self.assertFalse(snapshot.evidence)
        self.assertEqual(self.calls, [FEED])
        self.assertEqual(collector.summary()['last_collection']['sources'][0]['excluded_older'], 1)

    def test_document_limit_marks_omission_incomplete(self):
        second = URL + '-second'
        self.responses[FEED] = (rss([item(), item(url=second)]), 'text/xml')
        self.responses[second] = (article(), 'text/html')
        collector = self.collector(max_documents=1)
        snapshot = collector.poll_once()
        self.assertEqual(snapshot.coverage, 'INCOMPLETE')
        self.assertEqual(len(snapshot.evidence), 1)
        self.assertNotIn(second, self.calls)
        self.assertEqual(collector.summary()['last_collection']['sources'][0]['reason'], 'document_count_limit')

    def test_collection_deadline_marks_omission_incomplete(self):
        mono = [0.0]
        collector = self.collector(monotonic=lambda: mono[0], cycle_timeout_seconds=1)
        def slow_fetch(url):
            result = self.fetch(url)
            mono[0] += 2
            return result
        collector.fetch = slow_fetch
        self.assertEqual(collector.poll_once().coverage, 'INCOMPLETE')
        self.assertEqual(self.calls, [FEED])

    def test_deadline_crossed_during_document_validation_is_incomplete(self):
        mono = [0.0]
        collector = self.collector(monotonic=lambda: mono[0], cycle_timeout_seconds=1)
        original = collector._verify_document
        def slow_validation(*args):
            original(*args)
            mono[0] = 2
        collector._verify_document = slow_validation
        self.assertEqual(collector.poll_once().coverage, 'INCOMPLETE')

    def test_changed_body_creates_a_new_version_without_altering_old_cutoff(self):
        collector = self.collector()
        first = collector.poll_once()
        self.now += timedelta(seconds=60)
        self.responses[URL] = (article().replace('공식 발표'.encode(), '수정 발표'.encode()), 'text/html')
        revised = collector.poll_once()
        self.assertEqual(revised.evidence[0].content_version, 2)
        self.assertEqual(revised.evidence[0].first_seen_at, self.now)
        self.assertEqual(collector.select_snapshot(NOW).evidence[0].evidence_id, first.evidence[0].evidence_id)

    def test_later_required_source_failure_does_not_hide_verified_documents(self):
        second = SourceSpec('SECOND_OFFICIAL_SOURCE', 'https://news.samsung.com/kr/second-feed')
        self.responses[second.url] = RuntimeError('unavailable')
        collector = self.collector(sources=[DEFAULT_SOURCES[0], second])
        snapshot = collector.poll_once()
        self.assertEqual(snapshot.coverage, 'INCOMPLETE')
        self.assertEqual(snapshot.missing_sources, ['SECOND_OFFICIAL_SOURCE'])
        self.assertEqual(len(snapshot.evidence), 1)

    def test_snapshot_selection_is_point_in_time_and_keeps_failed_latest(self):
        collector = self.collector()
        first = collector.poll_once()
        self.now += timedelta(seconds=60)
        self.responses[FEED] = TimeoutError('offline')
        failed = collector.poll_once()
        self.assertEqual(collector.select_snapshot(NOW + timedelta(seconds=30)).asof, first.asof)
        self.assertEqual(collector.select_snapshot(self.now).coverage, 'INCOMPLETE')
        self.assertEqual(collector.select_snapshot(self.now).asof, failed.asof)
        self.assertIsNone(collector.select_snapshot(NOW - timedelta(seconds=1)))
        self.assertIsNotNone(collector.select_snapshot(self.now + timedelta(seconds=120)))
        self.assertIsNone(collector.select_snapshot(self.now + timedelta(seconds=120, microseconds=1)))

    def test_repeated_poll_does_not_replace_first_seen_or_duplicate_evidence(self):
        collector = self.collector()
        first = collector.poll_once()
        self.now += timedelta(seconds=60)
        second = collector.poll_once()
        self.assertEqual(len(second.evidence), 1)
        # Unchanged documents retain original availability even when retrieved
        # again; polling must not create artificial semantic revisions.
        self.assertEqual(second.evidence[0].content_hash, first.evidence[0].content_hash)
        self.assertEqual(second.evidence[0].evidence_id, first.evidence[0].evidence_id)
        self.assertEqual(second.evidence[0].first_seen_at, first.evidence[0].first_seen_at)
        self.assertEqual(second.evidence[0].content_version, 1)
        self.assertEqual(self.calls.count(URL), 2)

    def test_history_is_bounded_and_returned_snapshots_are_isolated(self):
        collector = self.collector(history_size=2)
        for _ in range(3):
            collector.poll_once()
            self.now += timedelta(seconds=60)
        self.assertIsNone(collector.select_snapshot(NOW))
        selected = collector.select_snapshot(self.now)
        selected.evidence.clear()
        self.assertTrue(collector.select_snapshot(self.now).evidence)

    def test_background_worker_collects_and_stops_without_model_or_network(self):
        collector = self.collector(interval_seconds=1)
        done = threading.Event()
        original = collector.poll_once
        def observe():
            try:
                return original()
            finally:
                done.set()
        collector.poll_once = observe
        with patch('urllib.request.OpenerDirector.open', side_effect=AssertionError('network forbidden')):
            collector.start()
            self.assertTrue(done.wait(3))
            self.assertTrue(collector.close())
        self.assertEqual(collector.summary()['cycles'], 1)
        with self.assertRaises(RuntimeError):
            collector.start()

    def test_disclosure_navigation_shell_is_not_verified(self):
        source = SourceSpec('VERIFIED_DART_CONFIGURATION',
            'https://dart.fss.or.kr/verified-test-feed', 'DISCLOSURE', ('dart.fss.or.kr',),
            '테스트에서 주입한 공식 공시 RSS 범위')
        url = 'https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261109000001'
        self.responses[source.url] = (rss([item(url=url)]), 'text/xml')
        self.responses[url] = (article(), 'text/html')
        collector = self.collector(sources=[source])
        self.assertEqual(collector.poll_once().coverage, 'INCOMPLETE')
        self.assertEqual(collector.summary()['last_collection']['sources'][0]['reason'],
                         'disclosure_body_unavailable')

    def test_invalid_bounds_and_empty_sources_are_rejected(self):
        for kwargs in ({'cycle_timeout_seconds': 31}, {'interval_seconds': 0},
                       {'max_documents': 0}, {'sources': []}, {'history_size': 1}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.collector(**kwargs)

    def test_public_same_host_redirect_statuses_use_fresh_get_without_credentials(self):
        for status in (301, 302, 303, 307, 308):
            with self.subTest(status=status):
                collector = self.collector()
                collector.fetch = None
                opener = Mock()
                opener.open.side_effect = [redirect(FEED, '/kr/feed/', status), PublicResponse(rss())]
                with patch('urllib.request.build_opener', return_value=opener):
                    snapshot = collector.poll_once()
                self.assertEqual(snapshot.coverage, 'COMPLETE')
                self.assertEqual(opener.open.call_count, 2)
                for call in opener.open.call_args_list:
                    sent = call.args[0]
                    self.assertEqual(sent.get_method(), 'GET')
                    self.assertIsNone(sent.data)
                    self.assertEqual({key.lower() for key, _ in sent.header_items()}, {'user-agent', 'accept'})
                    self.assertLessEqual(call.kwargs['timeout'], 10)
                self.assertEqual(opener.open.call_args_list[1].args[0].full_url,
                                 'https://news.samsung.com/kr/feed/')
                report = self.logger.store.records('w4_live_source_document')[-1]['payload']
                self.assertEqual(report['url'], FEED)
                self.assertEqual(report['resolved_url'], 'https://news.samsung.com/kr/feed/')
                self.assertEqual(report['redirect_count'], 1)

    def test_public_redirect_allows_at_most_three_hops(self):
        collector = self.collector()
        collector.fetch = None
        opener = Mock()
        opener.open.side_effect = [redirect(FEED, '/kr/first'),
            redirect(FEED, '/kr/second'), redirect(FEED, '/kr/third'), PublicResponse(rss())]
        with patch('urllib.request.build_opener', return_value=opener):
            self.assertEqual(collector.poll_once().coverage, 'COMPLETE')
        self.assertEqual(opener.open.call_count, 4)
        report = self.logger.store.records('w4_live_source_document')[-1]['payload']
        self.assertEqual(report['redirect_count'], 3)

    def test_public_redirect_fourth_hop_is_blocked_before_following(self):
        collector = self.collector()
        collector.fetch = None
        opener = Mock()
        opener.open.side_effect = [redirect(FEED, f'/kr/hop-{i}') for i in range(4)]
        with patch('urllib.request.build_opener', return_value=opener):
            self.assertEqual(collector.poll_once().coverage, 'INCOMPLETE')
        self.assertEqual(opener.open.call_count, 4)
        self.assertEqual(collector.summary()['last_collection']['sources'][0]['reason'], 'source_redirect_limit')

    def test_public_redirect_blocks_other_hosts_http_credentials_and_ports(self):
        locations = ['https://unapproved.example/feed', 'http://news.samsung.com/kr/feed/',
                     'https://user:password@news.samsung.com/kr/feed/',
                     'https://news.samsung.com:444/kr/feed/', '//www.samsung.com/feed']
        for location in locations:
            with self.subTest(location=location):
                source = SourceSpec('TWO_ALLOWED_HOSTS', FEED,
                                    allowed_hosts=('news.samsung.com', 'www.samsung.com'))
                collector = self.collector(sources=[source])
                collector.fetch = None
                opener = Mock()
                opener.open.side_effect = redirect(FEED, location)
                with patch('urllib.request.build_opener', return_value=opener):
                    self.assertEqual(collector.poll_once().coverage, 'INCOMPLETE')
                self.assertEqual(opener.open.call_count, 1)
                self.assertNotIn('password', str(collector.summary()))

    def test_public_redirect_loop_is_blocked(self):
        collector = self.collector()
        collector.fetch = None
        opener = Mock()
        opener.open.side_effect = [redirect(FEED, '/kr/another'), redirect(FEED, FEED)]
        with patch('urllib.request.build_opener', return_value=opener):
            self.assertEqual(collector.poll_once().coverage, 'INCOMPLETE')
        self.assertEqual(opener.open.call_count, 2)
        self.assertEqual(collector.summary()['last_collection']['sources'][0]['reason'], 'source_redirect_loop')

    def test_public_redirect_rechecks_deadline_before_next_request(self):
        mono = [0.0]
        collector = self.collector(monotonic=lambda: mono[0], cycle_timeout_seconds=1)
        collector.fetch = None
        def late_redirect(*args, **kwargs):
            mono[0] = 2
            raise redirect(FEED, '/kr/feed/')
        opener = Mock()
        opener.open.side_effect = late_redirect
        with patch('urllib.request.build_opener', return_value=opener):
            self.assertEqual(collector.poll_once().coverage, 'INCOMPLETE')
        self.assertEqual(opener.open.call_count, 1)
        self.assertEqual(collector.summary()['last_collection']['sources'][0]['reason'], 'collection_deadline')

    def test_public_redirect_missing_location_is_not_followed(self):
        collector = self.collector()
        collector.fetch = None
        opener = Mock()
        opener.open.side_effect = redirect(FEED, None)
        with patch('urllib.request.build_opener', return_value=opener):
            self.assertEqual(collector.poll_once().coverage, 'INCOMPLETE')
        self.assertEqual(opener.open.call_count, 1)
        self.assertEqual(collector.summary()['last_collection']['sources'][0]['reason'],
                         'source_redirect_location_missing')

    def test_public_nonredirect_http_error_is_not_retried(self):
        collector = self.collector()
        collector.fetch = None
        opener = Mock()
        opener.open.side_effect = redirect(FEED, '/kr/feed/', status=403)
        with patch('urllib.request.build_opener', return_value=opener):
            self.assertEqual(collector.poll_once().coverage, 'INCOMPLETE')
        self.assertEqual(opener.open.call_count, 1)


if __name__ == '__main__':
    unittest.main()
