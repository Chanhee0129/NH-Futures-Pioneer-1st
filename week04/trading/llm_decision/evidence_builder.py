"""Prospective evidence ingestion; publication and collection availability are separate."""
from __future__ import annotations

import hashlib
import io
from datetime import datetime
from urllib import request, parse
from .decision_schema import Evidence, EvidenceSnapshot, MaterialEvent, wire
from .decision_logger import digest, instant, canonical
from week04.trading.riskcollector.llm import NoRedirect


def download(url, *, max_bytes=8_000_000):
    parsed = parse.urlsplit(url)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError('Evidence URLs must use HTTPS without credentials')
    # URL allowlisting is supplied by the source manifest, never by an LLM.
    with request.build_opener(NoRedirect()).open(request.Request(url, headers={
            'User-Agent': 'NH-Pioneer-Evidence/1.0'}), timeout=15) as response:
        raw = response.read(max_bytes + 1)
        if len(raw) > max_bytes:
            raise ValueError('Document too large')
        return raw, response.headers.get_content_type()


def extract_text(raw, content_type):
    if content_type == 'application/pdf' or raw.startswith(b'%PDF'):
        from pypdf import PdfReader
        text = '\n'.join(page.extract_text() or '' for page in PdfReader(io.BytesIO(raw)).pages)
    elif 'html' in content_type:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(raw, 'html.parser')
        for tag in soup(['script', 'style', 'nav', 'footer']):
            tag.decompose()
        text = soup.get_text(' ', strip=True)
    else:
        text = raw.decode('utf-8-sig')
    if not text.strip():
        raise ValueError('Empty document or scanned PDF; extraction verification required')
    return text.strip()


class EvidenceBuilder:
    def __init__(self, logger):
        self.log, self.store = logger, logger.store

    def market(self, observation, *, synthetic=False):
        """Record quant observations as citable facts, never LLM-inferred measurements."""
        from .decision_schema import MarketObservation
        market = MarketObservation.model_validate(observation)
        return self.ingest(event_id='quant-market-observation', source='QUANT_ENGINE',
            document_type='MARKET', published_at=market.observed_at,
            source_reference=market.source_reference, text=canonical(wire(market)),
            relevant_facts=[], verified=True, verification_reference=market.source_reference,
            synthetic=synthetic)

    def ingest(self, *, event_id, source, document_type, published_at, source_reference,
               text, relevant_facts, verified=False, verification_reference='', synthetic=False,
               raw_hash=None, asset_id=None):
        now = instant(self.store.clock())
        published = instant(published_at) if isinstance(published_at, str) else published_at
        if published.tzinfo is None or published > now:
            raise ValueError('Publication must be established and cannot be in the future')
        if verified and not verification_reference:
            raise ValueError('Verification provenance is required')
        if not all(fact in text for fact in relevant_facts):
            raise ValueError('Facts must be exact source excerpts; LLM cannot certify facts')
        sha = raw_hash or hashlib.sha256(text.encode('utf-8')).hexdigest()
        logical = digest([event_id, source, document_type, source_reference])
        prior = [Evidence.model_validate(r['payload']) for r in self.store.records('w4_evidence')
                 if r['payload'].get('event_id') == event_id and
                 digest([r['payload']['event_id'], r['payload']['source'], r['payload']['document_type'],
                         r['payload']['source_reference']]) == logical]
        signature = [sha, text, relevant_facts, verified, verification_reference, synthetic, asset_id,
                     instant(published.isoformat()).isoformat()]
        last = max(prior, key=lambda e: e.content_version) if prior else None
        if last and signature == [last.content_hash, last.text, last.relevant_facts, last.verified,
                                  last.verification_reference, last.synthetic, last.asset_id,
                                  instant(last.published_at.isoformat()).isoformat()]:
            return last
        version = max((e.content_version for e in prior), default=0)+1
        eid = 'ev_' + digest([logical, *signature, version])[:32]
        record = Evidence(asset_id=asset_id, evidence_id=eid, event_id=event_id, source=source, document_type=document_type,
            published_at=published, first_seen_at=now, content_hash=sha,
            content_version=version,
            relevant_facts=relevant_facts, source_reference=source_reference, text=text,
            verified=verified, verification_reference=verification_reference, synthetic=synthetic)
        self.log.write('evidence', record, record_id=eid)
        return record

    def event(self, *, event_id, expected_at, required, status, evidence_ids=(), source_reference, asset_id=None):
        event = MaterialEvent(asset_id=asset_id, event_id=event_id, expected_at=expected_at, required=required,
            observed_at=self.store.clock(), status=status, evidence_ids=list(evidence_ids),
            source_reference=source_reference)
        # Repeated polls don't replace original availability or create new semantic versions.
        states = [MaterialEvent.model_validate(r['payload']) for r in self.store.records('w4_event')
                  if r['payload']['event_id'] == event_id]
        previous = max(states, key=lambda e: e.version) if states else None
        semantic = lambda e: {k: v for k, v in wire(e).items() if k not in {'observed_at', 'version'}}
        if previous and semantic(previous) == semantic(event):
            return previous
        event = event.model_copy(update={'version': previous.version+1 if previous else 1})
        self.log.write('event', event)
        return event

    def collect(self, spec, *, fetch=download):
        """Collect a configured official/news/consensus document, never guess a release URL.

        spec supplies independently verified published_at, event_id and approved URL.
        Optional selector excerpts establish relevant_facts; unverified text cannot veto.
        """
        base = {k: spec[k] for k in ('event_id', 'expected_at', 'required', 'source_reference')}
        base['asset_id'] = spec.get('asset_id')
        try:
            raw, mime = fetch(spec['source_reference'])
        except Exception as exc:
            self.log.write('collection_error', {'event_id': spec['event_id'], 'error_type': type(exc).__name__})
            return self.event(**base, status='DOWNLOAD_FAILED')
        try:
            text = extract_text(raw, mime)
            evidence = self.ingest(**{k: spec[k] for k in ('event_id', 'source', 'document_type',
                'published_at', 'source_reference')}, text=text,
                relevant_facts=spec.get('relevant_facts', []), verified=spec.get('verified', False),
                verification_reference=spec.get('verification_reference', ''),
                asset_id=spec.get('asset_id'),
                raw_hash=hashlib.sha256(raw).hexdigest())
        except Exception as exc:
            self.log.write('collection_error', {'event_id': spec['event_id'], 'error_type': type(exc).__name__})
            return self.event(**base, status='PARSE_FAILED')
        return self.event(**base, status='REVIEWED' if evidence.verified else 'RELEASED_MISSING',
                          evidence_ids=[evidence.evidence_id])

    def snapshot(self, asof, knowledge_cutoff, *, coverage='COMPLETE', missing_sources=(), asset_id=None):
        asof = instant(asof) if isinstance(asof, str) else asof
        latest = {}
        for row in self.store.records('w4_evidence'):
            e = Evidence.model_validate(row['payload'])
            if asset_id is not None and e.asset_id != asset_id and not (asset_id == 'NAVER' and e.asset_id is None):
                continue
            if max(e.published_at, e.first_seen_at) <= asof:
                key = (e.event_id, e.source, e.document_type, e.source_reference)
                if key not in latest or e.content_version > latest[key].content_version:
                    latest[key] = e
        events = {}
        for row in self.store.records('w4_event'):
            event = MaterialEvent.model_validate(row['payload'])
            if asset_id is not None and event.asset_id != asset_id and not (asset_id == 'NAVER' and event.asset_id is None):
                continue
            if event.observed_at <= asof and (event.event_id not in events or
                    event.version > events[event.event_id].version):
                events[event.event_id] = event
        return EvidenceSnapshot(asset_id=asset_id, asof=asof, knowledge_cutoff=knowledge_cutoff,
            evidence=sorted(latest.values(), key=lambda e: e.evidence_id),
            events=sorted(events.values(), key=lambda e: e.event_id),
            coverage=coverage, missing_sources=list(missing_sources))


def pending_reason(snapshot):
    if snapshot.coverage != 'COMPLETE' or snapshot.missing_sources:
        return 'REQUIRED_COLLECTION_FAILED'
    for event in snapshot.events:
        if event.required and (event.status in {'RELEASED_MISSING', 'DOWNLOAD_FAILED', 'PARSE_FAILED'} or
                (event.status == 'SCHEDULED' and event.expected_at <= snapshot.asof)):
            return 'MATERIAL_EVENT_UNAVAILABLE'
    return None
