"""Audited factual extraction from retrieved public article bodies and JSON-LD times.

Each rule asserts an exact source anchor. Own bank forecasts are never substituted
for mkt/consensus. These records prove a dated published expectation, not the last
survey update immediately before t=0 or real-time information delivery latency.
"""
import csv,json,re,hashlib
from pathlib import Path
from datetime import datetime
from .recover_consensus import ROOT,RAW,read_csv,base_row,dt

# article index, target override, metric, value, forecast definition, source anchor
RULES=[
 (1,None,'CPI_HEADLINE_YOY','3.0','MNI_ANALYST_PREVIEW_COMPOSITE','Headline CPI is expected to remain around 3.0%'),
 (1,None,'CPI_CORE_YOY','3.6','MNI_ANALYST_PREVIEW_COMPOSITE','according to the previews we have read to 3.6%'),
 (2,None,'CPI_HEADLINE_YOY','2.62','MNI_MEDIAN','MNI median looks for a potential downside surprise here (2.62%Y/Y)'),
 (2,None,'CPI_HEADLINE_YOY','2.7','BLOOMBERG_CONSENSUS_REPORTED_BY_MNI','Bloomberg consensus is broadly in line with the Bank’s forecast at 2.7%'),
 (5,None,'CPI_HEADLINE_YOY','4.0','MNI_MEDIAN','median of the previews that we have read look for a 4.0%Y/Y headline print'),
 (6,None,'CPI_HEADLINE_YOY','3.5','UNATTRIBUTED_ECONOMISTS_EXPECTATION','Economists forecast inflation to ease to 3.5 percent'),
 (7,None,'RETAIL_VOLUME_MOM','-0.2','BLOOMBERG_CONSENSUS_REPORTED_BY_MNI','Bloomberg consensus sees the including fuels measure at -0.2% M/M'),
 (7,None,'RETAIL_VOLUME_YOY','1.4','BLOOMBERG_CONSENSUS_REPORTED_BY_MNI','consensus at 1.4% inc. fuels'),
 (8,None,'CPI_HEADLINE_YOY','3.5','MNI_MEDIAN','November print is expected a tenth above the BOE’s forecast at 3.5%Y/Y'),
 (10,None,'RETAIL_VOLUME_MOM','0.0','BLOOMBERG_CONSENSUS_REPORTED_BY_MNI','Bloomberg consensus looks for a flat M/M print on both the inc and ex-fuels measures'),
 (11,None,'CPI_HEADLINE_YOY','3.0','MARKET_CONSENSUS_QUOTED_BY_TD','Jan (Mkt: 3.0%, BoE: 2.9%)'),
 (11,None,'CPI_CORE_YOY','3.0','MARKET_CONSENSUS_QUOTED_BY_TD','core inflation unchanged at 3.2% y/y (Mkt: 3.0%)'),
 (12,None,'RETAIL_VOLUME_MOM','0.2','MARKET_CONSENSUS_QUOTED_BY_TD','retail sales growth to slow to 0.1% m/m (mkt: 0.2%; prior: 0.4%) in January'),
 (13,None,'CPI_HEADLINE_YOY','3.0','MNI_MEDIAN','remain at the 3.0%Y/Y level when rounded based on an early analyst consensus'),
 (14,None,'RETAIL_VOLUME_MOM','-0.7','MARKET_CONSENSUS_QUOTED_BY_TD','February (mkt: -0.7; prior: 1.8%)'),
 (16,None,'CPI_HEADLINE_YOY','3.3','MNI_ANALYST_PREVIEW_MAJORITY','Headline CPI is expected by 11/17 analyst previews that we have read to increase to 3.3%Y/Y in March'),
 (17,None,'RETAIL_VOLUME_MOM','0.0','MARKET_CONSENSUS_QUOTED_BY_TD','0.1% m/m rise (mkt: 0.0%) in retail sales volumes in March'),
 (18,None,'CPI_HEADLINE_YOY','3.0','UNATTRIBUTED_ECONOMISTS_EXPECTATION','Consumer price inflation is forecast to ease to 3.0 percent in April'),
 (19,None,'CPI_HEADLINE_YOY','2.7','MARKET_CONSENSUS_QUOTED_BY_TD','June (mkt: 2.7%'),
 (19,None,'CPI_CORE_YOY','2.6','AMBIGUOUS_WITHIN_SOURCE','2.6% y/y (mkt: 2.6%)'),
 (19,None,'CPI_CORE_YOY','2.5','AMBIGUOUS_WITHIN_SOURCE','2.5% y/y, to match current market consensus'),
 (22,None,'CPI_HEADLINE_YOY','2.9','MNI_MEDIAN','MNI median looking for 2.9%'),
 (22,None,'CPI_CORE_YOY','2.52','MNI_MEDIAN','core inflation (2.52% MNI median, 2.52% MNI mean)'),
 (24,None,'CPI_HEADLINE_YOY','2.2','NEWSQUAWK_MARKET_EXPECTATIONS','Y/Y to tick up to 2.2%'),
 (24,None,'CPI_CORE_YOY','3.1','NEWSQUAWK_MARKET_EXPECTATIONS','core figure is seen moderating slightly to 3.1%'),
 (24,'retailsalesgreatbritainoctober2024','RETAIL_VOLUME_MOM','-0.2','NEWSQUAWK_MARKET_CONSENSUS','October’s M/M figure to come in at -0.2%'),
]

def main():
    events={r['event_id']:r for r in read_csv(ROOT/'events_48.csv')}
    logs=json.loads((ROOT/'consensus_article_probe.json').read_text(encoding='utf-8'));rows=[]
    for index,override,metric,value,kind,anchor in RULES:
        log=logs[index];assert log.get('http_status')==200
        text=(RAW/f'article_{index:02d}.txt').read_text(encoding='utf-8')
        assert anchor in text,(index,anchor)
        metadata=log['publication_metadata'][0];published=metadata['datePublished'];modified=metadata['dateModified']
        event=events[override or log['event_id']];release=dt(event['release_time_utc'])
        assert 0<(release-dt(published)).total_seconds()<14*86400,(index,event['event_id'])
        pre=dt(modified)<release
        definition=kind not in ('UNATTRIBUTED_ECONOMISTS_EXPECTATION','AMBIGUOUS_WITHIN_SOURCE')
        source=('MNI_PUBLIC_PREVIEW' if 'mnimarkets' in log['url'] else 'NEWSQUAWK_PREVIEW' if 'newsquawk' in log['url'] else 'FXSTREET_TD_MARKET_EXPECTATION' if 'fxstreet' in log['url'] else 'RTTNEWS_PUBLIC_PREVIEW')
        row=base_row(event,metric,source,log['url'])
        row.update(consensus_value=value,published_at=published,modified_at=modified,retrieved_at=log['retrieved_at'],confidence='MEDIUM_PUBLISHER_TIMESTAMPS',verification_status='PRE_RELEASE_CONSENSUS_PUBLISHED' if pre and definition else 'POST_RELEASE_MODIFICATION' if not pre else 'PRE_RELEASE_EXPECTATION_DEFINITION_UNVERIFIED',pre_release_verified=pre,consensus_definition_verified=definition,forecast_kind=kind,source_hash=log['source_hash'],evidence_file=log['evidence_file'],source_event_date=event['release_date'],failure_reason='' if pre and definition else 'Article modified after release; first version not recovered' if not pre else 'Consensus source definition ambiguous or internally conflicting',notes='Exact country, reference month and metric manually reviewed; numeric source anchor asserted. Publisher datePublished and dateModified checked. No independently archived snapshot; no proof of last update immediately before release. Own TD/BoE forecasts excluded.')
        rows.append(row)
    file=RAW/'newsquawk_april2026_result.md'
    if file.exists():
        text=file.read_text(encoding='utf-8');assert 'Exp. -0.6%' in text and '22 May 2026, 06:20 UTC' in text
        event=events['retailsalesgreatbritainapril2026'];row=base_row(event,'RETAIL_VOLUME_MOM','NEWSQUAWK_POST_RELEASE_ARCHIVE','https://www.newsquawk.com/headlines/uk-retail-sales-mom-apr-mm--13-vs-exp--06-prev-07-low--14-high-05')
        from datetime import timezone
        row.update(consensus_value='-0.6',published_at='2026-05-22T06:20:00+00:00',retrieved_at=datetime.fromtimestamp(file.stat().st_mtime,timezone.utc).isoformat(),confidence='LOW_POST_RELEASE',verification_status='PIT_UNVERIFIED_ARCHIVE',pre_release_verified=False,consensus_definition_verified=True,forecast_kind='NEWSQUAWK_EXPECTATION_AT_RESULT',source_hash=hashlib.sha256(file.read_bytes()).hexdigest(),evidence_file=str(file.relative_to(ROOT)).replace('\\','/'),source_actual_value='-1.3',source_previous_value='0.7',source_consensus_range='-1.4 to 0.5',failure_reason='Retrieved post-release result report; prior forecast snapshot not available',notes='Source says feed headline at 06:00 UTC and article at 06:20 UTC; neither is a pre-release snapshot.')
        rows.append(row)
    (ROOT/'consensus_article_sources.json').write_text(json.dumps(rows,indent=2,ensure_ascii=False),encoding='utf-8')
    print('Extracted',len(rows),'audited article consensus/expectation rows.')

if __name__=='__main__':main()
