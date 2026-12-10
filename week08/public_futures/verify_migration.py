"""Verify canonical metadata and preserved legacy query links on public HTTPS."""
import hashlib,json,urllib.error,urllib.parse,urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright
from publish import VERIFY_AGENT

ROOT=Path(__file__).resolve().parent
def run():
    site=json.loads((ROOT/'site.json').read_text());old=site['legacy_url'];new=site['url'];checks=[]
    def check(name,ok):
        checks.append(dict(test=name,passed=bool(ok)))
        if not ok:print('FAIL',name,flush=True)
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,*args,**kwargs):return None
    client=urllib.request.build_opener(NoRedirect)
    paths=['/','/data/public.json?archive=1&asset=ZT','/?view=performance&pa=ZT&month=2026-12&pd=2026-12-08&period=month&metric=return']
    paths += [f'/?date=2026-12-{day:02d}&asset={asset}' for day in range(7,11) for asset in ['MES','ZT']]
    for path in paths:
        try:r=client.open(urllib.request.Request(old+path,headers={'User-Agent':VERIFY_AGENT}),timeout=30);status=r.status;location=r.headers.get('Location')
        except urllib.error.HTTPError as e:status=e.code;location=e.headers.get('Location')
        check('permanent_path_and_query_'+path,status==301 and location==new+path)
    payload=json.loads((ROOT/'dist/data/public.json').read_text(encoding='utf8'))
    snap=next(h for h in payload['history'] if h['date']=='2026-12-08')
    with sync_playwright() as pw:
        for engine in ['chromium','webkit']:
            b=getattr(pw,engine).launch(headless=True,**({'channel':'msedge'} if engine=='chromium' else {}))
            p=b.new_page(viewport={'width':390,'height':844},is_mobile=True,has_touch=True)
            query=dict(date='2026-12-08',asset='ZT',snapshot=snap['id'],graph='ALL',relations='all',candidates='1')
            p.goto(old+'/?'+urllib.parse.urlencode(query)+'#relationship-panel',wait_until='networkidle');p.wait_for_selector('[data-ready="true"]')
            parsed=urllib.parse.urlsplit(p.url);actual=urllib.parse.parse_qs(parsed.query)
            check(engine+'_legacy_snapshot_restored',parsed.netloc==urllib.parse.urlsplit(new).netloc and all(actual.get(k)==[v] for k,v in query.items()) and parsed.fragment=='relationship-panel')
            check(engine+'_brand_title','Semantic Alpha' in p.title())
            check(engine+'_canonical',p.locator('link[rel="canonical"]').get_attribute('href')==new+'/')
            check(engine+'_og_identity',p.locator('meta[property="og:title"]').get_attribute('content')=='Semantic Alpha | EVENT-DRIVEN FUTURES RESEARCH' and p.locator('meta[property="og:url"]').get_attribute('content')==new+'/')
            image_url=p.locator('meta[property="og:image"]').get_attribute('content');response=p.request.get(image_url)
            check(engine+'_preview_image',image_url==new+'/social-preview.png' and response.status==200 and response.body()==(ROOT/'web/social-preview.png').read_bytes())
            check(engine+'_twitter_large_preview',p.locator('meta[name="twitter:card"]').get_attribute('content')=='summary_large_image')
            p.goto(old+paths[2],wait_until='networkidle');p.wait_for_selector('.perf-calendar')
            check(engine+'_legacy_performance_restored','view=performance' in p.url and 'pd=2026-12-08' in p.url and p.locator('[data-perf-day="2026-12-08"]').get_attribute('class').find('selected')>=0)
            b.close()
    result=dict(source=old,target=new,all_pass=all(c['passed'] for c in checks),checks=checks,legacy_project_deleted=False,preview_png_size=[1200,630],preview_sha256=hashlib.sha256((ROOT/'web/social-preview.png').read_bytes()).hexdigest())
    (ROOT/'artifacts/domain_migration.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8');print(json.dumps(dict(all_pass=result['all_pass'],checks=len(checks),failed=[c['test'] for c in checks if not c['passed']]),ensure_ascii=False));return result['all_pass']
if __name__=='__main__':raise SystemExit(0 if run() else 1)
