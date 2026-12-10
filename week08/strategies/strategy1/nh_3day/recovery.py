"""Evidence-only state recovery. Never submits, cancels or guesses an order ID."""
from .common import *
from .transport_audit import Audit,request_body


def receipt_for(intent,events):
    if not events:return dict(status='UNRESOLVED',reason='LEGACY_NO_TRANSPORT_EVIDENCE')
    latest=events[-1]['attempt'];events=[r for r in events if r['attempt']==latest]
    start=next((r for r in events if r['phase']=='SEND_ENTERED'),None)
    if not start or start['body'].get('request')!=request_body(intent):return dict(status='UNRESOLVED',reason='REQUEST_EVIDENCE_MISMATCH')
    phases={r['phase'] for r in events}
    aborted=next((e for e in reversed(events) if e['phase']=='PRECHECK_FAILED'),None)
    if aborted and aborted['body'].get('http_started') is False and not phases.intersection({'HTTP_RESPONSE','HTTP_EXCEPTION'}):
        return dict(status='NOT_SENT',reason='DURABLE_PRECHECK_FAILURE')
    if 'HTTP_STARTED' not in phases:return dict(status='UNRESOLVED',reason='NO_HTTP_DISPATCH_EVIDENCE')
    for r in reversed(events):
        if r['phase']!='HTTP_RESPONSE' or r['body'].get('http_status')!=200 or r['body'].get('path')!='/trade/v1/overseas/order':continue
        response=r['body'].get('response')
        if not isinstance(response,dict):continue
        if response.get('errorCode'):
            return dict(status='UNRESOLVED',reason='GATEWAY_ERROR_NOT_AUTHORITATIVE_ORDER_REJECTION')
        if str(response.get('err_cd','')).strip() not in ('','0','0000','00000'):
            return dict(status='REJECTED',reason='DURABLE_BROKER_ERROR_RESPONSE')
        oid=str(response.get('ord_no','')).strip()
        if not oid or not oid.isdigit() or int(oid)==0 or response.get('sym')!=intent['contract']:continue
        # Exact response is correlated to a local request, never to a symbol/side guess.
        for key,expected in [('trd_div_cd','1' if intent['direction']==1 else '2'),('ord_qty',str(intent['quantity']))]:
            if key in response and D(str(response[key]))!=D(expected):return dict(status='UNRESOLVED',reason='RESPONSE_FIELDS_MISMATCH')
        return dict(status='ACCEPTED',broker_id=oid,reason='DURABLE_CORRELATED_BROKER_RECEIPT')
    return dict(status='UNRESOLVED',reason='NO_AUTHORITATIVE_BROKER_RECEIPT')


def recover(store,broker):
    changed=[]
    for intent in store.intents():
        if intent['state'] not in ('PREPARED','SENT_UNKNOWN') or intent.get('broker_id'):continue
        try:
            journal=broker.audit if hasattr(broker,'audit') else Audit()
            events=journal.events(intent['key'])
            receipts=[e for e in events if e['phase']=='SEND_ENTERED']
            current_account=(getattr(broker,'binding',None) or {}).get('account_hash')
            if receipts and (not current_account or receipts[-1]['body'].get('account_fingerprint')!=current_account):
                result=dict(status='UNRESOLVED',reason='RECEIPT_ACCOUNT_MISMATCH')
            else:result=receipt_for(intent,events)
        except Exception:result=dict(status='UNRESOLVED',reason='TRANSPORT_EVIDENCE_UNVERIFIED')
        if result['status'] in ('ACCEPTED','REJECTED','NOT_SENT'):
            store.update_intent(intent['key'],result['status'],result.get('broker_id'))
            store.event('ORDER_STATE_RECOVERED',date=intent['date'],asset=intent['asset'],status=result['status'],reason=result['reason'],retransmitted=False)
            changed.append(result)
        elif store.claim('recovery-notice:'+intent['key']+':'+result['reason'],dict(at=iso())):
            store.event('ORDER_RECOVERY_UNRESOLVED',date=intent['date'],asset=intent['asset'],reason=result['reason'],retransmitted=False)
    return changed


def row_matches(intent,row):
    if row.get('occurs1_sym')!=intent['contract']:return False
    checks=[('occurs1_trd_tp','1' if intent['direction']==1 else '2'),('occurs1_ord_qty',intent['quantity']),('occurs1_ord_pric',intent['price'])]
    try:return all(k in row and D(str(row[k]))==D(str(v)) for k,v in checks)
    except Exception:return False


def today_halted(t):
    return (RUN/'entry_halts'/(str(t.astimezone(KST).date())+'.json')).exists()
