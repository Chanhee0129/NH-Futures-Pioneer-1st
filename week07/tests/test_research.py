"""Synthetic fixtures exercise boundary conditions, not performance results."""
import json
import sys
import unittest
import tempfile
import hashlib
from unittest.mock import patch
from pathlib import Path
from decimal import Decimal
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np
import pandas as pd
from statsmodels.tsa.stattools import grangercausalitytests
from backtest.common import FROZEN, START, END, cutoff, contract, first_bar, completed_close
from backtest.session_calendar import is_open, next_open_date
from backtest.statistics import fit, design, holm
from backtest.accounting import value
from backtest.discover import supplement_prices
from backtest.backtest import relation
from backtest.ranking import run as rank, load_responses, validate_response
from backtest.research import verify_frozen, price_orders, inputs_from_manifest
from backtest.mapping_input import bundled_mapping, MAPPING_FILE


def bars(symbol, values):
    return pd.DataFrame([dict(symbol=symbol, start_utc=pd.Timestamp(t).tz_convert('UTC'), open=p,
                              high=p+1, low=p-1, close=p, volume=1, valid=True,
                              business_date=pd.Timestamp(t).tz_localize(None).normalize()) for t, p in values])


class MappingInputTests(unittest.TestCase):
    def fixture(self, folder):
        private = folder / 'private_input.txt'
        private.write_text('fixture', encoding='utf-8')
        item = {'path': private.name, 'sha256': hashlib.sha256(private.read_bytes()).hexdigest()}
        return {key: dict(item) for key in ['base_daily', 'evaluation_daily', 'metadata', 'quality', 'liquidity', 'bars', 'supplement_manifest']}

    def test_omitted_mapping_uses_bundled_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            manifest = folder / 'inputs.json'
            manifest.write_text(json.dumps(self.fixture(folder)), encoding='utf-8')
            files, hashes = inputs_from_manifest(manifest)
            self.assertEqual(files['mapping'], MAPPING_FILE.resolve())
            self.assertEqual(hashes['mapping'], bundled_mapping()[1])

    def test_example_relative_mapping_and_explicit_manifest(self):
        example = MAPPING_FILE.parent / 'backtest' / 'INPUTS.example.json'
        item = json.loads(example.read_text(encoding='utf-8'))['mapping']
        self.assertEqual((example.parent / item['path']).resolve(), MAPPING_FILE.resolve())
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            (folder / 'mapping.csv').write_bytes(MAPPING_FILE.read_bytes())
            data = self.fixture(folder)
            data['mapping'] = {'path': 'mapping.csv', 'sha256': item['sha256']}
            manifest = folder / 'inputs.json'
            manifest.write_text(json.dumps(data), encoding='utf-8')
            files, _ = inputs_from_manifest(manifest)
            self.assertEqual(files['mapping'].resolve(), (folder / 'mapping.csv').resolve())
            (folder / 'mapping.csv').write_text('corrupt', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'Input SHA-256 mismatch: mapping'):
                inputs_from_manifest(manifest)

    def test_bundled_mapping_tamper_is_rejected(self):
        with patch.object(Path, 'read_bytes', return_value=b'corrupt'):
            with self.assertRaisesRegex(ValueError, 'Bundled mapping SHA-256 mismatch'):
                bundled_mapping()


class TimingTests(unittest.TestCase):
    def test_open_days_and_dst(self):
        self.assertEqual(sum(is_open(cutoff(d)+pd.Timedelta(minutes=5), 'ZT') for d in pd.date_range(START, END)), 64)
        self.assertEqual(cutoff('2026-09-01').tz_convert('America/Chicago').hour, 18)
        self.assertEqual(cutoff('2026-11-02').tz_convert('America/Chicago').hour, 17)
        self.assertFalse(is_open(cutoff('2026-09-05'), 'MES'))
        self.assertTrue(is_open(cutoff('2026-09-07'), 'MES'))

    def test_holiday_halt_and_next_session(self):
        self.assertFalse(is_open(pd.Timestamp('2026-11-27 12:20', tz='America/Chicago'), 'ZT'))
        self.assertEqual(next_open_date('2026-09-04'), pd.Timestamp('2026-09-07'))

    def test_completed_signal_bar_only(self):
        b = bars('MESU26', [('2026-09-01 08:25+09:00', 6000), ('2026-09-01 08:30+09:00', 9999)])
        self.assertEqual(completed_close(b, 'MESU26', '2026-09-01').close, 6000)
        self.assertIsNone(completed_close(b, 'MESZ26', '2026-09-01'))

    def test_delayed_entry_is_not_backdated(self):
        b = bars('ZTZ26', [('2026-09-02 08:45+09:00', 102), ('2026-09-03 08:35+09:00', 101), ('2026-09-03 08:50+09:00', 100)])
        e = first_bar(b, 'ZTZ26', '2026-09-02')
        self.assertEqual(e.start_utc.tz_convert('Asia/Seoul').minute, 45)
        clock = e.start_utc.tz_convert('Asia/Seoul')
        x = first_bar(b, 'ZTZ26', next_open_date('2026-09-02', 'ZT', clock), clock)
        self.assertEqual(x.start_utc.tz_convert('Asia/Seoul').minute, 50)

    def test_roll_and_same_contract(self):
        self.assertEqual(contract('MES', pd.Timestamp('2026-09-09')), 'MESU26')
        self.assertEqual(contract('MES', pd.Timestamp('2026-09-10')), 'MESZ26')
        b = bars('MESZ26', [('2026-09-10 08:35+09:00', 6000)])
        self.assertIsNone(first_bar(b, 'MESU26', '2026-09-10'))


class SignalAndCostTests(unittest.TestCase):
    def test_small_last_print_valid_and_no_carry(self):
        m = dict(ticker='FIXTURE', open_time='2026-09-01T00:00:00Z', close_time='2026-09-10T00:00:00Z')
        raw = pd.DataFrame([dict(created_time='2026-09-03T23:30:00Z', trade_id='a', yes_price=.4, count=1),
                            dict(created_time='2026-09-04T23:30:00Z', trade_id='b', yes_price=.4, count=1)])
        d = supplement_prices(raw, m).set_index('date')
        self.assertEqual(d.loc['2026-09-04'].P1, .4)
        self.assertEqual(d.loc['2026-09-05'].P1, .4)  # new trade, unchanged price
        self.assertTrue(pd.isna(d.loc['2026-09-06'].P1))  # same trade, age exactly 24h
        self.assertTrue(d.loc['2026-09-06'].last_repeated)

    def test_votes_missing_expired_future(self):
        day = pd.Timestamp('2026-09-16')
        r = dict(leader='L', follower='F', co_movement=1, llm_sign=-1, mapping_sign=-1)
        meta = {t: dict(open_time='2026-09-01T00:00Z', close_time='2026-09-20T00:00Z') for t in ['L', 'F']}
        p = pd.DataFrame(dict(P1=[.04, .09], last_timestamp=[cutoff(day-pd.Timedelta(days=1)), cutoff(day)]), index=[day-pd.Timedelta(days=1), day])
        panel = {'L': p.copy(), 'F': p.copy()}
        a = relation(r, day, panel, 'nonzero', meta)
        self.assertEqual((a['stat_vote'], a['llm_vote']), (-1, 1))
        panel['L'].loc[day+pd.Timedelta(days=1)] = [.99, cutoff(day+pd.Timedelta(days=1))]
        self.assertEqual(relation(r, day, panel, 'nonzero', meta), a)
        panel['F'].loc[day, 'P1'] = np.nan
        self.assertEqual(relation(r, day, panel, 'nonzero', meta)['status'], 'INPUT_UNAVAILABLE')
        meta['F']['close_time'] = cutoff(day).isoformat()
        self.assertEqual(relation(r, day, panel, 'nonzero', meta)['status'], 'EXPIRED_INELIGIBLE')

    def test_direction_and_one_tick_per_leg(self):
        for asset, tick_value in [('ZT', Decimal('7.8125')), ('MES', Decimal('1.25'))]:
            for direction in [1, -1]:
                z = value(direction, 100, 101, asset)
                self.assertEqual(Decimal(str(z['B_USD']))-Decimal(str(z['C_USD'])), 2*tick_value)
        self.assertEqual(value(-1, 102.05078125, 101.8984375, 'ZT')['C_USD'], 284.0625)
        self.assertEqual(value(1, 101.8984375, 102.05078125, 'ZT')['C_USD'], 284.0625)
        self.assertEqual(value(0, 100, 101, 'ZT')['C_USD'], 0)

    def test_missing_exit_is_not_zero_pnl(self):
        intent = pd.DataFrame([dict(date='2026-09-16', asset='ZT', strategy='S', action='BUY')])
        cover = pd.DataFrame([dict(date='2026-09-16', asset='ZT', contract='ZTZ26', target_session=True,
                                  price_pair_valid=False, reason='EXIT_SAME_CONTRACT_MISSING', entry_time='2026-09-15T23:35Z',
                                  exit_time=None, entry_open=102, exit_open=np.nan)])
        z = price_orders(intent, cover).iloc[0]
        self.assertFalse(z.evaluable)
        self.assertTrue(pd.isna(z.C_USD))


class StatisticsAndCacheTests(unittest.TestCase):
    def test_shared_regression_dates(self):
        x = np.arange(40, dtype=float); y = np.arange(40, dtype=float)
        x[15] = np.nan; y[25] = np.nan
        for lag in range(1, 6):
            a = design(x, y, lag)[0]; b = design(y, x, lag)[0]
            np.testing.assert_array_equal(a, b)
            self.assertFalse(a[15:16+lag].any())

    def test_independent_statsmodels_f_test(self):
        rng = np.random.default_rng(2026)
        x = rng.normal(size=60); y = rng.normal(size=60) + .5*np.roll(x, 1)
        ref = grangercausalitytests(np.column_stack([y, x]), maxlag=[2], verbose=False)[2][0]['ssr_ftest']
        result = fit(x, y, 2, True)
        self.assertAlmostEqual(result['f_stat'], ref[0], places=10)
        self.assertAlmostEqual(result['p_value'], ref[1], places=10)
        self.assertEqual(result['residual_df'], 53)

    def test_planned_family_holm(self):
        np.testing.assert_allclose(holm([.02, .001, .03], 10), [.18, .01, .24])

    def test_actual_frozen_ranks_and_response_validation(self):
        verify_frozen()
        c = pd.read_csv(FROZEN/'CANDIDATE_RANKS.csv'); w = pd.read_csv(FROZEN/'WINDOW_AUDIT.csv')
        r = rank(c, w)
        q = r[r.window.eq('W058') & r.leader.eq('KXRECSSNBER-26') & r.follower.eq('KXFEDDECISION-26SEP-H26')].iloc[0]
        self.assertEqual((q['rank'], q.hybrid_rank, q.selected_S, q.selected_H), (4, 1, False, True))
        self.assertEqual(len(load_responses(c)), 15)
        self.assertEqual(int(r.selected_S.sum()), 3)
        self.assertEqual(int(r.selected_H.sum()), 3)
        self.assertFalse(r.historical_LLM_verified.any())
        self.assertFalse(validate_response({'has_mechanism': True}))
        bad = c.copy(); bad.loc[0, 'leader_title'] += ' CHANGED'
        with self.assertRaises(AssertionError):
            load_responses(bad)


if __name__ == '__main__':
    unittest.main()
