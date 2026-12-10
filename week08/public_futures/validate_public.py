"""Reject unknown fields and files: hiding a field in the UI is not redaction."""
import json
import math
import re
from pathlib import Path

SHAPES = {
    'root': 'schema_version mode source_updated_at published_at dates days relations trades events positions theory performance reference_usd source_disclosure market_data_disclosure history reviews policy_history',
    'days': 'date cutoff decisions votes review_available',
    'decisions': 'asset strategy action votes',
    'votes': 'id vote',
    'relations': 'id asset leader follower summary caveat statistical_rank global_rank product_rank strength statistical_sign mapping_sign llm_sign statistical_caveat',
    'trades': 'id asset contract direction quantity entry_at entry_price exit_at exit_price time_basis status gross_usd fees_usd net_usd fee_status exception',
    'events': 'at date asset kind label reason',
    'positions': 'asset direction quantity',
    'theory': 'date asset strategy action closed net_usd',
    'performance': 'date gross_usd net_usd return_pct closed fees_unconfirmed',
    'history':'id source_hash date kind cutoff recorded_at policy_version selection_frozen_at relations decisions comparison',
    'historical_decisions':'asset strategy action votes reason selected basis_cutoff preserved',
    'historical_relations':'id asset leader follower summary caveat strength statistical_rank global_rank product_rank statistical_sign mapping_sign llm_sign selected global_selected vote status inputs statistical_evidence formation breakdown condition_met economic_condition_met summary_verified',
    'inputs':'label status at',
    'reviews':'id date asset requested_at completed_at status comparisons summary',
    'comparisons':'id leader_sign mapping_sign',
    'policy_history':'date at version summary source',
}
FILES = {'index.html','app.js','history.js','style.css','_headers','404.html','data/public.json','data/trades.csv'}
FORBIDDEN = re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY|\b(?:sk|sk-proj)-[A-Za-z0-9_-]{12,}|\beyJ[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]+\.|Bearer\s+[A-Za-z0-9_-]{12,}|[A-Za-z]:[\\/](?:Users|PycharmProjects)|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}', re.I)


def exact(obj, shape):
    if not isinstance(obj, dict) or set(obj) != set(SHAPES[shape].split()):
        raise ValueError('Public schema violation: '+shape)


def validate_payload(data):
    exact(data, 'root')
    assert data['mode']=='NH_DEMO' and data['schema_version']==2
    assert data['reference_usd']==100000
    for name in ['days','relations','trades','events','positions','theory','performance','history','reviews','policy_history']:
        if not isinstance(data[name],list):
            raise ValueError('Expected array')
        for row in data[name]:
            exact(row,name)
    assert len({h['id'] for h in data['history']})==len(data['history'])
    for h in data['history']:
        assert h['date']==h['cutoff'][:10] and h['cutoff']<=h['recorded_at']
        assert h['kind'] in {'INITIAL','RETRY','ADMIN'}
        if h['selection_frozen_at']:assert h['selection_frozen_at']<=h['cutoff']
        for r in h['relations']:
            exact(r,'historical_relations')
            assert r['asset'] in {'MES','ZT'} and r['vote'] in {-1,0,1,None}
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
        assert set(row['review_available']) <= {'MES','ZT'}
        assert all(type(v) is bool for v in row['review_available'].values())
    for row in data['trades']:
        assert row['asset'] in {'MES','ZT'} and row['direction'] in {'BUY','SELL'}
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
            text=p.read_text(encoding='utf-8-sig')
            if FORBIDDEN.search(text): raise ValueError('Sensitive content in '+p.name)
            if p.suffix=='.js' and re.search(r'localhost|127\.0\.0\.1|/api/|WebSocket|sendBeacon',text):
                raise ValueError('Disallowed runtime connection in '+p.name)
    return True


if __name__=='__main__':
    validate_bundle(Path(__file__).parent/'dist')
    print('Public schema, file allowlist and credential checks passed')
