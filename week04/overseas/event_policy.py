"""Product-specific coverage; a working historical API is not a release memo.

No proxy, mirror, challenge bypass or API keys. BLS v1 is the documented public
unregistered endpoint. Values/footnotes are versioned on actual collection; an
observation period is never treated as a publication timestamp or vintage.
"""
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
from urllib.parse import urlsplit
from urllib import request
import ssl
from week04.trading.llm_decision.evidence_builder import download
from week03.run import atomic_json
from .evidence import USMacroCollector, SOURCES


def official_download(url):
    """Validate TLS with the maintained Mozilla CA bundle, never CERT_NONE."""
    import certifi
    from week04.trading.riskcollector.llm import NoRedirect
    p=urlsplit(url)
    if p.scheme!='https' or p.username or p.password:raise ValueError('OFFICIAL_HTTPS_REQUIRED')
    context=ssl.create_default_context(cafile=certifi.where())
    opener=request.build_opener(NoRedirect(),request.HTTPSHandler(context=context))
    with opener.open(request.Request(url,headers={'User-Agent':'NH-Pioneer-Evidence/1.0'}),timeout=15) as r:
        data=r.read(8_000_001)
        if len(data)>8_000_000:raise ValueError('DOCUMENT_TOO_LARGE')
        return data,r.headers.get_content_type()

STATES={'VERIFIED','UNAVAILABLE','STALE','UNVERIFIED','NOT_APPLICABLE'}
POLICIES={
    'US_EQUITY':('FED_PRESS','BLS_INDICATORS','US_RELEASE_CALENDAR'),
    'EUR_GBP':('FED_PRESS','BLS_INDICATORS','ECB_POLICY','BOE_POLICY','US_RELEASE_CALENDAR','EU_RELEASE_CALENDAR','UK_RELEASE_CALENDAR'),
    'EUR_CAD':('FED_PRESS','BLS_INDICATORS','ECB_POLICY','BOC_POLICY','US_RELEASE_CALENDAR','EU_RELEASE_CALENDAR','CA_RELEASE_CALENDAR'),
}
EXTRA_FEEDS={
    'ECB_POLICY':('https://www.ecb.europa.eu/rss/press.html','www.ecb.europa.eu'),
    'BOC_POLICY':('https://www.bankofcanada.ca/content_type/press-releases/feed/','www.bankofcanada.ca'),
}
OFFICIAL_HOSTS={
    'FED_PRESS':{'www.federalreserve.gov'},'BLS_INDICATORS':{'www.bls.gov','api.bls.gov'},
    'ECB_POLICY':{'www.ecb.europa.eu'},'BOC_POLICY':{'www.bankofcanada.ca'},
    'BOE_POLICY':{'www.bankofengland.co.uk'},'US_RELEASE_CALENDAR':{'www.bls.gov','www.bea.gov'},
    'EU_RELEASE_CALENDAR':{'ec.europa.eu'},'CA_RELEASE_CALENDAR':{'www150.statcan.gc.ca'},
    'UK_RELEASE_CALENDAR':{'www.ons.gov.uk'},
}


def assess(profile, records, now):
    if profile not in POLICIES:raise ValueError('UNSUPPORTED_EVENT_POLICY')
    out=[]
    for source in POLICIES[profile]:
        r=next((r for r in records if r['source']==source),None)
        status='UNAVAILABLE';reason='NO_VERIFIED_COLLECTION'
        if r is not None:
            status=r.get('coverage_status','UNVERIFIED')
            reason=r.get('reason','NO_VERIFIED_COLLECTION')
            if status not in STATES:raise ValueError('INVALID_SOURCE_STATUS')
            url=urlsplit(r.get('source_reference',''))
            if url.scheme!='https' or url.hostname not in OFFICIAL_HOSTS[source]:
                status='UNVERIFIED';reason='WRONG_OFFICIAL_SOURCE'
            elif status=='VERIFIED':
                try:
                    seen=datetime.fromisoformat(r['first_seen_at']);published=datetime.fromisoformat(r['published_at'])
                    verified=datetime.fromisoformat(r['verified_at'])
                    if max(seen,published,verified)>now or not r['document_id'] or r['content_version']<1:
                        raise ValueError('FUTURE_OR_INVALID_EVIDENCE')
                    if r['event_type'] not in ('OFFICIAL_RELEASE','VERIFIED_RELEASE_CALENDAR'):
                        raise ValueError('HISTORICAL_SERIES_NOT_RELEASE')
                    if profile not in r['instrument_relevance']:raise ValueError('WRONG_PRODUCT')
                    if not 0<=(now-verified).total_seconds()<=120:status='STALE';reason='COLLECTION_STALE'
                    else:reason='POINT_IN_TIME_VERIFIED'
                except (KeyError,ValueError,TypeError):status='UNVERIFIED';reason='PUBLICATION_OR_RELEVANCE_UNVERIFIED'
            elif status=='NOT_APPLICABLE':
                # No default exemptions. The current release has no approved no-event rule.
                status='UNVERIFIED';reason='NO_APPROVED_SCHEDULE_EXEMPTION_RULE'
        out.append({'source':source,'coverage_status':status,'reason':reason})
    return {'profile':profile,'coverage':'COMPLETE' if all(r['coverage_status']=='VERIFIED' for r in out) else 'INCOMPLETE','sources':out}


def collect_bls_series(destination, *, series='CUUR0000SA0', fetch=download, clock=None):
    if series not in ('CUUR0000SA0','CES0000000001','LNS14000000'):
        raise ValueError('UNSUPPORTED_BLS_SERIES')
    clock=clock or (lambda:datetime.now(timezone.utc))
    path=Path(destination);previous=json.loads(path.read_text()) if path.exists() else []
    url='https://api.bls.gov/publicAPI/v1/timeseries/data/'+series
    try:
        raw,mime=fetch(url);body=json.loads(raw)
        rows=body['Results']['series']
        if body['status']!='REQUEST_SUCCEEDED' or len(rows)!=1 or rows[0]['seriesID']!=series:
            raise ValueError('BLS_API_SCHEMA_OR_STATUS')
        sha=hashlib.sha256(json.dumps(rows,sort_keys=True).encode()).hexdigest()
        old=next((r for r in reversed(previous) if r.get('source_reference')==url),None)
        if old and old['content_hash']==sha:return old
        record={'source':'BLS_INDICATORS','source_reference':url,'document_id':series+':'+sha[:16],
            'published_at':None,'first_seen_at':clock().isoformat(),'verified_at':clock().isoformat(),
            'content_hash':sha,'content_version':old['content_version']+1 if old else 1,
            'event_type':'HISTORICAL_SERIES','instrument_relevance':['US_EQUITY','EUR_GBP','EUR_CAD'],
            'coverage_status':'UNVERIFIED','observation_retrieval_status':'VERIFIED',
            'revision_status':'CHANGED_SINCE_COLLECTION' if old else 'VINTAGE_UNKNOWN',
            'data':rows[0]['data'],'reason':'API_DOES_NOT_ESTABLISH_RELEASE_TIME_OR_VINTAGE'}
        atomic_json(path,previous+[record]);return record
    except Exception as exc:
        return {'source':'BLS_INDICATORS','source_reference':url,'coverage_status':'UNAVAILABLE',
                'http_status':getattr(exc,'code',None),'error_type':type(exc).__name__}


def collector(profile,logger,destination,**kwargs):
    if profile not in POLICIES:raise ValueError('UNSUPPORTED_EVENT_POLICY')
    feeds=list(SOURCES)
    for name in POLICIES[profile]:
        if name in EXTRA_FEEDS:feeds.append((name,*EXTRA_FEEDS[name]))
    kwargs.setdefault('fetch',official_download)
    return USMacroCollector(logger,destination,sources=feeds,asset_id=profile,**kwargs)


def policy_report(profile, feed_collector, now):
    """Detailed feed facts retain PIT IDs; calendar holes remain explicit blockers."""
    records=[]
    evidence=feed_collector.last.evidence if feed_collector.last else []
    for poll in feed_collector.results:
        members=[e for e in evidence if e.source==poll['source']]
        latest=max(members,key=lambda e:e.published_at) if members else None
        records.append({'source':poll['source'],'source_reference': next((u for s,u,h in feed_collector.sources if s==poll['source']),''),
            'coverage_status':('VERIFIED' if latest else 'UNVERIFIED') if poll['status']=='COMPLETE' else
                              ('UNAVAILABLE' if poll['status']=='FAILED' else 'UNVERIFIED'),
            'reason':'NO_RELEASE_IN_MONITORING_WINDOW' if poll['status']=='COMPLETE' and not latest else 'SOURCE_REQUIRES_VERIFICATION',
            'document_id':latest.evidence_id if latest else None,
            'published_at':latest.published_at.isoformat() if latest else None,
            'first_seen_at':latest.first_seen_at.isoformat() if latest else None,
            'content_version':latest.content_version if latest else None,
            'verified_at':poll['checked_at'],'event_type':'OFFICIAL_RELEASE','instrument_relevance':[profile]})
    return {**assess(profile,records,now),'evidence':records,'feed_results':feed_collector.results}
