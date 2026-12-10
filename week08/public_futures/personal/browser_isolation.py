"""Visual and browser-session checks against the isolated Pages environment."""
import json,time
from pathlib import Path
from playwright.sync_api import sync_playwright

HERE=Path(__file__).resolve().parent.parent
state=json.loads((HERE/'private/isolation_accounts.json').read_text())
base=state['server'];accounts=state['accounts'];checks=[]
local_https=base.startswith('https://127.0.0.1:')
def wait(page,expression):
    for _ in range(300):
        if page.evaluate(expression):return
        time.sleep(.1)
    raise AssertionError("browser condition timeout")

def check(name,value):
    checks.append(dict(name=name,passed=bool(value)))
    if not value:raise AssertionError(name)

with sync_playwright() as pw:
    for engine in ['chromium','webkit']:
        browser=getattr(pw,engine).launch(headless=True,**({'channel':'msedge'} if engine=='chromium' else {}))
        for width in [320,375,390,430,1440]:
            ctx=browser.new_context(ignore_https_errors=local_https,viewport={'width':width,'height':900},is_mobile=width<600,has_touch=width<600,device_scale_factor=2 if width<600 else 1)
            page=ctx.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
            page.goto(base+'/?date=2026-12-08');page.wait_for_selector('[data-ready="true"]')
            check(f'{engine}_{width}_public_default',page.evaluate("accountScope==='team' && data.trades.length===4"))
            page.click('#scope-personal');page.wait_for_selector('#nh-login');page.click('#connect-key');page.wait_for_selector('#personal-key')
            check(f'{engine}_{width}_no_public_data_in_personal',page.evaluate('data===null'))
            page.fill('#personal-key',accounts[0]['read_key']);page.locator('#personal-login button').click()
            page.wait_for_selector('#perf-total-net')
            check(f'{engine}_{width}_account_a',page.evaluate("data.source_disclosure.includes('검증 A')"))
            check(f'{engine}_{width}_no_horizontal_overflow',page.evaluate('document.documentElement.scrollWidth<=innerWidth'))
            check(f'{engine}_{width}_secret_not_in_url_or_js_cookie',page.evaluate("!location.href.includes('sa_r_')&&!document.cookie.includes('sa_r_')"))
            req=[];page.on('request',lambda r:req.append(r.url) if '/api/personal/data?' in r.url else None)
            page.click('#refresh');wait(page,"!document.querySelector('#refresh').disabled")
            page.click('#refresh');wait(page,"!document.querySelector('#refresh').disabled")
            check(f'{engine}_{width}_refresh_bypasses_cache',len(req)>=2 and req[-1]!=req[-2])
            if width in [390,1440]:page.screenshot(path=str(HERE/f'artifacts/personal_{engine}_{width}.png'),full_page=True)
            page.click('#personal-logout');wait(page,"accountScope==='team'&&data!==null")
            page.click('#scope-personal');page.wait_for_selector('#nh-login');page.click('#connect-key');page.wait_for_selector('#personal-key')
            check(f'{engine}_{width}_logout_private_cleared',page.evaluate('data===null'))
            check(f'{engine}_{width}_no_js_errors',not errors)
            ctx.close()
        # Separate browser session B can never inherit A's authenticated cookie.
        ctx=browser.new_context(ignore_https_errors=local_https);page=ctx.new_page()
        page.goto(base+'/?account=personal#connect='+accounts[1]['read_key'])
        wait(page,"data!==null&&accountScope==='personal'")
        check(engine+'_second_session_b',page.evaluate("data.source_disclosure.includes('검증 B')"))
        check(engine+'_fragment_removed',page.evaluate("location.hash===''"))
        ctx.close();browser.close()
report=dict(all_pass=all(c['passed'] for c in checks),server=base,checks=checks)
(HERE/'artifacts/personal_browser.json').write_text(json.dumps(report,indent=2))
print(json.dumps(dict(all_pass=report['all_pass'],checks=len(checks))))
