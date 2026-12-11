import copy
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from export_public import public_trades, performance
from validate_public import validate_payload, validate_bundle


class PublicBoundaryTests(unittest.TestCase):
    def test_preview_rejects_text_metadata(self):
        import shutil,struct,tempfile,zlib
        base=Path(__file__).resolve().parents[1]/'dist'
        with tempfile.TemporaryDirectory() as tmp:
            target=Path(tmp)/'site';shutil.copytree(base,target)
            p=target/'social-preview.png';raw=p.read_bytes();body=b'tEXt'+b'Comment\0private'
            extra=struct.pack('>I',len(body)-4)+body+struct.pack('>I',zlib.crc32(body))
            p.write_bytes(raw[:-12]+extra+raw[-12:])
            with self.assertRaises(ValueError):validate_bundle(target)

    def test_nh_browser_cannot_add_order_endpoint(self):
        import shutil,tempfile
        base=Path(__file__).resolve().parents[1]/'dist'
        with tempfile.TemporaryDirectory() as tmp:
            target=Path(tmp)/'site';shutil.copytree(base,target)
            p=target/'nh.js';p.write_text(p.read_text(encoding='utf8').replace('/api/nh/query','/api/nh/order'),encoding='utf8')
            with self.assertRaises(ValueError):validate_bundle(target)

    def setUp(self):
        self.payload=json.loads((Path(__file__).resolve().parents[1]/'dist/data/public.json').read_text(encoding='utf-8'))

    def test_actual_snapshot_safe_and_complete(self):
        self.assertTrue(validate_payload(self.payload))
        self.assertEqual(4,sum(t['strategy_id']=='TRADE' for t in self.payload['trades']))
        self.assertEqual({'ZTH27','MESH27'},{t['contract'] for t in self.payload['trades'] if t['strategy_id']=='MIDPOINT' and t['entry_at'][:10]=='2026-12-11'})
        self.assertAlmostEqual(442.5,self.payload['performance'][-1]['gross_usd'])
        self.assertEqual(402.5,self.payload['performance'][-1]['net_usd'])
        self.assertEqual(0,self.payload['performance'][-1]['fees_unconfirmed'])

    def test_unexpected_account_or_raw_llm_field_fails_closed(self):
        for level in ['root','trade','relation']:
            x=copy.deepcopy(self.payload)
            target=x if level=='root' else x['trades'][0] if level=='trade' else x['relations'][0]
            target['broker_account']='private'
            with self.assertRaises(ValueError):validate_payload(x)

    def test_secret_in_permitted_text_fails_closed(self):
        x=copy.deepcopy(self.payload)
        x['relations'][0]['summary']='sk-proj-'+'X'*32
        with self.assertRaises(ValueError):validate_payload(x)

    def test_unknown_and_accepted_orders_are_never_fills(self):
        events=[dict(kind='ACCEPTED',at='2026-12-07T00:00:00Z',body={'asset':'MES','date':'2026-12-07'})]
        self.assertEqual([],public_trades(events,[dict(state='SENT_UNKNOWN',body={})],{}))

    def test_unpaired_exit_is_not_performance(self):
        with self.assertRaises(ValueError):
            public_trades([dict(kind='EXIT_FILLED',body={'asset':'MES'})],[],{})

    def test_future_exit_does_not_leak_into_historical_performance(self):
        t=next(t for t in self.payload['trades'] if t['id']=='T004')
        p=performance([t],['2026-12-09','2026-12-10'])
        self.assertEqual(0,p[0]['closed'])
        self.assertEqual(0,p[0]['gross_usd'])
        self.assertEqual(1,p[1]['closed'])
        self.assertEqual(p[1]['net_usd'],282.25)

    def test_unknown_cost_not_zero(self):
        t=next(t for t in self.payload['trades'] if t['id']=='T004')
        t['net_usd']=t['gross_usd'];t['fees_usd']=None
        with self.assertRaises(AssertionError):validate_payload(self.payload)

    def test_bundle_contains_only_public_assets(self):
        self.assertTrue(validate_bundle(Path(__file__).resolve().parents[1]/'dist'))


if __name__=='__main__':unittest.main()
