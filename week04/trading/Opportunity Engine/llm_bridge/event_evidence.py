"""Point-in-time corporate evidence and original quant observation references."""
import json
from week04.trading.llm_decision.decision_schema import EvidenceSnapshot, ThesisAnalysis, wire
from week04.trading.llm_decision.decision_logger import instant, digest
from week04.trading.llm_decision.evidence_builder import EvidenceBuilder
from week04.trading.llm_decision import earnings_analyzer as stage_a
from .prompts import ANALYSIS_SYSTEM, PROMPT_VERSION
from .output_schema import bind_evidence_ids
from .market_context import MarketContextBuilder
from week04.trading.llm_decision.assets import candidate_identity, validate_snapshot_company

class EventEvidenceBuilder:
    def __init__(self, logger, *, mode='SHADOW', max_evidence_age_seconds=120):
        self.log, self.mode, self.max_evidence_age = logger, mode, max_evidence_age_seconds
        self.collector = EvidenceBuilder(logger)

    def now(self):
        return instant(self.log.store.clock())

    def collect(self, spec, **kwargs):
        """Fetch a configured published HTTPS document using the existing collector."""
        return self.collector.collect(spec, **kwargs)

    def poll(self, **kwargs):
        from week04.trading.llm_decision.sources import poll_rss
        return poll_rss(self.collector, **kwargs)

    def snapshot_after_polls(self, knowledge_cutoff, results):
        from week04.trading.llm_decision.sources import snapshot_after_polls
        return snapshot_after_polls(self.collector, self.now(), knowledge_cutoff, results)

    @staticmethod
    def novelty(snapshot):
        return {e.evidence_id: 'NEWLY_PUBLISHED' if e.published_at > snapshot.knowledge_cutoff else 'PREVIOUSLY_PUBLIC'
                for e in snapshot.evidence if e.document_type != 'MARKET'}

    def analyze(self, snapshot, market, provider, valid_until):
        """Reuse a thesis only when event versions AND market context are identical.

        A repeated headline with a changed frozen baseline or new prices must be
        reconsidered. Cached records keep their original asof; only the returned
        copy is rebound to the current validated PIT snapshot.
        """
        key = 'spread-event-analysis:'+digest([snapshot.knowledge_cutoff.isoformat(),
            [wire(e) for e in snapshot.evidence], [wire(e) for e in snapshot.events],
            market, provider.model_version, PROMPT_VERSION, ANALYSIS_SYSTEM, self.mode])
        cached = self.log.cached(key)
        if cached and instant(cached['analysis']['evidence_asof']) <= snapshot.asof:
            analysis = stage_a.validate_analysis({**cached['analysis'], 'evidence_asof': snapshot.asof.isoformat()}, snapshot)
            if analysis.convergence is None:
                raise ValueError('Intraday convergence assessment is required')
            return analysis, True, key
        if not self.log.claim(key, self.now()):
            raise RuntimeError('ANALYSIS_IN_PROGRESS')
        try:
            raw = provider.complete('earnings_analysis', ANALYSIS_SYSTEM,
                {'evidence_asof': snapshot.asof.isoformat(), 'knowledge_cutoff': snapshot.knowledge_cutoff.isoformat(),
                 'evidence': [wire(e) for e in snapshot.evidence], 'events': [wire(e) for e in snapshot.events],
                 'novelty': self.novelty(snapshot), 'market': market},
                bind_evidence_ids(ThesisAnalysis, [e.evidence_id for e in snapshot.evidence]),
                timeout=(valid_until-self.now()).total_seconds())
            analysis = stage_a.validate_analysis(raw, snapshot)
            if analysis.convergence is None:
                raise ValueError('Intraday convergence assessment is required')
            self.log.cache(key, 'spread_event_analysis', {'analysis': wire(analysis),
                'model_version': provider.model_version, 'prompt_version': PROMPT_VERSION})
            return analysis, False, key
        finally:
            self.log.release(key)

    def freeze(self, candidate, history, external):
        now = self.now()
        identity = candidate_identity(candidate)
        if self.mode != 'MOCK' and candidate['data_kind'] == 'synthetic':
            raise ValueError('Synthetic candidate in SHADOW')
        if external is None:
            external = EvidenceSnapshot(asset_id=identity['asset_id'], asof=now, knowledge_cutoff=candidate['model']['fitted_at'], evidence=[], events=[],
                coverage='COMPLETE' if self.mode == 'MOCK' else 'INCOMPLETE',
                missing_sources=[] if self.mode == 'MOCK' else ['external_evidence_not_configured'])
        external = EvidenceSnapshot.model_validate(external)
        validate_snapshot_company(external, identity)
        if external.asof > now or external.knowledge_cutoff > instant(candidate['created_at']):
            raise ValueError('Future evidence/cutoff')
        if self.mode != 'MOCK' and any(e.synthetic for e in external.evidence):
            raise ValueError('Synthetic external evidence in SHADOW')
        missing = list(external.missing_sources)
        if (now-external.asof).total_seconds() > self.max_evidence_age:
            missing.append('external_evidence_snapshot_stale')
        market = MarketContextBuilder().build(candidate, history)
        if market['status'] == 'UNKNOWN':
            raise ValueError('Candidate market context is incomplete')
        body = json.dumps(market, ensure_ascii=False, sort_keys=True, allow_nan=False)
        e = EvidenceBuilder(self.log).ingest(event_id='native-market:'+candidate['model']['model_id'],
            source='OPPORTUNITY_ENGINE', document_type='MARKET', published_at=market['observed_at'],
            source_reference=market['source_reference'], text=body, relevant_facts=[], verified=True,
            verification_reference=market['source_reference'], synthetic=candidate['data_kind'] == 'synthetic')
        snapshot = EvidenceSnapshot(asset_id=identity['asset_id'], asof=self.now(), knowledge_cutoff=external.knowledge_cutoff,
            evidence=[x for x in external.evidence if x.evidence_id != e.evidence_id]+[e], events=external.events,
            coverage='INCOMPLETE' if missing else external.coverage, missing_sources=missing)
        return snapshot, market

    def packet(self, candidate, external):
        """Final-design input freezes at original candidate reception, not model completion."""
        from hashlib import sha256
        from .schemas import EventDocument, EvidencePacket
        from .market_context import snapshot_id
        asof = instant(candidate['created_at'])
        identity = candidate_identity(candidate)
        if external is None:
            external = EvidenceSnapshot(asset_id=identity['asset_id'], asof=asof, knowledge_cutoff=candidate['model']['fitted_at'], evidence=[], events=[],
                coverage='COMPLETE' if self.mode == 'MOCK' else 'INCOMPLETE',
                missing_sources=[] if self.mode == 'MOCK' else ['required_source_monitor_not_configured'])
        ext = EvidenceSnapshot.model_validate(external)
        validate_snapshot_company(ext, identity)
        if ext.asof > asof or ext.knowledge_cutoff > asof:
            raise ValueError('External state is later than candidate reception')
        documents = []
        for e in sorted(ext.evidence, key=lambda x: x.evidence_id):
            if self.mode != 'MOCK' and e.synthetic:
                raise ValueError('Synthetic document in SHADOW')
            if e.document_type == 'MARKET':
                continue  # Market provenance is rebuilt from the actual frozen candidate only.
            documents.append(EventDocument(evidence_id=e.evidence_id, event_id=e.event_id, source=e.source,
                url=e.source_reference, document_type=e.document_type, published_at=e.published_at,
                first_seen_at=e.first_seen_at, collected_at=e.first_seen_at, content_hash=e.content_hash,
                version=e.content_version, excerpt_range=(0, len(e.text)), asset=identity['asset_id'],
                novelty='NEW' if e.published_at > ext.knowledge_cutoff else 'REPEATED',
                material_status='REVIEWED' if e.verified else 'UNVERIFIED', verified=e.verified, synthetic=e.synthetic, text=e.text))
        row = candidate['snapshot']
        if instant(row['observed_at']) != asof:
            raise ValueError('Market snapshot reception mismatch')
        if self.mode != 'MOCK' and row['data_kind'] == 'synthetic':
            raise ValueError('Synthetic market in SHADOW')
        body = json.dumps(row, sort_keys=True, ensure_ascii=False, allow_nan=False)
        sid = snapshot_id(row)
        published = max(instant(row[role]['quote_time']) for role in ('naver', 'index'))
        documents.append(EventDocument(evidence_id=sid, event_id=sid, source=row['source'],
            url='market:'+row['source']+':'+sid, document_type='MARKET', published_at=published,
            first_seen_at=asof, collected_at=asof, content_hash=sha256(body.encode()).hexdigest(), version=1,
            excerpt_range=(0, len(body)), asset=identity['asset_id']+'_INDEX_PAIR', novelty='UNKNOWN', material_status='REVIEWED',
            verified=True, synthetic=row['data_kind'] == 'synthetic', text=body))
        verified_ids = {d.evidence_id for d in documents if d.verified}
        released_missing = any(e.required and (e.status in {'RELEASED_MISSING', 'DOWNLOAD_FAILED', 'PARSE_FAILED'} or
            (e.status == 'REVIEWED' and (not e.evidence_ids or not set(e.evidence_ids) <= verified_ids))) for e in ext.events)
        missing = list(ext.missing_sources)
        if (asof-ext.asof).total_seconds() > self.max_evidence_age:
            missing.append('source_monitor_snapshot_stale')
        status = ('MATERIAL_UNRESOLVED' if released_missing else 'SYSTEM_UNAVAILABLE' if missing or ext.coverage != 'COMPLETE'
                  else 'REVIEWED' if any(d.document_type != 'MARKET' for d in documents) else 'NO_NEW_EVENT')
        packet = EvidencePacket(asset_context=identity, as_of=asof, knowledge_cutoff=ext.knowledge_cutoff, documents=documents,
            events=ext.events, material_status=status, missing_sources=missing)
        self.log.write('evidence_memos', {'kind': 'point_in_time_packet', 'candidate_id': candidate['candidate_id'],
            'packet': wire(packet), 'collection_time_basis': 'Document collected_at is its recorded first capture, not a fabricated refresh.'})
        return packet
