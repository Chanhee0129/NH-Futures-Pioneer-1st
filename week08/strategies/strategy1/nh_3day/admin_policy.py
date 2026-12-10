"""Explicit, dated DEMO administrative exception. No strategy changes."""
from .common import *

def approval_for(intent,t,account_hash=None):
    aid=intent.get('admin_approval_id','')
    if not re.fullmatch(r'[a-z0-9_]{1,80}',aid):return None
    p=read(RUN/'admin_entry_approvals'/(aid+'.json'),{})
    local=t.astimezone(KST)
    approved={'ONE_NEW_MES_SELL':('MES','MESZ26'),'ONE_NEW_ZT_SELL':('ZT','ZTH27')}.get(p.get('scope'))
    if not approved:return None
    if not (p.get('authorized') is True and p.get('mode')=='DEMO' and p.get('scope') in ('ONE_NEW_MES_SELL','ONE_NEW_ZT_SELL')
        and str(local.date())==p.get('date')=='2026-12-08' and dt(p['created_at'])<=t<=dt(p['expires_at'])
        and intent.get('date')==p['date'] and intent.get('kind')=='ENTRY' and intent.get('asset')==approved[0]
        and intent.get('contract')==approved[1] and intent.get('direction')==-1 and intent.get('quantity')==1
        and p.get('max_new_http_requests')==1 and p.get('id')==aid):return None
    if account_hash is not None and p.get('account_hash')!=account_hash:return None
    return p

def claim_transmission(store,intent,t,account_hash):
    p=approval_for(intent,t,account_hash)
    if not p:raise RuntimeError('ADMIN_APPROVAL_SCOPE_INVALID')
    if not store.claim('admin-order-http:'+p['id'],dict(at=iso(t),intent_key=intent.get('intent_key'),contract=intent['contract'],quantity=1)):
        raise RuntimeError('ADMIN_SINGLE_TRANSMISSION_ALREADY_RESERVED')
    return p
