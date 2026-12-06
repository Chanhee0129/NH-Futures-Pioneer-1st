import copy,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from email.utils import format_datetime
from nh_3day.common import *
from nh_3day.nh import Broker,account_digest,observe_quote_clock,quote_price,transport_verified,preflight
from nh_3day.sources import verify_fed_buckets,mapping_audit,contract_text_hash
from nh_3day.execution import Engine,entry_gate
from nh_3day.tests.test_operational import FakeBroker,pre,decisions,clock_proof

class Activation(unittest.TestCase):
    def setUp(self):
        (RUN/'test_tmp').mkdir(exist_ok=True)
        self.tmp=tempfile.TemporaryDirectory(dir=RUN/'test_tmp');self.path=Path(self.tmp.name)
        self.private=patch('nh_3day.nh.PRIVATE',self.path);self.private.start()
        self.network=patch('requests.sessions.Session.request',side_effect=AssertionError('NETWORK_FORBIDDEN'));self.network.start()
        self.t=at('2026-12-07','08:15:00')
        self.fixture=read(ROOT/'frozen/FED_BUCKET_EVIDENCE.json')
    def tearDown(self):self.network.stop();self.private.stop();self.tmp.cleanup()
    def fed(self,f=None):return verify_fed_buckets(**(f or self.fixture))
    def test_actual_official_structured_buckets(self):self.assertTrue(self.fed()['verified'])
    def test_explicit_conflicting_bound_still_blocked(self):
        x=copy.deepcopy(self.fixture);x['markets']['KXFEDDECISION-26DEC-H26']['rules_primary']='Hike of exactly 25bps on December 09, 2026';self.assertFalse(self.fed(x)['verified'])
    def test_event_and_nested_market_must_agree(self):
        x=copy.deepcopy(self.fixture);x['event']['mutually_exclusive']=False;self.assertFalse(self.fed(x)['verified'])
        x=copy.deepcopy(self.fixture);x['event']['markets'][1]['custom_strike']={'Hike':'25'};self.assertFalse(self.fed(x)['verified'])
    def test_structured_field_alone_cannot_override_title(self):
        x=copy.deepcopy(self.fixture);x['markets']['KXFEDDECISION-26DEC-H26']['yes_sub_title']='Hike 25bps';self.assertFalse(self.fed(x)['verified'])
    def test_resolved_mapping_needs_current_exact_text_hash(self):
        proof=self.fed();m=self.fixture['markets']['KXFEDDECISION-26DEC-H26']
        with patch('nh_3day.sources.read',return_value=proof):self.assertTrue(mapping_audit(m)['verified'])
        with patch('nh_3day.sources.read',return_value=dict(proof,at=iso(now()-timedelta(days=2)))):self.assertFalse(mapping_audit(m)['verified'])
        with patch('nh_3day.sources.read',return_value={}):self.assertFalse(mapping_audit(m)['verified'])
    def broker(self):
        b=Broker();b.key_hash='SYNTHETIC';b.scope='S';b.binding={}
        write(self.path/'account_binding.json',dict(account_hash=account_digest('123456789012'),credential_hash='SYNTHETIC',scope='S',host='https://apidemo.futures.co.kr',configuration_scope='paper.overseas',source_verified=True))
        return b
    def test_documented_deposit_account_binding(self):
        b=self.broker();self.assertTrue(b.verify_account({'ac_no':'123456789012'}));self.assertTrue(b.binding['account_identity_verified'])
    def test_wrong_account_key_or_scope_never_rebinds(self):
        b=self.broker();self.assertFalse(b.verify_account({'ac_no':'123456789013'}))
        b.key_hash='OTHER';self.assertFalse(b.verify_account({'ac_no':'123456789012'}))
        b.key_hash='SYNTHETIC';b.scope='R';self.assertFalse(b.verify_account({'ac_no':'123456789012'}))
    def test_no_identity_inferred_from_balance(self):
        b=self.broker()
        with self.assertRaises(ValueError):b.verify_account({'dps_tot_amt':'100000'})
        self.assertFalse(b.binding['account_identity_verified'])
    def quote(self,t,symbol='MESZ26'):
        q=FakeBroker(lambda:t).quote(symbol);q.update(biz_dt=t.astimezone(KST).strftime('%Y%m%d'),_server_date=format_datetime(t.astimezone(UTC)),_received_at=iso(t));return q
    def test_quote_clock_two_advancing_samples_required(self):
        q=self.quote(self.t);x=observe_quote_clock('MESZ26',q,self.t);self.assertFalse(x['KST_verified'])
        t=self.t+timedelta(seconds=2);x=observe_quote_clock('MESZ26',self.quote(t),t);self.assertTrue(x['KST_verified'])
        self.assertEqual(quote_price(self.quote(t),'MESZ26',1,t,t),D(100))
    def test_quote_clock_repeated_stale_or_old_date_rejected(self):
        q=self.quote(self.t);observe_quote_clock('MESZ26',q,self.t)
        x=observe_quote_clock('MESZ26',q,self.t+timedelta(seconds=1));self.assertFalse(x['KST_verified'])
        with self.assertRaises(ValueError):observe_quote_clock('MESZ26',q,self.t+timedelta(seconds=7))
        with self.assertRaises(ValueError):observe_quote_clock('MESZ26',dict(q,biz_dt='20261206'),self.t)
    def test_quote_proof_is_contract_specific(self):
        observe_quote_clock('MESZ26',self.quote(self.t),self.t);t=self.t+timedelta(seconds=2);observe_quote_clock('MESZ26',self.quote(t),t)
        with self.assertRaises(ValueError):quote_price(self.quote(t,'ZTH27'),'ZTH27',1,t,t)
    def test_zt_failed_preflight_does_not_block_mes(self):
        t=at('2026-12-07','08:35:00');b=FakeBroker(lambda:t);s=Store(self.path/'ledger.sqlite3');p=pre(t);p['products']['ZT']['eligible']=False
        with patch('nh_3day.nh.read',return_value=clock_proof(t)):Engine(s,b,lambda:t).execute_entries(decisions('2026-12-07'),p)
        self.assertEqual([x['asset'] for x in b.calls],['MES'])
    def test_zt_quote_network_failure_does_not_block_mes(self):
        t=at('2026-12-07','08:35:00');b=FakeBroker(lambda:t);original=b.quote
        def quote(sym):
            if sym.startswith('ZT'):raise TimeoutError('test')
            return original(sym)
        b.quote=quote;s=Store(self.path/'ledger.sqlite3')
        with patch('nh_3day.nh.read',return_value=clock_proof(t)):Engine(s,b,lambda:t).execute_entries(decisions('2026-12-07'),pre(t))
        self.assertEqual([x['asset'] for x in b.calls],['MES'])
    def test_stale_preflight_cannot_activate_order(self):
        t=at('2026-12-07','08:35:00');p=pre(t);p['at']=iso(t-timedelta(seconds=121))
        self.assertEqual(entry_gate(decisions('2026-12-07')[0],t,p),'PREFLIGHT_STALE')
    def test_arbitrary_verified_boolean_not_transport_proof(self):
        write(self.path/'transport_activation.json',{'verified':True});self.assertFalse(transport_verified())
    def test_real_host_blocked_even_with_pin(self):
        with self.assertRaises(ValueError):Broker(allow_orders=True,host='https://api.futures.co.kr')
    def test_closed_then_live_preflight_automatically_enables_product(self):
        self.t=at('2026-12-07','08:15:00');fixture=self.fixture;proof=self.fed()
        write(self.path/'fed_contract_evidence.json',fixture)
        class ReadOnlyBroker:
            token='synthetic';binding={'account_identity_verified':True};scope='S';clock_skew=.1;calls=[];allow_orders=False
            def reconcile(b):return dict(deposit={'ord_psb_amt':'100000','cur_cd':'USD'},positions=[],orders=[])
            def quote(b,symbol):return self.quote(self.t,symbol)
            def orderable(b,*args):return dict(cur_cd='USD',new_buy_ord_psb_qty='2',new_sel_ord_psb_qty='2',ord_psb_amt='100000')
            def read(b,*args):return dict(Occurs1=[dict(occurs1_prd_cd=a,occurs1_cur_cd='USD',occurs1_ctr_mrgn_amt='2000') for a in ASSETS])
        b=ReadOnlyBroker();masters=[dict(symbol=contract(a,'2026-12-07'),asset=a,exchange='FCME',tick=v['tick'],tick_value=str(D(v['tick'])*D(v['multiplier']))) for a,v in ASSETS.items()]
        def advance(seconds):self.t+=timedelta(seconds=seconds)
        with patch('nh_3day.nh.RUN',self.path),patch('nh_3day.nh.OUT',self.path),patch('nh_3day.nh.Store',return_value=Store(self.path/'ledger.sqlite3')),patch('nh_3day.nh.now',side_effect=lambda:self.t),patch('nh_3day.nh.master',return_value=masters),patch('nh_3day.nh.transport_verified',return_value=True),patch('nh_3day.nh.time.sleep',side_effect=advance),patch('nh_3day.sources.mapping_audit',return_value={'verified':True}):
            with patch('nh_3day.nh.session_open',return_value=False):
                closed=preflight(b);self.assertFalse(closed['products']['MES']['eligible'])
            with patch('nh_3day.nh.session_open',return_value=True):
                opened=preflight(b);self.assertTrue(opened['products']['ZT']['eligible']);self.assertTrue(opened['products']['MES']['eligible'])
                original=b.quote
                def fail_zt(symbol):
                    if symbol.startswith('ZT'):raise TimeoutError('offline fixture')
                    return original(symbol)
                b.quote=fail_zt;again=preflight(b)
                self.assertFalse(again['products']['ZT']['eligible']);self.assertTrue(again['products']['MES']['eligible'])

if __name__=='__main__':unittest.main()
