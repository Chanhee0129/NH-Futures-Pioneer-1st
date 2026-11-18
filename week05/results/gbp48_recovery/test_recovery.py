"""Synthetic regression fixtures; never included in historical results."""
from dataclasses import replace
from datetime import timedelta
import unittest
from unittest.mock import patch

from week05.backtest.costs import Costs
from week05.models import Bar, Candidate, Event, Instrument, Quote
from week05.features import reaction
from .audit import index_intervals, parse_nh, primary_identity
from .contracts import (WINDOWS, CANONICAL, LONDON, KST, cohort_blockers, deduplicate,
                        instant, missing_runs, quarterly_candidate, chronological_split)
from .experiment import (COSTS, STRATEGIES, choose_signal, feature_at_end, paired_experiment,
                         simulate, validate_case, main as experiment_cli)

T = instant('2025-01-15T07:00:00Z')
I = Instrument('6BH25', '6B', .0001, 6.25, 62500)


def fixture():
    rows = []
    for minute in range(-30, 65):
        start = T+timedelta(minutes=minute)
        price = 1.25+(.0001*(minute+1) if minute >= 0 else .0001*(minute % 2))
        receipt = start+timedelta(minutes=1)
        rows.append(Bar(I.symbol, start, price, price+.0001, price-.0001, price, 10,
                        receipt, receipt, 'SYNTHETIC_REGRESSION_ONLY', synthetic=True))
    event = Event('synthetic_cpi', 'CPI', T, None, None, None, 'SYNTHETIC_REGRESSION_ONLY',
                  schedule_available_at=T-timedelta(days=1))
    evidence = {'symbol': I.symbol, 'contract_verified': True, 'pre_event_liquidity_verified': True,
                'expiry_verified': True, 'source_sha256': 'SYNTHETIC_TEST_ONLY', 'selected_at': T-timedelta(days=1)}
    return event, rows, evidence


def case(partition='train'):
    event, rows, evidence = fixture()
    return {'event': event, 'bars': rows, 'instrument': I, 'partition': partition, 'contract_evidence': evidence}


class WindowAndDataTests(unittest.TestCase):
    def test_three_distinct_window_contracts(self):
        self.assertEqual([w.required_bars for w in WINDOWS], [64, 90, 95])
        self.assertEqual(WINDOWS[-1].contract_id, CANONICAL)
        self.assertEqual(WINDOWS[-1].starts(T)[-1], T+timedelta(minutes=64))

    def test_gmt_bst_conversion(self):
        self.assertEqual(T.astimezone(LONDON).hour, 7)
        summer = instant('2025-07-16T06:00:00Z')
        self.assertEqual(summer.astimezone(LONDON).hour, 7)
        self.assertEqual(summer.astimezone(KST).hour, 15)

    def test_future_month_never_becomes_historical_candidate(self):
        result = quarterly_candidate('6B', '2024-11-20T07:00:00Z')
        self.assertEqual(result['symbol'], '6BZ24')
        self.assertFalse(result['active_contract_verified'])
        self.assertFalse(result['expiry_verified'])
        self.assertEqual(quarterly_candidate('6B', '2024-12-18T07:00:00Z')['symbol'], '6BH25')

    def test_unexpired_does_not_prove_active(self):
        c = case()
        c['contract_evidence']['pre_event_liquidity_verified'] = False
        self.assertRaisesRegex(ValueError, 'BLOCKED_CONTRACT', validate_case,
                               c['event'], c['bars'], I, c['contract_evidence'])

    def test_missing_minutes_remain_missing(self):
        event, rows, evidence = fixture()
        self.assertRaisesRegex(ValueError, 'MISSING_BARS', validate_case, event, rows[:-1], I, evidence)
        self.assertEqual(missing_runs([T, T+timedelta(minutes=1), T+timedelta(minutes=3)]),
            [{'start': T.isoformat(), 'end_exclusive': (T+timedelta(minutes=2)).isoformat(), 'minutes': 2},
             {'start': (T+timedelta(minutes=3)).isoformat(), 'end_exclusive': (T+timedelta(minutes=4)).isoformat(), 'minutes': 1}])

    def test_duplicate_conflict_fails_closed(self):
        row = {'symbol': I.symbol, 'start': T.isoformat(), 'downloaded_at': (T+timedelta(days=5)).isoformat(),
               'open': 1.25, 'high': 1.251, 'low': 1.249, 'close': 1.25, 'volume': 1}
        clean, stats = deduplicate([row, row])
        self.assertEqual(len(clean), 1)
        self.assertEqual(stats[I.symbol]['duplicate_observations'], 1)
        clean, stats = deduplicate([row, dict(row, close=1.2501)])
        self.assertEqual(clean, {})
        self.assertEqual(stats[I.symbol]['conflicting_closed_timestamps'], 1)

    def test_download_time_is_not_backdated(self):
        row = {'symbol': I.symbol, 'start': T.isoformat(), 'downloaded_at': (T+timedelta(days=500)).isoformat(),
               'open': 1.25, 'high': 1.251, 'low': 1.249, 'close': 1.25, 'volume': 1}
        clean, _ = deduplicate([row])
        result = next(iter(clean.values()))
        self.assertIsNone(result['market_available_at'])
        self.assertEqual(result['available_at'], row['downloaded_at'])

    def test_nonpositive_and_unfinished_bars_excluded(self):
        base = {'symbol': I.symbol, 'start': T.isoformat(), 'downloaded_at': T.isoformat(),
                'open': 1.25, 'high': 1.251, 'low': 1.249, 'close': 1.25, 'volume': 1}
        self.assertEqual(deduplicate([base])[0], {})
        for price in (0, -1, float('nan')):
            self.assertEqual(deduplicate([dict(base, close=price, downloaded_at=(T+timedelta(minutes=1)).isoformat())])[0], {})

    def test_response_period_is_derived_from_rows(self):
        call = {'id': 1, 'path': '/trade/v1/overseas/chart-minute', 'received_at': '2026-11-18T00:00:00Z',
            'http_status': 200, 'request': {'sym': '6BZ26', 'dcnt': '1', 'cidx_yn': '0', 'inq_strt_dt': '20240101',
                'inq_ed_dt': '20240101', 'strt_tm': '000000', 'ed_tm': '235959'},
            'response': {'sym': '6BZ26', 'Occurs1': [{'occurs1_ref_dt': '20261117', 'occurs1_exch_tm': '160000',
                'occurs1_open_pric': '1.25', 'occurs1_high_pric': '1.25', 'occurs1_low_pric': '1.25',
                'occurs1_close_pric': '1.25', 'occurs1_cum_trd_qty': '10'}]}}
        bars, audit = parse_nh([call], 'SYNTHETIC')
        self.assertEqual(bars[0]['start'], '2026-11-17T07:00:00+00:00')
        self.assertEqual(audit[0]['rows_inside_requested_interval'], 0)
        self.assertEqual(audit[0]['response_outside_requested_interval'], 1)

    def test_continuous_and_wrong_response_symbol_excluded(self):
        call = {'id': 1, 'path': '/trade/v1/overseas/chart-minute', 'received_at': T.isoformat(),
                'request': {'sym': '6BH25', 'dcnt': '1', 'cidx_yn': '1'}, 'response': {'sym': 'MGCZ26'}}
        bars, audit = parse_nh([call], 'SYNTHETIC')
        self.assertEqual(bars, [])
        self.assertFalse(audit[0]['response_symbol_matches'])


class PointInTimeTests(unittest.TestCase):
    def test_cpi_edition_sheet_rename_preserves_metric_identity(self):
        for sheet in ('Table 28', 'Table 21'):
            values = {f'{sheet}!B8':'D7G7', f'{sheet}!B4':'Percentage change over 12 months',
                      f'{sheet}!Q6':'2025',f'{sheet}!Q7':'May'}
            self.assertEqual(primary_identity(values,sheet,'Q','8','CPI','2025-05'), (True,True))
            values[f'{sheet}!B8'] = 'CZBH'  # RPI is not CPI headline, even if numeric values coincide.
            self.assertFalse(primary_identity(values,sheet,'Q','8','CPI','2025-05')[0])

    def test_cpi_full_month_label_is_not_a_different_period(self):
        values = {'Table 21!B8':'D7G7','Table 21!B4':'Percentage change over 12 months',
                  'Table 21!Q6':'2026','Table 21!Q7':'June'}
        self.assertEqual(primary_identity(values,'Table 21','Q','8','CPI','2026-06'), (True,True))
        self.assertFalse(primary_identity(values,'Table 21','Q','8','CPI','2026-07')[1])

    def test_price_only_does_not_require_actual_or_consensus(self):
        event, rows, evidence = fixture()
        self.assertIsNone(event.actual)
        self.assertIsNone(event.consensus)
        self.assertEqual(len(validate_case(event, rows, I, evidence)), 95)

    def test_future_receipt_excludes_price(self):
        event, rows, evidence = fixture()
        rows = [replace(b, received_at=T+timedelta(days=1), available_at=T+timedelta(days=1)) for b in rows]
        self.assertRaisesRegex(ValueError, 'BLOCKED_PIT_INITIAL_FEATURES', validate_case, event, rows, I, evidence)

    def test_schedule_download_cannot_be_used_as_historical_schedule(self):
        event, rows, evidence = fixture()
        event = replace(event, schedule_available_at=T+timedelta(days=1))
        self.assertRaisesRegex(ValueError, 'BLOCKED_PIT_SCHEDULE', validate_case, event, rows, I, evidence)

    def test_first_actual_and_consensus_are_independent_gates(self):
        args = dict(present=95, expected=95, contract_verified=True, label_verified=True,
                    schedule_available_at=T-timedelta(days=1), decision_time=T+timedelta(minutes=3, milliseconds=1),
                    feature_available_at=T+timedelta(minutes=3), event_time=T)
        price, surprise, _, failures = cohort_blockers(**args)
        self.assertTrue(price)
        self.assertFalse(surprise)
        self.assertIn('BLOCKED_CONSENSUS', failures)
        args.update(first_actual_verified=True, actual_available_at=T+timedelta(seconds=1),
                    consensus_verified=True, consensus_available_at=T-timedelta(seconds=1))
        self.assertTrue(cohort_blockers(**args)[1])
        args['consensus_available_at'] = T
        self.assertFalse(cohort_blockers(**args)[1])

    def test_archive_superseded_date_is_not_publication_date(self):
        source = '<tr><td><a href="/file?uri=/x/previous/v2/a.xlsx">x</a></td><td>18 December 2024 07:00</td></tr>'
        source += '<tr><td><a href="/file?uri=/x/previous/v1/a.xlsx">x</a></td><td>20 November 2024 07:00</td></tr>'
        start, end = index_intervals(source)['/file?uri=/x/previous/v2/a.xlsx']
        self.assertEqual(start, instant('2024-11-20T07:00:00Z'))
        self.assertEqual(end, instant('2024-12-18T07:00:00Z'))

    def test_feature_formula_matches_existing_week05(self):
        event, rows, _ = fixture()
        f = feature_at_end(event, rows, 7)
        original = reaction(rows, event, I.symbol, f.decision_time)
        self.assertEqual(f, original)

    def test_feature_waits_for_receipt(self):
        event, rows, _ = fixture()
        delayed = T+timedelta(minutes=6, seconds=30)
        rows = [replace(b, received_at=delayed, available_at=delayed) if b.start == T+timedelta(minutes=4) else b for b in rows]
        f = feature_at_end(event, rows, 5)
        self.assertGreater(f.decision_time, delayed)
        self.assertEqual(f.current, next(b.close for b in rows if b.start == T+timedelta(minutes=4)))

    def test_same_day_is_never_split(self):
        events = [{'event_id': str(i), 'release_datetime_utc': (T+timedelta(days=i//2, minutes=i % 2)).isoformat()} for i in range(12)]
        split = chronological_split(events)
        for i in range(0, 12, 2):
            self.assertEqual(split[str(i)], split[str(i+1)])


class ExecutionTests(unittest.TestCase):
    def test_incomplete_audit_cannot_reuse_stale_success(self):
        with patch('week05.results.gbp48_recovery.experiment.read_json', return_value={'status':'RUNNING'}):
            self.assertRaisesRegex(ValueError, 'AUDIT_NOT_COMPLETE', experiment_cli)

    def test_modified_audit_output_cannot_enter_replay(self):
        with patch('week05.results.gbp48_recovery.experiment.read_json',
                   return_value={'status':'COMPLETE','output_hashes':{'event_master.csv':'invalid'}}):
            self.assertRaisesRegex(ValueError, 'AUDIT_OUTPUT_HASH_CHANGED', experiment_cli)

    def test_no_signal_close_fill(self):
        event, rows, _ = fixture()
        c = choose_signal('price_trend', event, rows, I)
        trade = simulate(c, rows, I, COSTS['zero'])
        self.assertEqual(instant(trade['entry_time']), T+timedelta(minutes=4))
        self.assertGreater(instant(trade['entry_time']), c.signal_time)
        self.assertNotEqual(trade['entry_price'], next(b.close for b in rows if b.start == T+timedelta(minutes=2)))

    def test_stop_first_when_ohlc_hits_both(self):
        event, rows, _ = fixture()
        signal = choose_signal('price_trend', event, rows, I)
        rows = [replace(b, high=1.26, low=1.24) if b.start == T+timedelta(minutes=4) else b for b in rows]
        trade = simulate(signal, rows, I, COSTS['zero'])
        self.assertEqual(trade['exit_reason'], 'STOP_FIRST_AMBIGUOUS')
        self.assertLess(trade['net_usd'], 0)

    def test_short_stop_gap_uses_adverse_open(self):
        event, rows, _ = fixture()
        signal = choose_signal('price_reversal', event, rows, I)
        rows = [replace(b, open=1.27, high=1.271, low=1.269, close=1.27) if b.start == T+timedelta(minutes=5) else b for b in rows]
        trade = simulate(signal, rows, I, COSTS['zero'])
        self.assertEqual(trade['exit_price'], 1.27)

    def test_structure_exit_waits_until_receipt(self):
        _, rows, _ = fixture()
        signal = Candidate('continuation', 'LONG', T+timedelta(minutes=3, milliseconds=1), 1000, 1000, 15, 1.26)
        delayed = T+timedelta(minutes=6, seconds=30)
        rows = [replace(b, received_at=delayed, available_at=delayed) if b.start == T+timedelta(minutes=4) else b for b in rows]
        trade = simulate(signal, rows, I, COSTS['zero'])
        self.assertEqual(instant(trade['exit_time']), T+timedelta(minutes=7))

    def test_stale_crossed_and_future_quotes_fail(self):
        event, rows, _ = fixture()
        signal = choose_signal('price_trend', event, rows, I)
        entry = T+timedelta(minutes=4)
        quotes = [Quote(I.symbol, 1.25, 1.2502, entry-timedelta(seconds=4), entry),
                  Quote(I.symbol, 1.251, 1.25, entry, entry),
                  Quote(I.symbol, 1.25, 1.2502, entry+timedelta(seconds=1), entry)]
        for quote in quotes:
            self.assertRaisesRegex(ValueError, 'STALE_OR_INVALID_QUOTE', simulate, signal, rows, I, COSTS['base'], entry_quote=quote)

    def test_real_quote_does_not_double_charge_spread(self):
        quote = Quote(I.symbol, 1.25, 1.2502, T, T)
        self.assertAlmostEqual(COSTS['base'].fill(1.2501, 'LONG', I, quote), 1.2503)

    def test_all_cost_components_scale(self):
        self.assertEqual([c.round_trip(I) for c in COSTS.values()], [0, 27, 54, 108])
        micro = Instrument()
        self.assertEqual([c.round_trip(micro) for c in COSTS.values()], [0, 4.5, 9, 18])

    def test_zero_cost_does_not_imply_zero_real_spread(self):
        quote = Quote(I.symbol, 1.25, 1.2502, T, T)
        self.assertEqual(COSTS['zero'].fill(1.2501, 'LONG', I, quote), 1.2502)

    def test_sealed_test_never_accesses_price_rows(self):
        c = case('sealed_test')
        c['bars'] = None
        result = paired_experiment([c])
        self.assertEqual(result['accepted'], [])
        self.assertEqual(result['sealed_test_event_ids'], ['synthetic_cpi'])

    def test_equal_cohort_and_synthetic_never_counted_as_real(self):
        result = paired_experiment([case()])
        self.assertEqual(len(result['accepted']), 1)
        self.assertEqual(result['real_event_count'], 0)
        self.assertEqual({len(rows) for group in result['results'].values() for rows in group.values()}, {1})

    def test_any_strategy_failure_excludes_entire_paired_event(self):
        with patch('week05.results.gbp48_recovery.experiment.simulate', side_effect=ValueError('OUTCOME_WINDOW_GAP')):
            result = paired_experiment([case()])
        self.assertEqual(len(result['excluded']), 1)
        self.assertEqual({len(rows) for group in result['results'].values() for rows in group.values()}, {0})

    def test_zero_eligible_events_are_not_zero_return_performance(self):
        result = paired_experiment([])
        self.assertEqual(result['real_event_count'], 0)
        self.assertEqual(result['accepted'], [])
        self.assertEqual(result['results']['no_trade']['zero'], [])


if __name__ == '__main__':
    unittest.main()
