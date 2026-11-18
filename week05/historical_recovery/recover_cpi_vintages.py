"""Bounded ONS CPI original-edition workbook recovery; never calls a broker API.

Version index dates mean SUPERSEDED, not original publication. Only the version
whose validity interval starts exactly at the frozen event may qualify.
Large public OGL originals remain private to keep repository size small.
"""
from __future__ import annotations
import argparse
import csv
from datetime import datetime, timezone, timedelta
import hashlib
import json
from pathlib import Path
import re
import time
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
import requests
from week05.historical_recovery.recover_ons_vintages import read_workbook_sheets

ROOT = Path(__file__).resolve().parent
INDEX = 'https://www.ons.gov.uk/economy/inflationandpriceindices/datasets/consumerpriceinflation/current'
CAP = 100 * 1024 * 1024
PER_FILE_CAP = 4 * 1024 * 1024
RATE = 256 * 1024
SPACING = 8.0


def dump(name, value):
    (ROOT / name).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


def hashfile(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def fetch_files(urls):
    logpath = ROOT / 'ons_cpi_vintage_probe.json'
    log = json.loads(logpath.read_text(encoding='utf-8')) if logpath.exists() else []
    total = sum(r.get('response_bytes', 0) for r in log)
    last = 0.0
    session = requests.Session()
    session.trust_env = False
    session.headers['User-Agent'] = 'HistoricalONSResearch/1.0 (bounded original CPI editions)'
    for url, path, event_id in urls:
        if path.exists():
            continue
        if total + PER_FILE_CAP > CAP:
            break
        time.sleep(max(0, SPACING-(time.monotonic()-last)))
        last = time.monotonic()
        row = dict(url=url, retrieved_at=datetime.now(timezone.utc).isoformat(), event_id=event_id, attempts=1)
        size = 0
        try:
            with session.get(url, stream=True, timeout=(8, 30)) as response:
                row['http_status'] = response.status_code
                if response.status_code == 200:
                    temp = path.with_suffix(path.suffix + '.part')
                    with temp.open('wb') as f:
                        for chunk in response.iter_content(65536):
                            if not chunk:
                                continue
                            size += len(chunk)
                            if size > PER_FILE_CAP or total + size > CAP or time.monotonic()-last > 90:
                                raise ValueError('DOWNLOAD_BUDGET_EXCEEDED')
                            f.write(chunk)
                            time.sleep(max(0, size/RATE-(time.monotonic()-last)))
                    temp.replace(path)
                    row.update(file=path.relative_to(ROOT).as_posix(), sha256=hashfile(path))
        except (requests.RequestException, ValueError) as e:
            row['error'] = type(e).__name__
        row.update(response_bytes=size, elapsed_seconds=round(time.monotonic()-last, 3))
        total += size
        log.append(row)
        dump('ons_cpi_vintage_probe.json', log)
        print(json.dumps({k: row[k] for k in ('event_id','http_status','response_bytes') if k in row}), flush=True)
        if row.get('http_status') == 429 or 'error' in row:
            break
    session.close()


def map_versions():
    soup = BeautifulSoup((ROOT/'raw/ons/cpi_version_index.html').read_bytes(), 'html.parser')
    versions = []
    for tr in soup.find_all('tr'):
        cells = tr.find_all('td')
        if len(cells) != 3:
            continue
        a = cells[0].find('a', href=True)
        if not a:
            continue
        end = datetime.strptime(cells[2].get_text(' ', strip=True), '%d %B %Y %H:%M').replace(tzinfo=ZoneInfo('Europe/London')).astimezone(timezone.utc)
        versions.append(dict(source_url=urljoin(INDEX, a['href']), valid_until=end.isoformat(),
                             update_reason=cells[1].get_text(' ', strip=True), archived=True))
    versions.sort(key=lambda r: r['valid_until'])
    for i, v in enumerate(versions):
        v['valid_from'] = versions[i-1]['valid_until'] if i else None
    latest = next(a for a in soup.find_all('a', href=True) if '/file?uri=' in a['href'] and '/previous/' not in a['href'])
    versions.append(dict(source_url=urljoin(INDEX, latest['href']), valid_from=versions[-1]['valid_until'],
                         valid_until=None, archived=False, update_reason='Latest version, not archived'))
    with (ROOT/'events_48.csv').open(encoding='utf-8-sig', newline='') as f:
        events = [e for e in csv.DictReader(f) if e['event_type'] == 'CPI']
    mapped = []
    for e in events:
        found = [v for v in versions if v['valid_from'] == e['release_time_utc']]
        if len(found) != 1:
            raise ValueError('CPI_VERSION_INTERVAL_NOT_UNIQUE:' + e['event_id'])
        mapped.append(dict(event_id=e['event_id'], reference_month=e['reference_month'], release_time_utc=e['release_time_utc'], **found[0]))
    assert len(mapped) == 24
    return mapped


def extract_vintage(row, bulletin):
    sheets = read_workbook_sheets(ROOT / row['local_file'], ['Contents', 'Table 21', 'Table 28'])
    cover = sheets['Contents']
    ref = datetime.strptime(row['reference_month'], '%Y-%m')
    previous = ref - timedelta(days=1)
    dates = [(k,v) for k,v in cover.items() if isinstance(v,str) and v.startswith('Publication date:')]
    assert len(dates) == 1, 'Publication date header ambiguous'
    datecell, datetext = dates[0]
    headerdate = datetime.strptime(datetext.split(':',1)[1].strip(), '%d %B %Y').date()
    issued = datetime.fromisoformat(row['release_time_utc'])
    assert headerdate == issued.astimezone(ZoneInfo('Europe/London')).date(), 'Header date disagrees with event'
    assert row['valid_from'] == issued.isoformat(), 'Archive interval does not start at release'
    refs = [(k,v) for k,v in cover.items() if isinstance(v,str) and v.startswith('Consumer Price Inflation - ') and ref.strftime('%B %Y') in v]
    assert len(refs) == 1, 'Reference month not identified on cover'
    periodcell, periodtext = refs[0]
    selected = []
    for name in ('Table 21', 'Table 28'):
        cells = sheets[name]
        ids = {str(v).strip() for k,v in cells.items() if re.fullmatch(r'B\d+',k)}
        if 'D7G7' in ids and 'DKO8' in ids and 'Percentage change over 12 months' in str(cells.get('B4')):
            selected.append((name, cells))
    assert len(selected) == 1, 'CPI annual changes sheet not unique'
    name, cells = selected[0]
    def month_column(target):
        found = []
        for k,v in cells.items():
            if re.fullmatch(r'[A-Z]+7', k) and str(v).strip() in (target.strftime('%b'), target.strftime('%B')):
                col = k[:-1]
                if int(float(cells.get(col+'6', '0'))) == target.year:
                    found.append(col)
        assert len(found) == 1, 'Month/year column not unique'
        return found[0]
    actual_col = month_column(ref)
    previous_col = month_column(previous)
    modified = sheets['_core_modified_at']
    modified_before = bool(modified and datetime.fromisoformat(modified.replace('Z','+00:00')) <= issued)
    out = []
    for metric, cdid in (('CPI_HEADLINE_YOY', 'D7G7'), ('CPI_CORE_YOY', 'DKO8')):
        rows = [k[1:] for k,v in cells.items() if re.fullmatch(r'B\d+',k) and str(v).strip() == cdid]
        assert len(rows) == 1, 'CDID ambiguous'
        coordinate = actual_col + rows[0]
        prevcoord = previous_col + rows[0]
        actual = round(float(cells[coordinate]), 1)
        prev = round(float(cells[prevcoord]), 1)
        original = bulletin[(row['event_id'], metric)]
        match = actual == round(float(original['actual_value']), 1)
        previous_match = not original['previous_value_at_release'] or prev == round(float(original['previous_value_at_release']), 1)
        assert match, 'Original dated bulletin actual differs from vintage workbook'
        assert previous_match, 'Original dated bulletin previous differs from vintage workbook'
        verified = bool(row['archived'] and modified_before and match and previous_match)
        out.append(dict(event_id=row['event_id'], reference_month=row['reference_month'], metric=metric,
            actual_value=actual, previous_value_at_release=prev, cdid=cdid,
            source_url=row['source_url'], source_sha256=row['source_sha256'], source_file=row['local_file'],
            sheet=name, actual_cell=coordinate, previous_cell=prevcoord,
            cover_period_cell='Contents!'+periodcell, cover_period_text=periodtext,
            cover_publication_cell='Contents!'+datecell, cover_publication_text=datetext,
            publication_clock_source='ONS_VERSION_INDEX_VALID_FROM_AND_CALENDAR',
            publication_date_source='WORKBOOK_CONTENTS_PUBLICATION_DATE',
            release_datetime_utc=issued.isoformat(), valid_from=row['valid_from'], valid_until=row['valid_until'],
            retrieved_at=row['retrieved_at'], archived=row['archived'], workbook_modified_at=modified,
            workbook_modified_before_release=modified_before,
            bulletin_actual_matches=match, bulletin_previous_matches=previous_match,
            bulletin_source_sha256=original['source_sha256'], first_release_verified=verified,
            verification_status='OFFICIAL_VERSION_CHAIN_PUBLICATION_DATE_AND_METRICS_VERIFIED' if verified else 'DATED_LATEST_DATASET_NOT_ARCHIVED' if not row['archived'] else 'FILE_MODIFIED_AFTER_RELEASE'))
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fetch', action='store_true')
    parser.add_argument('--limit', type=int, default=2)
    args = parser.parse_args()
    assert 1 <= args.limit <= 24
    private = ROOT/'_private/cpi_vintages'
    private.mkdir(parents=True, exist_ok=True)
    index_path = ROOT/'raw/ons/cpi_version_index.html'
    if args.fetch and not index_path.exists():
        fetch_files([(INDEX, index_path, 'CPI_VERSION_INDEX')])
        time.sleep(SPACING)
    mapped = map_versions()
    if args.fetch:
        order = [mapped[0], mapped[-2]] + [r for r in mapped[1:] if r is not mapped[-2]]
        fetch_files([(r['source_url'], private/(r['reference_month']+'.xlsx'), r['event_id']) for r in order[:args.limit]])
    logpath = ROOT/'ons_cpi_vintage_probe.json'
    log = json.loads(logpath.read_text(encoding='utf-8')) if logpath.exists() else []
    byfile = {r.get('file'): r for r in log if r.get('file')}
    for r in mapped:
        path = private/(r['reference_month']+'.xlsx')
        r['local_file'] = path.relative_to(ROOT).as_posix()
        r['download_status'] = 'DOWNLOADED' if path.exists() else 'NOT_FETCHED'
        r['source_sha256'] = hashfile(path) if path.exists() else None
        r['retrieved_at'] = byfile.get(r['local_file'], {}).get('retrieved_at')
    dump('ons_cpi_vintages.json', mapped)
    with (ROOT/'ons_first_release.csv').open(encoding='utf-8-sig', newline='') as f:
        bulletin = {(r['event_id'], r['metric']): r for r in csv.DictReader(f) if r['event_type'] == 'CPI'}
    extracted = []
    failures = []
    for row in mapped:
        if row['download_status'] == 'DOWNLOADED':
            try:
                extracted.extend(extract_vintage(row, bulletin))
            except (AssertionError, ValueError, KeyError) as e:
                failures.append({'event_id': row['event_id'], 'error': type(e).__name__, 'reason': str(e)})
    dump('ons_cpi_vintage_cells.json', extracted)
    summary = dict(captured_at=datetime.now(timezone.utc).isoformat(), mapped_events=24,
                   downloaded=sum(r['download_status']=='DOWNLOADED' for r in mapped),
                   metric_rows=len(extracted), first_release_metric_rows=sum(r['first_release_verified'] for r in extracted),
                   first_release_events=len({r['event_id'] for r in extracted if r['first_release_verified']}),
                   archived_events=sum(r['archived'] for r in mapped), failures=failures,
                   original_bytes=sum(r.get('response_bytes',0) for r in log),
                   publication_clock_source='ONS_VERSION_INDEX_VALID_FROM_AND_CALENDAR',
                   proof_limit='CPI workbook states publication date, not clock. Clock comes from official archive interval and release calendar. Current nonarchived edition remains unverified.',
                   requests=len(log), rate_bytes_per_second=RATE, total_budget_bytes=CAP, nh_requests=0)
    dump('ons_cpi_vintage_summary.json', summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
