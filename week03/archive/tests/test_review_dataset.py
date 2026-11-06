"""Synthetic metadata transports only; no network, labels, LLM or orders."""
from copy import deepcopy
import csv
import json
from urllib.parse import parse_qs,urlsplit
import pytest
from week03.src.common import stamp
from week03.src.data.http import ReadError
from week03.src.research.review_dataset import (
    build_review_set, audit_review_set, load_sampling, sample_pool, sheet_safe)
from week03.src.main import main

AT = stamp('2026-11-02T06:00:00+00:00')


def market(i):
    return {'id': str(i), 'question': f'Synthetic supply case {i}?',
            'description': f'Synthetic resolution definition {i}.',
            'outcomes': '["Yes","No"]', 'clobTokenIds': json.dumps([str(i*2), str(i*2+1)]),
            'active': True, 'closed': False, 'acceptingOrders': True,
            'endDate': '2026-12-30T00:00:00Z', 'outcomePrices': '[0.8,0.2]',
            'liquidity': '100000', 'volume': '999999'}


class FakeHTTP:
    def __init__(self, *, count=75):
        self.events = [{'id': 'E'+str(i), 'markets': [market(i)]} for i in range(count)]
        self.calls = []
    def get(self, url):
        self.calls.append(url)
        assert url.startswith('https://gamma-api.polymarket.com/public-search?')
        assert parse_qs(urlsplit(url).query)['page'] == ['1']
        return {'events': deepcopy(self.events), 'pagination': {'hasMore': True}}


def build(tmp_path, http=None):
    return build_review_set(tmp_path/'dataset', policy=load_sampling(), http=http or FakeHTTP(),
                            clock=lambda: AT, known_events={'E0'})


def test_unique_events_known_case_exclusion_and_blank_single_reviewer_forms(tmp_path):
    r = build(tmp_path)
    assert r['actual_cases'] == r['unique_event_ids'] == 60
    assert r['human_labels_completed'] == r['llm_calls'] == r['broker_orders_sent'] == 0
    assert r['reviewers'] == 1 and r['repeat_review_cases'] == 20
    assert r['split_counts'] == {'DEV': 30, 'HOLDOUT': 30} and not r['split_frozen']
    out = tmp_path/'dataset'
    cases = [json.loads(s) for s in (out/'cases.jsonl').read_text().splitlines()]
    assert 'E0' not in {c['event_id'] for c in cases}
    for name, count in [('review_primary.csv',60), ('review_repeat.csv',20)]:
        with (out/name).open(encoding='utf-8-sig', newline='') as f:
            rows=list(csv.DictReader(f))
        assert len(rows) == count and all(not r['decision'] for r in rows)
        assert all(not r['reviewer_id'] for r in rows)
        assert 'sampling_stratum' not in rows[0] and 'provisional_split' not in rows[0]
        assert 'outcomePrices' not in rows[0] and 'liquidity' not in rows[0]
    assert audit_review_set(out)['status'] == 'PASS'


def test_selection_reproducible_from_pool_and_limits_one_contract_per_event(tmp_path):
    r=build(tmp_path)
    out=tmp_path/'dataset'
    pool=[json.loads(s) for s in (out/'selection_pool.jsonl').read_text().splitlines()]
    expected,counts=sample_pool(pool,load_sampling())
    actual,_=sample_pool(list(reversed(pool)),load_sampling())
    assert expected == actual and counts == r['stratum_counts']
    sibling={**pool[0], 'market_id':'sibling', 'question':'Different strike?'}
    selected,_=sample_pool([*pool,sibling],load_sampling())
    assert len(selected)==len({c['event_id'] for c in selected})


def test_inactive_v2_past_date_and_missing_criteria_are_excluded(tmp_path):
    http=FakeHTTP()
    http.events[1]['markets'][0]['closed']=True
    http.events[2]['markets'][0]['version']='v2'
    http.events[3]['markets'][0]['endDate']='2026-10-01T00:00:00Z'
    http.events[4]['markets'][0]['description']=''
    r=build(tmp_path,http)
    assert r['actual_cases']==60
    text=(tmp_path/'dataset/cases.jsonl').read_text()
    cases=[json.loads(s) for s in text.splitlines()]
    assert not {'E0','E1','E2','E3','E4'} & {c['event_id'] for c in cases}


def test_partial_collection_never_fills_fake_cases(tmp_path):
    r=build(tmp_path,FakeHTTP(count=8))
    assert r['status']=='PARTIAL' and r['actual_cases']==7
    assert r['repeat_review_cases']==7
    assert audit_review_set(tmp_path/'dataset')['cases']==7


def test_public_read_errors_are_recorded_without_fabricating_results(tmp_path):
    class BadHTTP:
        def get(self,url):
            raise ReadError('public_http_451:fixture')
    r=build(tmp_path,BadHTTP())
    assert r['status']=='PARTIAL' and r['actual_cases']==0
    assert r['request_errors']['ReadError']==22


def test_capture_definition_change_excludes_market_for_rest_of_run(tmp_path):
    class ChangedHTTP(FakeHTTP):
        def get(self,url):
            r=super().get(url)
            if len(self.calls)>1:
                r['events'][1]['markets'][0]['description']='Changed definition.'
            return r
    build(tmp_path,ChangedHTTP())
    pool=[json.loads(s) for s in (tmp_path/'dataset/selection_pool.jsonl').read_text().splitlines()]
    assert '1' not in {r['market_id'] for r in pool}


@pytest.mark.parametrize('value', ['=SUM(1,2)', '+cmd', '-1', '@SUM(1)', '   =1'])
def test_spreadsheet_formulas_are_neutralized(value):
    assert sheet_safe(value).startswith("'")


def test_audit_detects_changed_review_forms(tmp_path):
    build(tmp_path)
    out=tmp_path/'dataset'
    with (out/'review_primary.csv').open('a') as f:f.write('changed')
    with pytest.raises(ValueError,match='file_hash'):
        audit_review_set(out)


@pytest.mark.parametrize('mode', [['--enable-demo-orders'], ['--mode','BROKER_DEMO']])
def test_cli_rejects_order_flags_before_network(tmp_path,mode):
    assert main([*mode,'build-review-set','--output',str(tmp_path/'none')])==2
    assert not (tmp_path/'none').exists()
