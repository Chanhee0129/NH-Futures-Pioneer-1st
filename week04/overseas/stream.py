"""DEMO-only FA/FB/O1 receiver; REST remains authoritative for account state.

Wire protocol follows the NH SDK's realtime/link.py and nh_api/catalog.py.
No URL, session key, token, account field or arbitrary error body is logged.
"""
import asyncio
from collections import Counter
from datetime import datetime, timezone
import json
import os
from urllib import request, parse

from week03.archive.src.data.http import NoRedirect


def websocket_key(client):
    if os.environ.get('NH_ENV', 'DEMO') != 'DEMO' or not client.authentication.get('demo_scope_confirmed'):
        raise ValueError('DEMO_SCOPE_REQUIRED')
    req = request.Request('https://apidemo.futures.co.kr/permission/v1/web-socket-key',
                          headers={'Authorization': 'Bearer '+client._token})
    with request.build_opener(NoRedirect()).open(req, timeout=10) as response:
        data = json.loads(response.read(100000))
    key = data.get('access_key')
    if not isinstance(key, str) or not key or any(c.isspace() for c in key):
        raise ValueError('WEBSOCKET_KEY_INVALID')
    client._secrets.append(key)
    return key


class DemoStream:
    def __init__(self, client, symbols, emit, *, on_order=None):
        self.client, self.symbols, self.emit = client, frozenset(symbols), emit
        self.on_order = on_order
        self.counts = Counter()
        self.acknowledged = set()
        self.connected = False
        self.epoch = 0
        self.last_received = None

    def data(self, message, received):
        if 'code' in message:
            code = message['code']
            data = message.get('data') or {}
            action, symbol = data.get('action_code'), data.get('action_sym', '')
            if code == 'RT_INIT' and action in ('FA', 'FB', 'O1'):
                self.acknowledged.add((action, symbol))
            if code != 'pingpong':
                self.emit({'api': 'WS_CONTROL', 'code': code if code in ('RT_INIT','RT_FAIL','INIT') else 'OTHER',
                           'action': action, 'symbol': symbol if symbol in self.symbols else '',
                           'received_at': received.isoformat()})
            return
        header, body = message.get('header', {}), message.get('body', {})
        action, symbol = header.get('action_code'), header.get('action_sym')
        if action not in ('FA','FB','O1') or not isinstance(body, dict):
            return
        if action != 'O1' and symbol not in self.symbols:
            raise ValueError('WS_SYMBOL_MISMATCH')
        self.counts[action] += 1
        self.last_received = received
        if action == 'O1':
            # The raw account event stays in memory. Persist only a strict allowlist.
            safe = {k:v for k,v in body.items() if k in ('ord_no','exec_no','sym','trd_div','ord_sts',
                    'ord_qty','exec_qty','rem_ord_qty','cxl_qty','ord_pric','exec_pric','ord_dt','exec_tm','rcv_tm')}
            if self.on_order:
                self.on_order(body, received, self.epoch)
            body = safe
        self.emit({'api':action,'symbol':symbol if action != 'O1' else '', 'raw':body,
                   'received_at':received.isoformat(),'connection_epoch':self.epoch})

    async def run(self, stop):
        import websockets
        for attempt in range(3):
            if stop.is_set(): break
            try:
                key = await asyncio.to_thread(websocket_key, self.client)
                url = 'wss://apidemo.futures.co.kr/trade/ws-stream?access_key='+parse.quote(key, safe='')
                async with websockets.connect(url, ping_interval=None, open_timeout=10, close_timeout=5,
                                              max_size=1000000) as socket:
                    await socket.send(json.dumps({'header':{'api_ver':'1','action':'0'},
                        'body':{'action_code':'session_init','session_token':self.client._token}}))
                    while True:
                        msg = json.loads(await asyncio.wait_for(socket.recv(), 10))
                        if msg.get('code') == 'pingpong':
                            await socket.send(json.dumps(msg)); continue
                        if msg.get('code') != 'INIT' or msg.get('msg') != 'INIT_SUCCESS':
                            raise ValueError('WS_INIT_REJECTED')
                        break
                    self.epoch += 1
                    self.connected = True
                    self.acknowledged.clear()
                    for action, symbol in [('O1','')]+[(a,s) for s in sorted(self.symbols) for a in ('FA','FB')]:
                        body={'action_code':action}
                        if symbol: body['action_sym']=symbol
                        await socket.send(json.dumps({'header':{'api_ver':'1','action':'A'},'body':body}))
                    while not stop.is_set():
                        try: msg=json.loads(await asyncio.wait_for(socket.recv(), 1))
                        except asyncio.TimeoutError: continue
                        if msg.get('code') == 'pingpong': await socket.send(json.dumps(msg))
                        else: self.data(msg, self.client.clock())
            except Exception as exc:
                self.emit({'api':'WS_ERROR','error_type':type(exc).__name__,'attempt':attempt+1,
                           'received_at':self.client.clock().isoformat()})
            finally:
                self.connected=False
                self.acknowledged.clear()
            if not stop.is_set():
                try: await asyncio.wait_for(stop.wait(), min(2**attempt,4))
                except asyncio.TimeoutError: pass


async def capture(output, duration=200, roots=('M2K','MYM'), discovery=None):
    from pathlib import Path
    from datetime import timedelta
    from .api import ReadClient
    from .catalog import fetch_catalog
    from .market import KST
    destination=Path(output); destination.mkdir(parents=True,exist_ok=False)
    if discovery is not None:
        # Use the exact NH symbols the discovery selected (rolled months included).
        contracts={r:discovery['contracts'][r]['master'] for r in roots}
    else:
        catalog,_=await asyncio.to_thread(fetch_catalog)
        contracts={r:catalog[r] for r in roots}
    client=ReadClient(); await asyncio.to_thread(client.connect)
    records=[]
    with (destination/'capture.jsonl').open('x',encoding='utf-8') as file:
        def emit(row):
            records.append(row);file.write(json.dumps(row)+'\n');file.flush()
        stop=asyncio.Event();stream=DemoStream(client,[c['code'] for c in contracts.values()],emit)
        task=asyncio.create_task(stream.run(stop))
        end=asyncio.get_running_loop().time()+duration
        try:
            while asyncio.get_running_loop().time()<end:
                for c in contracts.values():
                    now=client.clock().astimezone(KST)
                    body=await asyncio.to_thread(client.chart,c['code'],now-timedelta(days=1),now,10)
                    emit({'api':'chart-minute','symbol':c['code'],'raw':body,
                          'sent_at':client.last_sent,'received_at':client.last_received.isoformat()})
                await asyncio.sleep(3)
        finally:
            stop.set();await task
    summary={'counts':dict(stream.counts),'connections':stream.epoch,'records':len(records),'orders_sent':0}
    (destination/'summary.json').write_text(json.dumps(summary,indent=2),encoding='utf-8')
    print(json.dumps(summary))


if __name__=='__main__':
    import argparse
    import json
    from pathlib import Path
    p=argparse.ArgumentParser();p.add_argument('--out',required=True);p.add_argument('--duration',type=int,default=200)
    p.add_argument('--roots',default='M2K,MYM',help='Comma-separated roots present in --discovery (or the master)')
    p.add_argument('--discovery',help='discovery.json whose selected contract months are captured')
    args=p.parse_args()
    if not 180<=args.duration<=600:p.error('duration must be 180..600 seconds')
    discovery=json.loads(Path(args.discovery).read_text(encoding='utf-8')) if args.discovery else None
    asyncio.run(capture(args.out,args.duration,tuple(args.roots.split(',')),discovery))
