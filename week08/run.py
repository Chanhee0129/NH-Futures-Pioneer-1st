"""Standalone week08 archive, isolated data sync, and explicitly armed date-bounded NH DEMO operations."""
import argparse,ast,csv,functools,http.server,json,sys,os,re
from decimal import Decimal
from pathlib import Path

ROOT=Path(__file__).resolve().parent
PUBLIC=ROOT/'public_futures'
sys.path.insert(0,str(PUBLIC))
from validate_public import validate_bundle

def payload():return json.loads((PUBLIC/'dist/data/public.json').read_text(encoding='utf-8'))

def verify():
    p=payload();validate_bundle(PUBLIC/'dist');checks=[]
    def check(test,ok):checks.append(dict(test=test,passed=bool(ok)))
    for t in p['trades']:
        if t['exit_at']:
            multiplier=Decimal(5 if t['asset']=='MES' else 2000)
            gross=(Decimal(str(t['exit_price']))-Decimal(str(t['entry_price'])))*multiplier*Decimal(str(t['quantity']))*(1 if t['direction']=='BUY' else -1)
            check(t['id']+'_fill_pnl',abs(gross-Decimal(str(t['gross_usd'])))<Decimal('.001'))
    for day in p['dates']:
        gross=sum(Decimal(str(t['gross_usd'])) for t in p['trades'] if t['exit_at'] and t['exit_at'][:10]<=day)
        check(day+'_cumulative',abs(gross-Decimal(str(next(x for x in p['performance'] if x['date']==day)['gross_usd'])))<Decimal('.001'))
    for h in p['history']:
        rel={r['id']:r for r in h['relations']}
        for d in h['decisions']:
            basis=next((x for x in p['history'] if x['date']==h['date'] and x['cutoff']==d['basis_cutoff']),h) if d['preserved'] else h
            evidence={r['id']:r for r in basis['relations']}
            votes=[evidence[k]['vote'] for k in d['selected']]
            if not votes and d['reason']=='실행 대상 제외':
                check(h['id']+'_'+d['asset']+'_out_of_scope',d['action']=='UNDETERMINED' and d['votes'] is None)
            elif None in votes:check(h['id']+'_'+d['asset']+'_'+d['strategy'],d['action']=='UNDETERMINED')
            elif d['action']!='INACTIVE':
                total=sum(votes);check(h['id']+'_'+d['asset']+'_'+d['strategy'],d['votes']==total and d['action']==('BUY' if total>0 else 'SELL' if total<0 else 'WAIT'))
    for f in ROOT.rglob('*.py'):
        if not any(x in f.parts for x in ('node_modules','.local','private','runtime')):ast.parse(f.read_text(encoding='utf-8-sig'),filename=f.name)
    check('standalone_public_bundle',True)
    site=json.loads((PUBLIC/'site.json').read_text(encoding='utf8'))
    check('qr_matches_canonical_site',json.loads((ROOT/'qr/QR_METADATA.json').read_text())['url']==site['url']=='https://'+site['project']+'.pages.dev')
    result=dict(all_pass=all(c['passed'] for c in checks),checks=checks,trade_count=len(p['trades']),snapshots=len(p['history']),dates=p['dates'],broker_calls=0,llm_calls=0)
    out=ROOT/'.local';out.mkdir(exist_ok=True);(out/'verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in result.items() if k!='checks'},ensure_ascii=False));return result['all_pass']

def analyze():
    p=payload();rows=[]
    for d in p['dates']:
        for strategy in ['per_product','global']:
            for a in ['MES','ZT']:
                h=next((h for h in p['history'] if h['date']==d and h['kind']=='INITIAL'),None)
                dec=next((x for x in h['decisions'] if x['asset']==a and x['strategy']==strategy),None) if h else None
                rows_for_day=[x for x in p['history'] if x['date']==d]
                entry=next((t for t in p['trades'] if t['asset']==a and t['entry_at'][:10]==d),None)
                before=[x for x in rows_for_day if not entry or x['recorded_at']<=entry['entry_at']]
                displayed=(before or rows_for_day)[-1] if rows_for_day else None
                final=next((x for x in displayed['decisions'] if x['asset']==a and x['strategy']==strategy),None) if displayed else None
                theoretical=next((x for x in p['theory'] if x['date']==d and x['asset']==a and x['strategy']==strategy),None)
                rows.append(dict(date=d,strategy=1 if strategy=='per_product' else 2,asset=a,initial_action=dec['action'] if dec else 'NO_RECORD',initial_votes=dec['votes'] if dec else None,displayed_action=final['action'] if final else 'NO_RECORD',displayed_votes=final['votes'] if final else None,displayed_kind=displayed['kind'] if displayed else None,displayed_recorded_at=displayed['recorded_at'] if displayed else None,theoretical_net_usd=theoretical['net_usd'] if theoretical else None,theoretical_not_actual=True))
    result=dict(mode='stored_public_records_only',strategy_comparison=rows,actual_demo_trades=p['trades'],latest_actual_portfolio=p['performance'][-1],statistical_only_current_period_result=None)
    out=ROOT/'.local';out.mkdir(exist_ok=True);(out/'analysis.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    with (out/'strategy_comparison.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    print(json.dumps(dict(mode=result['mode'],rows=len(rows),actual_demo_trades=len(p['trades']),gross_usd=p['performance'][-1]['gross_usd']),ensure_ascii=False))
    return result

def replay(strategy,date):
    p=payload();mode='per_product' if strategy==1 else 'global';rows=[]
    for h in p['history']:
        if date and h['date']!=date:continue
        rows.append(dict(date=h['date'],kind=h['kind'],cutoff=h['cutoff'],recorded_at=h['recorded_at'],decisions=[d for d in h['decisions'] if d['strategy']==mode]))
    print(json.dumps(dict(strategy=strategy,mode='historical_replay_no_orders',snapshots=rows),ensure_ascii=False,indent=2))

class PublicHandler(http.server.SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header('Cache-Control','no-cache');self.send_header('X-Content-Type-Options','nosniff');super().end_headers()

def local_environment():
    path=ROOT/'.env'
    if not path.exists():return
    for line in path.read_text(encoding='utf-8-sig').splitlines():
        line=line.strip()
        if not line or line.startswith('#') or '=' not in line:continue
        key,value=line.split('=',1);key=key.strip();value=value.strip().strip('"').strip("'")
        if re.fullmatch(r'[A-Z][A-Z0-9_]*',key):os.environ.setdefault(key,value)


def local_sync(args):
    local_environment()
    personal=args.personal or os.environ.get('SEMANTIC_ALPHA_MODE')=='personal'
    if args.sync_status:
        state=PUBLIC/'private/personal/status.json' if personal else PUBLIC/'private/watch_status.json'
        print(state.read_text(encoding='utf8') if state.exists() else '동기화 실행 기록 없음')
        return True
    explicit=args.personal or args.public_sync or args.sync_once
    if not explicit and (args.verify or args.analyze or args.strategy or args.serve):return False
    if personal:
        from personal_sync import start,configure,once,STATE
        source=Path(args.sync_source or os.environ.get('FAG_SOURCE_DIR') or ROOT/'.local/nh_3day').resolve()
        if args.sync_once:configure(source);print(once())
        else:start(source)
        print('개인 기록 동기화 실행. 조회 링크:',STATE/'view-link.txt')
        print('NH 키는 로컬에만 보관합니다. 거래 엔진이 기록을 저장하면 2분 주기로 반영됩니다.')
        if not (source/'runtime/ledger.sqlite3').exists():print('운영 원장 대기 중. FAG_SOURCE_DIR를 본인 엔진의 nh_3day 폴더로 지정하세요. 이 명령은 주문을 시작하지 않습니다.')
        return True
    if args.public_sync:
        from sync import start,once,configured_source
        source=configured_source(args.sync_source)
        print(once(source) if args.sync_once else '공개 데이터 동기화 프로세스: '+str(start(source)))
        return True
    return False


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--demo',choices=['prepare','precheck','arm','worker','web','observe','sync-once','snapshot','status','watchdog']);p.add_argument('--demo-source');p.add_argument('--verify',action='store_true');p.add_argument('--analyze',action='store_true');p.add_argument('--serve',action='store_true');p.add_argument('--port',type=int,default=8812);p.add_argument('--strategy',type=int,choices=[1,2]);p.add_argument('--date');p.add_argument('--personal',action='store_true');p.add_argument('--public-sync',action='store_true');p.add_argument('--sync-source');p.add_argument('--sync-once',action='store_true');p.add_argument('--sync-status',action='store_true');args=p.parse_args()
    local_environment()
    if args.demo or (not any((args.verify,args.analyze,args.strategy,args.serve,args.personal,args.public_sync,args.sync_status,args.sync_once)) and os.environ.get('SEMANTIC_ALPHA_MODE')=='demo'):
        from operations.demo import main as demo_main, CAPSULE
        if args.demo in (None,'worker') and os.environ.get('SEMANTIC_ALPHA_MODE')!='personal':
            from collector import auto_register
            auto_register(CAPSULE)
        return demo_main(args.demo or 'worker',args.demo_source)
    if local_sync(args):return 0
    if args.serve:
        validate_bundle(PUBLIC/'dist');server=http.server.ThreadingHTTPServer(('127.0.0.1',args.port),functools.partial(PublicHandler,directory=str(PUBLIC/'dist')))
        print(f'http://127.0.0.1:{args.port}/ (read-only public bundle)',flush=True)
        try:server.serve_forever()
        except KeyboardInterrupt:server.server_close()
    elif args.strategy:replay(args.strategy,args.date)
    elif args.analyze:analyze()
    else:return 0 if verify() else 1
    return 0
if __name__=='__main__':raise SystemExit(main())
