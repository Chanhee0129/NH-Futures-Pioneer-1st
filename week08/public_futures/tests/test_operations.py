import json,sqlite3,sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from operations_public import audit,additional_incidents,event

class Timeline(unittest.TestCase):
    def test_no_trade_auth_outage_then_recovery(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            (root/'private').mkdir()
            db=sqlite3.connect(root/'private/transport_audit.sqlite3')
            db.execute('CREATE TABLE audit(seq INTEGER PRIMARY KEY, at TEXT, phase TEXT, body TEXT)')
            for seq,status in enumerate([401,401,200],1):
                body=dict(path='/auth-service/v1/token',http_status=status,response={'account':'PRIVATE_SENTINEL'},message='PRIVATE_SENTINEL')
                db.execute("INSERT INTO audit VALUES(?,?,'READ_RESPONSE',?)",(seq,f'2026-12-10T23:00:0{seq}+00:00',json.dumps(body)))
                db.commit()
                rows=audit(root,root,'2026-12-11')
                self.assertNotIn('PRIVATE_SENTINEL',json.dumps(rows))
                self.assertEqual(rows,audit(root,root,'2026-12-11'))
            db.close()
            issues=list(additional_incidents(rows))
            self.assertEqual(len(issues),1)
            self.assertEqual(issues[0]['count'],2)
            self.assertEqual(issues[0]['status'],'후속 정상 확인')
            self.assertEqual(issues[0]['date'],'2026-12-11')
    def test_wait_is_not_incident(self):
        self.assertEqual([],list(additional_incidents([event('2026-12-11T08:30:00+09:00','WAIT','관망')])))
