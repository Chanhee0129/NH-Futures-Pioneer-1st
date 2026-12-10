"""CME electronic session intervals, not Korean calendar weekdays.

08:35 KST is 18:35 CDT / 17:35 CST on the previous Chicago date.
Holiday afternoon halts do not close those evening observation points.
Exchange Trade Date is separate from NH business_date/session-date labels.
"""
import pandas as pd

def is_open(stamp, asset):
    t=pd.Timestamp(stamp).tz_convert('America/Chicago')
    wd=t.weekday();minute=t.hour*60+t.minute;day=str(t.date())
    if wd==5 or (wd==6 and minute<17*60) or (wd==4 and minute>=16*60):return False
    if 16*60<=minute<17*60:return False
    # Verified exchange-group holiday halts; no cash-market holiday inference.
    if day in ['2026-09-07','2026-11-26'] and 12*60<=minute<17*60:return False
    if day=='2026-11-27' and minute>=12*60+15:return False
    return True

def session_date(stamp):
    t=pd.Timestamp(stamp).tz_convert('America/Chicago')
    return pd.Timestamp(t.date())+pd.Timedelta(days=int(t.hour>=17))

def exchange_trade_date(stamp):
    d=session_date(stamp)
    # CME holiday order lifetime/Trade Date differ from the reopening date.
    if d==pd.Timestamp('2026-09-07'):return pd.Timestamp('2026-09-08')
    if d==pd.Timestamp('2026-11-26'):return pd.Timestamp('2026-11-27')
    return d

def next_open_date(date, asset='ZT', clock=None):
    d=pd.Timestamp(date)
    hour,minute=(8,35) if clock is None else (clock.hour,clock.minute)
    for n in range(1,11):
        x=d+pd.Timedelta(days=n)
        t=(x+pd.Timedelta(hours=hour,minutes=minute)).tz_localize('Asia/Seoul')
        if is_open(t,asset):return x
    raise ValueError('No verified next session in calendar horizon')
