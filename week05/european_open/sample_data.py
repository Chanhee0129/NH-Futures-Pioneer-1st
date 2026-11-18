"""Synthetic fixtures only. NEVER present this as observed NH/CME market data."""
from __future__ import annotations
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import argparse
import csv
import random
from pathlib import Path
from .core import LONDON


def make_synthetic(output,days=120,seed=17,kind="breakout"):
    """Generate reproducible synthetic minute bars for software tests, NOT strategy evidence."""
    rng=random.Random(seed);output=Path(output);output.mkdir(parents=True,exist_ok=True)
    p_bars=output/'synthetic_mgc_bars.csv';p_sessions=output/'synthetic_sessions.csv'
    with p_bars.open('w',newline='',encoding='utf8') as fb,p_sessions.open('w',newline='',encoding='utf8') as fs:
        bw=csv.DictWriter(fb,fieldnames=['timestamp_utc','symbol','open','high','low','close','volume','market_available_at_utc','timestamp_verified'])
        sw=csv.DictWriter(fs,fieldnames=['london_date','symbol','contract_verified','lse_open_verified','macro_calendar_verified','macro_event'])
        bw.writeheader();sw.writeheader();d=date(2026,1,5);created=0
        while created<days:
            if d.weekday()>=5:d+=timedelta(days=1);continue
            t=datetime.combine(d,datetime.min.time(),LONDON).replace(hour=8).astimezone(timezone.utc)
            direction=1 if created%2==0 else -1
            price=2700+created*.3
            for i in range(91):
                minute=t-timedelta(minutes=30)+timedelta(minutes=i)
                opening_phase=i-30
                trend=direction if 36<=i<60 else 0
                # Controlled returns for exercising fills; no relationship to real data.
                move=(0.02*trend if kind=='breakout' else 0)+rng.uniform(-.025,.025)
                if i==36:move+=direction*.5
                if i==37:move+=direction*.25
                if kind=='fade' and i==38:move-=direction*1
                op=price;cl=round(op+move,4)
                hi=max(op,cl)+0.035;lo=min(op,cl)-0.035
                bw.writerow({'timestamp_utc':minute.isoformat(),'symbol':'MGCZ26',
                    'open':round(op,4),'high':round(hi,4),'low':round(lo,4),'close':cl,
                    'volume':30+(10 if i>=30 else 0)+rng.randrange(10),
                    'market_available_at_utc':(minute+timedelta(minutes=1,seconds=2)).isoformat(),
                    'timestamp_verified':'true'})
                price=cl
            sw.writerow({'london_date':d.isoformat(),'symbol':'MGCZ26',
                'contract_verified':'true','lse_open_verified':'true',
                'macro_calendar_verified':'true','macro_event':'false'})
            d+=timedelta(days=1);created+=1
    (output/'SYNTHETIC_ONLY.txt').write_text('100% SYNTHETIC. NOT HISTORICAL OR LIVE NH/CME DATA. FOR TESTING SOFTWARE ONLY.\n')
    return p_bars,p_sessions

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--out',type=Path,default=Path('week05/european_open/runtime/synthetic'))
    p.add_argument('--days',type=int,default=120)
    args=p.parse_args()
    a,b=make_synthetic(args.out,args.days)
    print('SYNTHETIC_ONLY',a,b)
