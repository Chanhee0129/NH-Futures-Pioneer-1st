"""Check public HTTPS behavior and absence of sensitive or trading endpoints."""
import json
import ssl
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request,urlopen
from validate_public import validate_payload

ROOT=Path(__file__).resolve().parent

def run():
    state=json.loads((ROOT/'private/deployment.json').read_text(encoding='utf-8'))
    url=state['url'];checks=[]
    def request(path,method='GET'):
        req=Request(url+path,method=method,headers={'Cache-Control':'no-cache','User-Agent':'FuturesAlphaGraphDeploymentVerifier/1.0'})
        try:
            with urlopen(req,timeout=30,context=ssl.create_default_context()) as response:
                return response.status,response.read(),dict(response.headers)
        except HTTPError as e:return e.code,e.read(),dict(e.headers)
    status,body,headers=request('/')
    checks.append(dict(test='public_https_no_login',passed=status==200 and b'Futures Alpha Graph' in body))
    checks.append(dict(test='cloudflare_edge',passed=any(k.lower()=='cf-ray' for k in headers)))
    for name in ['Content-Security-Policy','X-Content-Type-Options','X-Frame-Options','Referrer-Policy','Permissions-Policy','Strict-Transport-Security']:
        checks.append(dict(test='header_'+name,passed=any(k.lower()==name.lower() for k in headers)))
    status,body,_=request('/data/public.json')
    validate_payload(json.loads(body))
    checks.append(dict(test='public_json_matches_validated_build',passed=status==200 and body==(ROOT/'dist/data/public.json').read_bytes()))
    for path in ['/.env','/.git/config','/private/deployment.json','/private/export_evidence.json','/runtime/ledger.sqlite3','/api/state','/api/order','/export_public.py']:
        status,_,_=request(path)
        checks.append(dict(test='unavailable_'+path,passed=status in [403,404,405],status=status))
    status,_,_=request('/api/order','POST')
    checks.append(dict(test='no_order_post_route',passed=status in [403,404,405],status=status))
    result=dict(url=url,all_pass=all(x['passed'] for x in checks),checks=checks)
    (ROOT/'artifacts/live_security.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(result,ensure_ascii=False))
    return result['all_pass']

if __name__=='__main__':raise SystemExit(0 if run() else 1)
