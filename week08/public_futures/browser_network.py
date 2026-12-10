"""Actual rendering, history filters and terminal workspace acceptance checks."""
import argparse,functools,http.server,json,threading
from pathlib import Path
from playwright.sync_api import sync_playwright
from browser_verify import Handler

HERE=Path(__file__).resolve().parent
def run(url=None,quick=False):
    server=None
    if not url:
        server=http.server.ThreadingHTTPServer(('127.0.0.1',0),functools.partial(Handler,directory=str(HERE/'dist')))
        threading.Thread(target=server.serve_forever,daemon=True).start();url=f'http://127.0.0.1:{server.server_port}'
    checks=[];screenshots=[];errors=[];animation_samples=[]
    def check(name,passed):
        checks.append(dict(test=name,passed=bool(passed)))
        if not passed:print('FAIL',name,flush=True)
    with sync_playwright() as pw:
        for engine in ['chromium','webkit']:
            browser=getattr(pw,engine).launch(headless=True,**({'channel':'msedge'} if engine=='chromium' else {}))
            for width in ([390,1440] if quick else [320,390,430,768,1440]):
                prefix=f'{engine}_{width}';ctx=browser.new_context(viewport=dict(width=width,height=920),is_mobile=width<600,has_touch=width<600,device_scale_factor=2 if width<600 else 1)
                page=ctx.new_page();page.set_default_timeout(8000);local_errors=[]
                page.on('pageerror',lambda e:local_errors.append(str(e)))
                page.goto(url+'/?date=2026-12-08&asset=MES&graph=ALL',wait_until='networkidle');page.wait_for_selector('[data-ready="true"]')
                for day in ['2026-12-07','2026-12-08','2026-12-09','2026-12-10']:
                    page.select_option('#date',day)
                    for product in ['ALL','MES','ZT']:
                        page.select_option('#network-asset',product)
                        for mode in ['all','valid','selected']:
                            page.select_option('#network-filter',mode)
                            key=f'{prefix}_{day}_{product}_{mode}'
                            check(key+'_layout',page.evaluate('document.documentElement.scrollWidth<=innerWidth'))
                            check(key+'_filter_saved',f'graph={product}' in page.url and f'relations={mode}' in page.url)
                            if day=='2026-12-10':check(key+'_no_fabricated_network',page.locator('#relationship-svg').count()==0)
                            else:
                                expected=(4 if product=='ALL' else 2) if mode=='selected' else (12 if product=='ALL' else 6)
                                check(key+'_real_candidate_count',page.evaluate('networkRows().length')==expected)
                                total=12 if product=='ALL' else 6
                                check(key+'_counts',page.locator('#network-count-all').inner_text()==str(total) and page.locator('#network-count-selected').inner_text()==str(total//3))
                page.select_option('#date','2026-12-08');page.select_option('#network-asset','ALL');page.select_option('#network-filter','all')
                check(prefix+'_actual_pre_entry_sell',page.locator('.network-decisions .sell').count()==2)
                initial=page.locator('#snapshot option').first.get_attribute('value')
                page.locator('.judgment-history').evaluate('(el)=>el.open=true');page.select_option('#snapshot',initial)
                check(prefix+'_initial_unknown_preserved','판단 불가' in page.locator('.network-decisions').inner_text())
                retry=page.locator('#snapshot option').filter(has_text='재판단').first.get_attribute('value')
                page.locator('.judgment-history').evaluate('(el)=>el.open=true');page.select_option('#snapshot',retry)
                check(prefix+'_retry_sell_preserved',page.locator('.network-decisions .sell').count()==2)
                styles=page.evaluate("""networkRows().map(r=>({id:r.id,selection:r.selection,rank:r.product_rank,score:r.llm_score,vote:networkHistory(r).vote,style:priorityStyle(r)}))""")
                check(prefix+'_stored_rank_line_width',all(s['style']['width']==(4.8 if s['rank']==1 else 3.8 if s['rank']==2 else 2.5 if s['rank']<=4 else 1.6) for s in styles))
                check(prefix+'_excluded_never_colored_as_execution',all(s['style']['color']=='#8d969e' and s['style']['dash'] for s in styles if s['selection']!='SELECTED'))
                check(prefix+'_vote_colors',all(s['style']['color']==('#65e0b0' if s['vote']>0 else '#ff8e83' if s['vote']<0 else '#d9c584') for s in styles if s['selection']=='SELECTED' and s['vote'] is not None))
                page.locator('#relationship-svg').scroll_into_view_if_needed();page.wait_for_timeout(90)
                check(prefix+'_flow_only_selected_paths',0<page.locator('.edge-pulse').count()<=6 and page.locator('.network-edge:not(.final) .edge-pulse').count()==0)
                check(prefix+'_comet_head_halo_and_trail',page.locator('.edge-flow').count()==page.locator('.edge-pulse').count()*4 and page.locator('.edge-pulse').evaluate_all('(els)=>els.every(e=>e.getAttribute("stroke")==="#f4fff9" && Number(e.getAttribute("stroke-width"))>=3.2 && parseFloat(e.style.getPropertyValue("--flow-lead"))===17)'))
                check(prefix+'_excluded_paths_remain_static',page.locator('.network-edge:not(.final) .edge-line').evaluate_all('(els)=>els.every(e=>getComputedStyle(e).animationName==="none" && e.getAttribute("stroke")==="#8d969e")'))
                positions=page.locator('.network-node rect').evaluate_all('(els)=>els.map(e=>[e.getAttribute("x"),e.getAttribute("y"),e.getAttribute("width"),e.getAttribute("height")])')
                start_offset=page.locator('.edge-pulse').first.evaluate('(e)=>getComputedStyle(e).strokeDashoffset');page.wait_for_timeout(160)
                end_offset=page.locator('.edge-pulse').first.evaluate('(e)=>getComputedStyle(e).strokeDashoffset')
                check(prefix+'_pulse_moves',start_offset!=end_offset)
                check(prefix+'_nodes_never_animate',positions==page.locator('.network-node rect').evaluate_all('(els)=>els.map(e=>[e.getAttribute("x"),e.getAttribute("y"),e.getAttribute("width"),e.getAttribute("height")])') and page.locator('.network-node').evaluate_all('(els)=>els.every(e=>getComputedStyle(e).animationName==="none")'))
                check(prefix+'_direction_follows_path',page.locator('.edge-pulse').first.evaluate('(e)=>e.getAttribute("d")===e.parentElement.querySelector(".edge-line").getAttribute("d") && e.getAttribute("pathLength")==="100"'))
                check(prefix+'_historical_flow_label','기록 경로' in page.locator('.flow-record-label').inner_text())
                page.click('#flow-toggle');check(prefix+'_flow_pause',page.locator('.edge-pulse').first.evaluate('(e)=>getComputedStyle(e).animationPlayState==="paused"'))
                page.click('#flow-toggle');page.locator('#relationship-svg').scroll_into_view_if_needed();page.wait_for_timeout(80)
                check(prefix+'_flow_resume',page.locator('.edge-pulse').first.evaluate('(e)=>getComputedStyle(e).animationPlayState==="running"'))
                page.evaluate('scrollTo(0,0)');page.wait_for_timeout(100)
                check(prefix+'_flow_offscreen_paused',page.locator('.edge-pulse').first.evaluate('(e)=>getComputedStyle(e).animationPlayState==="paused"'))
                page.locator('#relationship-svg').scroll_into_view_if_needed();page.wait_for_timeout(80)
                page.emulate_media(reduced_motion='reduce');page.wait_for_timeout(50)
                check(prefix+'_reduced_motion_static',page.locator('.edge-pulse').first.evaluate('(e)=>getComputedStyle(e).display==="none" && getComputedStyle(e).animationName==="none"') and page.locator('#flow-toggle').is_disabled())
                check(prefix+'_all_comet_layers_reduced',page.locator('.edge-flow').evaluate_all('(els)=>els.every(e=>getComputedStyle(e).display==="none" && getComputedStyle(e).animationName==="none")'))
                page.emulate_media(reduced_motion='no-preference');page.wait_for_timeout(50)
                if width==390:
                    sample=page.evaluate('''() => new Promise(resolve=>{const start=Date.now();let frames=0;const tick=()=>{frames++;const elapsed=Date.now()-start;if(elapsed<650)requestAnimationFrame(tick);else resolve({frames,elapsed_ms:elapsed,fps:frames*1000/elapsed})};requestAnimationFrame(tick)})''')
                    animation_samples.append(dict(engine=engine,viewport_width=width,**sample,physical_device=False))
                if page.evaluate('graphGrouped'):page.click('#network-group')
                ids=page.locator('[data-network-node]').evaluate_all('(els)=>els.map(e=>e.dataset.networkNode)')
                check(prefix+'_one_node_per_contract',len(ids)==9 and len(set(ids))==9)
                heights=page.locator('.network-node rect').evaluate_all('(els)=>els.map(e=>Number(e.getAttribute("height")))')
                check(prefix+'_degree_changes_node_size',max(heights)>min(heights))
                page.click('#network-group')
                grouped=page.locator('.network-node.grouped')
                check(prefix+'_grouping_available',grouped.count()==2)
                count=page.locator('.network-node').count();grouped.first.tap() if width<600 else grouped.first.click()
                check(prefix+'_group_expands_original_ids',page.locator('.network-node').count()==count+1)
                node=page.locator('[data-network-node="F-ZT"]');node.tap() if width<600 else node.click()
                check(prefix+'_node_inspection','F-ZT' in page.locator('.network-node-detail').inner_text())
                check(prefix+'_node_focus_entire_path_only',page.locator('.edge-pulse').count()>0 and page.locator('.edge-pulse').evaluate_all('(els)=>els.every(e=>e.parentElement.dataset.relations.split(",").every(id=>id.startsWith("ZT-")))'))
                page.locator('.network-candidates').evaluate('(el)=>el.open=true');page.locator('.network-candidates [data-relation="ZT-6"]').click()
                check(prefix+'_excluded_contribution','기여 없음' in page.locator('.contribution').inner_text())
                check(prefix+'_score_and_rank_details','LLM 경제적 강도' in page.locator('.priority-grid').inner_text() and '상품 내 6위' in page.locator('.priority-grid').inner_text())
                edge=page.locator('.network-edge.final').first
                check(prefix+'_edge_hover_evidence','통계' in edge.get_attribute('aria-label') and 'LLM' in edge.get_attribute('aria-label'))
                edge.focus();page.keyboard.press('Enter')
                check(prefix+'_edge_keyboard_selection','최종 선정' in page.locator('.network-state').inner_text())
                before=page.locator('#relationship-svg').get_attribute('viewBox');page.click('#relation-in')
                check(prefix+'_zoom',before!=page.locator('#relationship-svg').get_attribute('viewBox'))
                box=page.locator('#relationship-svg').bounding_box();page.mouse.move(box['x']+10,box['y']+box['height']-15);page.mouse.down();page.mouse.move(box['x']+45,box['y']+box['height']-45,steps=5);page.mouse.up()
                check(prefix+'_pan',page.evaluate('Math.abs(relationPan.x)+Math.abs(relationPan.y)>0'))
                page.click('#relation-reset')
                if width<600:
                    page.evaluate("""() => {const s=document.querySelector('#relationship-svg');const emit=(type,id,x)=>s.dispatchEvent(new PointerEvent(type,{bubbles:true,pointerId:id,pointerType:'touch',clientX:x,clientY:100}));emit('pointerdown',101,20);emit('pointerdown',102,80);emit('pointermove',102,170);emit('pointerup',101,20);emit('pointerup',102,170)}""")
                    check(prefix+'_pinch',page.evaluate('relationZoom>1'));page.click('#relation-reset')
                page.select_option('#date','2026-12-09');page.select_option('#network-asset','ALL')
                check(prefix+'_preserved_wait_graph',page.evaluate("networkRows().filter(r=>r.asset==='ZT'&&r.selection==='SELECTED').reduce((a,r)=>a+networkHistory(r).vote,0)===0"))
                if width in [390,1440]:
                    name=f'network_{engine}_{width}.png';page.locator('#relationship-panel').screenshot(path=str(HERE/'artifacts'/name));screenshots.append(name)
                    page.evaluate('scrollTo(0,0)');name=f'terminal_desk_{engine}_{width}.png';page.screenshot(path=str(HERE/'artifacts'/name),full_page=False);screenshots.append(name)
                for day in ['2026-12-07','2026-12-08','2026-12-09','2026-12-10']:
                    page.select_option('#date',day);page.click('#compare')
                    check(prefix+'_'+day+'_distinct_comparison',page.locator('.desk-kpis').count()==0 and page.locator('.comparison-kpis').count()==1 and page.locator('.strategy-card').count()==2)
                    check(prefix+'_'+day+'_comparison_layout',page.evaluate('document.documentElement.scrollWidth<=innerWidth'))
                    check(prefix+'_'+day+'_active_navigation',page.locator('#compare').get_attribute('aria-pressed')=='true' and page.locator('#desk').get_attribute('aria-pressed')=='false')
                    check(prefix+'_'+day+'_backtest_not_promoted',not page.locator('.legacy-comparison .compare-card').first.is_visible())
                page.select_option('#date','2026-12-08')
                page.locator('.rank-detail').evaluate('(el)=>el.open=true');check(prefix+'_rank_table',page.locator('.rank-table > div').count()==13)
                page.locator('.rank-detail').evaluate('(el)=>el.open=false')
                if width in [390,1440]:
                    page.evaluate('scrollTo(0,0)');name=f'terminal_compare_{engine}_{width}.png';page.screenshot(path=str(HERE/'artifacts'/name),full_page=True);screenshots.append(name)
                check(prefix+'_comparison_deeplink','view=compare' in page.url)
                page.reload(wait_until='networkidle');page.wait_for_selector('[data-ready="true"]');check(prefix+'_reload_preserves_view',page.locator('.comparison-kpis').count()==1)
                page.click('#desk');check(prefix+'_desk_restored',page.locator('.desk-kpis').count()==1 and page.locator('.operational-detail').get_attribute('open') is None)
                check(prefix+'_no_js_errors',not local_errors);errors.extend(local_errors);ctx.close();print(prefix,'done',flush=True)
            browser.close()
    if server:server.shutdown()
    result=dict(target=url,all_pass=all(c['passed'] for c in checks),checks=checks,browser_errors=errors,screenshots=screenshots,animation_samples=animation_samples,real_device_test=False)
    name='network_browser_external.json' if url.startswith('https://') else 'network_browser_local.json'
    (HERE/'artifacts'/name).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(dict(all_pass=result['all_pass'],checks=len(checks),failed=[c['test'] for c in checks if not c['passed']]),ensure_ascii=False),flush=True)
    return result['all_pass']
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--url');p.add_argument('--quick',action='store_true');a=p.parse_args();raise SystemExit(0 if run(a.url,a.quick) else 1)
