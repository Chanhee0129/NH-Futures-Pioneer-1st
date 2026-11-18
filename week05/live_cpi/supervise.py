"""Bounded supervisor for THIS fake-only collector. Never touches other NH processes."""
import argparse
from datetime import timedelta
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from week05.execution.journal import Journal
from week05.models import instant
from week05.live_cpi.sources import ROOT, now, append, write_json
from week05.live_cpi.operations import verify_build


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',type=Path,default=ROOT)
    p.add_argument('--until',default='2026-11-18T09:00:00Z');args=p.parse_args()
    root=args.root.resolve();until=instant(args.until);repo=root.parents[1]
    if until>instant('2026-11-18T10:00:00Z') or now()>=until:raise ValueError('BOUNDED_SESSION_REQUIRED')
    lock=Journal(root/'runtime'/'supervisor.sqlite');attempt=0;child=None
    try:
        while now()<until and attempt<6:
            verify_build(root);attempt+=1
            with (root/'runtime'/'collector_stdout.log').open('a',encoding='utf-8') as log:
                child=subprocess.Popen([sys.executable,'-m','week05.live_cpi.run','live','--root',str(root),'--until',args.until],
                    cwd=repo,stdout=log,stderr=log,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                started=now();append(root/'event_capture.jsonl',{'kind':'SUPERVISOR_START','at':started.isoformat(),'child_pid':child.pid,'attempt':attempt})
                while child.poll() is None:
                    stamp=now();status_path=root/'results'/'status.json';status={}
                    try:status=json.loads(status_path.read_text(encoding='utf-8'))
                    except (OSError,ValueError):pass
                    write_json(root/'results'/'process_status.json',{'at':stamp.isoformat(),'supervisor_pid':os.getpid(),
                        'collector_pid':child.pid,'attempt':attempt,'running':True,'until':until.isoformat(),
                        'source_build_verified':True,'nh_orders_enabled':False})
                    stale=(stamp-started).total_seconds()>120 and (status.get('pid')!=child.pid or
                          (stamp-instant(status.get('at',started.isoformat()))).total_seconds()>90)
                    if stale or stamp>until+timedelta(seconds=90):
                        append(root/'event_capture.jsonl',{'kind':'OWN_CHILD_RESTART','at':stamp.isoformat(),'child_pid':child.pid,'stale_status':stale})
                        child.terminate()
                        try:child.wait(10)
                        except subprocess.TimeoutExpired:child.kill();child.wait(10)
                        break
                    time.sleep(5)
            if now()<until:time.sleep(10)
        write_json(root/'results'/'process_status.json',{'at':now().isoformat(),'supervisor_pid':os.getpid(),
                   'collector_pid':child.pid if child else None,'running':False,'attempts':attempt,'until':until.isoformat()})
    finally:lock.close()


if __name__=='__main__':main()
