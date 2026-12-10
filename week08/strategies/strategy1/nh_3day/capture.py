"""Independent headless browser PNG archiver, invoked by scheduled worker."""
import argparse,sys,traceback
from .common import *

def _capture_once(label,day=None,width=1440,height=1100,url=None,snapshot=None):
    from playwright.sync_api import sync_playwright
    day=day or str(now().astimezone(KST).date());safe=re.sub(r'[^A-Za-z0-9_-]','_',label)
    config=read(ROOT/'protocol.json',{});port=config.get('port',8807);url=url or f'http://127.0.0.1:{port}/?date={day}'
    if snapshot:url+='&capture='+snapshot
    folder=RUN/'screenshots'/day;folder.mkdir(parents=True,exist_ok=True);stamp=now().astimezone(KST).strftime('%H%M%S_%f');p=folder/f'{stamp}_{safe}_{width}.png'
    result=dict(requested_at=iso(),date=day,label=label,width=width,url=url,path=str(p),status='FAILED',parent_pid=os.getppid(),pid=os.getpid())
    try:
        with sync_playwright() as w:
            browser=w.chromium.launch(headless=True,channel='msedge',args=['--disable-gpu'])
            page=browser.new_page(viewport={'width':width,'height':height},device_scale_factor=1)
            page.goto(url,wait_until='networkidle',timeout=25000);page.wait_for_selector('[data-ready="true"]',timeout=20000)
            page.screenshot(path=str(p),full_page=True);result.update(status='SAVED',sha256=sha(p),bytes=p.stat().st_size);browser.close()
    except Exception as e:result['error']=type(e).__name__
    write(folder/(p.stem+'.json'),result);Store().event('SCREENSHOT',date=day,label=label,status=result['status'],path=str(p) if result['status']=='SAVED' else None)
    return result

def capture(label,day=None,width=1440,height=1100,url=None,snapshot=None):
    for attempt in range(3):
        try:result=_capture_once(label,day,width,height,url,snapshot)
        except Exception as e:result=dict(status='FAILED',error=type(e).__name__)
        if result.get('status')=='SAVED':return result
        Store().event('CAPTURE_RETRY',date=day,attempt=attempt+1,reason=result.get('error'))
        if attempt<2:time.sleep(2*(attempt+1))
    return result

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('label');p.add_argument('--date');p.add_argument('--width',type=int,default=1440);p.add_argument('--snapshot');a=p.parse_args();print(canonical(capture(a.label,a.date,a.width,snapshot=a.snapshot)))
