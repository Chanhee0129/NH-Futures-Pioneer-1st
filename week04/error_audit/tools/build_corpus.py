import json,glob,sys,os,collections
S,R,Z,OUT=sys.argv[1:5]
corpus=[]  # {path, env, source, when, request, response(trimmed lists to <=3), http_status}
def trim(o):
    if isinstance(o,dict): return {k:trim(v) for k,v in o.items()}
    if isinstance(o,list): return [trim(x) for x in o[:3]]+(['...%d more'%(len(o)-3)] if len(o)>3 else [])
    return o
# 1 third-party fixtures
root=R+'/nh-futures-open-api-main/tests/fixtures/nh'
idx=json.load(open(root+'/index.json',encoding='utf-8'))
for r in idx['records']:
    d=json.load(open(os.path.join(root,r['file']),encoding='utf-8'))
    if d.get('transport')!='HTTP' or not isinstance(d.get('response'),dict): continue
    corpus.append({'path':d['path'],'env':d['environment'],'source':'thirdparty_fixture:'+r['file'],'when':d['collected_at'],'request':d['request'],'response':d['response'],'http_status':d['http_status']})
# 2 journal (DEMO domestic)
seen=set()
for f in sorted(glob.glob(R+'/data/llm_risk/journal/*.jsonl')):
    for line in open(f,encoding='utf-8',errors='replace'):
        if '"raw_http"' not in line and '"account_check_http"' not in line: continue
        try:o=json.loads(line)
        except: continue
        p=o.get('payload',{}); body=p.get('body'); api=p.get('api')
        if not isinstance(body,dict) or not api: continue
        path='/trade/v1/domestic/'+api if api!='token' else '/auth-service/v1/token'
        key=(path,tuple(sorted(body.keys())),body.get('nrec'))
        if key in seen and api in('price-bid','chart-minute','price','chart-daily'): continue
        seen.add(key)
        corpus.append({'path':path,'env':'paper','source':'team_journal:'+os.path.basename(f),'when':p.get('received_at'),'request':p.get('request'),'response':body,'http_status':p.get('http_status')})
# 3 week02 order-history raw rows (diagnostic) and chart data
for f in glob.glob(R+'/week02/results/*/fill_price_diagnostic_*.json')+glob.glob(Z+'/../week02/results/*/fill_price_diagnostic_*.json'):
    d=json.load(open(f,encoding='utf-8'))
    for q in d.get('queries',[]):
        rows=[r['fields'] for r in q.get('rows',[])]
        if rows:
            corpus.append({'path':'/trade/v1/domestic/order-history','env':'paper','source':'team_week02:'+os.path.basename(f),'when':d.get('queried_at'),'request':q.get('filters'),'response':{'Occurs1':rows,'nrec':str(q['pages'][0].get('reported_records')) if q.get('pages') else None,'_partial':True},'http_status':200})
for f in glob.glob(R+'/week02/results/*/cutoff_data.json')+glob.glob(R+'/week02/results/*/post_trade_data.json'):
    d=json.load(open(f,encoding='utf-8'))
    mr=d.get('market_response')
    if isinstance(mr,dict):
        corpus.append({'path':'/trade/v1/domestic/chart-minute','env':'paper','source':'team_week02:'+f.split('results')[-1],'when':None,'request':d.get('request_parameters'),'response':mr,'http_status':d.get('http_status')})
# 4 week03 captures
for f in [Z+'/results/month_collection_20261102/contracts.json']:
    for item in json.load(open(f,encoding='utf-8')):
        corpus.append({'path':'/trade/v1/overseas/'+item['api'],'env':'paper','source':'team_week03:contracts.json','when':item.get('received_at'),'request':item.get('request'),'response':item['raw'],'http_status':200,'_partial':item.get('raw_is_filtered_extract',False)})
pc=json.load(open(Z+'/results/demo_roundtrip_20261102/postcheck.json',encoding='utf-8'))
corpus.append({'path':'/trade/v1/overseas/order-history','env':'paper','source':'team_week03:postcheck.json','when':pc['checked_at'],'request':None,'response':{'Occurs1':pc['confirmed_orders'],'_partial':True},'http_status':200})
corpus.append({'path':'/trade/v1/overseas/deposit','env':'paper','source':'team_week03:postcheck.json','when':pc['checked_at'],'request':None,'response':dict(pc['deposit'],_partial=True),'http_status':200})
for line in open(Z+'/results/commodity_oil_20261102/read_observations.jsonl',encoding='utf-8'):
    o=json.loads(line)
    if o['api']=='bid-price':
        corpus.append({'path':'/trade/v1/overseas/bid-price','env':'paper','source':'team_week03:read_observations','when':o['received_at'],'request':{'sym':o['requested_symbol']},'response':dict(o['raw_quote'],_partial=True),'http_status':200}); break
for line in open(Z+'/results/commodity_oil_20261102/read_observations.jsonl',encoding='utf-8'):
    o=json.loads(line)
    if o['api']=='chart-minute':
        corpus.append({'path':'/trade/v1/overseas/chart-minute','env':'paper','source':'team_week03:read_observations','when':o['received_at'],'request':{'sym':o['requested_symbol']},'response':{'sym':o['response_symbol'],'nrec':o['raw_row_count'],'Occurs1':o['latest_three_rows'],'_partial':True},'http_status':200}); break
json.dump(corpus,open(OUT,'w',encoding='utf-8'),ensure_ascii=False)
c=collections.Counter((x['path'],x['env']) for x in corpus)
for k,v in sorted(c.items()): print(v,k)
print('total',len(corpus))
