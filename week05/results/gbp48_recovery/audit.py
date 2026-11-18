"""Offline audit of frozen local evidence; writes exclusively beside this file.

Run from repository root: python -B -m week05.results.gbp48_recovery.audit
No broker/authentication/order/model module is imported or called.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime, timedelta
import hashlib
import html
import json
import math
from pathlib import Path
import posixpath
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
import zipfile

from .contracts import (CANONICAL, WINDOWS, KST, LONDON, UTC, chronological_split,
                        cohort_blockers, deduplicate, instant, missing_runs, quarterly_candidate)

OUT = Path(__file__).resolve().parent
PRIVATE = OUT / '_private'
PRIOR = Path('D:/PycharmProjects/nh-week05-historical-recovery/week05/historical_recovery')
SHARED = Path('D:/PycharmProjects/nh-week05-macro-event')
ORIGINAL = Path('D:/PycharmProjects/nhrestapipionner')
PRIMARY_METRICS = {'CPI': 'CPI_HEADLINE_YOY', 'RETAIL_SALES': 'RETAIL_VOLUME_MOM'}
INPUT_CODE = ['data/feasibility/validate_event_windows.py', 'data/quality.py', 'data/dataset.py',
              'backtest/engine.py', 'backtest/costs.py', 'backtest/study.py',
              'run_event_study.py', 'run_backtest.py', 'features/__init__.py', 'strategies/__init__.py']


def sha(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for part in iter(lambda: f.read(1024*1024), b''):
            h.update(part)
    return h.hexdigest()


def write_json(name, value):
    path = OUT / name
    if not path.resolve().is_relative_to(OUT):
        raise ValueError('OUTPUT_OUTSIDE_RECOVERY_DIRECTORY')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False, default=str)+'\n', encoding='utf-8')


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def read_csv(path):
    with Path(path).open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def write_csv(name, rows):
    if not rows:
        raise ValueError('CSV_REQUIRES_EXPLICIT_COLUMNS')
    fields = list(dict.fromkeys(k for row in rows for k in row))
    with (OUT/name).open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v for k, v in row.items()})


class Evidence:
    def __init__(self):
        self.files = []
        self.cache = {}

    def snapshot(self, source, label, *, owner='PRE_EXISTING_LOCAL_ARCHIVE', rights='RESEARCH_STORAGE_RIGHTS_NOT_VERIFIED; NO_REDISTRIBUTION'):
        source = Path(source)
        if 'live_cpi' in source.parts:
            raise ValueError('PROTECTED_LIVE_PATH')
        if source in self.cache:
            return self.cache[source]
        digest_before = sha(source)
        target = PRIVATE / label
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists() or sha(target) != digest_before:
            shutil.copyfile(source, target)
        digest_after, copied = sha(source), sha(target)
        if len({digest_before, digest_after, copied}) != 1:
            raise ValueError('SOURCE_CHANGED_DURING_SNAPSHOT')
        self.files.append({'source_path': str(source), 'snapshot_path': str(target.relative_to(OUT)),
                           'bytes': source.stat().st_size, 'sha256': copied, 'source_unchanged': True,
                           'provenance_owner': owner, 'rights': rights, 'raw_pushed': False})
        self.cache[source] = target
        return target


def parse_nh(calls, source_id):
    observations, audits = [], []
    for call in calls:
        if call.get('path') != '/trade/v1/overseas/chart-minute':
            continue
        request = call.get('request', {})
        symbol = request.get('sym', '')
        if not re.fullmatch(r'(?:6B|M6B)[FGHJKMNQUVXZ]\d{2}', symbol) or str(request.get('dcnt')) != '1':
            continue
        response = call.get('response', {})
        rows = response.get('Occurs1') or []
        parsed, bad_times, bad_numbers = [], 0, 0
        for row in rows:
            try:
                start = datetime.strptime(str(row['occurs1_ref_dt'])+str(row['occurs1_exch_tm']).zfill(6), '%Y%m%d%H%M%S').replace(tzinfo=KST).astimezone(UTC)
            except (ValueError, KeyError):
                bad_times += 1
                continue
            try:
                item = {k: float(row[f'occurs1_{k}_pric']) for k in ('open', 'high', 'low', 'close')}
                item['volume'] = float(row['occurs1_cum_trd_qty'])
            except (ValueError, TypeError, KeyError):
                bad_numbers += 1
                continue
            item.update(symbol=symbol, start=start.isoformat(), downloaded_at=call['received_at'],
                        source_id=source_id, call_id=call['id'],
                        bar_label_verified=False, timestamp_basis='KST_EMPIRICAL_CHECK_REQUIRED')
            parsed.append(item)
        times = sorted(instant(r['start']) for r in parsed)
        try:
            request_start = datetime.strptime(request['inq_strt_dt']+request.get('strt_tm', '000000'), '%Y%m%d%H%M%S').replace(tzinfo=KST).astimezone(UTC)
            request_end = datetime.strptime(request['inq_ed_dt']+request.get('ed_tm', '235959'), '%Y%m%d%H%M%S').replace(tzinfo=KST).astimezone(UTC)
            inside = sum(request_start <= t <= request_end for t in times)
        except (KeyError, ValueError):
            request_start = request_end = None
            inside = 0
        is_contract = str(request.get('cidx_yn')) == '0'
        response_symbol_ok = not response.get('sym') or response['sym'] == symbol
        audits.append({'source_id': source_id, 'call_id': call['id'], 'symbol': symbol,
                       'response_symbol': response.get('sym'), 'response_symbol_matches': response_symbol_ok,
                       'series_type': 'dated_contract' if is_contract else 'CONTINUOUS_UNVERIFIED_EXCLUDED',
                       'requested_start_utc': request_start, 'requested_end_utc': request_end,
                       'response_start_utc': times[0] if times else None, 'response_end_utc': times[-1] if times else None,
                       'response_rows': len(rows), 'parsed_rows': len(parsed), 'rows_inside_requested_interval': inside,
                       'response_outside_requested_interval': len(parsed)-inside,
                       'invalid_time_rows': bad_times, 'invalid_number_rows': bad_numbers,
                       'http_status': call.get('http_status'), 'provider_error_code': response.get('errorCode'),
                       'downloaded_at': call['received_at'], 'new_query': False})
        if is_contract and response_symbol_ok:
            observations.extend(parsed)
    return observations, audits


def xlsx_cells(path, cells):
    """Read exact cached ONS values from OOXML, without opening or modifying Excel."""
    main = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
    rel = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'
    result = {}
    with zipfile.ZipFile(path) as z:
        strings = []
        if 'xl/sharedStrings.xml' in z.namelist():
            strings = [''.join(x.itertext()) for x in ET.fromstring(z.read('xl/sharedStrings.xml'))]
        links = {x.attrib['Id']: x.attrib['Target'] for x in ET.fromstring(z.read('xl/_rels/workbook.xml.rels'))}
        sheets = {x.attrib['name']: links[x.attrib[rel+'id']] for x in ET.fromstring(z.read('xl/workbook.xml')).iter(main+'sheet')}
        requested = defaultdict(set)
        for cell in cells:
            name, addr = cell.rsplit('!', 1)
            requested[name].add(addr)
        for name, addresses in requested.items():
            target = sheets[name]
            member = target.lstrip('/') if target.startswith('/') else posixpath.normpath('xl/'+target)
            for x in ET.fromstring(z.read(member)).iter(main+'c'):
                if x.attrib['r'] not in addresses:
                    continue
                v = x.find(main+'v')
                value = v.text if v is not None else None
                if x.attrib.get('t') == 's' and value is not None:
                    value = strings[int(value)]
                elif x.attrib.get('t') == 'inlineStr':
                    value = ''.join(x.find(main+'is').itertext())
                result[name+'!'+x.attrib['r']] = value
        core = ET.fromstring(z.read('docProps/core.xml'))
        modified = core.find('{http://purl.org/dc/terms/}modified')
        result['_modified_at'] = modified.text if modified is not None else None
    return result


def index_intervals(text):
    """ONS archive tables label date superseded; preceding older row establishes valid-from."""
    records = []
    for row in re.findall(r'<tr\b[^>]*>(.*?)</tr>', text, re.S):
        href = re.search(r'href="([^\"]*/previous/v\d+/[^\"]*)"', row)
        if not href:
            continue
        dates = re.findall(r'<td[^>]*>\s*(\d{1,2} [A-Za-z]+ \d{4} \d{2}:\d{2})\s*</td>', row)
        if dates:
            end = datetime.strptime(dates[-1], '%d %B %Y %H:%M').replace(tzinfo=LONDON).astimezone(UTC)
            records.append((html.unescape(href.group(1)), end))
    # More recent versions appear first. Multiple corrective versions remain distinct.
    return {url: (records[i+1][1] if i+1 < len(records) else None, end)
            for i, (url, end) in enumerate(records)}


def primary_identity(values, sheet, column, row_number, kind, reference_period):
    reference = datetime.strptime(reference_period, '%Y-%m')
    if kind == 'CPI':
        identity = values.get(f'{sheet}!B{row_number}') == 'D7G7' and '12 months' in values.get(f'{sheet}!B4', '')
        month_label = str(values.get(f'{sheet}!{column}7', '')).strip().casefold()
        period = values.get(f'{sheet}!{column}6') == str(reference.year) and month_label in {reference.strftime('%b').casefold(), reference.strftime('%B').casefold()}
    else:
        identity = values.get(f'{sheet}!B8') == 'J5EC' and 'including automotive fuel' in values.get(f'{sheet}!B6', '') and 'VOLUME SEASONALLY ADJUSTED' in values.get(f'{sheet}!A1', '')
        period = values.get(f'{sheet}!A{row_number}') == reference.strftime('%Y %b')
    return identity, period


def audit_actuals(events, prior, evidence):
    source_rows = read_csv(evidence.snapshot(prior/'ons_first_release.csv', 'prior/ons_first_release.csv', owner='INHERITED_RECOVERY_A37AA99'))
    cells = []
    for file in ('ons_cpi_vintage_cells.json', 'ons_dataset_cells.json'):
        cells += read_json(evidence.snapshot(prior/file, 'prior/'+file, owner='INHERITED_RECOVERY_A37AA99'))
    originals = {(r['event_id'], r['metric']): r for r in source_rows}
    cells = {(r['event_id'], r['metric']): r for r in cells}
    indexes = {}
    for kind, name in [('CPI', 'cpi_version_index.html'), ('RETAIL_SALES', 'retail_version_index.html')]:
        p = evidence.snapshot(prior/'raw/ons'/name, 'ons/'+name, owner='INHERITED_RECOVERY_A37AA99', rights='ONS Open Government Licence; attribution required')
        indexes[kind] = index_intervals(p.read_text(encoding='utf-8'))
    result = {}
    for event in events:
        key = event['event_id'], PRIMARY_METRICS[event['event_type']]
        inherited, meta = originals[key], cells[key]
        path = evidence.snapshot(prior/meta['source_file'], 'ons/'+event['event_type']+'_'+event['reference_period']+'.xlsx', owner='INHERITED_RECOVERY_A37AA99', rights='ONS Open Government Licence; attribution required')
        cell = meta['sheet']+'!'+meta['actual_cell']
        prior_cell = meta['sheet']+'!'+meta['previous_cell']
        column = re.match(r'[A-Z]+', meta['actual_cell']).group()
        row_number = re.search(r'\d+', meta['actual_cell']).group()
        sheet = meta['sheet']
        identity_cells = ([f'{sheet}!B{row_number}',f'{sheet}!B4',f'{sheet}!{column}6',f'{sheet}!{column}7']
                          if event['event_type'] == 'CPI' else [f'{sheet}!B8',f'{sheet}!B6',f'{sheet}!A1',f'{sheet}!A{row_number}'])
        values = xlsx_cells(path, [cell, prior_cell, meta['cover_period_cell'], meta['cover_publication_cell'], *identity_cells])
        url_path = meta['source_url'].replace('https://www.ons.gov.uk', '')
        start, end = indexes[event['event_type']].get(url_path, (None, None))
        release = instant(event['release_datetime_utc'])
        value = round(float(values[cell]), 1)  # ONS primary metrics are reported in percentage points to one decimal.
        identity_ok, period_ok = primary_identity(values, sheet, column, row_number, event['event_type'], event['reference_period'])
        header_date = re.search(r'\b(\d{1,2} [A-Za-z]+ \d{4})\b', str(values[meta['cover_publication_cell']]))
        checks = {'original_hash_matches': sha(path) == meta['source_sha256'],
                  'actual_cell_matches': math.isclose(value, float(meta['actual_value']), abs_tol=1e-8),
                  'metric_identity_and_unit_verified': identity_ok, 'reference_period_verified': period_ok,
                  'header_publication_date_equals_release': bool(header_date and datetime.strptime(header_date.group(1), '%d %B %Y').date() == release.astimezone(LONDON).date()),
                  'header_period_matches': values[meta['cover_period_cell']] == meta['cover_period_text'],
                  'header_publication_matches': values[meta['cover_publication_cell']] == meta['cover_publication_text'],
                  'archive_interval_starts_at_release': start == release,
                  'archive_interval_spans_decision': end is not None and end > release+timedelta(minutes=3),
                  'workbook_modified_before_release': bool(values['_modified_at'] and instant(values['_modified_at']) < release)}
        verified = all(checks.values())
        downloaded = meta['retrieved_at']
        result[event['event_id']] = {'metric': key[1], 'actual_dated_bulletin_value': inherited['actual_value'],
            'snapshot_later_bulletin_copy_value': event['actual_value'],
            'snapshot_later_bulletin_downloaded_at': event['captured_at'],
            'current_revised_timeseries_value': None, 'current_revised_timeseries_status': 'NOT_USED_AS_FIRST_RELEASE',
            'actual_workbook_value': value, 'actual_first_release_value': value if verified else None,
            'actual_first_release_verified': verified, 'actual_first_release_checks': checks,
            'actual_revision_status': 'ARCHIVED_RELEASE_WORKBOOK' if verified else 'CURRENT_EDITION_FIRST_VERSION_UNPROVEN',
            'previous_value_at_release': round(float(values[prior_cell]), 1),
            'actual_source_url': meta['source_url'], 'actual_source_sha256': sha(path), 'actual_source_cell': cell,
            'actual_published_at': release.isoformat() if verified else None,
            'actual_source_metadata_published_at': inherited['source_published_at'],
            'actual_downloaded_at': downloaded, 'actual_received_at': downloaded, 'actual_available_at': downloaded,
            'actual_market_available_at': None, 'actual_historical_receipt_verified': False,
            'actual_valid_from': start, 'actual_valid_until': end,
            'actual_provenance': 'Prior agent acquisition; B independently rehashed workbook, cell, headers and original archive index'}
    return result


def audit_consensus(events, prior, evidence):
    rows = read_csv(evidence.snapshot(prior/'consensus_pit.csv', 'prior/consensus_pit.csv', owner='INHERITED_RECOVERY_A37AA99'))
    result = {}
    for event in events:
        candidates = [r for r in rows if r['event_id'] == event['event_id'] and r['metric'] == PRIMARY_METRICS[event['event_type']]]
        preliminary = [r for r in candidates if r['pre_release_verified'] == 'True' and r['consensus_definition_verified'] == 'True']
        # Revalidate original source hashes. Publication before event alone does not certify final snapshot.
        summaries = []
        for r in candidates:
            p = prior/r['evidence_file'] if r.get('evidence_file') else None
            source_copy = evidence.snapshot(p, 'prior/'+r['evidence_file'], owner='INHERITED_RECOVERY_A37AA99') if p and p.is_file() else None
            hash_match = bool(source_copy and sha(source_copy) == r['source_hash'])
            summaries.append({'provider': r['source'], 'value_status': 'UNVERIFIED_PRELIMINARY_VALUE_RETAINED_PRIVATELY', 'source_url': r['source_url'],
                'published_at': r['published_at'], 'modified_at': r['modified_at'], 'downloaded_at': r['retrieved_at'],
                'source_sha256': r['source_hash'], 'source_hash_rechecked': hash_match,
                'local_evidence_copy': str(source_copy.relative_to(OUT)) if source_copy else None,
                'pre_release_claim': r['pre_release_verified'], 'poll_definition_claim': r['consensus_definition_verified'],
                'final_snapshot_claim': r['final_snapshot_verified'],
                'provenance': 'INHERITED_RECOVERY_A37AA99; preliminary claims not independently promoted to PIT'})
        result[event['event_id']] = {'consensus_status': 'CONSENSUS_UNAVAILABLE', 'consensus_pit_verified': False,
            'consensus_value': None, 'consensus_published_at': None, 'consensus_received_at': None,
            'consensus_available_at': None, 'consensus_version': None,
            'inherited_pre_release_poll_candidate_count': len(preliminary), 'consensus_candidates': summaries,
            'consensus_blocker': 'No independently proven final pre-release provider/version/availability sequence'}
    return result


def master_rows(events, calendar=()):
    split = chronological_split(events)
    rows = []
    for e in events:
        t = instant(e['release_datetime_utc'])
        london = t.astimezone(LONDON)
        if london.hour != 7 or london.minute or t.astimezone(KST).isoformat() != e['release_datetime_kst']:
            raise ValueError('RELEASE_TIME_CONVERSION_MISMATCH')
        simultaneous = {x['url']: x for x in calendar if instant(x['utc']) == t and not x['url'].endswith('/'+e['event_id'])}
        names = [x['title'] for x in simultaneous.values()]
        schedule_matches = [x for x in calendar if x['url'].endswith('/'+e['event_id']) and instant(x['utc']) == t]
        rows.append({'event_id': e['event_id'], 'event_type': e['event_type'], 'reference_period': e['reference_period'],
            'event_time': t.isoformat(), 'release_datetime_utc': t.isoformat(),
            'release_datetime_london': london.isoformat(), 'london_zone': london.tzname(),
            'release_datetime_kst': t.astimezone(KST).isoformat(), 'source_url': e['source_url'],
            'calendar_url': e['calendar_url'], 'source_metadata_published_at': e['source_published_at'],
            'calendar_received_at': e['captured_at'], 'calendar_historical_available_at': None,
            'schedule_pit_status': 'HISTORICAL_SCHEDULE_RECEIPT_UNAVAILABLE',
            'decision_time': (t+timedelta(minutes=3, milliseconds=1)).isoformat(),
            '6B_candidate': quarterly_candidate('6B', t)['symbol'],
            'M6B_candidate': quarterly_candidate('M6B', t)['symbol'],
            'canonical_window_contract': CANONICAL, 'canonical_required_bars': 95,
            'description_required_bars': 64, 'legacy_feasibility_required_bars': 90,
            'partition': split[e['event_id']], 'simultaneous_release': e['simultaneous_release'],
            'simultaneous_names': names, 'simultaneous_source_urls': list(simultaneous),
            'ppi_overlap': 'CONFIRMED' if any('Producer price' in x or 'Producer Price' in x for x in names) else 'NOT_CONFIRMED_CACHE_NOT_EXHAUSTIVE',
            'public_finances_overlap': 'CONFIRMED' if any('Public' in x and ('finances' in x.lower()) for x in names) else 'NOT_CONFIRMED_CACHE_NOT_EXHAUSTIVE',
            'same_release_metric_bundle': 'CPI headline/core/CPIH and detailed tables' if e['event_type'] == 'CPI' else 'Retail total/ex-fuel, MoM/YoY, revisions',
            'calendar_timestamp_rechecked': bool(schedule_matches),
            'overlap_audit_status': 'RECHECKED_ORIGINAL_CACHED_CALENDAR; NOT_EXHAUSTIVE_OTHER_AGENCIES'})
    return rows


def build_coverage(events, master, bars, actuals, consensus, label_verified):
    coverage, mappings = [], []
    for event, main in zip(events, master):
        t = instant(event['release_datetime_utc'])
        for product in ('6B', 'M6B'):
            candidate = quarterly_candidate(product, t)
            observed = product+'Z26'
            mappings.append({'event_id': event['event_id'], 'product': product, 'event_time': t,
                'active_contract': None, 'candidate_contract': candidate['symbol'],
                'observed_local_contract': observed, **{k:v for k,v in candidate.items() if k != 'symbol'},
                'contract_verified': False, 'volume_liquidity_verified': False, 'bbo_liquidity_verified': False,
                'nh_historical_orderability_verified': False, 'price_adjustment': 'NONE_DATED_CONTRACT',
                'mapping_status': 'BLOCKED_CONTRACT', 'historical_listing_verified': False,
                'evidence_url': 'https://www.cmegroup.com/rulebook/CME/III/250/290/290.pdf' if product == 'M6B' else 'https://www.cmegroup.com/rulebook/CME/III/250/251/251.pdf',
                'required_evidence': 'Historical definitions, exchange holiday expiry, pre-event volume/OI and BBO selection; no post-event roll selection'})
            for symbol in sorted({candidate['symbol'], observed}):
                for contract in WINDOWS:
                    expected = contract.starts(t)
                    present = [bars[(symbol, x.isoformat())] for x in expected if (symbol, x.isoformat()) in bars]
                    missing = [x for x in expected if (symbol, x.isoformat()) not in bars]
                    features = [r for r in present if instant(r['start']) < t+timedelta(minutes=3)]
                    available = max((r['available_at'] for r in features), default=None)
                    a, c = actuals[event['event_id']], consensus[event['event_id']]
                    price, surprise, reasons, all_reasons = cohort_blockers(present=len(present), expected=len(expected),
                        contract_verified=False, label_verified=label_verified.get(symbol, False),
                        schedule_available_at=event['captured_at'], decision_time=main['decision_time'], feature_available_at=available,
                        first_actual_verified=a['actual_first_release_verified'], actual_available_at=a['actual_available_at'],
                        consensus_verified=c['consensus_pit_verified'], consensus_available_at=c['consensus_available_at'], event_time=t)
                    coverage.append({'event_id': event['event_id'], 'event_type': event['event_type'], 'product': product,
                        'symbol': symbol, 'symbol_role': 'CANDIDATE_AND_OBSERVED' if symbol == candidate['symbol'] == observed else 'CALENDAR_CANDIDATE' if symbol == candidate['symbol'] else 'OBSERVED_FAR_MONTH_DIAGNOSTIC',
                        'window_contract_id': contract.contract_id, 'window_start_utc': expected[0],
                        'window_end_exclusive_utc': expected[-1]+timedelta(minutes=1), 'required_bars': len(expected),
                        'actual_valid_complete_bars': len(present), 'missing_bars': len(missing), 'missing_intervals': missing_runs(missing),
                        'gap_classification': 'UNKNOWN_NO_TRADE_VS_FEED_LOSS' if missing else 'NO_GAPS',
                        'bar_label_verified': label_verified.get(symbol, False), 'contract_verified': False,
                        'historical_quote_count': 0, 'historical_quote_status': 'UNAVAILABLE_NO_SPREAD_OR_BOUNCE_MEASUREMENT',
                        'feature_available_at': available, 'decision_time': main['decision_time'],
                        'eligible_price': price, 'eligible_surprise': surprise,
                        'status': 'QUALITY_PASS' if price else reasons[0], 'price_blockers': reasons,
                        'surprise_blockers': all_reasons})
    return coverage, mappings


def repository_audit(original, shared, snapshot, evidence):
    result = {'windows_repo_head': subprocess.check_output(['git', '-C', str(original), 'rev-parse', 'HEAD'], text=True).strip(),
              'shared_week05_head': subprocess.check_output(['git', '-C', str(shared), 'rev-parse', 'HEAD'], text=True).strip(),
              'branch_base_sha': '3a7520a508cd9a64136484aa633ae98dbbf7ea27',
              'protocol_files': {n: 'NOT_FOUND_USER_PATH_REQUESTED' for n in ('00_START_HERE.md', '01_SHARED_PROTOCOL.md', 'contracts_handoff.schema.json')},
              'shared_source_files': []}
    paths = ['results/'+n for n in ('economic_events.csv','window_coverage.json','data_inventory.json','provider_comparison.csv','completion.json')] + INPUT_CODE
    if snapshot.exists():
        result['available_zip'] = {'path': str(snapshot), 'sha256': sha(snapshot), 'requested_week05_snapshot': False}
        with zipfile.ZipFile(snapshot) as z:
            names = z.namelist()
            result['available_zip'].update(entries=len(names), week05_entries=sum('/week05/' in n for n in names))
            result['available_zip']['assessment'] = 'Available archive is Week03; requested first Week05 ZIP not located. No equivalence claimed.'
    for name in paths:
        p = shared/'week05'/name
        dest = evidence.snapshot(p, 'shared/'+name)
        result['shared_source_files'].append({'path': 'week05/'+name, 'sha256': sha(dest),
                                             'present_at_windows_working_tree': (original/'week05'/name).exists(),
                                             'present_at_windows_head': subprocess.run(['git','-C',str(original),'cat-file','-e','HEAD:week05/'+name], capture_output=True).returncode == 0})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--shared', type=Path, default=SHARED)
    parser.add_argument('--prior', type=Path, default=PRIOR)
    parser.add_argument('--original', type=Path, default=ORIGINAL)
    args = parser.parse_args()
    write_json('audit_run_state.json', {'status': 'RUNNING', 'started_at': datetime.now(UTC).isoformat()})
    PRIVATE.mkdir(exist_ok=True)
    evidence = Evidence()
    repo = repository_audit(args.original, args.shared, args.original/'NH-Futures-Pioneer-1st-feat-week03-standalone-run.zip', evidence)
    calendar_rows = read_csv(PRIVATE/'shared/results/economic_events.csv')
    events = [e for e in calendar_rows if e['event_type'] in PRIMARY_METRICS and e['actual_status'] == 'PASS'
              and instant(e['release_datetime_utc']) < instant('2026-11-18T00:00:00Z')]
    if len(events) != 48 or len({e['event_id'] for e in events}) != 48:
        raise ValueError('FROZEN48_UNIVERSE_CHANGED')
    calendar = read_json(evidence.snapshot(args.shared/'week05/runtime/inherited/ons_calendar_entries.json', 'ons/calendar_entries.json', rights='ONS Open Government Licence; attribution required'))
    master = master_rows(events, calendar)
    write_csv('event_master.csv', master)
    print('date | kind | UTC | KST | 6B / M6B calendar candidates (UNVERIFIED) | required')
    for e in master:
        print(e['event_time'][:10], e['event_type'], e['event_time'][11:16], e['release_datetime_kst'][11:16], e['6B_candidate'], e['M6B_candidate'], '95')
    observations, requests_audit, seen = [], [], set()
    source_paths = [args.original/'week05/data_feasibility/results/nh_api_probe.json',
                    args.shared/'week05/runtime/inherited/nh_api_probe.json',
                    args.shared/'week05/runtime/fresh/nh_api_probe.json']
    for i, source in enumerate(source_paths):
        snap = evidence.snapshot(source, f'nh/source_{i}.json')
        digest = sha(snap)
        if digest in seen:
            continue
        seen.add(digest)
        obs, requests = parse_nh(read_json(snap)['calls'], f'NH_{digest[:12]}')
        observations += obs
        requests_audit += requests
    bars, quality = deduplicate(observations)
    labels = {}
    for name in ('websocket_inherited.json', 'websocket_fresh.json'):
        p = evidence.snapshot(args.shared/'week05/results'/name, 'shared/results/'+name)
        for sym, item in read_json(p).get('products', {}).items():
            labels[sym] = labels.get(sym, False) or item.get('bar_label_status') == 'EMPIRICAL_START_KST'
    for symbol, row in quality.items():
        times = sorted(t for sym,t in bars if sym == symbol)
        row.update(first_utc=times[0] if times else None, last_utc=times[-1] if times else None,
                   label_verified=labels.get(symbol, False), receipt_policy='DOWNLOAD_TIME_RETAINED')
    actuals = audit_actuals(events, args.prior, evidence)
    consensus = audit_consensus(events, args.prior, evidence)
    pit = []
    for event, m in zip(events, master):
        a, c = actuals[event['event_id']], consensus[event['event_id']]
        pit.append({'event_id': event['event_id'], 'event_time': m['event_time'], 'decision_time': m['decision_time'],
                    'published_at': a['actual_published_at'], 'received_at': a['actual_received_at'],
                    'available_at': a['actual_available_at'],
                    **a, **c, 'actual_usable_at_decision': False, 'surprise_input_status': 'BLOCKED_PIT|BLOCKED_CONSENSUS'})
    coverage, mappings = build_coverage(events, master, bars, actuals, consensus, labels)
    for event in master:
        relevant = [r for r in coverage if r['event_id'] == event['event_id'] and r['window_contract_id'] == CANONICAL]
        event['price_status'] = 'QUALITY_PASS' if any(r['eligible_price'] for r in relevant) else 'BLOCKED_MISSING_BARS'
        event['price_blockers'] = sorted({x for r in relevant for x in r['price_blockers']})
        event['surprise_blockers'] = sorted({x for r in relevant for x in r['surprise_blockers']})
    write_csv('event_master.csv', master)
    write_csv('pittime_audit.csv', pit)
    write_csv('historical_contract_map.csv', mappings)
    write_csv('event_window_coverage.csv', coverage)
    write_csv('request_response_audit.csv', requests_audit)
    write_json('window_contracts.json', {'canonical': CANONICAL, 'contracts': [w.description() for w in WINDOWS],
        'legacy_90_gate': 'Feasibility accepted >=95% overall plus selected metric bars; not complete execution history',
        'legacy_64': '[-30,+34) includes 3-minute impulse and 30-minute forward close at +32, plus +33 padding',
        'canonical_95': 'Preserves existing replay [-30,+65), signal +3..+30, next open and <=30min hold plus margin; no shrinkage',
        'decision_contract': '>=event+3min+1ms; every feature completed and available; entry strictly after decision',
        'actual_receipt_policy': 'Download time never relabelled as historical market availability',
        'latency_policy': 'No synthetic market_available_at; historical provider receipt evidence required'})
    from .extra_sources import audit_other_sources
    extra = audit_other_sources(events, args.original, args.shared, args.prior, evidence)
    write_json('additional_source_audit.json', extra)
    eligible_price = {r['event_id'] for r in coverage if r['window_contract_id'] == CANONICAL and r['eligible_price']}
    eligible_surprise = {r['event_id'] for r in coverage if r['window_contract_id'] == CANONICAL and r['eligible_surprise']}
    summary = {'target_events': 48, 'eligible_price_events': len(eligible_price), 'eligible_surprise_events': len(eligible_surprise),
        'contract_verified_count': 0, 'actual_first_release_verified': sum(x['actual_first_release_verified'] for x in actuals.values()),
        'actual_decision_time_usable_count': 0, 'consensus_pit_verified': 0, 'backtest_real_event_count': 0,
        'orders_sent': 0, 'real_model_calls': 0, 'new_nh_requests': 0,
        'inherited_pre_release_primary_poll_candidate_events': sum(x['inherited_pre_release_poll_candidate_count'] > 0 for x in consensus.values())}
    write_json('data_source_audit.json', {'generated_at': datetime.now(UTC).isoformat(), 'summary': summary,
        'repositories': repo, 'files': evidence.files, 'quality': quality,
        'raw_gbp_observations': len(observations), 'unique_closed_valid_gbp_bars': len(bars),
        'request_response': {'historical_calls_inspected': len(requests_audit), 'new_nh_calls': 0,
                             'calls_with_rows_outside_requested_interval': sum(x['response_outside_requested_interval'] > 0 for x in requests_audit)},
        'market_data_source_status': 'ONLY_LOCAL_DATED_Z26_RESPONSES; NOT_HISTORICAL_ACTIVE_CONTRACT_PROOF',
        'quote_audit': {'target_event_quote_windows': 0, 'stale_quotes': None, 'crossed_quotes': None,
                        'bid_ask_bounce': 'UNMEASURABLE_WITHOUT_HISTORICAL_BBO', 'current_quotes_used_for_history': False},
        'rights_policy': 'Raw provider files remain ignored locally; public outputs contain audit metadata only',
        'additional_sources': extra,
        'prior_work_attribution': 'A37AA99 historical_recovery supplied ONS/consensus evidence; B independently audited, did not acquire it or cherry-pick code'})
    # Only real source values, no synthetic or interpolated records, remain in ignored storage.
    event_times = [instant(e['release_datetime_utc']) for e in events]
    selected = [r for r in bars.values() if any(t-timedelta(minutes=30) <= instant(r['start']) < t+timedelta(minutes=65) for t in event_times)]
    write_json('_private/event_bars.json', selected)
    write_json('summary.json', summary)
    artifact_names = ['event_master.csv', 'event_window_coverage.csv', 'historical_contract_map.csv',
                      'pittime_audit.csv', 'request_response_audit.csv', 'data_source_audit.json',
                      'additional_source_audit.json', 'window_contracts.json', 'summary.json']
    write_json('audit_run_state.json', {'status': 'COMPLETE', 'finished_at': datetime.now(UTC).isoformat(),
                                      'output_hashes': {n: sha(OUT/n) for n in artifact_names}})
    print(json.dumps(summary))


if __name__ == '__main__':
    main()
