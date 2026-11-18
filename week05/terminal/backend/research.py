"""Strategy research & evidence library built from committed Week05 artifacts (read-only)."""
from __future__ import annotations

import csv
import json
from collections import Counter, defaultdict
from pathlib import Path

from .config import REPO_ROOT, WEEK05_DIR, TERMINAL_DIR
from .util import read_json, sha256_file

RESULTS = WEEK05_DIR / 'results'
RECOVERY = WEEK05_DIR / 'historical_recovery'

STRATEGY_LABELS = {
    'B0': ('NO_TRADE', 'No-trade baseline (theoretical zero)'),
    'B1': ('QUANT_BASELINE', 'Quant baseline: initial momentum after t0+3m'),
    'B2': ('CONTINUATION_REVERSAL', 'Week05 Continuation / Reversal rules'),
    'B3': ('LLM_DECISION', 'LLM decision policy'),
}


def _rel(path: Path) -> str:
    """Repo-relative path; files from another git worktree keep their 'week05/...' suffix."""
    try:
        return str(path.relative_to(REPO_ROOT)).replace('\\', '/')
    except ValueError:
        parts = path.parts
        i = len(parts) - 1 - parts[::-1].index('week05') if 'week05' in parts else 0
        return '/'.join(parts[i:])


def _csv(path: Path) -> list[dict]:
    try:
        with open(path, encoding='utf-8-sig', newline='') as f:
            return list(csv.DictReader(f))
    except OSError:
        return []


def research_summary(live_stats: dict) -> dict:
    bt = read_json(RESULTS / 'backtest.json', {}) or {}
    rec = read_json(RECOVERY / 'backtest_summary.json', {}) or {}
    completion = read_json(RESULTS / 'completion.json', {}) or {}
    strategies = []
    for key, (sid, label) in STRATEGY_LABELS.items():
        if key == 'B3':
            b3 = bt.get('B3') or {}
            strategies.append({'baseline': key, 'strategy_id': sid, 'label': label, 'implemented': True,
                               'offline_status': b3.get('status', 'NOT_VERIFIED'),
                               'offline_reason': b3.get('reason'), 'scenarios': {},
                               'live': live_stats})
            continue
        scen = (bt.get('strategies') or {}).get(key) or {}
        out = {}
        for name, s in scen.items():
            m = s.get('metrics') or {}
            out[name] = {'mode': s.get('mode'), 'eligible_events': len(s.get('eligible_groups') or []),
                         'excluded_events': len(s.get('excluded') or []),
                         'exclusion_reasons': dict(Counter(e.get('reason') for e in s.get('excluded') or [])),
                         'signals': s.get('signal_count'), 'trades': len(s.get('trades') or []),
                         'metrics': {k: m.get(k) for k in ('net_usd', 'gross_usd', 'trades', 'win_rate', 'mean_usd',
                                                           'profit_factor', 'mdd_usd', 'commission_usd',
                                                           'spread_slippage_usd', 'real_fill_rate',
                                                           'independent_events', 'no_trade_events', 'event_pnl',
                                                           'median_usd', 'event_bootstrap_mean_95ci')},
                         'trade_list': [{k: t.get(k) for k in ('event_id', 'entry_time', 'exit_time', 'side', 'net_usd',
                                                                 'gross_usd', 'strategy', 'holding_minutes')}
                                        for t in (s.get('trades') or [])]}
        strategies.append({'baseline': key, 'strategy_id': sid, 'label': label, 'implemented': True,
                           'offline_status': bt.get('status'), 'scenarios': out})
    rows = _csv(RECOVERY / 'backtest_results.csv')
    grades = Counter(r.get('grade') for r in rows if r.get('baseline') == 'B0' and r.get('slippage_ticks_per_side') == '1')
    reasons = Counter()
    per_event = {}
    for r in rows:
        if r.get('baseline') != 'B0' or r.get('slippage_ticks_per_side') != '1':
            continue
        for reason in (r.get('reason') or '').split(';'):
            if reason:
                reasons[reason] += 1
        per_event[r['event_id']] = {'event_id': r['event_id'], 'event_type': r.get('event_type'),
                                    'grade': r.get('grade'), 'split': r.get('split'), 'status': r.get('status'),
                                    'reasons': [x for x in (r.get('reason') or '').split(';') if x]}
    by_type = defaultdict(lambda: Counter())
    for e in per_event.values():
        by_type[e['event_type']][e['grade']] += 1
    return {
        'source': ['week05/results/backtest.json', 'week05/historical_recovery/backtest_summary.json',
                   'week05/historical_recovery/backtest_results.csv', 'week05/results/completion.json'],
        'cost_basis': bt.get('fee_basis'),
        'net_of_costs_default': True,
        'sharpe': {'value': None, 'status': 'NOT_COMPUTABLE',
                   'definition': 'per-event net USD mean / stdev, independent event = London release date; requires >= 2 eligible events'},
        'offline_backtest': {'status': bt.get('status'), 'deployment_gate': bt.get('deployment_gate'),
                             'edge_artifact': bt.get('edge_artifact'), 'frozen_parameters': bt.get('frozen_parameters'),
                             'split': bt.get('split'), 'test_policy': bt.get('test_policy'),
                             'multiple_testing_warning': bt.get('multiple_testing_warning'),
                             'trial_count': bt.get('trial_count')},
        'historical_recovery': {k: rec.get(k) for k in ('executed_at', 'frozen_events', 'formal_events',
                                                        'exploratory_events', 'actual_simulated_trades', 'status',
                                                        'uncertainty', 'fees', 'formal_quote_replay')},
        'event_grades': dict(grades), 'grades_by_type': {k: dict(v) for k, v in by_type.items()},
        'exclusion_reasons': dict(reasons.most_common()),
        'events': sorted(per_event.values(), key=lambda e: e['event_id']),
        'baseline_comparison': _csv(RECOVERY / 'baseline_comparison.csv'),
        'strategies': strategies,
        'completion': {k: completion.get(k) for k in ('generated_at', 'verdict', 'data_status', 'gates',
                                                     'actual_orders', 'actual_fills')},
    }


def historical_events() -> list[dict]:
    out = []
    for r in _csv(RESULTS / 'economic_events.csv'):
        out.append({'event_id': r['event_id'], 'name': r['event_name'], 'kind': r['event_type'],
                    'scheduled_utc': r['release_datetime_utc'], 'scheduled_kst': r['release_datetime_kst'],
                    'reference_period': r['reference_period'],
                    'actual': float(r['actual_value']) if r.get('actual_value') else None, 'unit': r.get('unit'),
                    'actual_status': r.get('actual_status'),
                    'first_release_verified': r.get('first_release_value_verified') == 'True',
                    'consensus': None, 'consensus_status': r.get('consensus_status'),
                    'source_url': r.get('source_url'), 'calendar_url': r.get('calendar_url'),
                    'captured_at': r.get('captured_at'), 'revision_status': r.get('data_revision_status'),
                    'simultaneous': [x for x in (r.get('simultaneous_names') or '').split('|') if x],
                    'warning': r.get('metadata_warning'), 'state': 'HISTORICAL_RELEASED',
                    'instruments': ['M6BZ26', '6BZ26']})
    return out


def upcoming_events() -> list[dict]:
    data = read_json(RESULTS / 'upcoming_events.json', []) or []
    return [{'title': e.get('title'), 'url': e.get('url'), 'scheduled_utc': e.get('utc'),
             'scheduled_kst': e.get('kst'), 'captured_at': e.get('captured_at')} for e in data]


def market_sample() -> dict:
    return read_json(RESULTS / 'market_sample.json', {'events': [], 'bars': []}) or {'events': [], 'bars': []}


def static_documents(live_root: Path) -> list[dict]:
    """Evidence library: every entry points at a real file or URL with a content hash."""
    docs = []

    def add_file(doc_id, title, rel, base, kind, related_events=(), related_theses=()):
        path = base / rel
        if not path.exists():
            return
        docs.append({'document_id': doc_id, 'title': title, 'kind': kind, 'source': 'repository file',
                     'url': None, 'path': _rel(path),
                     'source_published_at': None, 'system_received_at': None, 'valid_from': None,
                     'content_hash': sha256_file(path), 'related_event_ids': list(related_events),
                     'related_thesis_ids': list(related_theses), 'related_decision_ids': []})

    cpi = 'UK_CPI_OCT_2026_RELEASE_2026_11_18'
    add_file('DOC-W05-README', 'Week05 macro event study (research report)', 'README.md', WEEK05_DIR, 'STRATEGY_REPORT',
             related_theses=('TH-W05-H1-CONTINUATION', 'TH-W05-H2-REVERSAL', 'TH-W05-H3-SURPRISE'))
    add_file('DOC-W05-BACKTEST', 'Week05 cost-aware backtest result', 'results/backtest.json', WEEK05_DIR, 'STRATEGY_REPORT',
             related_theses=('TH-W05-H1-CONTINUATION', 'TH-W05-H2-REVERSAL'))
    add_file('DOC-W05-COMPLETION', 'Week05 completion verdict (NO_GO)', 'results/completion.json', WEEK05_DIR, 'STRATEGY_REPORT',
             related_theses=('TH-W05-H1-CONTINUATION', 'TH-W05-H2-REVERSAL'))
    add_file('DOC-HR-README', 'Historical PIT recovery of 48 UK releases', 'historical_recovery/README.md', WEEK05_DIR,
             'RESEARCH_NOTE', related_theses=('TH-W05-H3-SURPRISE',))
    add_file('DOC-HR-BACKTEST-SUMMARY', 'Historical recovery backtest summary (BLOCKED)', 'historical_recovery/backtest_summary.json',
             WEEK05_DIR, 'STRATEGY_REPORT', related_theses=('TH-W05-H1-CONTINUATION', 'TH-W05-H2-REVERSAL', 'TH-W05-H3-SURPRISE'))
    add_file('DOC-LIVE-README', 'UK CPI 2026-11-18 live capture design', 'README.md', live_root, 'THESIS_DOCUMENT',
             related_events=(cpi,), related_theses=('TH-UKCPI-2026-10',))
    add_file('DOC-LIVE-STATUS', 'Live capture status (ORDER_GO / STRATEGY_EVIDENCE)', 'results/status.json', live_root,
             'SYSTEM_STATUS', related_events=(cpi,), related_theses=('TH-UKCPI-2026-10',))
    snap = read_json(live_root / 'consensus_snapshot.json', {}) or {}
    for s in snap.get('sources') or []:
        docs.append({'document_id': f"DOC-SRC-{s['sha256'][:12]}", 'title': f"Consensus source: {s.get('final_url') or s.get('url')}",
                     'kind': 'ECONOMIC_CALENDAR', 'source': 'HTTP capture (week05.live_cpi.sources)',
                     'url': s.get('final_url') or s.get('url'), 'source_published_at': s.get('last_modified'),
                     'system_received_at': s.get('received_at'), 'valid_from': s.get('available_at'),
                     'content_hash': s.get('sha256'), 'related_event_ids': [cpi],
                     'related_thesis_ids': ['TH-UKCPI-2026-10'], 'related_decision_ids': []})
    if snap:
        docs.append({'document_id': 'DOC-CPI-CONSENSUS', 'title': 'Locked pre-release consensus snapshot (headline 3.7 / core 2.8)',
                     'kind': 'ECONOMIC_RELEASE', 'source': 'week05/live_cpi/consensus_snapshot.json', 'url': None,
                     'source_published_at': None, 'system_received_at': snap.get('locked_at'), 'valid_from': snap.get('locked_at'),
                     'content_hash': sha256_file(live_root / 'consensus_snapshot.json'), 'related_event_ids': [cpi],
                     'related_thesis_ids': ['TH-UKCPI-2026-10', 'TH-W05-H3-SURPRISE'], 'related_decision_ids': []})
    boe = read_json(live_root / 'results' / 'boe_context.json')
    if boe:
        docs.append({'document_id': 'DOC-BOE-NOV-2026', 'title': 'BoE Monetary Policy Summary, November 2026 (Bank Rate 4%)',
                     'kind': 'POLICY_ANNOUNCEMENT', 'source': 'Bank of England', 'url': boe.get('source'),
                     'source_published_at': boe.get('decision_published_date'), 'system_received_at': boe.get('available_at'),
                     'valid_from': boe.get('available_at'), 'content_hash': boe.get('sha256'),
                     'related_event_ids': [cpi], 'related_thesis_ids': ['TH-UKCPI-2026-10'], 'related_decision_ids': []})
    docs.append({'document_id': 'DOC-ONS-RELEASE-OCT-2026', 'title': 'ONS release page: Consumer price inflation, UK: October 2026',
                 'kind': 'ECONOMIC_RELEASE', 'source': 'Office for National Statistics',
                 'url': 'https://www.ons.gov.uk/releases/consumerpriceinflationukoctober2026',
                 'source_published_at': None, 'system_received_at': None, 'valid_from': None,
                 'content_hash': None, 'related_event_ids': [cpi], 'related_thesis_ids': ['TH-UKCPI-2026-10'],
                 'related_decision_ids': [], 'observations': 'see economic event ONS poll log'})
    for e in historical_events():
        docs.append({'document_id': f"DOC-ONS-{e['event_id']}", 'title': e['name'], 'kind': 'ECONOMIC_RELEASE',
                     'source': 'Office for National Statistics (current copy, not first-publication proof)',
                     'url': e['source_url'], 'source_published_at': e['scheduled_utc'],
                     'system_received_at': e['captured_at'], 'valid_from': e['captured_at'], 'content_hash': None,
                     'related_event_ids': [e['event_id']], 'related_thesis_ids': [], 'related_decision_ids': []})
    return docs


def load_theses() -> dict:
    return json.loads((TERMINAL_DIR / 'data' / 'theses.json').read_text(encoding='utf-8'))
