"""Models B, C, D and the bar-volume proxy for A. Each is fitted and evaluated independently.

Common protocol (per instrument):
* test days are the same walk-forward days as the live H1 research (day index >= min_train);
* a model for test day k is fitted only on days before k; labels never cross a trading day and
  training samples whose label interval reaches the test day are purged;
* hyper-parameters are chosen inside the training days by day-block K-fold with a one-day
  embargo on both sides of each validation block (purged CV);
* trades are produced by research/backtest.py simulate_day, i.e. the live cost and position rules.
"gated" means the model itself may choose H0 (no trade) for a day when its training-set
evidence is not positive; "forced" always trades its best training setting.
"""
from datetime import timedelta

import numpy as np

from ..common import KST, parse_hm
from ..strategy.hypotheses import LONG, SHORT
from . import data, sim, stats

HORIZONS = (5, 10, 20)
L2_GRID = (1.0, 10.0, 100.0, 1000.0)
DELTA_GRID = (0.02, 0.04, 0.06, 0.10)
MIN_PROXY_TRADES = 20


def build_samples(root, d, config, horizon):
    """Decision-bar samples with causal features and a forward label of `horizon` minutes."""
    rows, days = d['rows'], d['days']
    flatten = parse_hm(config['window']['flatten'])
    bvc = d.setdefault('_bvc', sim.bvc_imbalance(rows))
    out = {}
    for day, indices in data.decision_bars(rows, days, config).items():
        samples = []
        for i in indices:
            x = sim.feature_vector(rows[i], bvc[i])
            label = data.forward_label(rows, i, horizon, flatten)
            if x is None or label is None:
                continue
            y, ret, end = label
            samples.append({'day': day, 'i': i, 'x': x, 'y': y, 'ret': ret, 't': rows[i]['t'], 'label_end': end,
                            'move_usd': abs(rows[i + horizon]['close'] - rows[i]['close']) * d['inst']['multiplier']})
        out[day] = samples
    return out


def _fit_predict(train, test, l2):
    model = stats.Logit(l2=l2).fit([s['x'] for s in train], [s['y'] for s in train])
    return model, model.predict([s['x'] for s in test]) if test else np.array([])


def _proxy_pnl(samples, p, delta, cost, multiplier, rows):
    """Cost-inclusive P&L of acting on every sample with |p-0.5| >= delta (used only to pick delta in training)."""
    nets = []
    for s, prob in zip(samples, p):
        if abs(prob - 0.5) < delta:
            continue
        direction = 1 if prob > 0.5 else -1
        gross = direction * (np.exp(s['ret']) - 1) * rows[s['i']]['close'] * multiplier
        nets.append(gross - cost)
    return nets


def logistic_direction(root, d, config, horizon, min_train):
    """Model B for one horizon: OOS probabilities, classification metrics and trades."""
    rows, inst = d['rows'], d['inst']
    samples = build_samples(root, d, config, horizon)
    order = sorted(d['days'])
    cost = sim.round_trip_cost(config, root, inst)
    exit_config = sim.horizon_exit(config, horizon)
    name = 'B%d' % horizon
    y_all, p_all, correct_by_day, forced_signals, gated_signals, choices = [], [], {}, {}, {}, []
    purged_total = 0
    train_accuracy, majority_correct = [], {}
    for train_days, test_day in stats.walk_forward_days(order, min_train):
        train = [s for day in train_days for s in samples[day]]
        test = samples[test_day]
        if test:
            train, purged = stats.purge_overlapping(train, test[0]['t'], embargo=timedelta(minutes=horizon))
            purged_total += purged
        if len(train) < 200 or not test:
            continue
        # purged day-block CV on the training days: L2 by Brier score, then delta by cost-inclusive proxy P&L
        folds = stats.purged_kfold_days(train_days, 4, embargo_days=1)
        best_l2, best_brier, fold_predictions = L2_GRID[0], None, {}
        for l2 in L2_GRID:
            briers, predictions = [], []
            for fit_days, validation_days in folds:
                fit = [s for day in fit_days for s in samples[day]]
                validation = [s for day in validation_days for s in samples[day]]
                if len(fit) < 200 or not validation:
                    continue
                _, p = _fit_predict(fit, validation, l2)
                briers.append(float(np.mean((p - np.array([s['y'] for s in validation])) ** 2)))
                predictions.append((validation, p))
            if briers and (best_brier is None or np.mean(briers) < best_brier):
                best_l2, best_brier = l2, float(np.mean(briers))
            fold_predictions[l2] = predictions
        best_delta, best_mean = DELTA_GRID[0], None
        for delta in DELTA_GRID:
            nets = [x for validation, p in fold_predictions.get(best_l2, []) for x in _proxy_pnl(validation, p, delta, cost, inst['multiplier'], rows)]
            if len(nets) >= MIN_PROXY_TRADES and (best_mean is None or np.mean(nets) > best_mean):
                best_delta, best_mean = delta, float(np.mean(nets))
        model, p = _fit_predict(train, test, best_l2)
        y = [s['y'] for s in test]
        train_y = np.array([s['y'] for s in train])
        train_accuracy.append(float(np.mean((model.predict([s['x'] for s in train]) >= 0.5) == (train_y == 1))))
        majority = int(train_y.mean() >= 0.5)                 # no-feature benchmark: always the training majority class
        majority_correct[test_day] = [int(label == majority) for label in y]
        y_all += y
        p_all += list(p)
        correct_by_day[test_day] = [int((prob >= 0.5) == bool(label)) for prob, label in zip(p, y)]
        day_signals = []
        for s, prob in zip(test, p):
            if abs(prob - 0.5) >= best_delta:
                direction = LONG if prob > 0.5 else SHORT
                day_signals.append((s['i'], sim.model_signal(root, inst, rows[s['i']], direction, name, 'p=%.3f' % prob, config)))
        forced_signals[test_day] = day_signals
        gate = best_mean is not None and best_mean > 0
        gated_signals[test_day] = day_signals if gate else []
        choices.append({'day': test_day.isoformat(), 'train_samples': len(train), 'l2': best_l2, 'cv_brier': best_brier,
                        'delta': best_delta, 'cv_proxy_mean_net_usd': None if best_mean is None else round(best_mean, 3),
                        'gate': 'TRADE' if gate else 'H0_NO_TRADE', 'signals': len(day_signals)})
    test_days = [c['day'] for c in choices]
    oos_days = [day for day in order[min_train:]]
    metrics = stats.classification(y_all, p_all)
    metrics['accuracy_ci95_day_bootstrap'] = sim.accuracy_ci(correct_by_day)
    moves = [s['move_usd'] for day in oos_days for s in samples[day]]
    mean_move = float(np.mean(moves)) if moves else None
    metrics['mean_abs_move_usd'] = round(mean_move, 2) if mean_move else None
    metrics['break_even_accuracy_at_costs'] = round(0.5 + cost / (2 * mean_move), 4) if mean_move else None
    metrics['round_trip_cost_usd'] = cost
    metrics['mean_training_accuracy'] = round(float(np.mean(train_accuracy)), 4) if train_accuracy else None
    metrics['mean_abs_p_minus_half'] = round(float(np.mean(np.abs(np.array(p_all) - 0.5))), 4) if p_all else None
    flat = [x for v in majority_correct.values() for x in v]
    metrics['accuracy_of_training_majority_class'] = round(float(np.mean(flat)), 4) if flat else None
    metrics['skill'] = bool(metrics.get('accuracy_ci95_day_bootstrap') and metrics['accuracy_ci95_day_bootstrap'][0] > 0.5
                            and metrics['brier'] < metrics['brier_of_constant_0.5'])
    metrics['clears_cost_break_even'] = bool(metrics.get('break_even_accuracy_at_costs') and metrics['accuracy'] >= metrics['break_even_accuracy_at_costs'])
    return {'name': name, 'horizon_minutes': horizon, 'classification': metrics, 'purged_training_samples': purged_total,
            'forced': sim.simulate(forced_signals, rows, inst, config, root, exit_config, oos_days),
            'gated': sim.simulate(gated_signals, rows, inst, config, root, exit_config, oos_days),
            'gate_days_traded': sum(1 for c in choices if c['gate'] == 'TRADE'), 'choices': choices, 'oos_days': oos_days,
            'features': list(sim.FEATURES)}


def bvc_proxy(root, d, config, min_train, horizon=5):
    """A-proxy: follow the bar-volume imbalance. Explicitly NOT order-flow imbalance."""
    rows, inst = d['rows'], d['inst']
    order = sorted(d['days'])
    bvc = d.setdefault('_bvc', sim.bvc_imbalance(rows))
    bars = data.decision_bars(rows, d['days'], config)
    exit_config = sim.horizon_exit(config, horizon)
    thresholds = (0.2, 0.3, 0.4)

    def signals(day, threshold):
        out, previous = [], 0
        for i in bars[day]:
            if not rows[i]['ready'] or not rows[i]['atr']:
                continue
            side = 1 if bvc[i] >= threshold else (-1 if bvc[i] <= -threshold else 0)
            if side and side != previous:                    # fire on the bar the imbalance crosses the threshold
                out.append((i, sim.model_signal(root, inst, rows[i], LONG if side > 0 else SHORT, 'A_BVC_PROXY', 'imb=%.2f' % bvc[i], config)))
            previous = side
        return out

    per_threshold = {t: sim.simulate({day: signals(day, t) for day in order}, rows, inst, config, root, exit_config, order) for t in thresholds}
    forced, gated, choices = {}, {}, []
    for train_days, test_day in stats.walk_forward_days(order, min_train):
        scores = {t: [x['net_usd'] for day in train_days for x in per_threshold[t][day]] for t in thresholds}
        best = max(thresholds, key=lambda t: (np.mean(scores[t]) if scores[t] else -1e9))
        mean = float(np.mean(scores[best])) if scores[best] else None
        forced[test_day] = per_threshold[best][test_day]
        gated[test_day] = per_threshold[best][test_day] if mean is not None and mean > 0 else []
        choices.append({'day': test_day.isoformat(), 'threshold': best, 'train_mean_net_usd': None if mean is None else round(mean, 3)})
    return {'name': 'A_BVC_PROXY', 'label': 'BAR_VOLUME_PROXY_NOT_OFI', 'horizon_minutes': horizon, 'forced': forced, 'gated': gated,
            'choices': choices, 'oos_days': order[min_train:]}


# ---- C: regime switching ----------------------------------------------------------------
def _regime_observations(rows, indices, er):
    keep, obs = [], []
    for i in indices:
        f = rows[i]
        if f['ready'] and f['rv5'] and er[i] is not None:
            keep.append(i)
            obs.append([np.log(f['rv5']), er[i]])
    return keep, np.array(obs, dtype=float) if obs else np.zeros((0, 2))


def regime_models(root, d, config, min_train, h1_signals, h1_exit):
    """Model C: a 2-state Gaussian HMM (causal filtered state) and a simple efficiency-ratio classifier.

    Diagnostics: does 15-minute momentum predict the next 10 minutes better in the 'trend' state?
    Trading: the default-parameter H1 signals are kept only in the state whose training-day H1
    outcomes were better (gated: only if that training mean is positive).
    """
    rows, inst, days = d['rows'], d['inst'], d['days']
    order = sorted(days)
    er = d.setdefault('_er', sim.efficiency_ratio(rows))
    flatten = parse_hm(config['window']['flatten'])
    start = parse_hm(config['window']['start'])
    cutoff = parse_hm(config['window']['entry_cutoff'])
    outcome = {}                                               # standalone outcome of every H1 default signal
    for day in order:
        for i, s in h1_signals[day]:
            if start <= rows[i]['t'].astimezone(KST).time() < cutoff:
                trade = sim.standalone_outcome(i, s, rows, inst, config, root, h1_exit)
                if trade:
                    outcome[i] = trade['net_usd']
    result = {}
    for kind in ('HMM', 'SIMPLE_ER'):
        forced, gated, choices = {}, {}, []
        diag = {'trend': {'correct': {}, 'n': 0}, 'other': {'correct': {}, 'n': 0}}
        for train_days, test_day in stats.walk_forward_days(order, min_train):
            sequences, train_state = [], {}
            train_obs = [_regime_observations(rows, days[day]['window'], er) for day in train_days]
            stacked = np.vstack([o for _, o in train_obs if len(o)])
            mean, scale = stacked.mean(axis=0), stacked.std(axis=0)
            scale[scale == 0] = 1.0
            if kind == 'HMM':
                sequences = [(o - mean) / scale for _, o in train_obs if len(o) >= 10]
                model = stats.GaussianHMM(states=2).fit(sequences)
                trend = int(np.argmax(model.mu[:, 1]))        # the state with the higher efficiency ratio
                state_of = lambda o: model.filter((o - mean) / scale)[:, trend] >= 0.5
            else:
                threshold = float(np.median(stacked[:, 1]))
                state_of = lambda o: o[:, 1] >= threshold
            for keep, o in train_obs:
                if len(o):
                    for i, flag in zip(keep, state_of(o)):
                        train_state[i] = bool(flag)
            by_state = {True: [], False: []}
            for i, net in outcome.items():
                if i in train_state:
                    by_state[train_state[i]].append(net)
            means = {k: (float(np.mean(v)) if len(v) >= 5 else None) for k, v in by_state.items()}
            candidates = [k for k in means if means[k] is not None]
            allowed = max(candidates, key=lambda k: means[k]) if candidates else True
            keep, o = _regime_observations(rows, days[test_day]['window'], er)
            test_state = dict(zip(keep, [bool(x) for x in state_of(o)])) if len(o) else {}
            kept = [(i, s) for i, s in h1_signals[test_day] if test_state.get(i) == allowed]
            forced[test_day] = kept
            gate = means.get(allowed) is not None and means[allowed] > 0
            gated[test_day] = kept if gate else []
            choices.append({'day': test_day.isoformat(), 'allowed_state': 'trend' if allowed else 'other',
                            'train_mean_net_usd': {('trend' if k else 'other'): (None if v is None else round(v, 3)) for k, v in means.items()},
                            'gate': 'TRADE' if gate else 'H0_NO_TRADE', 'h1_signals': len(h1_signals[test_day]), 'kept': len(kept)})
            for i in data.decision_bars(rows, {test_day: days[test_day]}, config)[test_day]:
                if i not in test_state or not rows[i]['ret15']:
                    continue
                label = data.forward_label(rows, i, 10, flatten)
                if label is None:
                    continue
                bucket = diag['trend' if test_state[i] else 'other']
                bucket['correct'].setdefault(test_day, []).append(int((rows[i]['ret15'] > 0) == bool(label[0])))
                bucket['n'] += 1
        oos_days = order[min_train:]
        diagnostics = {}
        for state, bucket in diag.items():
            flat = [x for v in bucket['correct'].values() for x in v]
            diagnostics[state] = {'bars': bucket['n'], 'momentum_accuracy_next_10min': round(float(np.mean(flat)), 4) if flat else None,
                                  'ci95_day_bootstrap': sim.accuracy_ci(bucket['correct']) if flat else None}
        result[kind] = {'name': 'C_' + kind, 'forced': sim.simulate(forced, rows, inst, config, root, h1_exit, oos_days),
                        'gated': sim.simulate(gated, rows, inst, config, root, h1_exit, oos_days),
                        'gate_days_traded': sum(1 for c in choices if c['gate'] == 'TRADE'), 'choices': choices,
                        'momentum_diagnostics': diagnostics, 'oos_days': oos_days,
                        'observations': ['log realised volatility (5 bars)', 'efficiency ratio (15 bars)'],
                        'state_estimate': 'filtered P(state | data up to t)' if kind == 'HMM' else 'efficiency ratio >= training median'}
    return result


# ---- D: cost-sensitive meta-labelling -----------------------------------------------------
META_FEATURES = ('d*ret1_z', 'd*ret5_z', 'd*ret15_z', 'd*ema_gap_atr', 'd*rsi_c', 'd*macd_hist_atr', 'd*vwap_dist_atr', 'd*range_pos_c',
                 'vol_q_c', 'log_rv5_60', 'log_rv15_60', 'd*trend5m_atr', 'd*bvc_imb5', 'tod', 'risk_ticks/40', 'is_long')


def meta_labeling(root, d, config, min_train, h1_signals, h1_exit):
    """Model D: keep an H1 signal only when its predicted cost-inclusive expectancy is positive.

    Primary model = the live H1 rule (it sets the side). Meta label = 1 if that signal, traded alone
    with the live exits and all costs, ended with net P&L > 0. Samples are weighted by |net| so large
    wins/losses matter more. Decision threshold p* = L / (W + L) from training wins W and losses L,
    i.e. trade only if p*W - (1-p)*L > 0.
    """
    rows, inst, days = d['rows'], d['inst'], d['days']
    order = sorted(days)
    bvc = d.setdefault('_bvc', sim.bvc_imbalance(rows))
    start, cutoff = parse_hm(config['window']['start']), parse_hm(config['window']['entry_cutoff'])
    samples = {}
    for day in order:
        day_samples = []
        for i, s in h1_signals[day]:
            if not start <= rows[i]['t'].astimezone(KST).time() < cutoff:
                continue
            base = sim.feature_vector(rows[i], bvc[i])
            trade = sim.standalone_outcome(i, s, rows, inst, config, root, h1_exit)
            if base is None or trade is None:
                continue
            sign = 1 if s['direction'] == LONG else -1
            x = [sign * base[0], sign * base[1], sign * base[2], sign * base[3], sign * base[4], sign * base[5], sign * base[6],
                 sign * base[7], base[8], base[9], base[10], sign * base[11], sign * base[14], base[15],
                 s['plan']['risk_ticks'] / 40, 1.0 if sign > 0 else 0.0]
            day_samples.append({'day': day, 'i': i, 'signal': s, 'x': x, 'net': trade['net_usd'], 'y': int(trade['net_usd'] > 0)})
        samples[day] = day_samples
    accepted, choices, y_all, p_all, correct_by_day = {}, [], [], [], {}
    for train_days, test_day in stats.walk_forward_days(order, min_train):
        train = [s for day in train_days for s in samples[day]]
        test = samples[test_day]
        wins = [s['net'] for s in train if s['net'] > 0]
        losses = [-s['net'] for s in train if s['net'] <= 0]
        if len(train) < 30 or len(wins) < 5 or len(losses) < 5:
            accepted[test_day] = []
            choices.append({'day': test_day.isoformat(), 'train_signals': len(train), 'decision': 'INSUFFICIENT_TRAINING_SIGNALS'})
            continue
        weights = [abs(s['net']) + 1.0 for s in train]
        best_l2, best_brier = 30.0, None
        for l2 in (10.0, 30.0, 100.0):
            briers = []
            for fit_days, validation_days in stats.purged_kfold_days(train_days, 4, embargo_days=1):
                fit = [s for day in fit_days for s in samples[day]]
                validation = [s for day in validation_days for s in samples[day]]
                if len(fit) < 20 or not validation or len({s['y'] for s in fit}) < 2:
                    continue
                m = stats.Logit(l2=l2).fit([s['x'] for s in fit], [s['y'] for s in fit], [abs(s['net']) + 1.0 for s in fit])
                p = m.predict([s['x'] for s in validation])
                briers.append(float(np.mean((p - np.array([s['y'] for s in validation])) ** 2)))
            if briers and (best_brier is None or np.mean(briers) < best_brier):
                best_l2, best_brier = l2, float(np.mean(briers))
        model = stats.Logit(l2=best_l2).fit([s['x'] for s in train], [s['y'] for s in train], weights)
        w, l = float(np.mean(wins)), float(np.mean(losses))
        threshold = l / (w + l)
        p = model.predict([s['x'] for s in test]) if test else np.array([])
        y_all += [s['y'] for s in test]
        p_all += list(p)
        correct_by_day[test_day] = [int((prob >= threshold) == bool(s['y'])) for s, prob in zip(test, p)]
        accepted[test_day] = [(s['i'], s['signal']) for s, prob in zip(test, p) if prob >= threshold]
        choices.append({'day': test_day.isoformat(), 'train_signals': len(train), 'l2': best_l2, 'mean_win_usd': round(w, 2),
                        'mean_loss_usd': round(l, 2), 'threshold_p': round(threshold, 4), 'test_signals': len(test),
                        'accepted': len(accepted[test_day])})
    oos_days = order[min_train:]
    thresholds = [c['threshold_p'] for c in choices if 'threshold_p' in c]
    metrics = stats.classification(y_all, p_all, threshold=float(np.mean(thresholds)) if thresholds else 0.5)
    metrics['accuracy_ci95_day_bootstrap'] = sim.accuracy_ci(correct_by_day) if correct_by_day else None
    metrics['note'] = 'meta label = H1 signal profitable after costs; precision_up = share of accepted signals that were profitable standalone'
    return {'name': 'D_META', 'classification': metrics, 'trades': sim.simulate(accepted, rows, inst, config, root, h1_exit, oos_days),
            'primary_signals_oos': sum(len(samples[day]) for day in oos_days),
            'accepted_signals_oos': sum(len(accepted.get(day, [])) for day in oos_days),
            'primary_signals_all_days': sum(len(v) for v in samples.values()), 'choices': choices, 'oos_days': oos_days,
            'features': list(META_FEATURES)}
