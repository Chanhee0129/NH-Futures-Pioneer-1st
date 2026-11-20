"""NH FA/FB stream using the same session-init/pingpong protocol as the existing collector."""
import asyncio
from datetime import datetime,timedelta,timezone
import json
import logging
import time
from urllib.parse import urlencode
import websockets
from week05_old.models import Quote,Bar,instant,KST
from week05_old.collect_data import chart_body,response_rows


class MarketFeed:
    def __init__(self,broker,symbol):
        self.broker,self.symbol=broker,symbol
        self.signal_symbol=symbol
        self.quote=None;self.connected=False;self.failures=0
        self.history_start=None

    async def run(self,seconds,callback):
        end=time.monotonic()+seconds
        callback_task=None
        async def dispatch(now):
            nonlocal callback_task
            if callback_task is not None and callback_task.done():
                callback_task.result()
            if callback_task is None or callback_task.done():
                callback_task=asyncio.create_task(callback(self,now))
        try:
            await self._stream(end,dispatch)
        finally:
            # Let the in-flight decision and its worker finish before the runner closes the journal.
            if callback_task is not None:
                await callback_task

    async def _stream(self,end,dispatch):
        client=self.broker.client
        quiet=logging.Logger('week05_old.ws.private',level=logging.CRITICAL+1);quiet.addHandler(logging.NullHandler())
        while time.monotonic()<end and self.failures<3:
            self.connected=False;self.quote=None
            data,rec=client.call('/permission/v1/web-socket-key',method='GET',label='runtime_ws_key')
            if not data.get('access_key'):raise RuntimeError('WS_AUTH_FAILED')
            try:
                uri='wss://apidemo.futures.co.kr/trade/ws-stream?'+urlencode({'access_key':data['access_key']})
                async with websockets.connect(uri,logger=quiet,ping_interval=None,open_timeout=10,close_timeout=3) as ws:
                    await ws.send(json.dumps({'header':{'api_ver':'1','action':'0'},'body':{'action_code':'session_init','session_token':client.token}}))
                    init=json.loads(await asyncio.wait_for(ws.recv(),timeout=10))
                    if init.get('code')!='INIT' or init.get('msg')!='INIT_SUCCESS':
                        raise RuntimeError('WS_SESSION_INIT_NOT_CONFIRMED')
                    for channel in ('FA','FB'):
                        await ws.send(json.dumps({'header':{'api_ver':'1','action':'A'},'body':{'action_code':channel,'action_sym':self.symbol}}))
                    last_callback=0.
                    while time.monotonic()<end:
                        try:raw=await asyncio.wait_for(ws.recv(),timeout=1)
                        except asyncio.TimeoutError:
                            await dispatch(datetime.now(timezone.utc));continue
                        received=datetime.now(timezone.utc);message=json.loads(raw)
                        if message.get('code')=='pingpong':
                            await ws.send(json.dumps(message));continue
                        body=message.get('body',{});channel=message.get('header',{}).get('action_code')
                        if channel=='FB' and body.get('sym')==self.symbol:
                            tm=body.get('ko_exec_tm')
                            if tm:
                                day=received.astimezone(KST).strftime('%Y%m%d')
                                observed=datetime.strptime(day+str(tm).zfill(6),'%Y%m%d%H%M%S').replace(tzinfo=KST)
                                observed=min((observed+timedelta(days=i) for i in (-1,0,1)),key=lambda t:abs((received-t).total_seconds()))
                                self.quote=Quote(self.symbol,float(body['bid_pric_1']),float(body['ask_pric_1']),observed,received)
                                self.connected=True
                        if time.monotonic()-last_callback>=1:
                            await dispatch(received);last_callback=time.monotonic()
            except Exception:
                self.failures+=1;self.connected=False;self.quote=None
                await dispatch(datetime.now(timezone.utc))
                if self.failures<3:
                    await asyncio.sleep(min(2**self.failures,8))
                    if client.authenticate()!='PASS':raise RuntimeError('TOKEN_REFRESH_FAILED') from None
    def bars(self,now,label_verified,*,symbol=None):
        symbol=symbol or self.signal_symbol
        local_now=instant(now).astimezone(KST)
        body=chart_body(symbol,'FCME',local_now.date(),qty=495,start='000000',end='235959')
        if self.history_start is not None:
            local_start=instant(self.history_start).astimezone(KST)
            body.update(inq_strt_dt=local_start.strftime('%Y%m%d'),strt_tm=local_start.strftime('%H%M%S'),
                        inq_ed_dt=local_now.strftime('%Y%m%d'),ed_tm=local_now.strftime('%H%M%S'))
        data,rec=self.broker.query('chart-minute',body)
        received=instant(rec['received_at']);result=[]
        for row in response_rows(data):
            start=datetime.strptime(str(row['occurs1_ref_dt'])+str(row['occurs1_exch_tm']).zfill(6),'%Y%m%d%H%M%S').replace(tzinfo=KST)
            if self.history_start is not None and instant(start)<instant(self.history_start):continue
            if start+timedelta(minutes=1)>received:continue
            volume=row.get('occurs1_cum_trd_qty')
            result.append(Bar(symbol,start,*(float(row['occurs1_'+n+'_pric']) for n in ('open','high','low','close')),
                     float(volume) if volume is not None else None,received,received,'NH_LIVE_REST',label_verified=label_verified))
        return result
