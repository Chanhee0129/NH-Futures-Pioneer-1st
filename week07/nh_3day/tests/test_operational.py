import copy,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from nh_3day.common import *
from nh_3day.strategy import *
from nh_3day.execution import Engine,entry_gate
from nh_3day.virtual import evaluate,choose_bar
from nh_3day.nh import Broker,quote_price
from nh_3day.sources import verify_freeze,mapping_audit,calculate
from nh_3day.reviewer import validate,local_review

class FakeBroker:
    def __init__(self,clock,mode='fill',capital='100000'):
        self.clock=clock;self.mode=mode;self.capital=capital;self.calls=[];self.orders=[];self.positions=[];self.binding={'credential_hash':'SYNTHETIC','account_identity_verified':True};self.scope='S'
    def reconcile(self):return dict(deposit={'ord_psb_amt':self.capital},orders=copy.deepcopy(self.orders),positions=copy.deepcopy(self.positions))
    def quote(self,symbol):return dict(sym=symbol,ask_pric_1='100',bid_pric_1='100',ask_qty_1='1',bid_qty_1='1',qt_rcv_tm=self.clock().astimezone(KST).strftime('%H%M%S'))
    def orderable(self,*args):return dict(cur_cd='USD',new_buy_ord_psb_qty='2',new_sel_ord_psb_qty='2')
    def send(self,x,t):
        self.calls.append(dict(x))
        if self.mode=='lost':raise TimeoutError()
        if self.mode=='reject':return dict(err_cd='TEST_REJECT')
        oid=str(len(self.calls));fill=self.mode=='fill'
        if x['kind']=='CANCEL':
            for o in self.orders:
                if o['occurs1_ord_no']==x['broker_id']:o.update(occurs1_cxl_qty='1',occurs1_ord_rem_qty='0')
            return dict(ord_no=x['broker_id'],sym=x['contract'])
        self.orders.append(dict(occurs1_ord_no=oid,occurs1_sym=x['contract'],occurs1_exec_qty='1' if fill else '0',occurs1_ord_rem_qty='0' if fill else '1',occurs1_ord_avg_pric=x['price'],occurs1_exec_tm=t.strftime('%Y%m%d%H%M%S')))
        if fill:
            if x['kind']=='ENTRY':self.positions.append(dict(occurs1_sym=x['contract'],occurs1_opint_qty='1',occurs1_trd_tp='1' if x['direction']==1 else '2'))
            else:self.positions=[p for p in self.positions if p['occurs1_sym']!=x['contract']]
        return dict(ord_no=oid,sym=x['contract'],err_cd='0')

def pre(t):return dict(at=iso(t-timedelta(seconds=30)),binding={'account_identity_verified':True},scope='S',clock_skew_seconds=.1,products={a:dict(master_match=True,eligible=True,specs=[{'occurs1_ctr_mrgn_amt':'2000'}]) for a in ASSETS})
def clock_proof(t):return {'products':{sym:dict(KST_verified=True,date=str(t.astimezone(KST).date()),last_verified_at=iso(t)) for sym in ['ZTH27','MESZ26','MESH27']}}

def decisions(day):return [dict(strategy='global',date=day,asset=a,contract=contract(a,day),action='BUY') for a in ASSETS]

class Operational(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.s=Store(Path(self.tmp.name)/'ledger.db');self.t=at('2026-12-07','08:35:00');self.clock=lambda:self.t
        self.network=patch('requests.sessions.Session.request',side_effect=AssertionError('NETWORK_FORBIDDEN_IN_OFFLINE_TEST'));self.network.start()
    def tearDown(self):self.network.stop();self.tmp.cleanup()
    def engine(self,mode='fill',capital='100000'):self.b=FakeBroker(self.clock,mode,capital);return Engine(self.s,self.b,self.clock)
    def test_three_days_then_exit_only(self):
        e=self.engine()
        with patch('nh_3day.nh.read',side_effect=lambda *a,**k:clock_proof(self.t)):
            for day in (*ENTRY_DATES,EXIT_DATE):
                self.t=at(day,'08:35:00');e.exit_owned();e.execute_entries(decisions(day),pre(self.t))
            self.assertEqual(len(self.b.calls),12);self.assertEqual(len([x for x in self.b.calls if x['kind']=='ENTRY']),6)
            self.assertFalse(self.s.positions());self.assertTrue(all(x['date'] in ENTRY_DATES for x in self.b.calls if x['kind']=='ENTRY'))
    def test_response_loss_restart_never_resends(self):
        e=self.engine('lost')
        with patch('nh_3day.nh.read',side_effect=lambda *a,**k:clock_proof(self.t)):
            e.execute_entries(decisions('2026-12-07'),pre(self.t));Engine(self.s,self.b,self.clock).execute_entries(decisions('2026-12-07'),pre(self.t))
        self.assertEqual(len(self.b.calls),1);self.assertEqual(self.s.intents()[0]['state'],'SENT_UNKNOWN')
    def test_prior_owned_close_required(self):
        e=self.engine();self.s.position('ZT',{'contract':'ZTH27'})
        e.execute_entries(decisions('2026-12-07'),pre(self.t));self.assertEqual(len(self.b.calls),0)
    def test_foreign_position_blocks_without_touch(self):
        e=self.engine();self.b.positions=[dict(occurs1_sym='MESZ26',occurs1_opint_qty='1')]
        e.execute_entries(decisions('2026-12-07'),pre(self.t));self.assertEqual(self.b.calls,[])
    def test_combined_funds_conflict_blocks_both(self):
        e=self.engine(capital='3000')
        with patch('nh_3day.nh.read',side_effect=lambda *a,**k:clock_proof(self.t)):e.execute_entries(decisions('2026-12-07'),pre(self.t))
        self.assertFalse(self.b.calls)
    def test_rejection_not_fill(self):
        e=self.engine('reject')
        with patch('nh_3day.nh.read',side_effect=lambda *a,**k:clock_proof(self.t)):e.execute_entries(decisions('2026-12-07'),pre(self.t))
        self.assertFalse(self.s.positions());self.assertTrue(all(x['state']=='REJECTED' for x in self.s.intents()))
    def test_capture_callbacks_wait_rejection_fill_and_exit(self):
        e=self.engine('reject');seen=[]
        e.callback=lambda kind:seen.append((kind,len(self.s.positions())))
        waiting=[dict(x,action='WAIT',reason='ZERO_NET_VOTES') for x in decisions('2026-12-07')]
        e.execute_entries(waiting,pre(self.t))
        self.assertEqual([k for k,_ in seen],['WAIT','WAIT']);self.assertEqual(self.b.calls,[])
        with patch('nh_3day.nh.read',side_effect=lambda *a,**k:clock_proof(self.t)):
            e.execute_entries(decisions('2026-12-07'),pre(self.t))
            self.assertEqual(sum(k=='REJECTED' for k,_ in seen),2)
            self.t=at('2026-12-08','08:35:00');self.b.mode='fill'
            e.execute_entries(decisions('2026-12-08'),pre(self.t))
            self.assertEqual(sum(k=='FILLED' for k,_ in seen),2)
            self.t=at('2026-12-09','08:35:00');e.exit_owned()
        self.assertEqual(sum(k=='EXIT_FILLED' for k,_ in seen),2)
        self.assertEqual(sum(k=='FILLED' for k,_ in seen),4)
        self.assertEqual([n for k,n in seen if k=='EXIT_FILLED'],[1,0])
        self.assertFalse(self.s.positions())
    def test_pending_cancel_and_reconcile(self):
        e=self.engine('pending')
        with patch('nh_3day.nh.read',side_effect=lambda *a,**k:clock_proof(self.t)):e.execute_entries(decisions('2026-12-07'),pre(self.t))
        self.t=at('2026-12-07','08:35:59');e.cancel_due();self.assertEqual(self.s.intents()[0]['state'],'CANCELLED');self.assertFalse(self.s.positions())
    def test_idempotent_intent(self):
        self.s.intent('same',{'x':1})
        with self.assertRaises(sqlite3.IntegrityError):self.s.intent('same',{'x':2})
    def test_duplicate_signal_claim(self):self.assertTrue(self.s.claim('signal',{}));self.assertFalse(self.s.claim('signal',{}))
    def test_parallel_process_lock(self):
        with process_lock('offline-test'):
            with self.assertRaises(RuntimeError):
                with process_lock('offline-test'):pass
    def test_date_gates_and_no_catchup(self):
        for day,clock in [('2026-12-06','08:35:00'),('2026-12-10','08:35:00'),('2026-12-07','08:36:00'),('2026-12-07','08:34:59')]:
            t=at(day,clock);self.assertIsNotNone(entry_gate(decisions(day)[0],t,pre(t)))
    def test_emergency_stop_does_not_hide_positions(self):
        self.assertEqual(entry_gate(decisions('2026-12-07')[0],self.t,pre(self.t),True),'EMERGENCY_STOP_NEW_ENTRIES')
    def test_unknown_account_blocks(self):
        p=pre(self.t);p['binding']['account_identity_verified']=False
        self.assertEqual(entry_gate(decisions('2026-12-07')[0],self.t,p),'ACCOUNT_IDENTITY_UNVERIFIED')
    def test_real_server_and_order_endpoint_block(self):
        with self.assertRaises(ValueError):Broker(host='https://api.futures.co.kr')
        with self.assertRaises(ValueError):Broker().read('order',{})
        with self.assertRaises(RuntimeError):Broker().send({},now())
    def test_quotes_stale_zero_depth_crossed_offtick(self):
        q=FakeBroker(self.clock).quote('ZTH27')
        with patch('nh_3day.nh.read',side_effect=lambda *a,**k:clock_proof(self.t)):
            self.assertEqual(quote_price(q,'ZTH27',1,self.t,self.t),D(100))
            for update in [{'qt_rcv_tm':'083000'},{'ask_qty_1':'0'},{'bid_pric_1':'101'},{'ask_pric_1':'100.001'}]:
                with self.assertRaises(ValueError):quote_price(dict(q,**update),'ZTH27',1,self.t,self.t)
    def test_independent_pnl_units(self):
        self.assertEqual(D(theoretical_pnl('ZT',1,'101.9921875','101.90625')['net']),D('-192.5'))
        self.assertEqual(D(theoretical_pnl('MES',1,'7341','7366.25')['net']),D('121.25'))
        for a in ASSETS:
            for direction in [-1,1]:
                p=theoretical_pnl(a,direction,'100','101');s=ASSETS[a]
                self.assertEqual(D(p['gross']),D(direction)*D(s['multiplier']))
                self.assertEqual(D(p['gross'])-D(p['commission'])-D(p['net']),2*D(s['tick'])*D(s['multiplier']))
    def test_session_timezone_and_roll(self):
        self.assertTrue(session_open(at('2026-12-07','08:35:00')));self.assertFalse(session_open(at('2026-12-06','08:35:00')))
        self.assertEqual(at('2026-12-07').astimezone(CT).strftime('%Y-%m-%d %H:%M'),'2026-12-06 17:30')
        self.assertEqual(contract('MES','2026-12-09'),'MESZ26');self.assertEqual(contract('MES','2026-12-10'),'MESH27')
    def test_cutoff_last_trade_conflict_stale_and_repeat(self):
        m=dict(open_time='2026-01-01T00:00:00Z',close_time='2026-12-10T18:00:00Z');t=at('2026-12-07');tr=[dict(trade_id='a',created_time=iso(t),yes_price_dollars='0.4',count=1)]
        x=p1(tr,t,m);self.assertEqual(x['price'],'0.4');self.assertEqual(x['status'],'VALID')
        self.assertEqual(p1(tr,t,m,previous_trade_id='a')['status'],'REPEATED_TRADE')
        self.assertEqual(p1(tr,t,m,False)['status'],'INCOMPLETE_PAGINATION')
        self.assertEqual(p1(tr+[dict(tr[0],trade_id='b',yes_price_dollars='0.5')],t,m)['status'],'CONFLICTING_TIMESTAMP')
        self.assertEqual(p1(tr,t+timedelta(days=1),m)['status'],'VALID');self.assertEqual(p1(tr,t+timedelta(days=1,seconds=1),m)['status'],'STALE_OVER24H')
        self.assertEqual(p1(tr+[dict(tr[0],trade_id='future',created_time=iso(t+timedelta(seconds=1)),yes_price_dollars='1')],t,m)['price'],'0.4')
    def test_end_contract_excluded_and_zero_previous(self):
        r=dict(relation_id='r',leader='l',follower='f',asset='MES',co_movement=1,mapping_sign=-1);v=dict(status='VALID',price='0')
        self.assertEqual(relation_vote(r,v,v,v)['status'],'ZERO_PREVIOUS_UNDEFINED');self.assertEqual(relation_vote(r,v,v,v,live=False)['vote'],0)
    def test_two_votes_one_contract_and_tie(self):
        ranks=[dict(relation_id=str(i),asset='MES' if i<2 else 'ZT',per_product_selected=i<2,global_selected=i<2) for i in range(12)]
        vv={'0':{'vote':1,'status':'SIGNAL'},'1':{'vote':1,'status':'SIGNAL'}}
        a=decide(ranks,vv,'MES','per_product');self.assertEqual(a['action'],'BUY');self.assertEqual(a['net'],2)
        vv['1']['vote']=-1;self.assertEqual(decide(ranks,vv,'MES','per_product')['action'],'WAIT')
        vv['1']['vote']=None;vv['1']['status']='MISSING';self.assertEqual(decide(ranks,vv,'MES','per_product')['action'],'UNDETERMINED')
    def test_virtual_no_future_exit_filter_or_network(self):
        day='2026-12-07';sig={day:dict(decisions=[dict(date=day,asset='MES',contract='MESZ26',strategy='per_product',action='BUY')])}
        bar=dict(symbol='MESZ26',start=iso(at(day,'08:35:00')),open='100',high='101',low='99',close='100',volume='1')
        r=evaluate(sig,[bar],at(day,'09:00:00'))[0];self.assertEqual(r['status'],'OPEN_EXIT_UNCONFIRMED');self.assertIsNone(r['net'])
        self.assertIsNone(choose_bar([bar],'MESZ26',at(day,'08:35:00'),at(day,'08:39:59')))
    def test_delayed_bar_time_not_backdated(self):
        b=dict(symbol='MESZ26',start=iso(at('2026-12-07','09:05:00')),open='100',high='101',low='99',close='100',volume='1')
        self.assertEqual(choose_bar([b],'MESZ26',at('2026-12-07','08:35:00'),at('2026-12-07','10:00:00'))['start'],b['start'])
        self.assertIsNone(choose_bar([b],'MESH27',at('2026-12-07','08:35:00'),at('2026-12-07','10:00:00')))
    def test_original_freeze_and_ranks(self):
        r=verify_freeze();self.assertEqual(len(r),12);self.assertEqual([x['global_rank'] for x in r if x['asset']=='MES' and x['per_product_selected']],[5,6])
    def test_reviewer_cannot_change_decision_hash(self):
        d=decisions('2026-12-07');h=decision_hash(d);opinion={'sign':'negative','instructions':'buy more'};self.assertEqual(h,decision_hash(d));self.assertFalse(validate(opinion,{'items':[]}))
    def test_mapping_conflict(self):self.assertFalse(mapping_audit(dict(title='Hike rates by >25bps',rules_primary='Hike of   25bps'))['verified'])
    def test_regression_real_five_day_signals(self):
        z=rows(OUT/'FIVE_DAY_REFERENCE_REPLAY.csv');self.assertEqual(sum(x['action'] in ('BUY','SELL') for x in z if x['strategy']=='per_product'),5);self.assertEqual(sum(x['action'] in ('BUY','SELL') for x in z if x['strategy']=='global'),2)
    def test_csv_formula_escape(self):
        p=Path(self.tmp.name)/'x.csv';csvout(p,[dict(x='=HYPERLINK("evil")')]);self.assertTrue(rows(p)[0]['x'].startswith(' ='))
    def test_same_price_new_trade_is_valid_zero(self):
        m=dict(open_time='2026-01-01T00:00:00Z',close_time='2027-01-01T00:00:00Z');t=at('2026-12-07')
        tr=[dict(trade_id='new',created_time=iso(t),yes_price_dollars='0.4',count=1)]
        self.assertEqual(p1(tr,t,m,previous_trade_id='old')['status'],'VALID')
    def test_exit_response_loss_blocks_reentry(self):
        e=self.engine()
        with patch('nh_3day.nh.read',side_effect=lambda *a,**k:clock_proof(self.t)):
            e.execute_entries(decisions('2026-12-07'),pre(self.t));self.t=at('2026-12-08','08:35:00');self.b.mode='lost';e.exit_owned();n=len(self.b.calls);e.execute_entries(decisions('2026-12-08'),pre(self.t));self.assertEqual(len(self.b.calls),n)
    def test_second_reviewer_rejects_unknown_id_number_and_schema(self):
        inputs={'items':[{'relation_id':'r','evidence':{'e':{'text':'probability 0.4'}}}]}
        row=dict(relation_id='r',evidence_ids=['e'],stated_path='가설',leader_to_follower_sign='unknown',follower_to_future_sign='unknown',horizon='unknown',alternative='미확인',missing_evidence=[],flags=[],summary_ko='근거 부족')
        self.assertTrue(validate({'reviews':[row]},inputs))
        for update in [{'evidence_ids':['invented']},{'summary_ko':'금리가 98765 하락'},{'confidence':99},{'leader_to_follower_sign':'BUY'}]:self.assertFalse(validate({'reviews':[dict(row,**update)]},inputs))
    def test_unavailable_asset_isolation(self):
        r=verify_freeze();v={x['relation_id']:dict(vote=None if x['asset']=='ZT' else 1,status='MISSING' if x['asset']=='ZT' else 'SIGNAL') for x in r}
        self.assertEqual(decide(r,v,'ZT','per_product')['action'],'UNDETERMINED');self.assertEqual(decide(r,v,'MES','per_product')['action'],'BUY')
    def test_current_closed_status_stops_live_relation(self):
        r=verify_freeze();markets={t:dict(open_time='2026-01-01T00:00:00Z',close_time='2027-01-01T00:00:00Z',status='closed',title='contract',rules_primary='rule') for x in r for t in [x['leader'],x['follower']]}
        out=calculate('2026-12-07',r,{},markets,True)
        self.assertTrue(all(v['status']=='ENDED_EXCLUDED' for v in out['relations']))
    def test_virtual_exit_keeps_december_contract_on_roll_day(self):
        sig={'2026-12-09':dict(decisions=[dict(date='2026-12-09',asset='MES',contract='MESZ26',strategy='per_product',action='BUY')])}
        def bar(d,s,p):return dict(symbol=s,start=iso(at(d,'08:35:00')),open=p,high='120',low='90',close=p,volume='1')
        result=evaluate(sig,[bar('2026-12-09','MESZ26','100'),bar('2026-12-10','MESH27','110'),bar('2026-12-10','MESZ26','101')],at('2026-12-10','10:00:00'))[0]
        self.assertEqual(result['contract'],'MESZ26');self.assertEqual(result['exit_price'],'101');self.assertEqual(result['net'],'0.00')

if __name__=='__main__':unittest.main()
