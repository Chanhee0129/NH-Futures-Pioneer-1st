"""Read-only incident summaries from allowlisted public events and saved audits."""
import hashlib
from pathlib import Path
import json

HERE=Path(__file__).resolve().parent

def incident(key, date, at, system, target, category, title, impact, resolution='해결 방법 미확인', status='후속 상태 미확인', asset=None, scope='OPERATIONS', count=1, last_at=None):
    return dict(id='I-'+hashlib.sha256(key.encode()).hexdigest()[:16],date=date,at=at,last_at=last_at or at,system=system,target=target,category=category,title=title,impact=impact,resolution=resolution,status=status,asset=asset,scope=scope,count=count)

def transport_incidents(source):
    """Read a stable copy of saved transport evidence, never call an API."""
    import sqlite3, tempfile
    from contextlib import closing
    from export_public import timestamp
    db=source/'private/transport_audit.sqlite3'
    if not db.exists():return []
    paths=[db,Path(str(db)+'-wal')]
    for _ in range(5):
        before={p.name:p.read_bytes() for p in paths if p.exists()}
        after={p.name:p.read_bytes() for p in paths if p.exists()}
        if before==after:break
    else:raise ValueError('Transport audit changed during read')
    with tempfile.TemporaryDirectory(prefix='semantic-audit-') as temp:
        for name,blob in before.items():(Path(temp)/name).write_bytes(blob)
        with closing(sqlite3.connect((Path(temp)/db.name).as_uri()+'?mode=ro',uri=True)) as con:
            if con.execute('PRAGMA quick_check').fetchone()[0]!='ok':raise ValueError('Transport audit integrity error')
            rows=con.execute("SELECT at,phase,body FROM audit WHERE phase IN ('HTTP_RESPONSE','READ_RESPONSE','HTTP_EXCEPTION','READ_EXCEPTION') ORDER BY seq").fetchall()
    targets={'/auth-service/v1/token':'NH 인증', '/trade/v1/overseas/order':'NH 주문'}
    for endpoint,title in [('deposit','예탁 조회'),('open-interest','잔고 조회'),('order-history','주문·체결 조회'),('order-error','주문 오류 조회'),('price','가격 조회'),('bid-price','호가 조회'),('orderable-quantity','주문 가능 수량 조회')]:
        targets['/trade/v1/overseas/'+endpoint]='NH '+title
    groups={};success={}
    for at,phase,body in rows:
        at=timestamp(at);day=at[:10]
        if day<'2026-12-07':continue
        b=json.loads(body);target=targets.get(b.get('path'),'NH REST API · 대상 미확인')
        response=b.get('response') if isinstance(b.get('response'),dict) else {}
        status=b.get('http_status')
        if phase.endswith('EXCEPTION'):
            category='NETWORK' if b.get('exception_type') in {'ReadTimeout','ConnectTimeout','ConnectionError','Timeout'} else 'UNKNOWN'
            title='연결·응답 예외 · 원인 미확정' if category=='NETWORK' else 'API 호출 예외 · 원인 미확정'
        elif isinstance(status,int) and status!=200:
            category='API_RESPONSE';title=f'HTTP {status} 응답 · 원인 미확정'
        elif b.get('json_error'):
            category='API_RESPONSE';title='응답 형식 해석 실패 · 원인 미확정'
        elif response.get('errorCode'):
            category='API_RESPONSE';title='API 오류 응답 · 원인 미확정'
        else:
            if status==200:success[(day,target)]=at
            continue
        key=(day,target,category,title)
        groups.setdefault(key,[]).append(at)
    out=[]
    for (day,target,category,title),times in groups.items():
        later=success.get((day,target),'')>times[-1]
        out.append(incident(str((day,target,category,title)),day,times[0],'NH',target,category,title,
            '해당 호출 실패 · 개별 주문·체결에 미친 영향은 미확인',
            '같은 대상의 후속 정상 응답 확인 · 원인 및 조치 미확인' if later else '조치 기록 미확인',
            '후속 응답 정상' if later else '후속 정상 응답 미확인',count=len(times),last_at=times[-1]))
    return out


def build_incidents(payload, previous=None, source=None):
    events=payload['events'];trades=payload['trades'];out=[];groups={}
    for e in events:
        kind=e['kind'];reason=e['reason'];key=None;category='UNKNOWN';system='INTERNAL'
        if kind in {'ORDER_UNKNOWN','ORDER_RECOVERY_UNRESOLVED'}:
            key='order';system='NH';title='주문 접수 미확정';target='주문 실행 · 전송 여부 미확인';impact='자동 재전송 보류 · 진입 지연'
        elif kind=='RECOVERY_ERROR':
            key='recovery:'+reason;target='복구 조회 · 대상 미확인';title='복구 조회 오류';impact='해당 복구 조회 실패 · 체결 영향 미확인'
            if reason=='조회 응답 시간 초과':category='NETWORK';title='응답 시간 초과 · 장애 구간 미확정'
            if reason=='인증 응답 오류 · 인증정보 비공개':category='API_RESPONSE';system='NH';target='NH REST API · 인증 응답';title='HTTP 401 · 원인 미확정'
        elif kind in {'SIGNAL_FAILED','DECISION_RETRY_FAILED','BACKGROUND_FAILED','RECOVERY_AUTH_FAILED','ENTRY_CYCLE_FAILED'}:
            key=kind+':'+reason
            target={'SIGNAL_FAILED':'판단 생성','DECISION_RETRY_FAILED':'판단 수집·재판단','BACKGROUND_FAILED':'운영 지원 작업','RECOVERY_AUTH_FAILED':'복구 인증','ENTRY_CYCLE_FAILED':'진입 처리'}[kind]
            title=target+' 실패 · 원인 미확정';impact='해당 처리 실패 · 후속 거래 영향 미확인'
            if kind=='RECOVERY_AUTH_FAILED':system='NH'
        elif kind in {'ENTRY_BLOCKED','EXIT_BLOCKED'} and reason=='검증 예외 · 상세 원인은 미확인':
            key='validation:'+kind;title='실행 검증 예외';target='내부 실행 검증';impact='해당 실행 시도 중단 · 상세 원인 미확인'
            if e['at'] in {'2026-12-09T08:35:03+09:00','2026-12-09T08:37:37+09:00'} and e['asset']=='MES' and kind=='ENTRY_BLOCKED':
                key='verified-log-defect';category='CODE_DEFECT';title='예외 사유 기록 누락';target='내부 실행 로그';impact='호가 변경에 따른 정상 전송 차단의 구체적 사유가 로그에서 누락됨'
        if not key:continue  # WAIT, freshness gates and no-chase guards are not failures.
        k=(e['date'],e['asset'],key)
        if k not in groups:groups[k]=dict(events=[],category=category,system=system,title=title,target=target,impact=impact)
        groups[k]['events'].append(e)
    for (date,asset,key),g in groups.items():
        rows=sorted(g['events'],key=lambda x:x['at']);resolution='해결 방법 미확인';status='후속 상태 미확인';last=rows[-1]['at']
        if key=='order':
            waived=next((e for e in events if e['date']==date and e['asset']==asset and e['kind']=='ADMIN_UNCERTAINTY_WAIVER' and e['at']>rows[0]['at']),None)
            verified=next((e for e in events if e['date']==date and e['asset']==asset and e['kind']=='ADMIN_POSITION_VERIFIED' and e['at']>rows[0]['at']),None)
            if waived and verified:
                resolution='운영자 예외 승인 후 새 실행의 보유 확인. 원래 주문의 접수 여부는 확정하지 않음';status='운영 재개 · 원접수 미확정';last=verified['at']
        elif g['category']=='CODE_DEFECT':
            resolution='저장된 12월 9일 독립 감사에서 원인 대조. 운영 코드 수정 확인 없음';status='원인 확인 · 로그 개선 미확인'
        elif key.startswith('validation:'):
            filled=next((t for t in trades if t['asset']==asset and ((key.endswith('EXIT_BLOCKED') and t['exit_at'] and t['exit_at']>rows[-1]['at'] and t['exit_at'][:10]==date) or (key.endswith('ENTRY_BLOCKED') and t['entry_at']>rows[-1]['at'] and t['entry_at'][:10]==date))),None)
            if filled:status='후속 체결 확인 · 원인 미확인';resolution='같은 날 후속 실제 체결 확인. 검증 예외의 해결 방법은 미확인'
        out.append(incident(str((date,asset,key)),date,rows[0]['at'],g['system'],g['target'],g['category'],g['title'],g['impact'],resolution,status,asset,count=len(rows),last_at=last))
    # Failed input checks are distinct from an outage of the data provider.
    for date in payload['dates']:
        history=sorted((h for h in payload['history'] if h['date']==date),key=lambda h:h['cutoff'])
        for asset in sorted({d['asset'] for h in history for d in h['decisions']}):
            blocked=[h for h in history if any(d['asset']==asset and d['strategy']=='per_product' and d['action']=='UNDETERMINED' and '필수 관측값 미확인' in d['reason'] for d in h['decisions'])]
            if not blocked:continue
            first=blocked[0];restored=next((h for h in history if h['cutoff']>blocked[-1]['cutoff'] and any(d['asset']==asset and d['strategy']=='per_product' and d['action'] in {'BUY','SELL','WAIT'} for d in h['decisions'])),None)
            out.append(incident(date+asset+'inputs',date,first['cutoff'],'KALSHI','Kalshi 관측 입력 검증','DATA_INTEGRITY','관측 정합성 미충족','필수 입력 검증 실패로 판단 보류. 제공자 API 결함 여부는 미확인','후속 저장 관측으로 재판단' if restored else '복구 판단 기록 미확인','재판단 확인' if restored else '판단 보류',asset,count=len(blocked),last_at=restored['cutoff'] if restored else blocked[-1]['cutoff']))
    notes=json.loads((HERE/'incident_reports.json').read_text(encoding='utf8'))
    for x in notes:
        out.append(incident(x['key'],**{k:v for k,v in x.items() if k!='key'},scope='API_REVIEW'))
    if source:out.extend(transport_incidents(source))
    # Preserve archived operational incidents if an upstream ledger rotates.
    merged={i['id']:i for i in (previous or {}).get('incidents',[])}
    merged.update({i['id']:i for i in out})
    return sorted(merged.values(),key=lambda i:(i['date'],i['at'] or '',i['id']))
