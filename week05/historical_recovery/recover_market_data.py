"""Read-only historical market audit. No NH client, credentials, sockets or order code.

Run from repository root: python -m week05.historical_recovery.recover_market_data
Only public documentation and explicitly advertised no-account samples are downloaded.
Use --offline to recompute coverage from the existing private snapshot without networking.
No paid or authenticated API is called, even if an API key happens to exist.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime, timedelta, timezone, date
import hashlib
import json
import math
from pathlib import Path
import shutil
import statistics
import time
import urllib.request
import urllib.error
import zipfile
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
SOURCE = Path('D:/PycharmProjects/nh-week05-macro-event/week05/runtime/dataset.json')
UTC = timezone.utc
PRIVATE = ROOT / '_private'
SOURCE_DIR = PRIVATE / 'market_sources'
RULES = {
    '6B': 'https://www.cmegroup.com/rulebook/CME/III/250/251/251.pdf',
    'M6B': 'https://www.cmegroup.com/rulebook/CME/III/250/290/290.pdf',
}
PUBLIC = [
    ('cme_6b_rule.pdf', RULES['6B']),
    ('cme_m6b_rule.pdf', RULES['M6B']),
    ('databento_dataset.html', 'https://databento.com/datasets/GLBX.MDP3'),
    ('databento_pricing.html', 'https://databento.com/pricing'),
    ('hfd_m6b.html', 'https://historicalfuturesdata.com/browse/M6B'),
    ('hfd_6b.html', 'https://historicalfuturesdata.com/browse/6B'),
    ('hfd_docs.html', 'https://historicalfuturesdata.com/docs'),
    ('hfd_m6b_free_nov2026.parquet', 'https://historicalfuturesdata.com/samples/M6B/10s/cme.m6b.bars.10s.2026-11.parquet'),
    ('hfd_6b_free_nov2026.parquet', 'https://historicalfuturesdata.com/samples/6B/10s/cme.6b.bars.10s.2026-11.parquet'),
    ('firstrate_b6.html', 'https://firstratedata.com/i/futures/B6'),
    ('firstrate_b6_free.zip', 'https://frd001.s3.us-east-2.amazonaws.com/frd_sample_futures_B6.zip'),
]


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


def csv_write(path, rows):
    with path.open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def stamp(value):
    d = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if d.tzinfo is None:
        raise ValueError('NAIVE_TIMESTAMP')
    return d.astimezone(UTC)


def candidate(product, day):
    """Nearest quarterly expiry, a disclosed RULE candidate, not an active-master claim.

    Weekend-only approximate business-day expiry intentionally stays UNVERIFIED.
    No event in this frozen set falls on the computed termination day itself.
    """
    for y in (day.year, day.year + 1):
        for month, code in ((3, 'H'), (6, 'M'), (9, 'U'), (12, 'Z')):
            first = date(y, month, 1)
            wednesday = first + timedelta(days=(2 - first.weekday()) % 7 + 14)
            end = wednesday - timedelta(days=2)
            if day < end:
                return f'{product}{code}{str(y)[2:]}', end.isoformat()
    raise AssertionError('QUARTER_NOT_FOUND')


def fetch_public():
    """At most len(PUBLIC) requests, sequential, 20s timeout, 4 MiB cap, no retries."""
    SOURCE_DIR.mkdir(parents=True, exist_ok=True)
    audit_path = ROOT / 'market_source_probe.json'
    log = json.loads(audit_path.read_text(encoding='utf-8')) if audit_path.exists() else []
    already = {r['url'] for r in log}
    denied_hosts = set()
    for name, url in PUBLIC:
        if url in already:
            continue  # A failed request is evidence too; no automatic retry.
        host = urllib.parse.urlparse(url).hostname
        if host in denied_hosts:
            log.append({'url': url, 'status': 'SKIPPED_AFTER_RATE_LIMIT', 'file': None})
            continue
        start = time.monotonic()
        row = {'url': url, 'requested_at': datetime.now(UTC).isoformat(), 'http_status': None,
               'status': 'NOT_VERIFIED', 'file': None, 'sha256': None, 'bytes': 0}
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'NH-Pioneer-Historical-Research/1.0'})
            with urllib.request.urlopen(req, timeout=20) as response:
                raw = response.read(4 * 1024 * 1024 + 1)
                row.update(http_status=response.status, final_url=response.url,
                           content_type=response.headers.get('Content-Type'))
                if len(raw) > 4 * 1024 * 1024:
                    raise ValueError('RESPONSE_SIZE_LIMIT')
            target = SOURCE_DIR / name
            target.write_bytes(raw)
            row.update(status='HTTP_SUCCESS', file=target.relative_to(ROOT).as_posix(),
                       bytes=len(raw), sha256=digest(target))
        except urllib.error.HTTPError as e:
            row.update(http_status=e.code, status='HTTP_ERROR', reason=str(e.reason))
            if e.code == 429:
                denied_hosts.add(host)
        except urllib.error.URLError as e:
            row.update(status='REQUEST_FAILED', reason=type(e.reason).__name__,
                       error_code=getattr(e.reason, 'errno', None))
        except Exception as e:
            # Only exception TYPE, never header/auth/environment content.
            row.update(status='REQUEST_FAILED', reason=type(e).__name__)
        row['elapsed_ms'] = round((time.monotonic() - start) * 1000, 2)
        row['retrieved_at'] = datetime.now(UTC).isoformat()
        log.append(row)
        dump(ROOT / 'market_source_probe.json', log)
        time.sleep(0.6)
    return log


def inspect_samples():
    results = []
    try:
        import pyarrow.parquet as pq
    except ImportError:
        return [{'status': 'PYARROW_NOT_AVAILABLE'}]
    for product in ('m6b', '6b'):
        path = SOURCE_DIR / f'hfd_{product}_free_nov2026.parquet'
        if not path.exists():
            results.append({'product': product.upper(), 'status': 'NO_SAMPLE_DOWNLOADED'})
            continue
        try:
            table = pq.read_table(path, use_threads=False)
            cols = table.column_names
            tscol = 'ts' if 'ts' in cols else 'timestamp' if 'timestamp' in cols else None
            times = table[tscol].to_pylist() if tscol else []
            results.append({'product': product.upper(), 'status': 'PARQUET_READ_SUCCESS',
                            'rows': table.num_rows, 'columns': cols,
                            'first_timestamp': str(min(times)) if times else None,
                            'last_timestamp': str(max(times)) if times else None,
                            'qualifying_target_events': 0,
                            'reason': 'NOVEMBER_2026_SAMPLE_OUTSIDE_FROZEN_48; ADJUSTED_CONTINUOUS_BARS; NO_BID_ASK',
                            'sha256': digest(path)})
        except Exception as e:
            results.append({'product': product.upper(), 'status': 'SAMPLE_PARSE_FAILED', 'reason': type(e).__name__})
    return results


def inspect_firstrate(nh_bars=None):
    path = SOURCE_DIR / 'firstrate_b6_free.zip'
    if not path.exists():
        return {'status': 'NO_SAMPLE_DOWNLOADED', 'eligible_target_events': 0}
    result = {'provider': 'FirstRateData', 'sha256': digest(path), 'files': [],
              'eligible_target_events': 0, 'status': 'ZIP_READ_SUCCESS',
              'limitation': 'Sample contract/adjustment identity and quote availability checked separately; never joined to dated NH bars.'}
    try:
        with zipfile.ZipFile(path) as z:
            readme = z.read('_readme_documentation.txt').decode('utf-8-sig')
            documented_tz = 'Timezone is US Eastern Time' in readme
            result['documentation_sha256'] = hashlib.sha256(readme.encode()).hexdigest()
            result['documentation_timezone'] = 'US Eastern Time' if documented_tz else 'UNVERIFIED'
            result['documentation_bar_label'] = 'START' if 'Timestamps run from the start' in readme else 'UNVERIFIED'
            result['documentation_zero_volume_policy'] = 'OMITTED' if 'Times with zero volume are omitted' in readme else 'UNVERIFIED'
            for info in z.infolist():
                r = {'name': info.filename, 'uncompressed_bytes': info.file_size}
                if '1min' in info.filename.lower() or '1minute' in info.filename.lower():
                    if info.file_size > 10 * 1024 * 1024:
                        r['status'] = 'SAMPLE_SIZE_LIMIT'
                    else:
                        rows = list(csv.reader(z.read(info).decode('utf-8-sig').splitlines()))
                        stamps = [x[0] for x in rows if x and x[0][:4].isdigit()]
                        r.update(rows=len(stamps), first_local_label=min(stamps) if stamps else None,
                                 last_local_label=max(stamps) if stamps else None,
                                 columns=len(rows[0]) if rows else 0,
                                 timestamp_timezone='America/New_York_DOCUMENTED' if documented_tz else 'NOT_ASSUMED_FROM_NAIVE_CSV',
                                 exchange_contract_id='NOT_IN_CSV', quotes=False)
                        if documented_tz:
                            parsed = []
                            for x in rows:
                                if x and x[0][:4].isdigit():
                                    dt = datetime.fromisoformat(x[0]).replace(tzinfo=ZoneInfo('America/New_York')).astimezone(UTC)
                                    vals = [float(v) for v in x[1:]]
                                    parsed.append((dt, vals))
                            times = [dt for dt, _ in parsed]
                            r.update(first_utc=min(times).isoformat(), last_utc=max(times).isoformat(),
                                     duplicate_timestamps=len(times)-len(set(times)),
                                     invalid_ohlc=sum(not (0 < v[2] <= min(v[0], v[3]) <= max(v[0], v[3]) <= v[1]) for _, v in parsed),
                                     zero_volume=sum(v[4] == 0 for _, v in parsed))
                            common = [(v, nh_bars[dt]) for dt, v in parsed if nh_bars and dt in nh_bars]
                            r['cross_provider_diagnostic'] = dict(
                                status='DIAGNOSTIC_ONLY_SAMPLE_CONTRACT_ID_NOT_VERIFIED',
                                common_minutes=len(common),
                                exact_ohlc_matches=sum(all(abs(v[i]-b[k]) < 1e-9 for i, k in enumerate(('open','high','low','close'))) for v,b in common),
                                median_signed_close_difference_ticks=statistics.median((v[3]-b['close'])/.0001 for v,b in common) if common else None,
                                interpretation='No identity, adjustment or fill verification is inferred from equality/difference.')
                result['files'].append(r)
    except (zipfile.BadZipFile, UnicodeError) as e:
        result.update(status='SAMPLE_PARSE_FAILED', reason=type(e).__name__)
    return result


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--offline', action='store_true')
    p.add_argument('--source', type=Path, default=SOURCE)
    args = p.parse_args(argv)
    PRIVATE.mkdir(parents=True, exist_ok=True)
    # Snapshot the already collected dataset; touching no running process or live file.
    target = PRIVATE / 'market_dataset.json'
    before = digest(args.source)
    shutil.copyfile(args.source, target)
    after = digest(args.source)
    copied = digest(target)
    if before != after or copied != before:
        raise RuntimeError('SOURCE_CHANGED_DURING_COPY; snapshot not used')
    with target.open(encoding='utf-8') as f:
        data = json.load(f)
    if data.get('synthetic') is not False:
        raise ValueError('NON_REAL_DATASET')
    with (ROOT / 'events_48.csv').open(encoding='utf-8-sig', newline='') as f:
        events = list(csv.DictReader(f))
    assert len(events) == len({e['event_id'] for e in events}) == 48
    groups = defaultdict(dict)
    duplicate = Counter()
    conflicts = Counter()
    invalid = Counter()
    for b in data['bars']:
        if b['symbol'] not in ('6BZ26', 'M6BZ26'):
            continue
        sym = b['symbol']; start = stamp(b['start'])
        if not all(isinstance(b[k], (int, float)) and math.isfinite(b[k]) for k in ('open', 'high', 'low', 'close')) or not (0 < b['low'] <= min(b['open'], b['close']) <= max(b['open'], b['close']) <= b['high']):
            invalid[sym] += 1
            continue
        if start in groups[sym]:
            duplicate[sym] += 1
            if any(groups[sym][start][k] != b[k] for k in ('open', 'high', 'low', 'close', 'volume')):
                conflicts[sym] += 1
            continue
        groups[sym][start] = b
    mapping = []
    coverage = []
    extract = []
    gap_rows = []
    for e in events:
        t = stamp(e['release_time_utc'])
        for product in ('M6B', '6B'):
            cand, expiry = candidate(product, t.date())
            observed = product + 'Z26'
            idx = groups[observed]
            expected = [t + timedelta(minutes=i) for i in range(-30, 60)]
            expected95 = [t + timedelta(minutes=i) for i in range(-30, 65)]
            bars = [idx[s] for s in expected if s in idx]
            bars95 = [idx[s] for s in expected95 if s in idx]
            missing = [s.isoformat() for s in expected if s not in idx]
            matching = cand == observed
            timestamp = bool(bars) and all(b.get('label_verified') for b in bars)
            row = dict(event_id=e['event_id'], event_type=e['event_type'], product=product,
                       release_time_utc=e['release_time_utc'], candidate_contract=cand,
                       candidate_expiry_weekend_rule=expiry, candidate_contract_verified=False,
                       observed_contract=observed, observed_contract_traded_in_window=bool(bars),
                       candidate_matches_observed=matching, contract_verified=False,
                       active_contract_verified=False, nh_demo_historical_orderability_verified=False,
                       tick_size=0.0001, tick_value_usd=0.625 if product == 'M6B' else 6.25,
                       multiplier_gbp=6250 if product == 'M6B' else 62500,
                       mapping_status='RULE_CANDIDATE_WITH_OBSERVED_TRADES' if matching and bars else 'RULE_CANDIDATE_ONLY',
                       mapping_rule='nearest unexpired quarterly; no volume or price selection; holiday exceptions unverified',
                       source_url=RULES[product], raw_file='_private/market_dataset.json',
                       reason='No historical exchange/NH instrument definition or pre-event active-contract selection evidence; observed far-month data kept separate')
            mapping.append(row)
            reasons = []
            if not bars:
                reasons.append('NO_LOCAL_EVENT_BARS')
            elif len(bars) != 90:
                reasons.append('MISSING_MINUTES_UNKNOWN_NO_TRADE_VS_DATA_LOSS')
            if not matching:
                reasons.append('OBSERVED_Z26_IS_NOT_RULE_CANDIDATE')
            if not timestamp:
                reasons.append('BAR_START_LABEL_UNVERIFIED')
            reasons += ['HISTORICAL_CONTRACT_SELECTION_UNVERIFIED', 'HISTORICAL_BID_ASK_UNAVAILABLE', 'HISTORICAL_RECEIPT_LATENCY_UNVERIFIED']
            c = dict(event_id=e['event_id'], event_type=e['event_type'], product=product,
                     candidate_contract=cand, candidate_contract_verified=False, observed_contract=observed,
                     observed_contract_traded_in_window=bool(bars), candidate_matches_observed=matching,
                     contract_verified=False, bars_expected=90, bars_available=len(bars),
                     coverage_pct=round(len(bars) / 90 * 100, 6), full_90min=len(bars) == 90,
                     bars_expected_95=95, bars_available_95=len(bars95), full_95min=len(bars95) == 95,
                     first_bar_utc=bars[0]['start'] if bars else None, last_bar_utc=bars[-1]['start'] if bars else None,
                     timestamp_verified=timestamp, exchange_timestamp_verified=False,
                     quotes_verified=False, quote_rows=0, depth_verified=False,
                     receipt_latency_verified=False, zero_volume_bars=sum(b['volume'] == 0 for b in bars),
                     unknown_volume_bars=sum(b['volume'] is None for b in bars),
                     invalid_ohlc=invalid[observed], duplicate_bars=duplicate[observed], conflicting_bars=conflicts[observed],
                     candidate_contract_bars=len(bars) if matching else 0,
                     missing_reason=';'.join(reasons), private_raw_file='_private/event_bars.json',
                     provider='NH_DEMO_PREEXISTING_READONLY_CAPTURE', source_dataset_sha256=copied)
            coverage.append(c)
            extract.extend(bars95)
            gap_rows.append({'event_id': e['event_id'], 'product': product,
                             'missing_minutes_utc': missing,
                             'classification': 'UNKNOWN_NO_TRADE_VS_FEED_LOSS; never filled forward'})
    csv_write(ROOT / 'futures_contract_map.csv', mapping)
    csv_write(ROOT / 'market_data_coverage.csv', coverage)
    extract.sort(key=lambda b: (b['start'], b['symbol']))
    dump(PRIVATE / 'event_bars.json', {'schema_version': 1, 'synthetic': False,
         'source_sha256': copied, 'bars': extract, 'note': 'Original download received_at/available_at preserved; no historical receipt claims.'})
    dump(ROOT / 'market_gap_audit.json', gap_rows)
    probe = []
    if not args.offline:
        probe = fetch_public()
    elif (ROOT / 'market_source_probe.json').exists():
        probe = json.loads((ROOT / 'market_source_probe.json').read_text(encoding='utf-8'))
    discovery = SOURCE_DIR / 'firstrate_b6_discovery.html'
    if discovery.exists() and not any(r.get('phase') == 'PUBLIC_SAMPLE_LINK_DISCOVERY' for r in probe):
        probe.append({'phase': 'PUBLIC_SAMPLE_LINK_DISCOVERY',
                      'url': 'https://firstratedata.com/i/futures/B6',
                      'requested_at': None,
                      'retrieved_at': datetime.fromtimestamp(discovery.stat().st_mtime, UTC).isoformat(),
                      'http_status': 200, 'status': 'HTTP_SUCCESS',
                      'file': discovery.relative_to(ROOT).as_posix(), 'sha256': digest(discovery),
                      'bytes': discovery.stat().st_size,
                      'timestamp_basis': 'file write time; request start not logged; HTTP200 observed during link discovery'})
        dump(ROOT / 'market_source_probe.json', probe)
    reader_file = SOURCE_DIR / 'provider_reader_evidence.txt'
    if reader_file.exists():
        dump(ROOT / 'market_additional_evidence.json', {
            'captured_at': datetime.now(UTC).isoformat(),
            'file': reader_file.relative_to(ROOT).as_posix(), 'sha256': digest(reader_file),
            'reader_kind': 'Exa extraction, not direct raw HTTP. Cannot prove data access or current price quote.',
            'hfd_dns_check': {'host': 'historicalfuturesdata.com', 'resolved': False, 'errno': 11001,
                              'status': 'DNS_NAME_RESOLUTION_FAILED'},
            'source_urls': ['https://historicalfuturesdata.com/docs', 'https://firstratedata.com/i/futures/B6',
                            'https://firstratedata.com/free-intraday-data', 'https://www.tickdata.com/product/historical-futures-data/'],
            'license_review': {'url': 'https://firstratedata.com/about/license',
                               'research_outputs': 'Permitted with attribution; raw data held private',
                               'source_access': 'web reader official license page; not legal opinion'},
            'no_purchase': True, 'no_signup': True})
    samples = inspect_samples()
    samples.append(inspect_firstrate(groups.get('6BZ26')))
    access = [
        dict(provider='Preexisting NH DEMO captures', status='READONLY_LOCAL_REUSE', api_authenticated=False,
             target_event_windows_with_any_bars=len({r['event_id'] for r in coverage if r['bars_available']}),
             price_or_access='No new API requests; dataset copied with stable SHA256',
             bid_ask='No historical event-time quotes', repeatable='Existing private files required',
             source_url='local:week05/runtime/dataset.json', limitation='Only Z26; sparse old far-month trading; historical active contract unverified'),
        dict(provider='Databento GLBX.MDP3', status='BLOCKED_CREDENTIALS_NO_PAID_REQUEST', api_authenticated=False,
             target_event_windows_with_any_bars=0, price_or_access='Exact cost NOT_VERIFIED; get_cost and license check required with existing authorized key',
             bid_ask='Documented MBP-1/BBO and definitions; not actually retrieved', repeatable='Existing licensed API key and approved budget needed',
             source_url='https://databento.com/datasets/GLBX.MDP3', limitation='Documentation access is not market-data access; signup credit not used'),
        dict(provider='Historical Futures Data', status='DIRECT_ACCESS_DNS_FAILED_INDEXED_DOCUMENTATION_ONLY', api_authenticated=False,
             target_event_windows_with_any_bars=0, price_or_access='Reader/indexed docs advertise Standard USD59; price NOT_VERIFIED by direct request/quote; no account created/payment made',
             bid_ask='Trade-only schema; bid_sz/ask_sz are executed volumes, not resting book or bid/ask prices',
             repeatable='No-account latest-month sample only; all 48 target events older',
             source_url='https://historicalfuturesdata.com/docs', limitation='Bars adjusted continuous; use dated-contract ticks for execution. Provider timestamp is feed-receive, not verified matching-engine time'),
        dict(provider='FirstRate Data B6', status='PUBLIC_SAMPLE_PROBED_FULL_HISTORY_NOT_LICENSED', api_authenticated=False,
             target_event_windows_with_any_bars=0, price_or_access='Initial purchase price NOT_VERIFIED; advertised annual update fee USD99.95 is not initial data cost',
             bid_ask='OHLCV sample only, no historical bid/ask',
             repeatable='Public no-signup sample URL; full target history requires purchase/rights',
             source_url='https://firstratedata.com/i/futures/B6',
             limitation='Store raw privately under provider license; dated contract identity and timezone must be established; sample period assessed in summary'),
        dict(provider='CME DataMine', status='DOCUMENTATION_ONLY_NO_LICENSE_OR_API_ACCESS', api_authenticated=False,
             target_event_windows_with_any_bars=0, price_or_access='Exact historical selection quote NOT_VERIFIED; purchase/license required',
             bid_ask='Official MBO/PCAP documentation, no payload retrieved', repeatable='Existing license and approved data purchase required',
             source_url='https://www.cmegroup.com/datamine.html', limitation='No account created and no data order submitted'),
    ]
    csv_write(ROOT / 'provider_access.csv', access)
    procurement = {
        'status': 'PLANNED_NOT_REQUESTED_NO_PURCHASE',
        'provider': 'Databento', 'dataset': 'GLBX.MDP3',
        'exact_price_usd': None, 'price_status': 'BLOCKED_CREDENTIALS_METADATA_GET_COST_NOT_CALLED',
        'minimum_schemas': ['definition', 'ohlcv-1m', 'trades', 'mbp-1'],
        'optional_schema': 'mbo only if queue/depth reconstruction is needed',
        'licensing': 'Existing account entitlement and research/redistribution license must be confirmed; no signup or billing performed.',
        'steps': ['Resolve historical definitions for both products and compare expiring/next quarterly instruments.',
                  'Fix a selection rule using only pre-release information, then request a metadata cost quote for those symbols and exact windows.',
                  'Present actual quote and license scope before any billable download.',
                  'Store raw data privately; validate ts_event/ts_recv, sequence gaps, snapshot consistency and contract identity before joining.'],
        'windows': [dict(event_id=e['event_id'], product=product,
                         nh_style_rule_candidate=candidate(product, stamp(e['release_time_utc']).date())[0],
                         provider_raw_symbol=None, provider_instrument_id=None,
                         start_utc=(stamp(e['release_time_utc'])-timedelta(minutes=30)).isoformat(),
                         end_utc_exclusive=(stamp(e['release_time_utc'])+timedelta(minutes=65)).isoformat())
                    for e in events for product in ('M6B', '6B')],
        'planned_95min_buckets': 48 * 2 * 95,
        'requested_90min_buckets': 48 * 2 * 90,
        'actual_trade_quote_count_and_billable_bytes': None,
    }
    dump(ROOT / 'market_procurement_plan.json', procurement)
    summary = dict(captured_at=datetime.now(UTC).isoformat(), nh_requests=0, orders=0, paid_requests=0,
                   snapshot=dict(source=str(args.source), bytes=target.stat().st_size,
                                 source_sha256_before=before, source_sha256_after=after, snapshot_sha256=copied,
                                 source_unchanged=before == after == copied),
                   investigated_events=len(events), product_event_pairs=len(coverage),
                   local_bars_by_symbol={s:len(v) for s,v in groups.items()},
                   any_bars_by_product={s:sum(r['product']==s and r['bars_available']>0 for r in coverage) for s in ('M6B','6B')},
                   full_90min_by_product={s:sum(r['product']==s and r['full_90min'] for r in coverage) for s in ('M6B','6B')},
                   full_95min_by_product={s:sum(r['product']==s and r['full_95min'] for r in coverage) for s in ('M6B','6B')},
                   matching_candidate_full90_by_product={s:sum(r['product']==s and r['full_90min'] and r['candidate_matches_observed'] for r in coverage) for s in ('M6B','6B')},
                   historical_quote_windows=0, fully_verified_contract_mappings=0,
                   extracted_bars_95=len(extract), public_requests=len(probe),
                   public_successes=sum(r.get('status')=='HTTP_SUCCESS' for r in probe), samples=samples,
                   needed_minute_records=48*2*90, needed_bbo_1second_records_upper_grid=48*2*90*60,
                   volume_estimate_note='8640 OHLCV minute buckets for 2 products; 518400 one-second quote snapshots. Actual ticks/MBP count and priced bytes unknown until provider metadata query.',
                   blockers=['No API credentials or paid entitlements for external history',
                             'Only observed Z26 contract is available locally',
                             'Historical bid/ask and local receipt latency absent',
                             'Missing bars cannot be classified as genuine no-trade without tick/sequence evidence'])
    dump(ROOT / 'market_recovery_summary.json', summary)
    print(json.dumps({k:v for k,v in summary.items() if k not in ('snapshot','samples')}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
