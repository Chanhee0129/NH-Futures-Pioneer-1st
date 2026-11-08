"""Point-in-time corporate evidence and original quant observation references."""
import json
from week04.llm_decision.decision_schema import EvidenceSnapshot, ThesisAnalysis, wire
from week04.llm_decision.decision_logger import instant, digest
from week04.llm_decision.evidence_builder import EvidenceBuilder
from week04.llm_decision import earnings_analyzer as stage_a
from .prompts import ANALYSIS_SYSTEM, PROMPT_VERSION
from .output_schema import bind_evidence_ids
from .market_context import MarketContextBuilder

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
        from week04.llm_decision.sources import poll_rss
        return poll_rss(self.collector, **kwargs)

    def snapshot_after_polls(self, knowledge_cutoff, results):
        from week04.llm_decision.sources import snapshot_after_polls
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
        if self.mode != 'MOCK' and candidate['data_kind'] == 'synthetic':
            raise ValueError('Synthetic candidate in SHADOW')
        if external is None:
            external = EvidenceSnapshot(asof=now, knowledge_cutoff=candidate['model']['fitted_at'], evidence=[], events=[],
                coverage='COMPLETE' if self.mode == 'MOCK' else 'INCOMPLETE',
                missing_sources=[] if self.mode == 'MOCK' else ['external_evidence_not_configured'])
        external = EvidenceSnapshot.model_validate(external)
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
        snapshot = EvidenceSnapshot(asof=self.now(), knowledge_cutoff=external.knowledge_cutoff,
            evidence=[x for x in external.evidence if x.evidence_id != e.evidence_id]+[e], events=external.events,
            coverage='INCOMPLETE' if missing else external.coverage, missing_sources=missing)
        return snapshot, market
