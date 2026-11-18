"""Offline evidence join and conservative quality gates; never contacts a broker.

Missing values stay missing. Unit-test metadata is never written to research CSVs.
"""
from __future__ import annotations

from collections import Counter, defaultdict
import csv
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent
PRIMARY = {'CPI': 'CPI_HEADLINE_YOY', 'RETAIL_SALES': 'RETAIL_VOLUME_MOM'}
REQUIRED = {'CPI': ('CPI_HEADLINE_YOY', 'CPI_CORE_YOY'),
            'RETAIL_SALES': ('RETAIL_VOLUME_MOM', 'RETAIL_VOLUME_YOY')}
ALIASES = {'RETAIL_SALES_MOM': 'RETAIL_VOLUME_MOM', 'RETAIL_SALES_YOY': 'RETAIL_VOLUME_YOY'}


def truth(value):
    return value is True or str(value).strip().lower() in ('true', '1', 'yes', 'pass', 'verified')


def timestamp(value):
    # Some publishers emit seven fractional digits, with precision padding zero.
    # Python 3.10 rejects that valid ISO representation; remove only lossless
    # trailing zero padding. Never round a nonzero sub-microsecond publication.
    fraction = re.search(r'\.(\d+)(?=Z|[+-])', str(value))
    if fraction and len(fraction[1]) > 6 and any(v != '0' for v in fraction[1][6:]):
        raise ValueError('UNREPRESENTABLE_SUBMICROSECOND_PRECISION')
    raw = re.sub(r'(\.\d{6})0+(?=Z|[+-])', r'\1', str(value))
    t = datetime.fromisoformat(raw.replace('Z', '+00:00'))
    if t.tzinfo is None:
        raise ValueError('NAIVE_TIMESTAMP')
    return t.astimezone(timezone.utc)


def metric(value):
    v = str(value).strip().upper()
    return ALIASES.get(v, v)


def read_csv(name):
    with (ROOT / name).open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def write_csv(name, rows, fields):
    with (ROOT / name).open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
        w.writeheader()
        w.writerows(rows)


def select_consensus(event, rows):
    """Only provider-identified consensus with an evidenced pre-release timestamp.

    Conflicting verified surveys require an explicit provider policy, never averaging.
    Date-only publications and own-model forecasts cannot pass this gate.
    """
    eligible = []
    for r in rows:
        if metric(r.get('metric')) != PRIMARY[event['event_type']]:
            continue
        if not truth(r.get('pre_release_verified')) or r.get('consensus_value') in (None, ''):
            continue
        if 'consensus_definition_verified' in r and not truth(r['consensus_definition_verified']):
            continue
        kind = str(r.get('forecast_kind', '')).upper()
        if 'FORECAST' in kind or 'AMBIGUOUS' in kind:
            continue
        if any(x in str(r.get('verification_status', '')).upper() for x in ('UNVERIFIED', 'AMBIGUOUS', 'MODEL_FORECAST')):
            continue
        try:
            if timestamp(r['published_at']) >= timestamp(event['release_time_utc']):
                continue
            if r.get('modified_at') and timestamp(r['modified_at']) >= timestamp(event['release_time_utc']):
                continue
            if not math.isfinite(float(r['consensus_value'])):
                continue
        except (KeyError, ValueError, TypeError):
            continue
        eligible.append(r)
    values = {float(r['consensus_value']) for r in eligible}
    if len(values) > 1:
        return None, 'CONFLICTING_VERIFIED_CONSENSUS_REQUIRES_PROVIDER_POLICY'
    if not eligible:
        return None, 'PRE_RELEASE_CONSENSUS_NOT_VERIFIED'
    # Equal values only: no provider averaging or hindsight selection.
    return sorted(eligible, key=lambda r: (r.get('source', ''), r.get('published_at', '')))[0], ''


def assess(event, actual_rows, consensus_rows, market_rows):
    actual = {metric(r.get('metric')): r for r in actual_rows}
    missing = []
    actual_count = sum(r.get('actual_value') not in (None, '') for r in actual_rows)
    complete = all(actual.get(m, {}).get('actual_value') not in (None, '') for m in REQUIRED[event['event_type']])
    first = complete and all(truth(actual[m].get('first_release_verified')) for m in REQUIRED[event['event_type']])
    if not complete:
        missing.append('REQUIRED_ACTUAL_METRICS_MISSING')
    if not first:
        missing.append('FIRST_RELEASE_VINTAGE_NOT_VERIFIED')
    selected, reason = select_consensus(event, consensus_rows)
    if reason:
        missing.append(reason)
    products = []
    for r in market_rows:
        problems = []
        if not truth(r.get('contract_verified')):
            problems.append('HISTORICAL_CONTRACT_NOT_VERIFIED')
        if not truth(r.get('timestamp_verified')):
            problems.append('MINUTE_LABEL_NOT_VERIFIED')
        if not truth(r.get('full_90min')):
            problems.append('INCOMPLETE_90_MINUTE_WINDOW')
        if str(r.get('invalid_ohlc', '0')) not in ('0', '0.0', ''):
            problems.append('INVALID_OHLC')
        price_ok = not problems
        quote_ok = truth(r.get('quotes_verified'))
        latency_ok = truth(r.get('receipt_latency_verified'))
        final_consensus = selected is not None and truth(selected.get('final_snapshot_verified'))
        if first and selected and price_ok:
            grade = 'A' if quote_ok and latency_ok and final_consensus else 'B'
        else:
            grade = 'C' if actual_count else 'D'
        if not quote_ok:
            problems.append('HISTORICAL_BID_ASK_MISSING')
        if not latency_ok:
            problems.append('HISTORICAL_RECEIPT_LATENCY_UNVERIFIED')
        if selected and not final_consensus:
            problems.append('FINAL_PRE_RELEASE_CONSENSUS_SNAPSHOT_NOT_VERIFIED')
        if not truth(r.get('full_95min')):
            problems.append('ENGINE_REQUIRES_95_MINUTE_WINDOW')
        products.append(dict(product=r.get('product', ''), grade=grade,
                             contract=r.get('observed_contract', ''),
                             coverage_pct=r.get('coverage_pct', ''),
                             reasons=missing+problems))
    if not products:
        products = [dict(product='', grade='C' if actual_count else 'D', contract='', coverage_pct='',
                         reasons=missing+['NO_MARKET_COVERAGE_RECORD'])]
    best = min(products, key=lambda p: ('ABCD'.index(p['grade']), -float(p['coverage_pct'] or 0), p['product'] != 'M6B'))
    return dict(event_id=event['event_id'], event_type=event['event_type'],
                release_time_utc=event['release_time_utc'], grade=best['grade'],
                selected_product=best['product'], selected_contract=best['contract'],
                actual_metrics_recovered=actual_count, actual_complete=complete,
                first_release_verified=bool(first), consensus_verified=bool(selected),
                consensus_source=selected.get('source', '') if selected else '',
                coverage_pct=best['coverage_pct'], missing_reasons=';'.join(best['reasons']),
                additional_recovery_path='ONS original vintage; timestamped consensus; dated CME contract trades and MBP-1',
                products=products)


def main():
    events = read_csv('events_48.csv')
    ids = {e['event_id'] for e in events}
    if len(events) != 48 or len(ids) != 48 or Counter(e['event_type'] for e in events) != {'CPI': 24, 'RETAIL_SALES': 24}:
        raise ValueError('FROZEN_48_EVENT_UNIVERSE_CHANGED')
    sources = {n: read_csv(n) for n in ('ons_first_release.csv', 'consensus_pit.csv', 'market_data_coverage.csv')}
    index = {}
    for name, rows in sources.items():
        index[name] = defaultdict(list)
        for r in rows:
            if r['event_id'] not in ids:
                raise ValueError(f'OUT_OF_UNIVERSE_EVENT_IN_{name}')
            index[name][r['event_id']].append(r)
        if set(index[name]) != ids:
            raise ValueError(f'EVENTS_NOT_INVESTIGATED_IN_{name}')
    status = [assess(e, *(index[n][e['event_id']] for n in sources)) for e in events]
    fields = [k for k in status[0] if k != 'products']
    write_csv('recovery_status.csv', status, fields)
    verified = {'generated_at': datetime.now(timezone.utc).isoformat(), 'event_count': 48,
                'grade_definition': {'A': 'First actual, final pre-release consensus snapshot, contract, complete prices, quotes and receipt latency verified',
                                     'B': 'First actual, pre-release consensus, contract and complete prices; execution evidence incomplete',
                                     'C': 'Partial factual recovery; excluded from all performance calculations',
                                     'D': 'Historical information cannot be verified; excluded'},
                'counts': {g: sum(s['grade'] == g for s in status) for g in 'ABCD'},
                'formal_event_ids': [s['event_id'] for s in status if s['grade'] == 'A'],
                'exploratory_event_ids': [s['event_id'] for s in status if s['grade'] == 'B'],
                'events': status,
                'input_hashes': {n: hashlib.sha256((ROOT/n).read_bytes()).hexdigest() for n in ['events_48.csv', *sources]}}
    (ROOT/'verified_events.json').write_text(json.dumps(verified, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'events': len(status), 'grades': verified['counts']}))


if __name__ == '__main__':
    main()
