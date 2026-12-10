"""Performance, incidents and three-column mobile graph acceptance tests."""
import argparse,functools,http.server,json,threading
from pathlib import Path
from playwright.sync_api import sync_playwright
from browser_verify import Handler

HERE=Path(__file__).resolve().parent
def run(url=None):
    server=None
    if not url:
        server=http.server.ThreadingHTTPServer(('127.0.0.1',0),functools.partial(Handler,directory=str(HERE/'dist')))
        threading.Thread(target=server.serve_forever,daemon=True).start();url=f'http://127.0.0.1:{server.server_port}'
    checks=[];shots=[];errors=[]
    def check(name,ok):
        checks.append(dict(test=name,passed=bool(ok)))
        if not ok:print('FAIL',name,flush=True)
    with sync_playwright() as pw:
        for engine in ['chromium','webkit']:
            browser=getattr(pw,engine).launch(headless=True,**({'channel':'msedge'} if engine=='chromium' else {}))
            for name,options in [('small_320',dict(viewport=dict(width=320,height=568),is_mobile=True,has_touch=True,device_scale_factor=2)),('iphone_se',pw.devices['iPhone SE']),('iphone_13',pw.devices['iPhone 13']),('iphone_14_pro',pw.devices['iPhone 14 Pro']),('iphone_14_pro_max',pw.devices['iPhone 14 Pro Max']),('tablet',dict(viewport=dict(width=768,height=1024),has_touch=True)),('desktop',dict(viewport=dict(width=1440,height=920)))]:
                options={k:v for k,v in options.items() if k!='default_browser_type'};ctx=browser.new_context(**options,locale='ko-KR',timezone_id='Asia/Seoul');page=ctx.new_page();page.set_default_timeout(8000);local=[];page.on('pageerror',lambda e:local.append(str(e)));prefix=engine+'_'+name
                page.goto(url+'/?date=2026-12-09&graph=ALL&view=desk',wait_until='networkidle');page.wait_for_selector('[data-ready="true"]')
                check(prefix+'_default_shows_all_candidates',page.locator('.candidate').count()==12)
                check(prefix+'_all_screened_events_represented',page.locator('[data-tier="0"]').evaluate_all('(es)=>new Set(es.flatMap(e=>e.dataset.members.split(",").filter(Boolean))).size===188'))
                check(prefix+'_only_real_futures',page.locator('.network-node.future').count()==2)
                check(prefix+'_no_node_count_badges',page.locator('.network-node circle,.node-degree').count()==0)
                check(prefix+'_minimal_three_controls',page.locator('#flow-toggle').count()==0 and page.locator('.network-view-controls button').count()==3)
                check(prefix+'_counts_above_graph',page.locator('#network-visible-count').evaluate('(e)=>e.getBoundingClientRect().top<document.querySelector("#relation-canvas").getBoundingClientRect().top'))
                check(prefix+'_toolbar_compact_and_touchable',page.locator('.network-view-controls button').evaluate_all('(es)=>es.every(e=>{const b=e.getBoundingClientRect();return b.height>=32&&b.height<=42})'))
                check(prefix+'_node_labels_fit',page.locator('.network-node').evaluate_all('(es)=>es.every(e=>{const r=e.querySelector("rect").getBBox();return [...e.querySelectorAll("text:not(.node-degree)")].every(t=>{const b=t.getBBox();return b.x>=r.x+1&&b.x+b.width<=r.x+r.width-1})})'))
                check(prefix+'_brand_subtitle',page.locator('.brand small').inner_text()=='EVENT-DRIVEN FUTURES RESEARCH')
                names=[('desk','관계 분석·투자 판단','Trading Intelligence'),('compare','전략 비교·검증','Strategy Analysis'),('performance','거래 성과·운영','Performance & Operations')]
                check(prefix+'_consistent_menu_names',all(page.locator('#'+key+' b').inner_text()==ko and page.locator('#'+key+' span').inner_text()==en for key,ko,en in names))
                check(prefix+'_menu_text_fits',page.locator('.view-tabs button').evaluate_all('(es)=>es.every(e=>e.scrollWidth<=e.clientWidth+1)'))
                if name in ['iphone_se','iphone_13','iphone_14_pro_max','desktop']:
                    shot='universe_'+prefix+'.png';page.locator('.network-visual').screenshot(path=str(HERE/'artifacts'/shot));shots.append(shot)
                group=page.locator('.network-node.grouped').evaluate_all('(es)=>es.find(e=>e.dataset.members.split(",").length>12).dataset.networkNode')
                page.locator(f'[data-network-node="{group}"]').click()
                check(prefix+'_large_family_has_pagination',page.locator('.candidate-page').count()==1)
                before=page.locator('[data-tier="0"]:not(.grouped):not(.candidate-page)').evaluate_all('(es)=>es.map(e=>e.dataset.networkNode).sort().join(",")')
                page.locator('.candidate-page').click()
                after=page.locator('[data-tier="0"]:not(.grouped):not(.candidate-page)').evaluate_all('(es)=>es.map(e=>e.dataset.networkNode).sort().join(",")')
                check(prefix+'_pagination_changes_actual_contracts',before!=after)
                check(prefix+'_expanded_leaders_still_single_column',page.locator('[data-tier="0"] rect').evaluate_all('(es)=>new Set(es.map(e=>e.getAttribute("x"))).size===1'))
                excluded=page.locator('[data-tier="0"].screened-node:not(.grouped):not(.candidate-page)').first
                excluded.click()
                check(prefix+'_unconnected_candidate_has_own_evidence','연결 기록 없음' in page.locator('#relation-evidence').inner_text() and '최종 판단 기여 없음' in page.locator('#relation-evidence').inner_text())
                check(prefix+'_unconnected_candidate_has_no_pulse',page.locator('.edge-pulse').count()==0)
                page.click('#network-group')
                for key,ko,en in names:
                    page.click('#'+key)
                    check(prefix+'_view_name_'+key,page.locator('#view-title').inner_text()==ko and page.locator('#view-kicker').inner_text()==en.upper() and page.title()=='Semantic Alpha · '+ko)
                page.click('#desk')
                page.click('#network-candidate-nodes')
                geometry=page.locator('.network-node').evaluate_all('(els)=>els.map(e=>({tier:e.dataset.tier,x:+e.querySelector("rect").getAttribute("x"),y:+e.querySelector("rect").getAttribute("y"),h:+e.querySelector("rect").getAttribute("height")}))')
                check(prefix+'_three_single_columns',all(len({e['x'] for e in geometry if e['tier']==str(t)})==1 for t in range(3)))
                xs=[next(e['x'] for e in geometry if e['tier']==str(t)) for t in range(3)];check(prefix+'_leader_follower_futures_left_to_right',xs[0]<xs[1]<xs[2])
                check(prefix+'_no_node_overlap',all(all(b['y']>=a['y']+a['h']+5 for a,b in zip(sorted([e for e in geometry if e['tier']==str(t)],key=lambda x:x['y']),sorted([e for e in geometry if e['tier']==str(t)],key=lambda x:x['y'])[1:])) for t in range(3)))
                check(prefix+'_compact_graph',page.locator('#relationship-svg').bounding_box()['height']<500)
                if name.startswith('iphone') or name=='small_320':
                    check(prefix+'_internal_zoom',page.evaluate('relationZoom===1'));page.click('#relation-in');check(prefix+'_zoom_changes_viewbox',page.evaluate('relationZoom>1'));page.click('#relation-reset')
                    page.click('#network-group');check(prefix+'_expanded_still_single_column',page.locator('[data-tier="0"] rect').evaluate_all('(es)=>new Set(es.map(e=>e.getAttribute("x"))).size===1'));page.click('#network-group')
                if name in ['iphone_se','iphone_13','iphone_14_pro_max','desktop']:
                    shot='columns_'+prefix+'.png';page.locator('#relation-canvas').screenshot(path=str(HERE/'artifacts'/shot));shots.append(shot)
                page.click('#network-candidate-nodes')
                check(prefix+'_all_twelve_candidate_nodes',page.locator('.network-node.candidate').count()==12)
                check(prefix+'_candidate_nodes_are_actual_relations',page.locator('.network-node.candidate').evaluate_all('(es)=>es.every(e=>networkRows().some(r=>"C-"+r.id===e.dataset.networkNode))'))
                check(prefix+'_candidate_node_selection_4_8',page.locator('.candidate-selected').count()==4 and page.locator('.candidate-excluded').count()==8)
                check(prefix+'_candidate_middle_single_column',page.locator('.candidate rect').evaluate_all('(es)=>new Set(es.map(e=>e.getAttribute("x"))).size===1'))
                for product in ['MES','ZT']:
                    page.select_option('#network-asset',product)
                    check(prefix+'_six_candidates_'+product,page.locator('.candidate').count()==6 and page.locator('.candidate-selected').count()==2)
                    page.locator(f'[data-network-node="C-{product}-6"]').click()
                    check(prefix+'_excluded_candidate_click_'+product,'기여 없음' in page.locator('.contribution').inner_text() and page.locator('.edge-pulse').count()==0)
                    page.locator(f'[data-network-node="C-{product}-1"]').click()
                    check(prefix+'_selected_candidate_path_'+product,page.locator('.edge-pulse').count()==2)
                page.select_option('#network-asset','MES');page.click('#relation-reset')
                if name in ['iphone_se','iphone_13','iphone_14_pro_max','desktop']:
                    shot='candidates_'+prefix+'.png';page.locator('#relation-canvas').screenshot(path=str(HERE/'artifacts'/shot));shots.append(shot)
                page.click('#network-candidate-nodes');page.select_option('#network-asset','ALL')
                page.click('#performance');check(prefix+'_third_menu',page.locator('#performance').get_attribute('aria-pressed')=='true' and page.locator('.perf-calendar').count()==1 and page.locator('.strategy-card').count()==0)
                check(prefix+'_gross_total_when_cost_incomplete',page.locator('#perf-total-net').inner_text()=='+$442.50')
                check(prefix+'_confirmed_net_subtotal','120.25' in page.locator('.perf-kpis').inner_text())
                check(prefix+'_unrealized_zero_no_position',page.locator('#perf-unrealized').inner_text()=='$0.00')
                check(prefix+'_closed_count',page.locator('#perf-trades').inner_text()=='4')
                check(prefix+'_calendar_exit_days',page.locator('[data-perf-day="2026-12-08"] .calendar-value').inner_text()=='+39.06' and page.locator('[data-perf-day="2026-12-09"] .calendar-value').inner_text()=='+117.19')
                check(prefix+'_calendar_unknown_cost',page.locator('[data-perf-day="2026-12-10"] .calendar-value').inner_text()=='+286.25' and '비용 미확인 1건' in page.locator('.perf-basis').text_content())
                check(prefix+'_calendar_unknown_weekend',page.locator('[data-perf-day="2026-12-06"]').get_attribute('class').find('unknown')>=0)
                check(prefix+'_future_not_zero',page.locator('[data-perf-day="2026-12-11"]').is_disabled())
                check(prefix+'_incident_days',all(page.locator(f'[data-perf-day="2026-12-0{n}"] .incident-dot').count()==1 for n in [7,8,9]))
                check(prefix+'_no_normal_guard_warning',page.locator('[data-perf-day="2026-12-10"] .incident-dot').count()==0)
                page.click('[data-perf-day="2026-12-08"]');check(prefix+'_day_detail_and_incidents','39.06' in page.locator('.perf-day-summary').inner_text() and '주문 접수 미확정' in page.locator('.incident-list').inner_text())
                check(prefix+'_original_order_not_claimed_resolved','원접수 미확정' in page.locator('.incident-list').inner_text())
                check(prefix+'_repeat_order_grouped',page.locator('.incident-list .incident-card-title').filter(has_text='주문 접수 미확정').count()==1)
                order=page.locator('.incident-list .incident-card').filter(has_text='주문 접수 미확정');order.locator('summary').click()
                check(prefix+'_incident_details_expand',order.locator('dl').is_visible() and all(word in order.inner_text() for word in ['대상','유형','거래 영향','조치','상태']))
                order.locator('summary').click();check(prefix+'_incident_details_collapse',not order.locator('dl').is_visible())
                for f in ['NH','KALSHI','INTERNAL','ALL']:
                    page.click(f'[data-incident-filter="{f}"]');check(prefix+'_incident_filter_'+f,page.locator(f'[data-incident-filter="{f}"]').get_attribute('class')=='selected')
                check(prefix+'_reports_separate',page.locator('.api-reviews .incident-card').count()==5 and not page.locator('.api-reviews .incident-card').first.is_visible())
                page.locator('.api-reviews').evaluate('(e)=>e.open=true');check(prefix+'_reports_no_false_fix_claim','미확인' in page.locator('.api-reviews').inner_text());page.locator('.api-reviews').evaluate('(e)=>e.open=false')
                for asset in ['ZT','MES','ALL']:
                    page.click(f'[data-perf-asset="{asset}"]');expected={'ZT':'+$124.25','MES':'+$286.25','ALL':'+$442.50'}[asset];check(prefix+'_asset_'+asset,page.locator('#perf-total-net').inner_text()==expected)
                    check(prefix+'_contribution_filter_'+asset,page.locator('.perf-contribution article').count()==(2 if asset=='ALL' else 1))
                for scope in ['year','month','all']:
                    page.click(f'[data-perf-scope="{scope}"]')
                    for mode in ['return','monthly','net']:
                        page.click(f'[data-perf-chart="{mode}"]');check(prefix+'_chart_'+scope+'_'+mode,page.locator('.perf-svg').count()==1 and page.locator('[data-perf-point]').count()>0)
                page.locator('[data-perf-point]').first.click();check(prefix+'_chart_interactive','2026-12-07' in page.locator('#perf-chart-selection').inner_text())
                page.click('#perf-prev');check(prefix+'_previous_month',page.locator('#perf-month').input_value()=='11' and page.locator('#perf-month-net').inner_text()=='미확정' and '2026-11-01' in page.locator('.perf-day-detail').inner_text());page.click('#perf-next')
                page.select_option('#perf-year','2027');check(prefix+'_year_selection',page.locator('#perf-year').input_value()=='2027');page.select_option('#perf-year','2026')
                page.select_option('#perf-month','1');check(prefix+'_month_selection',page.locator('#perf-month').input_value()=='1');page.select_option('#perf-month','12')
                check(prefix+'_no_horizontal_overflow',page.evaluate('document.documentElement.scrollWidth<=innerWidth'))
                check(prefix+'_calendar_text_fits',page.locator('.calendar-value').evaluate_all('(els)=>els.every(e=>e.scrollWidth<=e.clientWidth+1)'))
                check(prefix+'_calendar_seven_columns',page.locator('.calendar-days').evaluate('(e)=>getComputedStyle(e).gridTemplateColumns.split(" ").length===7'))
                page.click('[data-perf-day="2026-12-08"]')
                if name in ['iphone_se','iphone_13','iphone_14_pro_max','desktop']:
                    page.evaluate('scrollTo(0,0)');shot='performance_'+prefix+'.png';page.screenshot(path=str(HERE/'artifacts'/shot),full_page=True);shots.append(shot)
                check(prefix+'_performance_deeplink','view=performance' in page.url and 'pd=2026-12-08' in page.url);page.reload(wait_until='networkidle');page.wait_for_selector('.perf-calendar');check(prefix+'_reload_restores_selection',page.locator('[data-perf-day="2026-12-08"]').get_attribute('class').find('selected')>=0)
                page.click('#perf-open-desk');check(prefix+'_calendar_to_actual_desk',page.locator('#date').input_value()=='2026-12-08' and page.locator('.signal.selected .sell').count()==1)
                check(prefix+'_no_javascript_errors',not local);errors.extend(local);ctx.close();print(prefix,'done',flush=True)
            browser.close()
    if server:server.shutdown()
    result=dict(target=url,all_pass=all(c['passed'] for c in checks),checks=checks,screenshots=shots,browser_errors=errors,real_device_test=False,iphone_note='iPhone device viewport, pixel ratio, user agent and touch emulation in Chromium/WebKit; not physical hardware')
    filename='performance_browser_external.json' if url.startswith('https://') else 'performance_browser_local.json';(HERE/'artifacts'/filename).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(dict(all_pass=result['all_pass'],checks=len(checks),failed=[c['test'] for c in checks if not c['passed']]),ensure_ascii=False));return result['all_pass']
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--url');args=p.parse_args();raise SystemExit(0 if run(args.url) else 1)
