"""Features, factor DSL, hypotheses and the backtest fill model (no network)."""
from datetime import datetime, timedelta
import math

import pytest

from week03.competition.common import KST, load_config, phase, window
from week03.competition.market import bars as bars_mod
from week03.competition.market.features import FeatureBuilder, build
from week03.competition.research import backtest
from week03.competition.research.factors import Factor, FactorError
from week03.competition.strategy.hypotheses import HypothesisEngine, apply_event, exit_levels, select, trail, LONG, SHORT, WAIT
from .fakes import bars, config, instruments, signal


# ---- features -------------------------------------------------------------------------
def test_feature_rows_are_prefix_invariant():
    """A row never changes when later bars arrive (no lookahead in any indicator)."""
    series = bars(400, seed=3)
    full = build(series)
    for cut in (80, 200, 333):
        partial = build(series[:cut])
        assert partial[-1] == full[cut - 1]


def test_indicators_match_reference_values():
    series = bars(300, seed=5, vol=0.4)
    rows = build(series)
    closes = [b['close'] for b in series]
    ema = closes[0]
    for c in closes[1:]:
        ema += 2 / 10 * (c - ema)
    assert rows[-1]['ema9'] == pytest.approx(ema)
    assert rows[-1]['ret5'] == pytest.approx(math.log(closes[-1] / closes[-6]))
    assert rows[-1]['hh30'] == max(b['high'] for b in series[-31:-1])       # excludes the current bar
    assert rows[-1]['ll15'] == min(b['low'] for b in series[-16:-1])
    assert 0 <= rows[-1]['rsi'] <= 100 and rows[-1]['atr'] > 0
    assert rows[-1]['ready'] is True and rows[30]['ready'] is False


def test_volume_quantile_uses_only_earlier_sessions():
    day = lambda d: bars(600, start=datetime(2026, 11, d, 9, 0, tzinfo=KST), seed=d, volume=lambda i: 10)
    series = [b for d in (2, 3, 4, 5, 6, 9) for b in day(d)]
    spike = dict(series[-1], volume=500)
    rows = build(series[:-1] + [spike])
    assert rows[-1]['vol_basis'] == 'same_minute_prior_sessions' and rows[-1]['vol_q'] == 1.0
    # the spike itself must not be inside its own reference distribution
    assert build(series)[-1]['vol_q'] == 1.0 and build(series)[-1]['volume'] == 10


def test_gap_marks_window_not_contiguous():
    series = bars(200, seed=2)
    late = bars(5, start=series[-1]['start'] + timedelta(minutes=90), seed=4, price=series[-1]['close'])
    rows = build(series + late)
    assert rows[199]['contiguous'] and not rows[-1]['contiguous'] and not rows[-1]['ready']


def test_unfinished_and_future_bars_are_rejected():
    start = datetime(2026, 11, 12, 15, 30, tzinfo=KST)
    raw = lambda t, c: {'occurs1_ref_dt': t.strftime('%Y%m%d'), 'occurs1_exch_tm': t.strftime('%H%M%S'), 'occurs1_open_pric': c,
                        'occurs1_high_pric': c, 'occurs1_low_pric': c, 'occurs1_close_pric': c, 'occurs1_cum_trd_qty': '5'}
    body = {'sym': 'MGCZ26', 'exch_cd': 'FCME', 'nrec': '2', 'Occurs1': [raw(start + timedelta(minutes=1), '4001'), raw(start, '4000')]}
    got, counts = bars_mod.parse_body(body, 'MGCZ26', 'FCME', start + timedelta(minutes=1, seconds=30))
    assert [b['close'] for b in got] == [4000.0] and counts['in_progress'] == 1          # the forming bar is never used
    with pytest.raises(ValueError, match='FUTURE_BAR'):
        bars_mod.parse_body(body, 'MGCZ26', 'FCME', start + timedelta(seconds=20))
    with pytest.raises(ValueError, match='CHART_IDENTITY'):
        bars_mod.parse_body({**body, 'sym': 'MCLF27'}, 'MGCZ26', 'FCME', start + timedelta(minutes=3))


def test_closed_bar_revision_is_an_error():
    series = bars(5)
    changed = [dict(series[2], close=series[2]['close'] + 1, high=series[2]['high'] + 1)]
    with pytest.raises(ValueError, match='CLOSED_BAR_REVISION'):
        bars_mod.merge(series, changed)
    merged, added = bars_mod.merge(series[:3], series)
    assert len(merged) == 5 and len(added) == 2


# ---- factor DSL -----------------------------------------------------------------------
def test_factor_dsl_evaluates_and_treats_missing_as_unknown():
    f = Factor('ema9 > ema21 and vol_q >= vol_min and abs(ret5) < 1')
    assert f({'ema9': 2, 'ema21': 1, 'vol_q': .8, 'ret5': .01}, {'vol_min': .5}) is True
    assert f({'ema9': 0, 'ema21': 1, 'vol_q': .8, 'ret5': .01}, {'vol_min': .5}) is False
    assert f({'ema9': 2, 'ema21': 1, 'vol_q': None, 'ret5': .01}, {'vol_min': .5}) is None       # unknown is never True


@pytest.mark.parametrize('text', ['__import__("os").system("x")', 'a.b > 1', 'a[0] > 1', 'open("x")', 'lambda: 1', '"s" > 1', 'a if b else c'])
def test_factor_dsl_rejects_everything_but_arithmetic(text):
    with pytest.raises(FactorError):
        Factor(text)


def test_factor_dsl_undefined_name_is_an_error_not_false():
    with pytest.raises(FactorError):
        Factor('missing > 1')({'x': 1})


# ---- hypotheses -----------------------------------------------------------------------
def trend_series():
    flat = bars(260, seed=11, vol=0.15)
    up = bars(60, seed=12, vol=0.15, drift=0.45, price=flat[-1]['close'], start=flat[-1]['start'] + timedelta(minutes=1),
              volume=lambda i: 200)
    return flat + up


def run_engine(series, **kw):
    cfg = config()
    engine = HypothesisEngine('MGC', instruments()['MGC'], cfg, **kw)
    out = []
    for f in build(series):
        out += engine.on_bar(f)
    return out, cfg


def test_h1_fires_once_on_trend_alignment_and_not_every_bar():
    signals, cfg = run_engine(trend_series(), enabled=('H1',))
    longs = [s for s in signals if s['hypothesis'] == 'H1' and s['direction'] == LONG]
    assert longs and len(longs) <= 6                                     # transitions only, not one per bar
    s = longs[0]
    assert s['plan']['risk_ticks'] >= cfg['strategy']['exit']['min_stop_ticks']
    assert s['plan']['target_ticks'] == round(cfg['strategy']['exit']['target_r'] * s['plan']['risk_ticks'])
    assert s['features']['ema9'] > s['features']['ema21'] and s['features']['close'] > s['features']['vwap']


def test_h2_never_enters_on_the_breakout_bar():
    signals, cfg = run_engine(trend_series(), enabled=('H2',))
    assert signals, 'expected at least one breakout follow-through in a strong synthetic trend'
    rows = {f['t']: f for f in build(trend_series())}
    for s in signals:
        assert s['variant'] in ('pullback_retest', 'continuation')
        breakout_end = datetime.fromisoformat(s['reasons'][-1].split('ended ')[1])
        assert s['bar_end'] > breakout_end                               # entry bar is strictly later than the breakout bar


def test_engine_signals_are_prefix_invariant():
    series = trend_series()
    full, _ = run_engine(series)
    cut = 290
    partial, _ = run_engine(series[:cut])
    limit = series[cut - 1]['end']
    assert [s['signal_id'] for s in partial] == [s['signal_id'] for s in full if s['bar_end'] <= limit]


def test_cost_gate_turns_small_targets_into_wait():
    cfg = config()
    cfg['strategy']['exit']['min_reward_to_cost'] = 50
    engine = HypothesisEngine('MGC', instruments()['MGC'], cfg, enabled=('H1',))
    signals = [s for f in build(trend_series()) for s in engine.on_bar(f)]
    assert signals and all(s['decision'] == WAIT and s['wait_reason'] == 'REWARD_BELOW_COST_MULTIPLE' for s in signals)


def test_h3_only_reweights_on_verified_event():
    s = signal()
    assert apply_event(s, {'status': 'EVENT_UNVERIFIED', 'modifier': None})['weight'] == 1.0
    assert apply_event(s, {'status': 'EVENT_API_UNAVAILABLE', 'modifier': {'direction': 'SHORT', 'strength': 1}})['decision'] == LONG
    up = apply_event(s, {'status': 'EVENT_VERIFIED', 'modifier': {'direction': 'LONG', 'strength': .5, 'evidence_id': 'e1'}})
    assert up['weight'] == 1.5 and up['event'] == 'EVENT_VERIFIED_SUPPORT'
    down = apply_event(s, {'status': 'EVENT_VERIFIED', 'modifier': {'direction': 'SHORT', 'strength': .8, 'evidence_id': 'e1'}})
    assert down['decision'] == WAIT and down['wait_reason'] == 'H3_VERIFIED_EVENT_CONTRADICTS'


def test_selection_respects_edge_status_and_single_instrument():
    cfg = config()
    a, b = signal(), {**signal(), 'signal_id': 'MCL-1', 'root': 'MCL', 'symbol': 'MCLF27'}
    cells = {'MGC:H1': {'status': 'FAIL', 'score': -9}, 'MCL:H1': {'status': 'INSUFFICIENT', 'score': -3}}
    chosen, rejected = select([a, b], cells, 'EXPERIMENTAL_DEMO', cfg['universe'])
    assert chosen['root'] == 'MCL' and rejected[0]['reason'] == 'EDGE_FAIL_NOT_TRADABLE_IN_EXPERIMENTAL_DEMO'
    chosen, rejected = select([a, b], cells, 'VERIFIED_ONLY', cfg['universe'])
    assert chosen is None and len(rejected) == 2
    cells = {'MGC:H1': {'status': 'VERIFIED', 'score': 2}, 'MCL:H1': {'status': 'VERIFIED', 'score': 2}}
    chosen, rejected = select([b, a], cells, 'VERIFIED_ONLY', cfg['universe'])
    assert chosen['root'] == 'MGC' and 'LOWER_RANK' in rejected[0]['reason']          # primary wins a tie; only one is traded


def test_exit_levels_on_tick_grid_and_trailing_only_ratchets():
    s = signal(risk_ticks=10, target_ticks=15)
    levels = exit_levels(s, 4000.23, 0.1)
    assert levels['stop'] == 3999.2 and levels['target'] == 4001.7
    exit_cfg = config()['strategy']['exit']
    f = {'close': 4000.5, 'atr': 0.5}
    assert trail(levels, LONG, f, exit_cfg, 4000.2, 0.1) == levels                     # below trail_after_r: unchanged
    moved = trail(levels, LONG, {'close': 4002.0, 'atr': 0.5}, exit_cfg, 4000.2, 0.1)
    assert moved['stop'] == 4001.0 and moved['trailing']
    assert trail(moved, LONG, {'close': 4001.6, 'atr': 0.5}, exit_cfg, 4000.2, 0.1)['stop'] == 4001.0    # never loosens


# ---- windows and config ---------------------------------------------------------------
def test_window_is_15_00_to_18_00_kst_not_the_week04_window():
    cfg = load_config()
    assert cfg['window'] == {'warmup_from': '13:30', 'start': '15:00', 'entry_cutoff': '17:50', 'flatten': '17:55', 'end': '18:00'}
    at = lambda h, m: datetime(2026, 11, 13, h, m, tzinfo=KST)
    assert [phase(cfg, at(*x)) for x in ((14, 59), (15, 0), (17, 49), (17, 50), (17, 55), (18, 0))] == [
        'PRE_WINDOW', 'ENTRY_ALLOWED', 'ENTRY_ALLOWED', 'NO_NEW_ENTRY', 'FLATTEN', 'CLOSED']


def test_config_rejects_unlimited_loss_and_other_roots(tmp_path):
    import json
    cfg = load_config()
    for mutate in (lambda c: c['risk'].update(strategy_loss_limit_usd=0), lambda c: c['universe'].update(HTI={}),
                   lambda c: c['risk'].update(max_contracts=5), lambda c: c['window'].update(flatten='17:40')):
        bad = json.loads(json.dumps(cfg))
        mutate(bad)
        p = tmp_path / 'c.json'
        p.write_text(json.dumps(bad))
        with pytest.raises(ValueError):
            load_config(p)


# ---- backtest fill model --------------------------------------------------------------
def flat_rows(n=300, price=4000.0, start=None):
    start = start or datetime(2026, 11, 12, 14, 0, tzinfo=KST)
    series = [{'start': start + timedelta(minutes=i), 'end': start + timedelta(minutes=i + 1), 'open': price, 'high': price,
               'low': price, 'close': price, 'volume': 20, 'session': None} for i in range(n)]
    return build(series)


def sig_at(rows, i, direction=LONG, risk=10, target=15):
    s = signal(direction, rows[i]['close'], risk, target)
    return i, {**s, 'bar_end': rows[i]['t']}


def test_fill_model_charges_spread_once_plus_fees():
    cfg = config()
    inst = instruments()['MGC']
    rows = flat_rows()
    fill = backtest.Fill(cfg, 'MGC')
    i = 70                                                              # 15:10
    exit_cfg = {**cfg['strategy']['exit'], 'max_holding_seconds': 600}
    trades = backtest.simulate_day([sig_at(rows, i)], rows, inst, cfg, fill, exit_cfg)
    t = trades[0]
    # flat market: buy at mid + half spread + slip, sell at mid - half spread - slip
    ticks = fill.spread + 2 * fill.slip
    assert t['reason'] == 'MAX_HOLDING' and t['gross_usd'] == pytest.approx(-ticks * inst['tick_value'])
    assert t['net_usd'] == pytest.approx(-ticks * inst['tick_value'] - 2 * fill.fee)
    assert t['entry_time'] == rows[i + 1]['start'].isoformat()          # filled on the bar after the signal bar


def test_stop_wins_when_stop_and_target_share_a_bar_and_no_price_improvement():
    cfg = config()
    inst = instruments()['MGC']
    rows = flat_rows()
    wide = dict(rows[72], high=4010.0, low=3990.0)
    rows[72] = wide
    trades = backtest.simulate_day([sig_at(rows, 70)], rows, inst, cfg, backtest.Fill(cfg, 'MGC'), cfg['strategy']['exit'])
    assert trades[0]['reason'] == 'STOP' and trades[0]['net_usd'] < 0
    rows[72] = dict(rows[72], low=4000.0)                               # only the target side is touched
    t = backtest.simulate_day([sig_at(rows, 70)], rows, inst, cfg, backtest.Fill(cfg, 'MGC'), cfg['strategy']['exit'])[0]
    target = exit_levels(signal(risk_ticks=10, target_ticks=15), t['entry'], 0.1)['target']
    assert t['reason'] == 'TARGET' and t['exit'] == pytest.approx(target - 0.1)        # target minus slippage, never the bar high
    assert t['exit'] < 4002


def test_entries_stop_at_cutoff_and_positions_flatten_at_17_55():
    cfg = config()
    inst = instruments()['MGC']
    rows = flat_rows(n=260)                                             # 14:00 .. 18:19
    late = next(i for i, f in enumerate(rows) if f['start'].astimezone(KST).strftime('%H:%M') == '17:49')
    assert backtest.simulate_day([sig_at(rows, late)], rows, inst, cfg, backtest.Fill(cfg, 'MGC'), cfg['strategy']['exit']) == []
    held = next(i for i, f in enumerate(rows) if f['start'].astimezone(KST).strftime('%H:%M') == '17:40')
    exit_cfg = {**cfg['strategy']['exit'], 'max_holding_seconds': 99999}
    t = backtest.simulate_day([sig_at(rows, held)], rows, inst, cfg, backtest.Fill(cfg, 'MGC'), exit_cfg)[0]
    assert t['reason'] == 'TIME_FLATTEN' and datetime.fromisoformat(t['exit_time']).astimezone(KST).strftime('%H:%M') == '17:55'


def test_stress_makes_results_worse_not_better():
    cfg = config()
    inst = instruments()['MGC']
    rows = flat_rows()
    base = backtest.simulate_day([sig_at(rows, 70)], rows, inst, cfg, backtest.Fill(cfg, 'MGC'), cfg['strategy']['exit'])[0]
    slip = backtest.simulate_day([sig_at(rows, 70)], rows, inst, cfg, backtest.Fill(cfg, 'MGC', extra_slip=3), cfg['strategy']['exit'])[0]
    fee = backtest.simulate_day([sig_at(rows, 70)], rows, inst, cfg, backtest.Fill(cfg, 'MGC', fee_mult=2), cfg['strategy']['exit'])[0]
    assert slip['net_usd'] < base['net_usd'] and fee['net_usd'] < base['net_usd']
    thin = backtest.simulate_day([sig_at(rows, 70)], rows, inst, cfg, backtest.Fill(cfg, 'MGC', min_volume=50), cfg['strategy']['exit'])
    assert thin == []                                                   # not enough volume in the fill bar: no fill assumed


def test_edge_classification_thresholds():
    cfg = config()
    mk = lambda nets: backtest.metrics([{'net_usd': x, 'entry_time': '2026-11-12T15:00:00+09:00', 'reason': 'STOP', 'mae_usd': 0,
                                         'mfe_usd': 0, 'hold_seconds': 60, 'gross_usd': x, 'fees_usd': 0, 'spread_cost_usd': 0,
                                         'slippage_cost_usd': 0} for x in nets])
    assert backtest.classify(mk([5, 6, 4, 7] * 10), cfg) == 'VERIFIED'
    assert backtest.classify(mk([-5, -6, -4, -7] * 3), cfg) == 'FAIL'
    assert backtest.classify(mk([5, 6, 4, 7] * 5), cfg) == 'INSUFFICIENT'      # positive but under 30 trades
    assert backtest.classify(mk([20, -20] * 20), cfg) == 'INSUFFICIENT'        # interval spans zero
    assert backtest.classify(mk([]), cfg) == 'INSUFFICIENT'
