"""Historical read model only: no strategy execution, inference, broker or LLM calls."""
import copy
import hashlib
from datetime import datetime
from export_public import HERE, ASSETS, ACTIONS, STRATEGIES, read, digest, timestamp, integer, enum

REASONS = {
    'VOTE_SUM':'확인된 관계별 표의 합계', 'ZERO_OR_TIE':'변화 없음 또는 매수·매도 표 상쇄',
    'NO_SELECTED_RELATION':'이 전략에서 해당 상품의 선정 관계 없음',
    'INPUT_UNAVAILABLE':'필수 관측값 미확인으로 판단 보류',
    'MAPPING_UNVERIFIED':'상품 연결 검증 미완료', 'ZERO_PREVIOUS_UNDEFINED':'이전 기준값이 0으로 계산 불가',
    'ALL_SELECTED_RELATIONS_ENDED':'선정 관계 종료 · 대체 선정 없음',
    'PRIOR_POSITION_OR_UNRESOLVED_ORDER':'기존 포지션 또는 미확정 주문으로 신규 진입 차단',
    'PRODUCT_PREFLIGHT_NOT_READY':'상품별 사전 검증 미완료',
    'FRESH_DECISION_AFTER_EXIT_REQUIRED':'기존 포지션 청산 후 새 판단 필요',
    'UNRESOLVED_ORDER':'미확정 주문 대조 중',
    'QUOTE_CHANGED_BEFORE_TRANSMIT_NO_CHASE':'송신 직전 호가 변경 · 추격 없이 전송 차단',
    'LEGACY_NO_TRANSPORT_EVIDENCE':'원래 전송 증빙 부재 · 미접수라고 단정하지 않음',
    'USER_EXPLICITLY_ACCEPTED_UNRESOLVED_LEGACY_NO_NONACCEPTANCE_CLAIM':'운영자 예외 승인 · 원래 접수 여부는 미확정 유지',
    'USER_CONDITIONAL_ZT_ADDITION_TO_MES':'운영자 조건부 시간 예외 승인',
    'USER_REQUEST_0830_EXISTING_EXIT_AND_PARALLEL_STRATEGY':'기존 포지션 청산을 08:30에 수행하도록 운영 일정 변경',
    'RuntimeError':'실행 예외 · 상세 원인은 미확인', 'ValueError':'검증 예외 · 상세 원인은 미확인',
    'ReadTimeout':'조회 응답 시간 초과', 'NH_HTTP_401':'인증 응답 오류 · 인증정보 비공개',
}
STATUS = {
    'VALID':'유효', 'MISSING':'기록 없음', 'CONFLICTING_TIMESTAMP':'동일 시각 관측 충돌',
    'CONFLICTING_TRADE_ID':'관측 식별 충돌', 'STALE_OVER24H':'허용 신선도 초과',
    'REPEATED_TRADE':'이전 관측 반복', 'INCOMPLETE_PAGINATION':'수집 불완전',
    'ENDED_OR_NOT_OPEN':'관측 대상 종료 또는 미개시', 'SIGNAL':'방향 표 확인',
    'WAIT_NO_CHANGE':'변화 없음', 'INPUT_UNAVAILABLE':'필수 입력 미확인',
    'ENDED_EXCLUDED':'종료 관계 제외', 'MAPPING_UNVERIFIED':'상품 연결 미확인',
    'ZERO_PREVIOUS_UNDEFINED':'이전 기준값 0',
}
EXTRA_EVENTS = {
    'SIGNAL_FAILED':'판단 생성 실패',
    'DECISION_RETRY_FAILED':'판단 수집·재판단 실패',
    'BACKGROUND_FAILED':'운영 지원 작업 실패',
    'RECOVERY_AUTH_FAILED':'복구 인증 실패',
    'ENTRY_CYCLE_FAILED':'진입 처리 실패',
    'DECISION_RETRY_RESULT':'재판단 결과', 'DECISION_RETRY_STARTED':'재판단 시작',
    'RECOVERY_ERROR':'복구 중 조회 오류', 'ADMIN_LATEST_SIGNAL':'관리자 실행 전 판단',
    'ADMIN_TIME_EXCEPTION':'관리자 시간 예외', 'ADMIN_ZT_RESULT':'관리자 승인 ZT 실행 결과',
    'ADMIN_POSITION_VERIFIED':'관리자 실행 후 보유 확인', 'EXISTING_EXIT_TIME_AMENDED':'청산 일정 변경',
    'ENTRY_WINDOW_CLOSED':'신규 진입 시간 종료', 'ENTRY_EXCEPTION_PENDING':'시간 예외 승인 대기',
}

def reason(value):
    if not value:return '상세 사유 기록 없음'
    return ' · '.join(REASONS.get(x,'상세 사유 미확인') for x in str(value).split(';'))

def public_id(raw, notes):
    return notes.get(raw,{}).get('id','R-'+hashlib.sha256(str(raw).encode()).hexdigest()[:10])

def build_relation(r, vote, notes, available):
    raw=vote['relation_id'];n=notes.get(raw,{})
    verified=bool(r and available and n and n.get('response_sha256')==digest(r['llm_response']))
    known=r if r and available else {}
    inputs=[]
    for key,label in [('previous','이전 선행 관측'),('current','당시 선행 관측'),('follower_observation','당시 후행 관측')]:
        x=vote.get(key,{})
        inputs.append(dict(label=label,status=STATUS.get(x.get('status'),'미확인'),at=timestamp(x['trade_time']) if x.get('trade_time') else None))
    v=integer(vote['vote']) if vote.get('vote') is not None else None
    return dict(id=public_id(raw,notes),asset=enum(vote['asset'],ASSETS),
        leader=n['leader'] if verified else '선행 주제 미확인',follower=n['follower'] if verified else '후행 주제 미확인',
        summary=n['summary'] if verified else '당시 원응답에 대응하는 검수된 경제 근거 요약이 없습니다.',
        caveat=n['caveat'] if verified else '최신 설명으로 과거 근거를 대체하지 않았습니다.',
        strength=n['strength'] if verified else '미확인',
        statistical_rank=known.get('rank'),global_rank=known.get('global_rank'),product_rank=known.get('product_rank'),
        statistical_sign=vote.get('stat_sign'),mapping_sign=vote.get('mapping_sign'),
        llm_sign=known.get('llm_response',{}).get('sign') if verified else None,
        selected=bool(known.get('per_product_selected')),global_selected=bool(known.get('global_selected')),
        vote=v,status=STATUS.get(vote.get('status'),'미확인'),inputs=inputs,
        statistical_evidence='당시 저장된 통계 순위·부호를 표시합니다. 원시 시계열·상관계수·유의확률은 공개 범위에서 제외했습니다.',
        formation='필수 선행·후행 관측과 상품 연결이 유효해야 표를 계산합니다. LLM 경제 경로의 성립 여부를 자동 검증한 기록은 없습니다.',
        breakdown='관측 충돌·미수집·신선도 초과는 판단 불가, 종료 관계는 제외합니다. 경제 경로의 붕괴 임계값은 미확인입니다.',
        condition_met='입력 검증 통과' if vote.get('status') in ('SIGNAL','WAIT_NO_CHANGE') else STATUS.get(vote.get('status'),'미확인'),
        economic_condition_met='미확인 · 경제 가설 성립·붕괴의 별도 검증 기록 없음',summary_verified=verified)

def snapshot(source,j,kind,notes,ranks,manifest,raw_hash):
    cutoff=timestamp(j['cutoff']);recorded=timestamp(j.get('completed_at') or j['frozen_at'])
    available=(manifest.get('ranks_sha256')==hashlib.sha256((source/'frozen/ranks.json').read_bytes()).hexdigest()
               and timestamp(manifest['frozen_at'])<=cutoff)
    rankmap={r['relation_id']:r for r in ranks}
    relations=[build_relation(rankmap.get(v['relation_id']),v,notes,available) for v in j.get('relations',[])]
    # Observation timestamps must have existed at the decision cutoff, even in retries.
    for r in relations:
        for x in r['inputs']:
            if x['at'] and x['at']>cutoff:raise ValueError('Future observation in archived decision')
    decisions=[dict(asset=enum(d['asset'],ASSETS),strategy=enum(d['strategy'],STRATEGIES),action=enum(d['action'],ACTIONS),
                    votes=integer(d['net']) if d.get('net') is not None else None,reason=reason(d.get('reason')),
                    selected=[public_id(x,notes) for x in d.get('selected',[])],
                    basis_cutoff=timestamp(d.get('signal_cutoff') or (read(source/f"runtime/signals/{j['date']}.json",j)['cutoff'] if d.get('wait_preserved') else j['cutoff'])),
                    preserved=bool(d.get('wait_preserved') or (d.get('initial_frozen') and d.get('signal_cutoff') and timestamp(d['signal_cutoff'])<cutoff))) for d in j['decisions']]
    return dict(id='H-'+raw_hash[:16],source_hash=raw_hash,date=j['date'],kind=kind,cutoff=cutoff,recorded_at=recorded,
                policy_version=str(j['policy_version']) if j.get('policy_version') is not None else '미확인',
                selection_frozen_at=timestamp(manifest['frozen_at']) if available else None,
                relations=relations,decisions=decisions,
                comparison='통계 단독 전략의 해당 운영일 비교 결과는 저장되지 않았습니다. 상품별 2쌍과 전체 2쌍은 모두 LLM 관계 선정 전략입니다.')

def build_history(source,events,notes):
    previous=read(HERE/'archive/history.json',{})
    records=copy.deepcopy(previous.get('history',[]));known={x['source_hash'] for x in records}
    ranks=read(source/'frozen/ranks.json',[]);manifest=read(source/'frozen/manifest.json',{})
    initial_times=set()
    for folder,kind in [('signals','INITIAL'),('signal_attempts','RETRY'),('admin_signals','ADMIN')]:
        for p in sorted((source/'runtime'/folder).rglob('*.json')):
            j=read(p);h=digest(j);key=(j['date'],timestamp(j['cutoff']),timestamp(j.get('completed_at') or j['frozen_at']))
            if kind=='INITIAL':initial_times.add(key)
            if kind=='RETRY' and key in initial_times:continue
            if h not in known:
                records.append(snapshot(source,j,kind,notes,ranks,manifest,h));known.add(h)
            else:
                # Add previously omitted provenance without changing stored judgments.
                old=next(x for x in records if x['source_hash']==h)
                if any('basis_cutoff' not in d for d in old['decisions']):
                    enriched=snapshot(source,j,kind,notes,ranks,manifest,h)
                    for d,fresh in zip(old['decisions'],enriched['decisions']):
                        d.update(basis_cutoff=fresh['basis_cutoff'],preserved=fresh['preserved'])
    records.sort(key=lambda x:(x['date'],x['cutoff'],x['recorded_at'],x['id']))
    reviews=copy.deepcopy(previous.get('reviews',[]));review_ids={r['id'] for r in reviews}
    for p in sorted((source/'runtime/reviews').glob('*.json')):
        j=read(p);rid='V-'+digest(j)[:16]
        if rid in review_ids:continue
        day,asset=p.stem.rsplit('_',1)
        comparisons=[]
        for c in j.get('comparisons',[]):
            comparisons.append(dict(id=public_id(c['relation_id'],notes),leader_sign=enum(c['leader_to_follower_sign'],{'MATCH','CONFLICT','UNKNOWN','UNDETERMINED'}),mapping_sign=enum(c['follower_to_future_sign'],{'MATCH','CONFLICT','UNKNOWN','UNDETERMINED'})))
        reviews.append(dict(id=rid,date=day,asset=enum(asset,ASSETS),requested_at=timestamp(j['at']),completed_at=None,
                            status='COMPLETE' if j.get('parsed') else 'INCOMPLETE',comparisons=comparisons,
                            summary='당시 독립 검토가 설명 부호와 운영 부호를 대조했습니다. 결과는 주문·기존 신호를 변경하지 않았습니다.' if j.get('parsed') else '완성된 독립 LLM 검토 결과가 저장되지 않았습니다.'))
    return records,reviews,previous

def merge_archive(payload,previous):
    """Append observations; source rotation cannot remove already published history."""
    for field,key in [('events',lambda x:(x['at'],x['kind'],x['asset'],x['label'])),('theory',lambda x:(x['date'],x['asset'],x['strategy']))]:
        merged={key(x):x for x in previous.get(field,[])}
        for x in payload[field]:
            k=key(x)
            # Finished historical theoretical records are immutable; open results may complete.
            if field=='theory' and k in merged and merged[k]['closed'] and merged[k]!=x:raise ValueError('Historical theory changed; retained archive requires review')
            merged[k]=x
        payload[field]=sorted(merged.values(),key=lambda x:x.get('at',x.get('date','')))
    trades={t['id']:t for t in previous.get('trades',[])}
    for t in payload['trades']:
        old=trades.get(t['id'])
        if old:
            for f in ['asset','contract','direction','quantity','entry_at','entry_price']:
                if old[f]!=t[f]:raise ValueError('Historical entry changed; retained archive requires review')
            for f in ['exit_at','exit_price','gross_usd','fees_usd','net_usd']:
                if old[f] is not None and old[f]!=t[f]:raise ValueError('Historical execution changed; retained archive requires review')
        trades[t['id']]=t
    payload['trades']=list(trades.values())
    old_days={d['date']:d for d in previous.get('days',[])}
    for d in payload['days']:old_days.setdefault(d['date'],d)
    payload['days']=sorted(old_days.values(),key=lambda x:x['date'])
    payload['dates']=sorted(set(payload['dates'])|set(old_days)|{x['date'] for x in payload['history']}|{x['date'] for x in payload['events']})
    payload['dates']=[d for d in payload['dates'] if d>='2026-12-07']
    return payload

def save_archive(payload):
    target=HERE/'archive/history.json';target.parent.mkdir(exist_ok=True)
    temp=target.with_suffix('.tmp')
    import json
    temp.write_text(json.dumps(payload,ensure_ascii=False,sort_keys=True,indent=2)+'\n',encoding='utf-8');temp.replace(target)
