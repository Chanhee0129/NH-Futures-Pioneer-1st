"""Deterministic invented prices; no factual election observations."""
import json
from datetime import timedelta
from pathlib import Path
from .common import stamp, iso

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

def write_fixture(path):
    with Path(path).open("x",encoding="utf-8",newline='\n') as f:
        for e in fixture():
            f.write(json.dumps(e,sort_keys=True)+"\n")
