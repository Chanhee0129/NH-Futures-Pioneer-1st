"""Release acceptance for both themes, date search/calendar and numeric performance."""
import json,time,sys
from pathlib import Path
from playwright.sync_api import sync_playwright
HERE=Path(__file__).resolve().parent.parent
BASE=sys.argv[1] if len(sys.argv)>1 else 'https://semantic-alpha-personal-check.pages.dev'
checks=[]
def check(name,value):
    checks.append(dict(name=name,passed=bool(value)))
    if not value:raise AssertionError(name)
def wait(page,expression):
    for _ in range(300):
        if page.evaluate(expression):return
        time.sleep(.1)
    raise AssertionError('Browser condition timed out')

with sync_playwright() as pw:
    for engine in ['chromium','webkit']:
        b=getattr(pw,engine).launch(headless=True,**({'channel':'msedge'} if engine=='chromium' else {}))
        for width in [320,375,390,430,1440]:
            c=b.new_context(viewport={'width':width,'height':900},is_mobile=width<600,has_touch=width<600,device_scale_factor=2 if width<600 else 1)
            page=c.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
            page.goto(BASE+'/?date=2026-12-08',wait_until='networkidle');page.wait_for_selector('#investment-thesis')
            prefix=engine+'_'+str(width)
            check(prefix+'_one_theme_switch',page.locator('#theme-toggle[role="switch"]').count()==1)
            for theme in ['dark','light']:
                if page.evaluate('document.documentElement.dataset.theme')!=theme:page.click('#theme-toggle')
                for date in ['2026-12-07','2026-12-08','2026-12-09','2026-12-10']:
                    page.fill('#date-input',date)
                    check(prefix+theme+date+'_immediate_date',page.evaluate('day')==date)
                    for a in ['MES','ZT']:
                        page.click('[data-asset="'+a+'"]')
                        check(prefix+theme+date+a+'_snapshot_correct',page.evaluate('currentSnapshot()?.date||null')==(None if date=='2026-12-10' else date))
                page.fill('#date-input','12-0')
                check(prefix+theme+'_partial_search',page.locator('#date-results [data-record-date]').count()==3)
                page.locator('#date-results [data-record-date="2026-12-08"]').click()
                check(prefix+theme+'_search_selected',page.evaluate('day')=='2026-12-08')
                page.click('#date-calendar')
                check(prefix+theme+'_record_dates_highlighted',page.locator('#date-month-grid .recorded').count()==4)
                page.locator('#date-month-grid [data-record-date="2026-12-09"]').click()
                check(prefix+theme+'_calendar_selected',page.evaluate('day')=='2026-12-09')
                page.click('#performance');time.sleep(.2)
                check(prefix+theme+'_realized_gross_numeric',page.locator('#perf-total-net').inner_text()=='+$442.50')
                check(prefix+theme+'_return_numeric',page.locator('#perf-total-return').inner_text()=='+0.4425%')
                check(prefix+theme+'_win_rate',page.locator('#perf-win-rate').inner_text()=='75.0%')
                check(prefix+theme+'_gross_mdd',page.locator('#perf-mdd').inner_text()=='0.0000%')
                check(prefix+theme+'_confirmed_net_distinct','120.25' in page.locator('.perf-kpis').inner_text())
                check(prefix+theme+'_calendar_real_exit_day','286.25' in page.locator('[data-perf-day="2026-12-10"]').inner_text())
                check(prefix+theme+'_curve_last_point','442.50' in page.locator('#perf-chart-selection').inner_text())
                check(prefix+theme+'_no_horizontal_overflow',page.evaluate('document.documentElement.scrollWidth<=innerWidth'))
                if theme=='light':check(prefix+'_profit_red',page.locator('#perf-total-net').evaluate('(e)=>getComputedStyle(e).color')=='rgb(198, 40, 40)')
                if width in [390,1440]:page.screenshot(path=str(HERE/f'artifacts/release_performance_{engine}_{width}_{theme}.png'),full_page=True)
                page.click('#desk');time.sleep(.2)
                if width in [390,1440]:page.screenshot(path=str(HERE/f'artifacts/release_desk_{engine}_{width}_{theme}.png'))
                check(prefix+theme+'_brand_visible',page.locator('.brand').evaluate('(e)=>getComputedStyle(e).color') not in ['rgb(255, 255, 255)'] if theme=='light' else True)
            page.reload();page.wait_for_selector('#theme-toggle');check(prefix+'_theme_persists',page.evaluate('document.documentElement.dataset.theme')=='light')
            check(prefix+'_no_js_errors',not errors)
            c.close()
        b.close()
report=dict(all_pass=True,url=BASE,checks=checks)
(HERE/'artifacts/release_browser.json').write_text(json.dumps(report,indent=2));print(json.dumps(dict(all_pass=True,checks=len(checks))))
