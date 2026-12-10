"""Explain saved decisions, never decide or contact an LLM/broker.

Raw provenance is content-addressed under private/. Only the public schema below
is exported. Original decisions and already saved explanations are immutable.
"""
import json
from datetime import datetime
from pathlib import Path
from export_public import HERE, KST, digest, read, timestamp

VERSION = 'rules-3'
LABELS = {'BUY':'매수', 'SELL':'매도', 'WAIT':'관망', 'UNDETERMINED':'판단 불가',
          'INACTIVE':'관계 종료', 'PENDING':'판단 대기'}


def immutable(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if read(path) != value:
            raise ValueError('Immutable explanation/provenance conflict')
        return
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2)+'\n', encoding='utf8')
    temp.replace(path)


def raw_decisions(source, storage):
    out = {}
    for folder in ['signals', 'signal_attempts', 'admin_signals']:
        for p in sorted((source/'runtime'/folder).rglob('*.json')):
            value = read(p)
            key = digest(value)
            immutable(storage/'decisions'/(key+'.json'), value)
            out[key] = value
    return out


def preserve_llm(source, storage):
    """Preserve exact files privately, including original input/output and times."""
    import hashlib
    refs = {}
    for name in ['manifest.json', 'ranks.json', 'LLM_REQUEST_MANIFEST.jsonl',
                 'LLM_RAW_RESPONSES.jsonl', 'LLM_PARSED_RESPONSES.jsonl']:
        p = source/'frozen'/name
        if not p.exists():
            continue
        blob = p.read_bytes(); key = hashlib.sha256(blob).hexdigest()
        target = storage/'frozen'/key/name
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            if target.read_bytes() != blob:
                raise ValueError('Immutable LLM source conflict')
        else:
            temp = target.with_suffix('.tmp');temp.write_bytes(blob);temp.replace(target)
        refs[name] = key
    parsed = source/'frozen/LLM_PARSED_RESPONSES.jsonl'
    evaluations = {}
    if parsed.exists():
        for line in parsed.read_text(encoding='utf8').splitlines():
            row = json.loads(line)
            if row.get('parsed') and row.get('requested_at'):
                evaluations[digest(row['parsed'])] = timestamp(row['requested_at'])
    return refs, evaluations


def explain(h, decision, history, raw, evaluations, ranks, generated_at):
    basis = next((x for x in history if x['date']==h['date'] and x['cutoff']==decision['basis_cutoff']), None) if decision['preserved'] else h
    rows = {r['id']:r for r in (basis or {}).get('relations', [])}
    selected = [rows[k] for k in decision['selected'] if k in rows]
    raw_basis = raw.get((basis or {}).get('source_hash'), {})
    # Source order is identical to build_history's relation order. Match by index
    # only after the entire original decision hash has been verified.
    raw_map = {r['id']:v for r,v in zip((basis or {}).get('relations',[]), raw_basis.get('relations',[]))}
    evidence = []
    for r in selected:
        v = raw_map.get(r['id'], {})
        delta = v.get('leader_delta_pp')
        try:
            from decimal import Decimal
            delta=Decimal(str(delta))
            if not delta.is_finite():delta=None
        except Exception:delta=None
        trend = 'UNKNOWN'
        if r['vote'] is not None and r['status'] in {'방향 표 확인','변화 없음'} and delta is not None:
            trend = 'UP' if delta>0 else 'DOWN' if delta<0 else 'FLAT'
        rank = ranks.get(v.get('relation_id'), {})
        evaluated = evaluations.get(digest(rank['llm_response'])) if rank.get('llm_response') else None
        # Never associate a post-cutoff LLM evaluation with an earlier decision.
        if evaluated and evaluated>h['cutoff']:
            evaluated = None
        evidence.append(dict(relation=r['id'], trend=trend, vote=r['vote'], status=r['status'],
                             statistical_sign=r['statistical_sign'], mapping_sign=r['mapping_sign'],
                             llm_sign=r['llm_sign'], evaluated_at=evaluated))
    premises = [r['summary'] for r in selected if r['summary_verified']]
    text = ('사전 경제적 관계 평가: '+ ' '.join(premises)) if premises else '해당 판단에 대응하는 공개 가능한 경제적 관계 요약은 미확인입니다.'
    if len(premises)<len(decision['selected']) and premises:
        text += ' 일부 선정 관계의 경제적 근거는 미확인입니다.'
    facts = []
    trend_labels = {'UP':'선행 관측 상승','DOWN':'선행 관측 하락','FLAT':'선행 관측 변화 없음','UNKNOWN':'관측 방향 미확인'}
    for r in evidence:
        if r['status']=='종료 관계 제외':
            facts.append(r['relation']+'는 계약 종료로 당일 방향 계산에서 제외했습니다')
        elif r['vote'] is None:
            row=rows[r['relation']]
            missing=', '.join(i['label']+' '+i['status'] for i in row['inputs'] if i['status']!='유효')
            facts.append(r['relation']+'는 '+(missing or r['status'])+'으로 표를 확정하지 못했습니다')
        else:
            signal='매수 +1표' if r['vote']>0 else '매도 -1표' if r['vote']<0 else '0표'
            facts.append(r['relation']+'의 '+trend_labels[r['trend']]+' 상황에서 저장된 통계·상품 연결 부호를 적용한 결과는 '+signal+'입니다')
    if facts:
        text += ' ' + '. '.join(facts)+'.'
    action=decision['action']; votes=decision['votes']; label=LABELS[action]
    if decision['preserved']:
        text += f" {decision['basis_cutoff'][11:19]} KST의 최초 {label} 판단을 유지한 기록입니다."
    elif action in {'BUY','SELL'}:
        text += f" 선정 관계의 표를 동일한 비중으로 합산한 순표 {votes:+d}에 따라 {decision['asset']} {label}로 확정했습니다."
    elif action=='WAIT':
        vs=[r['vote'] for r in evidence]
        why='선정 관계가 없어' if not decision['selected'] else '매수·매도 표가 상쇄되어' if 1 in vs and -1 in vs else '선정 관계에서 방향 표가 발생하지 않아' if vs and all(v==0 for v in vs) else '저장된 판단 사유에 따라'
        text += f" {why} {decision['asset']} 관망으로 기록했습니다."
    else:
        text += f" {decision['asset']} {label}: {decision['reason']}."
    text += ' 이는 전략 신호이며 주문·체결 여부는 실행 기록에서 구분합니다.'
    return dict(id='X-'+digest([h['id'],decision['asset'],decision['strategy'],VERSION])[:16],
                snapshot_id=h['id'], asset=decision['asset'], strategy=decision['strategy'],
                source_hash=h['source_hash'], basis_snapshot_id=basis['id'] if basis else None,
                generated_at=generated_at, generator=VERSION, mode='RULES', text=text,
                action=action, votes=votes, frozen_at=h['selection_frozen_at'], evidence=evidence)


def attach_explanations(payload, previous, source, storage=None):
    storage = storage or HERE/'private/explanations'
    records = {x['id']:x for x in previous.get('explanations',[])}
    preserved = {(x['snapshot_id'], x['asset'], x['strategy']) for x in records.values()}
    raw = raw_decisions(source, storage)
    refs, evaluations = preserve_llm(source, storage)
    ranks = {r['relation_id']:r for r in read(source/'frozen/ranks.json',[])}
    failures = []
    for h in payload['history']:
        for d in h['decisions']:
            if (h['id'], d['asset'], d['strategy']) in preserved:
                continue  # Existing explanations remain immutable across formatter versions.
            key='X-'+digest([h['id'],d['asset'],d['strategy'],VERSION])[:16]
            path=storage/'generated'/(key+'.json')
            try:
                old=read(path)
                if key in records:
                    immutable(path, records[key]);continue
                if old:
                    records[key]=old;continue
                row=explain(h,d,payload['history'],raw,evaluations,ranks,datetime.now(KST).isoformat(timespec='seconds'))
                # Validate generated prose before persisting it; public text is
                # constructed only from the previously allowlisted read model.
                from validate_public import FORBIDDEN
                if FORBIDDEN.search(row['text']):raise ValueError('Sensitive explanation')
                immutable(path,row)
                immutable(storage/'links'/(key+'.json'),dict(snapshot_hash=h['source_hash'],frozen_sources=refs,generated_id=key))
                records[key]=row
            except (ValueError, KeyError, TypeError, OSError):
                failures.append(key)  # Frontend falls back to saved decision.
    payload['explanations']=sorted(records.values(),key=lambda x:x['id'])
    return failures
