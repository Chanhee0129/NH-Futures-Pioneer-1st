"""Offline tests only. No broker, no real order or publication."""
import json,sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from collector import DEMO,identity,register,save,broker_events,observed_orders,closing
import sqlite3

class CollectorTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.state=self.root/'observer'
        self.source=self.root/'other-checkout'/'capsule'
        self.make(self.source)
        save(self.state/'identity.json',{'pin':identity(self.source)})

    def make(self,path,account='A',scope='S'):
        save(path/'private/account_binding.json',dict(source_verified=True,scope=scope,host=DEMO,account_hash=account))
        save(path/'runtime/nh_preflight.json',dict(scope=scope,binding=dict(account_hash=account,account_identity_verified=True)))
        (path/'runtime/ledger.sqlite3').touch()

    def test_multiple_paths_and_idempotent_registration(self):
        other=self.root/'different-session'
        self.make(other)
        for src in [self.source,other,self.source]:
            register(src,since='2027-01-04',state=self.state)
        self.assertEqual(2,len(list((self.state/'sources').glob('*.json'))))

    def test_refuse_wrong_account_or_non_demo(self):
        for account,scope in [('B','S'),('A','REAL')]:
            self.make(self.source,account,scope)
            with self.assertRaises(ValueError):register(self.source,since='2027-01-04',state=self.state)

    def test_unlinked_is_not_a_strategy_fill(self):
        row=dict(occurs1_sym='MESM27',occurs1_ord_no='order_not_public',occurs1_ord_dt='20270104',
                 occurs1_ord_rcv_tm='20270104091505',occurs1_ord_qty='1',occurs1_trd_tp='1',
                 occurs1_exec_tm='20270104091506',occurs1_exec_qty='1',occurs1_ord_avg_pric='100.25',
                 occurs1_ac_no='account_not_public',message='secret_not_public')
        known={('order_not_public','MESM27','20270104')}
        self.assertEqual([],broker_events([row],known,'2027-01-04'))
        self.assertEqual([],broker_events([row],set(),'2027-01-05'))
        rows=broker_events([row],set(),'2027-01-04')
        self.assertEqual(['NH_UNLINKED_ORDER','NH_UNLINKED_FILL'],[e['kind'] for e in rows])
        self.assertNotIn('not_public',json.dumps(rows))
        with closing(sqlite3.connect(self.source/'private/transport_audit.sqlite3')) as db:
            db.execute('CREATE TABLE audit(seq INTEGER PRIMARY KEY,phase TEXT,body TEXT)')
            blob=json.dumps(dict(path='/trade/v1/overseas/order-history',http_status=200,response=dict(Occurs1=[row],nrec=1)))
            db.executemany('INSERT INTO audit VALUES(?,?,?)',[(i,'READ_RESPONSE',blob) for i in [1,2]])
            db.commit()
        first,ack=observed_orders(self.source,set(),'2027-01-04',self.state)
        self.assertEqual(rows,first)
        save(*ack)
        self.assertEqual([],observed_orders(self.source,set(),'2027-01-04',self.state)[0])
