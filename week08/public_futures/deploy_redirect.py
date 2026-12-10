"""Keep the legacy Pages project and redirect its paths to the verified site."""
import json
from datetime import datetime,timedelta
from pathlib import Path
from publish import HERE,PRIVATE,KST,read,run_wrangler,verify

def main():
    site=read(HERE/'site.json');state=read(PRIVATE/'deployment.json')
    assert site['legacy_project']=='futures-alpha-graph-team10'
    assert site['project'] in {'semantic-alpha','semantic-alpha-research'}
    assert state['project']==site['project'] and state['url']==site['url']
    verify(site['url'])
    folder=HERE/'redirect'
    assert {p.name for p in folder.iterdir()}=={'_redirects','index.html'}
    assert (folder/'_redirects').read_text().strip()=='/* '+site['url']+'/:splat 301'
    assert site['url'] in (folder/'index.html').read_text(encoding='utf8')
    now=datetime.now(KST);attempts=read(PRIVATE/'deployment_attempts.json',[])
    attempts=[x for x in attempts if datetime.fromisoformat(x)>now-timedelta(days=31)]
    if len(attempts)>=450 or sum(x[:10]==now.date().isoformat() for x in attempts)>=12:
        raise RuntimeError('Local free-plan publication budget reached; no paid fallback')
    attempts.append(now.isoformat());(PRIVATE/'deployment_attempts.json').write_text(json.dumps(attempts),encoding='utf8')
    run_wrangler(['pages','deploy',str(folder),'--project-name',site['legacy_project'],'--branch','main','--commit-dirty=true','--commit-message','Preserve legacy links with Semantic Alpha redirect','--force'])
    (PRIVATE/'redirect_deployment.json').write_text(json.dumps(dict(source=site['legacy_url'],target=site['url'],at=now.isoformat(),project_preserved=True)),encoding='utf8')
    print('Legacy Pages project preserved; redirect uploaded')

if __name__=='__main__':main()
