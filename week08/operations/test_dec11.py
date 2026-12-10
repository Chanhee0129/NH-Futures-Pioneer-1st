"""Offline December 11 operational tests. No broker network is permitted."""
import copy,json,socket,tempfile,unittest
from pathlib import Path
from unittest.mock import patch,MagicMock
from operations import demo
demo.environment()
from nh_3day.common import Store,at,iso,contract,next_session,read,ASSETS,ENTRY_DATES,EXIT_DATE,D
from nh_3day.execution import Engine,entry_gate
from nh_3day.flexible import entry_window,preserve_waits
from nh_3day.sources import calculate,verify_freeze
from nh_3day.nh import Broker

class FakeBroker:
    def __init__(self,clock,mode='fill'):
        self.clock=clock;self.mode=mode;self.calls=[];self.orders=[];self.positions=[]
        self.binding={'credential_hash':'OFFLINE_ONLY','account_identity_verified':True};self.scope='S'
    def reconcile(self):return dict(deposit={'ord_psb_amt':'100000'},orders=copy.deepcopy(self.orders),positions=copy.deepcopy(self.positions))
    def quote(self,symbol):return dict(sym=symbol,ask_pric_1='100',bid_pric_1='100',ask_qty_1='1',bid_qty_1='1',qt_rcv_tm=self.clock().strftime('%H%M%S'))
    def orderable(self,*args):return dict(cur_cd='USD',new_buy_ord_psb_qty='2',new_sel_ord_psb_qty='2')
    def send(self,x,t):
        self.calls.append(dict(x))
        if self.mode=='lost':raise TimeoutError()
        oid=str(len(self.calls));fill=self.mode=='fill'
        if x['kind']=='CANCEL':
            for o in self.orders:
                if o['occurs1_ord_no']==x['broker_id']:o.update(occurs1_cxl_qty='1',occurs1_ord_rem_qty='0')
            return dict(ord_no=x['broker_id'],sym=x['contract'])
        self.orders.append(dict(occurs1_ord_no=oid,occurs1_sym=x['contract'],occurs1_trd_tp='1' if x['direction']==1 else '2',occurs1_ord_qty='1',occurs1_ord_pric=x['price'],occurs1_exec_qty='1' if fill else '0',occurs1_ord_rem_qty='0' if fill else '1',occurs1_ord_avg_pric=x['price'],occurs1_exec_tm=t.strftime('%Y%m%d%H%M%S')))
        if fill:
            if x['kind']=='ENTRY':self.positions.append(dict(occurs1_sym=x['contract'],occurs1_opint_qty='1',occurs1_trd_tp='1' if x['direction']==1 else '2'))
            else:self.positions=[p for p in self.positions if p['occurs1_sym']!=x['contract']]
        return dict(ord_no=oid,sym=x['contract'],err_cd='0')

class December11(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.s=Store(Path(self.temp.name)/'ledger.db');self.t=at('2026-12-11','08:35:00')
        self.b=FakeBroker(lambda:self.t);self.e=Engine(self.s,self.b,lambda:self.t)
        self.network=patch('socket.socket.connect',side_effect=AssertionError('NETWORK_FORBIDDEN'));self.network.start()
        self.proof=patch('nh_3day.nh.read',side_effect=lambda *a,**k:dict(products={sym:dict(KST_verified=True,date=str(self.t.date()),last_verified_at=iso(self.t)) for sym in ('MESH27','ZTH27')}));self.proof.start()
    def tearDown(self):self.proof.stop();self.network.stop();self.temp.cleanup()
    def decisions(self,action='BUY'):return [dict(date=str(self.t.date()),asset=a,contract=contract(a,str(self.t.date())),action=action,signal_cutoff=iso(self.t)) for a in ASSETS]
    def pre(self):return dict(at=iso(self.t),binding={'account_identity_verified':True},scope='S',clock_skew_seconds=.1,products={a:dict(master_match=True,eligible=True,specs=[{'occurs1_ctr_mrgn_amt':'2000'}]) for a in ASSETS})
    def test_dates_and_roll(self):
        self.assertEqual(ENTRY_DATES,('2026-12-11',));self.assertEqual(EXIT_DATE,'2026-12-14')
        self.assertEqual(contract('MES','2026-12-11'),'MESH27');self.assertEqual(contract('ZT','2026-12-11'),'ZTH27')
        self.assertEqual(next_session(self.t),at('2026-12-14','08:35:00'))
    def test_entry_boundaries(self):
        for day,clock,expected in [('2026-12-10','08:35:00',False),('2026-12-11','08:34:59',False),('2026-12-11','08:35:00',True),('2026-12-11','09:10:00',True),('2026-12-11','09:10:01',False),('2026-12-14','08:35:00',False)]:
            self.assertEqual(entry_window(at(day,clock)),expected)
    def test_friday_entry_monday_exit_no_duplicate(self):
        self.e.execute_entries(self.decisions(),self.pre());self.e.execute_entries(self.decisions(),self.pre())
        self.assertEqual(len(self.b.calls),2)
        self.assertTrue(all(p['next_exit']==iso(at('2026-12-14','08:35:00')) for p in self.s.positions().values()))
        self.t=at('2026-12-14','08:34:59');self.e.exit_owned();self.assertEqual(len(self.b.calls),2)
        self.t=at('2026-12-14','08:35:00');self.e.exit_owned();self.e.exit_owned()
        self.assertFalse(self.s.positions());self.assertEqual(len(self.b.calls),4)
    def test_lost_response_never_resends_same_asset(self):
        self.b.mode='lost';self.e.execute_entries(self.decisions(),self.pre())
        Engine(self.s,self.b,lambda:self.t).execute_entries(self.decisions(),self.pre())
        self.assertEqual(len(self.b.calls),2);self.assertEqual(len({c['asset'] for c in self.b.calls}),2)
        self.assertTrue(all(i['state']=='SENT_UNKNOWN' for i in self.s.intents()))
    def test_no_force_trade(self):
        for action in ('WAIT','UNDETERMINED','INACTIVE'):
            self.e.execute_entries(self.decisions(action),self.pre())
        self.assertFalse(self.b.calls)
    def test_quote_change_no_chase(self):
        counts={}
        def quote(sym):
            counts[sym]=counts.get(sym,0)+1
            p='100' if counts[sym]==1 else '101'
            return dict(sym=sym,ask_pric_1=p,bid_pric_1=p,ask_qty_1='1',bid_qty_1='1',qt_rcv_tm=self.t.strftime('%H%M%S'))
        self.b.quote=quote;self.e.execute_entries(self.decisions(),self.pre());self.assertFalse(self.b.calls)
    def test_foreign_position_blocks(self):
        self.b.positions=[dict(occurs1_sym='MESH27',occurs1_opint_qty='1',occurs1_trd_tp='1')]
        self.e.execute_entries(self.decisions(),self.pre());self.e.exit_owned();self.assertFalse(self.b.calls)
    def test_due_exit_blocks_entry(self):
        self.s.position('ZT',dict(contract='ZTH27',quantity=1,direction=1,next_exit=iso(self.t),price='100'))
        self.b.positions=[dict(occurs1_sym='ZTH27',occurs1_opint_qty='1',occurs1_trd_tp='1')]
        self.e.execute_entries(self.decisions(),self.pre());self.assertFalse(self.b.calls)
    def test_actual_closed_contracts_are_inactive_without_replacement(self):
        ranks=verify_freeze();markets=read(demo.LOCAL/'selected_contract_status.json')['markets']
        result=calculate('2026-12-11',ranks,{},markets,cutoff=at('2026-12-11'))
        ds=[d for d in result['decisions'] if d['strategy']=='per_product']
        self.assertEqual(len(ds),2);self.assertTrue(all(d['action']=='INACTIVE' and d['reason']=='ALL_SELECTED_RELATIONS_ENDED' for d in ds))
        self.assertTrue(all(len(d['selected'])==2 for d in ds))
    def test_frozen_candidates_and_source_integrity(self):
        demo.integrity();self.assertEqual(len(verify_freeze()),12)
    def test_today_transport_block_even_when_worker_flag_set(self):
        original=Broker._post
        try:
            demo.guard(True);b=Broker();b.session.post=MagicMock()
            with self.assertRaisesRegex(RuntimeError,'DATED_DEMO_ORDER_TRANSPORT_DISABLED'):
                b._post('/trade/v1/overseas/order',{})
            b.session.post.assert_not_called()
        finally:Broker._post=original
    def test_readonly_guard_remains_closed_on_entry_date(self):
        original=Broker._post
        try:
            demo.guard(False);b=Broker();b.session.post=MagicMock()
            with patch.object(demo,'datetime') as clock:
                clock.now.return_value=at('2026-12-11','08:35:00')
                with self.assertRaisesRegex(RuntimeError,'DATED_DEMO_ORDER_TRANSPORT_DISABLED'):
                    b._post('/trade/v1/overseas/order',{})
            b.session.post.assert_not_called()
        finally:Broker._post=original
    def test_future_transport_still_requires_demo_scope_and_manifest(self):
        original=Broker._post
        try:
            underlying=MagicMock();Broker._post=underlying;demo.guard(True)
            b=Broker();b.scope='S'
            with patch.object(demo,'datetime') as clock,patch.object(demo,'read',return_value={'armed':True,'manifest_hash':'verified'}),patch.object(demo,'sha',return_value='verified'):
                clock.now.return_value=at('2026-12-11','08:35:00')
                b._post('/trade/v1/overseas/order',{});self.assertEqual(underlying.call_count,1)
                b.scope='R'
                with self.assertRaisesRegex(RuntimeError,'DEMO_ONLY'):b._post('/trade/v1/overseas/order',{})
                self.assertEqual(underlying.call_count,1)
                clock.now.return_value=at('2026-12-19','08:35:00')
                with self.assertRaisesRegex(RuntimeError,'DATED_DEMO_ORDER_TRANSPORT_DISABLED'):b._post('/trade/v1/overseas/order',{})
        finally:Broker._post=original

if __name__=='__main__':
    import io
    stream=io.StringIO();result=unittest.TextTestRunner(stream=stream,verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(December11))
    demo.save(demo.LOCAL/'safety_tests.json',dict(at=demo.timestamp(),pass_=result.wasSuccessful(),**{'pass':result.wasSuccessful()},tests=result.testsRun,failures=len(result.failures),errors=len(result.errors),real_order_calls=0,network_blocked=True))
    (demo.LOCAL/'safety_tests.txt').write_text(stream.getvalue(),encoding='utf8');print(stream.getvalue())
    raise SystemExit(0 if result.wasSuccessful() else 1)
