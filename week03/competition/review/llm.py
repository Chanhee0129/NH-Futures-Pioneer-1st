"""Asynchronous, advisory LLM research review (QuantAgent roles, arXiv:2509.09995).

The model reads the deterministic indicator table and writes a structured opinion.
It runs on a worker thread behind a bounded queue: the order loop never waits for
it, and its output is recorded as SHADOW/ADVISORY evidence only. It cannot change
price, quantity, stop, timeout, margin, account or order identifiers because none
of those are taken from its output. Failures and timeouts are recorded as such;
no fixture or empty answer is ever substituted for a model response.

One call covers seven roles: Indicator, Pattern, Trend, Risk analysts, a
Hypothesis Generator, an Event Researcher and a Decision Reviewer.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
import queue
import threading
import time

from pydantic import BaseModel, ConfigDict, Field

PROMPT_VERSION = 'saed-review-v1'
SYSTEM = """You are the research desk of an intraday futures strategy trading ONE micro contract of gold (MGC) or WTI crude (MCL) between 15:00 and 18:00 KST.
A deterministic Python engine has already computed every number in the input and has already decided whether to trade. You never set price, quantity, stop, target, timeout or margin and you cannot veto: your output is advisory evidence recorded next to the trade.
Use ONLY the numbers in the input. Every claim must cite evidence_id values that appear in input.evidence. Do not invent prices, news, events or probabilities. If event input says EVENT_UNVERIFIED or EVENT_API_UNAVAILABLE, the Event Researcher must report that status and must not infer a price direction from events.
Write four role views (Indicator: RSI/MACD/EMA/ATR levels; Pattern: range breaks, retests, range position; Trend: multi-horizon direction and VWAP side; Risk: costs, spread, volatility, time left, loss budget).
Hypothesis Generator: up to three falsifiable market hypotheses for the next 5-60 minutes, each with the observation that would falsify it.
Decision Reviewer: advice SUPPORT, CAUTION, OPPOSE or NO_OPINION about the engine's decision with a confidence in [0,1]. OPPOSE requires at least one cited contradiction; absence of confirmation alone is CAUTION or NO_OPINION, never OPPOSE.
List support, contradiction (each with evidence_id) and unknown (what the data cannot tell). Set as_of to input.as_of and review_id to input.review_id. Be concise."""


class Finding(BaseModel):
    model_config = ConfigDict(extra='forbid')
    evidence_id: str
    statement: str


class RoleView(BaseModel):
    model_config = ConfigDict(extra='forbid')
    role: Literal['Indicator', 'Pattern', 'Trend', 'Risk']
    stance: Literal['SUPPORT', 'CONTRADICT', 'NEUTRAL']
    summary: str
    evidence_ids: list[str]


class MarketHypothesis(BaseModel):
    model_config = ConfigDict(extra='forbid')
    statement: str
    falsifier: str
    horizon_minutes: int


class EventView(BaseModel):
    model_config = ConfigDict(extra='forbid')
    status: Literal['EVENT_VERIFIED', 'EVENT_UNVERIFIED', 'EVENT_API_UNAVAILABLE', 'NO_EVENT_INPUT']
    note: str


class DecisionView(BaseModel):
    model_config = ConfigDict(extra='forbid')
    advice: Literal['SUPPORT', 'CAUTION', 'OPPOSE', 'NO_OPINION']
    confidence: float = Field(ge=0, le=1)
    rationale: str


class Review(BaseModel):
    model_config = ConfigDict(extra='forbid')
    review_id: str
    as_of: str
    roles: list[RoleView]
    hypotheses: list[MarketHypothesis]
    event_researcher: EventView
    decision_reviewer: DecisionView
    support: list[Finding]
    contradiction: list[Finding]
    unknown: list[str]


def evidence_rows(root, features):
    """Feature table as citeable evidence rows."""
    return [{'evidence_id': f"{root}:{k}", 'value': v} for k, v in features.items() if k != 'bar_end']


def validate(review, payload):
    """Post-checks the schema cannot express. Returns a list of problems (empty = clean)."""
    known = {e['evidence_id'] for e in payload.get('evidence', [])}
    cited = [f['evidence_id'] for f in review['support'] + review['contradiction']]
    cited += [e for r in review['roles'] for e in r['evidence_ids']]
    problems = ['UNKNOWN_EVIDENCE_ID:' + c for c in sorted(set(cited) - known)]
    if review['review_id'] != payload['review_id']:
        problems.append('REVIEW_ID_MISMATCH')
    if review['as_of'] != payload['as_of']:
        problems.append('AS_OF_MISMATCH')
    if review['decision_reviewer']['advice'] == 'OPPOSE' and not review['contradiction']:
        problems.append('OPPOSE_WITHOUT_CONTRADICTION')
    if {r['role'] for r in review['roles']} != {'Indicator', 'Pattern', 'Trend', 'Risk'}:
        problems.append('ROLE_SET_INCOMPLETE')
    event = payload.get('event', {}).get('status', 'NO_EVENT_INPUT')
    if event != 'EVENT_VERIFIED' and review['event_researcher']['status'] == 'EVENT_VERIFIED':
        problems.append('EVENT_CLAIMED_VERIFIED_WITHOUT_INPUT')
    return problems


def build_transport(audit_dir, env_file):
    """Real Claude transport from week04 (structured output, audit log, usage). None if unavailable."""
    import sys
    from week04.overseas import market  # noqa: F401  installs the Opportunity Engine path
    engine = Path(market.__file__).resolve().parents[1] / 'Opportunity Engine'
    if str(engine) not in sys.path:
        sys.path.insert(0, str(engine))
    from llm_bridge.logging import AuditLogger
    from week04.llm_decision.environment import llm_settings, provider_name
    from week04.llm_decision.providers import ConfiguredProvider
    if env_file is None or not Path(env_file).is_file():
        raise ValueError('LLM_ENV_FILE_MISSING')
    settings = llm_settings(Path(env_file))
    if provider_name(settings) != 'anthropic' or not settings.get('ANTHROPIC_API_KEY', '').strip():
        raise ValueError('ANTHROPIC_CONFIGURATION_REQUIRED')
    log = AuditLogger(audit_dir, clock=lambda: datetime.now(timezone.utc).isoformat())
    return ConfiguredProvider(log, config=settings)


class Reviewer:
    """Bounded async queue with duplicate suppression, cache, TTL, rate limit and call budget."""

    def __init__(self, config, transport, *, clock=None, monotonic=time.monotonic, start=True):
        c = config['llm']
        self.mode = c['mode']
        self.timeout, self.min_interval = c['timeout_seconds'], c['min_interval_seconds']
        self.cache_ttl, self.max_calls = c['cache_ttl_seconds'], c['max_calls']
        self.transport = transport
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.monotonic = monotonic
        self.jobs = queue.Queue(maxsize=4)
        self.results = queue.Queue()
        self.cache, self.pending = {}, set()
        self.calls = self.failures = 0
        self.last_call = None
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.thread = None
        if start and transport is not None:
            self.thread = threading.Thread(target=self._work, name='llm-review', daemon=True)
            self.thread.start()

    @property
    def model_version(self):
        return (getattr(self.transport, 'model_version', 'none') if self.transport else 'none') + ':' + PROMPT_VERSION

    def submit(self, key, payload, *, priority=False):
        """Never blocks. Returns QUEUED or the reason the call was not made."""
        if self.transport is None:
            return 'LLM_UNAVAILABLE'
        with self.lock:
            now = self.monotonic()
            hit = self.cache.get(key)
            if hit and hit[0] > now:
                return 'CACHED'
            if key in self.pending:
                return 'DUPLICATE_SUPPRESSED'
            if self.calls + len(self.pending) >= self.max_calls:
                return 'CALL_BUDGET_EXHAUSTED'
            if not priority and self.last_call is not None and now - self.last_call < self.min_interval:
                return 'RATE_LIMITED'
            try:
                self.jobs.put_nowait((key, payload, now))
            except queue.Full:
                return 'QUEUE_FULL'
            self.pending.add(key)
            self.last_call = now
            return 'QUEUED'

    def _work(self):
        while not self.stop.is_set():
            try:
                key, payload, queued = self.jobs.get(timeout=.5)
            except queue.Empty:
                continue
            self.results.put(self.run_one(key, payload, queued))

    def run_one(self, key, payload, queued):
        started = self.monotonic()
        row = {'review_id': payload['review_id'], 'key': key, 'mode': self.mode, 'model_version': self.model_version,
               'queued_at': payload['as_of'], 'queue_delay_seconds': round(started - queued, 3)}
        try:
            if started - queued > self.cache_ttl:
                raise TimeoutError('REVIEW_EXPIRED_IN_QUEUE')
            with self.lock:
                self.calls += 1
            review = self.transport.complete('saed_review', SYSTEM, payload, Review, timeout=self.timeout)
            problems = validate(review, payload)
            row.update(status='OK' if not problems else 'INVALID', problems=problems, review=review)
            with self.lock:
                self.cache[key] = (self.monotonic() + self.cache_ttl, row)
        except Exception as exc:
            with self.lock:
                self.failures += 1
            row.update(status='FAILED', error_type=type(exc).__name__, error=str(exc)[:160], review=None)
        finally:
            with self.lock:
                self.pending.discard(key)
        row['latency_seconds'] = round(self.monotonic() - started, 3)
        row['completed_at'] = self.clock().isoformat()
        return row

    def drain(self):
        out = []
        while True:
            try:
                out.append(self.results.get_nowait())
            except queue.Empty:
                return out

    def usage(self):
        summary = self.transport.usage_summary() if hasattr(self.transport, 'usage_summary') else None
        return {'calls': self.calls, 'failures': self.failures, 'usage': summary}

    def close(self, wait=0):
        deadline = time.monotonic() + wait
        while wait and self.pending and time.monotonic() < deadline:
            time.sleep(.2)
        self.stop.set()
