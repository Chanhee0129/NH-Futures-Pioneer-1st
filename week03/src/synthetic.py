"""Deterministic invented prices; no factual election observations."""
import json
from datetime import timedelta
from pathlib import Path
from .common import stamp, iso
from .instruments import trade_symbol

def mes(n):
    if n<20: return 5000+.25*(n%2)
    if n<25: return 5003+.25*(n-20)
    if n<40: return 4998+.25*(n%2)
    if n<45: return 4995-.25*(n-40)
    return 5002+.25*(n%2)

def fixture():
    start=stamp("2026-11-04T08:40:00+09:00")
    rows=[]
    def add(e,at):
        rows.append({**e,"id":"synthetic-"+str(len(rows)),"received_at":iso(at),
                     "observed_at":iso(at),"source":"deterministic_fixture_v1","data_kind":"SYNTHETIC"})
    for n in range(75):
        at=start+timedelta(minutes=n)
        for sec in range(0,60,5):
            now=at+timedelta(seconds=sec)
            if sec%15==0:
                p=.50 if n<20 else .54 if n<40 else .49
                add({"kind":"probability","market_id":"SYNTHETIC-SENATE","token_id":"SYNTHETIC-YES",
                     "outcome":"Yes","bid":p-.005,"ask":p+.005,"active":True,"closed":False,"accepting_orders":True},now)
            for symbol,price in (("MES",mes(n)),("MNQ",20000+4*(mes(n)-5000))):
                add({"kind":"quote","symbol":symbol,"bid":price,"ask":price+.25,"session_open":True},now+timedelta(milliseconds=100))
            if sec==0:
                for symbol,price in (("MNQ",20000+4*(mes(n)-5000)),("MES",mes(n))):
                    add({"kind":"bar","symbol":symbol,"start":iso(at-timedelta(minutes=1)),
                         "end":iso(at),"open":price,"high":price+.5,"low":price-.5,
                         "close":price,"complete":True,"timestamp_semantics_verified":True},
                        now+timedelta(milliseconds=200))
    return sorted(rows,key=lambda e:stamp(e["received_at"]))

def commodity_fixture():
    """Invented MCL data; not observations of oil, war news or election results."""
    start=stamp('2026-11-04T08:40:00+09:00')
    rows=[]
    for original in fixture():
        if original.get('symbol') == 'MNQ':
            continue
        e=dict(original)
        n=int((stamp(e['received_at'])-start).total_seconds()//60)
        if n<20: price=80+.01*(n%2)
        elif n<25: price=80.04+.01*(n-20)
        elif n<40: price=79.98+.01*(n%2)
        elif n<45: price=79.95-.01*(n-40)
        else: price=80.05+.01*(n%2)
        price=round(price,2)
        if e['kind']=='quote':
            e.update(symbol='MCL',bid=price,ask=round(price+.01,2))
        elif e['kind']=='bar':
            e.update(symbol='MCL',open=price,high=round(price+.02,2),low=round(price-.02,2),close=price)
        e.update(id='synthetic-mcl-'+str(len(rows)),source='deterministic_MCL_fixture_v1')
        rows.append(e)
    return rows


def write_fixture(path, config=None):
    with Path(path).open("x",encoding="utf-8",newline='\n') as f:
        for e in commodity_fixture() if config and trade_symbol(config)=='MCL' else fixture():
            f.write(json.dumps(e,sort_keys=True)+"\n")
