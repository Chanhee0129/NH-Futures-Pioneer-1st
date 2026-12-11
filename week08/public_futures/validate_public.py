"""Reject unknown fields and files: hiding a field in the UI is not redaction."""
import json
import math
import re
from pathlib import Path

SHAPES = {
    'root': 'schema_version mode source_updated_at published_at dates days relations trades events positions theory performance reference_usd source_disclosure market_data_disclosure history reviews policy_history networks incidents explanations',
    'explanations':'id snapshot_id asset strategy source_hash basis_snapshot_id generated_at generator mode text action votes frozen_at evidence',
    'explanation_evidence':'relation trend vote status statistical_sign mapping_sign llm_sign evaluated_at',
    'days': 'date cutoff decisions votes review_available',
    'decisions': 'asset strategy action votes',
    'votes': 'id vote',
    'relations': 'id asset leader follower summary caveat statistical_rank global_rank product_rank strength statistical_sign mapping_sign llm_sign statistical_caveat',
    'trades': 'id asset contract direction quantity entry_at entry_price exit_at exit_price time_basis status gross_usd fees_usd net_usd fee_status exception',
    'events': 'at date asset kind label reason',
    'positions': 'asset direction quantity',
    'theory': 'date asset strategy action closed net_usd',
    'performance': 'date gross_usd net_usd return_pct closed fees_unconfirmed',
    'history':'id source_hash date kind cutoff recorded_at policy_version selection_frozen_at relations decisions comparison network_id',
    'historical_decisions':'asset strategy action votes reason selected basis_cutoff preserved',
    'historical_relations':'id asset leader follower summary caveat strength statistical_rank global_rank product_rank statistical_sign mapping_sign llm_sign selected global_selected vote status inputs statistical_evidence formation breakdown condition_met economic_condition_met summary_verified',
    'inputs':'label status at',
    'reviews':'id date asset requested_at completed_at status comparisons summary',
    'comparisons':'id leader_sign mapping_sign',
    'policy_history':'date at version summary source',
    'networks':'id ranks_hash frozen_at scope training_start training_end counts nodes relations evidence identity_basis scope_note',
    'network_counts':'metadata_screened precheck_pass stationarity_tested stationarity_pass planned_pairs tested_pairs lag_tests lag_success',
    'network_nodes':'id kind family label roles screening',
    'network_relations':'id asset leader_id follower_id future_id statistical_sign mapping_sign lag valid selection global_selected statistical_rank product_rank global_rank llm_score selection_reason tests',
    'network_tests':'lag status retained',
    'incidents':'id date at last_at system target category title impact resolution status asset scope count',
    'network_evidence':'name sha256',
}
FILES = {'index.html','app.js','research.js','research.css','history.js','personal.js','nh.js','date-picker.js','theme.js','theme.css','style.css','social-preview.png','_headers','_routes.json','404.html','data/public.json','data/trades.csv'}
FORBIDDEN = re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY|\b(?:sk|sk-proj)-[A-Za-z0-9_-]{12,}|\beyJ[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]+\.|Bearer\s+[A-Za-z0-9_-]{12,}|[A-Za-z]:[\\/](?:Users|PycharmProjects)|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}', re.I)


def exact(obj, shape):
    if isinstance(obj,dict) and shape in ('history','trades','incidents','events'):
        obj=obj.copy()
        for field in ('strategy_id','strategy_version'):
            if field in obj and not re.fullmatch('[A-Za-z0-9_.-]{1,48}',obj.pop(field)):raise ValueError('Strategy')
        if shape=='trades' and 'estimated_fees_usd' in obj:
            cost=obj.pop('estimated_fees_usd')
            assert type(cost) in (int,float) and 0<cost<1e9 and obj['status']=='CLOSED' and obj['fee_status']=='NH_TARIFF_ESTIMATE' and obj['fees_usd'] is None and obj['net_usd'] is None

    if not isinstance(obj, dict) or set(obj) != set(SHAPES[shape].split()):
        raise ValueError('Public schema violation: '+shape)


def validate_payload(data):
    exact(data, 'root')
    assert data['mode']=='NH_DEMO' and data['schema_version']==3
    assert data['reference_usd']==100000
    for name in ['days','relations','trades','events','positions','theory','performance','history','reviews','policy_history','networks','incidents','explanations']:
        if not isinstance(data[name],list):
            raise ValueError('Expected array')
        for row in data[name]:
            exact(row,name)
    assert len({i['id'] for i in data['incidents']})==len(data['incidents'])
    for i in data['incidents']:
        assert re.fullmatch(r'I-[a-f0-9]{16}',i['id'])
        assert i['system'] in {'NH','KALSHI','INTERNAL'} and i['scope'] in {'OPERATIONS','API_REVIEW'}
        assert i['category'] in {'UNKNOWN','NETWORK','API_RESPONSE','CODE_DEFECT','DATA_INTEGRITY','SPEC_MISMATCH','CONSISTENCY'}
        assert (i['asset'] is None or re.fullmatch('[A-Z0-9]{1,12}',i['asset'])) and type(i['count']) is int and i['count']>0
        assert re.fullmatch(r'202[0-9]-[0-1][0-9]-[0-3][0-9]',i['date'])
        for k in ['at','last_at']:
            assert i[k] is None or i[k].startswith(i['date']+'T') and i[k].endswith('+09:00')
        for k in ['target','title','impact','resolution','status']:
            assert isinstance(i[k],str) and 0<len(i[k])<=240
    assert len({h['id'] for h in data['history']})==len(data['history'])
    history={h['id']:h for h in data['history']}
    assert len({x['id'] for x in data['explanations']})==len(data['explanations'])
    for x in data['explanations']:
        h=history[x['snapshot_id']]
        d=next(d for d in h['decisions'] if d['asset']==x['asset'] and d['strategy']==x['strategy'])
        assert re.fullmatch(r'X-[a-f0-9]{16}',x['id'])
        assert x['mode']=='RULES' and x['generator'] in {'rules-1','rules-2','rules-3'}
        assert x['source_hash']==h['source_hash'] and x['frozen_at']==h['selection_frozen_at']
        assert x['action']==d['action'] and x['votes']==d['votes']
        assert isinstance(x['text'],str) and 0<len(x['text'])<8000
        assert x['generated_at'].endswith('+09:00')
        basis=history.get(x['basis_snapshot_id'])
        if basis:assert basis['date']==h['date'] and basis['cutoff']==d['basis_cutoff']
        for e in x['evidence']:
            exact(e,'explanation_evidence')
            assert basis and e['relation'] in d['selected']
            r=next(r for r in basis['relations'] if r['id']==e['relation'])
            assert e['vote']==r['vote'] and e['statistical_sign']==r['statistical_sign'] and e['mapping_sign']==r['mapping_sign']
            assert e['llm_sign']==r['llm_sign'] and e['status']==r['status']
            assert e['trend'] in {'UP','DOWN','FLAT','UNKNOWN'}
            if e['evaluated_at']:assert e['evaluated_at']<=h['cutoff']
    networks={n['id']:n for n in data['networks']}
    assert len(networks)==len(data['networks'])
    for n in networks.values():
        assert n['scope'] in {'FROZEN_ONLY','LINKED_RESEARCH'}
        assert re.fullmatch(r'N-[a-f0-9]{16}',n['id']) and re.fullmatch(r'[a-f0-9]{64}',n['ranks_hash'])
        exact(n['counts'],'network_counts')
        assert all(v is None or type(v) is int and v>=0 for v in n['counts'].values())
        if n['training_end']:assert n['training_start']<=n['training_end']<n['frozen_at'][:10]
        nodes={x['id']:x for x in n['nodes']};assert len(nodes)==len(n['nodes'])
        for x in n['nodes']:
            exact(x,'network_nodes');assert x['kind'] in {'EVENT','FUTURE'}
            assert re.fullmatch(r'E-[a-f0-9]{16}|F-[A-Z0-9]{1,12}',x['id'])
            assert set(x['roles'])<={'LEADER','FOLLOWER','FUTURES'}
            assert x['screening'] in {'PASS','INSUFFICIENT_HISTORY','CONSTANT','FAILED','NOT_RECORDED','NOT_APPLICABLE'}
        assert len({r['id'] for r in n['relations']})==len(n['relations'])
        for r in n['relations']:
            exact(r,'network_relations')
            assert r['leader_id'] in nodes and r['follower_id'] in nodes and r['future_id'] in nodes
            assert nodes[r['leader_id']]['kind']==nodes[r['follower_id']]['kind']=='EVENT' and nodes[r['future_id']]['kind']=='FUTURE'
            assert 'LEADER' in nodes[r['leader_id']]['roles'] and 'FOLLOWER' in nodes[r['follower_id']]['roles']
            assert r['future_id']=='F-'+r['asset'] and re.fullmatch(r'[A-Z0-9]{1,12}',r['asset'])
            assert r['statistical_sign'] in {-1,1} and r['mapping_sign'] in {-1,1} and type(r['valid']) is bool
            assert r['selection'] in {'SELECTED','RANK_EXCLUDED','VALID_CANDIDATE','TEST_EXCLUDED'}
            assert r['llm_score'] is None or type(r['llm_score']) is int and r['llm_score'] in {0,1,2,3}
            assert all(r[k] is None or type(r[k]) is int and r[k]>0 for k in ['statistical_rank','product_rank','global_rank'])
            assert type(r['lag']) is int and r['lag']>0
            for t in r['tests']:
                exact(t,'network_tests');assert type(t['lag']) is int and t['lag']>0 and type(t['retained']) is bool
                assert t['status'] in {'OK','INSUFFICIENT_OBSERVATIONS','FAILED'}
                if t['retained']:assert t['lag']==r['lag'] and t['status']=='OK'
            if r['tests']:assert sum(t['retained'] for t in r['tests'])==1
        for e in n['evidence']:
            exact(e,'network_evidence');assert re.fullmatch(r'[a-f0-9]{64}',e['sha256'])
        if n['scope']=='LINKED_RESEARCH':
            c=n['counts'];assert c['tested_pairs']==len(n['relations'])
            assert c['lag_tests']==sum(len(r['tests']) for r in n['relations'])
            assert c['lag_success']==sum(t['status']=='OK' for r in n['relations'] for t in r['tests'])
            assert c['stationarity_tested']==sum(x['kind']=='EVENT' for x in n['nodes'])
            assert c['stationarity_pass']==sum(x['screening']=='PASS' for x in n['nodes'])
    for h in data['history']:
        assert h['date']==h['cutoff'][:10] and h['cutoff']<=h['recorded_at']
        assert h['kind'] in {'INITIAL','RETRY','ADMIN'}
        if h['selection_frozen_at']:assert h['selection_frozen_at']<=h['cutoff']
        if h['network_id']:
            assert h['network_id'] in networks
            network=networks[h['network_id']]
            assert network['frozen_at']==h['selection_frozen_at'] and network['frozen_at']<=h['cutoff']
            assert {r['id'] for r in network['relations']}=={r['id'] for r in h['relations']}
        for r in h['relations']:
            exact(r,'historical_relations')
            assert re.fullmatch('[A-Z0-9]{1,12}',r['asset']) and r['vote'] in {-1,0,1,None}
            assert r['statistical_sign'] in {-1,1,None} and r['mapping_sign'] in {-1,1,None}
            for i in r['inputs']:
                exact(i,'inputs')
                if i['at']:assert i['at']<=h['cutoff']
        for d in h['decisions']:
            exact(d,'historical_decisions')
            assert set(d['selected'])<={r['id'] for r in h['relations']}
            assert d['basis_cutoff']<=h['cutoff'] and type(d['preserved']) is bool
    for r in data['reviews']:
        for c in r['comparisons']:exact(c,'comparisons')
    for row in data['days']:
        for d in row['decisions']: exact(d,'decisions')
        for d in row['votes']: exact(d,'votes')
        assert all(re.fullmatch('[A-Z0-9]{1,12}',k) for k in row['review_available'])
        assert all(type(v) is bool for v in row['review_available'].values())
    for row in data['trades']:
        assert re.fullmatch('[A-Z0-9]{1,12}',row['asset']) and row['direction'] in {'BUY','SELL'}
        assert row['status'] in {'OPEN','CLOSED'}
        assert row['quantity']>0
        if row['status']=='OPEN':
            assert row['exit_at'] is None and row['net_usd'] is None
        if row['net_usd'] is not None:
            assert row['fees_usd'] is not None
            assert abs(row['gross_usd']-row['fees_usd']-row['net_usd'])<.001
    blob=json.dumps(data,ensure_ascii=False,allow_nan=False)
    if FORBIDDEN.search(blob):
        raise ValueError('Sensitive content detected in public payload')
    if len(blob.encode())>2_000_000:
        raise ValueError('Public payload unexpectedly large')
    return True


def validate_bundle(directory):
    directory=Path(directory)
    paths=list(directory.rglob('*'))
    if any(p.is_symlink() for p in paths):
        raise ValueError('Symlinks cannot be deployed')
    actual={p.relative_to(directory).as_posix() for p in paths if p.is_file()}
    if actual != FILES:
        raise ValueError('Unexpected/missing deployable file: '+str(actual ^ FILES))
    validate_payload(json.loads((directory/'data/public.json').read_text(encoding='utf-8')))
    for p in paths:
        if p.is_file():
            if p.name=='social-preview.png':
                import struct
                raw=p.read_bytes()
                if not raw.startswith(b'\x89PNG\r\n\x1a\n') or len(raw)>500_000:raise ValueError('Invalid public preview PNG')
                if struct.unpack('>II',raw[16:24])!=(1200,630):raise ValueError('Unexpected preview size')
                offset=8;chunks=[]
                while offset<len(raw):
                    length=struct.unpack('>I',raw[offset:offset+4])[0];kind=raw[offset+4:offset+8];chunks.append(kind)
                    if kind not in {b'IHDR',b'IDAT',b'IEND'}:raise ValueError('Preview metadata is not permitted')
                    offset+=length+12
                if offset!=len(raw) or chunks[0]!=b'IHDR' or chunks[-1]!=b'IEND':raise ValueError('Invalid PNG structure')
                continue
            text=p.read_text(encoding='utf-8-sig')
            if FORBIDDEN.search(text): raise ValueError('Sensitive content in '+p.name)
            if p.suffix=='.js' and (re.search(r'localhost|127\.0\.0\.1|WebSocket|sendBeacon',text) or ('/api/' in text and p.name not in {'personal.js','nh.js','research.js'})):
                raise ValueError('Disallowed runtime connection in '+p.name)
            if p.name=='nh.js':
                if set(re.findall(r"""["'](/api/[^"']*)["']""",text))!={'/api/nh/query'}:
                    raise ValueError('NH browser connection must use the same-origin query endpoint only')
    return True


if __name__=='__main__':
    validate_bundle(Path(__file__).parent/'dist')
    print('Public schema, file allowlist and credential checks passed')
