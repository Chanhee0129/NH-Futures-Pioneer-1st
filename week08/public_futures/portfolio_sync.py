"""Append verified decisions and fills to the shared v3 Team portfolio. No trading imports."""
import math, json, sqlite3, time, tempfile, shutil, copy
from contextlib import closing
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from export_public import (HERE, KST, timestamp, read, read_ledger, public_trades,
                           performance, digest, EVENT_LABELS, canonical)
from history_public import snapshot, EXTRA_EVENTS, reason
from network_public import build_network, FAMILIES, sha
from thesis_public import explain
from incidents_public import build_incidents
from validate_public import validate_payload
from personal_sync import request, save, URL
from publish import local_lock

# Reviewed paraphrases are matched to the actual frozen response, never just a family.
REVIEW = {
 '9838bad96627e74d55c3fedcd337d574f23e603697505408ce6e050eef44d26c':
 ('12월 CPI 전년비 3.7% 초과','1월 정책금리 상단 4.25% 초과','연간 물가 압력이 높아지면 연준이 정책금리를 높게 유지할 가능성이 커진다는 평가입니다.'),
 'aa8174c0d3d022d4e844ea0d3c0dffeef4fd4951770896f2691f640e50193c25':
 ('12월 CPI 전월비 0% 초과','1월 정책금리 상단 4.25% 초과','월간 물가 상승이 수요 압력을 반영한다면 연준의 긴축 기대가 강해질 수 있습니다.'),
 'b29145693f01ee69d2dbf0ec3b6ba4788564c0a09abb4c59d0eccd00b4167f32':
 ('12월 CPI 전년비 3.7% 초과','2026년 경기침체','높은 물가가 통화 긴축과 차입 비용 상승을 거쳐 경기침체 위험을 키울 수 있습니다.'),
 'cb8f6fcef23db71ae0525185702fe4b4392a8cf34922d6f532f3afc5ae4bc6ea':
 ('12월 CPI 전년비 3.1% 초과','2027년 경기침체','물가 상승에 따른 긴축이 시차를 두고 성장을 둔화시킬 수 있지만 이듬해 침체와의 연결은 불확실합니다.')}
EXCLUSIONS={
 '71b21dd8d1f29159edaba5301d1aef5d15419f13b6ad735ce28ffbc16e06cc2b':'금리 동결을 인상으로 해석해 제외',
 '573a84319ab2551033f27c6e5cdd3830764c31ac4466079fea82b81c9aab9ff8':'동결 조건과 인상 설명 간 방향 불명확',
 '91843e26777bc03ba0992bd0eeb35249191856dd2b655b7514c4c7cee709b7f7':'GDP 구간 해석과 설명 부호 불일치'}

def require(test):
    if not test: raise ValueError('inconsistent source')

def frozen(folder, signals):
    manifest=read(folder/'manifest.json')
    require(sha(folder/'manifest.json')==signals['freeze'])
    ranks=read(folder/'ranks.json')
    rh=sha(folder/'ranks.json')
    require(rh==manifest['hash']['ranks.json'] and digest(ranks)==digest(read(folder/'ranks.json')))
    meta=dict(frozen_at=manifest['at'],ranks_sha256=rh)
    require(timestamp(meta['frozen_at'])<=timestamp(signals['cutoff']))
    notes={}
    for r in ranks:
        response=r['llm_response']; key=digest(response)
        if key in REVIEW:
            a,b,c=REVIEW[key]
            notes[r['relation_id']]=dict(id=r['asset']+'-'+str(int(r['product_rank'])),leader=a,follower=b,
                summary=c,caveat='경제 경로는 가설이며 매매 방향은 통계 부호로 계산합니다.',
                strength={'high':'높음','medium':'중간','low':'낮음'}.get(response['strength'],'미확인'),response_sha256=key)
    return ranks,meta,notes

def append_signal(x,source,folder,s,kind):
    raw=digest(s)
    if any(h['source_hash']==raw for h in x['history']):return
    ranks,meta,notes=frozen(folder,s)
    # Adapt the verified freeze to the existing history/network readers without touching it.
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp); f=root/'frozen';f.mkdir()
        shutil.copyfile(folder/'ranks.json',f/'ranks.json')
        save(f/'manifest.json',meta)
        h=snapshot(root,s,kind,notes,ranks,meta,raw)
        n=build_network(root,notes)
    h.update(network_id=n['id'],policy_version='MIDPOINT',
             comparison='호가 중간값 · 상품별 선정만 실행. 전체 2쌍 및 통계 단독 결과는 미확인.')
    for dec,original in zip(h['decisions'],s['decisions']):
        if original['reason']=='NOT_EXPERIMENT_SCOPE':dec['reason']='실행 대상 제외'
    rankmap={r['relation_id']:r for r in ranks}
    for row,r in zip(n['relations'],ranks):
        if r.get('exclusion'):
            row['selection']='TEST_EXCLUDED'
            row['selection_reason']=EXCLUSIONS.get(digest(r['llm_response']),'선정 검토에서 제외')
        elif r['per_product_selected']:
            row['selection_reason']='경제적 강도와 통계 순위로 정렬한 뒤 해석 검증을 통과한 상품별 상위 2쌍.'
        else:row['selection_reason']='최종 선정 대상 밖 · 순표 미반영'
        row['tests']=[dict(lag=int(r['lag']),status='OK',retained=True)]
    n['scope_note']='동결 후보 기준 · 계산 성공은 통계적 유의성이나 인과관계를 뜻하지 않습니다.'
    # An optional matching research bundle adds scope, never new edges or votes.
    for folder2 in (folder/'research', *folder.parent.glob('*/midpoint')):
        original=read(folder2/'ranks.json',[])
        if not original or len(original)!=len(ranks):continue
        if any(any(i.get(k)!=j.get(k) for k in ('relation_id','p_value','lag','llm_response')) for i,j in zip(original,ranks)):continue
        stats=read(folder2/'outputs/CANDIDATE_SUMMARY.json',{})
        protocol=read(folder2/'protocol.json',{})
        if not stats or not protocol or protocol['training_end']>=n['frozen_at'][:10]:continue
        if stats['K']!=len(ranks) or sha(folder2/'FROZEN_TOP_K.csv')!=stats['top_k_sha256']:continue
        n.update(training_start=protocol['training_start'],training_end=protocol['training_end'])
        n['counts'].update(stationarity_tested=stats['L0'],stationarity_pass=stats['adf_pass'],
             planned_pairs=stats['planned_directional_relationships'],tested_pairs=stats['successful_relationships'],
             lag_tests=stats['lag_tests'],lag_success=stats['successful_F_tests'])
        n['scope_note']=f"정상성 통과 {int(stats['adf_pass'])}/{int(stats['L0'])} · 방향성 검정 성공 {int(stats['successful_relationships'])}쌍 · 동결 {len(ranks)}쌍 · Holm 보정 후 유의 {int(stats['holm_significant'])}쌍. 통계 순위는 인과관계의 증거가 아닙니다."
        break
    if not any(old['id']==n['id'] for old in x['networks']):x['networks'].append(n)
    for out,v in zip(h['relations'],s['relations']):
        r=rankmap[v['relation_id']]
        require(r['asset']==v['asset'] and r['co_movement']==v['stat_sign'] and r['mapping_sign']==v['mapping_sign'])
        if not out['summary_verified']:
            out.update(leader=FAMILIES.get(r['leader_family'],'선행 이벤트'),follower=FAMILIES.get(r['follower_family'],'후행 이벤트'),
                       llm_sign=r['llm_response'].get('sign'),strength={3:'높음',2:'중간',1:'낮음',0:'없음'}.get(r['score'],'미확인'))
        out['statistical_evidence']='Granger F {:.4g} · p {:.6g} · Holm 보정 p {:.6g} · 관측 {:d}개.'.format(
            r['f_stat'],r['p_value'],r['p_holm_window'],r['nobs'])
        if not out['selected'] and v['vote'] is None:
            out.update(inputs=[],formation='',breakdown='',condition_met='비선정',economic_condition_met='미검증')
        for i,field in zip(out['inputs'],['previous','current','follower_observation']):
            end=v[field].get('bar_end')
            if end:
                i['at']=timestamp(end)
                require(i['at']<=h['cutoff'])
    x['history'].append(h)
    for dec in h['decisions']:
        x['explanations'].append(explain(h,dec,x['history'],{raw:s},{},rankmap,datetime.now(KST).isoformat(timespec='seconds')))
    if kind=='INITIAL':
        x['days'].append(dict(date=h['date'],cutoff=h['cutoff'],decisions=[{k:a[k] for k in ['asset','strategy','action','votes']} for a in h['decisions']],
            votes=[dict(id=r['id'],vote=r['vote']) for r in h['relations'] if r['selected']],review_available={}))
from operations_public import LABELS, audit, checkpoints, additional_incidents

def append_public_signal(x,packet,s,kind):
    # A registered source may supply a reviewed, public v3 projection of its own signal.
    # Never accept orders, fees or positions through this interface.
    require(set(packet)=={'history','network','explanations'})
    h=packet['history']
    require(h['strategy_id'] and h['strategy_version'] and h['strategy_id'] not in ('ALL','UNLINKED'))
    require(h['source_hash']==digest(s) and h['kind']==kind and h['date']==s['date'])
    require(h['cutoff']==timestamp(s['cutoff']) and h['recorded_at']==timestamp(s['completed_at']))
    require(s.get('strategy_id')==h['strategy_id'] and s.get('strategy_version')==h['strategy_version'])
    require(all(e['snapshot_id']==h['id'] for e in packet['explanations']))
    n=packet['network']
    if n:
        require(n['id']==h['network_id'])
        old=next((v for v in x['networks'] if v['id']==n['id']),None)
        require(not old or old==n)
        if not old:x['networks'].append(n)
    x['history'].append(h)
    x['explanations'].extend(packet['explanations'])


def merge(base,source,freeze_root,state=None,*,since=None):
    x=copy.deepcopy(base)
    start=since or min(read(source/'runtime/operation_public.json')['entry_dates'])
    events,intents,positions,_=read_ledger(source)
    initial=set()
    for directory,kind in [('signals','INITIAL'),('signal_attempts','RETRY'),('admin_signals','ADMIN')]:
        for file in sorted((source/'runtime'/directory).rglob('*.json')):
            s=read(file)
            if s['date']<start:continue
            key=(s['date'],timestamp(s['cutoff']),timestamp(s['completed_at']))
            if kind=='INITIAL':initial.add(key)
            elif key in initial:continue
            if any(h['source_hash']==digest(s) for h in x['history']):continue
            projection=source/'runtime/public_v3'/(digest(s)+'.json')
            if projection.is_file():
                append_public_signal(x,read(projection),s,kind)
                continue
            if s.get('strategy_id'):raise ValueError('Missing public projection')
            if not s.get('freeze'):
                # Normal trade-price signals use the original verified manifest.
                if s.get('experiment'):raise ValueError('experiment freeze missing')
                meta=read(source/'frozen/manifest.json')
                ranks=read(source/'frozen/ranks.json')
                notes=read(HERE/'reviewed_notes.json')
                n=build_network(source,notes)
                h=snapshot(source,s,kind,notes,ranks,meta,digest(s))
                require(h['selection_frozen_at']==n['frozen_at'])
                h['network_id']=n['id']
                if not any(v['id']==n['id'] for v in x['networks']):x['networks'].append(n)
                x['history'].append(h)
                for dec in h['decisions']:
                    x['explanations'].append(explain(h,dec,x['history'],{digest(s):s},{},{r['relation_id']:r for r in ranks},datetime.now(KST).isoformat(timespec='seconds')))
                if kind=='INITIAL':
                    x['days'].append(dict(date=h['date'],cutoff=h['cutoff'],decisions=[{k:a[k] for k in ['asset','strategy','action','votes']} for a in h['decisions']],votes=[dict(id=r['id'],vote=r['vote']) for r in h['relations'] if r['selected']],review_available={}))
                continue
            folder=freeze_root
            if not (folder/'manifest.json').exists() or sha(folder/'manifest.json')!=s['freeze']:
                require(len(s['freeze'])==64 and all(c in '0123456789abcdef' for c in s['freeze']))
                folder=folder/s['freeze']
            append_signal(x,source,folder,s,kind)
    x['history'].sort(key=lambda h:(h['date'],h['cutoff'],h['recorded_at']))
    existing={t['id']:t for t in x['trades']}
    # Resolve ownership from this source's exact decision hashes, not the newest same-day strategy.
    local_signals={digest(read(file)) for directory in ('signals','signal_attempts','admin_signals')
                   for file in (source/'runtime'/directory).rglob('*.json')}
    methods={}
    for h in x['history']:
        if h['source_hash'] in local_signals:
            sid=h.get('strategy_id') or ('MIDPOINT' if h['policy_version']=='MIDPOINT' else 'TRADE')
            for dec in h['decisions']:
                methods.setdefault((h['date'],dec['asset']),set()).add((sid,h.get('strategy_version')))
    for t in public_trades(events,intents,{}):
        if t['entry_at'][:10]<start:continue
        choices=methods.get((t['entry_at'][:10],t['asset']),set())
        require(len(choices)==1)
        t['strategy_id'],version=next(iter(choices))
        if version:t['strategy_version']=version
        t['id']=('M-' if t['strategy_id']=='MIDPOINT' else 'T-')+digest([t['entry_at'],t['contract'],t['direction']])[:16]
        old=existing.get(t['id'])
        if old:require(all(old[k] is None or old[k]==t[k] for k in ('entry_price','quantity','exit_price','exit_at','gross_usd')))
        if not old:
            match=[a for a in existing.values() if a['contract']==t['contract'] and a['entry_at']==t['entry_at']]
            if match:
                require(len(match)==1 and all(match[0][k]==t[k] for k in ('direction','quantity','entry_price','exit_at','exit_price','gross_usd')))
                continue
        if old and t['status']=='CLOSED' and t['fees_usd'] is None:
            for field in ('fees_usd','net_usd','fee_status','estimated_fees_usd'):
                if field in old:t[field]=old[field]
        existing[t['id']]=t
    x['trades']=sorted(existing.values(),key=lambda t:t['entry_at'])
    for trade in x['trades']:trade.setdefault('strategy_id','TRADE')
    x['positions']=[{k:t[k] for k in ['asset','direction','quantity']} for t in x['trades'] if not t['exit_at']]
    labels={**EVENT_LABELS,**EXTRA_EVENTS,**LABELS,'ORDER_REQUEST':'주문 요청'}
    public={digest(e):e for e in x['events']}
    for e in events:
        at=timestamp(e['at']);b=e['body']
        if at[:10]<start or e['kind'] not in labels:continue
        item=dict(at=at,date=at[:10],asset=b.get('asset') if isinstance(b.get('asset'),str) and b['asset'].isalnum() and b['asset'].isascii() and len(b['asset'])<=12 else None,
                  kind=e['kind'],label=labels[e['kind']],reason=reason(b.get('reason')))
        if b.get('strategy_id') and b.get('strategy_version'):
            item.update(strategy_id=b['strategy_id'],strategy_version=b['strategy_version'])
        if b.get('reason')=='SAME_ASSET_POSITION_OR_UNRESOLVED':item['reason']='기존 포지션 또는 미확정 주문으로 중복 진입 방지'
        if b.get('reason')=='FileNotFoundError':
            item['reason']='필요 파일 미확인'
            if b.get('job')=='bars':item['label']='가격 이력 지원 작업 실패'
        public[digest(item)]=item
    for item in checkpoints(source,events,start):public[digest(item)]=item
    if state:
        for item in audit(source,state,start):public[digest(item)]=item
    x['events']=sorted(public.values(),key=lambda a:a['at'])
    x['dates']=sorted(set(x['dates'])|{a['date'] for a in x['history']+x['events']}|
                      {v[:10] for t in x['trades'] for v in (t['entry_at'],t['exit_at']) if v})
    old=[i for i in x['incidents'] if i['date']<start]
    x['incidents']=old+[i for i in build_incidents(x,x) if i['date']>=start]
    indexed={i['id']:i for i in x['incidents']}
    for i in additional_incidents(x['events']):
        if i['date']>=start:indexed[i['id']]=i
    x['incidents']=sorted(indexed.values(),key=lambda i:(i['date'],i['at'] or '',i['id']))
    x['dates']=sorted(set(x['dates'])|{i['date'] for i in x['incidents'] if i['scope']=='OPERATIONS'})
    x['performance']=performance(x['trades'],x['dates'])
    if x!=base:
        x['published_at']=datetime.now(KST).isoformat(timespec='seconds')
        x['source_updated_at']=max([base['source_updated_at']]+[e['at'] for e in x['events']]+[h['recorded_at'] for h in x['history']])
    validate_payload(x)
    return x

def connect(path):
    return sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=2)

def marks(source,state,x):
    meta=read(source/'runtime/nh_preflight.json')
    if meta['scope']!='S' or not meta['binding']['account_identity_verified']:
        raise ValueError('unverified demo')
    rows=[dict(t) for t in x['trades'] if t['status']=='OPEN']
    if not rows:return None
    with closing(connect(source/'runtime/ledger.sqlite3')) as db:
        positions=[json.loads(b) for b, in db.execute('SELECT body FROM positions')]
    held={v['contract']:v for v in positions}
    with closing(connect(source/'runtime/ledger.sqlite3')) as db:
        account=json.loads(db.execute("SELECT body FROM kv WHERE key='broker_account'").fetchone()[0])
    if not account['consistent']:raise ValueError('unreconciled')
    # Use only a completed NH reconciliation. Never send raw responses to Pages.
    with closing(connect(source/'private/transport_audit.sqlite3')) as db:
        for raw, in db.execute("SELECT body FROM audit WHERE phase='READ_RESPONSE' AND at<=? ORDER BY seq DESC LIMIT 100",(account['at'],)):
            b=json.loads(raw)
            if b['path']=='/trade/v1/overseas/open-interest' and b['http_status']==200:break
        else:raise ValueError('missing NH result')
    r=b['response']
    if r.get('errorCode') or str(r.get('nxt_key','')).strip():raise ValueError('incomplete NH')
    observed=b['received_at']
    if not 0<=(datetime.fromisoformat(account['at'])-datetime.fromisoformat(observed)).total_seconds()<30:raise ValueError('old NH')
    nh=r.get('Occurs1') or []
    if len(nh)!=int(r['nrec']) or len(nh)!=len(held) or {v['occurs1_sym'] for v in nh}!=set(held):raise ValueError('position mismatch')
    quotes={}; total=Decimal(0)
    for t in rows:
        t['next_exit']=None
        if t['status']=='CLOSED':continue
        symbol=t['contract']; pos=held[symbol]
        v=next(i for i in nh if i['occurs1_sym']==symbol)
        if (v['occurs1_cur_cd']!='USD' or int(v['occurs1_opint_qty'])!=pos['quantity'] or pos['quantity']!=t['quantity']
            or str(v['occurs1_trd_tp'])!=('1' if t['direction']=='BUY' else '2')
            or Decimal(v['occurs1_avg_pric'])!=Decimal(str(t['entry_price']))):raise ValueError('ownership')
        t['next_exit']=timestamp(pos['next_exit'])
        amt=Decimal(v['occurs1_pl_amt']);last=float(v['occurs1_last_pric'])
        if not amt.is_finite() or not math.isfinite(last) or last<=0:raise ValueError('price')
        quotes[symbol]=dict(last=last,pnl=float(amt));total+=amt
    if set(quotes)!=set(held):raise ValueError('foreign position')
    save(state/'NH-view.json',dict(observed=observed,quotes=quotes))
    return dict(observed=observed,unrealized=float(total) if len(held)>1 else None,
                exits={t['id']:t['next_exit'] for t in rows})

def once(source,folder,state):
    config=read(state/'team_connection.json')
    require(config['server']==URL)
    key=config['write_key']
    status,remote=request(URL,'team')
    require(status==200)
    base=remote['payload']
    x=merge(base,source,folder,state)
    if x!=base:
        status,result=request(URL,'data','PUT',dict(payload=x,revision=remote['revision']),key)
        require(status==200)
        status,remote=request(URL,'team')
        require(status==200 and remote['payload']==x)
    mark=marks(source,state,x)
    if mark and mark!=remote.get('mark'):
        status,_=request(URL,'team-mark','PUT',dict(mark=mark,revision=remote['revision']),key)
        require(status==200)
        status,remote=request(URL,'team')
        require(status==200 and remote['mark']==mark)
    return dict(revision=remote['revision'],observed=mark and mark['observed'],dates=x['dates'][-1],fills=len(x['trades']))

if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('--source',type=Path,required=True)
    parser.add_argument('--freeze',type=Path,required=True)
    parser.add_argument('--state',type=Path,default=HERE/'private')
    args=parser.parse_args()
    with local_lock(args.state/'portfolio-sync.lock') as acquired:
        if not acquired:raise SystemExit(0)
        while True:
            start=time.monotonic()
            try:result=dict(ok=True,**once(args.source,args.freeze,args.state))
            except Exception as exc:
                import traceback
                result=dict(ok=False,error=type(exc).__name__,line=traceback.extract_tb(exc.__traceback__)[-1].lineno)
            save(args.state/'portfolio-health.json',dict(at=datetime.now(KST).isoformat(),**result))
            time.sleep(max(1,35-time.monotonic()+start))
