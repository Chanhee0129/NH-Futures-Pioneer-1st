"""Build, validate and deploy only the public allowlist to Cloudflare Pages.

Pages Functions and D1 are included. No domain purchase, payment, or subscription API is called.
Authentication belongs to Wrangler's local OAuth store, never the public bundle.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from urllib.request import Request, urlopen

from export_public import HERE, KST, export, read, canonical
from validate_public import validate_bundle

PRIVATE=HERE/'private'
PROJECT=read(HERE/'site.json')['project']
VERIFY_AGENT='FuturesAlphaGraphDeploymentVerifier/1.0'


@contextmanager
def local_lock(path):
    """OS releases the lock after a crash; never blocks a trading process."""
    path.parent.mkdir(parents=True,exist_ok=True)
    lock=path.open('a+b');acquired=False
    try:
        if os.name=='nt':
            import msvcrt
            lock.seek(0)
            # Reading another owner's Windows-locked byte raises PermissionError.
            # Inspect file size before attempting the non-blocking lock instead.
            if path.stat().st_size==0:lock.write(b'0');lock.flush()
            lock.seek(0)
            try:msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1);acquired=True
            except OSError:pass
        else:
            import fcntl
            try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB);acquired=True
            except OSError:pass
        yield acquired
    finally:
        if acquired:
            if os.name=='nt':lock.seek(0);msvcrt.locking(lock.fileno(),msvcrt.LK_UNLCK,1)
            else:fcntl.flock(lock,fcntl.LOCK_UN)
        lock.close()


def run_wrangler(args, timeout=300):
    PRIVATE.mkdir(exist_ok=True)
    work=PRIVATE/'deploy-work';work.mkdir(exist_ok=True)
    env=dict(os.environ,WRANGLER_SEND_METRICS='false',WRANGLER_LOG_PATH=str(PRIVATE/'wrangler.log'),CI='true')
    # No trading credentials are needed or passed to the deploy process.
    for key in list(env):
        if re.search(r'^(NH_|OPENAI_|ANTHROPIC_|KALSHI_|FAG_)',key):env.pop(key)
    node=shutil.which('node')
    if not node:raise RuntimeError('Node.js must be installed and available on PATH')
    result=subprocess.run([node,str(HERE/'node_modules/wrangler/bin/wrangler.js'),*args],
                          cwd=work,env=env,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=timeout)
    output=re.sub(r'\x1b\[[0-9;]*m','',result.stdout+'\n'+result.stderr)
    (PRIVATE/'last_deploy.log').write_text(output,encoding='utf-8')
    if result.returncode:
        raise RuntimeError('Cloudflare CLI failed. Inspect private/last_deploy.log locally; do not share credentials.')
    return output


def fingerprint():
    data=read(HERE/'dist/data/public.json');data.pop('published_at')
    dig=hashlib.sha256(canonical(data).encode())
    for p in sorted((HERE/'dist').rglob('*')):
        if p.is_file() and p.name!='public.json':
            dig.update(p.relative_to(HERE/'dist').as_posix().encode());dig.update(p.read_bytes())
    for p in sorted([HERE/'wrangler.jsonc',*(HERE/'functions').rglob('*.js'),*(HERE/'lib').glob('*')]):
        if p.is_file():dig.update(p.relative_to(HERE).as_posix().encode());dig.update(p.read_bytes())
    return dig.hexdigest()


def verify(url):
    if not re.fullmatch(r'https://[a-z0-9-]+\.pages\.dev',url):
        raise ValueError('Expected a permanent Cloudflare Pages HTTPS URL')
    evidence=[]
    for name in ['index.html','app.js','research.js','research.css','history.js','personal.js','nh.js','date-picker.js','theme.js','theme.css','style.css','social-preview.png','data/public.json','data/trades.csv']:
        # Pages redirects /index.html with 308, unsupported by Python 3.10 urllib.
        path='/' if name=='index.html' else '/'+name
        with urlopen(Request(url+path+'?verify='+hashlib.sha256((HERE/'dist'/name).read_bytes()).hexdigest()[:12],headers={'Cache-Control':'no-cache','User-Agent':VERIFY_AGENT}),timeout=30) as response:
            blob=response.read();local=(HERE/'dist'/name).read_bytes()
            evidence.append(dict(path=name,status=response.status,sha256=hashlib.sha256(blob).hexdigest(),
                                 matches_local=blob==local,csp=response.headers.get('Content-Security-Policy'),
                                 cf_ray=response.headers.get('CF-Ray'),content_type=response.headers.get('Content-Type')))
    if not all(e['matches_local'] and e['status']==200 and e['csp'] for e in evidence):
        raise RuntimeError('External deployment verification failed')
    return evidence


def finalize_existing(project,stamp=None):
    """Reconcile an uploaded version without creating another deployment."""
    output=run_wrangler(['pages','project','list','--json'])
    start=output.find('[\n')
    if start<0:start=output.find('[{')
    projects=json.JSONDecoder().raw_decode(output[start:])[0]
    target=next(p for p in projects if p.get('name',p.get('Project Name'))==project)
    domains=target.get('Project Domains','').split(', ')
    subdomain=target.get('subdomain') or next((d for d in domains if d.endswith('.pages.dev')),None)
    if not subdomain:raise RuntimeError('Cloudflare project did not return its canonical subdomain')
    url=(subdomain if subdomain.startswith('https://') else 'https://'+subdomain).rstrip('/')
    evidence=verify(url)
    now=datetime.now(KST).isoformat()
    attempts=read(PRIVATE/'deployment_attempts.json',[])
    state=dict(url=url,project=project,deployed_at=attempts[-1] if attempts else now,
               verified_at=now,fingerprint=stamp or fingerprint(),verified_files=evidence)
    (PRIVATE/'last_published_public.json').write_bytes((HERE/'dist/data/public.json').read_bytes())
    (PRIVATE/'deployment.json').write_text(json.dumps(state,ensure_ascii=False,indent=2),encoding='utf-8')
    (PRIVATE/'last_sync_status.json').write_text(json.dumps(dict(ok=True,at=now,result='published_and_verified')),encoding='utf-8')
    print(json.dumps(dict(url=url,verified=True,files=len(evidence)),ensure_ascii=False))
    return state


def main(create=False,force=False,project=PROJECT,source=None):
    if project!=PROJECT or project not in {'semantic-alpha','semantic-alpha-research'}:
        raise ValueError('Unexpected deployment project')
    PRIVATE.mkdir(exist_ok=True)
    with local_lock(PRIVATE/'publish.lock') as acquired:
        if not acquired:return 'busy'
        state=read(PRIVATE/'deployment.json',{})
        previous=(HERE/'dist/data/public.json').read_bytes() if (HERE/'dist/data/public.json').exists() else None
        export(**({'source':source} if source else {}))
        validate_bundle(HERE/'dist')
        stamp=fingerprint()
        if not force and state.get('project')==project and state.get('fingerprint')==stamp:
            # Keep the publication timestamp and bytes of the deployed snapshot.
            # A successful no-change check is not a new public publication.
            expected=next(e['sha256'] for e in state['verified_files'] if e['path']=='data/public.json')
            cache=PRIVATE/'last_published_public.json'
            candidates=[cache.read_bytes() if cache.exists() else None,previous]
            published=next((b for b in candidates if b and hashlib.sha256(b).hexdigest()==expected),None)
            if published is None:
                with urlopen(Request(state['url']+'/data/public.json',headers={'User-Agent':VERIFY_AGENT}),timeout=30) as response:
                    published=response.read()
                if hashlib.sha256(published).hexdigest()!=expected:
                    raise RuntimeError('Previously published snapshot could not be verified')
            (HERE/'dist/data/public.json').write_bytes(published)
            cache.write_bytes(published)
            from history_public import save_archive
            save_archive(json.loads(published))
            export_evidence=read(PRIVATE/'export_evidence.json')
            export_evidence.update(public_sha256=expected,publication_unchanged=True)
            (PRIVATE/'export_evidence.json').write_text(json.dumps(export_evidence,ensure_ascii=False,indent=2),encoding='utf-8')
            (PRIVATE/'last_sync_status.json').write_text(json.dumps(dict(ok=True,at=datetime.now(KST).isoformat(),result='unchanged_skipped')),encoding='utf-8')
            print('No public changes; deployment skipped');return 'unchanged'
        now=datetime.now(KST)
        attempts=read(PRIVATE/'deployment_attempts.json',[])
        attempts=[x for x in attempts if datetime.fromisoformat(x)>now-timedelta(days=31)]
        if len(attempts)>=450 or sum(x[:10]==now.date().isoformat() for x in attempts)>=14:
            raise RuntimeError('Local free-plan publication budget reached; no paid fallback')
        if create:
            # Wrangler 4.172 defaults NEW projects to Workers. Explicitly retain Pages.
            run_wrangler(['pages','project','create',project,'--production-branch','main','--force'])
        attempts.append(now.isoformat())
        (PRIVATE/'deployment_attempts.json').write_text(json.dumps(attempts),encoding='utf-8')
        run_wrangler(['pages','deploy',str(HERE/'dist'),'--project-name',project,'--branch','main',
                      '--commit-dirty=true','--commit-message','Public read-only research snapshot','--force','--cwd',str(HERE)])
        import time
        for attempt in range(6):
            try:finalize_existing(project,stamp);break
            except (RuntimeError,OSError):
                if attempt==5:raise
                time.sleep(4)
        return 'published'


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--create',action='store_true');parser.add_argument('--force',action='store_true');parser.add_argument('--project',default=PROJECT);args=parser.parse_args()
    try:main(args.create,args.force,args.project)
    except Exception as e:
        PRIVATE.mkdir(exist_ok=True)
        (PRIVATE/'last_sync_status.json').write_text(json.dumps(dict(ok=False,at=datetime.now(KST).isoformat(),error=str(e))),encoding='utf-8')
        print('Synchronization failed:',str(e),file=sys.stderr);raise SystemExit(1)
