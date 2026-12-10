"""Desktop, touch/mobile and WebKit checks against only the static public bundle."""
import argparse
import concurrent.futures
import functools
import http.server
import json
import threading
import time
import urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright

HERE=Path(__file__).resolve().parent


class Handler(http.server.SimpleHTTPRequestHandler):
    def log_message(self,*args):pass
    def end_headers(self):
        self.send_header('Content-Security-Policy',"default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        self.send_header('Cache-Control','no-cache')
        super().end_headers()


def run(url=None):
    output=HERE/'artifacts';output.mkdir(exist_ok=True)
    server=None
    if not url:
        server=http.server.ThreadingHTTPServer(('127.0.0.1',0),functools.partial(Handler,directory=str(HERE/'dist')))
        threading.Thread(target=server.serve_forever,daemon=True).start()
        url=f'http://127.0.0.1:{server.server_port}'
    checks=[];screenshots=[];browser_errors=[]
    def check(name,value):
        checks.append(dict(test=name,passed=bool(value)))
        if not value:print('FAIL',name,flush=True)
    with sync_playwright() as pw:
        for engine in ['chromium','webkit']:
            bt=getattr(pw,engine)
            try:
                browser=bt.launch(headless=True,**({'channel':'msedge'} if engine=='chromium' else {}))
            except Exception as e:
                checks.append(dict(test=engine+'_available',passed=False,detail=str(e)[:250]));continue
            for width in [320,360,375,390,430,768,1440]:
                context=browser.new_context(viewport={'width':width,'height':920},is_mobile=width<600,has_touch=width<600,device_scale_factor=2 if width<600 else 1)
                page=context.new_page();errors=[];requests=[]
                page.on('pageerror',lambda e:errors.append(str(e)))
                page.on('console',lambda m:errors.append(m.text) if m.type=='error' else None)
                page.on('request',lambda r:requests.append((r.method,r.url)))
                page.goto(url+'/?date=2026-12-10',wait_until='networkidle')
                page.wait_for_selector('[data-ready="true"]')
                check(f'{engine}_{width}_no_horizontal_overflow',page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                check(f'{engine}_{width}_real_gross', '+$442.50' in page.locator('#content').inner_text())
                check(f'{engine}_{width}_missing_fee', '청산 1건 수수료 미확인' in page.locator('#content').inner_text())
                check(f'{engine}_{width}_portfolio_graph_total','+$442.50' in page.locator('#chart-selection').inner_text())
                page.click('[data-chart="price"]')
                page.locator('[data-point]').first.click(force=True)
                check(f'{engine}_{width}_point_interaction','진입' in page.locator('#chart-selection').inner_text())
                before=page.locator('[data-point]').count()
                page.click('#chart-in')
                check(f'{engine}_{width}_zoom',page.locator('[data-point]').count()<before)
                page.click('#chart-next');page.click('#chart-reset')
                page.click('[data-chart="return"]')
                check(f'{engine}_{width}_return_chart','%' in page.locator('#chart-selection').inner_text())
                page.click('[data-chart="price"]')
                if width<600:
                    page.locator('[data-point]').first.tap(force=True)
                    check(f'{engine}_{width}_touch_point','진입' in page.locator('#chart-selection').inner_text())
                    page.evaluate("""() => {
                      const chart=document.querySelector('#interactive-chart');
                      const emit=(type,x)=>{const e=new Event(type,{bubbles:true,cancelable:true});
                        Object.defineProperty(e,'touches',{value:[{clientX:20,clientY:50},{clientX:x,clientY:50}]});chart.dispatchEvent(e)};
                      emit('touchstart',80);emit('touchmove',160);
                    }""")
                    check(f'{engine}_{width}_pinch_handler',page.locator('[data-point]').count()<before)
                    page.click('#chart-reset')
                page.click('[data-asset="ZT"]')
                check(f'{engine}_{width}_asset','ZT · 체결과 성과' in page.locator('#content').inner_text())
                page.select_option('#date','2026-12-08')
                check(f'{engine}_{width}_historical_position','2' in page.locator('.kpi').nth(3).inner_text())
                page.locator('.network-candidates > summary').click();page.locator('[data-relation="ZT-2"]').first.click()
                check(f'{engine}_{width}_relation','물가 변화' in page.locator('.evidence-block').inner_text())
                page.locator('summary').filter(has_text='독립 근거 검토').click()
                check(f'{engine}_{width}_details',page.locator('.caveat').is_visible())
                page.click('#compare');check(f'{engine}_{width}_comparison','같은 후보, 다른 선정 범위' in page.locator('#content').inner_text() and page.locator('.desk-kpis').count()==0)
                page.click('#desk')
                # Every date and asset must render without overflow, JS faults or future exit disclosure.
                days=page.locator('#date option').evaluate_all('(els)=>els.map(e=>e.value)')
                for day in days:
                    page.select_option('#date',day)
                    for asset in ['MES','ZT']:
                        page.click(f'[data-asset="{asset}"]')
                        check(f'{engine}_{width}_{day}_{asset}_layout',page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                        expected={'2026-12-07':{'MES':'관망','ZT':'매수'},'2026-12-08':{'MES':'매도','ZT':'매도'},'2026-12-09':{'MES':'매수','ZT':'관망'},'2026-12-10':{'MES':'신규 판단 없음','ZT':'신규 판단 없음'}}[day][asset]
                        check(f'{engine}_{width}_{day}_{asset}_saved_decision',expected in page.locator('.signal.selected .signal-detail').inner_text())
                        check(f'{engine}_{width}_{day}_{asset}_thesis',page.locator('#investment-thesis').is_visible())
                        check(f'{engine}_{width}_{day}_{asset}_historical_graph',page.locator('#relationship-svg').count()==(0 if day=='2026-12-10' else 1))
                        if width in [390,1440]:
                            name=f'{engine}_{width}_{day}_{asset}.png';page.screenshot(path=str(output/name),full_page=True,caret='initial');screenshots.append(name)
                page.select_option('#date','2026-12-08')
                check(f'{engine}_{width}_dec8_defaults_to_executed_sell','매도' in page.locator('.signal.selected .signal-detail').inner_text())
                initial=page.locator('#snapshot option').filter(has_text='최초 판단').first.get_attribute('value')
                page.locator('.judgment-history').evaluate('(el)=>el.open=true');page.select_option('#snapshot',initial)
                check(f'{engine}_{width}_dec8_initial_is_separate','판단 불가' in page.locator('.signal.selected .signal-detail').inner_text())
                retry=page.locator('#snapshot option').filter(has_text='재판단').first.get_attribute('value')
                page.locator('.judgment-history').evaluate('(el)=>el.open=true');page.select_option('#snapshot',retry)
                check(f'{engine}_{width}_recovered_sell','매도' in page.locator('.signal.selected .signal-detail').inner_text())
                check(f'{engine}_{width}_snapshot_shared',retry in page.url)
                original=page.locator('#relationship-svg').get_attribute('viewBox')
                page.click('#relation-in')
                check(f'{engine}_{width}_relationship_zoom',original!=page.locator('#relationship-svg').get_attribute('viewBox'))
                page.click('#relation-reset')
                node=page.locator('[data-network-node="F-ZT"]').first
                node.tap() if width<600 else node.click()
                check(f'{engine}_{width}_graph_node_evidence','ZT-' in page.locator('#relation-evidence h3').inner_text() and 'F-ZT' in page.locator('.network-node-detail').inner_text())
                page.select_option('#date','2026-12-09');page.click('[data-asset="MES"]');page.click('[data-chart="price"]')
                check(f'{engine}_{width}_no_future_exit', '7,290.75' not in page.locator('.trades').inner_text())
                if width in [320,390,430,768,1440]:
                    page.evaluate('scrollTo(0,0)')
                    name=f'{engine}_{width}_desk.png';page.screenshot(path=str(output/name),full_page=True,caret="initial");screenshots.append(name)
                page.select_option('#date','2026-12-10');page.click('[data-chart="pnl"]')
                if width in [390,1440]:
                    name=f'{engine}_{width}_final.png';page.screenshot(path=str(output/name),full_page=True,caret="initial");screenshots.append(name)
                check(f'{engine}_{width}_only_public_gets',all(m=='GET' and u.startswith(url+'/') for m,u in requests))
                check(f'{engine}_{width}_no_console_errors',not errors)
                browser_errors.extend(errors)
                if width==390:
                    context.set_offline(True);page.click('#refresh')
                    page.wait_for_timeout(300)
                    check(f'{engine}_offline_last_data',page.locator('#notice').is_visible() and '+$442.50' in page.locator('#content').inner_text())
                    context.set_offline(False)
                context.close()
                print(engine,width,'complete',flush=True)
            browser.close()
    # Small bounded concurrency probe, never a stress test of the trading service.
    def get(i):
        start=time.perf_counter()
        request=urllib.request.Request(url+('/data/public.json' if i%2 else '/'),headers={'User-Agent':'FuturesAlphaGraphDeploymentVerifier/1.0'})
        with urllib.request.urlopen(request,timeout=25) as response:
            content=response.read();return response.status,len(content),time.perf_counter()-start
    with concurrent.futures.ThreadPoolExecutor(max_workers=20) as pool:
        loads=list(pool.map(get,range(40)))
    check('40_static_requests_20_concurrent',all(r[0]==200 and r[1]>0 for r in loads))
    result=dict(target=url,checks=checks,all_pass=all(c['passed'] for c in checks),screenshots=screenshots,
                browser_errors=browser_errors,concurrency=dict(requests=40,concurrent=20,max_seconds=max(r[2] for r in loads)),
                real_device_test=False,webkit_note='Playwright WebKit emulation; not a physical iPhone or Safari installation')
    (output/('browser_external.json' if server is None else 'browser_local.json')).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    if server:server.shutdown()
    print(json.dumps(dict(all_pass=result['all_pass'],checks=len(checks),failed=[c for c in checks if not c['passed']]),ensure_ascii=False),flush=True)
    return result['all_pass']


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--url');args=p.parse_args()
    raise SystemExit(0 if run(args.url) else 1)
