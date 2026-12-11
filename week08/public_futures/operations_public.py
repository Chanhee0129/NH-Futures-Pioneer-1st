"""Public operational timeline. Never publish arbitrary broker messages or exception text."""
import json
import sqlite3
from contextlib import closing
from export_public import timestamp, read, digest
from incidents_public import incident
from personal_sync import save

LABELS={
 'ACCOUNT_RECONCILE_FAILED':'계좌 대조 실패','RECONCILIATION_BLOCKED':'주문 대조 차단',
 'EXIT_RECONCILE_FAILED':'청산 대조 실패','ORDER_STATE_RECOVERED':'주문 상태 복구',
 'KALSHI_READ_RETRY':'경제 이벤트 조회 재시도','CANCEL_NOT_SENT':'취소 미전송',
 'ENTRY_REVALIDATION_REQUIRED':'진입 재검증','PRICE_CONFLICT_CHECK':'가격 충돌 점검',
 'SIGNAL_FAILED':'판단 생성 실패','CANDIDATE_SEARCH_FAILED':'후보 탐색 실패',
 'INSUFFICIENT_DATA':'관측 데이터 부족','AUTH_FAILED':'인증 실패','QUOTE_FAILED':'호가 검증 실패',
 'EMERGENCY_STOP':'신규 진입 중단','SERVICE_STAGE':'운영 서비스 단계 변경'}
CHECKS={'QUOTE_TRADE_DATE_UNVERIFIED':'호가 영업일 미확인','STALE_EXCHANGE_QUOTE':'호가 시각 지연',
 'SPREAD_OVER_FOUR_TICKS':'호가 스프레드 한도 초과','TRANSPORT_SPEC_AND_LIFECYCLE_UNVERIFIED':'주문 경로 검증 미완료',
 'SESSION_CLOSED_AUTO_RECHECK_0815':'정기 거래 중단 · 재점검 예정','QUOTE_CLOCK_UNVERIFIED':'호가 시각 미확인'}
TARGETS={'token':'NH 인증','deposit':'예탁 조회','open-interest':'미결제약정 조회','order-history':'체결 조회',
         'bid-price':'호가 조회','price':'가격 조회','order':'주문 응답','orderable-quantity':'수량 조회'}

def event(at,kind,label,reason='',asset=None):
    stamp=timestamp(at)
    return dict(at=stamp,date=stamp[:10],asset=asset if isinstance(asset,str) and asset.isascii() and asset.isalnum() and len(asset)<=12 else None,kind=kind,label=label,reason=reason)

def audit(source,state,start):
    path=source/'private/transport_audit.sqlite3'
    if not path.exists():return []
    cache=state/('public-audit-'+digest(str(source))[:12]+'.json')
    cursor=read(cache,dict(seq=0,events=[],pending={}))
    db=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=2)
    with closing(db):
        end=db.execute('SELECT max(seq) FROM audit').fetchone()[0] or 0
        if end<cursor['seq']:cursor['seq']=0
        for at,phase,raw in db.execute("""SELECT at,phase,body FROM audit WHERE seq>? AND seq<=?
          AND phase IN ('HTTP_RESPONSE','READ_RESPONSE','READ_EXCEPTION','HTTP_EXCEPTION','READ_RETRY','QUOTE_CLOCK_REJECTED') ORDER BY seq""",(cursor['seq'],end)):
            if timestamp(at)[:10]<start:continue
            b=json.loads(raw);resp=b.get('response')
            target=TARGETS.get(str(b.get('path','')).split('/')[-1],'NH 조회')
            code=b.get('http_status')
            if phase=='QUOTE_CLOCK_REJECTED':
                target='호가 시각 검증';msg='시각 검증 불충족'
            elif phase=='READ_RETRY':
                cursor['events'].append(event(at,'NH_RETRY',target,'재시도'));continue
            elif phase.endswith('EXCEPTION'):msg='통신 예외 · 원인 미확인'
            elif type(code)==int and 100<=code<=599 and code!=200:msg=f'HTTP {code} 응답'
            elif b.get('json_error') or isinstance(resp,dict) and resp.get('errorCode'):msg='API 응답 오류'
            else:
                if code==200 and cursor['pending'].pop(target,None):
                    cursor['events'].append(event(at,'NH_RECOVERED',target,'후속 정상 응답 확인'))
                continue
            cursor['pending'][target]=True
            cursor['events'].append(event(at,'NH_EXCEPTION',target,msg))
    cursor['seq']=end
    save(cache,cursor)
    return cursor['events']

def checkpoints(source,events,start):
    last=None
    for e in events:
        if timestamp(e['at'])[:10]<start or e['kind']!='PREFLIGHT':continue
        b=e['body']; flags=b.get('blockers',[])
        key=(timestamp(e['at'])[:10],sorted(flags),b.get('status'))
        if key==last:continue
        last=key
        if not flags and b.get('status')=='DEMO_CONDITIONAL_READY':
            yield event(e['at'],'PREFLIGHT_READY','사전 검증 통과','NH 모의계좌 · 조건부 실행 가능')
        for flag in flags:
            asset,_,code=str(flag).rpartition(':')
            kind='SESSION_CLOSED' if code.startswith('SESSION_CLOSED') else 'CHECK_BLOCK'
            yield event(e['at'],kind,'사전 점검',CHECKS.get(code,'검증 조건 미충족'),asset)
    root=source.parents[1]
    for file in [root/'SELECTION_FREEZE.json',root/'RECOVERY_FREEZE.json',*root.glob('*/SELECTION_FREEZE.json')]:
        record=read(file,{})
        if not record.get('frozen_at') or timestamp(record['frozen_at'])[:10]<start:continue
        if record.get('state')=='REJECTED_NO_ELIGIBLE_RELATION':
            for asset,v in record.get('products',{}).items():
                if v.get('reason')=='K_BELOW_10' and type(v.get('candidate_count'))==int:
                    yield event(record['frozen_at'],'SEARCH_EMPTY','체결가 후보 탐색',f"후보 {v['candidate_count']}개 · 최소 기준 미달",asset)
        elif record.get('state')=='REJECTED_K_BELOW_10_AFTER_RAW_RECONCILIATION':
            yield event(record['frozen_at'],'SEARCH_EMPTY','원본 데이터 재대조','후보 수 기준 미달')

def additional_incidents(events):
    groups={}
    for e in events:
        k=e['kind']
        if k not in {'SEARCH_EMPTY','CHECK_BLOCK','NH_EXCEPTION','AUTH_FAILED','QUOTE_FAILED','ACCOUNT_RECONCILE_FAILED',
                     'EXIT_RECONCILE_FAILED','RECONCILIATION_BLOCKED','CANDIDATE_SEARCH_FAILED','INSUFFICIENT_DATA',
                     'REJECTED','ORDER_NOT_SENT','CANCEL_NOT_SENT'}:continue
        key=(e['date'],e['asset'],k,e['label'],e['reason'])
        groups.setdefault(key,[]).append(e)
    for key,rows in groups.items():
        date,asset,k,label,why=key
        recovery={'CHECK_BLOCK':'PREFLIGHT_READY','NH_EXCEPTION':'NH_RECOVERED'}.get(k)
        ok=next((e for e in events if e['at']>rows[-1]['at'] and
                 ((e['kind']==recovery and (k!='NH_EXCEPTION' or e['label']==label)) or
                  (label=='호가 시각 검증' and e['kind']=='PREFLIGHT_READY'))),None)
        status='후속 정상 확인' if ok else '후속 상태 미확인'
        if k=='SEARCH_EMPTY':status='체결가 방식 미선정'
        yield incident(str(key),date,rows[0]['at'],'NH' if k in ('NH_EXCEPTION','AUTH_FAILED') else 'INTERNAL',
                       label,'DATA_INTEGRITY' if k in ('SEARCH_EMPTY','CHECK_BLOCK','INSUFFICIENT_DATA') else 'UNKNOWN',
                       why or label,'해당 조건 미충족 · 주문 영향은 체결 내역 참조',
                       ok['at'][:19].replace('T',' ')+' KST · '+ok['label'] if ok else '조치 기록 미확인',
                       status,asset,count=len(rows),last_at=rows[-1]['at'])
