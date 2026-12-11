import copy, json, unittest
from pathlib import Path
from decimal import Decimal
from unittest.mock import patch
from fee_reconciliation import reconcile
from validate_public import validate_payload
from portfolio_sync import append_public_signal, digest
from export_public import public_trades

class Workspace(unittest.TestCase):
    def setUp(self):
        self.x=json.loads((Path(__file__).parents[1]/'dist/data/public.json').read_text(encoding='utf8'))

    def test_estimate_is_replaceable(self):
        t=next(t for t in self.x['trades'] if t['id']=='T004')
        t.update(fees_usd=None,net_usd=None,fee_status='UNCONFIRMED')
        with patch('fee_reconciliation.estimate',return_value=Decimal('3')):
            reconcile(self.x,[],None)
        self.assertEqual(t['estimated_fees_usd'],6)
        self.assertIsNone(t['net_usd'])
        validate_payload(self.x)
        with patch('fee_reconciliation.actual_fee',return_value=Decimal('2')):
            reconcile(self.x,[],None)
        self.assertNotIn('estimated_fees_usd',t)
        self.assertEqual(t['net_usd'],282.25)
        validate_payload(self.x)

    def test_new_instrument(self):
        x=self.x
        h=copy.deepcopy(x['history'][0])
        n=copy.deepcopy(next(i for i in x['networks'] if i['id']==h['network_id']))
        n['id']='N-0011223344556677'
        h.update(id='S-0011223344556677',strategy_id='TEST_V3',strategy_version='v2',network_id=n['id'])
        s=dict(strategy_id=h['strategy_id'],strategy_version=h['strategy_version'],date=h['date'],cutoff=h['cutoff'],completed_at=h['recorded_at'])
        h['source_hash']=digest(s)
        for r in h['relations']+h['decisions']+n['relations']:
            if r['asset']=='MES':r['asset']='MNQ'
            if r.get('future_id')=='F-MES':r['future_id']='F-MNQ'
        for node in n['nodes']:
            if node['id']=='F-MES':node['id']='F-MNQ'
        packet=dict(history=h,network=n,explanations=[])
        append_public_signal(x,packet,s,h['kind'])
        validate_payload(x)
        with self.assertRaises(Exception):append_public_signal(x,dict(packet,trades=[]),s,h['kind'])
        e=dict(kind='FILLED',body=dict(kind_of_order='ENTRY',asset='MNQ',quantity=1,price=1,date=s['date']),at=s['cutoff'])
        intent=dict(state='FILLED',body=dict(kind='ENTRY',asset='MNQ',contract='MNQH27',direction=1,date=s['date']))
        self.assertEqual(public_trades([e],[intent],{})[0]['asset'],'MNQ')
