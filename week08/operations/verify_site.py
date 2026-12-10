"""Render existing public records or isolated fixtures; never creates trading data."""
import argparse,functools,http.server,json,threading
from pathlib import Path
from playwright.sync_api import sync_playwright

def verify(output,url=None,folder=None,day='2026-12-10'):
    output=Path(output);output.mkdir(parents=True,exist_ok=True);server=None
    if folder:
        class Handler(http.server.SimpleHTTPRequestHandler):
            def log_message(self,*a):pass
            def end_headers(self):self.send_header('Cache-Control','no-store');super().end_headers()
        server=http.server.ThreadingHTTPServer(('127.0.0.1',0),functools.partial(Handler,directory=str(folder)))
        threading.Thread(target=server.serve_forever,daemon=True).start();url='http://127.0.0.1:'+str(server.server_port)
    checks=[];screenshots=[]
    def check(name,value):
        checks.append(dict(name=name,passed=bool(value)))
        if not value:print('FAIL',name,flush=True)
    with sync_playwright() as pw:
        for kind in ('chromium','webkit'):
            browser=getattr(pw,kind).launch(headless=True,**({'channel':'msedge'} if kind=='chromium' else {}))
            for width in (320,390,1440):
                for theme in ('light','dark'):
                    ctx=browser.new_context(viewport={'width':width,'height':960 if width>600 else 844},is_mobile=width<600,has_touch=width<600,device_scale_factor=1)
                    page=ctx.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
                    page.add_init_script("localStorage.setItem('semantic-alpha-theme', '"+theme+"')")
                    page.goto(url+'/?date='+day,wait_until='networkidle',timeout=60000)
                    page.wait_for_selector('[data-ready="true"]')
                    key=f'{kind}_{width}_{theme}'
                    check(key+'_theme',page.locator('html').get_attribute('data-theme')==theme)
                    check(key+'_date',page.locator('#date').input_value()==day)
                    check(key+'_public_default',page.evaluate("accountScope === 'team' || accountScope === 'public'"))
                    for view in ('desk','compare','performance'):
                        page.click('#'+view);page.wait_for_timeout(250)
                        check(key+'_'+view+'_overflow',page.evaluate('document.documentElement.scrollWidth<=innerWidth'))
                        check(key+'_'+view+'_content',len(page.locator('#content').inner_text())>80)
                        if view=='desk':
                            for asset in ('MES','ZT'):
                                page.click('[data-asset="'+asset+'"]');check(key+'_'+asset+'_selected',page.locator('[data-asset="'+asset+'"]').get_attribute('aria-pressed')=='true')
                        if view=='performance':
                            check(key+'_calendar_date',page.locator('[data-perf-day="'+day+'"]').count()==1)
                            check(key+'_pnl_preserved','442.50' in page.locator('#content').inner_text())
                        if kind=='chromium' and width in (390,1440):
                            path=output/f'{key}_{view}.png';page.screenshot(path=str(path),full_page=True);screenshots.append(path.name)
                    page.click('#refresh');page.wait_for_timeout(1000)
                    check(key+'_refresh',not page.locator('#refresh').is_disabled())
                    check(key+'_no_js_errors',not errors)
                    ctx.close()
            browser.close()
    if server:server.shutdown()
    result=dict(pass_=all(x['passed'] for x in checks),checks=checks,screenshots=screenshots,source='OFFLINE_FIXTURE' if folder else url)
    (output/'results.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(dict(passed=sum(x['passed'] for x in checks),total=len(checks),screenshots=len(screenshots),source=result['source'])))
    return result['pass_']

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--url');p.add_argument('--folder',type=Path);p.add_argument('--day',default='2026-12-10');p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    raise SystemExit(0 if verify(a.output,a.url,a.folder,a.day) else 1)
