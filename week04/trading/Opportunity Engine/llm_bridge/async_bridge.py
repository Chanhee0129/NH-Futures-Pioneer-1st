"""Candidate-event-only worker. No network or evidence reads on the market callback."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy

from week04.trading.llm_decision.decision_logger import digest, instant
from week04.trading.llm_decision.decision_schema import EvidenceSnapshot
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


class AsyncDecisionBridge:
    """Bounded queue, one inference worker, owner-loop-only engine mutation.

    A timed-out synchronous network call is still awaited before starting another;
    transport timeouts bound it and prevent accumulating orphan inference threads.
    The receiver continues running while that thread finishes.
    """
    def __init__(self, engine, reviewer, emit, *, evidence_loader=lambda: None):
        import asyncio
        from .decision_adapter import FinalDecisionAdapter
        self.engine, self.reviewer, self.emit = engine, reviewer, emit
        self.evidence_loader = evidence_loader
        self.queue, self.completed = asyncio.Queue(maxsize=1), asyncio.Queue(maxsize=1)
        self.seen, self.loop, self.worker, self.closing = {}, None, None, False
        self.adapter = FinalDecisionAdapter(engine, reviewer, emit)

    def _owner(self):
        import asyncio
        loop = asyncio.get_running_loop()
        if self.loop is not loop:
            raise RuntimeError('Engine mutation requires its single owning event loop')

    def start(self):
        import asyncio
        if self.loop is not None:
            self._owner()
            return
        self.loop = asyncio.get_running_loop()
        self.worker = self.loop.create_task(self._worker(), name='llm-spread-validator')

    def submit(self, candidate):
        self._owner()
        if self.closing or self.engine.pending_candidate != candidate:
            return False
        cid, fingerprint = candidate['candidate_id'], digest(candidate)
        if cid in self.seen:
            if self.seen[cid] != fingerprint:
                raise ValueError('Candidate ID changed contents')
            return False
        self.seen[cid] = fingerprint
        if self.queue.full():
            self.reviewer.log.write('blocked_reasons', {'candidate_id': cid, 'reason': 'INFERENCE_QUEUE_FULL'})
            return False
        self.queue.put_nowait((deepcopy(candidate), self.engine.config, tuple(self.engine.history)))
        return True

    def _review(self, candidate, config, history):
        # Snapshot I/O also runs off the websocket receive loop. Reject state newer
        # than the frozen candidate instead of silently leaking future evidence.
        external = self.evidence_loader()
        result = self.reviewer.review(candidate, config, history, external)
        result['response_received_at'] = self.reviewer.now().isoformat()
        return result

    async def _worker(self):
        import asyncio
        while True:
            job = await self.queue.get()
            if job is None:
                self.queue.task_done()
                return
            candidate, config, history = job
            try:
                inference = asyncio.create_task(asyncio.to_thread(self._review, candidate, config, history))
                remaining = max(0, (instant(candidate['expires_at'])-self.reviewer.now()).total_seconds())
                try:
                    result = await asyncio.wait_for(asyncio.shield(inference), timeout=remaining)
                except asyncio.TimeoutError:
                    result = {'candidate_id': candidate['candidate_id'], 'status': 'EXPIRED',
                        'decision': None, 'orders_sent': 0, 'execution_allowed': False}
                    self.reviewer.log.write('blocked_reasons', result)
                    await self.completed.put(result)
                    # Do not approve its later response or start parallel orphan calls.
                    try:
                        await inference
                    except Exception:
                        pass
                    self.queue.task_done()
                    continue
            except Exception as exc:
                result = {'candidate_id': candidate['candidate_id'], 'status': 'SYSTEM_UNAVAILABLE',
                    'error_type': type(exc).__name__, 'decision': None, 'orders_sent': 0, 'execution_allowed': False}
                self.reviewer.log.write('blocked_reasons', result)
            await self.completed.put(result)
            self.queue.task_done()

    def poll(self, received_at):
        self._owner()
        while not self.completed.empty():
            result = self.completed.get_nowait()
            try:
                self.adapter.apply(result, max(received_at, self.reviewer.now()))
            except Exception as exc:
                row = {'status': 'SYSTEM_UNAVAILABLE', 'candidate_id': result['candidate_id'],
                       'error_type': type(exc).__name__, 'orders_sent': 0}
                self.reviewer.log.write('blocked_reasons', row)
                self.emit(row)
            finally:
                self.completed.task_done()

    async def run(self, receive_coroutine):
        self.start()
        try:
            return await receive_coroutine
        finally:
            await self.aclose()

    async def aclose(self):
        import asyncio
        self._owner()
        self.closing = True
        while not self.queue.empty():
            self.queue.get_nowait()
            self.queue.task_done()
        self.queue.put_nowait(None)
        # Drain responses while shutting down so a full result queue cannot deadlock.
        while not self.worker.done():
            self.poll(self.reviewer.now())
            await asyncio.sleep(0.01)
        await self.worker
        self.poll(self.reviewer.now())

    def close(self):
        if self.worker and not self.worker.done():
            raise RuntimeError('Await aclose() before closing the audit log')
