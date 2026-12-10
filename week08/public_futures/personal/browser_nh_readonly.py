"""Local-only synthetic NH UI boundary tests; never authenticates with NH."""
import json,sys
from pathlib import Path
from playwright.sync_api import sync_playwright

BASE=sys.argv[1];assert BASE.startswith(('http://127.0.0.1:','https://127.0.0.1:'))
OUT=Path(sys.argv[2]);OUT.mkdir(parents=True,exist_ok=True)
KEY='UNIT_BROWSER_KEY_123456';SECRET='UNIT_BROWSER_SECRET_123456'
payload={'schema_version':1,'mode':'NH_DEMO_READ_ONLY','as_of':'2026-12-10T14:00:00Z','currency':'USD','period':{'start':'1970-01-01','end':'2026-12-10'},'balance':{'equity':1000,'unrealized':7},'positions':{'complete':True,'items':[{'symbol':'TEST-FUTURE','direction':'BUY','quantity':1,'average_price':100,'last_price':107,'unrealized':7,'currency':'USD','expiry':None}]},'fills':{'complete':True,'items':[{'symbol':'TEST-FUTURE','direction':'BUY','filled_quantity':1,'fill_price':100,'average_fill_price':100,'filled_at':'2026-12-10 08:35:00','order_date':'2026-12-10','currency':'USD','status':'FILLED'}]},'cumulative':{'complete':True,'total':{'realized':20,'net':18,'fees':2},'items':[]},'issues':[]}
checks=[]
def check(name,ok):
 assert ok,name
 checks.append(name)
with sync_playwright() as p:
 for engine in ['chromium','webkit']:
  browser=getattr(p,engine).launch(headless=True,**({'channel':'msedge'} if engine=='chromium' else {}))
  for width in [320,390,1440]:
   for theme in ['light','dark']:
    ctx=browser.new_context(ignore_https_errors=BASE.startswith('https:'),viewport={'width':width,'height':900},is_mobile=width<600,has_touch=width<600)
    page=ctx.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)));requests=[]
    def mock(route):
     r=route.request
     check('post_only',r.method=='POST')
     check('credentials_only_in_body',r.post_data_json=={'appKey':KEY,'appSecret':SECRET} and KEY not in r.url and SECRET not in r.url)
     check('cookie_omitted','cookie' not in r.headers)
     requests.append(True);route.fulfill(status=200,content_type='application/json',body=json.dumps({'data':payload}))
    page.route('**/api/nh/query',mock)
    page.goto(BASE);page.wait_for_selector('#app[data-ready="true"]')
    if page.evaluate('document.documentElement.dataset.theme')!=theme:page.click('#theme-toggle')
    page.click('#scope-personal');page.wait_for_selector('#nh-login')
    check('personal_performance_only',page.locator('#desk').is_hidden() and page.locator('#compare').is_hidden())
    page.fill('#nh-app-key',KEY);page.fill('#nh-app-secret',SECRET);page.click('#nh-login button');page.wait_for_selector('.nh-performance')
    check('one_query',len(requests)==1)
    check('known_fixture_shown',page.locator('.nh-performance').inner_text().count('TEST-FUTURE')==2)
    check('no_strategy_fabricated',not page.locator('.nh-performance').get_by_text('Investment Thesis').count())
    check('no_secret_storage',page.evaluate('([a,b])=>![location.href,document.cookie,JSON.stringify(localStorage),JSON.stringify(sessionStorage),document.body.innerText].some(s=>s.includes(a)||s.includes(b))',[KEY,SECRET]))
    check('no_page_overflow',page.evaluate('document.documentElement.scrollWidth<=innerWidth'))
    if width in [390,1440]:page.screenshot(path=str(OUT/f'nh-{engine}-{width}-{theme}.png'))
    page.click('#refresh');page.wait_for_selector('#nh-login')
    check('refresh_requires_credentials',page.locator('#nh-app-key').input_value()=='' and page.locator('#nh-app-secret').input_value()=='' and page.evaluate('nhSnapshot===null'))
    page.click('#scope-team');page.wait_for_selector('#app[data-ready="true"]')
    check('team_switch_clears_private',page.evaluate('accountScope==="team"&&nhSnapshot===null&&!nhMode'))
    check('no_browser_errors',not errors)
    ctx.close()
  browser.close()
report={'all_pass':True,'checks':len(checks),'browsers':['Chromium','WebKit'],'widths':[320,390,1440],'themes':['light','dark'],'data':'synthetic fixtures only','real_NH_requests':0}
(OUT/'nh-browser.json').write_text(json.dumps(report,indent=2),encoding='utf8');print(json.dumps(report))
