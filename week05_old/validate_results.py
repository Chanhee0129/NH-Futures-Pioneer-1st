"""Validate artifact honesty and produce explicit submission gates; NO_GO is a valid result."""
import argparse
from datetime import datetime,timezone
import json
from pathlib import Path
import re
from week05_old.data.dataset import load,write
from week05_old.data.quality import canonical


def validate(root):
    inventory=json.loads((root/'data_inventory.json').read_text(encoding='utf-8'))
    data,bars,events=load(root/'market_sample.json');canonical(bars)
    demo=json.loads((root/'demo_admission.json').read_text(encoding='utf-8'))
    backtest=json.loads((root/'backtest.json').read_text(encoding='utf-8'))
    audit=json.loads((root/'api_audit.json').read_text(encoding='utf-8'))
    websocket=json.loads((root/'websocket_fresh.json').read_text(encoding='utf-8'))
    newtests=(root/'week05_tests.txt').read_text(encoding='utf-8-sig')
    regression=(root/'regression_tests.txt').read_text(encoding='utf-8-sig')
    if data['synthetic']:raise ValueError('SYNTHETIC_MARKET_SAMPLE_MISLABELLED')
    if demo['orders_sent'] or demo['actual_demo_fills']:raise ValueError('DEMO_FILLS_REQUIRE_ACCOUNT_EVIDENCE_NOT_ADMISSION_REPORT')
    if backtest['deployment_gate']=='PASS' and inventory['verified_first_actual']==0:
        raise ValueError('UNSUPPORTED_DEPLOYMENT_CLAIM')
    def test_ok(text):return bool(re.search(r'\d+ passed',text)) and not re.search(r'\d+ (failed|errors?)',text)
    tests_pass=test_ok(newtests) and test_ok(regression)
    required={'product-detail','price','bid-price','chart-minute','open-interest','order-history'}
    successful={r['path'].rsplit('/',1)[-1] for r in audit if r['http_status']==200 and not r.get('error_code')}
    api_pass=required<=successful and websocket.get('market_messages',0)>0
    gates={
      'data_acquisition':{'status':'BLOCKED','evidence':'data_inventory.json','reason':'No complete PIT eligible GBP event window; historical active contract selection unverified'},
      'economic_hypotheses':{'status':'PASS','evidence':'../README.md','reason':'H1/H2/H3 falsifiable; none claimed proven'},
      'signals_on_actual_data':{'status':'BLOCKED','evidence':'event_study.json','reason':'Strict input quality fails; missing bars are not filled'},
      'backtest_engine':{'status':'PASS' if tests_pass else 'FAIL','evidence':'week05_tests.txt','reason':'Deterministic timing, ambiguity, costs and leakage tests'},
      'oos_performance':{'status':'BLOCKED','evidence':'backtest.json','reason':'No eligible untouched events'},
      'nh_rest_websocket':{'status':'PASS' if api_pass else 'NOT_VERIFIED','evidence':'api_audit.json; websocket_fresh.json','reason':'Actual read-only DEMO calls and FA/FB messages; no execution claim'},
      'order_engine':{'status':'PASS' if tests_pass else 'FAIL','evidence':'week05_tests.txt','reason':'Synthetic deterministic order-routing/recovery tests only'},
      'actual_demo_fills':{'status':'NOT_VERIFIED','evidence':'demo_admission.json','reason':'No explicit enabled DEMO approval, capacity/fees/edge not established'},
      'llm_action_routing':{'status':'PASS' if tests_pass else 'FAIL','evidence':'week05_tests.txt','reason':'Fake model changes submitted broker action; failure never invokes quant fallback'},
      'real_model_decision_and_fill':{'status':'NOT_VERIFIED','evidence':'backtest.json','reason':'No real provider invocation or actual DEMO fill'},
      'automated_tests':{'status':'PASS' if tests_pass else 'FAIL','evidence':'week05_tests.txt; regression_tests.txt'},
      'deliverables':{'status':'PASS','evidence':'../README.md; ../screenshots/README.md','reason':'Code, reproducible reports and rendered evidence figures'},
      'git_push':{'status':'NOT_VERIFIED','evidence':'git_delivery.json after push'}
    }
    delivery_path=root/'git_delivery.json'
    if delivery_path.exists():
        delivery=json.loads(delivery_path.read_text(encoding='utf-8'))
        if delivery.get('status')=='PASS' and delivery.get('implementation_commit')==delivery.get('verified_remote_implementation_commit'):
            gates['git_push']={'status':'PASS','evidence':'git_delivery.json','reason':'Recorded remote implementation SHA match; subsequent evidence commit may be branch HEAD'}
    result={'generated_at':datetime.now(timezone.utc).isoformat(),'verdict':'NO_GO',
            'data_status':['PARTIAL_DATA','CONSENSUS_UNAVAILABLE','DEMO_UNAVAILABLE'],
            'gates':gates,'actual_orders':0,'actual_fills':0,'measured_strategy_performance':None,
            'artifact_consistency':'PASS','tests_passed':tests_pass}
    write(root/'completion.json',result)
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--results',type=Path,default=Path('week05_old/results'))
    args=p.parse_args();r=validate(args.results)
    print(json.dumps({'verdict':r['verdict'],'artifact_consistency':r['artifact_consistency'],'tests_passed':r['tests_passed']},indent=2))


if __name__=='__main__':main()
