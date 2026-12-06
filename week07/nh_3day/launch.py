"""Absolute-path entrypoint for Task Scheduler/pythonw; no shell activation needed."""
from pathlib import Path
import os,sys,runpy
root=Path(__file__).resolve().parent
sys.path.insert(0,str(root.parent));sys.path.insert(0,str(root/'runtime/vendor'))
(root/'runtime/logs').mkdir(parents=True,exist_ok=True)
command=sys.argv[1] if len(sys.argv)>1 else 'status'
log=(root/'runtime/logs'/(command+'.log')).open('a',encoding='utf-8',buffering=1)
sys.stdout=log;sys.stderr=log;os.chdir(root.parent)
if command=='web':
    from nh_3day.common import process_lock
    try:
        with process_lock('web-global2'):runpy.run_module('nh_3day.web',run_name='__main__')
    except RuntimeError as e:print(str(e))
else:
    sys.argv=[str(root/'service.py'),*sys.argv[1:]];runpy.run_module('nh_3day.service',run_name='__main__')
