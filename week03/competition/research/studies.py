"""Exploratory studies on recorded bars. Candidates to be tested, never assumed alpha.

* 15-minute intraday profile and the hour after 17:00 KST (London open);
* does the 16:30-17:00 move continue into 17:00-17:30 (sign-follow, costs included);
* opening-range break of the 15:00-15:14 range held 30 minutes (costs included);
* exit-rule comparison (trailing, holding time, target, cooldown, loss stop) on the
  TRAINING days only, so the out-of-sample days stay untouched.
No parameter is fitted here and nothing in this file feeds the live parameters.
"""
from math import sqrt
import json

from ..common import KST


def _hm(f):
    local = f['start'].astimezone(KST)
    return local.hour, local.minute


def _stat(values, null=0.0):
    n = len(values)
    if n < 2:
        return {'n': n, 'mean': round(values[0], 3) if values else None}
    mean = sum(values) / n
    se = sqrt(sum((v - mean) ** 2 for v in values) / (n - 1)) / sqrt(n)
    return {'n': n, 'mean': round(mean, 3), 'se': round(se, 3),
            'ci95': [round(mean - 1.96 * se, 3), round(mean + 1.96 * se, 3)], 't_vs_null': round((mean - null) / se, 2) if se else None, 'null': null}


def studies(data, config, min_train_days):
    from . import backtest
    out = {}
    for root, d in data.items():
        inst, rows, order = d['inst'], d['rows'], sorted(d['days'])
        fill = backtest.Fill(config, root)
        cost = (fill.spread + 2 * fill.slip) * inst['tick_value'] + 2 * fill.fee
        by_day = {day: [rows[i] for i in d['days'][day]['window']] for day in order}
        profile, ratios, follow, orb = {}, [], [], []
        for day, session in by_day.items():
            for f in session:
                hour, minute = _hm(f)
                p = profile.setdefault('%02d:%02d' % (hour, minute - minute % 15), {'volume': [], 'abs_ret_bp': [], 'range_ticks': []})
                p['volume'].append(f['volume'])
                if f['ret1'] is not None:
                    p['abs_ret_bp'].append(abs(f['ret1']) * 1e4)
                p['range_ticks'].append((f['high'] - f['low']) / inst['tick'])
            early = [abs(f['ret1']) for f in session if f['ret1'] is not None and _hm(f)[0] < 17]
            late = [abs(f['ret1']) for f in session if f['ret1'] is not None and _hm(f)[0] >= 17]
            if early and late and sum(early):
                ratios.append((sum(late) / len(late)) / (sum(early) / len(early)))
            pre = [f for f in session if (16, 30) <= _hm(f) < (17, 0)]
            post = [f for f in session if (17, 0) <= _hm(f) < (17, 30)]
            if len(pre) >= 20 and len(post) >= 20 and pre[-1]['close'] != pre[0]['open']:
                sign = 1 if pre[-1]['close'] > pre[0]['open'] else -1
                follow.append((post[-1]['close'] - post[0]['open']) * sign * inst['multiplier'] - cost)
            first = [f for f in session if _hm(f) < (15, 15)]
            rest = [f for f in session if _hm(f) >= (15, 15)]
            if len(first) >= 12:
                high, low = max(f['high'] for f in first), min(f['low'] for f in first)
                for i, f in enumerate(rest[:-31]):
                    if _hm(f)[0] >= 17:
                        break
                    sign = 1 if f['close'] > high else (-1 if f['close'] < low else 0)
                    if sign:
                        orb.append((rest[i + 31]['close'] - rest[i + 1]['open']) * sign * inst['multiplier'] - cost)
                        break
        train = order[:min_train_days]
        train_days = {day: d['days'][day] for day in train}
        exit_base = config['strategy']['exit']
        base_signals = backtest.generate(root, inst, rows, train_days, config, 'H1', {}, exit_base)
        exits = {}
        variants = (('baseline', {}, {}), ('no_trailing', {'trail_after_r': 99}, {}), ('max_hold_20m', {'max_holding_seconds': 1200}, {}),
                    ('max_hold_80m', {'max_holding_seconds': 4800}, {}), ('target_2.5R', {'target_r': 2.5}, {}),
                    ('cooldown_0', {}, {'cooldown_seconds': 0}), ('cooldown_15m', {}, {'cooldown_seconds': 900}),
                    ('consecutive_loss_stop_off', {}, {'max_consecutive_losses': 99}))
        for label, exit_change, risk_change in variants:
            cfg = json.loads(json.dumps(config))
            cfg['risk'].update(risk_change)
            exit_config = {**exit_base, **exit_change}
            signals = base_signals if 'target_r' not in exit_change else backtest.generate(root, inst, rows, train_days, cfg, 'H1', {}, exit_config)
            trades = [t for day in train for t in backtest.simulate_day(signals[day], rows, inst, cfg, fill, exit_config)]
            m = backtest.metrics(trades)
            exits[label] = {k: m.get(k) for k in ('trades', 'net_usd', 'mean_net_usd', 'win_rate', 'avg_hold_seconds')}
        exits['partial_exit'] = 'NOT_APPLICABLE: the position is fixed at 1 contract and cannot be split'
        out[root] = {'round_trip_cost_usd': cost,
                     'profile_15min': {k: {m: round(sum(v) / len(v), 2) for m, v in p.items() if v} for k, p in sorted(profile.items())},
                     'london_hour_volatility_ratio_17_18_vs_15_17': _stat(ratios, null=1.0),
                     'london_follow_1630_1700_into_1700_1730_net_usd': _stat(follow),
                     'opening_range_break_30min_net_usd': _stat(orb),
                     'exit_rules_on_training_days_H1_default': exits,
                     'note': 'exploratory; no parameter fitted; not traded unless it becomes a walk-forward cell'}
    return out
