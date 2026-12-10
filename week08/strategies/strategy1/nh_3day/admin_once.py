"""One user-approved DEMO execution; legacy uncertainty is retained as a waiver."""
import argparse
from .common import *
from .nh import Broker,preflight,quote_price
from .execution import Engine
from .flexible import acquire_decision,preserve_waits,signal_fresh
from .admin_policy import approval_for

def final_account_check(b):
    snap=b.reconcile()
    checks={str(m):b.pages('order-history',dict(inq_div=str(m),trd_div_cd='0',prd_cd='')) for m in range(5)}
    checks['mes']=b.pages('order-history',dict(inq_div='0',trd_div_cd='2',prd_cd='MES'))
    checks['errors']=b.pages('order-error',dict(inq_dt='20261208'))
    if snap['positions'] or checks['3'] or checks['4']:raise RuntimeError('CURRENT_POSITION_OR_PENDING_ORDER')
    if any(r.get('occurs1_sym')=='MESZ26' for values in checks.values() for r in values):raise RuntimeError('MES_ORDER_RECORD_PRESENT')
    if any(D(str(o.get('occurs1_ord_rem_qty','0')))>0 for o in snap['orders']):raise RuntimeError('ACTIVE_ORDER_PRESENT')
    return snap,checks

def archive_waiver(store,legacy,approval):
    with store.conn() as c:
        c.execute('BEGIN IMMEDIATE')
        c.execute('CREATE TABLE IF NOT EXISTS admin_uncertainty_waivers(intent_key TEXT PRIMARY KEY,at TEXT,original_row TEXT,approval TEXT)')
        row=c.execute('SELECT key,body,state,broker_id FROM intents WHERE key=?',(legacy['key'],)).fetchone()
        if not row or row['state']!='SENT_UNKNOWN' or row['broker_id']:raise RuntimeError('LEGACY_STATE_CHANGED')
        c.execute('INSERT INTO admin_uncertainty_waivers VALUES(?,?,?,?)',(legacy['key'],iso(),canonical(dict(row)),canonical(approval)))
        c.execute("UPDATE intents SET state='ADMIN_WAIVED_UNCONFIRMED' WHERE key=?",(legacy['key'],))
        c.execute('INSERT INTO events(at,kind,body) VALUES(?,?,?)',(iso(),'ADMIN_UNCERTAINTY_WAIVER',canonical(dict(date='2026-12-08',asset='MES',status='ADMIN_WAIVED_UNCONFIRMED',reason='USER_EXPLICITLY_ACCEPTED_UNRESOLVED_LEGACY_NO_NONACCEPTANCE_CLAIM',original_state='SENT_UNKNOWN',approval_id=approval['id']))))

def run(aid):
    from .service import validate_policy,screenshot
    validate_policy();s=Store();approval=read(RUN/'admin_entry_approvals'/(aid+'.json'))
    intent=dict(date='2026-12-08',asset='MES',contract='MESZ26',kind='ENTRY',direction=-1,quantity=1,admin_approval_id=aid)
    if not approval_for(intent,now(),approval.get('account_hash')):raise RuntimeError('ADMIN_APPROVAL_INVALID')
    with process_lock('account'):
        if not s.claim('admin-run:'+aid,dict(at=iso())):raise RuntimeError('ADMIN_RUN_ALREADY_CLAIMED_NO_REPLAY')
        b=Broker(allow_orders=False);pre=preflight(b)
        if not b.allow_orders or pre.get('scope')!='S' or not pre['products']['MES']['eligible']:raise RuntimeError('MES_PREFLIGHT_FAILED')
        if b.binding['account_hash']!=approval['account_hash']:raise RuntimeError('ADMIN_ACCOUNT_MISMATCH')
        x=acquire_decision('2026-12-08',now());prior=read(RUN/'latest_signals/2026-12-08.json') or read(RUN/'signals/2026-12-08.json')
        x['decisions']=preserve_waits(x['decisions'],prior['decisions']);x['decision_hash']=digest(x['decisions'])
        write(RUN/'admin_signals'/(aid+'.json'),x)
        d=next(v for v in x['decisions'] if v['asset']=='MES' and v['strategy']=='per_product')
        if d['action']!='SELL' or not signal_fresh(d,now()):raise RuntimeError('LATEST_STRATEGY_SELL_NOT_VALID')
        write(RUN/'latest_signals/2026-12-08.json',x)
        s.event('ADMIN_LATEST_SIGNAL',date='2026-12-08',asset='MES',status=d['action'],reason=d['reason'],cutoff=x['cutoff'])
        snap,checks=final_account_check(b)
        write(PRIVATE/'admin_execution'/(aid+'_precheck.json'),dict(at=iso(),snapshot=snap,queries=checks))
        legacy=[i for i in s.intents() if i['key']==approval['legacy_intent_key']]
        if len(legacy)!=1 or any(i['state'] in ['PREPARED','SENT_UNKNOWN','ACCEPTED','PARTIAL','CANCEL_UNKNOWN'] and i['key']!=legacy[0]['key'] for i in s.intents()):raise RuntimeError('OTHER_UNRESOLVED_ORDER')
        if s.positions():raise RuntimeError('LOCAL_POSITION_PRESENT')
        with s.conn() as origin:
            backup=PRIVATE/'admin_execution'/(aid+'_ledger_before.sqlite3');backup.parent.mkdir(parents=True,exist_ok=True)
            if backup.exists():raise RuntimeError('ADMIN_BACKUP_ALREADY_EXISTS')
            with sqlite3.connect(backup) as dest:origin.backup(dest)
        archive_waiver(s,legacy[0],approval)
        e=Engine(s,b)
        result='NOT_ATTEMPTED'
        for seq in range(6):
            if not signal_fresh(d,now()):raise RuntimeError('LATEST_SIGNAL_EXPIRED')
            if e.unresolved() or s.positions():raise RuntimeError('NEW_UNRESOLVED_OR_POSITION')
            q=b.quote('MESZ26');price=quote_price(q,'MESZ26',-1,now(),dt(q['_received_at']))
            capacity=b.orderable('MESZ26',price)
            if capacity.get('cur_cd')!='USD' or D(capacity['new_sel_ord_psb_qty'])<1:raise RuntimeError('CAPACITY_BELOW_ONE')
            margin=D(pre['products']['MES']['specs'][0]['occurs1_ctr_mrgn_amt'])
            if margin<=0 or margin>D(snap['deposit']['ord_psb_amt']):raise RuntimeError('MARGIN_INSUFFICIENT')
            # Refresh immediately before preparation; no accepted order is ever chased.
            q=b.quote('MESZ26');price=quote_price(q,'MESZ26',-1,now(),dt(q['_received_at']))
            result=e.submit(dict(intent,price=str(price),signal_cutoff=x['cutoff'],admin_prepare_seq=seq))
            if result!='NOT_SENT':break
            reasons=[v for v in s.events() if v['kind']=='ORDER_NOT_SENT' and v.get('asset')=='MES']
            if not reasons or reasons[-1]['reason']!='QUOTE_CHANGED_BEFORE_TRANSMIT_NO_CHASE':break
            s.event('ADMIN_PRETRANSMIT_REFRESH',date='2026-12-08',asset='MES',reason='NO_HTTP_REQUEST_OCCURRED',prepare_seq=seq)
        s.event('ADMIN_EXECUTION_RESULT',date='2026-12-08',asset='MES',status=result,approval_id=aid)
        for _ in range(20):
            snap=e.reconcile()
            if s.positions().get('MES'):break
            owned=[i for i in s.intents() if i.get('admin_approval_id')==aid and i['state'] in ['ACCEPTED','PARTIAL']]
            if not owned:break
            time.sleep(2)
        pos=s.positions().get('MES')
        if pos:
            assert pos['quantity']==1 and pos['direction']==-1 and pos['contract']=='MESZ26'
            assert pos['next_exit']=='2026-12-09T08:35:00+09:00'
            s.event('ADMIN_POSITION_VERIFIED',date='2026-12-08',asset='MES',status='FILLED',price=pos['price'],quantity=1,next_exit=pos['next_exit'])
        write(OUT/'ADMIN_EXECUTION_RESULT.json',dict(at=iso(),result=result,position={k:pos.get(k) for k in ['asset','contract','direction','quantity','price','entry_time','next_exit']} if pos else None,
            legacy_state='ADMIN_WAIVED_UNCONFIRMED',nonacceptance_confirmed=False,approval_id=aid,order_http_calls=sum(c['path']=='/trade/v1/overseas/order' for c in b.calls)))
        screenshot('admin_mes_actual_result','2026-12-08')
        print(canonical(read(OUT/'ADMIN_EXECUTION_RESULT.json')))

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('approval_id');a=p.parse_args();run(a.approval_id)
