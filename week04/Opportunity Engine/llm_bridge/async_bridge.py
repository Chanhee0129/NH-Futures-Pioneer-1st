"""Candidate-event-only worker. No network or evidence reads on the market callback."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy

from week04.llm_decision.decision_logger import digest, instant
from week04.llm_decision.decision_schema import EvidenceSnapshot
from .decision_adapter import DecisionAdapter


class AsyncBridge:
    def __init__(self, engine, reviewer, emit, *, evidence_loader=lambda: None):
        self.engine, self.reviewer, self.emit = engine, reviewer, emit
        self.evidence_loader = evidence_loader
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='spread-validator')
        self.jobs, self.seen = {}, {}
        self.adapter = DecisionAdapter(engine, reviewer, emit)

    def submit(self, candidate):
        """Call only from an original engine `candidate` event. Never from price ticks."""
        if self.engine.pending_candidate != candidate:
            raise ValueError('Candidate is not the active native quant proposal')
        cid, fingerprint = candidate['candidate_id'], digest(candidate)
        if cid in self.seen:
            if self.seen[cid] != fingerprint:
                raise ValueError('Candidate ID changed contents')
            return False
        # At most one running job plus the newest candidate waiting behind it.
        # A running old request is bounded by its own original TTL.
        for old_id, future in list(self.jobs.items()):
            if future.cancel():
                del self.jobs[old_id]
        self.seen[cid] = fingerprint
        self.jobs[cid] = self.pool.submit(self._review, deepcopy(candidate),
            self.engine.config, tuple(self.engine.history))
        return True

    def _review(self, candidate, config, history):
        if self.reviewer.now() >= instant(candidate['expires_at']):
            return self.reviewer.review(candidate, config, history)
        try:
            external = self.evidence_loader()
            external = EvidenceSnapshot.model_validate(external) if external is not None else None
        except (OSError, ValueError, TypeError):
            external = EvidenceSnapshot(asof=self.reviewer.now(), knowledge_cutoff=candidate['model']['fitted_at'],
                evidence=[], events=[], coverage='INCOMPLETE', missing_sources=['external_snapshot_read_or_parse_failed'])
        result = self.reviewer.review(candidate, config, history, external)
        result['response_received_at'] = self.reviewer.now().isoformat()
        return result

    def poll(self, received_at):
        """Drain completed responses only. No polling path can submit a model call."""
        for cid, future in list(self.jobs.items()):
            if not future.done():
                continue
            del self.jobs[cid]
            try:
                result = future.result()
                # Actual handling time matters: neither signal time nor historical
                # quote time can make a slow response or an old book current.
                now = max(received_at, self.reviewer.now())
                self.apply(result, now)
            except Exception as exc:
                self.emit({'status': 'llm_review_error', 'candidate_id': cid,
                           'error_type': type(exc).__name__, 'orders_sent': 0})

    def apply(self, result, now):
        return self.adapter.apply(result, now)

    def close(self):
        self.pool.shutdown(wait=True, cancel_futures=True)
