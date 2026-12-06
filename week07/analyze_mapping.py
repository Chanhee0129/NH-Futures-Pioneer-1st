"""Read-only inventory of the bundled mapping; no price/model/API calls."""
import csv
import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def analyze():
    source = ROOT / 'FOLLOWER_FUTURES_MAPPING.csv'
    with source.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        columns = reader.fieldnames
        rows = list(reader)
    by_asset = defaultdict(Counter)
    by_family = defaultdict(Counter)
    for r in rows:
        by_asset[r['futures_asset']][r['tier']] += 1
        by_family[r['event_family']][r['tier']] += 1
    eligible = [r for r in rows if r['tier'] == 'A' and r['futures_asset'] in {'ZT', 'MES'}]
    candidates_path = ROOT / 'backtest/frozen/CANDIDATE_RANKS.csv'
    with candidates_path.open(encoding='utf-8', newline='') as stream:
        candidates = list(csv.DictReader(stream))
    followers = {r['follower'] for r in candidates}
    used_mapping = [r for r in eligible if r['ticker'] in followers]
    flags = []
    for r in rows:
        flag = None
        if r['event_family'] == 'FED_DECISION' and '>25' in r['title'] and re.search(r'of 25bps', r['rules_primary'], re.I) and not re.search(r'>25|more than 25|greater than 25|over 25', r['rules_primary'], re.I):
            flag = 'TITLE_GT25_RULE_OF25_REQUIRES_SOURCE_REVIEW'
        elif not r['rules_primary']:
            flag = 'MISSING_RULES_PRIMARY'
        if flag:
            flags.append({k: r[k] for k in ['ticker', 'title', 'rules_primary', 'tier', 'futures_asset', 'expected_direction']} |
                         dict(issue=flag,used_as_follower_in_week07=r['ticker'] in followers))
    summary = dict(source='week07/FOLLOWER_FUTURES_MAPPING.csv',sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
      rows=len(rows),columns=len(columns),unique_contracts=len({r['ticker'] for r in rows}),
      economic_events=len({r['economic_event'] for r in rows}),event_families=len(by_family),
      tiers=dict(Counter(r['tier'] for r in rows)),
      tier_unique_contracts={t:len({r['ticker'] for r in rows if r['tier']==t}) for t in ['A','B','C']},
      assets={asset:dict(total=sum(v.values()),**dict(v)) for asset,v in sorted(by_asset.items())},
      families={family:dict(v) for family,v in sorted(by_family.items())},
      expected_direction=dict(Counter(r['expected_direction'] for r in rows)),
      full_duplicate_rows=len(rows)-len({tuple(r[c] for c in columns) for r in rows}),
      duplicate_contract_asset=len(rows)-len({(r['ticker'],r['futures_asset']) for r in rows}),
      missing_fields={c:sum(not r[c] for r in rows) for c in columns if any(not r[c] for r in rows)},
      verification_flags={c:dict(Counter(r[c] for r in rows)) for c in ['historical_text_verified','historical_daily_verified','session_contract_verified','nh_readonly_orderability','nh_demo_fill_verified']},
      week07_eligible_mapping_rows=len(eligible),week07_eligible_contracts=len({r['ticker'] for r in eligible}),
      tier_A_title_2030_or_later_count=sum(bool(re.search(r'203[0-9]',r['title'])) for r in eligible),
      week07_candidate_relation_windows=len(candidates),week07_candidate_follower_count=len(followers),
      week07_candidate_assets=dict(Counter(r['asset'] for r in candidates)),
      week07_used_mapping=[{k:r[k] for k in ['ticker','tier','futures_asset','expected_direction']} for r in used_mapping],
      review_flags=dict(Counter(r['issue'] for r in flags)),
      used_follower_threshold_flags=sorted({r['ticker'] for r in flags if r['used_as_follower_in_week07']}),
      provenance_note='Phase2.6 frozen economic hypotheses and verification snapshot; not LLM scores, significance or present execution certification',
      data_modified=False)
    assert sum(v['total'] for v in summary['assets'].values()) == sum(summary['tiers'].values()) == len(rows)
    assert len({r['ticker'] for r in eligible}) == len(eligible)
    assert all(r['expected_direction'] in {'-1','1'} for r in eligible)
    dest=ROOT/'results'
    (dest/'MAPPING_ANALYSIS.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    with (dest/'mapping_review_flags.csv').open('w',encoding='utf-8',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=['ticker','title','rules_primary','tier','futures_asset','expected_direction','issue','used_as_follower_in_week07'])
        writer.writeheader();writer.writerows(flags)
    print(json.dumps(summary,ensure_ascii=False,indent=2))
    return summary


if __name__ == '__main__':
    analyze()
