"""THESIS TERMINAL backend: read-only REST snapshot API + resumable SSE stream.

Security model
  * binds to 127.0.0.1 only, Host header allow-list (blocks DNS rebinding)
  * every /api route except the liveness probe needs the local token (X-Terminal-Token)
  * GET/HEAD only: there is no route, import or code path that can reach an order API
"""
from __future__ import annotations

import asyncio
import hmac
import os
import json
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse

from . import research
from .bus import CHANNELS, EventBus
from .config import ALLOWED_HOSTS, RUNTIME_DIR, LiveRoot, discover_live_root, load_token
from .live import LiveCpiSource
from .market import SYMBOLS, TICK_SIZE, bars_to_candles, resample
from .util import iso, now, parse_ts

POLL_SECONDS = 0.5
INSTRUMENTS = [
    {'symbol': 'M6BZ26', 'product': 'M6B', 'name': 'Micro GBP/USD Dec 2026', 'exchange': 'CME', 'tick_size': 0.0001,
     'tick_value_usd': 0.625, 'contract_size': '6,250 GBP', 'role': 'primary (engine instrument)', 'live_feed': True},
    {'symbol': '6BZ26', 'product': '6B', 'name': 'British Pound Dec 2026', 'exchange': 'CME', 'tick_size': 0.0001,
     'tick_value_usd': 6.25, 'contract_size': '62,500 GBP', 'role': 'liquidity reference (no orders)', 'live_feed': True},
    {'symbol': 'MGCZ26', 'product': 'MGC', 'name': 'Micro Gold Dec 2026', 'exchange': 'COMEX', 'tick_size': 0.1,
     'tick_value_usd': 1.0, 'contract_size': '10 troy oz', 'role': 'fallback study only (historical sample)',
     'live_feed': False},
]


def envelope(data, source, status='OK', as_of=None, **extra):
    return {'status': status, 'source': source, 'as_of': as_of or iso(now()), **extra, 'data': data}


def create_app(live_root: LiveRoot | None = None, token: str | None = None, db_path=None,
               start_poller: bool = True, sample_mode: bool = False) -> FastAPI:
    token = token or load_token()
    bus = EventBus(db_path or RUNTIME_DIR / 'terminal_events.sqlite')
    theses = research.load_theses()
    src = LiveCpiSource(live_root or discover_live_root(), bus, theses)
    cache: dict = {}

    async def poller():
        while True:
            try:
                src.poll()
            except Exception as exc:  # never let a bad line stop the monitor
                src._error('poll', exc)
            await asyncio.sleep(POLL_SECONDS)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        bus.bind_loop(asyncio.get_running_loop())
        src.poll()  # backfill before serving
        task = asyncio.create_task(poller()) if start_poller else None
        yield
        if task:
            task.cancel()

    app = FastAPI(title='THESIS TERMINAL backend', docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.src, app.state.bus, app.state.token = src, bus, token

    @app.middleware('http')
    async def guard(request: Request, call_next):
        if request.headers.get('host', '') not in ALLOWED_HOSTS:
            return JSONResponse({'status': 'ERROR', 'error': 'HOST_NOT_ALLOWED'}, status_code=403)
        if request.method not in ('GET', 'HEAD'):
            return JSONResponse({'status': 'ERROR', 'error': 'READ_ONLY_TERMINAL',
                                 'detail': 'This service exposes no write or order operations.'},
                                status_code=405, headers={'Allow': 'GET, HEAD'})
        if request.url.path != '/api/health':
            supplied = request.headers.get('x-terminal-token', '')
            if not hmac.compare_digest(supplied.encode(), token.encode()):
                return JSONResponse({'status': 'ERROR', 'error': 'UNAUTHENTICATED'}, status_code=401)
        response = await call_next(request)
        response.headers['Cache-Control'] = 'no-store'
        return response

    live_source = ('SAMPLE DATA fixture - not NH, not real decisions' if sample_mode else f'{src.name} ({src.basis})')

    def data_status():
        return src.book.feed_status(now(), src.collector_alive, src.snapshot_only)['status']

    def time_param(value: str | None, name: str) -> datetime | None:
        if value is None:
            return None
        try:
            return parse_ts(value)
        except ValueError:
            raise HTTPException(400, f'INVALID_TIME:{name} (ISO-8601 with timezone required)')

    @app.get('/api/health')
    async def health():
        return {'ok': True}

    @app.get('/api/status')
    async def status():
        h = src.health()
        pos = src.positions()
        return envelope({
            'terminal': 'THESIS TERMINAL', 'read_only': True, 'sample_data': sample_mode,
            'data_origin': 'SAMPLE' if sample_mode else ('EXPORT' if os.environ.get('THESIS_SOURCE_LABEL') else 'LIVE'),
            'source_label': os.environ.get('THESIS_SOURCE_LABEL'),
            'environment': 'SAMPLE_FIXTURE' if sample_mode else h['environment'],
            'active_strategy': 'LLM_DECISION', 'instrument': 'M6BZ26',
            'account': {'mode': 'DEMO', 'nh_account_snapshot': 'NOT_QUERIED',
                        'note': 'The terminal never logs in to NH. The engine process uses NH for market data only; '
                                'its broker is FakeBroker.', 'broker_scope': 'FAKE_BROKER_ONLY',
                        'nh_demo_orders': h['engine_status']['nh_demo_orders'],
                        'nh_live_orders': h['engine_status']['nh_live_orders']},
            'feed': h['feed'], 'latency': h['latency'], 'llm': h['llm'], 'risk': h['risk'],
            'collector': h['collector'], 'engine_status': h['engine_status'],
            'reconciliation': pos['reconciliation'], 'last_decision_at': h['last_decision_at'],
            'last_fill': h['last_fill'], 'stream_seq': bus.seq, 'source_basis': src.basis,
        }, live_source, status=h['feed']['status'])

    @app.get('/api/system/health')
    async def system_health():
        h = src.health()
        return envelope(h, live_source, status=h['feed']['status'])

    @app.get('/api/instruments')
    async def instruments():
        return envelope(INSTRUMENTS, 'week05/results/selected_instruments.json + CME contract specs (week05/README.md)')

    @app.get('/api/market/snapshot')
    async def market_snapshot(instrument: str | None = None):
        syms = [instrument] if instrument else list(SYMBOLS)
        rows = []
        for sym in syms:
            if sym not in src.book.candles:
                raise HTTPException(404, f'NO_LIVE_FEED_FOR:{sym}')
            q, t = src.book.quotes.get(sym), src.book.trades.get(sym)
            spread = (round((q['ask'] - q['bid']) / TICK_SIZE.get(sym, 0.0001), 2)
                      if q and q['bid'] is not None and q['ask'] is not None else None)
            rows.append({'instrument': sym, 'quote': q, 'last_trade': t, 'spread_ticks': spread})
        feed = src.book.feed_status(now(), src.collector_alive, src.snapshot_only)
        return envelope({'instruments': rows, 'feed': feed}, 'NH WebSocket FA/FB via ' + live_source, status=feed['status'])

    @app.get('/api/market/candles')
    async def candles(instrument: str = '6BZ26', interval: str = '1m', end_time: str | None = None,
                      start_time: str | None = None, limit: int = Query(1500, le=5000)):
        if interval not in ('1m', '5m', '15m'):
            raise HTTPException(400, 'INVALID_INTERVAL (1m|5m|15m)')
        step = int(interval[:-1])
        start, end = time_param(start_time, 'start_time'), time_param(end_time, 'end_time')
        if instrument in src.book.candles and (start is None or start.timestamp() >= _live_start()):
            rows = src.book.candles_for(instrument, step, until=end, limit=limit)
            if start is not None:
                rows = [r for r in rows if r['time'] >= start.timestamp()]
            status_ = 'NO_DATA' if not rows else ('HISTORICAL_SNAPSHOT' if end else data_status())
            return envelope(rows, 'NH WebSocket FA tick aggregation + engine completed bars via ' + live_source,
                            status=status_, instrument=instrument, interval=interval, kind='LIVE_SESSION',
                            quote_line=src.book.quote_line(instrument, until=end, limit=limit),
                            quote_line_source='NH WebSocket FB: last top-of-book observed in each minute')
        sample = cache.setdefault('sample', research.market_sample())
        rows = bars_to_candles(sample.get('bars') or [], instrument)
        if start is not None:
            rows = [r for r in rows if r['time'] >= start.timestamp()]
        if end is not None:
            rows = [r for r in rows if r['time'] + 60 <= end.timestamp()]
        if step > 1:
            rows = resample(rows, step)
        return envelope(rows[-limit:], 'week05/results/market_sample.json (real NH DEMO bars around past releases, '
                        'downloaded 2026-11-17; not received in real time)',
                        status='NO_DATA' if not rows else 'HISTORICAL_SNAPSHOT',
                        instrument=instrument, interval=interval, kind='HISTORICAL_SAMPLE')

    def _live_start() -> float:
        times = [min(c) for c in src.book.candles.values() if c]
        return min(times) if times else float('inf')

    @app.get('/api/events')
    async def events(event_type: str | None = None):
        live = [e for e in [src.cpi_event()] if e]
        hist = cache.setdefault('hist_events', research.historical_events())
        if event_type:
            hist = [e for e in hist if e['kind'] == event_type]
            live = [e for e in live if e['kind'] == event_type]
        return envelope({'live': live, 'upcoming': research.upcoming_events(), 'historical': hist,
                         'capture_log': src.capture[-200:]},
                        'event_manifest.json + consensus_snapshot.json + event_capture.jsonl; week05/results/economic_events.csv',
                        status='OK' if live else 'NO_DATA')

    @app.get('/api/strategies')
    async def strategies():
        return envelope(src.strategies(), 'latest engine model-input packet via ' + live_source)

    @app.get('/api/signals')
    async def signals(strategy_id: str | None = None):
        rows = [s for s in src.signals() if strategy_id is None or s['strategy'] == strategy_id]
        return envelope(rows, 'quant candidates inside engine model-input packets',
                        status='OK' if rows else 'NO_SIGNAL')

    def thesis_view(t: dict) -> dict:
        tid = t['thesis_id']
        related = [src.summarize(tr) for tr in src.traces.values()
                   if any(l['thesis_id'] == tid for l in tr['thesis_links'])]
        orders = [o for o in src.orders()['orders'] if o['decision_id'] in {r['decision_id'] for r in related}]
        return {**t, 'current': t['versions'][-1],
                'related_decisions': related, 'related_orders': orders,
                'link_basis': 'INFERRED_BY_EVENT_ID (the engine does not record a thesis id)',
                'performance_attribution': {'status': 'NOT_COMPUTABLE' if not orders else 'SEE_ORDERS',
                                            'reason': 'No fills attributed to this thesis' if not orders else None,
                                            'realized_pnl': None}}

    @app.get('/api/theses')
    async def theses_list():
        return envelope([thesis_view(t) for t in theses['theses']],
                        'week05/terminal/data/theses.json (structured import of week05 README hypotheses)',
                        note=theses.get('note'))

    @app.get('/api/theses/{thesis_id}')
    async def thesis(thesis_id: str):
        for t in theses['theses']:
            if t['thesis_id'] == thesis_id:
                return envelope(thesis_view(t), 'week05/terminal/data/theses.json')
        raise HTTPException(404, 'THESIS_NOT_FOUND')

    @app.get('/api/decisions')
    async def decisions(event_id: str | None = None, start_time: str | None = None, end_time: str | None = None,
                        execution_mode: str | None = None):
        start, end = time_param(start_time, 'start_time'), time_param(end_time, 'end_time')
        rows = []
        for t in src.traces.values():
            ts = parse_ts(t['timestamp']) if t['timestamp'] else None
            if event_id and t['event_id'] != event_id:
                continue
            if execution_mode and t['execution_mode'] != execution_mode:
                continue
            if ts and ((start and ts < start) or (end and ts > end)):
                continue
            rows.append(src.summarize(t))
        llm = src.llm_status()
        return envelope(rows, 'results/model_calls + decision_log.jsonl + engine journal via ' + live_source,
                        status='OK' if rows else ('LLM_NOT_CONNECTED' if llm['status'] == 'LLM_NOT_CONNECTED' else 'NO_DECISION'),
                        llm=llm)

    @app.get('/api/decisions/{decision_id}')
    async def decision(decision_id: str):
        trace = src.traces.get(decision_id)
        if trace is None:
            raise HTTPException(404, 'DECISION_NOT_FOUND')
        return envelope(trace, 'results/model_calls + decision_log.jsonl + engine journal + fake_broker.json')

    @app.get('/api/orders')
    async def orders():
        d = src.orders()
        return envelope(d, 'runtime/fake_broker.json (FakeBroker; not NH)',
                        status='OK' if d['orders'] else 'ORDER_NOT_SUBMITTED')

    @app.get('/api/fills')
    async def fills():
        d = src.fills()
        return envelope(d, 'runtime/fake_broker.json (FakeBroker; not NH)', status='OK' if d['fills'] else 'NO_FILL')

    @app.get('/api/positions')
    async def positions():
        d = src.positions()
        return envelope(d, 'engine journal state (copy of runtime/engine.sqlite) vs fake_broker.json',
                        status=d['reconciliation']['status'])

    @app.get('/api/pnl')
    async def pnl():
        return envelope(src.pnl(), 'engine journal state; no NH account query')

    @app.get('/api/risk/events')
    async def risk_events():
        rows = [r for r in src.audit]
        return envelope(rows[-500:], 'runtime/engine.sqlite audit table (journal has no timestamps; order = seq)',
                        status='OK' if rows else 'NO_DATA')

    @app.get('/api/replay')
    async def replay(at: str | None = None, decision_id: str | None = None, event_id: str | None = None,
                     instrument: str = '6BZ26', interval: str = '1m', window_min: int = Query(120, le=1440)):
        if interval not in ('1m', '5m', '15m'):
            raise HTTPException(400, 'INVALID_INTERVAL (1m|5m|15m)')
        if decision_id:
            trace = src.traces.get(decision_id)
            if trace is None:
                raise HTTPException(404, 'DECISION_NOT_FOUND')
            # the instant at which this decision's record was complete (model answer, engine outcome, order request)
            stamps = [trace['timestamp'], trace['risk']['recorded_at']] + [o.get('submitted_at') for o in trace['orders']]
            at_t = max(parse_ts(x) for x in stamps if x)
        elif at:
            at_t = time_param(at, 'at')
        elif event_id:
            return envelope(_historical_replay(event_id, instrument, int(interval[:-1])),
                            'week05/results/market_sample.json + economic_events.csv', status='HISTORICAL_SNAPSHOT')
        else:
            return envelope({'timeline': src.timeline(),
                             'historical_events': [e['event_id'] for e in cache.setdefault('hist_events', research.historical_events())]},
                            live_source, status='OK')
        data = src.replay(at_t, instrument, window_min, int(interval[:-1]))
        return envelope(data, live_source, status='HISTORICAL_SNAPSHOT', as_of=iso(at_t))

    def _historical_replay(event_id: str, instrument: str, step: int) -> dict:
        hist = cache.setdefault('hist_events', research.historical_events())
        event = next((e for e in hist if e['event_id'] == event_id), None)
        if event is None:
            raise HTTPException(404, 'EVENT_NOT_FOUND')
        sample = cache.setdefault('sample', research.market_sample())
        t0 = parse_ts(event['scheduled_utc']).timestamp()
        rows = [c for c in bars_to_candles(sample.get('bars') or [], instrument) if t0 - 3600 <= c['time'] <= t0 + 3600]
        if step > 1:
            rows = resample(rows, step)
        return {'event': event, 'symbol': instrument,
                'known_at_t': {'decision': None, 'decision_status': 'NO_DECISION_RECORDED',
                               'reason': 'No engine was running at this past release; nothing was decided or ordered.',
                               'candles': []},
                'post_hoc': {'note': 'Bars were downloaded on 2026-11-17 (available_at), long after the release. '
                                     'They describe the reaction but were NOT known in real time.',
                             'candles': rows, 'candle_status': 'OK' if rows else 'NO_DATA_FOR_INSTRUMENT_IN_SAMPLE'},
                'integrity': {'future_data_in_model_input': False, 'violations': []}}

    @app.get('/api/research/summary')
    async def research_summary():
        traces = list(src.traces.values())
        live = {'scope': 'live engine session(s) on 2026-11-18, FakeBroker',
                'model_calls': len(src.model_calls), 'decisions_recorded': len(traces),
                'valid_decisions': sum(t['llm']['status'] == 'VALID' for t in traces),
                'actions': _count(t['llm']['action'] or t['llm']['status'] for t in traces),
                'decisions_with_quant_candidates': sum(bool(t['signals']) for t in traces),
                'llm_differs_from_quant': sum(bool(t['signals']) and t['llm']['action'] == 'WAIT' for t in traces),
                'orders': len(src.orders()['orders']), 'fills': len(src.fills()['fills']),
                'nh_orders': 0, 'realized_pnl_usd': (src.engine_state or {}).get('day_pnl'),
                'signal_to_execution_ratio': None}
        return envelope(research.research_summary(live), 'committed week05 research artifacts + live engine records',
                        status='BLOCKED_NO_ELIGIBLE_EVENTS')

    def _count(values):
        out: dict = {}
        for v in values:
            out[v] = out.get(v, 0) + 1
        return out

    def documents() -> list[dict]:
        docs = [dict(d) for d in cache.setdefault('docs', research.static_documents(src.root))]
        for t in src.traces.values():
            call = src.model_calls.get(t['decision_id']) or {}
            docs.append({'document_id': f"DEC-{t['decision_id']}", 'title': f"Decision record {t['decision_id'][:8]} "
                         f"({t['llm']['action'] or t['llm']['status']})", 'kind': 'DECISION_RECORD',
                         'source': 'results/model_calls', 'url': None, 'source_published_at': call.get('received_at'),
                         'system_received_at': call.get('received_at'), 'valid_from': call.get('received_at'),
                         'content_hash': call.get('input_sha256'), 'related_event_ids': [t['event_id']],
                         'related_thesis_ids': [l['thesis_id'] for l in t['thesis_links']],
                         'related_decision_ids': [t['decision_id']]})
        return docs

    EVIDENCE_KEY_DOCS = {'consensus': 'DOC-CPI-CONSENSUS', 'boe_policy': 'DOC-BOE-NOV-2026',
                         'official_actual': 'DOC-ONS-RELEASE-OCT-2026', 'policy': 'DOC-LIVE-STATUS'}

    def graph(decision_id: str | None, thesis_id: str | None) -> dict:
        nodes: dict[str, dict] = {}
        edges: list[dict] = []
        docs = {d['document_id']: d for d in documents()}

        def node(nid, ntype, label, **meta):
            nodes.setdefault(nid, {'id': nid, 'type': ntype, 'label': label, **meta})

        seen_edges: set = set()

        def edge(a, b, rel, basis='RECORDED'):
            if a in nodes and b in nodes and (a, b, rel) not in seen_edges:
                seen_edges.add((a, b, rel))
                edges.append({'source': a, 'target': b, 'relation': rel, 'basis': basis})

        def add_thesis(tid):
            t = next((x for x in theses['theses'] if x['thesis_id'] == tid), None)
            if not t:
                return
            v = t['versions'][-1]
            node(tid, 'Thesis', v['title'], status=v['status'], version=v['version'])
            node(f"STRAT-{v['strategy_type']}", 'Strategy', v['strategy_type'])
            edge(tid, f"STRAT-{v['strategy_type']}", 'REFERENCED_BY')
            for ref in v['evidence_refs']:
                if ref in docs:
                    node(ref, 'Document', docs[ref]['title'], url=docs[ref].get('url'))
                    edge(ref, tid, 'SUPPORTS')
            for ref in v['counter_evidence_refs']:
                if ref in docs:
                    node(ref, 'Document', docs[ref]['title'], url=docs[ref].get('url'))
                    edge(ref, tid, 'CONTRADICTS')
            for c in v['catalyst']:
                if c.startswith('UK_CPI'):
                    add_event(c)
                    edge(c, tid, 'TRIGGERED', 'THESIS_CATALYST')

        def add_event(eid):
            ev = src.cpi_event()
            if ev and ev['event_id'] == eid:
                node(eid, 'Event', ev['name'], state=ev['state'])
                node('IND-UK-CPI', 'Economic Indicator', 'UK CPI YoY / Core CPI YoY')
                edge('IND-UK-CPI', eid, 'PRODUCED')

        def add_decision(did, only_thesis=None):
            t = src.traces.get(did)
            if not t:
                return
            node(did, 'LLM Decision', f"{t['llm']['action'] or t['llm']['status']} · {t['final_status']}",
                 timestamp=t['timestamp'])
            if t['event_id']:
                add_event(t['event_id'])
                edge(t['event_id'], did, 'TRIGGERED')
            for key in t['llm']['supporting_evidence']:
                ref = EVIDENCE_KEY_DOCS.get(key)
                if ref and ref in docs:
                    node(ref, 'Document', docs[ref]['title'], url=docs[ref].get('url'))
                    edge(ref, did, 'REFERENCED_BY')
            for l in t['thesis_links']:
                if only_thesis is not None and l['thesis_id'] != only_thesis:
                    continue  # a thesis-focused view stays on that thesis' subgraph
                add_thesis(l['thesis_id'])
                edge(l['thesis_id'], did, 'REFERENCED_BY', l['link_type'])
            for s in t['signals']:
                node(s['signal_id'], 'Strategy', f"{s['strategy']} {s['side']}")
                edge(s['signal_id'], did, 'REFERENCED_BY')
            for o in t['orders']:
                node(f"ORD-{did}", 'Order', f"{o.get('side')} {o.get('quantity')} ({o.get('status')}, {o.get('scope')})")
                edge(did, f'ORD-{did}', 'PRODUCED')
            for f in t['fills']:
                node(f['fill_id'], 'Fill', f"{f['quantity']} @ {f['price']} ({f['scope']})")
                edge(f'ORD-{did}', f['fill_id'], 'EXECUTED_AS')

        if decision_id:
            add_decision(decision_id)
        if thesis_id:
            add_thesis(thesis_id)
            for t in src.traces.values():
                if any(l['thesis_id'] == thesis_id for l in t['thesis_links']):
                    add_decision(t['decision_id'], only_thesis=thesis_id)
        return {'nodes': list(nodes.values()), 'edges': edges,
                'focus': {'decision_id': decision_id, 'thesis_id': thesis_id}}

    @app.get('/api/evidence')
    async def evidence(decision_id: str | None = None, thesis_id: str | None = None, kind: str | None = None,
                       q: str | None = None, limit: int = Query(300, le=1000)):
        docs = documents()
        if kind:
            docs = [d for d in docs if d['kind'] == kind]
        if thesis_id:
            docs = [d for d in docs if thesis_id in d['related_thesis_ids']]
        if decision_id:
            trace = src.traces.get(decision_id)
            keep = {EVIDENCE_KEY_DOCS.get(k) for k in (trace['llm']['supporting_evidence'] if trace else [])}
            docs = [d for d in docs if decision_id in d['related_decision_ids'] or d['document_id'] in keep]
        if q:
            docs = [d for d in docs if q.lower() in (d['title'] + ' ' + (d.get('url') or '')).lower()]
        return envelope({'documents': docs[:limit], 'total': len(docs),
                         'graph': graph(decision_id, thesis_id) if (decision_id or thesis_id) else None,
                         'adapter': {'internal_library': 'NOT_CONNECTED',
                                     'reason': 'No authorised API to an internal document library is configured; '
                                               'evidence comes from repository files and captured public sources.'}},
                        'repository artifacts + live capture sources', status='OK' if docs else 'NO_DATA')

    @app.get('/api/stream')
    async def stream(request: Request, cursor: int | None = None, channels: str | None = None,
                     instrument: str | None = None):
        last_id = request.headers.get('last-event-id')
        pos = int(last_id) if last_id and last_id.isdigit() else (cursor if cursor is not None else bus.seq)
        wanted = set(channels.split(',')) if channels else None
        if wanted and not wanted <= set(CHANNELS):
            raise HTTPException(400, 'UNKNOWN_CHANNEL')

        async def gen():
            nonlocal pos
            waiter = bus.subscribe()
            loop = asyncio.get_running_loop()
            last_sent = loop.time()
            try:
                yield 'retry: 2000\n\n'
                yield f"event: hello\ndata: {json.dumps({'seq': bus.seq, 'cursor': pos, 'server_time': iso(now())})}\n\n"
                while True:
                    waiter.clear()
                    events, resync, scanned = bus.since(pos, wanted, instrument)
                    if resync:
                        pos = bus.seq
                        yield f"event: resync\ndata: {json.dumps({'seq': pos, 'reason': 'CURSOR_OUT_OF_RETENTION'})}\n\n"
                        continue
                    for e in events:
                        yield f"id: {e['seq']}\nevent: {e['channel']}\ndata: {json.dumps(e, default=str)}\n\n"
                        last_sent = loop.time()
                    progressed = scanned > pos
                    pos = max(pos, scanned)
                    # A channel-filtered client can see nothing for a long time while the bus is busy
                    # with other channels: keep it alive with its own heartbeat every 10 s.
                    if loop.time() - last_sent >= 10:
                        last_sent = loop.time()
                        yield f"event: heartbeat\ndata: {json.dumps({'seq': bus.seq, 'server_time': iso(now())})}\n\n"
                    if progressed:
                        continue
                    try:
                        await asyncio.wait_for(waiter.wait(), 10)
                    except asyncio.TimeoutError:
                        last_sent = loop.time()
                        yield f"event: heartbeat\ndata: {json.dumps({'seq': bus.seq, 'server_time': iso(now())})}\n\n"
                    if await request.is_disconnected():
                        break
            finally:
                bus.unsubscribe(waiter)

        return StreamingResponse(gen(), media_type='text/event-stream',
                                 headers={'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no'})

    return app
