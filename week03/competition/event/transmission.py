"""Claude analysis of how one Polymarket event transmits to gold (MGC) or crude (MCL).

The model answers, per asset: is the event directly relevant, which way does the futures price move
when the YES probability RISES, why (thesis), why it might be the other way (counter thesis),
which inputs support it, how uncertain it is, and how long the view stays valid. The trade direction
is then fixed by deterministic code: direction if the probability rose, the opposite if it fell.

Usable only when: relevance DIRECT, transmission_clear true, direction LONG/SHORT, uncertainty not
HIGH, evidence ids cited from the input, and the view is still inside its validity window.
UNKNOWN or an unclear path means the event is never used as an order signal. Calls run on a
worker thread; the order loop only reads the cache and never waits for the model.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Literal
import queue
import threading
import time

from pydantic import BaseModel, ConfigDict, Field

PROMPT_VERSION = 'h3-transmission-v1'
UTC = timezone.utc
SYSTEM = """You analyse how a Polymarket prediction-market event transmits to US futures prices.
For each requested asset (MGC = COMEX micro gold futures, MCL = NYMEX micro WTI crude futures) answer:
- relevance: DIRECT only if the event outcome itself changes the asset's fundamental drivers (gold: real rates, the US dollar, safe-haven demand; crude: supply, transit, sanctions, demand). INDIRECT if the link runs through several unproven steps. NONE otherwise.
- direction: the expected move of the futures price when the YES probability of THIS market RISES. LONG, SHORT or UNKNOWN. Use UNKNOWN when the sign is ambiguous or depends on facts you do not have.
- transmission_clear: true only if a single, well-known economic channel dominates.
- thesis: the channel in one or two sentences. counter_thesis: the strongest argument for the opposite sign.
- supporting_evidence: cite only evidence_id values present in input.evidence; statements must restate the input, not new facts.
- uncertainty: LOW, MEDIUM or HIGH. validity_window_minutes: how long this view stays valid without new information (15-720).
Do not invent news, prices or probabilities. Do not consider any election market. Set market_id and as_of from the input."""


class EvidenceRef(BaseModel):
    model_config = ConfigDict(extra='forbid')
    evidence_id: str
    statement: str


class AssetView(BaseModel):
    model_config = ConfigDict(extra='forbid')
    asset: Literal['MGC', 'MCL']
    relevance: Literal['DIRECT', 'INDIRECT', 'NONE']
    direction: Literal['LONG', 'SHORT', 'UNKNOWN']
    transmission_clear: bool
    thesis: str
    counter_thesis: str
    supporting_evidence: list[EvidenceRef]
    uncertainty: Literal['LOW', 'MEDIUM', 'HIGH']
    validity_window_minutes: int = Field(ge=15, le=720)


class TransmissionAnalysis(BaseModel):
    model_config = ConfigDict(extra='forbid')
    market_id: str
    as_of: str
    views: list[AssetView]


ASSETS = {'MGC': 'COMEX Micro Gold futures (10 troy oz), USD per ounce',
          'MCL': 'NYMEX Micro WTI Crude Oil futures (100 barrels), USD per barrel'}


def payload(market_id, info, observation, assets, as_of):
    evidence = [{'evidence_id': 'market:question', 'value': info.get('question')},
                {'evidence_id': 'market:outcomes', 'value': info.get('outcomes')},
                {'evidence_id': 'market:end_date', 'value': info.get('end_date')},
                {'evidence_id': 'market:topics', 'value': info.get('topics')}]
    if observation:
        evidence += [{'evidence_id': 'market:yes_probability', 'value': observation['p']},
                     {'evidence_id': 'market:best_bid_ask', 'value': [observation.get('best_bid'), observation.get('best_ask')]},
                     {'evidence_id': 'market:liquidity_usd', 'value': observation.get('liquidity')}]
    evidence += [{'evidence_id': 'asset:' + a, 'value': ASSETS[a]} for a in assets]
    return {'market_id': market_id, 'as_of': as_of, 'assets_requested': list(assets), 'evidence': evidence}


def validate(analysis, request):
    """(usable views by asset, problems). A view with any problem is not usable."""
    known = {e['evidence_id'] for e in request['evidence']}
    problems, usable = [], {}
    mismatch = analysis['market_id'] != request['market_id']
    if mismatch:
        problems.append('MARKET_ID_MISMATCH')
    seen = set()
    for v in analysis['views']:
        issues = []
        if v['asset'] not in request['assets_requested']:
            issues.append('ASSET_NOT_REQUESTED')
        if v['asset'] in seen:
            issues.append('DUPLICATE_ASSET')
        seen.add(v['asset'])
        unknown = sorted({e['evidence_id'] for e in v['supporting_evidence']} - known)
        if unknown:
            issues.append('UNKNOWN_EVIDENCE_ID:' + ','.join(unknown))
        if v['direction'] == 'UNKNOWN':
            issues.append('DIRECTION_UNKNOWN')
        if not v['transmission_clear']:
            issues.append('TRANSMISSION_UNCLEAR')
        if v['relevance'] != 'DIRECT':
            issues.append('RELEVANCE_' + v['relevance'])
        if v['uncertainty'] == 'HIGH':
            issues.append('UNCERTAINTY_HIGH')
        if not v['thesis'].strip() or not v['counter_thesis'].strip() or not v['supporting_evidence']:
            issues.append('THESIS_OR_EVIDENCE_MISSING')
        if mismatch:
            issues.append('MARKET_ID_MISMATCH')               # an answer about another market is never usable
        v['issues'] = issues
        if issues:
            problems.append(v['asset'] + ':' + issues[0])
        else:
            usable[v['asset']] = v
    return usable, problems


class TransmissionAnalyst:
    """Async cache of per-(market, asset) views. `view()` never blocks."""

    RETRY_BASE_MINUTES = 10                     # first wait after a failed or incomplete answer; doubles each time
    RETRY_MAX_MINUTES = 60
    MAX_RETRIES = 3                             # failed or incomplete answers per market before giving up for the run

    def __init__(self, transport, *, clock=None, timeout=45, max_calls=60, max_validity_minutes=360, start=True, log=None):
        self.transport, self.timeout, self.max_calls = transport, timeout, max_calls
        self.max_validity = max_validity_minutes
        self.clock = clock or (lambda: datetime.now(UTC))
        self.log = log or (lambda row: None)
        self.cache = {}                         # (market_id, asset) -> {'view', 'expires', 'analysis_id'}
        self.status = {}                        # market_id -> last outcome (OK / FAILED / INVALID / PENDING)
        self.pending = set()
        self.retry = {}                         # market_id -> {'attempts': n, 'not_before': datetime}
        self.budget_exhausted_at = None
        self.calls = self.failures = 0
        self.jobs = queue.Queue(maxsize=32)
        self.lock = threading.Lock()
        self.stop = threading.Event()
        if start and transport is not None:
            threading.Thread(target=self._work, name='h3-transmission', daemon=True).start()

    @property
    def model_version(self):
        return (getattr(self.transport, 'model_version', 'none') if self.transport else 'none') + ':' + PROMPT_VERSION

    def request(self, market_id, info, observation, assets):
        """Queue an analysis if none is valid or pending. Returns a status string, never blocks."""
        if self.transport is None:
            return 'LLM_UNAVAILABLE'
        now = self.clock()
        with self.lock:
            if market_id in self.pending:
                return 'PENDING'
            # Any answered view counts until it expires, usable or not: an INDIRECT / UNKNOWN / unclear verdict is
            # still the model's answer for its validity window. Re-asking every minute only burned the call budget.
            if all((market_id, a) in self.cache and self.cache[(market_id, a)]['expires'] > now for a in assets):
                return 'CACHED'
            retry = self.retry.get(market_id)
            if retry and retry['attempts'] >= self.MAX_RETRIES:
                return 'RETRY_LIMIT'
            if retry and now < retry['not_before']:
                return 'RETRY_BACKOFF'
            if self.calls + len(self.pending) >= self.max_calls:
                if self.budget_exhausted_at is None:
                    self.budget_exhausted_at = now
                return 'CALL_BUDGET_EXHAUSTED'
            try:
                self.jobs.put_nowait((market_id, info, observation, list(assets)))
            except queue.Full:
                return 'QUEUE_FULL'
            self.pending.add(market_id)
            self.status[market_id] = 'PENDING'
        return 'QUEUED'

    def _work(self):
        while not self.stop.is_set():
            try:
                job = self.jobs.get(timeout=.5)
            except queue.Empty:
                continue
            self.run_one(*job)

    def run_one(self, market_id, info, observation, assets):
        started = time.monotonic()
        as_of = self.clock().isoformat()
        request = payload(market_id, info, observation, assets, as_of)
        row = {'kind': 'transmission', 'market_id': market_id, 'question': info.get('question'), 'assets': assets,
               'model_version': self.model_version, 'requested_at': as_of}
        try:
            with self.lock:
                self.calls += 1
            analysis = self.transport.complete('h3_transmission', SYSTEM, request, TransmissionAnalysis, timeout=self.timeout)
            usable, problems = validate(analysis, request)
            now = self.clock()
            with self.lock:
                for v in analysis['views']:
                    minutes = min(v['validity_window_minutes'], self.max_validity)
                    expires = now + timedelta(minutes=minutes)
                    v.update(valid_until=expires.isoformat(), analysed_question=info.get('question'))
                    self.cache[(market_id, v['asset'])] = {'view': v, 'usable': v['asset'] in usable, 'question': info.get('question'),
                                                           'expires': expires, 'analysed_at': now}
                self.status[market_id] = 'OK' if not problems else 'PARTIAL'
                missing = [a for a in assets if not any(v['asset'] == a for v in analysis['views'])]
                if missing or 'MARKET_ID_MISMATCH' in problems:
                    self._backoff(market_id, now)            # incomplete answer: retry later, not every minute
                else:
                    self.retry.pop(market_id, None)
            row.update(status='OK', problems=problems, analysis=analysis, usable_assets=sorted(usable))
        except Exception as exc:
            with self.lock:
                self.failures += 1
                self.status[market_id] = 'FAILED'
                self._backoff(market_id, self.clock())
            row.update(status='FAILED', error_type=type(exc).__name__, error=str(exc)[:200])
        finally:
            with self.lock:
                self.pending.discard(market_id)
        row['latency_seconds'] = round(time.monotonic() - started, 2)
        self.log(row)
        return row

    def _backoff(self, market_id, now):
        """Schedule the next attempt after a failed or incomplete answer. Called with self.lock held."""
        attempts = self.retry.get(market_id, {}).get('attempts', 0) + 1
        wait = min(self.RETRY_BASE_MINUTES * 2 ** (attempts - 1), self.RETRY_MAX_MINUTES)
        self.retry[market_id] = {'attempts': attempts, 'not_before': now + timedelta(minutes=wait)}

    def view(self, market_id, asset, now, question=None):
        """(view or None, reason). Expired, unusable, failed, missing and other-question views all return None."""
        with self.lock:
            entry = self.cache.get((market_id, asset))
            status = self.status.get(market_id)
        if entry is None:
            if self.transport is None:
                return None, 'LLM_UNAVAILABLE'
            return None, {'PENDING': 'LLM_VIEW_PENDING', 'FAILED': 'LLM_FAILED'}.get(status, 'LLM_VIEW_MISSING')
        if entry['expires'] <= now:
            return None, 'LLM_VIEW_EXPIRED'
        if question is not None and entry.get('question') is not None and entry['question'] != question:
            return None, 'LLM_QUESTION_CHANGED'                 # the view was made for different market text
        if not entry['usable']:
            return None, 'LLM_' + (entry['view'].get('issues') or ['VIEW_NOT_USABLE'])[0]
        return entry['view'], None

    def usage(self):
        summary = self.transport.usage_summary() if hasattr(self.transport, 'usage_summary') else None
        return {'calls': self.calls, 'failures': self.failures, 'max_calls': self.max_calls,
                'budget_exhausted_at': self.budget_exhausted_at.isoformat() if self.budget_exhausted_at else None,
                'retry_limited_markets': sorted(m for m, r in self.retry.items() if r['attempts'] >= self.MAX_RETRIES),
                'usage': summary}
