"""Recover public ONS bulletin facts without replacing them with revised time series.

Default is an offline, hash-checked rebuild. --fetch-vintages follows only explicit
ONS original-version links and fetches two policy pages (at most 5 requests).
No broker clients, authentication, background tasks, or paid data are used.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import time
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup
import requests

ROOT = Path(__file__).resolve().parent
POLICIES = {
    'cpi_revision_policy_2017': 'https://www.ons.gov.uk/economy/inflationandpriceindices/articles/revisionspolicyforconsumerpriceinflationstatistics/2017-03-21',
    'cpi_revision_policy_2025': 'https://www.ons.gov.uk/economy/inflationandpriceindices/articles/revisionsandcorrectionoferrorspoliciesforconsumerpriceinflationstatistics/december2025',
}


def stamp():
    return datetime.now(timezone.utc).isoformat()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_csv(path):
    with path.open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def text_of(node):
    return re.sub(r'\s+', ' ', node.get_text(' ', strip=True)).replace('\u2212', '-')


def signed(direction, value):
    return -float(value) if direction.lower() in ('fallen', 'fell', 'fall', 'decrease', 'decreased', 'down') else float(value)


def source_metadata(soup):
    for node in soup.find_all('script', type='application/ld+json'):
        try:
            metadata = json.loads(node.string or node.get_text())
        except (ValueError, TypeError):
            continue
        if isinstance(metadata, dict) and metadata.get('datePublished'):
            return metadata.get('datePublished', ''), metadata.get('dateModified', '')
    return '', ''


def cpi_metric(soup, core=False):
    # CPIH is intentionally excluded. Do not accidentally read annual-monthly
    # comparisons or the hypothetical "if corrected" rate in correction notices.
    prefix = r'Core CPI \([^)]*\)' if core else r'The Consumer Prices Index \(CPI\)'
    snippets = [text_of(n) for n in soup.find_all(['li', 'p'])]
    for text in snippets:
        match = re.match(prefix + r' (?:rose|increased) by ([\d.]+)% in the (?:12 months|year) to [A-Za-z]+ \d{4}([^.]*\.[\d][^.;]*|[^.;]*)', text)
        if not match:
            continue
        actual = float(match[1])
        # Restrict previous values to the text immediately following the current
        # reference month. Core goods/services rates after the semicolon are different series.
        head = text.split(';')[0]
        previous = re.search(r'(?:(?:up|down)(?: slightly)? from|compared with) (?:negative )?([\d.]+)%', head)
        prev = float(previous[1]) if previous else (actual if any(t in head for t in ('unchanged from', 'unchanged at', 'the same rate as')) else None)
        return actual, prev, text
    return None, None, ''


def retail_metrics(soup, month):
    sections = soup.find_all('section')
    overview = next((text_of(s) for s in sections if re.match(r'\d+\. Overview', text_of(s))), '')
    retail = next((text_of(s) for s in sections if re.match(r'\d+\. Retail sales in ', text_of(s))), '')
    current_month = datetime.strptime(month, '%Y-%m').strftime('%B %Y')
    previous_month = (datetime.strptime(month, '%Y-%m').replace(day=1) - __import__('datetime').timedelta(days=1)).strftime('%B')
    monthly = re.search(r'Retail sales volumes(?: \(quantity bought\))? are estimated to have (risen|fallen) by ([\d.]+)% in ' + re.escape(current_month), overview)
    mom = signed(monthly[1], monthly[2]) if monthly else None
    prev = None
    # Read only the previous month, never the additional t-2 revisions also in
    # recent overview paragraphs. Non-revised previous original is kept separately.
    patterns = [
        r'(?:following|follows|followed) (?:a |an )?(?:small )?(rise|fall|increase|decrease) of ([\d.]+)% in ' + previous_month,
        r'following (?:a )?(?:revised )?([\d.]+)% (rise|fall) in ' + previous_month,
    ]
    m = re.search(patterns[0], overview, re.I)
    if m:
        prev = signed(m[1], m[2])
    else:
        m = re.search(patterns[1], overview, re.I)
        if m:
            prev = signed(m[2], m[1])
    # Different historical prose styles for annual total volume growth.
    yoy = None
    evidence = ''
    prior_year_month = datetime.strptime(month, '%Y-%m').strftime('%B ') + str(int(month[:4]) - 1)
    patterns_yoy = [
        r'(rose|fell) by ([\d.]+)% (?:over|in) the year to ' + re.escape(current_month),
        r'(?:[Oo]ver the year to ' + re.escape(current_month) + r', )?(?:sales volumes|[Vv]olumes) (rose|fell) by ([\d.]+)%(?:[^.]*?)(?:over the year to ' + re.escape(current_month) + r')',
        r'[Oo]ver the year to ' + re.escape(current_month) + r', sales volumes (rose|fell) by ([\d.]+)%',
        r'(rose|fell) by ([\d.]+)% (?:when )?compared with ' + re.escape(prior_year_month),
        r'(up|down) by ([\d.]+)% (?:when )?compared with ' + re.escape(prior_year_month),
    ]
    for pattern in patterns_yoy:
        matches = list(re.finditer(pattern, retail))
        if matches:
            m = matches[-1]
            yoy, evidence = signed(m[1], m[2]), m[0]
            break
    if yoy is None:
        flat = re.search(r'[Ss]ales volumes \(including automotive fuel\) were flat \((0\.0)%\) over the year to ' + re.escape(current_month), retail)
        if flat:
            yoy, evidence = 0.0, flat[0]
    if yoy is None:
        # June 2026 uses one verb before a bullet list: "sales volumes rose by:
        # 1.0% ... 4.2% compared with June 2025".
        p = re.search(r'In ' + re.escape(current_month) + r', sales volumes (rose|fell) by: (.*?)(?:These data|Back to)', retail)
        if p:
            m = re.search(r'([\d.]+)% compared with ' + re.escape(prior_year_month), p[2])
            if m:
                yoy, evidence = signed(p[1], m[1]), p[0]
    return (mom, prev, overview), (yoy, None, evidence)


def fetch_explicit_vintages(events, manifests):
    logpath = ROOT / 'ons_source_requests.json'
    logs = json.loads(logpath.read_text(encoding='utf-8')) if logpath.exists() else []
    targets = []
    for event in events:
        original = ROOT / manifests[event['event_id']]['file']
        soup = BeautifulSoup(original.read_bytes(), 'html.parser')
        for a in soup.find_all('a', href=True):
            if a['href'].endswith('/previous/v1'):
                targets.append((urljoin(event['source_url'], a['href']), original.with_name(original.stem + '_v1.html')))
    targets += [(url, ROOT / 'raw/ons' / (name + '.html')) for name, url in POLICIES.items()]
    assert len(targets) <= 5, 'Review request budget before increasing it'
    session = requests.Session()
    session.trust_env = False
    session.headers['User-Agent'] = 'NHFuturesHistoricalResearch/1.0 (public ONS bulletin verification; no authentication)'
    last = 0.0
    for url, path in targets:
        if path.exists():
            continue
        assert urlparse(url).netloc == 'www.ons.gov.uk'
        time.sleep(max(0, 4.5 - (time.monotonic() - last)))
        last = time.monotonic()
        log = dict(url=url, retrieved_at=stamp(), attempts=1)
        try:
            response = session.get(url, timeout=(8, 20))
            log.update(http_status=response.status_code, response_bytes=len(response.content), sha256=digest(response.content), elapsed_ms=round((time.monotonic()-last)*1000), server_date=response.headers.get('Date'), last_modified=response.headers.get('Last-Modified'))
            if response.status_code == 200 and 'html' in response.headers.get('Content-Type', ''):
                path.write_bytes(response.content)
                log['file'] = path.relative_to(ROOT).as_posix()
        except requests.RequestException as exc:
            log['error'] = type(exc).__name__
        logs.append(log)
        logpath.write_text(json.dumps(logs, indent=2, ensure_ascii=False), encoding='utf-8')
        if log.get('http_status') == 429:
            break
    session.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fetch-vintages', action='store_true')
    args = parser.parse_args()
    events = read_csv(ROOT / 'events_48.csv')
    assert len(events) == len({e['event_id'] for e in events}) == 48
    manifests = {m['event_id']: m for m in json.loads((ROOT/'input_manifest.json').read_text(encoding='utf-8'))['ons_cached']}
    if args.fetch_vintages:
        fetch_explicit_vintages(events, manifests)
    requests_log = json.loads((ROOT/'ons_source_requests.json').read_text(encoding='utf-8')) if (ROOT/'ons_source_requests.json').exists() else []
    source_requests = {r.get('file'): r for r in requests_log if r.get('file')}
    rows, audit = [], []
    for event in events:
        manifest = manifests[event['event_id']]
        original = ROOT / manifest['file']
        assert digest(original.read_bytes()) == manifest['sha256'], 'Cached input mutated'
        current_soup = BeautifulSoup(original.read_bytes(), 'html.parser')
        v1links = [urljoin(event['source_url'], a['href']) for a in current_soup.find_all('a', href=True) if a['href'].endswith('/previous/v1')]
        vintage = original.with_name(original.stem + '_v1.html')
        has_vintage = bool(v1links and vintage.exists())
        source = vintage if has_vintage else original
        soup = BeautifulSoup(source.read_bytes(), 'html.parser')
        if has_vintage:
            canonical=soup.find('link',rel='canonical')
            request_evidence=source_requests.get(source.relative_to(ROOT).as_posix(),{})
            if not canonical or urljoin(event['source_url'],canonical.get('href',''))!=v1links[0]:
                raise ValueError('First-version response canonical URL did not match explicit original link')
            if request_evidence.get('http_status')!=200 or request_evidence.get('sha256')!=digest(source.read_bytes()):
                raise ValueError('First-version response lacks matching successful download evidence')
        published, modified = source_metadata(soup)
        current_text = text_of(current_soup)
        header_date_match = re.search(r'Release date: (\d{1,2} [A-Za-z]+ \d{4})', text_of(soup))
        header_date = datetime.strptime(header_date_match[1], '%d %B %Y').date().isoformat() if header_date_match else None
        if header_date != event['release_date']:
            raise ValueError('Frozen event date does not match official bulletin: ' + event['event_id'])
        notices = []
        for node in current_soup.find_all(['div','section']):
            cls=' '.join(node.get('class', []))
            if any(term in cls.lower() for term in ('correction','alert','notice')):
                t=text_of(node)
                if len(t)>30 and len(t)<8000 and ('Correction' in t or 'Notice' in t):
                    notices.append(t)
        if event['event_type'] == 'CPI':
            metrics = [('CPI_HEADLINE_YOY', cpi_metric(soup)), ('CPI_CORE_YOY', cpi_metric(soup, True))]
        else:
            mom, yoy = retail_metrics(soup, event['reference_month'])
            metrics = [('RETAIL_VOLUME_MOM', mom), ('RETAIL_VOLUME_YOY', yoy)]
        retrieved = source_requests.get(source.relative_to(ROOT).as_posix(), {}).get('retrieved_at', manifest['captured_at'])
        for metric, (value, previous, evidence) in metrics:
            verified = bool(has_vintage and value is not None)
            rows.append(dict(event_id=event['event_id'], event_type=event['event_type'], reference_month=event['reference_month'], metric=metric,
                actual_value=value, first_release_actual_value=value if verified else None, previous_value_at_release=previous,
                previous_first_release_value=None, previous_revision_pp=None, unit='percent',
                first_release_verified=verified, verification_status='OFFICIAL_FIRST_VERSION_VERIFIED' if verified else ('DATED_BULLETIN_VALUE_VINTAGE_NOT_PROVEN' if value is not None else 'VALUE_NOT_PARSED'),
                release_datetime_utc=event['release_time_utc'], source_published_at=published, source_modified_at=modified,
                publication_timestamp_status='DATE_ONLY_METADATA_NOT_RELEASE_CLOCK', retrieved_at=retrieved,
                source_url=v1links[0] if has_vintage else event['source_url'], source_file=source.relative_to(ROOT).as_posix(), source_sha256=digest(source.read_bytes()),
                evidence_text=evidence, failure_reason='' if verified else ('No immutable first version or contemporaneous capture verified; dated bulletin value retained separately' if value is not None else 'Parser did not verify value; no value inferred'),
                previous_value_status='STATED_IN_SAME_BULLETIN' if previous is not None else 'NOT_STATED_OR_NOT_PARSED',
                correction_notice_present=bool(notices), previous_version_url=';'.join(v1links)))
        audit.append(dict(event_id=event['event_id'], official_original_link=v1links, original_version_retrieved=has_vintage,
                          current_source_sha256=manifest['sha256'], notices=list(dict.fromkeys(notices)),
                          bulletin_release_date=header_date, matches_frozen_event_date=header_date==event['release_date'],
                          headline_mentions_first_estimate='first estimate' in current_text.lower()))
    # A second independent primary source is the ONS release-version workbook.
    # Its archive interval, explicit cover clock, reference month and pre-release
    # document modification must all agree before upgrading numeric PIT status.
    cellpath=ROOT/'ons_dataset_cells.json'
    dataset_rows=json.loads(cellpath.read_text(encoding='utf-8')) if cellpath.exists() else []
    cpipath=ROOT/'ons_cpi_vintage_cells.json'
    if cpipath.exists():dataset_rows.extend(json.loads(cpipath.read_text(encoding='utf-8')))
    dataset_map={(r['event_id'],r['metric']):r for r in dataset_rows}
    for row in rows:
        row['first_release_source_url']=row['source_url'] if row['first_release_verified'] else ''
        row['first_release_source_sha256']=row['source_sha256'] if row['first_release_verified'] else ''
        row['first_release_source_file']=row['source_file'] if row['first_release_verified'] else ''
        row['first_release_source_cell']=''
        row['first_release_source_retrieved_at']=row['retrieved_at'] if row['first_release_verified'] else ''
        row['first_release_evidence_published_at']=row['release_datetime_utc'] if row['first_release_verified'] else ''
        row['first_release_proof_method']='ONS_EXPLICIT_BULLETIN_V1' if row['first_release_verified'] else ''
        row['first_release_clock_source']='ONS_CALENDAR' if row['first_release_verified'] else ''
        row['first_release_valid_from']='';row['first_release_valid_until']=''
        row['previous_source_url']=row['source_url'] if row['previous_value_at_release'] is not None else ''
        row['previous_source_sha256']=row['source_sha256'] if row['previous_value_at_release'] is not None else ''
        row['previous_source_file']=row['source_file'] if row['previous_value_at_release'] is not None else ''
        row['previous_source_cell']=''
        row['previous_source_retrieved_at']=row['retrieved_at'] if row['previous_value_at_release'] is not None else ''
        row['dataset_verification_status']='NOT_FETCHED'
        dataset=dataset_map.get((row['event_id'],row['metric']))
        if not dataset:continue
        if abs(dataset['actual_value']-row['actual_value'])>1e-8:
            raise ValueError('Original workbook and dated bulletin disagree: '+row['event_id']+' '+row['metric'])
        if row['previous_value_at_release'] is not None and abs(dataset['previous_value_at_release']-row['previous_value_at_release'])>1e-8:
            raise ValueError('Previous value differs across same-release sources: '+row['event_id']+' '+row['metric'])
        row['previous_value_at_release']=dataset['previous_value_at_release']
        row['previous_source_url']=dataset['source_url'];row['previous_source_sha256']=dataset['source_sha256']
        row['previous_source_file']=dataset['source_file'];row['previous_source_cell']=dataset['sheet']+'!'+dataset['previous_cell']
        row['previous_source_retrieved_at']=dataset['retrieved_at']
        row['previous_value_status']='RELEASE_VERSION_WORKBOOK_VALUE' if dataset['first_release_verified'] else 'DATED_WORKBOOK_VALUE_FIRST_VERSION_NOT_LOCKED'
        row['dataset_verification_status']=dataset['verification_status']
        if dataset['first_release_verified']:
            row['first_release_verified']=True;row['first_release_actual_value']=dataset['actual_value']
            row['verification_status']='OFFICIAL_VERSION_CHAIN_HEADER_AND_BULLETIN_VERIFIED'
            row['first_release_source_url']=dataset['source_url'];row['first_release_source_sha256']=dataset['source_sha256']
            row['first_release_source_file']=dataset['source_file'];row['first_release_source_cell']=dataset['sheet']+'!'+dataset['actual_cell']
            row['first_release_source_retrieved_at']=dataset['retrieved_at'];row['first_release_evidence_published_at']=dataset['release_datetime_utc']
            row['first_release_proof_method']='ONS_ARCHIVE_CHAIN_PUBLICATION_HEADER_AND_MATCHING_BULLETIN'
            row['first_release_clock_source']=dataset.get('publication_clock_source','ONS_WORKBOOK_COVER_AND_VERSION_INDEX_VALID_FROM_AND_CALENDAR')
            row['first_release_valid_from']=dataset['valid_from'];row['first_release_valid_until']=dataset['valid_until']
            row['failure_reason']=''
    # A prior month's dated bulletin value is never silently substituted for the
    # previous value revised in the current release. Both versions are preserved.
    by_period = {(r['event_type'],r['reference_month'],r['metric']):r for r in rows}
    from datetime import timedelta
    for row in rows:
        prev_month = (datetime.strptime(row['reference_month'],'%Y-%m')-timedelta(days=1)).strftime('%Y-%m')
        prev = by_period.get((row['event_type'],prev_month,row['metric']))
        if prev:
            row['previous_first_release_value'] = prev['first_release_actual_value']
            row['previous_dated_bulletin_value'] = prev['actual_value']
            row['previous_dated_bulletin_url'] = prev['source_url']
            if row['previous_value_at_release'] is not None and prev['actual_value'] is not None:
                row['previous_revision_pp'] = round(row['previous_value_at_release']-prev['actual_value'],6)
        else:
            row['previous_dated_bulletin_value']=None
            row['previous_dated_bulletin_url']=''
    for item in audit:
        evidence=[r for r in rows if r['event_id']==item['event_id']]
        item['numeric_first_release_verified_all_target_metrics']=all(r['first_release_verified'] for r in evidence)
        item['numeric_first_release_evidence']=[{k:r[k] for k in ('metric','first_release_verified','first_release_source_url','first_release_source_sha256','first_release_source_cell','first_release_proof_method','first_release_valid_from','first_release_valid_until')} for r in evidence]
    csv_pending=ROOT/'ons_first_release.csv.tmp'
    with csv_pending.open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    csv_pending.replace(ROOT/'ons_first_release.csv')
    (ROOT/'ons_vintage_audit.json').write_text(json.dumps(audit,ensure_ascii=False,indent=2),encoding='utf-8')
    summary=dict(generated_at=stamp(), event_count=48, metric_rows=len(rows), values_recovered=sum(r['actual_value'] is not None for r in rows),
        first_version_verified_metric_rows=sum(r['first_release_verified'] for r in rows),
        first_version_verified_events=len({r['event_id'] for r in rows if r['first_release_verified']}),
        prior_value_at_release_rows=sum(r['previous_value_at_release'] is not None for r in rows),
        missing_value_rows=[{'event_id':r['event_id'],'metric':r['metric']} for r in rows if r['actual_value'] is None],
        nonzero_previous_revisions=[{'event_id':r['event_id'],'metric':r['metric'],'revision_pp':r['previous_revision_pp']} for r in rows if r['previous_revision_pp'] not in (None,0)],
        actual_source='Official dated bulletin text, using explicit /previous/v1 where linked; never current time-series API',
        strict_vintage_policy='Explicit ONS first-version bulletin, OR archived workbook version chain spanning release with publication header/reference month, version-index release clock, pre-release document modification and exact match to bulletin. Dated edition alone does not prove immutable first value.',
        time_policy='Official calendar event UTC is inherited separately; JSON-LD midnight metadata is not treated as actual release time or receipt latency.',
        no_nh_calls=True, requests_this_workstream=len(requests_log) + (len(json.loads((ROOT/'ons_unlinked_version_probe.json').read_text())) if (ROOT/'ons_unlinked_version_probe.json').exists() else 0) + (len(json.loads((ROOT/'ons_dataset_requests.json').read_text())) if (ROOT/'ons_dataset_requests.json').exists() else 0) + (len(json.loads((ROOT/'ons_cpi_vintage_probe.json').read_text())) if (ROOT/'ons_cpi_vintage_probe.json').exists() else 0),
        request_count_scope='Direct Python HTTP requests in preserved ONS logs, including CPI and retail dataset versions; web-search discovery is not included',
        successful_original_policy_requests=len([r for r in requests_log if r.get('http_status')==200]),
        unlinked_version_probe_note='Two latest September2026 unlinked /previous/v1 paths returned HTTP404; no bulk guessing attempted. See ons_unlinked_version_probe.json.')
    (ROOT/'ons_recovery_summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(summary,ensure_ascii=False,indent=2))


if __name__ == '__main__':
    main()
