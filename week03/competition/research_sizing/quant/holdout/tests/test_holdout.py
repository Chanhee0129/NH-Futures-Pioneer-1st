"""Pre-registered holdout test: statistics helpers, causality, session separation, verdict rule, fake-broker replay."""
from datetime import datetime, time
from pathlib import Path
import csv
import json

import pytest

from week03.competition.common import KST, load_config, parse_hm
from week03.competition.research_sizing.quant.holdout import fake_replay
from week03.competition.research_sizing.quant.holdout.study import (ADAPTIVE, ALPHA, SESSIONS, Strength7, average_ranks, holm,
                                                                    session_config, spearman)
from week03.competition.research_sizing.tests.test_sizing import rows_with, sig

HERE = Path(__file__).resolve().parents[1]
RESULTS = HERE / 'results'
LIVE = HERE.parents[2]                          # week03/competition


def read(name):
    return list(csv.DictReader((RESULTS / name).open(encoding='utf-8')))


def test_tie_aware_spearman_and_holm():
    assert average_ranks([3, 1, 3, 2]) == [2.5, 0.0, 2.5, 1.0]
    assert spearman([1, 1, 1, 1], [1, 2, 3, 4]) is None                 # constant size: no correlation, not a spurious one
    assert spearman([1, 2, 3, 4], [10, 20, 30, 40]) == 1.0
    assert spearman([1, 1, 2, 2], [4, 3, 2, 1]) == pytest.approx(-0.8944, abs=1e-4)
    assert holm({'a': 0.01, 'b': 0.04, 'c': 0.03}) == {'a': 0.03, 'c': 0.06, 'b': 0.06}


def test_slope_feature_is_causal():
    rows = rows_with({i: {'ema21': 4000.0 + 0.01 * i * i} for i in range(60, 120)})
    for i in (80, 100, 119):
        item = {'rows': rows, 'i': i, 's': sig(rows, i)[1]}
        cut = {'rows': rows[:i + 1], 'i': i, 's': sig(rows, i)[1]}
        assert Strength7().features(item)['slope'] == Strength7().features(cut)['slope']


def test_holdout_sessions_never_evaluate_the_contest_window():
    contest = load_config()['window']
    c_start, c_end = parse_hm(contest['start']), parse_hm(contest['end'])
    for name, (_, window) in SESSIONS.items():
        cfg = session_config(load_config(), window)
        order = [parse_hm(cfg['window'][k]) for k in ('warmup_from', 'start', 'entry_cutoff', 'flatten', 'end')]
        assert order == sorted(order)
        start, end = parse_hm(window['start']), parse_hm(window['end'])
        assert end <= c_start or start >= c_end, name
    for r in read('holdout_decisions.csv'):
        t = datetime.fromisoformat(r['entry_time']).astimezone(KST).time()
        assert time(9, 0) <= t < time(11, 50) or time(19, 0) <= t < time(21, 50), r['entry_time']


def test_verdicts_follow_the_preregistered_rule():
    rows = read('holdout_policy_comparison.csv')
    primary = {r['policy']: r for r in rows if r['scope'] == 'HOLDOUT_COMBINED' and r['budget_usd'] == '500' and r['policy'] in ADAPTIVE}
    at1000 = {r['policy']: r for r in rows if r['scope'] == 'HOLDOUT_COMBINED' and r['budget_usd'] == '1000' and r['policy'] in ADAPTIVE}
    adjusted = holm({k: float(v['M1_perm_p']) for k, v in primary.items()})
    verdicts = {r['policy']: r for r in read('holdout_verdict.csv')}
    assert set(verdicts) == set(ADAPTIVE)
    for name, r in primary.items():
        ok = (float(r['M1_selection_usd']) > 0 and adjusted[name] < ALPHA and float(r['M2_policy_minus_equal_mean_usd']) > 0
              and float(r['M3_policy_minus_equal_risk_usd']) > 0 and float(at1000[name]['M1_selection_usd']) > 0)
        adverse = float(r['M1_selection_usd']) < 0 and float(r['M1_perm_p']) > 0.95
        assert verdicts[name]['verdict'] == ('SELECTION_VERIFIED' if ok else 'ADVERSE' if adverse else 'NO_EVIDENCE')
        assert float(verdicts[name]['M1_holm_p']) == adjusted[name]
    summary = json.loads((RESULTS / 'holdout_summary.json').read_text(encoding='utf-8'))
    assert summary['preregistration_commit'] == '2e59111'
    expected = 'SELECTION_VERIFIED' if any(v['verdict'] == 'SELECTION_VERIFIED' for v in verdicts.values()) else 'INSUFFICIENT'
    assert summary['overall'] == expected
    go = summary['go_no_go']
    assert go['adaptive_sizing_for_1500_today'] == ('GO' if all(go['conditions'].values()) else 'NO-GO')
    assert go['conditions']['live_runner_supports_per_trade_quantity'] is False


def test_fixed_sizes_carry_no_selection_and_scale_the_1_contract_path():
    rows = {(r['scope'], r['budget_usd'], r['policy']): r for r in read('holdout_policy_comparison.csv')}
    one = rows[('HOLDOUT_COMBINED', '500', 'A_FIXED_1')]
    assert one['spearman_q_vs_1contract_net'] == '' and float(one['M1_selection_usd']) == 0.0
    assert int(one['trades']) == json.loads((RESULTS / 'holdout_summary.json').read_text(encoding='utf-8'))['baseline_1_contract']['HOLDOUT_COMBINED']['trades']
    for n in (2, 3):
        r = rows[('HOLDOUT_COMBINED', '500', 'B_FIXED_%d' % n)]
        assert float(r['M1_selection_usd']) == 0.0 and float(r['mean_q']) == n


def test_fake_broker_replay_of_variable_sizes_reconciles_every_trade(tmp_path):
    summary = json.loads((RESULTS / 'holdout_summary.json').read_text(encoding='utf-8'))['fake_broker_replay']
    assert summary['trades'] > 100 and len(summary['quantities']) > 1
    assert summary['all_quantities_match'] and summary['all_pnl_match'] and summary['all_flat_after_each_trade']
    assert summary['account_after']['positions'] == {} and summary['account_after']['pending'] == 0
    assert summary['account_after']['entries'] == summary['trades']
    trades = [{'root': 'MGC', 'direction': d, 'entry_time': '2026-11-03T%02d:00:00+09:00' % h, 'exit_time': '2026-11-03T%02d:20:00+09:00' % h,
               'entry': e, 'exit': x, 'risk_ticks': 10, 'quantity': q, 'reason': 'TEST'}
              for h, d, e, x, q in ((9, 'LONG', 4000.2, 4001.0, 1), (10, 'SHORT', 4001.0, 3999.5, 4), (11, 'LONG', 3999.6, 3998.6, 2))]
    rows, account = fake_replay.replay(trades, tmp_path)
    assert [r['machine_quantity'] for r in rows] == [1, 4, 2]
    assert [r['machine_gross_usd'] for r in rows] == pytest.approx([8.0, 60.0, -20.0])
    assert all(r['state'] == 'BROKER_RECONCILED_FLAT' for r in rows) and account['positions'] == {} and account['entries'] == 3


def test_live_runner_and_configuration_are_unchanged():
    runner = (LIVE / 'execution' / 'runner.py').read_text(encoding='utf-8')
    assert "machine.open(chosen, config['risk']['max_contracts'])" in runner      # one quantity for every entry: the NO-GO reason
    cfg = load_config()
    assert cfg['risk']['max_contracts'] == 1 and cfg['risk']['max_gross_krw'] == 100_000_000 and cfg['risk']['strategy_loss_limit_usd'] == 150
    for folder in ('execution', 'strategy', 'market', 'review'):
        for path in (LIVE / folder).glob('*.py'):
            assert 'research_sizing' not in path.read_text(encoding='utf-8')
