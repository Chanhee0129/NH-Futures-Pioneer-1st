"""Publish stored exploration topology only. Never run discovery, models or orders."""
import copy
import csv
import hashlib
import os
import re
from pathlib import Path
from export_public import HERE, read, timestamp, digest

FAMILIES = {
    'CPI_MOM':'물가 · 월간', 'CPI_YOY':'물가 · 연간',
    'CORE_CPI_MOM':'근원 물가 · 월간', 'CORE_CPI_YOY':'근원 물가 · 연간',
    'FED_DECISION':'통화정책 결정', 'FED_LEVEL':'정책금리 수준',
    'FED_ANNUAL_HIKE_COUNT':'연간 긴축 횟수', 'FED_ANNUAL_LEVEL':'연간 정책금리',
    'FED_ANNUAL_CUT_COUNT':'연간 완화 횟수', 'RECESSION':'경기침체',
    'UNEMPLOYMENT':'실업', 'PAYROLLS':'고용', 'GDP_QUARTER':'성장 · 분기',
    'GDP_YEAR':'성장 · 연간', 'OIL_PRODUCTION':'원유 생산',
}
SCREEN_STATUS={'OK':'PASS','INSUFFICIENT_LEVEL_RUN':'INSUFFICIENT_HISTORY','CONSTANT':'CONSTANT'}

def node_id(contract_id):
    # Contract-level identity, NOT family/event-title similarity or a shared meeting.
    return 'E-'+hashlib.sha256(('kalshi:market:'+contract_id).encode()).hexdigest()[:16]

def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def optional_integer(value):return int(value) if value is not None and value!='' else None
def rows(path):
    with path.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))

def matching_research(research,source,manifest):
    expected=next((x['sha256'] for x in manifest.get('files',[]) if x['destination']=='FROZEN_TOP_K.csv'),None)
    required=['FROZEN_TOP_K.csv','ALL_CANDIDATES.csv','GRANGER_RESULTS.csv','ADF_RESULTS.csv','MARKET_AUDIT.csv','protocol.json','outputs/CANDIDATE_SUMMARY.json']
    return bool(expected and all((research/f).is_file() for f in required)
                and (source/'frozen/FROZEN_TOP_K.csv').is_file()
                and sha(research/'FROZEN_TOP_K.csv')==expected==sha(source/'frozen/FROZEN_TOP_K.csv'))

def build_network(source,notes):
    ranks=read(source/'frozen/ranks.json',[]);manifest=read(source/'frozen/manifest.json',{})
    if not ranks:return None
    ranks_hash=sha(source/'frozen/ranks.json')
    if ranks_hash!=manifest.get('ranks_sha256'):raise ValueError('Unverified frozen graph ranks')
    frozen=timestamp(manifest['frozen_at'])
    cfg=read(HERE/'private/source_config.json',{})
    research=Path(os.environ.get('FAG_RESEARCH_GRAPH_DIR') or cfg.get('research_graph','__optional_research_graph__'))
    nodes={};relations=[];evidence=[dict(name='operational_frozen_ranks',sha256=ranks_hash)]
    def event(raw,family,role=None,screen='NOT_RECORDED'):
        k=node_id(raw)
        family=family if family in FAMILIES else 'UNCONFIRMED'
        if k not in nodes:nodes[k]=dict(id=k,kind='EVENT',family=family,label=FAMILIES.get(family,'경제 이벤트 · 주제 미확인'),roles=[],screening=screen)
        if role and role not in nodes[k]['roles']:nodes[k]['roles'].append(role)
        if screen!='NOT_RECORDED':nodes[k]['screening']=screen
        return k
    for r in ranks:
        asset=str(r['asset'])
        if not re.fullmatch(r'[A-Z][A-Z0-9]{0,9}',asset):raise ValueError('Unverified graph product identifier')
        n=notes.get(r['relation_id'],{})
        rid=n.get('id','R-'+hashlib.sha256(str(r['relation_id']).encode()).hexdigest()[:10])
        leader=event(r['leader'],r.get('leader_family'),'LEADER')
        follower=event(r['follower'],r.get('follower_family'),'FOLLOWER')
        future='F-'+asset
        nodes[future]=dict(id=future,kind='FUTURE',family='FUTURES',label=asset,roles=['FUTURES'],screening='NOT_APPLICABLE')
        selected=bool(r.get('per_product_selected'))
        state='SELECTED' if selected else 'RANK_EXCLUDED' if r.get('product_rank') is not None else 'VALID_CANDIDATE'
        relations.append(dict(id=rid,asset=asset,leader_id=leader,follower_id=follower,future_id=future,
            statistical_sign=int(r['co_movement']),mapping_sign=int(r['mapping_sign']),lag=int(r['lag']),
            valid=r.get('status')=='OK',selection=state,global_selected=bool(r.get('global_selected')),
            statistical_rank=optional_integer(r.get('rank')),product_rank=optional_integer(r.get('product_rank')),global_rank=optional_integer(r.get('global_rank')),llm_score=optional_integer(r.get('score')),
            selection_reason=('저장된 LLM 경제적 강도 점수 우선, 통계 순위로 동률 정렬한 상품별 상위 2개에 포함.' if selected else '통계 계산 성공 후보이지만 LLM 경제적 강도 점수·통계 순위 정렬에서 상품별 상위 2개 밖. 최종 순표에 미포함.'),
            tests=[]))
    counts=dict(metadata_screened=None,precheck_pass=None,stationarity_tested=None,stationarity_pass=None,
                planned_pairs=None,tested_pairs=None,lag_tests=None,lag_success=None)
    scope='FROZEN_ONLY';start=None;end=None
    # The optional upstream files must be linked byte-for-byte to the operational freeze.
    if research.is_dir() and matching_research(research,source,manifest):
        paths={n:research/n for n in ['FROZEN_TOP_K.csv','ALL_CANDIDATES.csv','GRANGER_RESULTS.csv','ADF_RESULTS.csv','MARKET_AUDIT.csv','protocol.json','outputs/CANDIDATE_SUMMARY.json']}
        before={n:sha(p) for n,p in paths.items()}
        frozen_top=next((x['sha256'] for x in manifest.get('files',[]) if x['destination']=='FROZEN_TOP_K.csv'),None)
        if not frozen_top or before['FROZEN_TOP_K.csv']!=frozen_top or sha(source/'frozen/FROZEN_TOP_K.csv')!=frozen_top:
            raise ValueError('Research candidates do not match the operating freeze')
        candidates=rows(paths['ALL_CANDIDATES.csv']);tests=rows(paths['GRANGER_RESULTS.csv'])
        key=lambda r:(r['leader'],r['follower'],int(r['lag']))
        if {key(r) for r in candidates}!={key(r) for r in ranks}:
            raise ValueError('Research candidate coverage changed; review required')
        summary=read(paths['outputs/CANDIDATE_SUMMARY.json'])
        if summary.get('top_k_sha256')!=frozen_top:raise ValueError('Research summary freeze mismatch')
        pair_tests={}
        for t in tests:pair_tests.setdefault((t['leader'],t['follower']),[]).append(t)
        if set(pair_tests)!={(r['leader'],r['follower']) for r in ranks}:raise ValueError('Unmapped research pair; do not fabricate Futures edges')
        for r,out in zip(ranks,relations):
            ts=pair_tests[(r['leader'],r['follower'])]
            chosen=next((x for x in ts if int(x['lag'])==out['lag']),None)
            if not chosen or chosen['status']!='OK' or int(chosen['co_movement'])!=out['statistical_sign']:
                raise ValueError('Stored statistical test disagrees with frozen relationship')
            out['tests']=[dict(lag=int(t['lag']),status='OK' if t['status']=='OK' else 'INSUFFICIENT_OBSERVATIONS' if t['status']=='TOO_FEW_OBSERVATIONS' else 'FAILED',retained=int(t['lag'])==out['lag']) for t in sorted(ts,key=lambda x:int(x['lag']))]
        audit=rows(paths['MARKET_AUDIT.csv']);audit_map={a['ticker']:a for a in audit}
        adf=rows(paths['ADF_RESULTS.csv'])
        for a in adf:
            m=audit_map.get(a['ticker'])
            if not m or m['L0']!='True':raise ValueError('Precheck/ADF source mismatch')
            event(a['ticker'],m['family'],screen=SCREEN_STATUS.get(a['status'],'FAILED'))
        counts=dict(metadata_screened=len(audit),precheck_pass=sum(a['L0']=='True' for a in audit),
                    stationarity_tested=len(adf),stationarity_pass=sum(a['status']=='OK' for a in adf),
                    planned_pairs=int(summary['planned_directional_relationships']),tested_pairs=len(pair_tests),
                    lag_tests=len(tests),lag_success=sum(t['status']=='OK' for t in tests))
        assert counts['stationarity_tested']==int(summary['L0']) and counts['stationarity_pass']==int(summary['adf_pass'])
        assert counts['lag_tests']==int(summary['lag_tests']) and counts['lag_success']==int(summary['successful_F_tests'])
        protocol=read(paths['protocol.json']);start=protocol['training_start'];end=protocol['training_end']
        assert end<frozen[:10]
        if before!={n:sha(p) for n,p in paths.items()}:raise ValueError('Research sources changed while reading')
        evidence.extend(dict(name=n.replace('outputs/',''),sha256=h) for n,h in before.items())
        scope='LINKED_RESEARCH'
    for n in nodes.values():n['roles'].sort()
    return dict(id='N-'+ranks_hash[:16],ranks_hash=ranks_hash,frozen_at=frozen,scope=scope,
        training_start=start,training_end=end,counts=counts,nodes=sorted(nodes.values(),key=lambda n:n['id']),relations=relations,evidence=evidence,
        identity_basis='원본 시장 계약 식별자의 SHA-256 기반 공개 ID. 같은 계약만 통합하고 제목·경제 주제·같은 회의라는 이유로 합치지 않습니다.',
        scope_note='운영 전에 동결한 후보군을 날짜별로 재사용했습니다. 매일 새로 탐색한 결과가 아닙니다. 유효 후보는 통계 계산 성공을 뜻하며 통계적 유의성·인과관계 검증을 뜻하지 않습니다. 사전 검사 제외 이벤트에는 실제 검정하지 않은 연결을 만들지 않습니다.')

def attach_networks(source,notes,history,previous):
    networks=copy.deepcopy(previous.get('networks',[]));fresh=build_network(source,notes)
    if fresh:
        old=next((x for x in networks if x['id']==fresh['id']),None)
        if old and old['scope']=='LINKED_RESEARCH':
            if fresh['scope']=='LINKED_RESEARCH' and old!=fresh:raise ValueError('Archived research network changed')
            fresh=old
        elif old:networks[networks.index(old)]=fresh
        else:networks.append(fresh)
    for h in history:
        h.setdefault('network_id',None)
        if fresh and h['selection_frozen_at']==fresh['frozen_at'] and fresh['frozen_at']<=h['cutoff']:
            # Match saved IDs, ranks and selected flags. A newer candidate set cannot
            # be silently attached to an older decision just because dates match.
            lookup={r['id']:r for r in fresh['relations']}
            match=set(lookup)=={r['id'] for r in h['relations']} and all(
                r['statistical_rank']==lookup[r['id']]['statistical_rank'] and
                r['product_rank']==lookup[r['id']]['product_rank'] and
                r['statistical_sign']==lookup[r['id']]['statistical_sign'] and
                r['mapping_sign']==lookup[r['id']]['mapping_sign'] and
                r['selected']==(lookup[r['id']]['selection']=='SELECTED') for r in h['relations'])
            if match:
                if h['network_id'] and h['network_id']!=fresh['id']:raise ValueError('Past network link changed')
                h['network_id']=fresh['id']
    return networks
