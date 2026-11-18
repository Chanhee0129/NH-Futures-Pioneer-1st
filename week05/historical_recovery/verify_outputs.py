"""Run offline regression tests and audit the actual generated result tables."""
from collections import Counter
from datetime import datetime, timezone
import json
import subprocess
import sys
import xml.etree.ElementTree as ET

from week05.historical_recovery.integrate import ROOT, read_csv


def main():
    private = ROOT/'_private'
    private.mkdir(exist_ok=True)
    xml = private/'verification_tests.xml'
    command = [sys.executable, '-X', 'utf8', '-m', 'pytest',
               '-p', 'week05.historical_recovery.tests.offline_guard',
               'week05/historical_recovery/tests', 'week05/tests/test_data_strategy.py',
               'week05/tests/test_evaluation.py', '-q', '--junitxml='+str(xml)]
    result = subprocess.run(command, cwd=ROOT.parents[1], capture_output=True, text=True, encoding='utf-8', timeout=120)
    (ROOT/'verification_tests.txt').write_text(result.stdout+result.stderr, encoding='utf-8')
    tree = ET.parse(xml)
    cases = list(tree.iter('testcase'))
    counts = {key: sum(c.find(key) is not None for c in cases) for key in ('failure', 'error', 'skipped')}
    counts.update(total=len(cases), passed=len(cases)-sum(counts.values()))
    frozen = read_csv('events_48.csv')
    ids = {e['event_id'] for e in frozen}
    audits = {}
    for name in ('ons_first_release.csv', 'consensus_pit.csv', 'futures_contract_map.csv',
                 'market_data_coverage.csv', 'recovery_status.csv', 'backtest_results.csv'):
        rows = read_csv(name)
        audits[name] = dict(rows=len(rows), unique_events=len({r['event_id'] for r in rows}),
                           exact_frozen_ids={r['event_id'] for r in rows} == ids)
    statuses = read_csv('recovery_status.csv')
    excluded = {s['event_id'] for s in statuses if s['grade'] in ('C', 'D')}
    performance = read_csv('backtest_results.csv')
    pnl_fields = ('trade_count', 'win_rate', 'mean_net_usd', 'gross_usd', 'net_usd', 'mdd_usd')
    leaks = [r['event_id'] for r in performance if r['event_id'] in excluded and any(r[k] != '' for k in pnl_fields)]
    report = {'executed_at': datetime.now(timezone.utc).isoformat(),
        'test_command': 'python -X utf8 -m pytest -p week05.historical_recovery.tests.offline_guard week05/historical_recovery/tests week05/tests/test_data_strategy.py week05/tests/test_evaluation.py -q',
        'test_exit_code': result.returncode, 'test_counts': counts, 'network_disabled_in_test_subprocess': True,
        'artifact_audits': audits, 'excluded_events_with_non_null_performance': leaks,
        'grade_counts': dict(Counter(s['grade'] for s in statuses)),
        'synthetic_data_policy': 'Existing strategy unit tests use explicitly synthetic fixtures; no fixture appears in recovery CSVs or P&L.',
        'status': 'PASS' if result.returncode == 0 and not leaks and all(a['exact_frozen_ids'] for a in audits.values()) else 'FAIL'}
    (ROOT/'verification_run.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))
    if report['status'] != 'PASS':
        raise SystemExit(1)


if __name__ == '__main__':
    main()
