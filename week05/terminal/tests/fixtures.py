"""SAMPLE DATA fixture: a synthetic `week05/live_cpi`-shaped directory.

Used only by tests and by the sample server (which labels every screen SAMPLE DATA).
Prices, decisions, orders and fills here are invented. File formats are copied from the
real engine so the adapter under test reads exactly what it reads in production.
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

UTC = timezone.utc
KST = ZoneInfo('Asia/Seoul')
EVENT_ID = 'UK_CPI_OCT_2026_RELEASE_2026_11_18'  # reuses the real id so thesis links resolve
SYMBOLS = ('6BZ26', 'M6BZ26')
IDS = {k: hashlib.md5(k.encode()).hexdigest() for k in ('wait', 'failed', 'long', 'blocked', 'exit', 'open')}


def _w(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=1), encoding='utf-8')


def _append(path: Path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a', encoding='utf-8') as f:
        for r in rows:
            f.write(json.dumps(r) + '\n')


def price_at(t: datetime, release: datetime) -> float:
    """Deterministic path: quiet before the release, a jump, then a drift up."""
    m = (t - release).total_seconds() / 60
    rnd = random.Random(int(t.timestamp()) // 20)
    base = 1.3200 + (0.0012 + 0.00004 * min(m, 25) if m >= 0 else 0.00001 * (m % 7))
    return round(base + rnd.choice((-0.0001, 0.0, 0.0, 0.0001)), 4)


def fa(sym: str, t: datetime, price: float, qty: int, cum: int, **flags) -> dict:
    k = t.astimezone(KST)
    return {'received_at': (t + timedelta(milliseconds=210)).isoformat(), 'channel': 'FA', 'symbol': sym,
            'body': {'sym': sym, 'ko_trd_dt': k.strftime('%Y%m%d'), 'ko_exec_tm': k.strftime('%H%M%S'),
                     'last_pric': f'{price:.4f}', 'exec_qty': str(qty), 'cum_trd_qty': str(cum),
                     'bid_best_pric': f'{price - 0.0001:.4f}', 'ask_best_pric': f'{price:.4f}',
                     'bid_qty': '12', 'ask_qty': '9', 'seq_no': '0001', 'exch_tm': t.strftime('%H%M%S')},
            'source_at': t.isoformat(), 'clock_basis': 'NH_ko_trd_dt_ko_exec_tm', 'latency_ms': 210.0,
            'duplicate': False, 'out_of_order': False, 'accepted': True, 'volume_gap': False, **flags}


def fb(sym: str, t: datetime, price: float) -> dict:
    body = {'sym': sym, 'ko_exec_tm': t.astimezone(KST).strftime('%H%M%S'), 'exch_tm': t.strftime('%H%M%S')}
    for i in range(1, 6):
        body[f'bid_pric_{i}'] = f'{price - 0.0001 * i:.4f}'
        body[f'ask_pric_{i}'] = f'{price + 0.0001 * (i - 1):.4f}'
        body[f'bid_qty_{i}'] = str(10 * i)
        body[f'ask_qty_{i}'] = str(8 * i)
    return {'received_at': (t + timedelta(milliseconds=180)).isoformat(), 'channel': 'FB', 'symbol': sym, 'body': body,
            'source_at': t.isoformat(), 'clock_basis': 'NH_time_only_nearest_KST_day', 'latency_ms': 180.0,
            'duplicate': False, 'out_of_order': False, 'accepted': True}


def ticks_between(start: datetime, end: datetime, release: datetime, cum: dict) -> list[dict]:
    rows, t = [], start.replace(microsecond=0)
    t += timedelta(seconds=(-t.second) % 5)  # 5-second grid, whatever second the caller starts on
    while t < end:
        for sym in SYMBOLS:
            p = price_at(t, release)
            if t.second % 10 == 0:
                rows.append(fb(sym, t, p))
            if t.second % (20 if sym == '6BZ26' else 60) == 5:
                cum[sym] += 2
                rows.append(fa(sym, t, p, 2, cum[sym]))
        t += timedelta(seconds=5)
    return rows


def _call(cid, started, action, status='VALID', candidates=(), actual=None, features=None, position=0):
    received = started + timedelta(seconds=7.5)
    packet = {
        'as_of': (started - timedelta(milliseconds=8)).isoformat(), 'event_id': EVENT_ID,
        'event': {'release_time': None, 'reference_month': '2026-10', 'actual': actual, 'core_actual': 2.9 if actual else None,
                  'consensus': 3.7, 'core_consensus': 2.8, 'previous': 3.5, 'core_previous': 2.8,
                  'surprise_pp': round(actual - 3.7, 4) if actual else None, 'core_surprise_pp': 0.1 if actual else None,
                  'actual_available_at': None, 'simultaneous': ['core CPI', 'CPIH', 'services CPI', 'PPI'],
                  'bank_rate_percent': 4.0, 'market_implied_forward_curve': None},
        'market': {s: {'quote': {'symbol': s, 'bid': 1.3211, 'ask': 1.3212, 'observed_at': started.isoformat(),
                                 'received_at': started.isoformat()},
                       'quote_fresh': True, 'features': features if s == 'M6BZ26' else None, 'spread_ticks': 1.0}
                   for s in SYMBOLS},
        'descriptive_quote_reactions': {'baseline': {}, 'horizons': {}},
        'portfolio': {'position': position, 'order_status': 'NONE', 'remaining_risk_usd': 75.0, 'entries_today': 0,
                      'entry_cutoff': '17:30 KST'},
        'candidates': list(candidates), 'validated_edge': False, 'execution_scope': 'FAKE_BROKER_ONLY',
        'evidence': {'consensus': {'available_at': (started - timedelta(hours=2)).isoformat(), 'headline': 3.7, 'core': 2.8},
                     'market': {'available_at': (started - timedelta(milliseconds=8)).isoformat(), 'source': 'SAMPLE', 'limitations': {}},
                     'policy': {'available_at': (started - timedelta(hours=2)).isoformat(), 'validated_oos_edge': False}},
        'allowed_reasons': ['INSUFFICIENT_EDGE', 'UNCERTAIN'],
    }
    out = {'call_id': cid, 'input': packet,
           'input_sha256': hashlib.sha256(json.dumps(packet, sort_keys=True).encode()).hexdigest(),
           'model_identity_basis': 'SAMPLE_FIXTURE', 'model_requested': 'sample-model', 'provider': 'sample_fixture',
           'real_model_call': False, 'received_at': received.isoformat(), 'started_at': started.isoformat(),
           'status': status, 'usage': {'input_tokens': 1000, 'output_tokens': 50}}
    if status == 'VALID':
        out['analysis'] = {'action': action, 'confidence': 0.6, 'counterevidence': ['NO_VALIDATED_OOS_EDGE'],
                           'economic_channel': 'RATE_EXPECTATION_REPRICING' if action != 'WAIT' else 'INSUFFICIENT_RELEASE_INFORMATION',
                           'evidence_refs': ['consensus', 'market'] + (['official_actual'] if actual else []),
                           'reason_code': 'CONTINUATION_CONFIRMED' if action == 'LONG' else 'INSUFFICIENT_EDGE',
                           'strategy_type': 'continuation' if action == 'LONG' else 'none'}
        out['transport_status'] = 'completed'
    else:
        out['error_type'] = 'TimeoutError'
    return out, received


def build_fixture(root: Path, at: datetime | None = None, pid: int | None = None, with_decisions: bool = True) -> dict:
    """Write a complete sample engine directory. `at` is 'now' for the scene (release = at - 25 min)."""
    root = Path(root)
    at = (at or datetime.now(UTC)).replace(microsecond=0)
    release = (at - timedelta(minutes=25)).replace(second=0)
    rt = root / 'runtime'
    rt.mkdir(parents=True, exist_ok=True)
    _w(root / 'event_manifest.json', {
        'event_id': EVENT_ID, 'event_name': 'SAMPLE - Consumer price inflation, UK (fixture)',
        'release_time_utc': release.isoformat(), 'release_time_kst': release.astimezone(KST).isoformat(),
        'reference_month': '2026-10', 'primary_contract': 'M6BZ26', 'liquidity_reference': '6BZ26',
        'order_mode': 'READ_ONLY_AND_FAKE_BROKER_ONLY', 'simultaneous_information': ['core CPI', 'CPIH'],
        'source_release_url': 'https://example.invalid/sample-release',
        'parameters': {'z_threshold': 1.5, 'breakout_ticks': 1, 'reversal_fraction': 0.5, 'holding_minutes': 15}})
    locked = release - timedelta(hours=2)
    _w(root / 'consensus_snapshot.json', {'event_id': EVENT_ID, 'headline': 3.7, 'core': 2.8, 'previous': 3.5,
                                          'core_previous': 2.8, 'locked_at': locked.isoformat(), 'sources': []})
    actual_at = release + timedelta(seconds=5)
    actual = {'actual': 3.9, 'core_actual': 2.9, 'published_at': release.isoformat(), 'received_at': actual_at.isoformat(),
              'available_at': actual_at.isoformat(), 'source': 'https://example.invalid/sample-bulletin',
              'sha256': 'a' * 64, 'surprise_pp': 0.2, 'core_surprise_pp': 0.1, 'revision_flag': False,
              'first_observed_not_archival_proof': True}
    capture = [{'kind': 'ONS_POLL', 'received_at': (release - timedelta(minutes=m)).isoformat(), 'http_status': 200,
                'sha256': 'b' * 64, 'state': 'PRE_RELEASE_ACTUAL_NULL'} for m in (30, 20, 10, 1)]
    capture.append({'kind': 'FIRST_OBSERVED_OFFICIAL_ACTUAL', **actual})
    _append(root / 'event_capture.jsonl', capture)

    cum = {s: 100 for s in SYMBOLS}
    rows = ticks_between(at - timedelta(minutes=60), at, release, cum)
    dup = dict(rows[40], duplicate=True)                       # flagged by the collector
    silent_dup = dict(next(r for r in rows if r['channel'] == 'FA'))  # identical trade, not flagged
    late = fa('6BZ26', at - timedelta(minutes=30, seconds=3), 9.9999, 1, 1, out_of_order=True, accepted=False)
    _append(rt / 'market_ticks.jsonl', rows + [dup, silent_dup, late])
    _append(rt / 'connections.jsonl', [{'at': (at - timedelta(minutes=61)).isoformat(), 'connected': True}])
    bar_start = (release - timedelta(minutes=10))
    _append(rt / 'completed_bars.jsonl', [{'symbol': '6BZ26', 'start': bar_start.isoformat(), 'open': 1.32, 'high': 1.3201,
                                          'low': 1.3199, 'close': 1.32, 'volume': 6.0,
                                          'received_at': (bar_start + timedelta(seconds=58)).isoformat(),
                                          'available_at': (bar_start + timedelta(seconds=63)).isoformat(),
                                          'source': 'NH_FA_TIMESTAMP_AGGREGATION', 'label_verified': True, 'synthetic': False}])
    _append(rt / 'invalidated_bars.jsonl', [{'symbol': '6BZ26', 'start': (release - timedelta(minutes=9)).isoformat()}])

    orders, log, audit, calls = {}, [], [('ACCOUNT_RECONCILED', {})], []
    state = {'position': 0, 'pending': None, 'blocked': False, 'reconciled': True, 'ownership_ok': True, 'day_pnl': 0.0,
             'unrealized': 0.0, 'entries_today': 0, 'day': at.astimezone(KST).date().isoformat(), 'owner': 'week05'}
    if with_decisions:
        cand = {'strategy': 'continuation', 'side': 'LONG', 'signal_time': (release + timedelta(minutes=4)).isoformat(),
                'stop_ticks': 6, 'target_ticks': 12, 'holding_minutes': 15, 'structure_price': 1.32}
        feats = {'z': 2.4, 'impulse': 0.0009, 'retracement': 0.1, 'sigma_1m': 0.0002, 'volume_ratio': 3.0}
        plan = [
            ('wait', release - timedelta(minutes=10), 'WAIT', 'VALID', (), None, None, 'NO_TRADE'),
            ('failed', release - timedelta(minutes=5), None, 'LLM_FAILED_NO_ENTRY', (), None, None, 'LLM_FAILED_WAIT_NO_ENTRY'),
            ('long', release + timedelta(minutes=4, seconds=5), 'LONG', 'VALID', (cand,), 3.9, feats, 'ORDER_ACKNOWLEDGED_NOT_FILLED'),
            ('blocked', release + timedelta(minutes=8), 'SHORT', 'VALID', (cand,), 3.9, feats, 'MODEL_DIRECTION_POLICY_BLOCKED'),
            ('exit', release + timedelta(minutes=15), 'EXIT', 'VALID', (), 3.9, feats, 'ORDER_ACKNOWLEDGED_NOT_FILLED'),
            ('open', release + timedelta(minutes=19), 'LONG', 'VALID', (cand,), 3.9, feats, 'ORDER_ACKNOWLEDGED_NOT_FILLED'),
        ]
        for key, started, action, status, cands, act, f, outcome in plan:
            call, received = _call(IDS[key], started, action, status, cands, act, f, position=1 if key == 'exit' else 0)
            call['input']['event']['release_time'] = release.isoformat()
            calls.append(call)
            _w(root / 'results' / 'model_calls' / f'{IDS[key]}.json', call)
            log.append({'at': (received + timedelta(milliseconds=120)).isoformat(), 'mode': 'LLM_DECISION_FAKE_ONLY',
                        'call_id': IDS[key], 'llm_status': status, 'model_action': action or 'WAIT',
                        'quant_candidates': list(cands), 'risk_and_execution_result': outcome,
                        'fake_position': 1 if key in ('long', 'blocked') else 0, 'nh_orders': 0})
            if status == 'VALID':
                mapped = {'LONG': 'ENTER_LONG', 'SHORT': 'ENTER_SHORT', 'WAIT': 'NO_TRADE', 'EXIT': 'EXIT'}[action]
                audit.append(('LLM_DECISION', {'decision': {'event_id': EVENT_ID, 'decision_id': IDS[key],
                                                            'decision_time': received.isoformat(), 'action': mapped,
                                                            'side': 'LONG' if action in ('LONG', 'EXIT') else 'SHORT' if action == 'SHORT' else 'FLAT',
                                                            'quantity': 0 if action == 'WAIT' else 1}}))
            audit.append((outcome, {}))
            if key in ('long', 'exit', 'open'):
                side = 'SHORT' if key == 'exit' else 'LONG'
                px = {'long': 1.3214, 'exit': 1.3219, 'open': 1.3221}[key]
                filled = key != 'open'
                orders[IDS[key]] = {'symbol': 'M6BZ26', 'side': side, 'quantity': 1, 'limit': px + (0.0001 if side == 'LONG' else -0.0001),
                                    'submitted_at': (received + timedelta(milliseconds=90)).isoformat(),
                                    'status': 'FILLED' if filled else 'ACCEPTED', 'filled': 1 if filled else 0,
                                    'remaining': 0 if filled else 1, 'average_price': px if filled else None}
                audit.append(('ORDER_REQUEST_DURABLE', {'side': side, 'quantity': 1, 'is_exit': key == 'exit'}))
                if filled:
                    audit.append(('FILL_RECONCILED', {'quantity': 1, 'price': px, 'is_exit': key == 'exit'}))
        state.update(day_pnl=round((1.3219 - 1.3214) / 0.0001 * 0.625 - 2.0, 4), entries_today=2,
                     pending={'order_id': IDS['open'], 'is_exit': False})
        _append(root / 'decision_log.jsonl', log)
    _w(rt / 'fake_broker.json', {'position': 0, 'orders': orders})

    db = sqlite3.connect(rt / 'engine.sqlite')
    db.execute('CREATE TABLE state (id INTEGER PRIMARY KEY, payload TEXT NOT NULL)')
    db.execute('CREATE TABLE decisions (id TEXT PRIMARY KEY)')
    db.execute('CREATE TABLE audit (seq INTEGER PRIMARY KEY, kind TEXT, payload TEXT)')
    db.execute('INSERT INTO state VALUES (1, ?)', (json.dumps(state),))
    db.executemany('INSERT INTO audit(kind, payload) VALUES (?, ?)', [(k, json.dumps(p)) for k, p in audit])
    db.commit()
    db.close()

    pid = pid if pid is not None else os.getpid()
    _w(root / 'results' / 'process_status.json', {'at': at.isoformat(), 'attempt': 1, 'collector_pid': pid, 'running': True,
                                                 'nh_orders_enabled': False, 'supervisor_pid': pid,
                                                 'until': (at + timedelta(hours=2)).isoformat()})
    _w(root / 'results' / 'status.json', {'at': at.isoformat(), 'mode': 'RUNNING', 'TECH_GO': 'GO', 'DATA_GO': 'SAMPLE',
                                         'ORDER_GO': 'NO_GO_NH_ORDERS_DISABLED', 'STRATEGY_EVIDENCE': 'INSUFFICIENT',
                                         'blockers': ['SAMPLE_FIXTURE'], 'ons_status': 'CAPTURED', 'pid': pid,
                                         'stream_connected': True, 'stream_healthy': True, 'stream_counts': {},
                                         'nh_demo_orders': 0, 'nh_live_orders': 0, 'fees_verified': False,
                                         'performance': {'nh_realized_pnl': None}})
    return {'root': root, 'at': at, 'release': release, 'ids': IDS, 'cum': cum, 'actual_at': actual_at}


def append_live(scene: dict, start: datetime, end: datetime):
    """Append fresh sample ticks (used by the sample server and by reconnect tests)."""
    rows = ticks_between(start, end, scene['release'], scene['cum'])
    _append(Path(scene['root']) / 'runtime' / 'market_ticks.jsonl', rows)
    return rows
