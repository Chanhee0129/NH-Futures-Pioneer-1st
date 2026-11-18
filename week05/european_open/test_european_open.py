"""No network or broker access. Unit tests use synthetic historical bars only."""
import unittest
import json
from dataclasses import asdict
from datetime import date,datetime,timedelta,timezone
from pathlib import Path
import tempfile
from unittest.mock import patch
from .core import (Bar,Session,Proposal,Costs,BASELINE,LONDON,validate_window,
                   read_bars,read_sessions,group_bars,run_proposal,trade_for_session)
from .research_agent import decode_proposals,preregistered
from .run_research import split,evaluate,build_train_context,screened_sessions,main,summary
from .sample_data import make_synthetic

class TestSafety(unittest.TestCase):
    def test_dst(self):
        winter=Session(date(2026,11,18),'MGCZ26',True,True,True,False)
        summer=Session(date(2026,7,18),'MGCZ26',True,True,True,False)
        self.assertEqual(winter.open_time.astimezone(__import__('zoneinfo').ZoneInfo('Asia/Seoul')).hour,17)
        self.assertEqual(summer.open_time.astimezone(__import__('zoneinfo').ZoneInfo('Asia/Seoul')).hour,16)

    def test_frozen_nontrading_day(self):
        s=Session(date(2026,11,15),'MGCZ26',True,True,True,False)
        with self.assertRaisesRegex(ValueError,'UNVERIFIED_SESSION'):
            validate_window(s,[])

    def test_lookahead_rejected(self):
        t=datetime(2026,11,18,8,0,tzinfo=timezone.utc)
        with self.assertRaisesRegex(ValueError,'BAR_VISIBLE_BEFORE_COMPLETED'):
            Bar('MGCZ26',t,2700,2701,2699,2700,1,t,True)

    def test_model_cannot_inject_code_or_params(self):
        sample=asdict(preregistered()[0]);bad={"proposals":[sample]}
        self.assertEqual(len(decode_proposals(json.dumps(bad))),1)
        sample['__import__']='os.system()'
        with self.assertRaisesRegex(ValueError,'INVALID_PROPOSAL_FIELDS'):
            decode_proposals(json.dumps(bad))
        sample.pop('__import__');sample['break_ticks']=40
        with self.assertRaisesRegex(ValueError,'PARAMETER_OUT_OF_RANGE'):
            decode_proposals(json.dumps(bad))

    def test_duplicate_json_keys_rejected(self):
        with self.assertRaisesRegex(ValueError,'DUPLICATE_JSON_KEY'):
            decode_proposals('{"proposals":[],"proposals":[]}')

    def test_data_schema_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'bad.csv';p.write_text('timestamp_utc,symbol\n2026-01-01,MGCZ26\n')
            with self.assertRaisesRegex(ValueError,'BAR_SCHEMA_MISSING_COLUMNS'):
                read_bars(p)

class TestEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory()
        paths=make_synthetic(Path(cls.tmp.name),days=24)
        cls.bars=read_bars(paths[0]);cls.sessions=read_sessions(paths[1]);cls.idx=group_bars(cls.bars)

    @classmethod
    def tearDownClass(cls):cls.tmp.cleanup()

    def test_full_window_strict(self):
        s=self.sessions[0]
        rows=[b for b in self.bars if b.start>=s.open_time-timedelta(minutes=30) and b.start<=s.open_time+timedelta(minutes=60) and b.symbol==s.symbol]
        self.assertEqual(len(validate_window(s,rows)),91)
        with self.assertRaisesRegex(ValueError,'INCOMPLETE_91_MINUTE_WINDOW'):
            validate_window(s,rows[:-1])

    def test_unverified_contract_no_trade(self):
        s=self.sessions[0]
        s=Session(s.london_date,s.symbol,False,True,True,False)
        self.assertIn(s.london_date.isoformat(),run_proposal([s],self.idx,BASELINE,Costs())['excluded'])

    def test_execution_is_after_information(self):
        results=run_proposal(self.sessions,self.idx,BASELINE,Costs())
        self.assertFalse(results['excluded'])
        for t in results['trades']:
            self.assertGreaterEqual(datetime.fromisoformat(t['entry_time']),datetime.fromisoformat(t['signal_time']))
            self.assertLess(t['net_usd'],t['gross_usd'])
            self.assertEqual(t['simulated'],True)

    def test_weekday_session_grouped_split(self):
        blocks=split(self.sessions)
        self.assertEqual(sum(len(x) for x in blocks.values()),len(self.sessions))
        self.assertLess(blocks['train'][-1].london_date,blocks['validation'][0].london_date)
        self.assertLess(blocks['validation'][-1].london_date,blocks['test'][0].london_date)

    def test_macro_exclusion(self):
        first=self.sessions[0]
        flagged=Session(first.london_date,first.symbol,True,True,True,True)
        self.assertIsNone(trade_for_session(flagged,self.bars,BASELINE,Costs()))

    def test_no_promotion_with_too_few_days(self):
        report=evaluate(self.bars,self.sessions,preregistered(),consume_test=True)
        self.assertEqual(report['status'],'NO_GO_TEST_REMAINED_SEALED')
        self.assertEqual(report['orders_sent'],0)
        self.assertIn('selected_id',report)
        self.assertFalse(report['holdout_consumed'])
        self.assertNotIn('test',report['baseline'])
        self.assertNotIn('test_once',report['results'][report['selected_id']])

    def test_cli_cannot_burn_holdout_when_validation_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            bars,sessions=make_synthetic(Path(tmp)/'data',days=125)
            out=Path(tmp)/'out'
            report=main(['--bars',str(bars),'--sessions',str(sessions),
                         '--out',str(out),'--consume-test-once'])
            self.assertFalse(report['holdout_consumed'])
            self.assertEqual(report['status'],'NO_GO_TEST_REMAINED_SEALED')
            self.assertFalse((out/'HOLDOUT_CONSUMPTION_LEDGER.json').exists())
            self.assertNotIn('test',report['baseline'])
            self.assertNotIn('test_once',report['results'][report['selected_id']])

    def test_training_context_contains_empirical_features_from_train_only(self):
        idx,eligible,_=screened_sessions(self.bars,self.sessions)
        train=split(eligible)['train']
        context=build_train_context(idx,train,Costs())
        self.assertEqual(context['verified_train_sessions'],len(train))
        self.assertIn('opening_vs_preopen_volume_ratio',context)
        self.assertIn('baseline_train_only',context)
        self.assertEqual(context['baseline_train_only']['proposal_id'],BASELINE.id())
        self.assertNotIn('validation',str(context).lower())
        self.assertNotIn('test',str(context).lower())

        # An altered test-period bar cannot influence the model's Train context.
        from dataclasses import replace
        amended=dict(idx)
        test_session=split(eligible)['test'][0]
        key=(test_session.symbol,test_session.open_time)
        amended[key]=replace(amended[key],volume=500000)
        self.assertEqual(context,build_train_context(amended,train,Costs()))

    def test_llm_candidates_are_budget_matched_with_preregistered_set(self):
        from .core import Proposal
        with tempfile.TemporaryDirectory() as tmp:
            bars,sessions=make_synthetic(Path(tmp)/'data',days=70)
            out=Path(tmp)/'out'
            variants=[Proposal('opening_breakout',break_ticks=5),
                      Proposal('failed_breakout_fade',break_ticks=6)]
            fake_audit={'call':'mock only; no real API call'}
            with patch('week05.european_open.run_research.call_model',return_value=(variants,fake_audit)) as call:
                report=main(['--bars',str(bars),'--sessions',str(sessions),
                             '--out',str(out),'--provider','anthropic','--model-calls','1'])
            context=call.call_args.args[1]
            self.assertEqual(context['verified_train_sessions'],42)
            self.assertIn('baseline_train_only',context)
            self.assertEqual(report['candidate_budget_audit']['preregistered_fixed'],2)
            self.assertEqual(report['candidate_budget_audit']['real_llm'],2)
            self.assertEqual(list(report['candidate_sources'].values()).count('ACTUAL_LLM_PROPOSED'),2)

    def test_successful_validation_can_unseal_test_once(self):
        # Forced success tests ACCESS CONTROL ONLY, not actual strategy returns.
        with tempfile.TemporaryDirectory() as tmp:
            bars_file,sessions_file=make_synthetic(Path(tmp),days=150)
            bars=read_bars(bars_file);sessions=read_sessions(sessions_file)
            def forced_summary(result,baseline):
                actual=summary(result,baseline)
                if result['proposal_id']!=BASELINE.id():
                    actual.update({'trade_count':12,'net_usd':240.0,
                        'paired_baseline_delta_usd':180.0,
                        'paired_delta_mean_95ci':[1.0,10.0]})
                return actual
            with patch('week05.european_open.run_research.summary',side_effect=forced_summary):
                report=evaluate(bars,sessions,preregistered(),consume_test=True)
            self.assertTrue(report['validation_pass'])
            self.assertTrue(report['holdout_consumed'])
            self.assertIn('test_once',report['results'][report['selected_id']])

    def test_cost_stress_not_better(self):
        a=run_proposal(self.sessions,self.idx,BASELINE,Costs(1,2,1))
        b=run_proposal(self.sessions,self.idx,BASELINE,Costs(2,4,4))
        x=[t['net_usd'] for t in a['trades']];y=[t['net_usd'] for t in b['trades']]
        self.assertEqual(len(x),len(y))
        self.assertTrue(all(q<=p for q,p in zip(y,x)))

if __name__=='__main__':unittest.main()
