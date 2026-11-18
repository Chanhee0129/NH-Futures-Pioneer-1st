"""Timestamped byte snapshots. A mutable web page is never a historical vintage."""
from __future__ import annotations
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
from urllib.parse import urljoin, urlparse
import requests
from bs4 import BeautifulSoup
from week05.models import instant

ROOT = Path(__file__).resolve().parent
EVENT_ID = 'UK_CPI_OCT_2026_RELEASE_2026_11_18'
RELEASE = instant('2026-11-18T07:00:00Z')
ONS = 'https://www.ons.gov.uk/releases/consumerpriceinflationukoctober2026'
TE = 'https://tradingeconomics.com/united-kingdom/inflation-cpi'
CE = 'https://continuumeconomics.com/a/cd8a51e2/uk-cpi-preview-a-further-rise-is-expected-but-still-waiting-for-signs-of-second-round-effects'


def now():
    return datetime.now(timezone.utc)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False).encode('utf-8')


def write_json(path, value):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix+'.tmp')
    temp.write_bytes(canonical(value)); os.replace(temp, path)


def append(path, value):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a', encoding='utf-8') as f:
        f.write(json.dumps(value, ensure_ascii=False, allow_nan=False, default=str)+'\n')
        f.flush(); os.fsync(f.fileno())


def fetch(url, directory):
    """No cookies, login, paid access, or anti-bot bypass. Store received response bytes."""
    sent = now(); directory = Path(directory); directory.mkdir(parents=True, exist_ok=True)
    r = requests.get(url, timeout=(8, 20), headers={'User-Agent':'NH-Pioneer-Research/1.0 (read-only)', 'Cache-Control':'no-cache'})
    received = now(); body = r.content; sha = hashlib.sha256(body).hexdigest()
    path = directory / (sha+'.html')
    if not path.exists():
        with path.open('xb') as f: f.write(body)
    meta = {'url':url, 'final_url':r.url, 'http_status':r.status_code,
            'sent_at':sent.isoformat(), 'received_at':received.isoformat(),
            'available_at':received.isoformat(), 'sha256':sha, 'bytes':len(body),
            'raw_path':str(path.resolve()), 'http_date':r.headers.get('Date'),
            'last_modified':r.headers.get('Last-Modified'), 'age':r.headers.get('Age')}
    append(directory/'fetches.jsonl', meta)
    return body.decode(r.encoding or 'utf-8', errors='replace'), meta


def capture_boe(root=ROOT):
    """Optional, frozen public policy context; unavailable is represented by null."""
    root=Path(root);path=root/'results'/'boe_context.json'
    if path.exists():return json.loads(path.read_text(encoding='utf-8'))
    url='https://www.bankofengland.co.uk/monetary-policy-summary-and-minutes/2026/november-2026'
    html,meta=fetch(url,root/'runtime'/'sources');text=text_of(html)
    match=re.search(r'Bank [Rr]ate increased to (\d+(?:\.\d+)?)%',text)
    value={'source':url,'sha256':meta['sha256'],'available_at':meta['received_at'],
        'bank_rate_percent':float(match[1]) if meta['http_status']==200 and match and '05 November 2026' in text else None,
        'decision_published_date':'2026-11-05','market_implied_forward_path':None,'policy_channel_is_hypothesis':True}
    write_json(path,value);return value


def text_of(html):
    return ' '.join(BeautifulSoup(html, 'html.parser').stripped_strings)


def te_consensus(html):
    soup = BeautifulSoup(html, 'html.parser')
    for table in soup.find_all('table'):
        headers = [x.get_text(' ', strip=True) for x in table.find_all('th')]
        if 'Consensus' not in headers or 'TEForecast' not in headers: continue
        for row in table.find_all('tr'):
            cells = [x.get_text(' ', strip=True) for x in row.find_all('td')]
            if not cells or not any('2026-11-18' in x for x in cells): continue
            # TE uses date, time, blank event, period, Actual, Previous, Consensus, TEForecast.
            if len(cells) < 8 or cells[-5] != 'Oct' or cells[-4] != '':
                raise ValueError('TE_ACTUAL_CONTAMINATION_OR_LAYOUT')
            return {'headline':float(cells[-2].strip('%')), 'previous':float(cells[-3].strip('%')),
                    'te_forecast_NOT_consensus':float(cells[-1].strip('%'))}
    raise ValueError('TE_CALENDAR_ROW_UNVERIFIED')


def ce_consensus(html):
    text = text_of(html)
    match = re.search(r'Consensus expects CPI to rise to (\d+(?:\.\d+)?)% in October from (\d+(?:\.\d+)?)% in September with core remaining unchanged at (\d+(?:\.\d+)?)%', text, re.I)
    if not match or '2026-11-16' not in html: raise ValueError('CE_PREVIEW_UNVERIFIED')
    return {'headline':float(match[1]), 'previous':float(match[2]), 'core':float(match[3]), 'core_previous':float(match[3])}


def seal_snapshot(path, sources, values, locked_at):
    path = Path(path); locked_at = instant(locked_at)
    if locked_at >= RELEASE: raise ValueError('CONSENSUS_LOCK_TOO_LATE')
    if any(instant(s['received_at']) > locked_at or s['http_status'] != 200 for s in sources):
        raise ValueError('SOURCE_NOT_AVAILABLE')
    if values != {'headline':3.7, 'core':2.8, 'previous':3.5, 'core_previous':2.8}:
        raise ValueError('CONSENSUS_SOURCE_CONFLICT')
    payload = {'event_id':EVENT_ID, 'status':'LOCKED_PRE_RELEASE', 'locked_at':locked_at.isoformat(),
               'release_time':RELEASE.isoformat(), 'reference_month':'2026-10', **values,
               'actual':None, 'core_actual':None, 'sources':sources,
               'te_forecast_NOT_consensus':3.6}
    body = canonical(payload); path.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive creation; existing snapshots are never updated by a later source retrieval.
    with path.open('xb') as f: f.write(body); f.flush(); os.fsync(f.fileno())
    with path.with_suffix('.sha256').open('x', encoding='ascii') as f:
        f.write(hashlib.sha256(body).hexdigest()+'\n')
    return payload


def load_snapshot(path=ROOT/'consensus_snapshot.json'):
    path = Path(path); body = path.read_bytes()
    if hashlib.sha256(body).hexdigest() != path.with_suffix('.sha256').read_text().strip():
        raise ValueError('CONSENSUS_SNAPSHOT_TAMPERED')
    data = json.loads(body)
    if instant(data['locked_at']) >= RELEASE or data['actual'] is not None or data['core_actual'] is not None:
        raise ValueError('CONSENSUS_NOT_PRE_RELEASE')
    return data


def lock_sources(root=ROOT):
    root = Path(root)
    if (root/'consensus_snapshot.json').exists(): return load_snapshot(root/'consensus_snapshot.json')
    pages = {}; metadata = []
    for name, url in [('ons', ONS), ('te', TE), ('ce', CE)]:
        html, meta = fetch(url, root/'runtime'/'sources'); pages[name]=html; metadata.append(meta)
    text = text_of(pages['ons'])
    if 'This release is not yet published' not in text or '18 November 2026 7:00am' not in text:
        raise ValueError('ONS_SCHEDULE_OR_PRE_RELEASE_STATE_UNVERIFIED')
    te = te_consensus(pages['te']); ce = ce_consensus(pages['ce'])
    if te['headline'] != ce['headline'] or te['previous'] != ce['previous'] or te['te_forecast_NOT_consensus'] != 3.6:
        raise ValueError('CONSENSUS_SOURCE_CONFLICT')
    # Public metadata contains hashes and relative private paths, never the copyrighted full text.
    for meta in metadata: meta['raw_path']='runtime/sources/'+meta['sha256']+'.html'
    return seal_snapshot(root/'consensus_snapshot.json', metadata, ce, now())


def bulletin_link(html, base=ONS):
    soup = BeautifulSoup(html, 'html.parser')
    if 'This release is not yet published' in soup.get_text(' ', strip=True): return None
    for a in soup.find_all('a', href=True):
        url = urljoin(base, a['href']); p = urlparse(url)
        if p.hostname == 'www.ons.gov.uk' and p.path.endswith('/bulletins/consumerpriceinflation/october2026'):
            return url
    return None


def parse_actual(html, received_at, source_url):
    received_at = instant(received_at)
    if received_at < RELEASE: raise ValueError('PRE_RELEASE_ACTUAL_CONTAMINATION')
    p = urlparse(source_url)
    if p.hostname != 'www.ons.gov.uk' or not p.path.endswith('/bulletins/consumerpriceinflation/october2026'):
        raise ValueError('UNTRUSTED_ACTUAL_SOURCE')
    soup=BeautifulSoup(html, 'html.parser'); title=soup.find('h1')
    if not title or 'Consumer price inflation, UK: October 2026' not in title.get_text(' ', strip=True):
        raise ValueError('WRONG_REFERENCE_MONTH_OR_METRIC')
    text = text_of(html)
    if '18 November 2026' not in text or 'This release is not yet published' in text:
        raise ValueError('PUBLICATION_NOT_CONFIRMED')
    patterns = {
        'actual':r'(?:The )?Consumer Prices Index \(CPI\) rose by (\d+(?:\.\d+)?)% in the 12 months to October 2026',
        'core_actual':r'Core CPI \((?:CPI )?excluding energy, food, alcohol,? and tobacco\) rose by (\d+(?:\.\d+)?)% in the 12 months to October 2026'}
    values = {}
    for metric, pattern in patterns.items():
        found = {float(x) for x in re.findall(pattern, text, re.I)}
        if len(found) != 1: raise ValueError('ACTUAL_METRIC_MISSING_OR_CONFLICT:'+metric)
        values[metric]=found.pop()
    return {'event_id':EVENT_ID, 'reference_month':'2026-10', **values,
            'event_time':RELEASE.isoformat(), 'published_at':RELEASE.isoformat(),
            'published_at_basis':'ONS release schedule and bulletin release date; subsecond publication unobserved',
            'received_at':received_at.isoformat(), 'available_at':received_at.isoformat(),
            'source':source_url, 'revision_flag':bool(re.search(r'Correction\s+(?:\d|notice)', text, re.I))}
