"""Discovery adapters. Failed polls are not equivalent to a successful empty feed."""
from __future__ import annotations

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin, urlsplit
import xml.etree.ElementTree as ET
from .evidence_builder import download
from .assets import candidate_identity, asset_profile, matches_company

NAVER_EARNINGS_URL = 'https://www.navercorp.com/en/investment/earnings'
COMPANY_IR_URLS = {
    'NAVER': NAVER_EARNINGS_URL,
    'SAMSUNG_ELECTRONICS': 'https://www.samsung.com/sec/ir/ir-events-presentations/events/',
    'SK_HYNIX': 'https://news.skhynix.com/en/category/ir/',
}


def discover_naver_earnings(logger, *, fetch=download):
    return discover_company_earnings(logger, asset_id='NAVER', fetch=fetch)


def discover_company_earnings(logger, *, asset_id='SAMSUNG_ELECTRONICS', fetch=download):
    """Discover actual official links. This never asserts that a scheduled release exists."""
    asset_profile(asset_id)
    source_url = COMPANY_IR_URLS[asset_id]
    try:
        raw, _ = fetch(source_url)
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(raw, 'html.parser')
        links = []
        for anchor in soup.find_all('a', href=True):
            href = urljoin(source_url, anchor['href'])
            path = urlsplit(href).path.lower()
            if ('.pdf' in path or path.startswith('/api/article/download/')) and urlsplit(href).scheme == 'https':
                parent = anchor.find_parent('li') or anchor.find_parent(class_='ir-reference__latest') or anchor.parent
                context = parent.get_text(' ', strip=True)
                links.append({'url': href, 'context': context})
        if not links:
            raise ValueError('No parseable official document links; site format may have changed')
        result = {'status': 'OK', 'asset_id': asset_id, 'source': source_url, 'first_seen_at': logger.store.clock(),
                  'documents': links, 'publication_timestamp_status': 'VERIFY_PER_DOCUMENT'}
    except Exception as exc:
        result = {'status': 'FAILED', 'asset_id': asset_id, 'source': source_url, 'error_type': type(exc).__name__}
    logger.write('source_discovery', result)
    return result


def poll_rss(builder, *, url, source, document_type='NEWS', required=True, fetch=download,
             asset_id='NAVER', candidate=None):
    """Ingest RSS items, including official disclosures or licensed consensus feeds.

    Published times must be present and aware. Feed snippets are unverified until
    their underlying document is fetched and checked via EvidenceBuilder.collect.
    A successful empty company filter is not a required-collection failure.
    Pass candidate for live use; the NAVER default preserves older collectors only.
    """
    if candidate is not None:
        asset_id = candidate_identity(candidate)['asset_id']
    asset_profile(asset_id)
    try:
        raw, _ = fetch(url)
        root = ET.fromstring(raw)
        if root.tag != 'rss' or root.find('channel') is None:
            raise ValueError('Expected RSS 2.0 channel')
        ids = []
        for item in root.findall('./channel/item'):
            title, description = item.findtext('title', ''), item.findtext('description', '')
            text = title+'\n'+description
            if not matches_company(text, asset_id):
                continue
            published = parsedate_to_datetime(item.findtext('pubDate', ''))
            if published.tzinfo is None:
                raise ValueError('RSS publication time is not timezone-aware')
            link = item.findtext('link', '')
            if urlsplit(link).scheme != 'https':
                raise ValueError('RSS item needs an HTTPS source reference')
            eid = builder.ingest(event_id=item.findtext('guid') or link, source=source,
                document_type=document_type, published_at=published, source_reference=link,
                text=text, relevant_facts=[title] if title else [], verified=False, asset_id=asset_id)
            ids.append(eid.evidence_id)
        result = {'source': source, 'asset_id': asset_id, 'status': 'OK' if ids else 'NO_RELEVANT_ITEMS', 'evidence_ids': ids,
                  'required': required, 'checked_at': builder.store.clock()}
    except Exception as exc:
        result = {'source': source, 'asset_id': asset_id, 'status': 'FAILED', 'evidence_ids': [], 'required': required,
                  'checked_at': builder.store.clock(), 'error_type': type(exc).__name__}
    builder.log.write('source_poll', result)
    return result


def snapshot_after_polls(builder, asof, knowledge_cutoff, poll_results, *, asset_id=None):
    identities = {p['asset_id'] for p in poll_results if p.get('asset_id')}
    if len(identities) > 1 or (asset_id and identities and identities != {asset_id}):
        raise ValueError('Publish each company in its own evidence snapshot')
    asset_id = asset_id or next(iter(identities), None)
    complete = {'COMPLETE', 'OK', 'NO_RELEVANT_ITEMS'}
    missing = [p['source'] for p in poll_results if p['required'] and p['status'] not in complete]
    return builder.snapshot(asof, knowledge_cutoff, coverage='INCOMPLETE' if missing else 'COMPLETE',
                            missing_sources=missing, asset_id=asset_id)


def publish_snapshot(snapshot, destination):
    """Atomically publish the collector's PIT snapshot for the optional live reader.

    The collector must account for every required source in coverage/missing_sources;
    this writer neither refreshes timestamps nor grants verification to documents.
    """
    import os
    from pathlib import Path
    from tempfile import NamedTemporaryFile
    from .decision_schema import EvidenceSnapshot
    snapshot = EvidenceSnapshot.model_validate(snapshot)
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(mode='w', encoding='utf-8', dir=destination.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(snapshot.model_dump_json(indent=2)+'\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, destination)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()
