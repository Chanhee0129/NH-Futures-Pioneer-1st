"""Check compact portfolio connection copy and layout without changing credentials."""
import json,sys,time
from pathlib import Path
from playwright.sync_api import sync_playwright
HERE=Path(__file__).resolve().parent.parent
BASE=sys.argv[1] if len(sys.argv)>1 else 'http://127.0.0.1:8814'
checks=[]
def check(n,v):
 checks.append(dict(name=n,passed=bool(v)))
 if not v:raise AssertionError(n)
with sync_playwright() as pw:
 for engine in ['chromium','webkit']:
  b=getattr(pw,engine).launch(headless=True,**({'channel':'msedge'} if engine=='chromium' else {}))
  for width in [320,390,1440]:
   for theme in ['dark','light']:
    c=b.new_context(viewport={'width':width,'height':900},is_mobile=width<600,has_touch=width<600)
    p=c.new_page();errors=[];p.on('pageerror',lambda e:errors.append(str(e)))
    p.goto(BASE+'/?account=personal',wait_until='networkidle');p.wait_for_selector('#nh-login');p.click('#connect-key');p.wait_for_selector('#personal-login')
    if p.evaluate('document.documentElement.dataset.theme')!=theme:p.click('#theme-toggle')
    prefix=f'{engine}_{width}_{theme}_'
    check(prefix+'title',p.locator('.personal-connect h2').inner_text()=='개인 포트폴리오')
    check(prefix+'description',p.locator('.personal-connect>p').first.inner_text()=='개인 모의계좌를 연결하여 투자 성과를 확인하세요.')
    check(prefix+'label',p.locator('label[for="personal-key"]').inner_text()=='계좌 연동 키')
    check(prefix+'button',p.locator('#personal-login button').inner_text()=='계좌 연결')
    check(prefix+'no_technical_copy',not any(x in p.locator('.personal-connect').inner_text() for x in ['로컬','run.py','스크립트']))
    check(prefix+'password_preserved',p.locator('#personal-key').get_attribute('type')=='password')
    check(prefix+'no_overflow',p.evaluate('document.documentElement.scrollWidth<=innerWidth'))
    check(prefix+'touch_size',p.locator('#personal-login button').bounding_box()['height']>=44)
    check(prefix+'compact',p.locator('.personal-connect').bounding_box()['height']<400)
    if width in [390,1440]:p.locator('.personal-connect').screenshot(path=str(HERE/f'artifacts/connect_{engine}_{width}_{theme}.png'))
    p.fill('#personal-key','invalid-key');p.locator('#personal-login button').click()
    p.wait_for_selector('#personal-login-status:not(:empty)')
    check(prefix+'validation_preserved',p.locator('#personal-key').input_value()=='' and '계좌 연동 키' in p.locator('#personal-login-status').inner_text())
    check(prefix+'no_js_errors',not errors)
    c.close()
  b.close()
r=dict(all_pass=True,url=BASE,checks=checks)
(HERE/'artifacts/connect_browser.json').write_text(json.dumps(r,ensure_ascii=False,indent=2),encoding='utf8')
print(json.dumps(dict(all_pass=True,checks=len(checks))))
