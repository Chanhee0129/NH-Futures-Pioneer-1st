"""Independent read-only publication supervisor. No trading application imports."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from datetime import datetime

from export_public import HERE, DEFAULT_SOURCE, REPORT_PATH, KST, read

PRIVATE = HERE/'private'
INTERVAL = 120


def write_state(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp=path.with_suffix('.tmp')
    temp.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf8');temp.replace(path)


def input_stamp(source):
    """File metadata is a wake-up hint; publisher hashes/validates actual content."""
    paths=[source/'runtime/ledger.sqlite3',source/'runtime/ledger.sqlite3-wal',
           source/'private/transport_audit.sqlite3',source/'private/transport_audit.sqlite3-wal',
           source/'runtime/virtual_ledgers.json',REPORT_PATH,HERE/'reviewed_notes.json',HERE/'incident_reports.json',HERE/'site.json']
    for folder in ['signals','signal_attempts','admin_signals','reviews']:
        paths.extend((source/'runtime'/folder).rglob('*.json'))
    paths.extend((source/'frozen').glob('*'))
    paths.extend((HERE/'web').glob('*'));paths.extend(HERE.glob('*.py'))
    rows=[]
    for p in sorted(set(paths)):
        if p.is_file():
            s=p.stat();rows.append([str(p),s.st_size,s.st_mtime_ns])
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()


def once(source=DEFAULT_SOURCE):
    PRIVATE.mkdir(exist_ok=True)
    from publish import local_lock
    with local_lock(PRIVATE/'sync.lock') as acquired:
        if not acquired:return 'already_running'
        previous=read(PRIVATE/'watch_state.json',{})
        now=datetime.now(KST).isoformat(timespec='seconds')
        if not (source/'runtime/ledger.sqlite3').is_file():
            write_state(PRIVATE/'watch_status.json',dict(ok=False,at=now,result='waiting_for_local_ledger'))
            return 'waiting_for_local_ledger'
        stamp=input_stamp(source)
        # A completed deployment is needed as well: interrupted uploads stay pending.
        api_mode=(PRIVATE/'team_connection.json').exists()
        deployed=read(PRIVATE/('team_sync_state.json' if api_mode else 'deployment.json'),{})
        if previous.get('input_stamp')==stamp and deployed.get('fingerprint')==previous.get('published_fingerprint'):
            write_state(PRIVATE/'watch_status.json',dict(ok=True,at=now,result='unchanged',published_at=deployed.get('deployed_at')))
            return 'unchanged'
        try:
            if api_mode:
                from team_sync import upload
                result=upload(source=source)
            else:
                from publish import main
                result=main(source=source)
            if result=='busy':return result
            current=read(PRIVATE/('team_sync_state.json' if api_mode else 'deployment.json'),{})
            # If the source changed during export, the next pass catches it.
            write_state(PRIVATE/'watch_state.json',dict(input_stamp=stamp,published_fingerprint=current.get('fingerprint')))
            write_state(PRIVATE/'watch_status.json',dict(ok=True,at=now,result=result,published_at=current.get('deployed_at')))
            return result
        except Exception as e:
            # No arbitrary exception body is published; diagnostics stay local.
            write_state(PRIVATE/'watch_status.json',dict(ok=False,at=now,result='pending_retry',error_type=type(e).__name__,detail=str(e)))
            return 'pending_retry'


def configured_source(source=None):
    candidate=Path(source).resolve() if source else DEFAULT_SOURCE.resolve()
    if not (candidate/'runtime').is_dir():
        raise ValueError('Set --source to the operational nh_3day directory containing runtime/.')
    if source:
        config=read(PRIVATE/'source_config.json',{})
        config['source']=str(candidate)
        write_state(PRIVATE/'source_config.json',config)
    return candidate


def start(source=None):
    """Detach the publisher; return immediately without waiting for export/HTTPS."""
    source=configured_source(source)
    PRIVATE.mkdir(exist_ok=True)
    log=(PRIVATE/'watch.log').open('ab')
    env=dict(os.environ)
    # Publisher reads saved files and Wrangler's local OAuth store only.
    for name in list(env):
        if name.startswith(('NH_','OPENAI_','ANTHROPIC_','KALSHI_')):env.pop(name)
    flags=(subprocess.CREATE_NO_WINDOW|subprocess.DETACHED_PROCESS) if os.name=='nt' else 0
    try:
        process=subprocess.Popen([sys.executable,'-X','utf8','-B',str(HERE/'sync.py'),'--watch','--source',str(source)],
            cwd=HERE,env=env,stdin=subprocess.DEVNULL,stdout=log,stderr=log,creationflags=flags,
            start_new_session=os.name!='nt')
    finally:log.close()
    return process.pid


def watch(source):
    from publish import local_lock
    PRIVATE.mkdir(exist_ok=True)
    with local_lock(PRIVATE/'watch.lock') as acquired:
        if not acquired:return
        while True:
            try:once(source)
            except Exception as e:
                write_state(PRIVATE/'watch_status.json',dict(ok=False,at=datetime.now(KST).isoformat(),result='pending_retry',error_type=type(e).__name__))
            time.sleep(INTERVAL)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source',type=Path);p.add_argument('--watch',action='store_true');p.add_argument('--start',action='store_true')
    args=p.parse_args()
    if args.start:print('Independent publisher PID:',start(args.source))
    elif args.watch:watch(args.source.resolve() if args.source else DEFAULT_SOURCE)
    else:print(once(args.source.resolve() if args.source else DEFAULT_SOURCE))
