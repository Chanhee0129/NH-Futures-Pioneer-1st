import json,sys,re,collections
C=json.load(open(sys.argv[1],encoding='utf-8'))
out=[]
def add(kind,api,detail): out.append((kind,api['apiId'],api['name'],api['path'],detail))
for api in C:
    allp=api['request_headers']+api['request_body']+api['response_body']
    # 1 required N but description says 필수
    for p in api['request_body']:
        desc=(p['parmDescription'] or '')
        if p['policyRequiredF']=='N' and re.search(r'필수',desc):
            add('REQ_N_BUT_DESC_REQUIRED',api,f"{p['parmKey']}: desc='{desc.strip()[:70]}'")
        if p['policyRequiredF']=='Y' and re.search(r'(널 허용|공백:전체|공백 :|공백:공백|기본)',desc):
            add('REQ_Y_BUT_DESC_OPTIONAL',api,f"{p['parmKey']}: desc='{desc.strip()[:70]}'")
    # 2 parent optional, child required
    parents={p['parmKey']:p for p in allp if p['parmMeta']=='O'}
    for p in allp:
        par=p['parmParent']
        if par and par in parents and parents[par]['policyRequiredF']=='N' and p['policyRequiredF']=='Y':
            add('PARENT_OPTIONAL_CHILD_REQUIRED',api,f"{par}(N) -> {p['parmKey']}(Y)")
    # 3 arraySize on scalar
    for p in allp:
        if p['parmArraySize'] and p['parmMeta']!='O':
            add('ARRAYSIZE_ON_SCALAR',api,f"{p['parmKey']} arr={p['parmArraySize']} meta={p['parmMeta']}")
        if p['parmMeta']=='O' and not p['parmArraySize'] and 'Array' in (p['parmDescription'] or ''):
            add('OBJECT_DESC_ARRAY_BUT_NO_ARRAYSIZE',api,p['parmKey'])
        if p['parmMeta']=='O':
            add('OBJECT_FIELD_INFO',api,f"{p['parmKey']} type={p['parmType']} arr={p['parmArraySize']} req={p['policyRequiredF']} desc='{(p['parmDescription'] or '').strip()[:40]}'")
    # 4 duplicate keys
    cnt=collections.Counter((p['parmType'],p['parmParent'] or '',p['parmKey']) for p in allp)
    for k,v in cnt.items():
        if v>1: add('DUPLICATE_PARAM',api,f"{k} x{v}")
    # 5 length anomalies: 0 length on scalar
    for p in allp:
        if p['parmMeta']!='O' and (p['parmLength'] in (0,None)):
            add('ZERO_LENGTH_SCALAR',api,p['parmKey'])
    # 6 dataType distribution per api
    dt=collections.Counter(p['parmDataType'] for p in allp)
    if dt.get('S') or dt.get('O') or dt.get('') or dt.get(None):
        add('DATATYPE_MIX',api,dict(dt))
    # 7 keys with uppercase/odd naming
    for p in allp:
        k=p['parmKey']
        if p['parmType'] in('B','Y') and not re.match(r'^[a-z0-9_]+$',k) and k not in('Iccurs1','Occurs1','Occurs2','Occurs3'):
            add('ODD_KEY_NAME',api,k)
    # 8 pagination keys
    keys={p['parmKey'] for p in api['response_body']}
    rkeys={p['parmKey'] for p in api['request_body']}
    if 'nxt_key' in rkeys and 'nxt_key' not in keys: add('REQ_NXT_KEY_NO_RESP_NXT_KEY',api,'')
    if 'nrec' in keys and not any(p['parmMeta']=='O' for p in api['response_body']): add('NREC_WITHOUT_OCCURS',api,'')
    # 9 description mentions default but required Y
    for p in api['request_body']:
        desc=(p['parmDescription'] or '')
        m=re.search(r'기본\s*[:：]?\s*([^\s<,)]+)',desc)
        if m: add('DEFAULT_INFO',api,f"{p['parmKey']} req={p['policyRequiredF']} default='{m.group(1)}' len={p['parmLength']}")
    # 10 order fields
json.dump(out,open(sys.argv[2],'w',encoding='utf-8'),ensure_ascii=False,indent=0)
by=collections.Counter(k for k,*_ in out)
print(by)
for k in ['REQ_N_BUT_DESC_REQUIRED','REQ_Y_BUT_DESC_OPTIONAL','PARENT_OPTIONAL_CHILD_REQUIRED','ARRAYSIZE_ON_SCALAR','OBJECT_DESC_ARRAY_BUT_NO_ARRAYSIZE','DUPLICATE_PARAM','ZERO_LENGTH_SCALAR','ODD_KEY_NAME','REQ_NXT_KEY_NO_RESP_NXT_KEY','NREC_WITHOUT_OCCURS','DATATYPE_MIX']:
    for r in out:
        if r[0]==k: print(k,'|',r[1],r[2],r[3],'|',r[4])
print('--- OBJECT_FIELD_INFO')
for r in out:
    if r[0]=='OBJECT_FIELD_INFO': print(r[1],r[2],'|',r[4])
