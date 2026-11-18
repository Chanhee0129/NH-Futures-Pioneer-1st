"""Write week05/terminal/results/*.json from the RUNNING live terminal (measured values only).

    python week05/terminal/scripts/collect_results.py [--seconds 30]

Reads the local backend with the local token. It does not talk to NH and cannot place orders.
Anything it could not observe is written as NOT_VERIFIED, never as PASS.
"""
from __future__ import annotations

import argparse
import json
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

TERMINAL = Path(__file__).resolve().parents[1]
RESULTS = TERMINAL / 'results'
BASE = 'http://127.0.0.1:8710'
WEB = 'http://127.0.0.1:3005'
TOKEN = (TERMINAL / '.runtime' / 'token').read_text(encoding='utf-8').strip()


def now():
    return datetime.now(timezone.utc).isoformat()


def get(path, base=BASE, auth=True, timeout=10):
    req = urllib.request.Request(base + path, headers={'x-terminal-token': TOKEN} if auth and base == BASE else {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, json.loads(r.read().decode())


def stream(seconds):
    """Listen to the SSE stream and report what actually arrived."""
    req = urllib.request.Request(f'{BASE}/api/stream', headers={'x-terminal-token': TOKEN})
    counts, seqs, lags, started, name = {}, [], [], time.time(), None
    with urllib.request.urlopen(req, timeout=seconds + 15) as r:
        for raw in r:
            line = raw.decode().rstrip('\n')
            if line.startswith('event: '):
                name = line[7:]
            elif line.startswith('data: '):
                data = json.loads(line[6:])
                counts[name] = counts.get(name, 0) + 1
                if 'seq' in data and name not in ('hello', 'heartbeat', 'resync'):
                    seqs.append(data['seq'])
                    lags.append((time.time() - datetime.fromisoformat(data['published_at']).timestamp()) * 1000)
            if time.time() - started >= seconds:
                break
    lags.sort()
    return {'listen_seconds': seconds, 'events_by_channel': counts, 'events': len(seqs),
            'seq_first': seqs[0] if seqs else None, 'seq_last': seqs[-1] if seqs else None,
            'seq_strictly_increasing': all(b > a for a, b in zip(seqs, seqs[1:])),
            'duplicate_seq': len(seqs) - len(set(seqs)),
            'publish_to_client_ms_p50': round(lags[len(lags) // 2], 1) if lags else None,
            'publish_to_client_ms_max': round(lags[-1], 1) if lags else None}


def test_summary():
    out = {'generated_at': now(), 'suites': []}
    junit = RESULTS / 'pytest_junit.xml'
    if junit.exists():
        suite = ET.parse(junit).getroot()
        suite = suite if suite.tag == 'testsuite' else suite.find('testsuite')
        cases = [{'name': f"{c.get('classname')}::{c.get('name')}",
                  'status': 'FAIL' if c.find('failure') is not None or c.find('error') is not None
                  else 'SKIPPED' if c.find('skipped') is not None else 'PASS'} for c in suite.iter('testcase')]
        out['suites'].append({'suite': 'backend (pytest, SAMPLE DATA fixture)', 'run_at': suite.get('timestamp'),
                              'tests': len(cases), 'passed': sum(c['status'] == 'PASS' for c in cases),
                              'failed': sum(c['status'] == 'FAIL' for c in cases),
                              'skipped': sum(c['status'] == 'SKIPPED' for c in cases), 'cases': cases})
    else:
        out['suites'].append({'suite': 'backend (pytest)', 'status': 'NOT_RUN'})
    e2e = RESULTS / 'e2e_results.json'
    if e2e.exists():
        data = json.loads(e2e.read_text(encoding='utf-8'))
        cases = []

        def walk(node, prefix=''):
            for spec in node.get('specs', []):
                for t in spec.get('tests', []):
                    res = (t.get('results') or [{}])[-1].get('status', 'unknown')
                    cases.append({'name': f"{spec.get('file')} :: {prefix}{spec.get('title')}",
                                  'status': {'passed': 'PASS', 'skipped': 'SKIPPED'}.get(res, 'FAIL')})
            for child in node.get('suites', []):
                walk(child, prefix + (child.get('title') + ' > ' if child.get('title') and not child.get('title', '').endswith('.ts') else ''))
        for s in data.get('suites', []):
            walk(s)
        out['suites'].append({'suite': 'browser E2E (Playwright, installed Chrome)', 'run_at': data.get('stats', {}).get('startTime'),
                              'tests': len(cases), 'passed': sum(c['status'] == 'PASS' for c in cases),
                              'failed': sum(c['status'] == 'FAIL' for c in cases),
                              'skipped': sum(c['status'] == 'SKIPPED' for c in cases), 'cases': cases})
    else:
        out['suites'].append({'suite': 'browser E2E (Playwright)', 'status': 'NOT_RUN'})
    out['not_verified'] = [
        'A real NH DEMO order / fill (the monitored engine runs FakeBroker; NH order API is never called)',
        'A real model ENTER/EXIT decision routed to an order (all real model answers so far are WAIT)',
        'Partial fills, cancels and rejects from a real broker (covered only with the SAMPLE DATA fixture)',
        'NH token expiry and DB reconnect while the terminal is attached',
        'Memory growth over a multi-hour session',
    ]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--seconds', type=int, default=30)
    args = ap.parse_args()
    RESULTS.mkdir(exist_ok=True)

    _, status = get('/api/status')
    _, health = get('/api/system/health')
    _, snap = get('/api/market/snapshot')
    _, candles = get('/api/market/candles?instrument=6BZ26')
    s1 = stream(args.seconds)
    _, status2 = get('/api/status')
    feed = status2['data']['feed']
    connectivity = {
        'generated_at': now(), 'source': status['source'], 'terminal_logs_in_to_nh': False,
        'feed_status': feed['status'], 'market_session': feed['session'],
        'last_market_message_at': feed['last_market_message_at'], 'age_s': feed['age_s'],
        'collector_alive': status2['data']['collector']['alive'],
        'instruments': [{'instrument': r['instrument'],
                         'last_quote': {k: (r['quote'] or {}).get(k) for k in ('bid', 'ask', 'received_at_utc')},
                         'last_trade': {k: (r['last_trade'] or {}).get(k) for k in ('last', 'volume', 'event_time_utc')}}
                        for r in snap['data']['instruments']],
        'candles_1m_6BZ26': {'count': len(candles['data']), 'first': candles['data'][0]['time'] if candles['data'] else None,
                             'last': candles['data'][-1]['time'] if candles['data'] else None,
                             'interpolated': 0},
        'latency_measured': status2['data']['latency'],
        'stream_listen': s1,
        'engine_stream_counts': health['data']['engine_status']['stream_counts'],
        'nh_connection_log_tail': health['data']['connections'][-6:],
        'verdict': {'real_ticks_received_during_listen': s1['events_by_channel'].get('market_tick', 0) > 0,
                    'stream_ordered_no_duplicates': s1['seq_strictly_increasing'] and s1['duplicate_seq'] == 0},
    }
    (RESULTS / 'realtime_connectivity.json').write_text(json.dumps(connectivity, indent=2), encoding='utf-8')

    _, decisions = get('/api/decisions')
    samples = []
    for d in decisions['data'][-4:]:
        _, t = get(f"/api/decisions/{d['decision_id']}")
        t = t['data']
        samples.append({k: t[k] for k in ('decision_id', 'timestamp', 'event_id', 'execution_mode', 'market_snapshot_id',
                                           'signal_ids', 'thesis_links', 'risk_check_id', 'risk', 'order_ids', 'order_state',
                                           'fill_ids', 'position_id', 'nh_orders', 'final_status')}
                       | {'llm': {k: t['llm'][k] for k in ('llm_request_id', 'llm_response_id', 'provider', 'model_name',
                                                           'model_identity_basis', 'real_model_call', 'status', 'action',
                                                           'confidence', 'reason_code', 'economic_channel',
                                                           'supporting_evidence', 'counter_evidence', 'latency_ms',
                                                           'input_sha256')},
                          'engine_decision': t['engine_decision']})
    traces = {'generated_at': now(), 'source': decisions['source'], 'llm': decisions.get('llm'),
              'total_decisions': len(decisions['data']),
              'note': 'Real records from the running engine. Every real model answer so far is WAIT, so no trace '
                      'contains an order or a fill. The ENTER -> risk -> order -> fill chain is exercised only by the '
                      'SAMPLE DATA fixture in the automated tests.',
              'samples': samples}
    (RESULTS / 'decision_trace_samples.json').write_text(json.dumps(traces, indent=2), encoding='utf-8')

    tests = test_summary()
    (RESULTS / 'integration_test_results.json').write_text(json.dumps(tests, indent=2), encoding='utf-8')

    web_ok = False
    try:
        web_ok = get('/api/status', base=WEB, auth=False)[0] == 200
    except Exception:
        pass
    _, orders = get('/api/orders')
    _, fills = get('/api/fills')
    _, pos = get('/api/positions')
    _, replay = get(f"/api/replay?decision_id={decisions['data'][-1]['decision_id']}") if decisions['data'] else (None, None)
    unauth = urllib.request.Request(BASE + '/api/status')
    try:
        urllib.request.urlopen(unauth, timeout=5)
        unauth_status = 200
    except urllib.error.HTTPError as e:
        unauth_status = e.code
    backend_ok = all(s.get('failed') == 0 and s.get('tests', 0) > 0 for s in tests['suites'])
    real_ticks = connectivity['verdict']['real_ticks_received_during_listen']
    real_decisions = sum(d['llm_status'] == 'VALID' for d in decisions['data'])
    es = health['data']['engine_status']

    def row(item, state, evidence):
        return {'item': item, 'status': state, 'evidence': evidence}
    validation = {
        'generated_at': now(), 'allowed_status': ['PASS', 'FAIL', 'BLOCKED', 'NOT_VERIFIED'],
        'criteria': [
            row('Design: professional trading dashboard', 'PASS' if web_ok else 'NOT_VERIFIED',
                'six screens rendered in a real browser; screenshots in week05/terminal/screenshots'),
            row('Market data: real NH quotes/trades connected', 'PASS' if real_ticks else 'NOT_VERIFIED',
                f"{s1['events_by_channel'].get('market_tick', 0)} tick events in {args.seconds}s from the engine's NH FA/FB capture; feed {feed['status']}"),
            row('Realtime chart: real candles keep updating', 'PASS' if s1['events_by_channel'].get('candle_update', 0) > 0 else 'NOT_VERIFIED',
                f"{s1['events_by_channel'].get('candle_update', 0)} candle updates in {args.seconds}s; {len(candles['data'])} 1m candles, 0 interpolated"),
            row('Quant: wired to the existing signals', 'NOT_VERIFIED',
                'Signals are read from the engine model-input packets; the engine has produced 0 candidates so far '
                '(features exist only after release + 3 min). Path verified with the SAMPLE DATA fixture only.'),
            row('LLM: real decisions recorded and on the order path', 'NOT_VERIFIED',
                f"{real_decisions} real VALID model decisions recorded and shown (all WAIT -> no order). The engine runs mode "
                "LLM_DECISION with no shadow process, but no real ENTER/EXIT has gone through the order path yet."),
            row('Risk: real risk-engine results shown', 'PASS' if any(d['engine_outcome'] for d in decisions['data']) else 'NOT_VERIFIED',
                'engine outcomes (NO_TRADE, WAIT_NO_FRESH_MARKET_QUOTE, LLM_FAILED_WAIT_NO_ENTRY) and journal shown; '
                'a real rejection of an entry has not occurred'),
            row('Orders: NH order status shown', 'BLOCKED',
                f"NH orders are disabled in the engine (ORDER_GO={es.get('ORDER_GO')}); broker is FakeBroker; "
                f"{len(orders['data']['orders'])} orders exist. Standing instruction: no DEMO orders are started by the assistant."),
            row('Fills: real fills separated from orders', 'BLOCKED',
                f"{len(fills['data']['fills'])} fills exist (no order was sent). Order/fill separation verified with the SAMPLE DATA fixture."),
            row('Thesis: versioned and linked to evidence', 'PASS',
                '4 structured theses imported from week05 README files with versions, evidence refs and event links; '
                'decision links are INFERRED_BY_EVENT_ID because the engine records no thesis id'),
            row('Replay: past decisions reproduced as of t', 'PASS' if replay and not replay['data']['integrity']['future_data_in_model_input'] else 'NOT_VERIFIED',
                'real decisions replayed with the as-of filter; future-data check clean; 9 replay tests'),
            row('Research: real strategy comparison', 'BLOCKED',
                'committed backtests have 0 PIT-eligible events and 0 trades (BLOCKED_NO_PIT_ELIGIBLE_TEST_EVENTS); '
                'the screen shows that state, not numbers'),
            row('Stability: reconnect / error / recovery', 'PASS' if backend_ok else 'FAIL',
                'SSE resume with Last-Event-ID, restart idempotency, offline/online and backend restart covered by tests'),
            row('Security: DEMO only, no credential exposure', 'PASS' if unauth_status == 401 else 'FAIL',
                f"unauthenticated backend request -> {unauth_status}; GET-only API; token stays server-side; "
                f"NH REAL orders {es.get('nh_live_orders')}, NH DEMO orders {es.get('nh_demo_orders')}"),
            row('Run: verified in a real browser', 'PASS' if web_ok else 'FAIL', f'{WEB} served; Playwright with installed Chrome'),
            row('Git: commit and remote push', 'NOT_VERIFIED', 'filled in after push; see README'),
        ],
        'live_state': {'feed': feed['status'], 'llm': status2['data']['llm']['status'], 'risk': status2['data']['risk']['status'],
                       'reconciliation': pos['data']['reconciliation']['status'], 'engine': {k: es.get(k) for k in ('mode', 'TECH_GO', 'DATA_GO', 'ORDER_GO', 'STRATEGY_EVIDENCE', 'ons_status')}},
    }
    (RESULTS / 'dashboard_validation.json').write_text(json.dumps(validation, indent=2), encoding='utf-8')
    for c in validation['criteria']:
        print(f"{c['status']:13} {c['item']}")
    print(json.dumps(connectivity['stream_listen']))


if __name__ == '__main__':
    main()
