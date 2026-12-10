"""Durable private transport evidence. No credentials or authorization headers."""
import hashlib,json,re,sqlite3,uuid
from pathlib import Path
from .common import PRIVATE,iso,canonical


def safe(value):
    if isinstance(value,dict):
        return {k:safe(v) for k,v in value.items() if not any(s in k.lower() for s in ('authorization','token','secret','appkey','app_key','ac_no','user_id','ip_addr','password'))}
    if isinstance(value,list):return [safe(v) for v in value]
    if isinstance(value,str):
        value=re.sub(r'Bearer\s+\S+','Bearer [REDACTED]',value,flags=re.I)
        return re.sub(r'eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+','[REDACTED_JWT]',value)
    return value


def error_detail(exc):
    # Internal guard codes are useful; arbitrary network text may contain secrets.
    message=str(exc)
    reason=message if re.fullmatch(r'[A-Z0-9_:.-]{1,180}',message) else type(exc).__name__
    frames=[];tb=exc.__traceback__
    while tb:
        frames.append(dict(file=Path(tb.tb_frame.f_code.co_filename).name,function=tb.tb_frame.f_code.co_name,line=tb.tb_lineno));tb=tb.tb_next
    return dict(exception_type=type(exc).__name__,reason=reason,traceback_frames=frames)


class Audit:
    def __init__(self,path=None):
        self.path=Path(path or PRIVATE/'transport_audit.sqlite3');self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.conn() as c:
            c.execute('CREATE TABLE IF NOT EXISTS audit(seq INTEGER PRIMARY KEY, at TEXT, intent_key TEXT, attempt TEXT, phase TEXT, body TEXT, previous_hash TEXT, record_hash TEXT)')
            c.execute('CREATE INDEX IF NOT EXISTS audit_intent ON audit(intent_key,seq)')
    def conn(self):
        c=sqlite3.connect(self.path,timeout=5);c.row_factory=sqlite3.Row;c.execute('PRAGMA journal_mode=WAL');c.execute('PRAGMA synchronous=FULL');return c
    def append(self,intent_key,attempt,phase,**body):
        at=iso();body=canonical(safe(body))
        with self.conn() as c:
            c.execute('BEGIN IMMEDIATE')
            row=c.execute('SELECT record_hash FROM audit WHERE attempt=? ORDER BY seq DESC LIMIT 1',(attempt,)).fetchone()
            previous=row[0] if row else ''
            h=hashlib.sha256(canonical([at,intent_key,attempt,phase,body,previous]).encode()).hexdigest()
            c.execute('INSERT INTO audit(at,intent_key,attempt,phase,body,previous_hash,record_hash) VALUES(?,?,?,?,?,?,?)',(at,intent_key,attempt,phase,body,previous,h))
        return h
    def events(self,intent_key):
        with self.conn() as c:rows=[dict(r) for r in c.execute('SELECT * FROM audit WHERE intent_key=? ORDER BY seq',(intent_key,))]
        heads={}
        for r in rows:
            if r['previous_hash']!=heads.get(r['attempt'],''):raise RuntimeError('AUDIT_CHAIN_BROKEN')
            h=hashlib.sha256(canonical([r['at'],r['intent_key'],r['attempt'],r['phase'],r['body'],r['previous_hash']]).encode()).hexdigest()
            if h!=r['record_hash']:raise RuntimeError('AUDIT_HASH_MISMATCH')
            heads[r['attempt']]=h;r['body']=json.loads(r['body'])
        return rows


def token():return uuid.uuid4().hex


def request_body(intent):
    return dict(qt_div_cd='3' if intent['kind']=='CANCEL' else '1',sym=intent['contract'],
                trd_div_cd='1' if intent['direction']==1 else '2',glb_ord_tp_cd='2',ord_qty='1',
                ord_pric=intent['price'],stop_pric='',org_ord_no=(intent.get('broker_id') or '0') if intent['kind']=='CANCEL' else '0')
