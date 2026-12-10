import copy
import json
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from history_public import merge_archive
from validate_public import validate_payload

class HistoricalBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.p=json.loads((Path(__file__).resolve().parents[1]/'dist/data/public.json').read_text(encoding='utf-8'))

    def test_december_eighth_initial_and_recovery_are_distinct(self):
        hs=[h for h in self.p['history'] if h['date']=='2026-12-08']
        first=next(h for h in hs if h['kind']=='INITIAL')
        retry=next(h for h in hs if h['kind']=='RETRY')
        for a in ['MES','ZT']:
            get=lambda h:next(d for d in h['decisions'] if d['asset']==a and d['strategy']=='per_product')['action']
            self.assertEqual('UNDETERMINED',get(first));self.assertEqual('SELL',get(retry))
        self.assertEqual(2,len([h for h in hs if h['kind']=='ADMIN']))

    def test_exit_only_day_has_no_recycled_graph(self):
        self.assertIn('2026-12-10',self.p['dates'])
        self.assertEqual([], [h for h in self.p['history'] if h['date']=='2026-12-10'])

    def test_preserved_wait_uses_original_evidence(self):
        h=next(h for h in self.p['history'] if h['date']=='2026-12-09' and h['cutoff'][11:16]=='08:35')
        d=next(d for d in h['decisions'] if d['asset']=='ZT' and d['strategy']=='per_product')
        self.assertTrue(d['preserved']);self.assertEqual('08:30:00',d['basis_cutoff'][11:19])
        self.assertEqual('WAIT',d['action']);self.assertEqual(0,d['votes'])
        self.assertEqual(1,sum(r['vote'] for r in h['relations'] if r['id'] in d['selected']))

    def test_unselected_candidates_are_preserved(self):
        h=self.p['history'][0]
        self.assertEqual(12,len(h['relations']))
        self.assertEqual(4,sum(r['selected'] for r in h['relations']))
        self.assertEqual(2,sum(r['global_selected'] for r in h['relations']))

    def test_future_evidence_rejected(self):
        self.p['history'][0]['relations'][0]['inputs'][0]['at']='2026-12-11T08:30:00+09:00'
        with self.assertRaises(AssertionError):validate_payload(self.p)

    def test_secret_nested_in_history_rejected(self):
        self.p['history'][0]['relations'][0]['summary']='Bearer '+'x'*32
        with self.assertRaises(ValueError):validate_payload(self.p)

    def test_missing_source_records_are_not_deleted(self):
        fresh=copy.deepcopy(self.p);fresh.update(events=[],trades=[],theory=[],days=[],dates=[])
        merge_archive(fresh,self.p)
        self.assertEqual(self.p['trades'],fresh['trades'])
        self.assertEqual(self.p['dates'],fresh['dates'])
        self.assertEqual(len(self.p['events']),len(fresh['events']))

    def test_past_execution_changes_fail_closed(self):
        fresh=copy.deepcopy(self.p);fresh['trades'][0]['entry_price']+=1
        with self.assertRaises(ValueError):merge_archive(fresh,self.p)

    def test_future_dates_append_without_removing_history(self):
        fresh=copy.deepcopy(self.p);fresh['dates'].append('2026-12-11')
        merge_archive(fresh,self.p)
        self.assertEqual(self.p['history'],fresh['history'])
        self.assertEqual('2026-12-11',fresh['dates'][-1])

if __name__=='__main__':unittest.main()
