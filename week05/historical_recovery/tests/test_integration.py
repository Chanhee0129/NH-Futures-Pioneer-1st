"""Gate metadata fixtures only; never a substitute for historical market data."""
from copy import deepcopy
import hashlib
import json
from unittest.mock import patch

import pytest

from week05.historical_recovery.integrate import ROOT, assess, read_csv, select_consensus, timestamp
from week05.historical_recovery.run_backtest import evaluate_one


def metadata_fixture():
    event = dict(event_id='UNIT_TEST_ONLY', event_type='CPI', release_time_utc='2025-01-15T07:00:00+00:00')
    actual = [dict(metric=m, actual_value='1.0', first_release_verified='True') for m in ('CPI_HEADLINE_YOY', 'CPI_CORE_YOY')]
    consensus = [dict(metric='CPI_HEADLINE_YOY', consensus_value='1.0', source='UNIT_TEST_PROVIDER',
        pre_release_verified='True', published_at='2025-01-14T08:00:00+00:00', verification_status='VERIFIED_PRE_RELEASE', final_snapshot_verified=True)]
    market = [dict(product='6B', observed_contract='6BH25', contract_verified='True', full_90min='True',
        full_95min='True', timestamp_verified='True', quotes_verified='True', receipt_latency_verified='True',
        coverage_pct='100', invalid_ohlc='0')]
    return event, actual, consensus, market


def test_frozen_universe_and_dst():
    rows = read_csv('events_48.csv')
    assert len(rows) == len({r['event_id'] for r in rows}) == 48
    assert sum(r['event_type'] == 'CPI' for r in rows) == 24
    assert {timestamp(r['release_time_utc']).isoformat() for r in rows} == {timestamp(r['release_time_kst']).isoformat() for r in rows}
    assert {r['release_time_kst'][11:13] for r in rows} == {'15', '16'}


def test_all_original_ons_hashes_match():
    manifest = json.loads((ROOT/'input_manifest.json').read_text(encoding='utf-8'))
    assert len(manifest['ons_cached']) == 48
    for r in manifest['ons_cached']:
        assert hashlib.sha256((ROOT/r['file']).read_bytes()).hexdigest() == r['sha256']


def test_a_requires_actual_consensus_prices_quotes_and_receipts():
    assert assess(*metadata_fixture())['grade'] == 'A'


def test_missing_quote_is_b_only_if_other_evidence_passes():
    data = metadata_fixture()
    data[3][0]['quotes_verified'] = False
    assert assess(*data)['grade'] == 'B'
    data[3][0]['contract_verified'] = False
    assert assess(*data)['grade'] == 'C'


def test_current_edition_is_not_first_vintage():
    data = metadata_fixture()
    data[1][0]['first_release_verified'] = False
    assert assess(*data)['grade'] == 'C'


def test_dated_poll_is_not_automatically_the_final_pre_release_snapshot():
    data = metadata_fixture()
    data[2][0]['final_snapshot_verified'] = False
    assert assess(*data)['grade'] == 'B'


@pytest.mark.parametrize('publication', ['2025-01-15T07:00:00+00:00', '2025-01-15T07:01:00+00:00', '2025-01-14'])
def test_consensus_must_be_strictly_before_release_and_have_timezone(publication):
    event, _, rows, _ = metadata_fixture()
    rows[0]['published_at'] = publication
    assert select_consensus(event, rows)[0] is None


@pytest.mark.parametrize('kind', ['TEFORECAST', 'OWN_FORECAST', 'AMBIGUOUS', 'CONSENSUS_OR_FORECAST_UNSPECIFIED'])
def test_forecast_not_masquerading_as_consensus(kind):
    event, _, rows, _ = metadata_fixture()
    rows[0]['forecast_kind'] = kind
    assert select_consensus(event, rows)[0] is None


def test_conflicting_survey_values_are_not_averaged():
    event, _, rows, _ = metadata_fixture()
    other = deepcopy(rows[0]); other.update(source='ANOTHER_TEST_PROVIDER', consensus_value='2.0')
    selected, reason = select_consensus(event, rows+[other])
    assert selected is None and reason.startswith('CONFLICTING')


def test_published_expectation_requires_a_consensus_definition():
    event, _, rows, _ = metadata_fixture()
    rows[0]['consensus_definition_verified'] = False
    assert select_consensus(event, rows)[0] is None


def test_post_release_edit_cannot_rely_on_a_stale_verified_flag():
    event, _, rows, _ = metadata_fixture()
    rows[0]['modified_at'] = '2025-01-15T07:01:00+00:00'
    assert select_consensus(event, rows)[0] is None


@pytest.mark.parametrize('value', ['nan', 'inf', '-inf'])
def test_nonfinite_consensus_is_rejected(value):
    event, _, rows, _ = metadata_fixture()
    rows[0]['consensus_value'] = value
    assert select_consensus(event, rows)[0] is None


def test_zero_consensus_is_valid_numeric_data():
    event, _, rows, _ = metadata_fixture()
    rows[0]['consensus_value'] = '0'
    assert select_consensus(event, rows)[0]['consensus_value'] == '0'


@pytest.mark.parametrize('grade', ['C', 'D'])
def test_excluded_events_cannot_reach_strategy_or_become_zero_pnl(grade):
    with patch('week05.historical_recovery.run_backtest.replay') as strategy:
        result = evaluate_one(dict(grade=grade, missing_reasons='TEST_MISSING_DATA'), None, [], None, 'B2')
        strategy.assert_not_called()
        assert result['result'] is None


def test_naive_timestamp_rejected():
    with pytest.raises(ValueError, match='NAIVE'):
        timestamp('2025-01-15T07:00:00')


def test_publisher_seven_digit_zero_padding_is_parsed_without_time_loss():
    assert timestamp('2026-02-17T11:44:47.3280000Z') == timestamp('2026-02-17T11:44:47.328000+00:00')
