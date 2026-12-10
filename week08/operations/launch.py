"""Hidden scheduler entrypoint with local-only, bounded log rotation."""
from pathlib import Path
import os,sys,runpy
root=Path(__file__).resolve().parents[1]
command=sys.argv[1] if len(sys.argv)>1 else 'status'
if command not in ('worker','web','observe','precheck','status','snapshot','watchdog'):raise SystemExit(2)
logs=root/'.local/dec11/logs';logs.mkdir(parents=True,exist_ok=True)
path=logs/(command+'.log')
if path.exists() and path.stat().st_size>4_000_000:
    try:os.replace(path,path.with_suffix('.previous.log'))
    except OSError:pass
log=path.open('a',encoding='utf8',buffering=1);sys.stdout=log;sys.stderr=log
os.chdir(root);sys.path.insert(0,str(root));sys.argv=[str(root/'run.py'),'--demo',command]
runpy.run_path(str(root/'run.py'),run_name='__main__')
