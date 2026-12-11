"""One-time import, from validated public records only. Never replace edited pages."""
from pathlib import Path
import json
import requests
from collector import STATE
from validate_public import validate_payload

def documents(x):
    validate_payload(x)
    groups={}
    for h in x['history']:
        sid=h.get('strategy_id') or ('MIDPOINT' if h['policy_version']=='MIDPOINT' else 'TRADE')
        groups.setdefault((h['date'],sid),[]).append(h)
    for (day,sid),rows in groups.items():
        blocks=[]
        for h in rows:
            blocks.extend([dict(type='heading',text=f"{h['cutoff'][11:19]} KST · {h['kind']} · 정책 {h['policy_version']}"),
                           dict(type='text',text=h['comparison'] or '비교 기록 미확인'),
                           dict(type='table',rows=[['상품','선정 방식','선정 관계','순표','판단','근거']]+[
                            [d['asset'],{'per_product':'상품별','global':'전체'}.get(d['strategy'],d['strategy']),', '.join(d['selected']) or '—',str(d['votes']) if d['votes'] is not None else '—',d['action'],d['reason'] or '—'] for d in h['decisions']]),
                           dict(type='link',text='https://semantic-alpha.pages.dev/?view=desk&date='+day+'&snapshot='+h['id'])])
        for r in x['reviews']:
            if r['date']==day:blocks.append(dict(type='result',text=r['asset']+' · '+r['summary']))
        theory=[r for r in x['theory'] if r['date']==day]
        if theory:
            blocks.extend([dict(type='heading',text='당시 이론 비교 · 실제 체결 성과에서 제외'),
                dict(type='table',rows=[['상품','방식','판단','이론 손익 USD']]+[[r['asset'],r['strategy'],r['action'],str(r['net_usd']) if r['net_usd'] is not None else '—'] for r in theory])])
        yield dict(id='archive-'+day+'-'+sid.lower(),name=day+' · '+{'TRADE':'체결가','MIDPOINT':'호가 중간값'}.get(sid,sid)+' 연구',strategy=sid,version='',state='published',parent='',description='판단 시점별 선정 관계와 비교 기록',tags='연구 기록 · '+day,blocks=blocks)

if __name__=='__main__':
    origin='https://semantic-alpha.pages.dev'
    api=origin+'/api/research'
    key=(STATE/'research-admin.key').read_text(encoding='ascii').strip()
    headers={'Authorization':'Bearer '+key,'Origin':origin}
    for page in documents(json.loads((Path(__file__).parent/'dist/data/public.json').read_text(encoding='utf8'))):
        r=requests.post(api,headers=headers,json=dict(page=page,revision=0),timeout=20,allow_redirects=False)
        if r.status_code not in (200,409):raise RuntimeError(r.status_code)
        print(page['id'],r.status_code)
