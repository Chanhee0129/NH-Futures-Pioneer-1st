"""Audit exported topology against stored sources without rerunning research."""
import csv,hashlib,json
from pathlib import Path
from export_public import HERE,DEFAULT_SOURCE,read,digest
from network_public import node_id

def run():
    p=read(HERE/'dist/data/public.json');n=p['networks'][0];source=DEFAULT_SOURCE
    ranks=read(source/'frozen/ranks.json');notes=read(HERE/'reviewed_notes.json');checks=[]
    def check(name,passed):checks.append(dict(test=name,passed=bool(passed)))
    nodes={x['id']:x for x in n['nodes']};rels={x['id']:x for x in n['relations']}
    for r in ranks:
        rid=notes[r['relation_id']]['id'];x=rels[rid]
        check(rid+'_actual_contract_identity',x['leader_id']==node_id(r['leader']) and x['follower_id']==node_id(r['follower']))
        check(rid+'_stored_statistics_and_llm_ranks',all(x[a]==r[b] for a,b in [('llm_score','score'),('statistical_rank','rank'),('product_rank','product_rank'),('global_rank','global_rank'),('lag','lag')]))
        check(rid+'_actual_selection', (x['selection']=='SELECTED')==r['per_product_selected'] and x['global_selected']==r['global_selected'])
        check(rid+'_actual_mapping',x['future_id']=='F-'+r['asset'] and x['mapping_sign']==r['mapping_sign'])
    check('no_private_contract_ids',all(r['leader'] not in json.dumps(p) and r['follower'] not in json.dumps(p) for r in ranks))
    before=read(HERE/'private/network_source_before.json',{})
    if before:check('operating_and_research_sources_unchanged',all(hashlib.sha256(Path(f).read_bytes()).hexdigest()==h for f,h in before.items()))
    prior=read(HERE/'private/network_previous_public.json',{})
    if prior:
        old={h['id']:h for h in prior['history']}
        check('prior_judgments_unchanged',all({k:v for k,v in h.items() if k!='network_id'}=={k:v for k,v in old[h['id']].items() if k!='network_id'} for h in p['history'] if h['id'] in old))
        check('actual_trades_unchanged',prior['trades']==p['trades'])
        check('published_theory_unchanged',prior['theory']==p['theory'])
    check('all_recorded_snapshots_linked',all(h['network_id']==n['id'] for h in p['history']))
    check('no_exit_day_invented_graph',not any(h['date']=='2026-12-10' for h in p['history']))
    result=dict(all_pass=all(c['passed'] for c in checks),checks=checks,scope=n['scope'],event_nodes=sum(x['kind']=='EVENT' for x in nodes.values()),connected_event_nodes=sum(bool(x['roles']) and x['kind']=='EVENT' for x in nodes.values()),directional_relations=len(rels),new_llm_calls=0,new_backtests=0)
    (HERE/'artifacts/network_audit.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps({k:v for k,v in result.items() if k!='checks'}|dict(checks=len(checks))))
    return result['all_pass']
if __name__=='__main__':raise SystemExit(0 if run() else 1)
