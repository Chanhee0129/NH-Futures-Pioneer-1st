import copy,json,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from thesis_public import explain,immutable
from export_public import HERE
from personal_sync import prepare

class ThesisSync(unittest.TestCase):
    def setUp(self):self.p=json.loads((HERE/'dist/data/public.json').read_text(encoding='utf8'))
    def test_explanations_follow_actual_four_outcomes(self):
        self.assertEqual({'BUY','SELL','WAIT','UNDETERMINED'},{x['action'] for x in self.p['explanations']})
        for h in self.p['history']:
            version='rules-3' if h['policy_version']=='MIDPOINT' else 'rules-2'
            actual=[(x['asset'],x['strategy'],x['action'],x['votes']) for x in self.p['explanations'] if x['snapshot_id']==h['id'] and x['generator']==version]
            self.assertCountEqual(actual,[(d['asset'],d['strategy'],d['action'],d['votes']) for d in h['decisions']])
    def test_preserved_wait_does_not_use_later_votes(self):
        h=next(h for h in self.p['history'] if h['date']=='2026-12-09' and h['cutoff'][11:16]=='08:35')
        x=next(x for x in self.p['explanations'] if x['snapshot_id']==h['id'] and x['asset']=='ZT' and x['strategy']=='per_product')
        self.assertEqual(0,sum(e['vote'] for e in x['evidence']))
        self.assertIn('08:30:00',x['text']);self.assertIn('최초 관망',x['text'])
    def test_explanation_is_immutable(self):
        with tempfile.TemporaryDirectory(dir=HERE/'private') as tmp:
            p=Path(tmp)/'x.json';immutable(p,{'text':'first'});immutable(p,{'text':'first'})
            with self.assertRaises(ValueError):immutable(p,{'text':'second'})
            self.assertEqual({'text':'first'},json.loads(p.read_text()))
    def test_unknown_economics_remain_unknown(self):
        h=copy.deepcopy(self.p['history'][0]);d=h['decisions'][0]
        for r in h['relations']:r['summary_verified']=False
        x=explain(h,d,[h],{}, {}, {},'2026-12-10T18:00:00+09:00')
        self.assertIn('경제적 관계 요약은 미확인',x['text'])
        self.assertTrue(all(e['trend']=='UNKNOWN' for e in x['evidence']))
    def test_expired_relations_are_excluded_not_zero_direction_signals(self):
        h=copy.deepcopy(self.p['history'][0]);d=h['decisions'][0]
        d.update(action='INACTIVE',votes=None,reason='선정 관계 종료 · 대체 선정 없음',preserved=False)
        for r in h['relations']:r.update(status='종료 관계 제외',vote=0)
        x=explain(h,d,[h],{}, {}, {},'2026-12-11T08:30:00+09:00')
        self.assertIn('계약 종료로 당일 방향 계산에서 제외',x['text'])
        self.assertNotIn('부호를 적용한 결과는 0표',x['text'])
        self.assertIn('관계 종료',x['text'])
    def test_personal_export_is_not_seeded_with_team10(self):
        with tempfile.TemporaryDirectory(dir=HERE/'private') as tmp:
            root=prepare({'source':str(Path(tmp)/'own_runtime')},Path(tmp)/'profile')
            self.assertFalse((root/'archive/history.json').exists())
            self.assertFalse((root/'dist/data/public.json').exists())
            self.assertEqual([],json.loads((root/'incident_reports.json').read_text()))
    def test_duplicate_publisher_exits_without_reading_locked_byte(self):
        from publish import local_lock
        with tempfile.TemporaryDirectory(dir=HERE/'private') as tmp:
            path=Path(tmp)/'publisher.lock'
            with local_lock(path) as first:
                self.assertTrue(first)
                with local_lock(path) as second:self.assertFalse(second)

if __name__=='__main__':unittest.main()
