import json,time
from pathlib import Path
import requests
import sys
base=sys.argv[1] if len(sys.argv)>1 else 'https://semantic-alpha-personal-check.pages.dev'
from getpass import getpass
if base not in ['https://semantic-alpha-personal-check.pages.dev','https://semantic-alpha.pages.dev']:raise ValueError('Approved verification host required')
key=getpass('NH DEMO App Key: ');secret=getpass('NH DEMO App Secret: ')
s=requests.Session();s.trust_env=False
h={'Origin':base,'User-Agent':'SemanticAlphaLocalSync/1.0','Content-Type':'application/json'}
r=s.post(base+'/api/nh/query',headers=h,json={'appKey':key,'appSecret':secret},timeout=70,allow_redirects=False)
try:body=r.json()
except Exception:body={}
checks=[]
def check(name,ok):
 checks.append({'name':name,'passed':bool(ok)})
 if not ok:raise AssertionError(name)
print(json.dumps({'cloud_http':r.status_code,'error_code':body.get('error') if isinstance(body.get('error'),str) and body.get('error').replace('_','').isalnum() else None}))
check('cloud_auth_and_query_http_200',r.status_code==200)
d=body.get('data',{});check('demo_only_mode',d.get('mode')=='NH_DEMO_READ_ONLY');check('all_sections_confirmed',all(d.get(k) is not None for k in ['balance','positions','fills','cumulative']) and not d.get('issues'))
check('no_key_or_secret_in_response',key not in r.text and secret not in r.text)
check('no_account_or_token_fields',not any(x in r.text for x in ['access_token','appkey','appsecret','ac_no','ord_no','Bearer ']))
check('no_store_response','no-store' in r.headers.get('Cache-Control',''))
# An independent PC -> NH read confirms the mapped financial values without storing the token.
a=s.post('https://apidemo.futures.co.kr/auth-service/v1/token',data={'grant_type':'client_credentials','appkey':key,'appsecret':secret},timeout=20).json();check('local_demo_scope',a.get('scopes') in ['S',['S']]);authorization={'Authorization':'Bearer '+a['access_token']};a=None
local={}
for endpoint,payload in [('deposit',{'cur_cd':'USD','cvs_div':'2'}),('open-interest',{'nxt_key':''}),('order-history',{'nxt_key':'','inq_div':'2','trd_div_cd':'0'}),('cumulative-pl',{'nxt_key':'','inq_strt_dt':'19700101','inq_ed_dt':d['period']['end'].replace('-',''),'cvs_cur_cd':'USD'})]:
 time.sleep(.4);x=s.post('https://apidemo.futures.co.kr/trade/v1/overseas/'+endpoint,headers=authorization,json=payload,timeout=20);check('local_'+endpoint,x.status_code==200);local[endpoint]=x.json()
def num(v):
 try:return float(str(v).replace(',','')) if v not in [None,''] else None
 except ValueError:return None
check('balance_matches_actual_NH',d['balance']['equity']==num(local['deposit'].get('tot_acc_aset_wth_amt')) and d['balance']['unrealized']==num(local['deposit'].get('pl_amt')))
check('position_count_matches_actual_NH',len(d['positions']['items'])==len(local['open-interest'].get('Occurs1',[])))
check('fill_prices_and_quantities_match_actual_NH',[(x['fill_price'],x['filled_quantity']) for x in d['fills']['items']]==[(num(x.get('occurs1_exec_pric')),num(x.get('occurs1_exec_qty'))) for x in local['order-history'].get('Occurs1',[]) if num(x.get('occurs1_exec_qty')) and num(x.get('occurs1_exec_qty'))>0])
totals=[x for x in local['cumulative-pl'].get('Occurs1',[]) if str(x.get('occurs1_prd_cd','')).strip() and set(str(x.get('occurs1_prd_cd','')).strip())=={'-'}]
check('cumulative_totals_match_actual_NH',len(totals)==1 and all(d['cumulative']['total'][target]==num(totals[0].get(source)) for target,source in [('realized','occurs1_cls_pl_amt'),('unrealized','occurs1_pl_amt'),('fees','occurs1_fee'),('net','occurs1_net_pl_amt')]))
# Existing Team data and saved-record account API are not mutated.
for name,method,path,headers,value,expected in [('invalid_demo_credentials','POST','/api/nh/query',h,{'appKey':'invalid-verification-key','appSecret':'invalid-verification-secret'},502),('get_denied','GET','/api/nh/query',h,None,405),('csrf_denied','POST','/api/nh/query',dict(h,Origin='https://untrusted.example'),{},403),('extra_fields_denied','POST','/api/nh/query',h,{'appKey':'invalid_key_123456','appSecret':'invalid_secret_123456','host':'https://example.com'},400),('order_endpoint_absent','POST','/api/nh/order',h,{},405)]:
 x=s.request(method,base+path,headers=headers,json=value,timeout=20);check(name,x.status_code==expected or name=='order_endpoint_absent' and x.status_code==404);check(name+'_no_account_data',not any(k in x.text for k in ['NH_DEMO_READ_ONLY','access_token','equity']))
key=None;secret=None;authorization=None;local=None

report={'all_pass':True,'server':base,'checks':checks,'positions_received':len(d['positions']['items']),'fills_received':len(d['fills']['items']),'pnl_product_rows':len(d['cumulative']['items']),'credentials_persisted':False,'order_requests':0}
(Path(__file__).parent.parent/'artifacts').mkdir(exist_ok=True)
(Path(__file__).parent.parent/'artifacts/nh_cloud_verification.json').write_text(json.dumps(report,indent=2),encoding='utf8')
print(json.dumps({k:v for k,v in report.items() if k!='checks'}));print('checks',len(checks))
