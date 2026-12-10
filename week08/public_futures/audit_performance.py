"""Independent Decimal reconciliation; no broker, model or backtest execution."""
import hashlib,json
from decimal import Decimal
from pathlib import Path
from export_public import HERE,REPORT_PATH,read
from incidents_public import build_incidents

def run():
    p=read(HERE/'dist/data/public.json');report=read(REPORT_PATH);checks=[]
    def check(name,ok):checks.append(dict(test=name,passed=bool(ok)))
    known=[t for t in p['trades'] if t['net_usd'] is not None]
    for t in known:
        matches=[r for r in report['trades'] if r.get('asset')==t['asset'] and r.get('entry','')[:10]==t['entry_at'][:10] and r.get('exit','')[:10]==t['exit_at'][:10] and abs(float(r['entry_price'])-t['entry_price'])<.00001 and abs(float(r['exit_price'])-t['exit_price'])<.00001]
        check('reconciled_costs_'+t['id'],len(matches)==1 and Decimal(str(matches[0]['fees']))==Decimal(str(t['fees_usd'])) and Decimal(str(matches[0]['net']))==Decimal(str(t['net_usd'])))
    check('net_confirmed_120_25',sum(Decimal(str(t['net_usd'])) for t in known)==Decimal('120.25'))
    check('last_fee_not_assumed',next(t for t in p['trades'] if t['id']=='T004')['fees_usd'] is None)
    daily={}
    for date in p['dates']:
        closed=[t for t in p['trades'] if t['exit_at'] and t['exit_at'][:10]==date]
        daily[date]=None if any(t['net_usd'] is None for t in closed) else float(sum(Decimal(str(t['net_usd'])) for t in closed))
    check('kst_exit_day_totals',daily=={'2026-12-07':0,'2026-12-08':23.0625,'2026-12-09':97.1875,'2026-12-10':None})
    peak=equity=Decimal(100000);drawdown=Decimal(0)
    for t in sorted(known,key=lambda t:t['exit_at']):
        equity+=Decimal(str(t['net_usd']));peak=max(peak,equity);drawdown=max(drawdown,peak-equity)
    check('intraday_realized_drawdown_4',drawdown==4)
    check('confirmed_net_win_count',sum(t['net_usd']>0 for t in known)==2 and len(known)==3)
    check('incident_read_model_matches',p['incidents']==build_incidents(p,p))
    check('normal_wait_not_incident',not any(i['date']=='2026-12-09' and i['asset']=='ZT' and i['scope']=='OPERATIONS' for i in p['incidents']))
    check('normal_no_chase_not_incident',not any(i['date']=='2026-12-10' and i['scope']=='OPERATIONS' for i in p['incidents']))
    legacy=read(HERE/'private/mobile_columns_baseline/public.json',{})
    if legacy:
        for key in ['trades','history','days','events','theory','positions','networks']:
            check('preserved_'+key,p[key]==legacy[key])
    evidence=[]
    docs=HERE.parent/'docs/nh-api-revalidation/20261204_161600_KST';internal=HERE.parent/'nh_3day_updates/20261209_independent_audit/REPORT_KO.md'
    if (docs/'RESULTS.md').exists():
        text=(docs/'RESULTS.md').read_text(encoding='utf8')
        check('five_reviewed_cases_in_saved_report',all(x in text for x in ['F25','F07','F14','F13','F30']))
        check('unconfirmed_f11_not_published',not any('수신시각' in i['title'] for i in p['incidents']))
        for file,label in [(docs/'RESULTS.md','12월 4일 API 재검증 결과'),(internal,'12월 9일 독립 운영 감사')]:
            evidence.append(dict(name=label,sha256=hashlib.sha256(file.read_bytes()).hexdigest()))
        check('stored_log_defect_finding','type(e).__name__' in internal.read_text(encoding='utf8'))
    result=dict(all_pass=all(c['passed'] for c in checks),checks=checks,daily_net_usd=daily,confirmed_net_usd=120.25,confirmed_trades=3,total_closed=4,known_realized_drawdown_usd=float(drawdown),net_total=None,operations=len([i for i in p['incidents'] if i['scope']=='OPERATIONS']),api_reviews=5,evidence=evidence,new_api_requests=0,new_llm_calls=0,new_backtests=0)
    (HERE/'artifacts/performance_audit.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8');print(json.dumps({k:v for k,v in result.items() if k not in ['checks','evidence']}|dict(checks=len(checks)),ensure_ascii=False));return result['all_pass']
if __name__=='__main__':raise SystemExit(0 if run() else 1)
