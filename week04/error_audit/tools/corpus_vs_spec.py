import json,sys,re,collections
CP,CORP,OUT=sys.argv[1:4]
C={c['path']:c for c in json.load(open(CP,encoding='utf-8')) if c['apiType']=='H'}
corpus=json.load(open(CORP,encoding='utf-8'))
numre=re.compile(r'^-?\d+(\.\d+)?$')
findings=collections.defaultdict(lambda:collections.defaultdict(set))
lenmax=collections.defaultdict(lambda:collections.defaultdict(int))
samples={}
def spec_fields(c):
    top={p['parmKey']:p for p in c['response_body'] if not p['parmParent']}
    nested=collections.defaultdict(dict)
    for p in c['response_body']:
        if p['parmParent']: nested[p['parmParent']][p['parmKey']]=p
    return top,nested
for rec in corpus:
    c=C.get(rec['path']); 
    if not c: continue
    resp=rec['response']; partial=resp.get('_partial') if isinstance(resp,dict) else False
    top,nested=spec_fields(c); src=rec['source']; env=rec['env']
    def check_val(key,p,v,where):
        if not isinstance(v,str): findings[rec['path']]['NON_STRING_VALUE'].add((where+key,type(v).__name__,env)); return
        L=p['parmLength'] or 0
        if L and len(v)>L:
            lenmax[rec['path']][where+key]=max(lenmax[rec['path']][where+key],len(v)); findings[rec['path']]['LENGTH_OVER_SPEC'].add((where+key,L,len(v),v[:30],env))
        if v.endswith('.') and numre.match(v[:-1]): findings[rec['path']]['TRAILING_DOT_NUMBER'].add((where+key,v[:30],env))
        if ',' in v and re.match(r'^-?[\d,]+(\.\d+)?$',v): findings[rec['path']]['THOUSANDS_COMMA_NUMBER'].add((where+key,v[:30],env))
        if (('pric' in key) or key.endswith('_qty') or key.endswith('_amt')) and v=='' : findings[rec['path']]['EMPTY_NUMERIC_FIELD'].add((where+key,env))
        desc=(p['parmDescription'] or '')
        if 'YYYYMMDD' in desc and v and not re.match(r'^\d{8}$',v): findings[rec['path']]['DATE_FORMAT_MISMATCH'].add((where+key,v[:30],env))
        if 'HHMMSS' in desc and v and not re.match(r'^\d{6}$',v): findings[rec['path']]['TIME_FORMAT_MISMATCH'].add((where+key,v[:30],desc[:20],env))
    if isinstance(resp,dict):
        for k,v in resp.items():
            if k.startswith('_'): continue
            if k in top:
                p=top[k]
                if p['parmMeta']=='O':
                    if not isinstance(v,list): findings[rec['path']]['OCCURS_NOT_LIST'].add((k,type(v).__name__,env))
                    else:
                        for row in v[:50]:
                            if not isinstance(row,dict): continue
                            for rk,rv in row.items():
                                if rk in nested.get(k,{}): check_val(rk,nested[k][rk],rv,k+'.')
                                else: findings[rec['path']]['UNDOCUMENTED_FIELD'].add((k+'.'+rk,env)); samples.setdefault((rec['path'],k+'.'+rk),(rv,src))
                        # missing nested fields
                        if v and isinstance(v[0],dict):
                            for nk in nested.get(k,{}):
                                if nk not in v[0]: findings[rec['path']]['SPEC_FIELD_MISSING_IN_RESPONSE'].add((k+'.'+nk,env))
                else: check_val(k,p,v,'')
            elif k in nested and False: pass
            else:
                if not partial: findings[rec['path']]['UNDOCUMENTED_FIELD'].add((k,env)); samples.setdefault((rec['path'],k),(str(v)[:60],src))
        if not partial:
            for tk,p in top.items():
                if tk not in resp:
                    if p['parmMeta']=='O' and str(resp.get('nrec','')).strip('0')=='' : findings[rec['path']]['OCCURS_OMITTED_WHEN_EMPTY'].add((tk,env))
                    else: findings[rec['path']]['SPEC_FIELD_MISSING_IN_RESPONSE'].add((tk,env))
        # nrec vs rows
        if 'nrec' in resp and isinstance(resp.get('Occurs1'),list) and not partial:
            try:
                n=int(resp['nrec']); 
                if n!=len(resp['Occurs1']): findings[rec['path']]['NREC_NE_ROWS'].add((resp['nrec'],len(resp['Occurs1']),env,src[:40]))
            except: findings[rec['path']]['NREC_NOT_INT'].add((resp['nrec'],env))
            L=top.get('nrec',{}).get('parmLength')
            findings[rec['path']]['NREC_FORMAT'].add((resp['nrec'] if len(resp['nrec'])<=6 else resp['nrec'][:6],'speclen=%s'%L,env))
res={}
for path,kinds in findings.items():
    res[path]={k:sorted(map(list,v))[:60] for k,v in kinds.items()}
json.dump({'findings':res,'samples':{f"{k[0]}|{k[1]}":v for k,v in samples.items()}},open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=1)
for path in sorted(res):
    print('#####',path,C[path]['name'])
    for k,v in res[path].items():
        if k in('NREC_FORMAT',): print('  ',k,sorted({(x[0],x[1]) for x in v})[:8]); continue
        print('  ',k,len(v),v[:12])
