"""Compute rendered normal-text contrast, including SVG node labels."""
import json,sys,time
from pathlib import Path
from playwright.sync_api import sync_playwright
HERE=Path(__file__).resolve().parent.parent
BASE=sys.argv[1] if len(sys.argv)>1 else 'http://127.0.0.1:8814'
SCRIPT=r'''() => {
 const rgb=s=>{const n=s.match(/[\d.]+/g);return n?[+n[0],+n[1],+n[2],n[3]===undefined?1:+n[3]]:[0,0,0,0]};
 const mix=(a,b)=>a.slice(0,3).map((v,i)=>v*a[3]+b[i]*(1-a[3])).concat(1);
 const lum=c=>c.slice(0,3).map(v=>{v/=255;return v<=.04045?v/12.92:((v+.055)/1.055)**2.4}).reduce((s,v,i)=>s+v*[.2126,.7152,.0722][i],0);
 const background=e=>{const chain=[];let x=e;while(x){chain.push(x);x=x.parentElement}let b=[255,255,255,1];for(const x of chain.reverse()){const c=rgb(getComputedStyle(x).backgroundColor);if(c[3])b=mix(c,b)}return b};
 const out=[];
 for(const e of document.querySelectorAll('body *')){
  const box=e.getBoundingClientRect(),cs=getComputedStyle(e);if(box.width<=0||box.height<=0||box.bottom<=0||cs.visibility==='hidden')continue;
  if(!['INPUT','SELECT'].includes(e.tagName)&&![...e.childNodes].some(n=>n.nodeType===3&&n.textContent.trim()))continue;
  if(['SCRIPT','STYLE','OPTION','TITLE'].includes(e.tagName.toUpperCase()))continue;
  const svg=e instanceof SVGElement;if(svg&&!['text','tspan'].includes(e.tagName))continue;
  let bg=background(e);const node=e.closest('.network-node');if(svg&&node){const rect=node.querySelector('rect');if(rect)bg=mix(rgb(getComputedStyle(rect).fill),bg)}
  let fg=rgb(svg?cs.fill:cs.color),opacity=1,x=e;while(x){opacity*=+getComputedStyle(x).opacity;x=x.parentElement}fg[3]*=opacity;fg=mix(fg,bg);
  const l=[lum(fg),lum(bg)].sort((a,b)=>a-b),ratio=(l[1]+.05)/(l[0]+.05);
  out.push({tag:e.tagName,cls:typeof e.className==='string'?e.className:e.className.baseVal,text:(e.value||e.textContent).trim().slice(0,55),ratio:+ratio.toFixed(3),fg:fg.slice(0,3),bg:bg.slice(0,3)});
 }
 return out;
}'''
reports=[];fail=[]
with sync_playwright() as pw:
    for engine in ['chromium','webkit']:
        b=getattr(pw,engine).launch(headless=True,**({'channel':'msedge'} if engine=='chromium' else {}))
        for width in [390,1440]:
            c=b.new_context(viewport={'width':width,'height':920},is_mobile=width<600,has_touch=width<600)
            page=c.new_page();page.goto(BASE+'/?date=2026-12-08',wait_until='networkidle');page.wait_for_selector('#investment-thesis');page.click('#theme-toggle')
            for view in ['desk','compare','performance']:
                page.click('#'+view);time.sleep(.25)
                rows=page.evaluate(SCRIPT);bad=[r for r in rows if r['ratio']<4.5]
                reports.append(dict(engine=engine,width=width,view=view,checked=len(rows),minimum=min(r['ratio'] for r in rows),failures=bad));fail.extend(bad)
                page.screenshot(path=str(HERE/f'artifacts/aa_{view}_{engine}_{width}.png'),full_page=width==1440)
                page.locator('details').evaluate_all('(es)=>es.forEach(e=>e.open=true)');extra=page.evaluate(SCRIPT);bad=[r for r in extra if r['ratio']<4.5];reports.append(dict(engine=engine,width=width,view=view+'_expanded',checked=len(extra),minimum=min(r['ratio'] for r in extra),failures=bad));fail.extend(bad);page.locator('details').evaluate_all('(es)=>es.forEach(e=>e.open=false)')
            page.click('#desk');page.click('#date-calendar');time.sleep(.1);rows=page.evaluate(SCRIPT);bad=[r for r in rows if r['ratio']<4.5];reports.append(dict(engine=engine,width=width,view='calendar_picker',checked=len(rows),minimum=min(r['ratio'] for r in rows),failures=bad));fail.extend(bad)
            c.close()
        b.close()
report=dict(all_pass=not fail,reports=reports,threshold=4.5)
(HERE/'artifacts/contrast_aa.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
print(json.dumps(dict(all_pass=not fail,checked=sum(r['checked'] for r in reports),failures=fail[:35]),ensure_ascii=False))
raise SystemExit(1 if fail else 0)
