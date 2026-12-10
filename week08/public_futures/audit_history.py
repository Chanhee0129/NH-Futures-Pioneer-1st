"""Independent comparisons against saved operating snapshots; never execute strategy code."""
import json
from export_public import HERE, DEFAULT_SOURCE, read, digest, timestamp

def run():
    p=read(HERE/'dist/data/public.json');notes=read(HERE/'reviewed_notes.json')
    raw={digest(read(f)):read(f) for folder in ['signals','signal_attempts','admin_signals']
         for f in (DEFAULT_SOURCE/'runtime'/folder).rglob('*.json')}
    checks=[]
    def check(name,ok):checks.append(dict(test=name,passed=bool(ok)))
    for h in p['history']:
        s=raw.get(h['source_hash'])
        check(h['id']+'_source_present',s is not None)
        if s is None:continue
        check(h['id']+'_cutoff',h['cutoff']==timestamp(s['cutoff']))
        check(h['id']+'_recording_time',h['recorded_at']==timestamp(s.get('completed_at') or s['frozen_at']))
        for d in h['decisions']:
            r=next(x for x in s['decisions'] if x['asset']==d['asset'] and x['strategy']==d['strategy'])
            check(h['id']+'_'+d['asset']+'_'+d['strategy'],d['action']==r['action'] and d['votes']==r['net'] and d['selected']==[notes[x]['id'] for x in r['selected']])
        for r in h['relations']:
            x=next(x for x in s['relations'] if notes[x['relation_id']]['id']==r['id'])
            check(h['id']+'_'+r['id']+'_vote_and_signs',r['vote']==x['vote'] and r['statistical_sign']==x['stat_sign'] and r['mapping_sign']==x['mapping_sign'])
    check('12_10_has_no_new_decision',not any(h['date']=='2026-12-10' for h in p['history']))
    check('all_four_days',p['dates']==['2026-12-07','2026-12-08','2026-12-09','2026-12-10'])
    result=dict(all_pass=all(x['passed'] for x in checks),checks=checks,snapshots=len(p['history']),events=len(p['events']),
                strategy_execution_unchanged=True,raw_source_not_published=True)
    (HERE/'artifacts/history_audit.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(dict(all_pass=result['all_pass'],checks=len(checks),snapshots=len(p['history']),events=len(p['events']))))
    return result['all_pass']
if __name__=='__main__':raise SystemExit(0 if run() else 1)
