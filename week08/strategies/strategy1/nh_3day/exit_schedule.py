"""Audited, dated change for the two existing Dec8 DEMO positions only."""
from .common import *

def advance_existing_exits(store,clock=now):
    t=clock();target=at('2026-12-09','08:30:00');old_time=at('2026-12-09','08:35:00')
    if str(t.astimezone(KST).date())!='2026-12-09' or t>=target:raise RuntimeError('EARLY_EXIT_CHANGE_WINDOW_CLOSED')
    with store.conn() as c:
        c.execute('BEGIN IMMEDIATE')
        key='existing-exit-0830:2026-12-09'
        if c.execute('select 1 from once where key=?',(key,)).fetchone():return dict(status='ALREADY_APPLIED')
        rows=c.execute('select asset,body from positions order by asset').fetchall()
        if {r['asset'] for r in rows}!={'MES','ZT'}:raise RuntimeError('EXPECTED_TWO_EXISTING_POSITIONS')
        intents=[dict(json.loads(r['body']),state=r['state']) for r in c.execute('select body,state from intents')]
        if any(i['state'] in ('PREPARED','SENT_UNKNOWN','ACCEPTED','PARTIAL','CANCEL_UNKNOWN') for i in intents):raise RuntimeError('UNRESOLVED_ORDER')
        if any(i['date']=='2026-12-09' for i in intents):raise RuntimeError('TODAY_ORDER_ALREADY_EXISTS')
        changes=[]
        for r in rows:
            p=json.loads(r['body']);asset=r['asset']
            if p.get('contract')!={'MES':'MESZ26','ZT':'ZTH27'}[asset] or p.get('direction')!=-1 or p.get('quantity')!=1 or dt(p.get('next_exit'))!=old_time:raise RuntimeError('EXISTING_POSITION_CHANGED')
            # Directly verify the owned entry key, rather than matching symbol alone.
            owned=c.execute('select body,state from intents where key=?',(p.get('entry_key'),)).fetchone()
            data=json.loads(owned['body']) if owned else {}
            if not owned or owned['state']!='FILLED' or data.get('date')!='2026-12-08' or data.get('kind')!='ENTRY' or any(data.get(k)!=p.get(k) for k in ['asset','contract','direction','quantity']):raise RuntimeError('OWNED_DEC8_ENTRY_NOT_CONFIRMED')
            updated=dict(p,next_exit=target.isoformat())
            changes.append(dict(asset=asset,contract=p['contract'],quantity=1,old_next_exit=p['next_exit'],new_next_exit=updated['next_exit']))
            c.execute('update positions set body=? where asset=?',(canonical(updated),asset))
        body=dict(date='2026-12-09',reason='USER_REQUEST_0830_EXISTING_EXIT_AND_PARALLEL_STRATEGY',changes=changes,entry_start='08:35:00',entry_deadline='09:10:00',future_position_exit_rule_unchanged=True)
        c.execute('insert into once(key,body) values(?,?)',(key,canonical(body)))
        c.execute('insert into events(at,kind,body) values(?,?,?)',(iso(t),'EXISTING_EXIT_TIME_AMENDED',canonical(body)))
    return dict(status='APPLIED',**body)
