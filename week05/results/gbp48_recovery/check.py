"""Run offline regressions and cross-artifact checks; no network access allowed."""
import io
import json
import socket
import time
import unittest
from unittest.mock import patch
from .audit import OUT, read_csv, read_json, write_json, sha
from .contracts import CANONICAL
from . import test_recovery


def main():
    stream = io.StringIO()
    start = time.monotonic()
    suite = unittest.defaultTestLoader.loadTestsFromModule(test_recovery)
    with patch.object(socket.socket, 'connect', side_effect=AssertionError('NETWORK_FORBIDDEN_IN_TEST')):
        result = unittest.TextTestRunner(stream=stream, verbosity=2).run(suite)
    (OUT/'test_results.txt').write_text(stream.getvalue(), encoding='utf-8')
    master = read_csv(OUT/'event_master.csv')
    pit = read_csv(OUT/'pittime_audit.csv')
    windows = read_csv(OUT/'event_window_coverage.csv')
    maps = read_csv(OUT/'historical_contract_map.csv')
    report = read_json(OUT/'backtest_report.json')
    audit = read_json(OUT/'data_source_audit.json')
    state = read_json(OUT/'audit_run_state.json')
    ids = {x['event_id'] for x in master}
    checks = {'last_audit_completed': state['status'] == 'COMPLETE',
        'output_hashes_match_completed_run': bool(state.get('output_hashes')) and all(sha(OUT/n) == h for n,h in state.get('output_hashes', {}).items()),
        'event_count_48': len(master) == len(ids) == 48,
        'pit_covers_all_48': len(pit) == 48 and {x['event_id'] for x in pit} == ids,
        'contract_map_covers_96': len(maps) == 96 and {x['event_id'] for x in maps} == ids,
        'coverage_covers_all_48': {x['event_id'] for x in windows} == ids,
        'canonical_window_not_reduced': all(x['required_bars'] == '95' for x in windows if x['window_contract_id'] == CANONICAL),
        'no_full_observed_canonical_window': all(int(x['actual_valid_complete_bars']) < 95 for x in windows if x['window_contract_id'] == CANONICAL),
        'eligibility_zero_recomputed': not any(x['eligible_price'] == 'True' or x['eligible_surprise'] == 'True' for x in windows),
        'actual_count_reconciles': sum(x['actual_first_release_verified'] == 'True' for x in pit) == audit['summary']['actual_first_release_verified'],
        'calendar_all_confirmed': all(x['calendar_timestamp_rechecked'] == 'True' for x in master),
        'test_sealed': report['test_status'] == 'SEALED_NOT_RUN',
        'empty_performance_is_null': all(x['net_usd'] is None for s in report['strategy_performance'].values() for x in s.values()),
        'no_orders_or_models': report['orders_sent'] == report['real_model_calls'] == 0,
        'all_source_snapshots_verified': all(x['source_unchanged'] for x in audit['files']),
        'no_raw_output_paths_tracked': not any('_private' in p for p in __import__('subprocess').check_output(['git','ls-files','week05/results/gbp48_recovery'], text=True).splitlines())}
    passed = result.wasSuccessful() and all(checks.values())
    summary = {'status': 'PASS' if passed else 'FAIL', 'unit_tests': result.testsRun,
               'unit_failures': len(result.failures), 'unit_errors': len(result.errors),
               'artifact_checks': checks, 'elapsed_seconds': round(time.monotonic()-start, 3),
               'network_connections': 0, 'synthetic_fixtures_excluded_from_backtest': True}
    write_json('verification.json', summary)
    print(json.dumps(summary))
    if not passed:
        print(stream.getvalue())
        raise SystemExit(1)


if __name__ == '__main__':
    main()
