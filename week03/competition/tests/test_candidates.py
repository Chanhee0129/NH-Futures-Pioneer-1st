"""Research candidates (H1S, H1C, H1SC, H2R), the frequency analysis and the replay harness."""
from datetime import datetime, timedelta
import json

import pytest

from week03.competition.common import KST, ROOT, load_config
from week03.competition.market.features import build
from week03.competition.research import backtest, candidates_eval, frequency
from week03.competition.strategy.candidates import NAMES, CandidateEngine, load_candidates
from week03.competition.strategy.hypotheses import LONG, SHORT, WAIT, HypothesisEngine
from .fakes import bars, config, instruments


def trend(direction=1, seed=21, vol=0.2, drift=0.35):
    flat = bars(260, seed=seed, vol=0.15)
    move = bars(90, seed=seed + 1, vol=vol, drift=drift * direction, price=flat[-1]['close'],
                start=flat[-1]['start'] + timedelta(minutes=1), volume=lambda i: 150 + (i % 7) * 20)
    return flat + move


TREND_START = 275          # bar index after which the synthetic series is clearly trending


def run(series, enabled, after=0):
    engine = CandidateEngine('MGC', instruments()['MGC'], config(), enabled=enabled)
    return [s for f in build(series) for s in engine.on_bar(f) if f['n'] > after]


@pytest.mark.parametrize('name', ['H1S', 'H1C', 'H1SC'])
def test_candidates_fire_in_both_directions(name):
    up = [s for s in run(trend(1), (name,), after=TREND_START) if s['hypothesis'] == name]
    down = [s for s in run(trend(-1), (name,), after=TREND_START) if s['hypothesis'] == name]
    assert up and down, 'expected signals in an up trend and in a down trend'
    assert sum(s['direction'] == LONG for s in up) >= 0.8 * len(up)        # sells are found as readily as buys
    assert sum(s['direction'] == SHORT for s in down) >= 0.8 * len(down)


def test_continuation_reenters_where_first_entry_h1_fires_less():
    series = trend(1)
    h1 = [s for s in run(series, ('H1',), after=TREND_START) if s['hypothesis'] == 'H1']
    h1c = [s for s in run(series, ('H1C',), after=TREND_START) if s['hypothesis'] == 'H1C']
    assert len(h1c) > len(h1)                                             # re-entries inside one persistent trend
    assert {s['variant'] for s in h1c} <= {'pullback_resume', 'momentum_expansion'}
    gaps = [b['features']['bar_end'] for b in h1c]
    assert len(set(gaps)) == len(gaps)                                    # at most one continuation signal per bar


def test_candidate_signals_are_prefix_invariant():
    series = trend(1)
    full = run(series, ('H1S', 'H1C', 'H1SC', 'H2R'))
    cut = 300
    partial = run(series[:cut], ('H1S', 'H1C', 'H1SC', 'H2R'))
    limit = series[cut - 1]['end']
    assert [(s['hypothesis'], s['bar_end'], s['direction']) for s in partial] == \
           [(s['hypothesis'], s['bar_end'], s['direction']) for s in full if s['bar_end'] <= limit]


def test_candidates_reuse_live_stop_target_and_cost_gate():
    cfg = config()
    signals = [s for s in run(trend(1, vol=0.6, drift=0.9), ('H1C',)) if s['decision'] != WAIT]
    assert signals
    for s in signals:
        exit_cfg = cfg['strategy']['exit']
        assert exit_cfg['min_stop_ticks'] <= s['plan']['risk_ticks'] <= exit_cfg['max_stop_ticks']
        assert s['plan']['reward_to_cost'] >= exit_cfg['min_reward_to_cost']
        assert set(s['exit']) == {'trail_after_r', 'trail_atr', 'max_holding_seconds'}


def test_h2r_never_enters_on_the_breakout_bar_and_old_h2_stays_off():
    signals = run(trend(1), ('H2R',))
    assert all(s['hypothesis'] == 'H2R' for s in signals)                 # enabling H2R does not enable the FAIL H2 rule
    for s in signals:
        breakout_end = datetime.fromisoformat(s['reasons'][-1].split('ended ')[1])
        assert s['bar_end'] > breakout_end


def test_live_engine_and_live_config_do_not_know_the_candidates():
    cfg = load_config()
    assert set(cfg['strategy']) == {'H1', 'H2', 'exit'}                   # default.json is unchanged
    live = HypothesisEngine('MGC', instruments()['MGC'], cfg)
    produced = {s['hypothesis'] for f in build(trend(1)) for s in live.on_bar(f)}
    assert produced <= {'H1', 'H2'}
    from week03.competition.execution import runner
    assert runner.HypothesisEngine is HypothesisEngine                    # the live loop still builds the live engine
    assert 'candidates' not in (ROOT / 'execution' / 'runner.py').read_text(encoding='utf-8')
    assert set(NAMES) <= set(load_candidates())


def test_clause_table_counts_sole_blockers():
    rows = [{'a': 1, 'b': 1}, {'a': 1, 'b': 0}, {'a': 0, 'b': 0}, {'a': 1, 'b': 1}]
    for i, r in enumerate(rows):
        r['t'] = datetime(2026, 11, 12, 15, i + 1, tzinfo=KST)
    table, flags = frequency.clause_table(rows, [('d', i) for i in range(4)], ['a > 0', 'b > 0'], {})
    assert flags == [True, False, False, True] and table['all_clauses_pass_pct'] == 50.0
    by = {c['clause']: c for c in table['clauses']}
    assert by['a > 0']['pass_pct'] == 75.0 and by['b > 0']['pass_pct'] == 50.0
    assert by['b > 0']['sole_blocker_bars'] == 1 and by['b > 0']['all_pass_pct_if_removed'] == 75.0
    assert by['a > 0']['sole_blocker_bars'] == 0 and by['b > 0']['sequential_survivors_pct'] == 50.0


def test_promotion_rule_needs_better_total_better_mean_and_positive_net():
    def cell(net, mean, trades, status='INSUFFICIENT'):
        return {'oos': {'net_usd': net, 'mean_net_usd': mean, 'trades': trades}, 'status': status}
    result = {'H1': {'MGC': cell(-200, -5.0, 40)},
              'A': {'MGC': cell(-600, -12.0, 50)},                           # more trades, worse: rejected
              'B': {'MGC': cell(-100, -4.0, 25)},                            # loses less: beats baseline, still not a DEMO candidate
              'C': {'MGC': cell(150, 3.0, 50)},                              # better and positive
              'D': {'MGC': cell(150, 3.0, 50, status='FAIL')}}
    verdict = candidates_eval.compare(result)
    assert verdict['A']['MGC']['more_frequent'] and not verdict['A']['MGC']['beats_baseline_oos']
    assert verdict['B']['MGC']['beats_baseline_oos'] and not verdict['B']['MGC']['demo_candidate_before_execution_test']
    assert verdict['C']['MGC']['demo_candidate_before_execution_test']
    assert not verdict['D']['MGC']['beats_baseline_oos']


def test_walk_forward_uses_only_earlier_days():
    days = [datetime(2026, 11, d).date() for d in range(2, 8)]
    trade = lambda day, net: {'net_usd': net, 'entry_time': day.isoformat() + 'T15:00:00+09:00'}
    good_then_bad = {'h': {'x': 1}, 'e': {}, 'per_day': {d: [trade(d, 10 if i < 3 else -50)] * 2 for i, d in enumerate(days)}}
    bad_then_good = {'h': {'x': 2}, 'e': {}, 'per_day': {d: [trade(d, -10 if i < 3 else 50)] * 2 for i, d in enumerate(days)}}
    forced, gated, choices = candidates_eval.walk_forward([good_then_bad, bad_then_good], days, 3)
    assert choices[0]['params'] == {'x': 1}                                 # day 4 is chosen from days 1-3 only
    assert forced[0]['net_usd'] == -50                                      # ...and then loses out of sample
    assert choices[0]['gate'] == 'TRADE' and len(gated) >= 2
