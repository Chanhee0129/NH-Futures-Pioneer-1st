"""Portable constants and frozen source helpers; all data paths are supplied explicitly."""
from pathlib import Path
import hashlib
import json
import pandas as pd
import numpy as np
from .session_calendar import is_open, session_date, exchange_trade_date, next_open_date

START = pd.Timestamp('2026-09-01')
END = pd.Timestamp('2026-11-29')
FROZEN = Path(__file__).resolve().parent / 'frozen'
SPECS = {'ZT': dict(tick=.00390625, multiplier=2000, tick_value=7.8125, commission_side=2.5),
         'MES': dict(tick=.25, multiplier=5, tick_value=1.25, commission_side=1.25)}
NAMES = {'P-Price': '선물 가격 추세', 'S': '통계로 관계와 방향 선정',
         'H-Rank': 'LLM으로 관계 선정', 'H-Sign': 'LLM으로 방향 판단',
         'H-Full': 'LLM으로 관계와 방향 판단'}
def read(p):return json.loads(Path(p).read_text(encoding='utf-8-sig'))

def sha(p):
 h=hashlib.sha256()
 with Path(p).open('rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
 return h.hexdigest()

def cutoff(d):return (pd.Timestamp(d).tz_localize('Asia/Seoul')+pd.Timedelta(hours=8,minutes=30)).tz_convert('UTC')

def longest(mask):
 best=(0,0);start=0
 for i,ok in enumerate(list(mask)+[False]):
  if not ok:
   if i-start>best[1]-best[0]:best=(start,i)
   start=i+1
 return best

def family(m):
 f=m['_family'];s=m['_series_requested'].removeprefix('KX')
 return {'FEDFUNDSYEAR':'FED_ANNUAL_LEVEL','RATECUTS':'FED_ANNUAL_CUT_COUNT','RATEHIKE':'FED_ANNUAL_HIKE_COUNT'}.get(s,f) if f=='FED_YEAR' else f

def event_id(m):
 f=family(m);s=m['event_ticker'].split('-',1)[-1]
 if f in ['CPI_MOM','CPI_YOY','CORE_CPI_MOM','CORE_CPI_YOY']:return 'CPI_RELEASE:'+s
 if f in ['UNEMPLOYMENT','PAYROLLS']:return 'JOBS_RELEASE:'+s
 if f in ['FED_LEVEL','FED_DECISION']:return 'FOMC:'+s
 if f.startswith('FED_ANNUAL_'):return 'FED_YEAR:'+s[:2]
 return f+':'+s

def contract(asset,date):
 d=pd.Timestamp(date)
 for year in [d.year,d.year+1]:
  for month,letter in [(3,'H'),(6,'M'),(9,'U'),(12,'Z')]:
   first=pd.Timestamp(year=year,month=month,day=1);friday=first+pd.Timedelta(days=(4-first.weekday())%7+14)
   roll=(friday-pd.Timedelta(days=8)) if asset=='MES' else first-pd.Timedelta(days=14)
   if d<roll:return f'{asset}{letter}{year%100:02}'
 raise ValueError('contract calendar exhausted')

def first_bar(bars,symbol,date,time=None):
 date=pd.Timestamp(date);goal=cutoff(date)+pd.Timedelta(minutes=5) if time is None else (date+pd.Timedelta(hours=time.hour,minutes=time.minute)).tz_localize('Asia/Seoul').tz_convert('UTC')
 if not is_open(goal,'MES' if symbol.startswith('MES') else 'ZT'):return None
 close=(date+pd.Timedelta(hours=16)).tz_localize('America/Chicago').tz_convert('UTC');s=bars[(bars.symbol==symbol)&bars.valid&(bars.start_utc>=goal)&(bars.start_utc<close)]
 if len(s):s=s[s.start_utc.map(lambda t:is_open(t,'MES' if symbol.startswith('MES') else 'ZT') and session_date(t)==date)]
 return s.iloc[0] if len(s) else None

def coverage(bars):
 rows=[]
 for date in pd.date_range(START,END):
  for asset in ['ZT','MES']:
   symbol=contract(asset,date);goal=cutoff(date)+pd.Timedelta(minutes=5);opened=is_open(goal,asset);e=first_bar(bars,symbol,date);clock=e.start_utc.tz_convert('Asia/Seoul') if e is not None else None;n=next_open_date(date,asset,clock);x=first_bar(bars,symbol,n,clock) if opened else None
   reason='CME_CLOSED_NO_ENTRY' if not opened else 'ENTRY_PRICE_MISSING' if e is None else 'EXIT_SAME_CONTRACT_MISSING' if x is None else 'AVAILABLE'
   rows.append(dict(date=str(date.date()),asset=asset,contract=symbol,target_session=opened,decision_chicago=goal.tz_convert('America/Chicago').isoformat(),exchange_trade_date=str(exchange_trade_date(goal).date()) if opened else None,next_session=str(n.date()),entry_time=e.start_utc.isoformat() if e is not None else None,entry_open=e.open if e is not None else np.nan,entry_volume=e.volume if e is not None else np.nan,entry_delay_min=(e.start_utc-cutoff(date)).total_seconds()/60 if e is not None else np.nan,entry_nh_business_date=str(e.business_date.date()) if e is not None else None,exit_time=x.start_utc.isoformat() if x is not None else None,exit_open=x.open if x is not None else np.nan,exit_volume=x.volume if x is not None else np.nan,price_pair_valid=reason=='AVAILABLE',reason=reason,quote_available=False))
 return pd.DataFrame(rows)

def previous_open(date,asset):
    d=pd.Timestamp(date)
    for i in range(1,11):
        x=d-pd.Timedelta(days=i)
        if is_open(cutoff(x)+pd.Timedelta(minutes=5),asset):return x
    raise ValueError('No prior open session')

def completed_close(bars,symbol,date):
    limit=cutoff(date);day=pd.Timestamp(date);asset='MES' if symbol.startswith('MES') else 'ZT'
    z=bars[bars.symbol.eq(symbol)&bars.valid&(bars.start_utc+pd.Timedelta(minutes=5)<=limit)&bars.start_utc.ge(limit-pd.Timedelta(hours=24))]
    z=z[z.start_utc.map(lambda t:session_date(t)==day and is_open(t,asset))]
    return z.iloc[-1] if len(z) else None
