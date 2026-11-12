"""research_v2: numerical tools, leakage guards, cost parity with the live simulator, isolation from the runner."""
from datetime import date, datetime, timedelta
import ast
import json

import numpy as np
import pytest

from week03.competition.common import KST, ROOT, load_config
from week03.competition.market.features import build
from week03.competition.research import backtest
from week03.competition.research_v2 import baseline, data, evaluate, models, ofi, sim, stats
from week03.competition.strategy.hypotheses import LONG, SHORT
from week03.competition.tests.fakes import bars, instruments


# ---- numerical tools -------------------------------------------------------------------
def test_logit_recovers_a_known_relationship_and_predicts_out_of_sample():
    rng = np.random.default_rng(1)
    x = rng.normal(size=(4000, 3))
    p = 1 / (1 + np.exp(-(0.3 + 1.5 * x[:, 0] - 1.0 * x[:, 1])))
    y = (rng.random(4000) < p).astype(int)
    model = stats.Logit(l2=1.0).fit(x[:3000], y[:3000])
    assert model.coef[0] > 1.0 and model.coef[1] < -0.6 and abs(model.coef[2]) < 0.2
    m = stats.classification(y[3000:], model.predict(x[3000:]))
    assert m['accuracy'] > 0.7 and m['brier'] < m['brier_of_constant_0.5'] and m['balanced_accuracy'] > 0.7


def test_logit_on_pure_noise_has_no_skill():
    rng = np.random.default_rng(2)
    x = rng.normal(size=(3000, 8))
    y = rng.integers(0, 2, 3000)
    model = stats.Logit(l2=100.0).fit(x[:2000], y[:2000])
    m = stats.classification(y[2000:], model.predict(x[2000:]))
    assert 0.44 < m['accuracy'] < 0.56 and abs(m['brier'] - 0.25) < 0.01


def test_classification_metrics_by_hand():
    m = stats.classification([1, 1, 0, 0, 1], [0.9, 0.4, 0.2, 0.6, 0.7])
    assert m['accuracy'] == 0.6 and m['precision_up'] == round(2 / 3, 4) and m['balanced_accuracy'] == round((2 / 3 + 1 / 2) / 2, 4)
    assert m['brier'] == round(float(np.mean([0.01, 0.36, 0.04, 0.36, 0.09])), 5) and m['brier_of_constant_0.5'] == 0.25


def test_walk_forward_never_trains_on_the_test_day_or_later():
    days = [date(2026, 11, d) for d in range(2, 12)]
    splits = stats.walk_forward_days(days, 4)
    assert [test for _, test in splits] == days[4:]
    for train, test in splits:
        assert max(train) < test
    embargoed = stats.walk_forward_days(days, 4, embargo_days=1)
    assert all(max(train) < test - timedelta(days=1) for train, test in embargoed)


def test_purged_kfold_removes_days_next_to_the_validation_block():
    days = [date(2026, 11, d) for d in range(1, 13)]
    for train, validation in stats.purged_kfold_days(days, 4, embargo_days=1):
        assert not set(train) & set(validation)
        for v in validation:
            assert v - timedelta(days=1) not in train and v + timedelta(days=1) not in train
    assert sorted(d for _, v in stats.purged_kfold_days(days, 4) for d in v) == days      # every day is validated once


def test_purge_drops_samples_whose_label_reaches_the_test_period():
    t0 = datetime(2026, 11, 12, 15, 0, tzinfo=KST)
    samples = [{'label_end': t0 - timedelta(minutes=30)}, {'label_end': t0 - timedelta(minutes=5)}, {'label_end': t0 + timedelta(minutes=1)}]
    kept, dropped = stats.purge_overlapping(samples, t0)
    assert len(kept) == 2 and dropped == 1
    kept, dropped = stats.purge_overlapping(samples, t0, embargo=timedelta(minutes=10))
    assert len(kept) == 1 and dropped == 2


def test_day_bootstrap_resamples_whole_days_and_is_reproducible():
    values = {date(2026, 11, d): [float(d), -1.0] for d in range(2, 12)}
    a = stats.day_bootstrap(values, stats.total, reps=500)
    assert a == stats.day_bootstrap(values, stats.total, reps=500) and a[0] < stats.total(list(values.values())) < a[1]
    assert stats.day_bootstrap({date(2026, 11, 2): [1.0]}, stats.total) is None            # one day cannot be bootstrapped


def test_hmm_separates_two_regimes_and_filter_is_causal():
    rng = np.random.default_rng(3)
    calm = rng.normal([-1.0, 0.2], 0.3, size=(150, 2))
    wild = rng.normal([1.0, 0.7], 0.3, size=(150, 2))
    sequence = np.vstack([calm, wild, calm])
    model = stats.GaussianHMM(states=2).fit([sequence])
    wild_state = int(np.argmax(model.mu[:, 1]))
    probabilities = model.filter(sequence)[:, wild_state]
    assert probabilities[:140].mean() < 0.1 and probabilities[160:290].mean() > 0.9
    assert np.allclose(model.filter(sequence[:200])[:, wild_state], probabilities[:200])   # no dependence on later observations


# ---- features, labels, cost parity -----------------------------------------------------
def series():
    return bars(700, start=datetime(2026, 11, 12, 9, 0, tzinfo=KST), seed=9, vol=0.5)


def test_forward_label_uses_only_later_bars_and_respects_gaps():
    rows = build(series())
    i = 420                                                     # 16:00
    label, ret, end = data.forward_label(rows, i, 10, datetime(2026, 11, 12, 17, 55).time())
    assert label == int(rows[i + 10]['close'] > rows[i]['close']) and end == rows[i + 10]['t']
    late = next(k for k, f in enumerate(rows) if f['t'].astimezone(KST).strftime('%H:%M') == '17:50')
    assert data.forward_label(rows, late, 10, datetime(2026, 11, 12, 17, 55).time()) is None     # would end after the flatten
    gapped = rows[:i + 5] + rows[i + 8:]
    assert data.forward_label(gapped, i, 10, datetime(2026, 11, 12, 17, 55).time()) is None


def test_features_and_bvc_are_prefix_invariant():
    full = series()
    rows = build(full)
    bvc = sim.bvc_imbalance(rows)
    er = sim.efficiency_ratio(rows)
    for cut in (300, 555):
        partial = build(full[:cut])
        assert sim.bvc_imbalance(partial)[-1] == bvc[cut - 1] and sim.efficiency_ratio(partial)[-1] == er[cut - 1]
        assert sim.feature_vector(partial[-1], sim.bvc_imbalance(partial)[-1]) == sim.feature_vector(rows[cut - 1], bvc[cut - 1])
    assert len(sim.feature_vector(rows[500], bvc[500])) == len(sim.FEATURES)


def test_model_trades_pay_exactly_the_live_costs():
    cfg = load_config()
    inst = instruments()['MGC']
    start = datetime(2026, 11, 12, 14, 0, tzinfo=KST)
    flat = [{'start': start + timedelta(minutes=i), 'end': start + timedelta(minutes=i + 1), 'open': 4000.0, 'high': 4000.0,
             'low': 4000.0, 'close': 4000.0, 'volume': 20, 'session': None} for i in range(200)]
    rows = build(flat)
    f = dict(rows[70], atr=1.0)
    signal = sim.model_signal('MGC', inst, f, LONG, 'B10', 'test', cfg)
    trades = sim.simulate({start.date(): [(70, signal)]}, rows, inst, cfg, 'MGC', sim.horizon_exit(cfg, 10), [start.date()])[start.date()]
    assert len(trades) == 1 and trades[0]['reason'] == 'MAX_HOLDING' and trades[0]['hold_seconds'] == 600
    assert trades[0]['net_usd'] == pytest.approx(-sim.round_trip_cost(cfg, 'MGC', inst))       # flat market: lose the costs, nothing else
    assert sim.round_trip_cost(cfg, 'MGC', inst) == 9.0
    fill = backtest.Fill(cfg, 'MGC')
    assert trades[0]['fees_usd'] == 2 * fill.fee and trades[0]['spread_cost_usd'] == fill.spread * inst['tick_value']


def test_summary_flags_no_trade_as_h0_not_as_an_improvement():
    days = [date(2026, 11, d) for d in range(2, 10)]
    losing = {d: [{'net_usd': -20.0, 'gross_usd': -11.0, 'direction': LONG}] for d in days}
    idle = sim.summarize({}, days, baseline_by_day=losing)
    assert idle['trades'] == 0 and idle['equals_H0_no_trades'] and not idle['better_than_H1'] and idle['H0_better_than_H1']
    winning = {d: [{'net_usd': 15.0, 'gross_usd': 24.0, 'direction': SHORT}] for d in days}
    good = sim.summarize(winning, days, baseline_by_day=losing)
    assert good['better_than_H0'] and good['better_than_H1'] and good['net_usd'] == 120.0 and good['max_drawdown_usd'] == 0.0


# ---- order flow -------------------------------------------------------------------------
def test_ofi_definition_on_hand_made_quotes():
    t = datetime(2026, 11, 12, 15, 7, tzinfo=KST)
    book = lambda k, bid, bq, ask, aq: {'t': t + timedelta(seconds=k), 'bid': bid, 'ask': ask, 'bid_qty': bq, 'ask_qty': aq,
                                        'bid_depth5': bq, 'ask_depth5': aq}
    books = [book(0, 100.0, 5, 100.2, 4), book(1, 100.0, 8, 100.2, 4),      # bid size +3            -> +3
             book(2, 100.1, 2, 100.2, 4),                                   # bid price up, size 2   -> +2
             book(3, 100.1, 2, 100.2, 1),                                   # ask size -3            -> +3
             book(4, 100.1, 2, 100.1, 6)]                                   # ask price down, size 6 -> -6
    assert [e for _, e in ofi.ofi_events(books)] == [3.0, 2.0, 3.0, -6.0]
    assert ofi.quote_imbalance(books[0]) == pytest.approx(1 / 9)


def test_ofi_is_reported_unavailable_without_a_quote_log(tmp_path):
    capture = tmp_path / 'capture.jsonl'
    capture.write_text(json.dumps({'api': 'chart-minute', 'symbol': 'MGCZ26', 'raw': {}, 'received_at': '2026-11-12T06:07:00+00:00'}) + '\n')
    out = ofi.analyze(capture, {'MGC': instruments()['MGC']})
    assert out['MGC']['ofi_status'] == 'UNAVAILABLE' and 'descriptive_only' not in out['MGC']


# ---- H1 reproduction and isolation ------------------------------------------------------
def test_stored_ledger_comparison_detects_any_difference(tmp_path):
    trade = {'signal_bar_end': 'a', 'entry_time': 'b', 'exit_time': 'c', 'direction': 'LONG', 'entry': 1.0, 'exit': 2.0, 'reason': 'TARGET', 'net_usd': 5.0}
    (tmp_path / 'oos_trades_MGC_H1.jsonl').write_text(json.dumps(trade) + '\n' + json.dumps(trade) + '\n')
    assert baseline.compare_with_stored('MGC', [trade, trade], stored_dir=tmp_path)['status'] == 'IDENTICAL'
    changed = baseline.compare_with_stored('MGC', [trade, {**trade, 'net_usd': 5.5}], stored_dir=tmp_path)
    assert changed['status'] == 'DIFFERENT' and changed['first_difference']['index'] == 1
    assert baseline.compare_with_stored('MGC', [trade], stored_dir=tmp_path)['status'] == 'DIFFERENT'          # a missing trade
    assert baseline.compare_with_stored('XXX', [trade], stored_dir=tmp_path)['status'] == 'STORED_LEDGER_MISSING'


def test_integrity_verdict_detects_restart_and_changed_files():
    before = {'processes': [{'pid': '1', 'parent_pid': '0', 'created': 't0'}], 'static_file_sha256': {'a': 'x'}, 'run_dir': 'r',
              'run_json': {'config_hash': 'h'}, 'run_files': {'signals.jsonl': {'bytes': 10, 'modified': '1'}}}
    same = {**before, 'run_files': {'signals.jsonl': {'bytes': 20, 'modified': '2'}}}
    ok = evaluate.integrity_verdict(before, same)
    assert ok['same_process_and_start_time'] and ok['static_files_unchanged'] and ok['runner_files_still_being_written'] == ['signals.jsonl']
    restarted = {**same, 'processes': [{'pid': '2', 'parent_pid': '0', 'created': 't1'}]}
    assert not evaluate.integrity_verdict(before, restarted)['same_process_and_start_time']
    edited = {**same, 'static_file_sha256': {'a': 'y'}}
    assert not evaluate.integrity_verdict(before, edited)['static_files_unchanged']
    truncated = {**before, 'run_files': {'signals.jsonl': {'bytes': 5, 'modified': '2'}}}
    assert evaluate.integrity_verdict(before, truncated)['append_only_logs_shrunk'] == ['signals.jsonl']


def test_research_v2_imports_no_order_or_network_code():
    """No broker, order machine, runner, NH client or socket code is reachable from research_v2 sources."""
    forbidden = ('execution', 'week04', 'socket', 'urllib', 'requests', 'websockets', 'preflight')
    for path in (ROOT / 'research_v2').glob('*.py'):
        tree = ast.parse(path.read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [(node.module or '')] + [a.name for a in node.names]
            for name in names:
                assert not any(part in forbidden for part in name.split('.')), '%s imports %s' % (path.name, name)


def test_live_config_and_strategy_are_untouched_by_research_v2():
    cfg = load_config()
    assert set(cfg['strategy']) == {'H1', 'H2', 'exit'} and cfg['risk']['max_contracts'] == 1
    assert cfg['risk']['strategy_loss_limit_usd'] == 150 and cfg['window']['flatten'] == '17:55'
    assert models.HORIZONS == (5, 10, 20)
