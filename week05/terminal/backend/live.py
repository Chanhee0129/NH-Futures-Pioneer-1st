"""Read-only adapter over the running Week05 UK-CPI engine (`week05.live_cpi`).

The engine process owns the NH session, the LLM calls, the risk engine and the
(fake) broker. This adapter only tails the files that process writes:

    runtime/market_ticks.jsonl      raw NH FA/FB WebSocket messages
    runtime/completed_bars.jsonl    bars the engine confirmed
    runtime/engine.sqlite           TradingEngine journal (read from a byte copy, never locked)
    runtime/fake_broker.json        FakeBroker orders
    decision_log.jsonl              engine outcome for every model call
    results/model_calls/*.json      real model request/response records
    event_capture.jsonl             ONS polls / first observed Actual / revisions
    results/status.json             engine readiness snapshot

It never logs in to NH, never calls a model and has no code path to an order API.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from .bus import EventBus
from .config import RUNTIME_DIR, LiveRoot
from .decisions import build_trace
from .market import MarketBook, SYMBOLS
from .util import JsonlTail, iso, now, parse_ts, pid_alive, read_json

BROKER_SCOPE = 'FAKE_BROKER_ONLY'
STRATEGY_VERSION = 'week05.strategies.Parameters'


def _sig(path: Path):
    try:
        st = path.stat()
        return st.st_mtime_ns, st.st_size
    except OSError:
        return None


def _digest(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()[:16]


class LiveCpiSource:
    name = 'week05.live_cpi'

    def __init__(self, live_root: LiveRoot, bus: EventBus, theses_doc: dict):
        self.root, self.basis, self.bus = live_root.path, live_root.basis, bus
        self.clock = now  # wall clock; replaced in tests so a fixed fixture time is "now"
        rt = self.root / 'runtime'
        self.rt = rt
        self.snapshot_only = not (rt / 'market_ticks.jsonl').exists()
        self.book = MarketBook()
        self.t_ticks = JsonlTail(rt / 'market_ticks.jsonl')
        self.t_bars = JsonlTail(rt / 'completed_bars.jsonl')
        self.t_inv = JsonlTail(rt / 'invalidated_bars.jsonl')
        self.t_mq = JsonlTail(rt / 'minute_quality.jsonl')
        self.t_conn = JsonlTail(rt / 'connections.jsonl')
        self.t_dec = JsonlTail(self.root / 'decision_log.jsonl')
        self.t_cap = JsonlTail(self.root / 'event_capture.jsonl')
        self.capture: list[dict] = []
        self.connections: list[dict] = []
        self.minute_quality: list[dict] = []
        self.decision_log: list[dict] = []
        self.session_ends: list[dict] = []
        self.model_calls: dict[str, dict] = {}
        self._call_sigs: dict[str, tuple] = {}
        self.audit: list[dict] = []
        self.engine_state: dict | None = None
        self.broker: dict | None = None
        self.status: dict | None = None
        self.process: dict | None = None
        self.manifest = read_json(self.root / 'event_manifest.json')
        self.consensus = read_json(self.root / 'consensus_snapshot.json')
        self.first_actual: dict | None = None
        self._sigs: dict[str, tuple | None] = {}
        self.traces: dict[str, dict] = {}
        self._published: dict[str, str] = {}
        self.backfilled = False
        self.last_poll_at: datetime | None = None
        self.last_poll_ms: float | None = None
        self.read_errors: list[dict] = []
        self.collector_alive: bool | None = None
        self._last_health_sig = None
        self._last_health_at: datetime | None = None
        self.theses_by_event: dict[str, list[dict]] = {}
        latest = {t['thesis_id']: t['versions'][-1] | {'thesis_id': t['thesis_id']} for t in theses_doc['theses']}
        for event_id, ids in theses_doc.get('event_links', {}).items():
            self.theses_by_event[event_id] = [latest[i] for i in ids if i in latest]
        self.theses_doc = theses_doc

    # ------------------------------------------------------------------ polling
    def _error(self, where: str, exc: Exception):
        self.read_errors.append({'at': iso(now()), 'where': where, 'error': type(exc).__name__})
        del self.read_errors[:-50]

    def poll(self):
        """One incremental pass over every source file. Publishes new events on the bus.
        The first pass is a silent backfill for market ticks (state only, no tick events)."""
        started = now()
        live = self.backfilled
        self._poll_market(live)
        changed = self._poll_capture(live)
        changed |= self._poll_model_calls()
        changed |= self._poll_decision_log()
        changed |= self._poll_engine_db()
        changed |= self._poll_broker()
        self._poll_status()
        if changed or not self.backfilled:
            self._rebuild_traces()
        self._publish_health(started)
        self.backfilled = True
        self.last_poll_at = now()
        self.last_poll_ms = round((self.last_poll_at - started).total_seconds() * 1000, 1)

    def _poll_market(self, live: bool):
        for rec in self.t_bars.read_new():
            try:
                self.book.on_engine_bar(rec)
            except (KeyError, ValueError) as exc:
                self._error('completed_bars', exc)
        for rec in self.t_inv.read_new():
            try:
                self.book.on_invalidated(rec)
            except (KeyError, ValueError) as exc:
                self._error('invalidated_bars', exc)
        self.minute_quality.extend(self.t_mq.read_new())
        del self.minute_quality[:-2000]
        for rec in self.t_conn.read_new():
            self.connections.append(rec)
        del self.connections[:-500]
        processed = now()
        last_tick: dict[tuple[str, str], dict] = {}
        candles: dict[tuple[str, int], dict] = {}
        for rec in self.t_ticks.read_new(max_bytes=None if not live else 8_000_000):
            tick, candle = self.book.ingest(rec, processed)
            if not live or tick is None:
                continue
            last_tick[(tick['instrument'], tick['event_type'])] = tick
            if candle is not None:
                candles[(candle['instrument'], candle['time'])] = candle
        # Coalesce: at most one quote + one trade per symbol and one update per candle per pass.
        for tick in last_tick.values():
            self.bus.publish('market_tick', tick, instrument=tick['instrument'])
        for candle in candles.values():
            self.bus.publish('candle_update', candle, instrument=candle['instrument'])

    def _poll_capture(self, live: bool) -> bool:
        new = self.t_cap.read_new()
        if not new:
            return False
        base = len(self.capture)
        self.capture.extend(new)
        for i, rec in enumerate(new):
            if rec.get('kind') == 'FIRST_OBSERVED_OFFICIAL_ACTUAL' and self.first_actual is None:
                self.first_actual = rec
            event = self.cpi_event()
            if event is not None:
                self.bus.publish('economic_event', {'capture': rec, 'event': event},
                                 uid=f"cap:{self.root.name}:{base + i}:{_digest(rec)}")
        return True

    def _poll_model_calls(self) -> bool:
        folder = self.root / 'results' / 'model_calls'
        changed = False
        try:
            paths = list(folder.glob('*.json'))
        except OSError:
            return False
        for p in paths:
            sig = _sig(p)
            if sig is None or self._call_sigs.get(p.name) == sig:
                continue
            data = read_json(p)
            if isinstance(data, dict) and data.get('call_id'):
                self.model_calls[data['call_id']] = data
                self._call_sigs[p.name] = sig
                changed = True
        return changed

    def _poll_decision_log(self) -> bool:
        new = self.t_dec.read_new()
        for rec in new:
            (self.session_ends if rec.get('kind') else self.decision_log).append(rec)
        return bool(new)

    def _poll_engine_db(self) -> bool:
        """Read the engine journal from a byte copy. Opening the original would take a SQLite
        shared lock, and the engine has no busy-timeout: a lock here could make ITS commit fail."""
        path = self.rt / 'engine.sqlite'
        sig = _sig(path)
        if sig is None or sig == self._sigs.get('engine'):
            return False
        copy = RUNTIME_DIR / 'engine_copy.sqlite'
        try:
            RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
            copy.write_bytes(path.read_bytes())
            con = sqlite3.connect(str(copy))
            try:
                rows = con.execute('SELECT seq, kind, payload FROM audit ORDER BY seq').fetchall()
                state = con.execute('SELECT payload FROM state WHERE id=1').fetchone()
            finally:
                con.close()
        except (OSError, sqlite3.Error) as exc:  # torn copy while the engine commits: retry next pass
            self._error('engine.sqlite(copy)', exc)
            return False
        self._sigs['engine'] = sig
        self.audit = [{'seq': r[0], 'kind': r[1], 'payload': json.loads(r[2] or '{}')} for r in rows]
        self.engine_state = json.loads(state[0]) if state else None
        if self.engine_state is not None:
            pos = self.positions()
            self.bus.publish('position_update', pos, uid=f"pos:{_digest(pos['positions'])}:{len(self.audit)}",
                             instrument='M6BZ26')
            pnl = self.pnl()
            self.bus.publish('pnl_update', pnl, uid=f"pnl:{_digest(pnl['engine'])}:{len(self.audit)}")
        return True

    def _poll_broker(self) -> bool:
        path = self.rt / 'fake_broker.json'
        sig = _sig(path)
        if sig == self._sigs.get('broker'):
            return False
        data = read_json(path)
        if sig is not None and data is None:
            return False  # mid-write; retry
        self._sigs['broker'] = sig
        self.broker = data
        for order in self.orders()['orders']:
            self.bus.publish('order_update', order, instrument=order['symbol'],
                             uid=f"order:{order['order_id']}:{order['status']}:{order['filled']}")
        for fill in self.fills()['fills']:
            self.bus.publish('fill_update', fill, instrument=fill['symbol'], uid=fill['fill_id'])
        return True

    def _poll_status(self):
        for key, rel in (('status', 'results/status.json'), ('process', 'results/process_status.json')):
            path = self.root / rel
            sig = _sig(path)
            if sig is not None and sig != self._sigs.get(key):
                data = read_json(path)
                if data is not None:
                    setattr(self, key, data)
                    self._sigs[key] = sig
        if self.first_actual is None:
            fa = read_json(self.root / 'results' / 'first_actual.json')
            if isinstance(fa, dict):
                self.first_actual = fa
        pid = (self.process or {}).get('collector_pid') or (self.status or {}).get('pid')
        self.collector_alive = None if self.snapshot_only else pid_alive(pid)

    def _rebuild_traces(self):
        logs = {d['call_id']: d for d in self.decision_log if d.get('call_id')}
        engine = {}
        for row in self.audit:
            if row['kind'] == 'LLM_DECISION':
                d = row['payload'].get('decision') or {}
                if d.get('decision_id'):
                    engine[d['decision_id']] = d
        orders = (self.broker or {}).get('orders') or {}
        traces = {}
        for did in set(logs) | set(self.model_calls):
            traces[did] = build_trace(self.model_calls.get(did), logs.get(did), engine.get(did), orders.get(did),
                                      self.theses_by_event, BROKER_SCOPE)
        self.traces = dict(sorted(traces.items(), key=lambda kv: kv[1]['timestamp'] or ''))
        for did, trace in self.traces.items():
            sig = f"{trace['final_status']}:{trace['order_state']}:{trace['llm']['status']}"
            if self._published.get(did) == sig:
                continue
            self._published[did] = sig
            summary = self.summarize(trace)
            self.bus.publish('llm_decision', summary, uid=f'dec:{did}:{sig}', instrument='M6BZ26')
            if trace['risk_check_id']:
                self.bus.publish('risk_decision', {'decision_id': did, 'risk_check_id': trace['risk_check_id'],
                                                   **trace['risk'], 'order_state': trace['order_state']},
                                 uid=f'risk:{did}:{sig}', instrument='M6BZ26')
            for s in trace['signals']:
                self.bus.publish('quant_signal', dict(s, decision_id=did), uid=s['signal_id'], instrument='M6BZ26')

    def _publish_health(self, at: datetime):
        feed = self.book.feed_status(at, self.collector_alive, self.snapshot_only)
        sig = (feed['status'], self.collector_alive, (self.status or {}).get('ons_status'),
               (self.status or {}).get('mode'), self.llm_status()['status'])
        due = self._last_health_at is None or (at - self._last_health_at).total_seconds() >= 5
        if sig != self._last_health_sig or due:
            self._last_health_sig, self._last_health_at = sig, at
            self.bus.publish('system_health', self.health(at))

    # ------------------------------------------------------------------ views
    @staticmethod
    def summarize(trace: dict) -> dict:
        llm = trace['llm']
        return {'decision_id': trace['decision_id'], 'timestamp': trace['timestamp'], 'event_id': trace['event_id'],
                'execution_mode': trace['execution_mode'], 'model_name': llm['model_name'],
                'provider': llm['provider'], 'llm_status': llm['status'], 'action': llm['action'],
                'engine_action': (trace['engine_decision'] or {}).get('action'),
                'side': (trace['engine_decision'] or {}).get('side'),
                'quantity': (trace['engine_decision'] or {}).get('quantity'),
                'confidence': llm['confidence'], 'reason_code': llm['reason_code'],
                'economic_channel': llm['economic_channel'], 'latency_ms': llm['latency_ms'],
                'signal_count': len(trace['signals']), 'risk_result': trace['risk']['result'],
                'engine_outcome': trace['risk']['engine_outcome'], 'order_state': trace['order_state'],
                'order_ids': trace['order_ids'], 'fill_ids': trace['fill_ids'],
                'final_status': trace['final_status'], 'nh_orders': trace['nh_orders']}

    def llm_status(self) -> dict:
        calls = sorted(self.model_calls.values(), key=lambda c: c.get('started_at') or '')
        if not calls:
            return {'status': 'LLM_NOT_CONNECTED', 'reason': 'No model call record exists', 'last_call_at': None}
        last = calls[-1]
        base = {'last_call_at': last.get('received_at') or last.get('started_at'), 'provider': last.get('provider'),
                'model_name': last.get('model_requested'), 'model_identity_basis': last.get('model_identity_basis'),
                'last_status': last.get('status'), 'calls': len(calls),
                'valid_calls': sum(c.get('status') == 'VALID' for c in calls),
                'basis': 'status of the most recent recorded model call (the terminal itself never calls a model)'}
        if self.snapshot_only or self.collector_alive is False:
            return {'status': 'LLM_NOT_CONNECTED', 'reason': 'Decision engine process is not running', **base}
        if last.get('status') == 'VALID':
            return {'status': 'CONNECTED', **base}
        return {'status': 'LAST_CALL_FAILED', 'reason': last.get('error_type') or last.get('status'), **base}

    def cpi_event(self, at: datetime | None = None) -> dict | None:
        m, s = self.manifest, self.consensus or {}
        if not m:
            return None
        clock = at or self.clock()
        release = parse_ts(m['release_time_utc'])
        actual = self.first_actual
        if actual and parse_ts(actual.get('available_at') or actual.get('received_at')) > clock:
            actual = None
        locked = parse_ts(s.get('locked_at'))
        consensus_visible = locked is not None and locked <= clock
        polls = [c for c in self.capture if (parse_ts(c.get('received_at') or c.get('at')) or clock) <= clock]
        last = polls[-1] if polls else None
        revision = any(c.get('kind') == 'REVISION_NOT_USED' for c in polls)
        state = ('REVISION_DETECTED' if revision else 'RELEASED' if actual else
                 'SCHEDULED' if clock < release else 'AWAITING_DATA')
        return {
            'event_id': m['event_id'], 'name': m['event_name'], 'kind': 'CPI', 'state': state,
            'scheduled_utc': m['release_time_utc'], 'scheduled_kst': m['release_time_kst'],
            'reference_period': m.get('reference_month'),
            'seconds_since_release': round((clock - release).total_seconds()) if clock >= release else None,
            'seconds_to_release': round((release - clock).total_seconds()) if clock < release else None,
            'metrics': [
                {'metric': 'CPI YoY %', 'consensus': s.get('headline') if consensus_visible else None,
                 'previous': s.get('previous') if consensus_visible else None,
                 'actual': actual.get('actual') if actual else None,
                 'surprise_pp': actual.get('surprise_pp') if actual else None},
                {'metric': 'Core CPI YoY %', 'consensus': s.get('core') if consensus_visible else None,
                 'previous': s.get('core_previous') if consensus_visible else None,
                 'actual': actual.get('core_actual') if actual else None,
                 'surprise_pp': actual.get('core_surprise_pp') if actual else None},
            ],
            'consensus_locked_at': s.get('locked_at') if consensus_visible else None,
            'actual_received_at': actual.get('received_at') if actual else None,
            'actual_available_at': actual.get('available_at') if actual else None,
            'actual_source': actual.get('source') if actual else None,
            'actual_sha256': actual.get('sha256') if actual else None,
            'first_observed_not_archival_proof': actual.get('first_observed_not_archival_proof') if actual else None,
            'data_status': (last or {}).get('state') or (last or {}).get('kind') or 'NO_POLL_RECORDED',
            'last_poll': last, 'poll_count': len(polls),
            'instruments': [m.get('primary_contract'), m.get('liquidity_reference')],
            'simultaneous': m.get('simultaneous_information') or [],
            'thesis_ids': [t['thesis_id'] for t in self.theses_by_event.get(m['event_id'], [])],
            'sources': ([{'label': 'ONS release page', 'url': m.get('source_release_url')}] +
                        ([{'label': 'Consensus source', 'url': x.get('final_url') or x.get('url'),
                           'sha256': x.get('sha256'), 'received_at': x.get('received_at')}
                          for x in s.get('sources') or []] if consensus_visible else [])),
            'order_mode': m.get('order_mode'),
        }

    def orders(self, until: datetime | None = None) -> dict:
        out = []
        for oid, o in ((self.broker or {}).get('orders') or {}).items():
            submitted = parse_ts(o.get('submitted_at'))
            if until is not None and submitted and submitted > until:
                continue
            out.append({'order_id': oid, 'decision_id': oid if oid in self.traces else None,
                        'symbol': o.get('symbol'), 'side': o.get('side'), 'quantity': o.get('quantity'),
                        'limit': o.get('limit'), 'submitted_at': o.get('submitted_at'), 'status': o.get('status'),
                        'filled': o.get('filled') or 0, 'remaining': o.get('remaining'),
                        'average_price': o.get('average_price'), 'scope': BROKER_SCOPE,
                        'broker_order_id': None, 'nh_submitted': False})
        out.sort(key=lambda r: r['submitted_at'] or '')
        return {'orders': out, 'open_orders': [o for o in out if o['status'] == 'ACCEPTED'],
                'nh_orders_submitted': (self.status or {}).get('nh_demo_orders', 0),
                'scope_note': 'Engine runs with FakeBroker: these are NOT NH DEMO orders. NH order API is never called.'}

    def fills(self, until: datetime | None = None) -> dict:
        out = []
        for o in self.orders(until)['orders']:
            if o['filled']:
                out.append({'fill_id': f"fill:{o['order_id']}", 'order_id': o['order_id'],
                            'decision_id': o['decision_id'], 'symbol': o['symbol'], 'side': o['side'],
                            'quantity': o['filled'], 'price': o['average_price'], 'filled_at': None,
                            'filled_at_note': 'FakeBroker does not record a fill timestamp',
                            'order_submitted_at': o['submitted_at'], 'scope': BROKER_SCOPE, 'nh_fill': False})
        return {'fills': out, 'nh_fills': 0}

    def positions(self) -> dict:
        st = self.engine_state
        broker_pos = (self.broker or {}).get('position') if self.broker else None
        rows = []
        if st is not None:
            entry = None
            if st.get('position'):
                filled = [o for o in self.orders()['orders'] if o['filled']]
                entry = filled[-1]['average_price'] if filled else None
            rows.append({'instrument': 'M6BZ26', 'position': st.get('position'), 'average_entry': entry,
                         'pending_order': st.get('pending'), 'entries_today': st.get('entries_today'),
                         'blocked': st.get('blocked'), 'day': st.get('day'), 'scope': BROKER_SCOPE})
        mismatch = (st is not None and broker_pos is not None and st.get('position') != broker_pos)
        return {'positions': rows,
                'reconciliation': {'engine_reconciled': (st or {}).get('reconciled'),
                                   'ownership_ok': (st or {}).get('ownership_ok'),
                                   'engine_position': (st or {}).get('position'), 'broker_position': broker_pos,
                                   'status': 'NO_ENGINE_STATE' if st is None else 'MISMATCH' if mismatch else
                                   'RECONCILED' if st.get('reconciled') else 'NOT_RECONCILED',
                                   'scope': 'engine journal vs FakeBroker file',
                                   'nh_account': 'NOT_QUERIED'}}

    def pnl(self) -> dict:
        st = self.engine_state or {}
        perf = (self.status or {}).get('performance') or {}
        return {'engine': {'day_pnl': st.get('day_pnl'), 'unrealized': st.get('unrealized'),
                           'entries_today': st.get('entries_today'), 'scope': BROKER_SCOPE,
                           'fee_basis': 'assumed USD 1 per side (not a verified account fee)'},
                'nh_realized_pnl': perf.get('nh_realized_pnl'),
                'nh_pnl_note': 'No NH order was sent, so there is no NH realized P&L',
                'limits': {'max_contracts': 1, 'loss_per_trade_usd': 25, 'loss_per_day_usd': 75,
                           'entries_per_day': 3, 'max_holding_minutes': 30, 'max_notional_usd': 10000,
                           'max_spread_ticks': 3, 'source': 'week05.risk.Limits defaults'}}

    def strategies(self) -> dict:
        """Current signal per strategy, taken from the latest engine model-input packet only."""
        latest = next((t for t in reversed(list(self.traces.values())) if t['market_snapshot']['as_of']), None)
        params = (self.manifest or {}).get('parameters')
        rows = []
        if latest is None:
            reason = 'No engine decision packet recorded'
            for sid in ('continuation', 'reversal'):
                rows.append({'strategy_id': sid, 'signal': 'UNAVAILABLE', 'reason': reason})
        else:
            market = (latest['market_snapshot']['instruments'] or {}).get('M6BZ26') or {}
            limits = latest['market_snapshot'].get('limitations') or {}
            feats = market.get('features')
            for sid in ('continuation', 'reversal'):
                cand = next((s for s in latest['signals'] if s['strategy'] == sid), None)
                if cand:
                    row = {'signal': cand['side'], 'signal_time': cand['signal_time'], 'reason': 'Candidate in engine packet',
                           'metrics': {k: cand.get(k) for k in ('stop_ticks', 'target_ticks', 'holding_minutes', 'structure_price')}}
                elif feats is None:
                    why = limits.get('M6BZ26') or ('Reaction features are only computed from release + 3 min'
                                                   if (latest['event_snapshot'] or {}).get('actual') is None
                                                   else 'Reaction features missing in engine packet')
                    row = {'signal': 'UNAVAILABLE', 'reason': why}
                else:
                    row = {'signal': 'NO_SIGNAL', 'reason': 'Engine computed features but produced no candidate',
                           'metrics': {k: feats.get(k) for k in ('z', 'impulse', 'retracement', 'sigma_1m', 'volume_ratio')}}
                rows.append({'strategy_id': sid, 'as_of': latest['market_snapshot']['as_of'],
                             'decision_id': latest['decision_id'], 'event_id': latest['event_id'], **row})
        for row in rows:
            row.update(label=row['strategy_id'].capitalize(), config_version=STRATEGY_VERSION, parameters=params,
                       validation_status='UNVERIFIED (no eligible OOS events)', runs_live=True)
        rows.append({'strategy_id': 'quant_baseline', 'label': 'Quant Baseline', 'signal': 'UNAVAILABLE',
                     'reason': 'Independent QUANT_BASELINE mode is not running; the live process runs LLM_DECISION only '
                               '(no background shadow). Offline results are in Strategy Research.',
                     'config_version': STRATEGY_VERSION, 'parameters': params,
                     'validation_status': 'BLOCKED_NO_PIT_ELIGIBLE_TEST_EVENTS', 'runs_live': False})
        return {'strategies': rows, 'execution_mode': 'LLM_DECISION', 'shadow_llm_process': False}

    def signals(self) -> list[dict]:
        return [dict(s, decision_id=t['decision_id'], event_id=t['event_id'])
                for t in self.traces.values() for s in t['signals']]

    def health(self, at: datetime | None = None) -> dict:
        at = at or self.clock()
        st, proc = self.status or {}, self.process or {}
        feed = self.book.feed_status(at, self.collector_alive, self.snapshot_only)
        status_at = parse_ts(st.get('at'))
        last_dec = next(reversed(self.traces.values()), None) if self.traces else None
        fills = self.fills()['fills']
        risk = ('NO_ENGINE_STATE' if self.engine_state is None else
                'BLOCKED' if self.engine_state.get('blocked') else
                'READY' if self.engine_state.get('reconciled') else 'NOT_RECONCILED')
        return {
            'as_of': iso(at), 'source_root': str(self.root), 'source_basis': self.basis,
            'environment': 'NH_OVERSEAS_DEMO_READ_ONLY', 'feed': feed,
            'latency': self.book.latency(),
            'collector': {'pid': proc.get('collector_pid') or st.get('pid'), 'alive': self.collector_alive,
                          'supervisor_pid': proc.get('supervisor_pid'), 'attempt': proc.get('attempt'),
                          'until': proc.get('until'), 'nh_orders_enabled': proc.get('nh_orders_enabled'),
                          'source_build_verified': proc.get('source_build_verified')},
            'engine_status': {'at': st.get('at'), 'age_s': round((at - status_at).total_seconds(), 1) if status_at else None,
                              'mode': st.get('mode'), 'TECH_GO': st.get('TECH_GO'), 'DATA_GO': st.get('DATA_GO'),
                              'ORDER_GO': st.get('ORDER_GO'), 'STRATEGY_EVIDENCE': st.get('STRATEGY_EVIDENCE'),
                              'blockers': st.get('blockers'), 'ons_status': st.get('ons_status'),
                              'stream_connected': st.get('stream_connected'), 'stream_healthy': st.get('stream_healthy'),
                              'stream_counts': st.get('stream_counts'), 'fees_verified': st.get('fees_verified'),
                              'nh_demo_orders': st.get('nh_demo_orders'), 'nh_live_orders': st.get('nh_live_orders')},
            'llm': self.llm_status(), 'risk': {'status': risk, 'engine_state': self.engine_state},
            'connections': self.connections[-12:],
            'last_decision_at': last_dec['timestamp'] if last_dec else None,
            'last_fill': fills[-1] if fills else None,
            'terminal': {'last_poll_at': iso(self.last_poll_at), 'last_poll_ms': self.last_poll_ms,
                         'tick_file_offset': self.t_ticks.offset, 'bad_lines': self.t_ticks.bad_lines,
                         'counts': dict(self.book.counts), 'read_errors': self.read_errors[-10:],
                         'bus': self.bus.stats()},
            'minute_quality_recent': self.minute_quality[-10:],
        }

    def timeline(self) -> list[dict]:
        items = []
        if self.manifest:
            items.append({'t': self.manifest['release_time_utc'], 'type': 'EVENT_SCHEDULED',
                          'id': self.manifest['event_id'], 'label': 'UK CPI scheduled release'})
        if self.consensus and self.consensus.get('locked_at'):
            items.append({'t': iso(parse_ts(self.consensus['locked_at'])), 'type': 'CONSENSUS_LOCKED',
                          'id': 'DOC-CPI-CONSENSUS', 'label': 'Consensus snapshot locked'})
        for c in self.capture:
            if c.get('kind') not in ('ONS_POLL', 'OFFICIAL_RECHECK_UNCHANGED'):
                items.append({'t': iso(parse_ts(c.get('received_at') or c.get('at'))), 'type': c.get('kind'),
                              'id': None, 'label': c.get('kind')})
        for t in self.traces.values():
            items.append({'t': t['timestamp'], 'type': 'LLM_DECISION', 'id': t['decision_id'],
                          'label': f"{t['llm']['action'] or t['llm']['status']} -> {t['final_status']}"})
        for o in self.orders()['orders']:
            items.append({'t': iso(parse_ts(o['submitted_at'])), 'type': 'ORDER_SUBMITTED', 'id': o['order_id'],
                          'label': f"{o['side']} {o['quantity']} {o['symbol']} ({o['scope']})"})
        for s in self.session_ends:
            items.append({'t': iso(parse_ts(s['at'])), 'type': s.get('kind'), 'id': None,
                          'label': f"engine session end: {s.get('outcome')}"})
        for c in self.connections:
            items.append({'t': iso(parse_ts(c['at'])), 'type': 'STREAM_CONNECTED' if c.get('connected') else 'STREAM_DISCONNECTED',
                          'id': None, 'label': 'NH stream ' + ('connected' if c.get('connected') else 'disconnected')})
        return sorted((i for i in items if i['t']), key=lambda i: i['t'])

    # ------------------------------------------------------------------ replay
    def thesis_versions_at(self, at: datetime, event_id: str | None) -> list[dict]:
        out = []
        linked = set(self.theses_doc.get('event_links', {}).get(event_id, [])) if event_id else None
        for t in self.theses_doc['theses']:
            if linked is not None and t['thesis_id'] not in linked:
                continue
            valid = [v for v in t['versions'] if parse_ts(v['valid_from']) <= at
                     and (v.get('valid_until') is None or at <= parse_ts(v['valid_until']))]
            out.append({'thesis_id': t['thesis_id'],
                        'version_valid_at_t': valid[-1]['version'] if valid else None,
                        'title': (valid[-1] if valid else t['versions'][0])['title'],
                        'status': 'VALID_AT_T' if valid else 'NO_VERSION_VALID_AT_T',
                        'first_valid_from': t['versions'][0]['valid_from']})
        return out

    @staticmethod
    def as_of(trace: dict, at: datetime) -> dict:
        """A decision trace reduced to what had been recorded at `at`. Later order status, fills and
        P&L are removed (FakeBroker keeps no status history, so they belong to the post-hoc panel)."""
        t = json.loads(json.dumps(trace, default=str))
        recorded = parse_ts(t['risk']['recorded_at'])
        if recorded and recorded > at:
            t['risk'] = {'result': 'NOT_YET_RECORDED_AT_T', 'engine_outcome': None, 'recorded_at': None,
                         'explanation': 'The engine wrote its outcome after t'}
            t['risk_check_id'] = None
        orders = [dict(o, status='SUBMITTED', filled=None, remaining=None, average_price=None,
                       status_note='state at t; later status is shown only in the post-hoc panel')
                  for o in t['orders'] if parse_ts(o['submitted_at']) <= at]
        had_orders = bool(t['orders'])
        t['orders'], t['order_ids'] = orders, [o['order_id'] for o in orders]
        if had_orders or t['risk']['result'] == 'NOT_YET_RECORDED_AT_T':
            t['order_state'] = 'SUBMITTED' if orders else 'NOT_SUBMITTED_AT_T'
            t['final_status'] = 'AS_OF_T'
        t['fills'], t['fill_ids'], t['pnl'], t['position_after'] = [], [], None, None
        return t

    def replay(self, at: datetime, symbol: str = '6BZ26', window_min: int = 120, interval_min: int = 1) -> dict:
        """State as it was knowable at time `at`. Anything created later is returned only under
        `post_hoc`, never inside `known_at_t`."""
        full = [t for t in self.traces.values() if t['timestamp'] and parse_ts(t['timestamp']) <= at]
        known = [self.as_of(t, at) for t in full]
        current = known[-1] if known else None
        current_full = full[-1] if full else None
        leaks = []
        if current:
            as_of = parse_ts(current['market_snapshot']['as_of'])
            if as_of and as_of > at:
                leaks.append('MODEL_INPUT_AS_OF_AFTER_T')
            call = self.model_calls.get(current['decision_id']) or {}
            for key, ev in ((call.get('input') or {}).get('evidence') or {}).items():
                av = parse_ts(ev.get('available_at')) if isinstance(ev, dict) else None
                if av and as_of and av > as_of:
                    leaks.append(f'EVIDENCE_AVAILABLE_AFTER_INPUT:{key}')
        candles = self.book.candles_for(symbol, interval_min, until=at)
        lo = at - timedelta(minutes=window_min)
        candles = [c for c in candles if c['time'] >= lo.timestamp()]
        event = self.cpi_event(at)
        later = [t for t in self.traces.values() if t['timestamp'] and parse_ts(t['timestamp']) > at]
        post_hoc = {
            'note': 'Created after the selected time. Not available to any decision at or before t.',
            'later_decisions': [self.summarize(t) for t in later],
            'event_final': self.cpi_event(),
            'selected_decision_outcome': None if current_full is None else {
                'final_status': current_full['final_status'], 'order_state': current_full['order_state'],
                'risk': current_full['risk'], 'orders': current_full['orders'],
                'fills': current_full['fills'], 'pnl': current_full['pnl'],
                'fill_time_note': 'FakeBroker records no fill time; fills are therefore shown only here'},
        }
        return {
            'at': iso(at),
            'known_at_t': {
                'decision': current,
                'decisions_so_far': [self.summarize(t) for t in known],
                'event': event,
                'candles': candles, 'symbol': symbol, 'interval': f'{interval_min}m',
                'quote_line': [q for q in self.book.quote_line(symbol, until=at) if q['time'] >= lo.timestamp()],
                'orders': [dict(o, status='SUBMITTED', filled=None, remaining=None, average_price=None)
                           for o in self.orders(at)['orders']],
                'theses': self.thesis_versions_at(at, current['event_id'] if current else (event or {}).get('event_id')),
                'timeline': [i for i in self.timeline() if parse_ts(i['t']) <= at or i['type'] == 'EVENT_SCHEDULED'],
            },
            'post_hoc': post_hoc,
            'integrity': {'future_data_in_model_input': bool(leaks), 'violations': leaks,
                          'candle_rule': 'only minutes fully closed at or before t',
                          'max_candle_end': iso(datetime.fromtimestamp(candles[-1]['time'] + 60, tz=at.tzinfo)) if candles else None},
        }


__all__ = ['LiveCpiSource', 'SYMBOLS', 'BROKER_SCOPE']
