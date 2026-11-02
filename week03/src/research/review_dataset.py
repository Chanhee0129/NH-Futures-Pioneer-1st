"""Bounded public metadata capture and blinded human-review forms. No LLM or orders."""
from collections import Counter
import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urlencode
import yaml
from ..common import ROOT, digest, iso, stamp, write_json, git_info, code_hash
from ..data.polymarket import GAMMA, Polymarket
from ..data.b4_observations import candidate_metadata
from ..data.http import ReadError
from ..llm.semantic import semantic_input


def utcnow():
    return datetime.now(timezone.utc)


def load_sampling(path=None):
    value = yaml.safe_load(Path(path or ROOT/'config/review_dataset.yaml').read_text(encoding='utf-8'))
    if (not 50 <= value['minimum_cases'] <= value['target_cases'] <= 100
            or value['max_markets_per_event'] != 1 or value['max_pages'] != 1
            or value['reviewer_count'] != 1 or value['repeat_review_cases'] != 20
            or not 1 <= value['events_per_query'] <= 20
            or sum(s['target'] for s in value['strata']) != value['target_cases']
            or sum(len(s['queries']) for s in value['strata']) > 30):
        raise ValueError('invalid_review_sampling_policy')
    return value


def definition_fingerprint(candidate):
    """Exact description/wording duplicates only. Human review must merge semantic siblings."""
    return digest([re.sub(r'\s+', ' ', candidate[k]).strip().casefold()
                   for k in ('question', 'resolution_criteria')])


def sample_pool(pool, policy):
    used_events, used_definitions, selected = set(), set(), []
    counts = Counter()
    for stratum in policy['strata']:
        eligible = [r for r in pool if stratum['name'] in r['sampling_strata']]
        eligible.sort(key=lambda r: digest([policy['seed'], r['event_id'], r['market_id']]))
        for row in eligible:
            fingerprint = definition_fingerprint(row)
            if row['event_id'] in used_events or fingerprint in used_definitions:
                continue
            chosen = {**row, 'sampling_stratum': stratum['name']}
            chosen['case_id'] = 'EIST-' + digest([row['market_id'], row['token_id'], fingerprint])[:12]
            # Event-group partition is provisional until reviewers identify related events.
            chosen['group_id'] = 'POLY-EVENT-' + row['event_id']
            selected.append(chosen)
            used_events.add(row['event_id'])
            used_definitions.add(fingerprint)
            counts[stratum['name']] += 1
            if counts[stratum['name']] >= stratum['target']:
                break
    for stratum in policy['strata']:
        rows = sorted([r for r in selected if r['sampling_stratum'] == stratum['name']],
                      key=lambda r: digest([policy['seed'], 'split', r['group_id']]))
        for index, row in enumerate(rows):
            row['provisional_split'] = 'DEV' if index < len(rows)//2 else 'HOLDOUT'
    return selected, dict(counts)


REVIEW_FIELDS = ['case_id', 'question', 'resolution_criteria', 'resolution_source', 'source_url',
                 'metadata_received_at', 'follower', 'horizon_minutes', 'reviewer_id',
                 'decision', 'horizon_fit', 'reverse_causality_risk', 'mechanism',
                 'evidence_quote', 'confidence', 'related_case_ids', 'reviewed_at', 'notes']


def sheet_safe(value):
    """CSV may be opened in Excel. Original exact text remains in cases.jsonl."""
    value = str(value) if value is not None else ''
    return "'" + value if value.lstrip().startswith(('=', '+', '-', '@')) else value


def write_review(path, cases, seed, reviewer):
    rows = sorted(cases, key=lambda r: digest([seed, reviewer, r['case_id']]))
    with Path(path).open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=REVIEW_FIELDS, lineterminator='\n')
        writer.writeheader()
        for case in rows:
            row = {key: '' for key in REVIEW_FIELDS}
            row.update(case_id=case['case_id'], question=case['question'],
                       resolution_criteria=case['resolution_criteria'],
                       resolution_source=case.get('resolution_source'),
                       source_url=case['source_url'], metadata_received_at=case['received_at'],
                       follower='MCLZ26: NYMEX Micro WTI crude-oil futures',
                       horizon_minutes='1,3,5,10')
            writer.writerow({k: sheet_safe(v) for k, v in row.items()})


def write_jsonl(path, rows):
    with Path(path).open('w', encoding='utf-8', newline='\n') as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + '\n')


def build_review_set(output, *, policy=None, http=None, clock=utcnow, raw_directory=None,
                     known_events=None):
    policy = policy or load_sampling()
    http = http or Polymarket().http
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    started = clock()
    if known_events is None:
        rows = (json.loads(line) for line in (ROOT/policy['known_judgments']).read_text(
                encoding='utf-8').splitlines())
        known_events = {r['input']['market']['event_id'] for r in rows}
    known_events = {str(e) for e in known_events}
    if raw_directory:
        raw_directory = Path(raw_directory)
        raw_directory.mkdir(parents=True, exist_ok=False)
    pool, requests, exclusions, errors, conflicted = {}, [], Counter(), Counter(), set()
    for stratum in policy['strata']:
        for query in stratum['queries']:
            params = {'q': query, 'events_status': 'active',
                      'limit_per_type': policy['events_per_query'], 'page': 1,
                      'keep_closed_markets': 0, 'search_profiles': 'false', 'search_tags': 'false'}
            url = GAMMA + '/public-search?' + urlencode(params)
            request_at = iso(clock())
            try:
                raw = http.get(url)
                received = clock()
                request_id = digest([stratum['name'], params])[:20]
                serialized = json.dumps(raw, ensure_ascii=False, allow_nan=False) + '\n'
                if raw_directory:
                    (raw_directory/(request_id+'.json')).write_text(serialized, encoding='utf-8', newline='\n')
                requests.append({'request_id': request_id, 'query': query, 'url': url,
                                 'stratum': stratum['name'], 'requested_at': request_at,
                                 'received_at': iso(received), 'status': 'OK',
                                 'response_sha256': hashlib.sha256(serialized.encode()).hexdigest(),
                                 'pagination': raw.get('pagination'), 'source': 'Polymarket Gamma',
                                 'raw_saved_privately': bool(raw_directory)})
                for event in raw.get('events') or []:
                    for market in event.get('markets') or []:
                        try:
                            c = candidate_metadata(market, received_at=received, event_id=event['id'])
                            if not (c['active'] and not c['closed'] and c['accepting_orders']):
                                raise ValueError('inactive')
                            if c['event_id'] in known_events:
                                raise ValueError('previously_model_evaluated_event')
                            end = market.get('endDate')
                            if end and stamp(end) <= stamp(received):
                                raise ValueError('end_date_already_passed')
                            semantic_input(c)  # Exact B4-required public definition, no price/outcome labels.
                            key = c['market_id']
                            if key in conflicted:
                                raise ValueError('definition_changed_during_capture')
                            if key in pool:
                                old = pool[key]
                                if (old['event_id'] != c['event_id']
                                        or old['token_id'] != c['token_id']
                                        or definition_fingerprint(old) != definition_fingerprint(c)):
                                    conflicted.add(key)
                                    del pool[key]
                                    raise ValueError('definition_changed_during_capture')
                                if stratum['name'] not in old['sampling_strata']:
                                    old['sampling_strata'].append(stratum['name'])
                                old['discovered_by'].append(query)
                                continue
                            # Avoid exposing price, liquidity, volume, or outcome hints to annotators.
                            c.pop('liquidity', None)
                            c.pop('volume', None)
                            c.update(source_url=GAMMA+'/markets?'+urlencode({'id': key}),
                                     provider_updated_at=market.get('updatedAt'), end_date=end,
                                     sampling_strata=[stratum['name']], discovered_by=[query],
                                     request_id=request_id, definition_hash=definition_fingerprint(c))
                            pool[key] = c
                        except (ValueError, TypeError, KeyError) as exc:
                            reason = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
                            exclusions[reason] += 1
            except (ReadError, ValueError, TypeError, KeyError) as exc:
                errors[type(exc).__name__] += 1
                requests.append({'query': query, 'url': url, 'requested_at': request_at,
                                 'received_at': iso(clock()), 'status': 'ERROR',
                                 'error_code': str(exc) if isinstance(exc, ReadError) else type(exc).__name__})
            print(json.dumps({'query': query, 'eligible_unique_markets': len(pool),
                              'requests': len(requests)}), flush=True)
    cases, counts = sample_pool(list(pool.values()), policy)
    write_json(output/'sampling_policy.json', policy)
    write_jsonl(output/'selection_pool.jsonl', sorted(pool.values(), key=lambda r: r['market_id']))
    write_jsonl(output/'cases.jsonl', cases)
    write_jsonl(output/'capture_requests.jsonl', requests)
    write_review(output/'review_primary.csv', cases, policy['seed'], 'PRIMARY')
    repeat_cases = sorted(cases, key=lambda c: digest([policy['seed'], 'repeat', c['case_id']]))[
                   :policy['repeat_review_cases']]
    write_review(output/'review_repeat.csv', repeat_cases, policy['seed'], 'REPEAT_AFTER_7_DAYS')
    write_json(output/'provisional_split.json', {
        'status': 'DRAFT_REQUIRES_HUMAN_EVENT_FAMILY_REVIEW',
        'note': 'Group related events before model tuning. No model responses or human labels generated.',
        'assignments': {c['case_id']: {'split': c['provisional_split'], 'group_id': c['group_id']}
                        for c in cases}})
    result = {'mode': 'PUBLIC_METADATA_HUMAN_REVIEW_DATASET', 'data_kind': 'REAL',
              **git_info(), 'code_sha256': code_hash(), 'sampling_policy_hash': digest(policy),
              'started_at': iso(started), 'ended_at': iso(clock()), 'target_cases': policy['target_cases'],
              'actual_cases': len(cases), 'unique_event_ids': len({c['event_id'] for c in cases}),
              'eligible_pool_markets': len(pool), 'stratum_counts': counts,
              'split_counts': dict(Counter(c['provisional_split'] for c in cases)),
              'excluded_known_event_ids': sorted(known_events), 'exclusion_counts': dict(exclusions),
              'request_errors': dict(errors), 'llm_calls': 0, 'broker_orders_sent': 0,
              'reviewers': 1, 'repeat_review_cases': len(repeat_cases),
              'agreement_scope': 'INTRA_RATER_ONLY_NOT_INTER_RATER',
              'human_labels_completed': 0, 'time_series_rows': 0, 'split_frozen': False,
              'status': 'READY_FOR_HUMAN_REVIEW' if len(cases) >= policy['minimum_cases'] else 'PARTIAL',
              'coverage': 'QUERY_STRATIFIED_CONVENIENCE_SAMPLE_NOT_ALL_MARKETS',
              'empirical_performance': 'NOT_VERIFIED',
              'files_sha256': {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                               for p in output.iterdir() if p.is_file()}}
    write_json(output/'run_manifest.json', result)
    return result


def audit_review_set(directory):
    directory = Path(directory)
    result = json.loads((directory/'run_manifest.json').read_text(encoding='utf-8'))
    for name, expected in result['files_sha256'].items():
        if Path(name).name != name or hashlib.sha256((directory/name).read_bytes()).hexdigest() != expected:
            raise ValueError('review_dataset_file_hash_mismatch')
    cases = [json.loads(s) for s in (directory/'cases.jsonl').read_text(encoding='utf-8').splitlines()]
    pool = [json.loads(s) for s in (directory/'selection_pool.jsonl').read_text(encoding='utf-8').splitlines()]
    policy = json.loads((directory/'sampling_policy.json').read_text(encoding='utf-8'))
    expected_cases, expected_counts = sample_pool(pool, policy)
    if (digest(policy) != result['sampling_policy_hash'] or cases != expected_cases
            or result['stratum_counts'] != expected_counts):
        raise ValueError('review_dataset_sampling_not_reproducible')
    if (len(cases) != result['actual_cases'] or len({c['event_id'] for c in cases}) != len(cases)
            or len({c['market_id'] for c in cases}) != len(cases)):
        raise ValueError('review_dataset_duplicate_or_count_mismatch')
    for c in cases:
        semantic_input(c)
        if c['data_kind'] != 'REAL' or c['definition_hash'] != definition_fingerprint(c):
            raise ValueError('review_dataset_provenance_mismatch')
    for form in ('review_primary.csv', 'review_repeat.csv'):
        with (directory/form).open(encoding='utf-8-sig', newline='') as f:
            rows = list(csv.DictReader(f))
        ids = {r['case_id'] for r in rows}
        all_ids = {c['case_id'] for c in cases}
        if (len(ids) != len(rows) or not ids <= all_ids
                or (form == 'review_primary.csv' and ids != all_ids)
                or (form == 'review_repeat.csv' and len(rows) != result['repeat_review_cases'])
                or any(r['decision'] or r['reviewer_id'] for r in rows)):
            raise ValueError('review_dataset_original_blind_form_modified')
    return {'status': 'PASS', 'cases': len(cases), 'unique_events': len(cases),
            'human_labels_completed': 0, 'llm_calls': 0, 'orders': 0}
