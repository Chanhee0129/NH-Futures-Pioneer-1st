"""Offline synthetic fixtures for the observed 10:00 UTC / 10:00 KST collision.

No fixture text is a real company announcement. Public HTTP validation is recorded
separately; these tests must never depend on today's network or trading session.
"""
from datetime import datetime, timedelta, timezone
import json

import pytest

from week04.tests import test_live_evidence as fixtures
from week04.trading.llm_decision.sources import snapshot_after_polls


KST = timezone(timedelta(hours=9))
RSS_TIME = datetime(2026, 11, 10, 10, tzinfo=timezone.utc)
HTML_TIME = RSS_TIME.replace(tzinfo=KST)


@pytest.fixture
def site():
    value = fixtures.LiveEvidenceTests('runTest')
    value.setUp()
    value.now = datetime(2026, 11, 10, 13, tzinfo=KST)
    yield value
    value.tearDown()


def install(site, times, documents):
    rows = []
    for index, (rss_time, html_time) in enumerate(times):
        url = fixtures.URL + str(index)
        rows.append(fixtures.item(url=url, published=rss_time))
        site.responses[url] = (documents[index](published=html_time), 'text/html')
    site.responses[fixtures.FEED] = (fixtures.rss(rows), 'application/rss+xml')


def source_result(collector):
    return collector.summary()['last_collection']['sources'][0]


def test_two_future_rss_items_are_recovered_only_after_both_html_verifications(site):
    install(site, [(RSS_TIME, HTML_TIME)] * 2, [fixtures.newsroom_article] * 2)
    collector = site.collector()
    snapshot = collector.poll_once()
    result = source_result(collector)
    assert result['source_status'] == snapshot.coverage == 'COMPLETE'
    assert result['future_dated_items'] == result['timestamp_recovered_items'] == 2
    assert result['quarantined_items'] == 0
    assert len(snapshot.evidence) == 2
    assert set(result['evidence_ids']) == {e.evidence_id for e in snapshot.evidence}
    assert all(e.published_at == HTML_TIME and e.first_seen_at == site.now for e in snapshot.evidence)
    assert collector.select_snapshot(site.now - timedelta(microseconds=1)) is None
    assert len(site.logger.store.records('w4_live_document_verification')) == 2
    assert all(r['payload']['timestamp_basis'] == 'rss_timezone_collision_verified'
               for r in site.logger.store.records('w4_live_item_verified'))


@pytest.mark.parametrize('collision', [False, True])
def test_genuinely_future_html_is_quarantined_even_if_labels_collide(site, collision):
    future = site.now + timedelta(hours=1)
    rss_time = future.replace(tzinfo=timezone.utc) if collision else future
    install(site, [(rss_time, future)], [fixtures.newsroom_article])
    collector = site.collector()
    snapshot = collector.poll_once()
    assert snapshot.coverage == 'INCOMPLETE' and not snapshot.evidence
    assert source_result(collector)['status'] == 'PARTIAL'
    record = site.logger.store.records('w4_live_item_quarantined')[0]['payload']
    assert record['status'] == 'QUARANTINED'
    assert record['reason'] == 'rss_publication_time_invalid'
    assert not site.logger.store.records('w4_live_document_verification')


@pytest.mark.parametrize('bad_first', [False, True])
def test_bad_article_cannot_discard_or_prevent_a_valid_sibling(site, bad_first):
    past = site.now - timedelta(minutes=10)
    times = [(past, past), (past, past - timedelta(days=1))]
    if bad_first:
        times.reverse()
    install(site, times, [fixtures.newsroom_article] * 2)
    collector = site.collector()
    snapshot = collector.poll_once()
    result = source_result(collector)
    assert len(snapshot.evidence) == result['documents_verified'] == 1
    assert result['source_status'] == 'PARTIAL' and result['quarantined_items'] == 1
    assert snapshot.coverage == 'INCOMPLETE'
    assert snapshot.missing_sources == ['SAMSUNG_NEWSROOM_KR']


@pytest.mark.parametrize('field', ['title', 'pubDate', 'link'])
def test_missing_required_field_is_isolated_not_an_unhandled_source_failure(site, field):
    past = site.now - timedelta(minutes=10)
    bad = fixtures.item(published=past)
    del bad[field]
    site.responses[fixtures.FEED] = (fixtures.rss([bad, fixtures.item(published=past)]), 'text/xml')
    site.responses[fixtures.URL] = (fixtures.newsroom_article(published=past), 'text/html')
    collector = site.collector()
    snapshot = collector.poll_once()
    assert snapshot.coverage == 'INCOMPLETE' and len(snapshot.evidence) == 1
    assert source_result(collector)['quarantined_items'] == 1
    assert source_result(collector)['status'] == 'PARTIAL'


def test_collision_requires_exact_title_not_a_substring(site):
    install(site, [(RSS_TIME, HTML_TIME)], [fixtures.newsroom_article])
    url = fixtures.URL + '0'
    site.responses[url] = (fixtures.newsroom_article(
        title=fixtures.TITLE + ' unrelated extension', published=HTML_TIME), 'text/html')
    collector = site.collector()
    assert collector.poll_once().coverage == 'INCOMPLETE'
    assert source_result(collector)['reason'] == 'article_title_unverified'


def test_collision_cannot_override_inconsistent_html_metadata(site):
    install(site, [(RSS_TIME, HTML_TIME)], [fixtures.newsroom_article])
    url = fixtures.URL + '0'
    raw, mime = site.responses[url]
    raw = raw.replace(b'</head>', (
        '<meta property="article:published_time" content="' + RSS_TIME.isoformat() + '"></head>').encode())
    site.responses[url] = raw, mime
    collector = site.collector()
    assert collector.poll_once().coverage == 'INCOMPLETE'
    assert source_result(collector)['reason'] == 'article_publication_time_mismatch'


def test_publication_only_revision_is_versioned_without_backdating_availability(site):
    collector = site.collector()
    spec = dict(event_id='same-article', source='SAMSUNG_NEWSROOM_KR', document_type='NEWS',
                source_reference=fixtures.URL, text='synthetic test', relevant_facts=[],
                verified=True, verification_reference='same-provenance', asset_id='SAMSUNG_ELECTRONICS')
    old = collector.builder.ingest(**spec, published_at=site.now - timedelta(minutes=1))
    first_seen = site.now
    site.now += timedelta(seconds=60)
    revised = collector.builder.ingest(**spec, published_at=HTML_TIME)
    assert revised.content_version == old.content_version + 1
    assert revised.content_hash == old.content_hash and revised.evidence_id != old.evidence_id
    assert old.first_seen_at == first_seen and revised.first_seen_at == site.now
    assert collector.builder.ingest(**spec, published_at=HTML_TIME) == revised
    before = collector.builder.snapshot(first_seen, first_seen - timedelta(days=1))
    after = collector.builder.snapshot(site.now, first_seen - timedelta(days=1))
    assert before.evidence[0] == old and after.evidence[0] == revised


def test_recovered_item_repoll_keeps_original_first_seen_and_cached_evidence(site):
    install(site, [(RSS_TIME, HTML_TIME)], [fixtures.newsroom_article])
    collector = site.collector()
    first = collector.poll_once()
    site.now += timedelta(seconds=60)
    again = collector.poll_once()
    assert first.evidence == again.evidence
    assert len(site.logger.store.records('w4_evidence')) == 1


@pytest.mark.parametrize('status', ['PARTIAL', 'FAILED', 'UNRECOGNIZED'])
def test_required_noncomplete_source_remains_incomplete(site, status):
    collector = site.collector()
    snapshot = snapshot_after_polls(collector.builder, site.now, site.now - timedelta(days=1),
        [{'source': 'required', 'required': True, 'status': status}])
    assert snapshot.coverage == 'INCOMPLETE' and snapshot.missing_sources == ['required']


def test_verified_empty_feed_is_complete_and_transport_failure_is_failed(site):
    site.responses[fixtures.FEED] = (fixtures.rss(), 'text/xml')
    collector = site.collector()
    assert collector.poll_once().coverage == source_result(collector)['status'] == 'COMPLETE'
    site.responses[fixtures.FEED] = TimeoutError('PRIVATE_API_TOKEN=do-not-log')
    assert collector.poll_once().coverage == 'INCOMPLETE'
    assert source_result(collector)['status'] == 'FAILED'
    assert 'PRIVATE_API_TOKEN' not in json.dumps(collector.summary())
