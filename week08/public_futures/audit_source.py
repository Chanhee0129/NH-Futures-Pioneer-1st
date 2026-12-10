"""Independent reconciliation of the public bundle against frozen operational records."""
import csv
import hashlib
import io
import json
import sqlite3
import tempfile
from contextlib import closing
from decimal import Decimal
from pathlib import Path

ROOT=Path(__file__).resolve().parent
from export_public import DEFAULT_SOURCE
SOURCE=DEFAULT_SOURCE


def run():
    public=json.loads((ROOT/'dist/data/public.json').read_text(encoding='utf-8'))
    db=SOURCE/'runtime/ledger.sqlite3'
    paths=[db,Path(str(db)+'-wal')]
    blobs={p.name:p.read_bytes() for p in paths if p.exists()}
    if blobs!={p.name:p.read_bytes() for p in paths if p.exists()}:raise RuntimeError('Ledger moved; retry audit')
    before=hashlib.sha256(b''.join(blobs[k] for k in sorted(blobs))).hexdigest()
    with tempfile.TemporaryDirectory(prefix='fag-audit-') as folder:
        for name,blob in blobs.items():(Path(folder)/name).write_bytes(blob)
        with closing(sqlite3.connect((Path(folder)/db.name).as_uri()+'?mode=ro',uri=True)) as con:
            rows=[(kind,json.loads(body)) for kind,body in con.execute('SELECT kind,body FROM events ORDER BY seq')]
    entries=[b for k,b in rows if k=='FILLED' and b.get('kind_of_order')=='ENTRY']
    exits=[b for k,b in rows if k=='EXIT_FILLED']
    checks=[]
    def check(test,value):checks.append(dict(test=test,passed=bool(value)))
    check('confirmed_entry_count_matches',len(entries)==len(public['trades']))
    check('confirmed_exit_count_matches',len(exits)==sum(t['status']=='CLOSED' for t in public['trades']))
    for b in entries:
        matches=[t for t in public['trades'] if t['asset']==b['asset'] and t['entry_at'][:10]==b['date']]
        check('entry_price_quantity_'+b['asset']+'_'+b['date'],len(matches)==1 and Decimal(str(matches[0]['entry_price']))==Decimal(b['price']) and matches[0]['quantity']==b['quantity'])
    for b in exits:
        matches=[t for t in public['trades'] if t['asset']==b['asset'] and t['exit_at'] and t['exit_at'][:10]==b['date']]
        check('exit_price_gross_'+b['asset']+'_'+b['date'],len(matches)==1 and Decimal(str(matches[0]['exit_price']))==Decimal(b['price']) and Decimal(str(matches[0]['gross_usd']))==Decimal(b['gross']))
    check('gross_total_matches_operational_exits',sum(Decimal(b['gross']) for b in exits)==Decimal(str(public['performance'][-1]['gross_usd'])))
    for p in (SOURCE/'runtime/signals').glob('*.json'):
        s=json.loads(p.read_text(encoding='utf-8-sig'));d=next(d for d in public['days'] if d['date']==s['date'])
        for raw in s['decisions']:
            candidates=[x for x in d['decisions'] if x['asset']==raw['asset'] and x['strategy']==raw['strategy']]
            check('signal_'+s['date']+'_'+raw['asset']+'_'+raw['strategy'],len(candidates)==1 and candidates[0]['action']==raw['action'] and candidates[0]['votes']==raw['net'])
    csv_rows=list(csv.DictReader(io.StringIO((ROOT/'dist/data/trades.csv').read_text(encoding='utf-8-sig'))))
    check('download_csv_trade_count',len(csv_rows)==len(public['trades']))
    evidence=json.loads((ROOT/'private/export_evidence.json').read_text(encoding='utf-8'))
    unchanged=all(hashlib.sha256((SOURCE/path).read_bytes()).hexdigest()==value for path,value in evidence['protected_source_hashes'].items())
    check('operational_source_and_frozen_inputs_unchanged',unchanged)
    result=dict(all_pass=all(c['passed'] for c in checks),checks=checks,protected_files=len(evidence['protected_source_hashes']),ledger_sha256=before)
    (ROOT/'artifacts').mkdir(exist_ok=True)
    (ROOT/'artifacts/source_audit.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(dict(all_pass=result['all_pass'],checks=len(checks),protected_files=result['protected_files']),ensure_ascii=False))
    return result['all_pass']


if __name__=='__main__':raise SystemExit(0 if run() else 1)
