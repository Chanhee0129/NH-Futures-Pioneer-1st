from __future__ import annotations
import csv, hashlib, json, os, sqlite3, time, re
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
HOST = ROOT.parents[2]
# Share the existing account lock on this machine. A clone must not create a
# second order worker for the same configured DEMO account.
LEGACY_LOCKS = Path(os.environ.get('NH_SHARED_LOCK_DIR', str(HOST/'.local/account_locks')))
SHARED_LOCKS = LEGACY_LOCKS if LEGACY_LOCKS.exists() else Path.home()/'NHFutures/runtime/locks'
KST, CT, UTC = ZoneInfo('Asia/Seoul'), ZoneInfo('America/Chicago'), timezone.utc
PRIVATE, RUN, OUT = ROOT/'private', ROOT/'runtime', ROOT/'artifacts'
for p in (PRIVATE, RUN, OUT, ROOT/'frozen', RUN/'logs', RUN/'screenshots'): p.mkdir(parents=True, exist_ok=True)
D = Decimal
EXPERIMENT = 'E2A-GLOBAL2-20261207'
EXECUTION_STRATEGY = 'global'
ENTRY_DATES = ('2026-12-07','2026-12-08','2026-12-09')
EXIT_DATE = '2026-12-10'
ASSETS = {'ZT':dict(tick='0.00390625',multiplier='2000',fee_round='5'),
          'MES':dict(tick='0.25',multiplier='5',fee_round='2.50')}

def now(): return datetime.now(UTC)
def iso(t=None): return (t or now()).isoformat()
def dt(s):
    s=str(s).replace('Z','+00:00');s=re.sub(r'\.(\d+)',lambda m:'.'+m.group(1)[:6].ljust(6,'0'),s)
    return datetime.fromisoformat(s)
def at(day, clock='08:30:00'): return datetime.fromisoformat(day+'T'+clock).replace(tzinfo=KST)
def read(p, default=None):
    p=Path(p)
    return json.loads(p.read_text(encoding='utf-8-sig')) if p.exists() else default
def canonical(x): return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(',',':'),default=str,allow_nan=False)
def digest(x): return hashlib.sha256(canonical(x).encode()).hexdigest()
def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def write(p,x):
    p=Path(p);p.parent.mkdir(parents=True,exist_ok=True)
    tmp=p.with_name(p.name+'.'+str(os.getpid())+'.tmp')
    tmp.write_text(json.dumps(x,ensure_ascii=False,indent=2,default=str,allow_nan=False)+'\n',encoding='utf-8');os.replace(tmp,p)
def rows(p):
    with Path(p).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def csvout(p,rs,fields=None):
    rs=list(rs);fields=fields or list(dict.fromkeys(k for r in rs for k in r));Path(p).parent.mkdir(parents=True,exist_ok=True)
    with Path(p).open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields or ['status'],extrasaction='ignore');w.writeheader()
        for r in rs:w.writerow({k:(' '+str(v) if isinstance(v,str) and v.startswith(('=','+','-','@')) else v) for k,v in r.items()})
def sign(v): return 1 if v>0 else -1 if v<0 else 0
def contract(asset, day):
    t=at(day)
    for year in (t.year,t.year+1):
        for month,letter in ((3,'H'),(6,'M'),(9,'U'),(12,'Z')):
            first=datetime(year,month,1,tzinfo=KST)
            friday=first+timedelta(days=(4-first.weekday())%7+14)
            roll=friday-timedelta(days=8) if asset=='MES' else first-timedelta(days=14)
            if t<roll:return f'{asset}{letter}{year%100:02d}'
    raise ValueError('OUTSIDE_CALENDAR')
def session_open(t):
    c=t.astimezone(CT);m=c.hour*60+c.minute;w=c.weekday()
    if w==5 or (w==6 and m<1020) or (w==4 and m>=960) or 960<=m<1020:return False
    # Explicit supported period: outside this audited calendar fail closed.
    return '2026-11-29'<=str(c.date())<='2026-12-18'
def next_session(t):
    for n in range(1,9):
        out=t+timedelta(days=n)
        if session_open(out):return out
    raise ValueError('NEXT_SESSION_UNVERIFIED')

class Store:
    def __init__(self,path=None):
        self.path=Path(path or RUN/'ledger.sqlite3');self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.conn() as c:
            c.executescript('''CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY AUTOINCREMENT,at TEXT,kind TEXT,body TEXT);
            CREATE TABLE IF NOT EXISTS once(key TEXT PRIMARY KEY,body TEXT);
            CREATE TABLE IF NOT EXISTS intents(key TEXT PRIMARY KEY,body TEXT,state TEXT,broker_id TEXT);
            CREATE TABLE IF NOT EXISTS positions(asset TEXT PRIMARY KEY,body TEXT);
            CREATE TABLE IF NOT EXISTS kv(key TEXT PRIMARY KEY,body TEXT);''')
    def conn(self):
        c=sqlite3.connect(self.path,timeout=5);c.row_factory=sqlite3.Row;c.execute('PRAGMA journal_mode=WAL');c.execute('PRAGMA synchronous=FULL');return c
    def event(self,kind,**body):
        with self.conn() as c:cur=c.execute('INSERT INTO events(at,kind,body) VALUES(?,?,?)',(iso(),kind,canonical(body)));return cur.lastrowid
    def claim(self,key,body):
        try:
            with self.conn() as c:c.execute('INSERT INTO once VALUES(?,?)',(key,canonical(body)))
            return True
        except sqlite3.IntegrityError:return False
    def set(self,key,body):
        with self.conn() as c:c.execute('INSERT OR REPLACE INTO kv VALUES(?,?)',(key,canonical(body)))
    def get(self,key,default=None):
        with self.conn() as c:r=c.execute('SELECT body FROM kv WHERE key=?',(key,)).fetchone()
        return json.loads(r[0]) if r else default
    def events(self):
        with self.conn() as c:return [dict(seq=r['seq'],at=r['at'],kind=r['kind'],**json.loads(r['body'])) for r in c.execute('SELECT * FROM events ORDER BY seq')]
    def intent(self,key,body):
        with self.conn() as c:c.execute('INSERT INTO intents VALUES(?,?,?,NULL)',(key,canonical(body),'PREPARED'))
    def update_intent(self,key,state,broker_id=None):
        with self.conn() as c:c.execute('UPDATE intents SET state=?,broker_id=COALESCE(?,broker_id) WHERE key=?',(state,broker_id,key))
    def intents(self):
        with self.conn() as c:return [dict(key=r['key'],state=r['state'],broker_id=r['broker_id'],**json.loads(r['body'])) for r in c.execute('SELECT * FROM intents')]
    def positions(self):
        with self.conn() as c:return {r['asset']:json.loads(r['body']) for r in c.execute('SELECT * FROM positions')}
    def position(self,asset,body):
        with self.conn() as c:
            if body is None:c.execute('DELETE FROM positions WHERE asset=?',(asset,))
            else:c.execute('INSERT OR REPLACE INTO positions VALUES(?,?)',(asset,canonical(body)))

@contextmanager
def process_lock(name='account'):
    import msvcrt
    shared=SHARED_LOCKS;shared.mkdir(parents=True,exist_ok=True)
    p=shared/(name+'.lock');f=p.open('a+b');f.seek(0)
    if p.stat().st_size==0:f.write(b'0');f.flush()
    f.seek(0)
    try:msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
    except OSError:f.close();raise RuntimeError('ALREADY_RUNNING')
    try:yield
    finally:f.seek(0);msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1);f.close()

def theoretical_pnl(asset,direction,entry,exit):
    s=ASSETS[asset];gross=D(direction)*(D(exit)-D(entry))*D(s['multiplier']);fee=D(s['fee_round']);slip=2*D(s['tick'])*D(s['multiplier'])
    return dict(gross=str(gross),commission=str(fee),slippage=str(slip),net=str(gross-fee-slip))
