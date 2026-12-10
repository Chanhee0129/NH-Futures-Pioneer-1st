"""Browser regression for public polling, using only a loopback read-model fixture."""
import functools,http.server,json,threading
from pathlib import Path
from playwright.sync_api import sync_playwright

HERE=Path(__file__).resolve().parents[1]
class Handler(http.server.SimpleHTTPRequestHandler):
    def log_message(self,*a):pass

def run():
    server=http.server.ThreadingHTTPServer(('127.0.0.1',0),functools.partial(Handler,directory=str(HERE/'dist')))
    threading.Thread(target=server.serve_forever,daemon=True).start()
    payload=json.loads((HERE/'dist/data/public.json').read_text(encoding='utf8'));calls=[];checks={}
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='msedge',headless=True);page=browser.new_page()
        def api(route):
            if '/team' in route.request.url:
                calls.append(route.request.method)
                route.fulfill(json=dict(payload=payload,synced_at=payload['published_at']))
            else:route.fulfill(status=401,json={'error':'unauthorized'})
        page.route('**/api/personal/**',api);page.clock.install()
        page.goto('http://127.0.0.1:'+str(server.server_port)+'/?date=2026-12-09',wait_until='networkidle')
        page.wait_for_selector('[data-ready="true"]');before=len(calls)
        page.evaluate("window.savedContent=document.querySelector('#content').firstElementChild")
        page.clock.fast_forward(45010);page.wait_for_timeout(500)
        checks['public_poll_reads_latest']=len(calls)>before
        checks['unchanged_poll_preserves_open_content']=page.evaluate("window.savedContent===document.querySelector('#content').firstElementChild")
        checks['historical_date_preserved']=page.locator('#date').input_value()=='2026-12-09'
        before=len(calls);page.evaluate("accountScope='personal'");page.clock.fast_forward(45010);page.wait_for_timeout(500)
        checks['personal_account_not_polled']=len(calls)==before
        page.evaluate("accountScope='team'");page.click('#refresh');page.wait_for_timeout(500)
        checks['manual_refresh_still_reads_latest']=len(calls)>before
        checks['only_get_requests']=all(x=='GET' for x in calls)
        browser.close()
    server.shutdown();print(json.dumps(checks));assert all(checks.values())
    return checks

if __name__=='__main__':run()
