import json,sys,glob,html,os,re
S=sys.argv[1]; OUT=sys.argv[2]
menu=json.load(open(S+'/api_guide_menu.json',encoding='utf-8'))
groups={}
for g in menu:
    for it in g['items']:
        groups[(it['apiId'],it['apiType'])]=(g['apiGroupId'],html.unescape(g['apiGroupName']),html.unescape(it['apiName']).replace('\x18','_'))
contracts=[]
for f in sorted(glob.glob(S+'/detail_*_*.json')):
    d=json.load(open(f,encoding='utf-8'))
    aid=int(d['apiId']); atype=d['apiType']
    gid,gname,aname=groups.get((aid,atype),(None,None,d.get('apiName')))
    params=d.get('apiParameterDtoList') or []
    def conv(p):
        return {k:p.get(k) for k in ('parmKey','parmType','parmParent','parmDataType','parmName','parmLength','parmSample','parmDescription','parmOrder','policyRequiredF','parmMeta','parmArraySize')}
    c={'apiId':aid,'apiType':atype,'ver':d.get('ver'),'group_id':gid,'group':gname,'name':aname,'path':d.get('apiFullUrl'),'method':d.get('requestMethod'),
       'description':d.get('description'),'policy':d.get('apiPolicyCodeName'),'limits':d.get('userLimits'),'subType':d.get('subType'),
       'request_headers':[conv(p) for p in params if p['parmType']=='H'],
       'request_body':[conv(p) for p in params if p['parmType'] in ('B','P','Q')],
       'response_body':[conv(p) for p in params if p['parmType'] in ('Y','R')],
       'other_params':[conv(p) for p in params if p['parmType'] not in ('H','B','P','Q','Y','R')],
       'jsonInput':d.get('jsonInput'),'jsonOutput':d.get('jsonOutput'),'apiIOFormatInfoDto':d.get('apiIOFormatInfoDto'),
       'source':'https://apidev.futures.co.kr/dev-center-api/api/guide/detail?apiId=%d&ver=%s&apiType=%s'%(aid,d.get('ver'),atype)}
    contracts.append(c)
contracts.sort(key=lambda c:(c['group_id'] or 0,c['apiId']))
json.dump(contracts,open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=1)
print('contracts',len(contracts))
for c in contracts:
    print(c['apiId'],c['apiType'],c['group'],c['name'],c['path'],c['method'],'| req',len(c['request_body']),'resp',len(c['response_body']),'other',len(c['other_params']),'jsonIO',bool(c['jsonInput']),bool(c['jsonOutput']),'io',bool(c['apiIOFormatInfoDto']))
