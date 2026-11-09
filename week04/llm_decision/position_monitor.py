"""Non-blocking position reviews; the quant timer always retains exit control."""
from concurrent.futures import ThreadPoolExecutor
from .decision_guard import forced_position_action
from .decision_logger import digest
from .decision_schema import wire
from .evidence_builder import pending_reason


class PositionMonitor:
    """Call tick on the quant timer/event loop; model work runs on a separate thread.

    The supplied controller owns existing order locks, recovery and exits. This
    monitor only records LLM exit proposals; it does not independently send orders.
    """
    def __init__(self, engine, controller):
        self.engine, self.controller = engine, controller
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='naver-thesis-review')
        self.jobs, self.seen = {}, {}

    def tick(self, position_id, snapshot):
        position = self.controller.latest_position(position_id)
        control, reason = forced_position_action(position, self.engine.now())
        if control == 'RECOVER_LEGS':
            self.controller.recover_legs(position, reason)
            return control
        if control == 'FORCE_EXIT':
            self.controller.force_exit(position, reason)
            return control
        future = self.jobs.get(position_id)
        if future:
            if not future.done():
                return 'REVIEW_RUNNING'
            result = future.result()
            del self.jobs[position_id]
            # KEEP never cancels or resets risk state. Recommendation is consumed
            # only by the existing paired exit policy after its own current checks.
            if result.action == 'EXIT_RECOMMEND':
                self.controller.record_exit_recommendation(position, result)
        key = digest({'events': [wire(e) for e in snapshot.events],
            'external_evidence': [wire(e) for e in snapshot.evidence if e.document_type != 'MARKET'],
            'pending': pending_reason(snapshot)})
        if self.seen.get(position_id) == key:
            return 'NO_NEW_EVENT'
        self.seen[position_id] = key
        self.jobs[position_id] = self.pool.submit(self.engine.review_position, position, snapshot)
        return 'REVIEW_QUEUED'

    def close(self):
        self.pool.shutdown(wait=True, cancel_futures=True)
