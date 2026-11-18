"""Read ONS release-vintage retail workbooks, with bounded public downloads.

Use --fetch --limit 2 for a sample, then --limit 24 after validating the mapping.
Large OGL originals stay in ignored _private/ons_vintages, not Git history.
Dates on the ONS version index are DATE SUPERSEDED, not original publication.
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
from urllib.parse import urljoin, urlparse
from zoneinfo import ZoneInfo
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from bs4 import BeautifulSoup
import requests

ROOT=Path(__file__).resolve().parent
INDEX='https://www.ons.gov.uk/businessindustryandtrade/retailindustry/datasets/retailsalesindexreferencetables/current'
CAP=300*1024*1024
RATE=512*1024
NS={'s':'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}


def read_workbook_sheets(path,names):
    """Extract original cell values using stdlib ZIP/XML; no workbook modification."""
    with ZipFile(path) as z:
        strings=[''.join(t.itertext()) for t in ET.fromstring(z.read('xl/sharedStrings.xml')).findall('s:si',NS)]
        rels={e.attrib['Id']:e.attrib['Target'].lstrip('/') for e in ET.fromstring(z.read('xl/_rels/workbook.xml.rels'))}
        sheets={s.attrib['name']:rels[s.attrib['{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id']] for s in ET.fromstring(z.read('xl/workbook.xml')).findall('s:sheets/s:sheet',NS)}
        output={}
        for name in names:
            target=sheets[name];target=target if target.startswith('xl/') else 'xl/'+target
            cells={}
            for c in ET.fromstring(z.read(target)).findall('s:sheetData/s:row/s:c',NS):
                v=c.find('s:v',NS)
                if v is None: continue
                value=strings[int(v.text)] if c.attrib.get('t')=='s' else v.text
                cells[c.attrib['r']]=value
            output[name]=cells
        props=ET.fromstring(z.read('docProps/core.xml'))
        modified=props.find('{http://purl.org/dc/terms/}modified')
        output['_core_modified_at']=modified.text if modified is not None else None
        return output


def extract_vintage(row):
    path=ROOT/row['local_file']
    sheets=read_workbook_sheets(path,['Cover Sheet','KPSA1','KPSA3'])
    cover=sheets['Cover Sheet']
    ref=datetime.strptime(row['reference_month'],'%Y-%m')
    previous=ref-timedelta(days=1)
    assert ref.strftime('%B %Y') in cover['A3'], 'Workbook month differs from event'
    m=re.search(r'published at (\d)[.:](\d{2})am (\d{1,2} [A-Za-z]+ \d{4})',cover['A5'])
    assert m, 'Missing explicit publication clock on workbook cover'
    issued=datetime.strptime(m[3]+' '+m[1]+':'+m[2],'%d %B %Y %H:%M').replace(tzinfo=ZoneInfo('Europe/London')).astimezone(timezone.utc)
    assert issued.isoformat()==row['release_time_utc']==row['valid_from'], 'Header and archive interval disagree'
    modified=sheets['_core_modified_at']
    modified_before_release=bool(modified and datetime.fromisoformat(modified.replace('Z','+00:00'))<=issued)
    extracted=[]
    for name,metric,identifier in [('KPSA1','RETAIL_VOLUME_YOY','J5EB'),('KPSA3','RETAIL_VOLUME_MOM','J5EC')]:
        cells=sheets[name]
        assert 'including automotive fuel' in cells['B6'].lower()
        assert cells['B8']==identifier
        # Tables below the first table contain revisions, not levels. Locate the
        # first row for each date and keep the exact source cell coordinate.
        def value_at(dt):
            matches=sorted([int(c[1:]) for c,v in cells.items() if c.startswith('A') and v==dt.strftime('%Y %b')])
            assert matches, 'Reference month absent from workbook'
            coord='B'+str(matches[0]);value=float(cells[coord])
            return round(value,1),coord
        actual,cell=value_at(ref);prev,prevcell=value_at(previous)
        extracted.append(dict(event_id=row['event_id'],reference_month=row['reference_month'],metric=metric,actual_value=actual,
            previous_value_at_release=prev,source_url=row['source_url'],source_sha256=row['source_sha256'],source_file=row['local_file'],
            sheet=name,actual_cell=cell,previous_cell=prevcell,cover_period_cell='Cover Sheet!A3',cover_period_text=cover['A3'],
            cover_publication_cell='Cover Sheet!A5',cover_publication_text=cover['A5'],release_datetime_utc=issued.isoformat(),
            publication_clock_source='ONS_WORKBOOK_COVER_AND_VERSION_INDEX_VALID_FROM_AND_CALENDAR',
            valid_from=row['valid_from'],valid_until=row['valid_until'],retrieved_at=row['retrieved_at'],archived=row['archived'],
            workbook_modified_at=modified,workbook_modified_before_release=modified_before_release,
            first_release_verified=bool(row['archived'] and modified_before_release),
            verification_status='OFFICIAL_VERSION_CHAIN_AND_HEADER_VERIFIED' if row['archived'] and modified_before_release else 'DATED_LATEST_DATASET_NOT_ARCHIVED'))
    return extracted


def stamp(): return datetime.now(timezone.utc).isoformat()


def hashfile(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''): h.update(chunk)
    return h.hexdigest()


def index_versions():
    soup=BeautifulSoup((ROOT/'raw/ons/retail_version_index.html').read_bytes(),'html.parser')
    entries=[]
    for tr in soup.find_all('tr'):
        cells=tr.find_all('td')
        if len(cells)!=3: continue
        a=cells[0].find('a',href=True)
        if not a: continue
        dt=datetime.strptime(cells[-1].get_text(' ',strip=True),'%d %B %Y %H:%M').replace(tzinfo=ZoneInfo('Europe/London')).astimezone(timezone.utc)
        entries.append(dict(source_url=urljoin(INDEX,a['href']),valid_until=dt.isoformat(),update_reason=cells[1].get_text(' ',strip=True)))
    entries.sort(key=lambda r:r['valid_until'])
    for i,row in enumerate(entries):
        row['valid_from']=entries[i-1]['valid_until'] if i else None
        row['archived']=True
    latest=next(a for a in soup.find_all('a',href=True) if '/file?uri=' in a['href'] and '/previous/' not in a['href'])
    entries.append(dict(source_url=urljoin(INDEX,latest['href']),valid_from=entries[-1]['valid_until'],valid_until=None,archived=False,update_reason='Latest version; no future supersession yet'))
    with (ROOT/'events_48.csv').open(encoding='utf-8-sig',newline='') as f:
        events=[r for r in csv.DictReader(f) if r['event_type']=='RETAIL_SALES']
    mapped=[]
    for e in events:
        match=[r for r in entries if r['valid_from']==e['release_time_utc']]
        if len(match)!=1:
            raise ValueError('Version interval is ambiguous or absent: '+e['event_id'])
        mapped.append(dict(event_id=e['event_id'],reference_month=e['reference_month'],release_time_utc=e['release_time_utc'],**match[0]))
    assert len(mapped)==24
    return mapped


def download(mapped,limit):
    raw=ROOT/'_private/ons_vintages';raw.mkdir(parents=True,exist_ok=True)
    logpath=ROOT/'ons_dataset_requests.json'
    log=json.loads(logpath.read_text(encoding='utf-8'))
    total=sum(r.get('response_bytes',0) for r in log)
    s=requests.Session();s.trust_env=False
    s.headers['User-Agent']='HistoricalONSResearch/1.0 (public release vintages; bounded sequential retrieval)'
    last=0.0
    # First two samples cover early and recent historical editions.
    order=[mapped[0],mapped[-2]]+[r for r in mapped[1:] if r is not mapped[-2]]
    for r in order[:limit]:
        parsed=urlparse(r['source_url'])
        assert parsed.scheme=='https' and parsed.netloc=='www.ons.gov.uk' and parsed.path=='/file'
        path=raw/(r['reference_month']+'.xlsx')
        if path.exists(): continue
        if total+15*1024*1024>CAP: break
        time.sleep(max(0,4.5-(time.monotonic()-last)))
        last=time.monotonic(); entry=dict(url=r['source_url'],retrieved_at=stamp(),event_id=r['event_id'],attempts=1)
        size=0
        try:
            with s.get(r['source_url'],stream=True,timeout=(8,30)) as response:
                entry['http_status']=response.status_code
                if response.status_code==200:
                    temp=path.with_suffix('.part')
                    with temp.open('wb') as f:
                        for chunk in response.iter_content(65536):
                            if not chunk: continue
                            size+=len(chunk)
                            if size>15*1024*1024 or total+size>CAP or time.monotonic()-last>90:
                                raise ValueError('Download size/time budget exceeded')
                            f.write(chunk)
                            time.sleep(max(0,size/RATE-(time.monotonic()-last)))
                    temp.replace(path)
                    entry.update(file=path.relative_to(ROOT).as_posix(),sha256=hashfile(path))
        except (requests.RequestException,ValueError) as exc:
            entry['error']=type(exc).__name__
        entry.update(response_bytes=size,elapsed_seconds=round(time.monotonic()-last,3))
        total+=size;log.append(entry)
        logpath.write_text(json.dumps(log,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps({k:entry[k] for k in ('event_id','http_status','response_bytes') if k in entry}),flush=True)
        if entry.get('http_status')==429 or 'error' in entry:break
    s.close()


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--fetch',action='store_true');ap.add_argument('--limit',type=int,default=2)
    args=ap.parse_args();assert 1<=args.limit<=24
    mapped=index_versions()
    if args.fetch:download(mapped,args.limit)
    log=json.loads((ROOT/'ons_dataset_requests.json').read_text(encoding='utf-8'))
    byfile={r.get('file'):r for r in log if r.get('file')}
    for row in mapped:
        path=ROOT/'_private/ons_vintages'/(row['reference_month']+'.xlsx')
        row['local_file']=path.relative_to(ROOT).as_posix()
        row['download_status']='DOWNLOADED' if path.exists() else 'NOT_FETCHED'
        row['source_sha256']=hashfile(path) if path.exists() else None
        row['retrieved_at']=byfile.get(row['local_file'],{}).get('retrieved_at')
        if path.exists():
            logged=byfile.get(row['local_file'],{})
            if logged.get('url')!=row['source_url'] or logged.get('sha256')!=row['source_sha256'] or logged.get('http_status')!=200:
                raise ValueError('Cached workbook provenance differs from current index; retain it and fetch the newly indexed version separately')
    (ROOT/'ons_dataset_vintages.json').write_text(json.dumps(mapped,ensure_ascii=False,indent=2),encoding='utf-8')
    extracted=[]
    for row in mapped:
        if row['download_status']=='DOWNLOADED': extracted.extend(extract_vintage(row))
    (ROOT/'ons_dataset_cells.json').write_text(json.dumps(extracted,ensure_ascii=False,indent=2),encoding='utf-8')
    print('Mapped24, downloaded',sum(r['download_status']=='DOWNLOADED' for r in mapped))


if __name__=='__main__':main()
