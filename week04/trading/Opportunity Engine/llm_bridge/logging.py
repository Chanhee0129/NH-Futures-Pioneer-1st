"""Append-only named ledgers backed by the existing redacted durable journal."""
from datetime import datetime, timezone
import json
import re
import threading
from time import perf_counter
from uuid import uuid4
from week04.trading.riskcollector.store import redact
from week04.trading.llm_decision.decision_logger import DecisionLogger
from week04.trading.llm_decision.decision_schema import wire


def private_safe(value, secrets=()):
    value = redact(value, secrets)
    if isinstance(value, dict):
        return {k: private_safe(v, secrets) for k, v in value.items()}
    if isinstance(value, list):
        return [private_safe(v, secrets) for v in value]
    if isinstance(value, str):
        value = re.sub(r'(?<!\w)[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}(?!\w)', '[EMAIL]', value)
        value = re.sub(r'\b\d{6}-[1-4]\d{6}\b', '[PERSONAL_ID]', value)
        value = re.sub(r'\b01[016789][- ]?\d{3,4}[- ]?\d{4}\b', '[PHONE]', value)
    return value


class AuditLogger(DecisionLogger):
    NAMES = {'llm_decisions', 'evidence_memos', 'llm_calls', 'blocked_reasons', 'reviewed_candidates', 'market_cards'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.ledger_root = self.store.root/'ledgers'
        self.ledger_root.mkdir(exist_ok=True)
        for name in self.NAMES:
            (self.ledger_root/(name+'.jsonl')).touch(exist_ok=True)
        self.local = threading.local()

    def write(self, kind, value, **kwargs):
        data = wire(value) if hasattr(value, 'model_dump') else value
        if kind == 'model_response':
            self.local.usage = data.get('usage')
            self.local.returned_model = data.get('model_returned')
            self.local.cost = data.get('estimated_cost_usd')
        safe = private_safe(data, self.store.secrets)
        rid = super().write(kind, safe, **kwargs)
        if kind in self.NAMES:
            row = {'record_id': rid, 'recorded_at': self.store.clock(), **safe}
            with self.store.lock, (self.ledger_root/(kind+'.jsonl')).open('a', encoding='utf-8') as stream:
                stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False)+'\n')
        return rid

    def call(self, provider, stage, system, payload, output_model, *, timeout, prompt_version):
        started = perf_counter()
        self.local.usage, self.local.returned_model = None, None
        self.local.cost = None
        status, error = 'COMPLETED', None
        try:
            return provider.complete(stage, system, payload, output_model, timeout=timeout)
        except Exception as exc:
            status, error = 'SYSTEM_UNAVAILABLE', type(exc).__name__
            raise
        finally:
            self.write('llm_calls', {'call_id': 'call_'+uuid4().hex, 'stage': stage,
                'model_version': provider.model_version, 'returned_model': self.local.returned_model,
                'prompt_version': prompt_version, 'wall_clock_completed_utc': datetime.now(timezone.utc).isoformat(),
                'latency_seconds': perf_counter()-started, 'budget_seconds': timeout,
                'usage': self.local.usage, 'usage_status': 'REPORTED' if self.local.usage is not None else 'UNAVAILABLE',
                'estimated_cost_usd': self.local.cost,
                'status': status, 'error_type': error})
