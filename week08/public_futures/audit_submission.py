"""Reconcile saved public records, the live Team portfolio and week08 deliverables.

Read-only: no broker calls, orders, strategy execution or LLM requests.
"""
import argparse,csv,json
from collections import Counter
from decimal import Decimal
from pathlib import Path
from urllib.request import Request,urlopen

HERE=Path(__file__).resolve().parent
def read(path):return json.loads(path.read_text(encoding='utf-8-sig'))
def run(submission,live=False):
    source=read(HERE/'dist/data/public.json')
    submitted=read(submission/'public_futures/dist/data/public.json')
    checks=[]
    def check(name,passed):checks.append(dict(name=name,passed=bool(passed)))
    for key in source:
        if key!='published_at':check('submission_'+key,source[key]==submitted.get(key))
    if live:
        req=Request('https://semantic-alpha.pages.dev/api/personal/team',headers={'User-Agent':'SemanticAlphaLocalSync/1.0','Cache-Control':'no-store'})
        with urlopen(req,timeout=30) as response:remote=json.load(response)['payload']
        for key in source:
            if key!='published_at':check('live_'+key,source[key]==remote.get(key))
    for name in ['results/actual_demo_trades.csv','public_futures/dist/data/trades.csv']:
        with (submission/name).open(encoding='utf-8-sig',newline='') as f:rows=list(csv.DictReader(f))
        check(name+'_count',len(rows)==len(source['trades']))
        for expected in source['trades']:
            actual=next((r for r in rows if r.get('id')==expected['id']),{})
            for key,value in expected.items():
                if key not in rows[0] and key in {'contract','exception','time_basis'}:continue
                got=actual.get(key)
                if isinstance(value,bool):ok=str(got).lower()==str(value).lower()
                elif isinstance(value,(int,float)):
                    try:ok=Decimal(str(value))==Decimal(str(got))
                    except Exception:ok=False
                else:ok=got==value or value is None and got==''
                check(name+'_'+expected['id']+'_'+key,ok)
    analysis=read(submission/'results/analysis.json')
    check('analysis_all_actual_trades',analysis['actual_demo_trades']==source['trades'])
    check('analysis_latest_performance',analysis['latest_actual_portfolio']==source['performance'][-1])
    daily=[]
    for day in source['dates']:
        exits=[t for t in source['trades'] if (t.get('exit_at') or '').startswith(day)]
        entries=[t for t in source['trades'] if t['entry_at'].startswith(day)]
        known=[t for t in exits if t['net_usd'] is not None]
        daily.append(dict(date=day,entry_count=len(entries),closed_count=len(exits),
            gross_usd=float(sum(Decimal(str(t['gross_usd'])) for t in exits)),
            confirmed_net_usd=float(sum(Decimal(str(t['net_usd'])) for t in known)),
            total_net_usd=None if len(known)!=len(exits) else float(sum(Decimal(str(t['net_usd'])) for t in exits)),
            unconfirmed_cost_count=len(exits)-len(known),
            decision_snapshots=sum(h['date']==day for h in source['history'])))
    with (submission/'results/actual_demo_daily.csv').open(encoding='utf-8-sig',newline='') as f:
        rows=list(csv.DictReader(f))
    for expected in daily:
        actual=next((r for r in rows if r['date']==expected['date']),{})
        for key,value in expected.items():
            got=actual.get(key)
            if isinstance(value,(int,float)):
                try:ok=Decimal(str(got))==Decimal(str(value))
                except Exception:ok=False
            else:ok=got==value or value is None and got==''
            check('daily_'+expected['date']+'_'+key,ok)
    report=dict(all_pass=all(c['passed'] for c in checks),checks=checks,daily=daily,
        trade_count=len(source['trades']),decision_snapshots=len(source['history']),
        saved_explanations=len(source['explanations']),
        incident_scope_counts=dict(Counter(i['scope'] for i in source['incidents'])),
        new_broker_requests=0,new_orders=0,new_llm_requests=0)
    (HERE/'artifacts').mkdir(exist_ok=True)
    (HERE/'artifacts/submission_reconciliation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps({k:v for k,v in report.items() if k!='checks'},ensure_ascii=False))
    if not report['all_pass']:print(json.dumps([c for c in checks if not c['passed']],ensure_ascii=False))
    return report['all_pass']
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--submission',type=Path,required=True);p.add_argument('--live',action='store_true');a=p.parse_args()
    raise SystemExit(0 if run(a.submission,a.live) else 1)
