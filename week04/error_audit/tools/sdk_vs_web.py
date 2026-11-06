import re,json,sys
API_MD,CONTRACTS,SDKFIELDS=sys.argv[1:4]
md=open(API_MD,encoding='utf-8').read()
# parse sections: "### name" followed by table rows | `sdk` | `api` | 의미 | 필수 | 기본 | 설명 |
secs=re.split(r'(?m)^### ',md)[1:]
sdk={}
for s in secs:
    name=s.split('\n',1)[0].strip()
    rows=re.findall(r'(?m)^\| `([^`]+)` \| `([^`]+)` \| ([^|]*) \| ([YN—-]) \| ([^|]*) \| (.*?) \|$',s)
    if rows: sdk[name]={api:(req.strip(),default.strip(),desc.strip()) for sdkf,api,mean,req,default,desc in rows}
C=json.load(open(CONTRACTS,encoding='utf-8'))
web={c['name'].replace('0x18','_'):c for c in C}
nonnull={}
for line in open(SDKFIELDS,encoding='utf-8'):
    m=re.match(r'^(\w+InputBody) \| toString: \[(.*?)\] \| nonnull: \[(.*?)\]',line)
    if m:
        cls=m.group(1); fields=re.findall(r'(\w+)=',m.group(2)); nn=re.findall(r"'(\w+)'",m.group(3))
        nonnull[cls]=(fields,nn)
print('SDK API.md sections:',len(sdk),'| web:',len(web))
def norm(n): return n.replace('_','').replace(' ','')
for name,fields in sdk.items():
    w=web.get(name) or web.get(name.replace('_',' '))
    if not w:
        cands=[k for k in web if norm(k)==norm(name)]
        w=web[cands[0]] if cands else None
    if not w: print('NO WEB MATCH for',name); continue
    wreq={p['parmKey']:p for p in w['request_body']}
    for api,(req,default,desc) in fields.items():
        if api not in wreq:
            print(f"[SDKDOC_FIELD_NOT_IN_WEB] {name}: {api}"); continue
        wr=wreq[api]['policyRequiredF']
        if req!=wr: print(f"[REQUIRED_MISMATCH sdkdoc={req} web={wr}] {name}: {api} | web desc='{(wreq[api]['parmDescription'] or '').strip()[:60]}'")
        wdesc=(wreq[api]['parmDescription'] or '')
        m=re.search(r'기본\s*[:：]?\s*([0-9A-Za-z공백]+)',wdesc)
        wdef=m.group(1) if m else ''
        if default not in ('—','') and wdef and default!=wdef and not (wdef=='공백' and default=='—'):
            print(f"[DEFAULT_MISMATCH sdkdoc={default} web={wdef}] {name}: {api}")
    for api in wreq:
        if api not in fields: print(f"[WEB_FIELD_NOT_IN_SDKDOC] {name}: {api} req={wreq[api]['policyRequiredF']}")
print('--- SDK jar non-null vs web required')
clsmap={}
for c in C:
    if c['apiType']!='H': continue
    base=re.sub(r'[^A-Za-z]','',c['path'].split('/v1/')[-1].title().replace('-','').replace('/',''))
    clsmap[c['apiId']]=base
for cls,(fields,nn) in nonnull.items():
    key=cls.replace('InputBody','')
    match=[c for c in C if c['apiType']=='H' and clsmap.get(c['apiId'],'').lower()==key.lower()]
    if not match: 
        if key not in('GetToken','Token','Revoke','WebSocketKey'): print('NO MATCH', cls)
        continue
    c=match[0]; wreq={p['parmKey']:p['policyRequiredF'] for p in c['request_body']}
    for f in fields:
        if f not in wreq and f!='iccurs1': print(f"[JAR_FIELD_NOT_IN_WEB] {cls}: {f}")
    for f,r in wreq.items():
        if f not in fields and f!='Iccurs1': print(f"[WEB_FIELD_NOT_IN_JAR] {cls} ({c['name']}): {f} web_req={r}")
        elif f in fields:
            jn = 'Y' if f in nn else 'N'
            if jn!=r: print(f"[JAR_NONNULL_MISMATCH jar={jn} web={r}] {cls}: {f}")
