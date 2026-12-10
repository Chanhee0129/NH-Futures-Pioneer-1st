"""One-time, readonly evidence provisioning; never sends an order."""
from .common import *
from .nh import Broker,DEMO,account_digest
from .sources import refresh_contract_verification,mapping_audit

def provision(evidence_root, historical_order_log):
    evidence_root=Path(evidence_root).resolve()
    if evidence_root==ROOT:raise RuntimeError('SEPARATE_VERIFIED_EVIDENCE_ROOT_REQUIRED')
    evidence=evidence_root/'private/unblock_review'
    tests=(OUT/'ACTIVATION_TESTS.txt').read_text(encoding='utf-8-sig')
    if not re.search(r'Ran [1-9][0-9]* tests',tests) or not tests.rstrip().endswith('OK'):raise RuntimeError('OFFLINE_ACTIVATION_TESTS_NOT_PASSING')
    # This snapshot predates this correction. It is not replaced by the query below.
    old=read(evidence_root/'private/latest_account.json');old_audit=read(evidence_root/'artifacts/NH_READONLY_AUDIT.json')
    if not old or not old_audit:raise RuntimeError('PRIOR_DEMO_EVIDENCE_MISSING')
    documented={}
    for api in [265,267,270,271,277,263]:
        p=evidence/f'NH_{api}.json';x=read(p);x=x.get('data',x)
        if x.get('simulDomain')!=DEMO:raise RuntimeError('DOCUMENTED_DEMO_DOMAIN_MISMATCH')
        documented[api]=x
    required={265:{'ac_no'},267:{'occurs1_ac_no','occurs1_sym','occurs1_opint_qty','occurs1_trd_tp'},
        270:{'qt_div_cd','sym','trd_div_cd','glb_ord_tp_cd','ord_qty','ord_pric','org_ord_no','ord_no','err_cd'},
        263:{'occurs1_ac_no','occurs1_ord_no','occurs1_sym','occurs1_ord_sts','occurs1_exec_qty','occurs1_exec_pric','occurs1_ord_avg_pric','occurs1_cxl_qty','occurs1_ord_rem_qty'},
        271:{'sym','new_buy_ord_psb_qty','new_sel_ord_psb_qty'},277:{'sym','qt_rcv_tm','biz_dt','ask_pric_1','bid_pric_1','ask_qty_1','bid_qty_1'}}
    for api,fields in required.items():
        if not fields<={x['parmKey'] for x in documented[api]['apiParameterDtoList']}:raise RuntimeError('DOCUMENTED_FIELDS_MISSING_'+str(api))
    b=Broker(allow_orders=False);b.authenticate();first=b.last_deposit
    second=b.read('deposit',dict(cur_cd='USD',cvs_div='1'))
    h=account_digest(first.get('ac_no'))
    if h!=account_digest(second.get('ac_no')) or h!=account_digest(old['deposit'].get('ac_no')):raise RuntimeError('PRIOR_AND_CURRENT_DEMO_ACCOUNT_DIFFER')
    if b.key_hash!=old_audit['binding']['credential_hash'] or old_audit.get('scope')!='S':raise RuntimeError('PREVIOUS_PAPER_CREDENTIAL_MISMATCH')
    previous=read(PRIVATE/'account_binding.json')
    if previous and (previous.get('account_hash')!=h or previous.get('credential_hash')!=b.key_hash):raise RuntimeError('REFUSE_REPLACE_EXISTING_ACCOUNT_PIN')
    pin=dict(source_verified=True,scope='S',host=DEMO,configuration_scope='paper.overseas',credential_hash=b.key_hash,account_hash=h,at=iso(),
        sources=['original paper.overseas credential fingerprint','pre-correction DEMO deposit ac_no','two fresh same-credential DEMO USD deposit ac_no','official API265 account field'])
    write(PRIVATE/'account_binding.json',pin)
    if not b.verify_account(second):raise RuntimeError('NEW_PIN_VALIDATION_FAILED')
    state=b.reconcile()
    historical=Path(historical_order_log).resolve()
    old_calls=[x for x in read(historical) if x.get('path','').endswith('/order')]
    confirmed=[x for x in old_calls if x.get('http_status')==200 and str(x.get('response',{}).get('err_cd'))=='00000']
    if not any(x.get('request',{}).get('qt_div_cd')=='3' for x in confirmed):raise RuntimeError('HISTORICAL_DEMO_CANCEL_EVIDENCE_MISSING')
    transport=dict(verified=True,scope='S',host=DEMO,entry_dates=list(ENTRY_DATES),final_exit_date=EXIT_DATE,
        official_schema_verified=True,historical_demo_cancel_verified=True,offline_lifecycle_verified=True,
        no_new_test_orders=True,actual_ZT_MES_fills_verified=False,at=iso(),
        note='Official field mapping + prior overseas DEMO transport + isolated lifecycle tests. Future execution still requires account/product/quote/capacity gates.',
        tests_sha256=sha(OUT/'ACTIVATION_TESTS.txt'),historical_evidence_sha256=sha(historical),
        official_document_hashes={str(api):sha(evidence/f'NH_{api}.json') for api in required})
    write(PRIVATE/'transport_activation.json',transport)
    fed=refresh_contract_verification()
    m=read(PRIVATE/'fed_contract_evidence.json',{}).get('markets',{})
    write(RUN/'contract_audit.json',{k:mapping_audit(v) for k,v in m.items()})
    public=dict(at=iso(),account_identified=True,account_number_exposed=False,source_config='~/NHFutures/config/config.yaml:paper.overseas',
        account_identifier_field='overseas/deposit.ac_no (12 digits)',pre_correction_and_two_fresh_responses_match=True,
        credential_matches_existing_experiment=True,scope='S',positions=len(state['positions']),orders=len(state['orders']),
        kalshi=fed,transport=transport,new_order_calls=sum(x['path'].endswith('/order') for x in b.calls),readonly_request_count=len(b.calls),
        previous_error='JWT-only identity check omitted documented deposit.ac_no; primary-rule-only check ignored custom_strike and event evidence')
    write(OUT/'UNBLOCK_EVIDENCE.json',public);print(canonical({k:public[k] for k in ['account_identified','scope','new_order_calls','readonly_request_count']}))
    return public

if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--evidence-root',required=True,help='Existing independently verified nh_3day module, read only')
    p.add_argument('--historical-order-log',required=True,help='Prior official overseas DEMO new/cancel evidence; never create a test order')
    a=p.parse_args()
    # Do not reauthenticate or enable a second module while the active worker runs.
    with process_lock('account'):provision(a.evidence_root,a.historical_order_log)
