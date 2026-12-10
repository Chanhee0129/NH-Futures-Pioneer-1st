"""Local account publisher. NH credentials are neither read nor transmitted here."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from urllib.request import Request,urlopen
from urllib.error import HTTPError

HERE=Path(__file__).resolve().parent
STATE=HERE/'private/personal'
URL='https://semantic-alpha.pages.dev'


def read(p,default=None):return json.loads(p.read_text(encoding='utf8')) if p.exists() else default
def save(p,v):
    p.parent.mkdir(parents=True,exist_ok=True);tmp=p.with_suffix('.tmp');tmp.write_text(json.dumps(v,ensure_ascii=False,indent=2),encoding='utf8');tmp.replace(p)


def request(url,path,method='GET',body=None,token=None):
    headers={'Content-Type':'application/json','User-Agent':'SemanticAlphaLocalSync/1.0','Cache-Control':'no-store'}
    if token:headers['Authorization']='Bearer '+token
    req=Request(url+'/api/personal/'+path,method=method,headers=headers,data=json.dumps(body,ensure_ascii=False,separators=(',',':')).encode() if body is not None else None)
    try:
        with urlopen(req,timeout=30) as r:return r.status,json.loads(r.read())
    except HTTPError as e:
        # API response bodies never go into public files or console logs.
        return e.code,{'error':'http_'+str(e.code)}


def configure(source,server=URL,state=STATE):
    if server not in {URL,'https://semantic-alpha-personal-check.pages.dev'} and not server.startswith('http://127.0.0.1:'):
        raise ValueError('Unexpected personal publisher origin')
    source=Path(source).resolve()
    old=read(state/'connection.json')
    if old:
        if old['server']!=server or old['source']!=str(source):raise ValueError('Existing personal connection belongs to another source/server; use a separate private state directory')
        return old
    status,account=request(server,'enroll','POST',{})
    if status!=201:raise RuntimeError('Personal enrollment unavailable: '+str(status))
    config=dict(server=server,source=str(source),**account)
    save(state/'connection.json',config)
    (state/'view-link.txt').write_text(server+'/?account=personal#connect='+account['read_key'],encoding='utf8')
    return config


def prepare(config,state):
    """An entirely separate archive: never seed it with Team 10 account data."""
    folder=state/'publisher';folder.mkdir(parents=True,exist_ok=True)
    for p in HERE.glob('*.py'):
        if p.name not in {'personal_sync.py','publish.py','sync.py'}:shutil.copyfile(p,folder/p.name)
    for name in ['reviewed_notes.json','site.json']:shutil.copyfile(HERE/name,folder/name)
    # Team 10's API reports do not describe another account's incidents.
    (folder/'incident_reports.json').write_text('[]',encoding='utf8')
    shutil.copytree(HERE/'web',folder/'web',dirs_exist_ok=True)
    save(folder/'private/source_config.json',dict(source=config['source']))
    return folder


def once(state=STATE):
    from publish import local_lock
    config=read(state/'connection.json')
    if not config:raise ValueError('Personal connection is not configured')
    with local_lock(state/'sync.lock') as acquired:
        if not acquired:return 'busy'
        stamp=datetime.now(timezone.utc).isoformat()
        if not (Path(config['source'])/'runtime/ledger.sqlite3').exists():
            save(state/'status.json',dict(ok=True,at=stamp,result='waiting_for_local_records'));return 'waiting_for_local_records'
        folder=prepare(config,state)
        env={k:v for k,v in os.environ.items() if not k.startswith(('NH_','OPENAI_','ANTHROPIC_','KALSHI_','FAG_'))}
        result=subprocess.run([sys.executable,'-X','utf8','-B',str(folder/'export_public.py')],cwd=folder,env=env,capture_output=True,timeout=90)
        if result.returncode:
            save(state/'status.json',dict(ok=False,at=stamp,result='export_failed_no_upload'));return 'export_failed'
        payload=read(folder/'dist/data/public.json')
        from validate_public import validate_payload
        validate_payload(payload)
        content={k:v for k,v in payload.items() if k!='published_at'}
        digest=hashlib.sha256(json.dumps(content,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        previous=read(state/'sync_state.json',{})
        if previous.get('digest')==digest:
            save(state/'status.json',dict(ok=True,at=stamp,result='unchanged'));return 'unchanged'
        status,remote=request(config['server'],'sync-status',token=config['write_key'])
        if status!=200:raise RuntimeError('Personal authorization unavailable: '+str(status))
        status,response=request(config['server'],'data','PUT',dict(payload=payload,revision=remote['revision']),config['write_key'])
        if status!=200:raise RuntimeError('Personal upload pending: '+str(status))
        save(state/'sync_state.json',dict(digest=digest,revision=response['revision'],synced_at=stamp))
        save(state/'status.json',dict(ok=True,at=stamp,result='synced',revision=response['revision']))
        return 'synced'


def start(source,state=STATE,server=URL):
    configure(source,server,state)
    state.mkdir(parents=True,exist_ok=True)
    env={k:v for k,v in os.environ.items() if not k.startswith(('NH_','OPENAI_','ANTHROPIC_','KALSHI_'))}
    log=(state/'watch.log').open('ab')
    try:
        p=subprocess.Popen([sys.executable,'-X','utf8','-B',str(HERE/'personal_sync.py'),'--watch','--state',str(state)],
            cwd=HERE,env=env,stdin=subprocess.DEVNULL,stdout=log,stderr=log,
            creationflags=(subprocess.CREATE_NO_WINDOW|subprocess.DETACHED_PROCESS) if os.name=='nt' else 0,
            start_new_session=os.name!='nt')
    finally:log.close()
    return p.pid


def watch(state):
    from publish import local_lock
    with local_lock(state/'watch.lock') as acquired:
        if not acquired:return
        while True:
            try:once(state)
            except Exception as e:save(state/'status.json',dict(ok=False,at=datetime.now(timezone.utc).isoformat(),result='pending_retry',error_type=type(e).__name__))
            time.sleep(120)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--source',type=Path);p.add_argument('--state',type=Path,default=STATE);p.add_argument('--watch',action='store_true');p.add_argument('--start',action='store_true');args=p.parse_args()
    if args.start:
        if not args.source:p.error('--source is required')
        start(args.source,args.state);print('Personal sync started. Private view link:',args.state/'view-link.txt')
    elif args.watch:watch(args.state)
    else:print(once(args.state))
