import copy,json,sys,unittest
from pathlib import Path
HERE=Path(__file__).resolve().parents[1];sys.path.insert(0,str(HERE))
from incidents_public import build_incidents
from validate_public import validate_payload

class Incidents(unittest.TestCase):
    def setUp(self):self.p=json.loads((HERE/'dist/data/public.json').read_text(encoding='utf8'))
    def test_retries_grouped(self):
        q=copy.deepcopy(self.p);e=next(e for e in q['events'] if e['kind']=='ORDER_UNKNOWN');q['events'] += [dict(e,at='2026-12-08T09:08:13+09:00')]
        incidents=[i for i in build_incidents(q) if i['title']=='주문 접수 미확정'];self.assertEqual(len(incidents),1);self.assertEqual(incidents[0]['count'],3)
    def test_recovery_does_not_claim_original_acceptance(self):
        i=next(i for i in self.p['incidents'] if i['title']=='주문 접수 미확정');self.assertIn('원접수 미확정',i['status']);self.assertEqual(i['category'],'UNKNOWN')
    def test_normal_wait_and_guard_are_not_incidents(self):
        q=copy.deepcopy(self.p);q['history']=[];q['events']=[e for e in q['events'] if e['kind'] in ['WAIT','ORDER_NOT_SENT'] or e['reason']=='기존 포지션 청산 후 새 판단 필요'];self.assertFalse([i for i in build_incidents(q) if i['scope']=='OPERATIONS'])
    def test_future_timeout_is_automatic_and_unknown_target(self):
        q=copy.deepcopy(self.p);q['events']=[dict(at='2026-12-11T10:00:00+09:00',date='2026-12-11',asset=None,kind='RECOVERY_ERROR',reason='조회 응답 시간 초과')];q['history']=[]
        i=next(i for i in build_incidents(q) if i['scope']=='OPERATIONS');self.assertEqual(i['category'],'NETWORK');self.assertIn('미확정',i['title'])
    def test_retry_acquisition_failure_is_grouped_without_provider_blame(self):
        q=copy.deepcopy(self.p);q['history']=[]
        q['events']=[dict(at='2026-12-11T08:30:00+09:00',date='2026-12-11',asset=None,kind='DECISION_RETRY_FAILED',reason='실행 예외 · 상세 원인은 미확인')]*2
        found=[i for i in build_incidents(q) if i['scope']=='OPERATIONS']
        self.assertEqual(len(found),1);self.assertEqual(found[0]['count'],2)
        self.assertEqual(found[0]['category'],'UNKNOWN');self.assertEqual(found[0]['system'],'INTERNAL')
    def test_archived_incidents_survive_rotation(self):
        q=copy.deepcopy(self.p);q['events']=[];q['history']=[];self.assertEqual(len(build_incidents(q,self.p)),len(self.p['incidents']))
    def test_report_scope_and_unverified_case_excluded(self):
        rows=[i for i in self.p['incidents'] if i['scope']=='API_REVIEW'];self.assertEqual(len(rows),5);self.assertFalse(any('수신시각' in i['title'] for i in rows));self.assertTrue(all('거래 장애' not in i['title'] for i in rows))
    def test_raw_response_rejected(self):
        self.p['incidents'][0]['raw_response']='test';self.assertRaises(ValueError,validate_payload,self.p)
    def test_unknown_category_rejected(self):
        self.p['incidents'][0]['category']='PROVIDER_DEFECT_ASSUMED';self.assertRaises(AssertionError,validate_payload,self.p)

if __name__=='__main__':unittest.main()
