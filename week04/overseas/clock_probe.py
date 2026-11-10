"""Read-only empirical bar timestamp calibration, reusing Week03's verifier."""
import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import time
from .api import ReadClient
from week03.archive.src.data.nh_master import fetch_master
from week03.archive.src.data.nh_stream import verify_bar_clock


def capture(directory, seconds=200, roots=None):
    if not 180 <= seconds <= 600:
        raise ValueError('calibration_duration_180_to_600_seconds')
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    if roots is None:
        master = fetch_master()
        codes = {r['comd']:r['code'] for r in master['selected_rows']}
    else:
        from .catalog import fetch_catalog
        catalog,_=fetch_catalog()
        if len(roots)!=2 or len(set(roots))!=2 or not set(roots)<=catalog.keys():
            raise ValueError('two_verified_master_roots_required')
        codes={r:catalog[r]['code'] for r in roots}
    client = ReadClient(); client.connect()
    records = []
    deadline = time.monotonic()+seconds
    with (directory/'capture.jsonl').open('x',encoding='utf-8') as stream:
        while time.monotonic() < deadline:
            for code in codes.values():
                at = datetime.now(timezone(timedelta(hours=9)))
                body = client.chart(code, at-timedelta(days=1), at, count=5)
                record = {'api':'chart-minute','symbol':code,'received_at':client.last_received.isoformat(),'raw':body}
                records.append(record)
                stream.write(json.dumps(record)+'\n');stream.flush()
            time.sleep(min(10,max(0,deadline-time.monotonic())))
    sha = hashlib.sha256((directory/'capture.jsonl').read_bytes()).hexdigest()
    evidence = verify_bar_clock(records,capture_sha256=sha,symbols=codes)
    (directory/'clock.json').write_text(json.dumps(evidence,indent=2),encoding='utf-8')
    print(json.dumps(evidence,indent=2))


if __name__ == '__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',required=True);p.add_argument('--duration',type=int,default=200)
    p.add_argument('--pair',help='Optional verified roots, e.g. M2K/MYM')
    args=p.parse_args()
    try:capture(args.output,args.duration,args.pair.split('/') if args.pair else None)
    except Exception as exc:
        print(json.dumps({'status':'BLOCKED','error_type':type(exc).__name__,'orders_sent':0}))
        raise SystemExit(1) from None
