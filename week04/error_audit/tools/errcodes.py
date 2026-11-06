import re,sys,json
js=open(sys.argv[1],encoding='utf-8').read()
items=re.findall(r'\{errCode:"([^"]+)",errMessage:"([^"]*)"\}',js)
print('web codes',len(items))
json.dump([{'code':c,'message':m} for c,m in items],open(sys.argv[2],'w',encoding='utf-8'),ensure_ascii=False,indent=1)
# section headers in order of appearance
for m in re.finditer(r'"([^"]{2,20}ERROR)"',js): print('section:',m.group(1))
md=open(sys.argv[3],encoding='utf-8').read()
sdk={c:m for c,m in re.findall(r'^\| `([A-Z0-9_]+)` \| ([^|]+) \|',md,re.M)}
tp=open(sys.argv[4],encoding='utf-8').read()
third={c:m for c,m in re.findall(r'^\s+"([A-Z0-9_]+)": "([^"]*)",',tp,re.M)}
print('sdk ERROR_CODES.md codes',len(sdk),'| third-party transcription codes',len(third))
for c,m in items:
    s=sdk.get(c); t=third.get(c)
    flag=[]
    if s is None and t is None: flag.append('NOT_IN_SDKDOC_NOR_DEFINITION_TRANSCRIPT')
    if s and s.strip()!=m.strip(): flag.append('MSG_DIFFERS_FROM_SDKDOC: '+s.strip())
    if t and t.strip()!=m.strip() and not (s and s.strip()==m.strip()): flag.append('MSG_DIFFERS_FROM_DEFINITION_TRANSCRIPT: '+t.strip())
    print(c,'|',m,'|',' ; '.join(flag))
