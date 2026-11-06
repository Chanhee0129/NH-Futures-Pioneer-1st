"""Explicit, bounded market-read probe; no automatic CLOB retry or orders."""
import argparse
from datetime import timedelta
import hashlib
import json
from pathlib import Path
import time
from ..common import write_json, iso, stamp
from ..execution.nh_demo import safe_data
from .collection import MarketOnlyNH, chart_request, utcnow, quote_quality
from .diagnostics import diagnose
from .nh_stream import verify_bar_clock, bar_start


def analyze_capture(path):
    path=Path(path)
    records=[json.loads(s) for s in path.read_text(encoding='utf-8').splitlines()]
    evidence=verify_bar_clock(records,capture_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                              symbols={'MCL':'MCLZ26'})
    delayed=[]
    for record in records:
        if record['api']!='chart-minute':continue
        rows=record['raw'].get('Occurs1',[])
        if not rows:continue
        latest=max(bar_start(r) for r in rows)
        age=(stamp(record['received_at'])-latest).total_seconds()
        if age>=62:
            delayed.append({'received_at':record['received_at'],
                'latest_label_as_KST_start':iso(latest),'seconds_since_start':age})
    return evidence, {'strict_status':evidence['status'],
        'mutable_current_bars':evidence['instruments']['MCL']['mutable_current_bars'],
        'stabilized_after_close':evidence['instruments']['MCL']['stabilized_after_close'],
        'official_start_end_definition':'NOT_VERIFIED',
        'production_normalization':'BLOCKED_UNLESS_STRICT_EVIDENCE_PASSES',
        'delayed_snapshots':delayed,'orders':0}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--seconds',type=int,default=240)
    p.add_argument('--analyze',type=Path,help='Offline only: analyze an existing capture')
    args=p.parse_args()
    if not 180<=args.seconds<=600:p.error('seconds must be 180..600')
    args.output.mkdir(parents=True,exist_ok=False)
    if args.analyze:
        evidence,analysis=analyze_capture(args.analyze)
        write_json(args.output/'bar_semantics.json',evidence)
        write_json(args.output/'clock_analysis.json',analysis);return
    write_json(args.output/'polymarket_diagnosis.json',diagnose())
    api=MarketOnlyNH(enable_demo_orders=False);api.connect()
    contracts=[]
    requests=[('product-detail',{'nxt_key':'','fut_opt_div_cd':'F','prd_grp_cd':'FG6',
        'exch_cd':'CME','cur_cd':'USD','sett_cd':'','prd_cd':'','prd_nm':''})]
    for symbol in ('MCLZ26','MCLF27'):
        requests.extend([('product-expiry',{'nxt_key':'','rem_dy':'999','sym':symbol,
            'fut_opt_div_cd':'F'}),('bid-price',{'exch_cd':'FCME','sym':symbol})])
    for name,payload in requests:
        raw=api.read(name,payload)
        contracts.append({'api':name,'request':payload,'sent_at':api.last_sent,
            'received_at':iso(api.last_received),'raw':safe_data(raw,api._secrets),
            'source':'NH_DEMO_MARKET_READ','data_kind':'REAL'})
    write_json(args.output/'contracts.json',contracts)
    deadline=time.monotonic()+args.seconds
    capture=args.output/'mcl_bar_capture.jsonl'
    with capture.open('x',encoding='utf-8',newline='\n') as out:
        while time.monotonic()<deadline:
            start=time.monotonic()
            for name,payload in [('chart-minute',chart_request('MCLZ26',utcnow())),
                ('bid-price',{'exch_cd':'FCME','sym':'MCLZ26'})]:
                raw=api.read(name,payload)
                row={'api':name,'symbol':'MCLZ26','sent_at':api.last_sent,
                    'received_at':iso(api.last_received),'raw':safe_data(raw,api._secrets),
                    'source':'NH_DEMO_MARKET_READ','data_kind':'REAL'}
                out.write(json.dumps(row,ensure_ascii=False)+'\n');out.flush()
            time.sleep(max(0,5-(time.monotonic()-start)))
    evidence,analysis=analyze_capture(capture)
    write_json(args.output/'bar_semantics.json',evidence)
    write_json(args.output/'clock_analysis.json',analysis)
    print(json.dumps({'status':evidence['status'],'orders':0}))


if __name__=='__main__':main()
