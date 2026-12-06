import unittest,tempfile
from pathlib import Path
from unittest.mock import patch
from nh_3day.common import *
from nh_3day.sources import verify_freeze
from nh_3day.strategy import decide
from nh_3day.execution import Engine,entry_gate
from nh_3day.tests.test_operational import FakeBroker,pre,clock_proof,decisions
from nh_3day.service import validate_policy

class GlobalPublication(unittest.TestCase):
    def test_policy_hash(self):validate_policy()
    def test_fixed_global_two_only(self):
        r=verify_freeze();selected=[x for x in r if x['global_selected']]
        self.assertEqual(len(selected),2)
        self.assertEqual({x['asset'] for x in selected},{'ZT'})
        votes={x['relation_id']:dict(vote=1,status='SIGNAL') for x in r}
        self.assertEqual(decide(r,votes,'ZT','global')['action'],'BUY')
        self.assertEqual(decide(r,votes,'MES','global')['action'],'WAIT')
    def test_per_product_cannot_enter_execution(self):
        t=at('2026-12-07','08:35:00');d=dict(decisions('2026-12-07')[0],strategy='per_product')
        self.assertEqual(entry_gate(d,t,pre(t)),'NON_GLOBAL_STRATEGY_BLOCKED')
        with tempfile.TemporaryDirectory() as tmp:
            b=FakeBroker(lambda:t);s=Store(Path(tmp)/'test.db')
            Engine(s,b,lambda:t).execute_entries([d],pre(t))
            self.assertEqual(b.calls,[])
    def test_global_execution_and_signal_scope(self):
        t=at('2026-12-07','08:35:00');r=verify_freeze();v={x['relation_id']:dict(vote=1,status='SIGNAL') for x in r}
        ds=[dict(date='2026-12-07',contract=contract(a,'2026-12-07'),**decide(r,v,a,'global')) for a in ASSETS]
        with tempfile.TemporaryDirectory() as tmp:
            b=FakeBroker(lambda:t);s=Store(Path(tmp)/'test.db')
            with patch('nh_3day.nh.read',return_value=clock_proof(t)):
                Engine(s,b,lambda:t).execute_entries(ds,pre(t))
            self.assertEqual([x['asset'] for x in b.calls],['ZT'])
            self.assertTrue(all(x['strategy']=='global' for x in b.calls))
