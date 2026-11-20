"""Read-only NH/ONS collection. Run from repository root with python -m week05_old.collect_data."""
from __future__ import annotations

import argparse
import asyncio
from datetime import date, datetime, timezone
import json
from pathlib import Path
from week05_old.data.feasibility.common import DemoClient, ALLOWED, dump, response_rows, response_status, now
from week05_old.data.feasibility.verify_nh_market_data import master, reference, instruments, chart_body, live


def backfill(client, picks, since, max_pages):
    path=client.out/'extended_backfill.json'
    summaries = json.loads(path.read_text(encoding='utf-8')) if path.exists() else []
    for pick in picks:
        key, seen, count, oldest = '99999999', set(), 0, None
        previous=[c for c in client.log if c.get('label','').startswith('extended:'+pick['symbol']+':')]
        if previous:
            last=previous[-1]
            key=str(last.get('response',{}).get('nxt_key') or '').strip()
            if not key or set(key)=={'9'}:
                continue
        reason = 'PAGE_BUDGET_REACHED'
        for page in range(max_pages):
            body = chart_body(pick['symbol'], pick['exchange'], since, qty=495,
                              start='000000', end='235959', key=key)
            data, rec = client.call('/trade/v1/overseas/chart-minute', body,
                                   label=f"extended:{pick['symbol']}:{page}")
            rows = response_rows(data)
            count += len(rows)
            if not rows:
                reason = response_status(data, rec)
                break
            oldest = min(str(r['occurs1_ref_dt']) + str(r['occurs1_exch_tm']).zfill(6) for r in rows)
            if oldest[:8] <= since.strftime('%Y%m%d'):
                reason = 'TARGET_REACHED'; break
            new = str(data.get('nxt_key') or '').strip()
            if not new or set(new) == {'9'}:
                reason = 'SERVER_CURSOR_END'; break
            if new in seen or new == key:
                reason = 'REPEATING_CURSOR'; break
            seen.add(new); key = new
        summaries=[s for s in summaries if s['symbol']!=pick['symbol']]
        summaries.append(dict(symbol=pick['symbol'], pages=len(previous)+page+1, rows=sum(len(response_rows(c.get('response',{}))) for c in previous)+count, oldest_raw=oldest,
                              stop_reason=reason, requested_since=since.isoformat(),
                              historical_active_contract='NOT_VERIFIED', retention_maximum='NOT_VERIFIED'))
        dump(client.out/'extended_backfill.json', summaries)
    return summaries


def account_probe(client):
    paths = ('open-interest', 'order-history', 'deposit')
    ALLOWED.update(('POST', '/trade/v1/overseas/'+p) for p in paths)
    day = datetime.now(timezone.utc).astimezone(__import__('zoneinfo').ZoneInfo('Asia/Seoul')).strftime('%Y%m%d')
    result = {}
    for name, body in [('open-interest', {'nxt_key':''}),
                       ('order-history', {'nxt_key':'', 'inq_div':'0', 'trd_div_cd':'0', 'prd_cd':''}),
                       ('deposit', {'biz_dt':day,'cur_cd':'USD','cvs_div':'1'})]:
        data, rec = client.call('/trade/v1/overseas/'+name, body, label='readonly_account:'+name)
        result[name] = {'http_status':rec['http_status'], 'business_error':data.get('errorCode') or data.get('err_cd'),
                        'rows':len(response_rows(data)), 'next_page_present':bool(str(data.get('nxt_key') or '').strip()),
                        'received_at':rec['received_at']}
    result['order_submission'] = 'NOT_PERFORMED'
    dump(client.out/'account_summary.json', result)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--phase', choices=['probe','backfill','live','events','details'], default='probe')
    p.add_argument('--out', type=Path, default=Path('week05_old/runtime/fresh'))
    p.add_argument('--since', type=date.fromisoformat, default=date(2026,5,18))
    p.add_argument('--max-pages', type=int, default=120)
    p.add_argument('--seconds', type=float, default=130)
    p.add_argument('--symbol', choices=['M6BZ26','6BZ26','MGCZ26'])
    args=p.parse_args()
    if not 1 <= args.max_pages <= 500 or not 1 <= args.seconds <= 600:
        p.error('bounded page/seconds budget required')
    if args.phase == 'events':
        from week05_old.data.feasibility.verify_event_sources import PublicSources, collect_ons, providers
        fetch=PublicSources(args.out)
        collect_ons(fetch,args.since,datetime.now(timezone.utc).date())
        providers(fetch,args.since,datetime.now(timezone.utc).date())
        return
    client=DemoClient(args.out,budget=3*args.max_pages+40)
    status=client.authenticate()
    if status != 'PASS':
        dump(args.out/'blocked.json',{'status':status,'orders_sent':0}); return
    if args.phase == 'probe':
        instruments(client)
        account_probe(client)
        return
    picks=json.loads((args.out/'selected_instruments.json').read_text(encoding='utf-8'))
    if args.symbol:
        picks=[p for p in picks if p.get('symbol')==args.symbol]
    if args.phase=='details':
        for pick in picks:
            client.call('/trade/v1/overseas/product-expiry',{'nxt_key':'','rem_dy':'2000','sym':pick['symbol'],'fut_opt_div_cd':'F'},label='expiry:'+pick['symbol'])
            body=chart_body(pick['symbol'],pick['exchange'],datetime.now(timezone.utc).date(),qty=20,start='000000',end='235959')
            body['dcnt']='5'
            client.call('/trade/v1/overseas/chart-minute',body,label='five_minute:'+pick['symbol'])
    elif args.phase == 'backfill':
        backfill(client,picks,args.since,args.max_pages)
    else:
        asyncio.run(live(client,picks,args.seconds,True))


if __name__=='__main__':
    main()
