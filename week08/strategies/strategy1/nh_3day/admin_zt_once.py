"""Dec8 explicitly authorized ZT addition, one new DEMO transmission only."""
from .common import *
from .nh import Broker,preflight,quote_price
from .execution import Engine
from .admin_policy import approval_for
from .flexible import acquire_decision,preserve_waits,signal_fresh

def check_account(engine):
    snap=engine.reconcile();owned=engine.s.positions()
    if not engine.account_consistent(snap):raise RuntimeError('BROKER_LOCAL_ACCOUNT_MISMATCH')
    if engine.unresolved():raise RuntimeError('UNRESOLVED_ORDER_NO_EXCEPTION')
    if set(owned)!={'MES'} or owned['MES']['contract']!='MESZ26' or owned['MES']['direction']!=-1 or owned['MES']['quantity']!=1:raise RuntimeError('EXPECTED_MES_SHORT_ONE_REQUIRED')
    if any(D(str(o.get('occurs1_ord_rem_qty','0')))>0 for o in snap['orders']):raise RuntimeError('PENDING_ORDER_PRESENT')
    if any(i['date']=='2026-12-08' and i['asset']=='ZT' and i['kind']=='ENTRY' and i['state'] not in ('NOT_SENT','REJECTED','CANCELLED') for i in engine.s.intents()):raise RuntimeError('ZT_ENTRY_ALREADY_EXISTS')
    return snap

def run(aid):
    from .service import validate_policy,screenshot
    validate_policy();s=Store();a=read(RUN/'admin_entry_approvals'/(aid+'.json'),{})
    intent=dict(date='2026-12-08',asset='ZT',contract='ZTH27',kind='ENTRY',direction=-1,quantity=1,admin_approval_id=aid)
    if not approval_for(intent,now(),a.get('account_hash')):raise RuntimeError('ADMIN_ZT_APPROVAL_INVALID')
    with process_lock('account'):
        if not s.claim('admin-run:'+aid,dict(at=iso())):raise RuntimeError('ADMIN_RUN_ALREADY_CLAIMED')
        b=Broker(False);p=preflight(b);e=Engine(s,b)
        if not b.allow_orders or p.get('scope')!='S' or not p['products']['ZT']['eligible']:raise RuntimeError('ZT_PREFLIGHT_FAILED')
        if b.binding['account_hash']!=a['account_hash']:raise RuntimeError('ADMIN_ACCOUNT_MISMATCH')
        x=acquire_decision('2026-12-08',now());prior=read(RUN/'latest_signals/2026-12-08.json') or read(RUN/'signals/2026-12-08.json')
        x['decisions']=preserve_waits(x['decisions'],prior['decisions']);x['decision_hash']=digest(x['decisions'])
        ds={d['asset']:d for d in x['decisions'] if d['strategy']=='per_product'}
        write(RUN/'admin_signals'/(aid+'.json'),x)
        if any(ds[z]['action']!='SELL' or not signal_fresh(ds[z],now()) for z in ASSETS):raise RuntimeError('LATEST_BOTH_SELL_REQUIRED')
        snap=check_account(e)
        write(PRIVATE/'admin_execution'/(aid+'_precheck.json'),dict(at=iso(),snapshot=snap))
        with s.conn() as origin:
            dest=PRIVATE/'admin_execution'/(aid+'_ledger_before.sqlite3')
            if dest.exists():raise RuntimeError('ADMIN_BACKUP_ALREADY_EXISTS')
            with sqlite3.connect(dest) as backup:origin.backup(backup)
        s.event('ADMIN_TIME_EXCEPTION',date='2026-12-08',asset='ZT',approval_id=aid,reason='USER_CONDITIONAL_ZT_ADDITION_TO_MES',outside_regular_window=True,existing_mes_entry_also_outside_regular_window=True,default_deadline_unchanged='09:10:00')
        write(RUN/'latest_signals/2026-12-08.json',x)
        status='NOT_ATTEMPTED'
        for seq in range(6):
            if not signal_fresh(ds['ZT'],now()):raise RuntimeError('LATEST_ZT_SIGNAL_EXPIRED')
            snap=check_account(e);q=b.quote('ZTH27');price=quote_price(q,'ZTH27',-1,now(),dt(q['_received_at']))
            cap=b.orderable('ZTH27',price);margin=D(p['products']['ZT']['specs'][0]['occurs1_ctr_mrgn_amt'])
            if cap.get('cur_cd')!='USD' or D(cap['new_sel_ord_psb_qty'])<1 or not 0<margin<=D(snap['deposit']['ord_psb_amt']):raise RuntimeError('ZT_CAPACITY_OR_MARGIN_FAILED')
            q=b.quote('ZTH27');price=quote_price(q,'ZTH27',-1,now(),dt(q['_received_at']))
            status=e.submit(dict(intent,price=str(price),margin=str(margin),signal_cutoff=x['cutoff'],admin_prepare_seq=seq))
            if status!='NOT_SENT':break
            failures=[v for v in s.events() if v['kind']=='ORDER_NOT_SENT' and v.get('asset')=='ZT']
            if not failures or failures[-1]['reason']!='QUOTE_CHANGED_BEFORE_TRANSMIT_NO_CHASE':break
        for _ in range(25):
            e.reconcile()
            if s.positions().get('ZT') or not any(i.get('admin_approval_id')==aid and i['state'] in ('ACCEPTED','PARTIAL') for i in s.intents()):break
            time.sleep(2)
        positions=s.positions();zt=positions.get('ZT')
        if zt:
            assert zt['contract']=='ZTH27' and zt['quantity']==1 and zt['direction']==-1
            assert zt['next_exit']=='2026-12-09T08:35:00+09:00'
        result=dict(at=iso(),status=status,approval_id=aid,actual_filled=bool(zt),positions={a:{k:p.get(k) for k in ['contract','direction','quantity','price','entry_time','next_exit']} for a,p in positions.items()},order_http_calls=sum(c['path'].endswith('/order') for c in b.calls),outside_regular_window=True)
        write(OUT/'ADMIN_ZT_EXECUTION_RESULT.json',result);s.event('ADMIN_ZT_RESULT',date='2026-12-08',asset='ZT',status='FILLED' if zt else status,price=zt.get('price') if zt else None)
        screenshot('admin_zt_actual_result','2026-12-08');print(canonical(result))

if __name__=='__main__':
    import sys
    run(sys.argv[1])
