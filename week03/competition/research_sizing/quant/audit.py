"""Audit of the backtest before any sizing result is trusted.

Each check returns PASS / FAIL / NOTE with evidence. A FAIL stops the study from marking results final.
"""
from datetime import datetime, time, timedelta
import json
import random

from ...common import KST, ROOT, parse_hm
from ...market.features import build
from ..engine import Policy
from ..run import LIVE_RUN, run_policy

CAUSAL_KEYS = ('ema9', 'ema21', 'ema_gap_atr', 'rsi', 'macd_hist', 'atr', 'ret5', 'ret15', 'rv15', 'rv60', 'vwap', 'vol_q', 'ema9_5m', 'ema21_5m')


def data_quality(ctx):
    out = {}
    for root, d in ctx['data'].items():
        rows, days = d['rows'], d['days']
        per_day, worst_gap = [], 0
        aligned = all(r['start'].tzinfo is not None and r['start'].second == 0 and r['start'].microsecond == 0 for r in rows)
        for day, span in sorted(days.items()):
            window = [rows[i] for i in span['window']]
            starts = [r['start'] for r in window]
            gaps = [(b - a).total_seconds() / 60 - 1 for a, b in zip(starts, starts[1:])]
            missing = sum(int(g) for g in gaps if g > 0)
            worst_gap = max([worst_gap] + gaps)
            per_day.append({'day': day.isoformat(), 'bars': len(window), 'missing_minutes': missing,
                            'first_kst': starts[0].astimezone(KST).strftime('%H:%M'), 'last_kst': starts[-1].astimezone(KST).strftime('%H:%M')})
        report = d['report']
        out[root] = {'window_days': len(days), 'bars_total': len(rows), 'tz_aware_minute_aligned': aligned,
                     'duplicates': report.get('duplicates'), 'conflicts': report.get('conflicts'), 'zero_volume': report.get('zero_volume'),
                     'max_gap_minutes_inside_window': worst_gap, 'days_with_missing_minutes': sum(1 for x in per_day if x['missing_minutes']),
                     'missing_minutes_total': sum(x['missing_minutes'] for x in per_day), 'per_day': per_day}
    ok = all(v['tz_aware_minute_aligned'] and not v['conflicts'] for v in out.values())
    return {'status': 'PASS' if ok else 'FAIL', 'evidence': out,
            'note': 'missing minutes are reported, not filled; a gap > 10 minutes closes a simulated position (DATA_GAP_EXIT)'}


def live_parity(ctx):
    """2026-11-12: H1 signals of the live runner versus the backtest generator on the recorded bars (from 15:42 KST)."""
    path = ROOT / 'results' / LIVE_RUN / 'signals.jsonl'
    live = set()
    for line in path.read_text(encoding='utf-8').splitlines():
        s = json.loads(line)
        if s['hypothesis'] == 'H1' and s['decision'] in ('LONG', 'SHORT'):
            live.add((s['root'], datetime.fromisoformat(s['bar_end']).astimezone(KST).strftime('%H:%M'), s['decision']))
    back = set()
    for day_items in ctx['scopes']['REHEARSAL_20261112'].values():
        for it in day_items:
            s = it['s']
            back.add((s['root'], s['bar_end'].astimezone(KST).strftime('%H:%M'), s['direction']))
    both = live & back
    status = 'PASS' if live == back else ('NOTE' if len(both) >= 0.8 * max(len(live), 1) else 'FAIL')
    return {'status': status, 'evidence': {'live_h1_signals': len(live), 'backtest_h1_signals': len(back), 'matched': len(both),
                                          'only_live': sorted(live - back), 'only_backtest': sorted(back - live)},
            'note': 'the live loop used bars as received; the backtest uses the later download (revised bars can differ)'}


def cost_accounting(ctx):
    """Spread and slippage enter only through fill prices; fees are subtracted once; the cost fields are informational."""
    bad = []
    for root in ctx['data']:
        path = ROOT / 'results' / 'research_20261112' / ('oos_trades_%s_H1.jsonl' % root)
        for line in path.read_text(encoding='utf-8').splitlines():
            t = json.loads(line)
            if abs(t['gross_usd'] - t['fees_usd'] - t['net_usd']) > 1e-6:
                bad.append(t['signal_id'])
    return {'status': 'PASS' if not bad else 'FAIL', 'evidence': {'trades_where_net_is_not_gross_minus_fees': bad},
            'note': 'unit test test_round_trip_cost_is_charged_once checks a flat-price round trip = spread + 2 x slippage + 2 x fee'}


def trades_of(ctx, scope):
    trades, _ = run_policy(ctx['scopes'][scope], ctx['config'], Policy.baseline(ctx['config']), Account1)
    return trades


class _Account:
    equity_usd, usdkrw, margins = 100000.0, 1336.7, {'MGC': 2209.0, 'MCL': 926.0}


Account1 = _Account()


def alignment_and_rules(ctx):
    """Entry after the signal bar, entries before 17:50, exits by 17:55, one position, cooldown, daily caps."""
    r = ctx['config']['risk']
    cutoff, flatten = parse_hm(ctx['config']['window']['entry_cutoff']), parse_hm(ctx['config']['window']['flatten'])
    problems, checked = [], 0
    for scope in ('COMBINED_OOS', 'MGC_OOS', 'MCL_OOS', 'REHEARSAL_20261112'):
        trades = trades_of(ctx, scope)
        by_day = {}
        for t in trades:
            by_day.setdefault(t['entry_time'][:10], []).append(t)
        for day, ts in by_day.items():
            ts.sort(key=lambda t: t['entry_time'])
            losses, net = 0, 0.0
            for k, t in enumerate(ts):
                checked += 1
                entry, exit_, signal = (datetime.fromisoformat(t[x]) for x in ('entry_time', 'exit_time', 'signal_bar_end'))
                if entry < signal:
                    problems.append((scope, t['signal_id'], 'ENTRY_BEFORE_SIGNAL_BAR_END'))
                if entry.astimezone(KST).time() >= cutoff:
                    problems.append((scope, t['signal_id'], 'ENTRY_AFTER_CUTOFF'))
                if exit_.astimezone(KST).time() > flatten and t['reason'] != 'TIME_FLATTEN':
                    problems.append((scope, t['signal_id'], 'HELD_PAST_FLATTEN'))
                if k and entry < datetime.fromisoformat(ts[k - 1]['exit_time']) + timedelta(seconds=r['cooldown_seconds']):
                    problems.append((scope, t['signal_id'], 'OVERLAP_OR_COOLDOWN'))
                if losses >= r['max_consecutive_losses'] or net <= -r['strategy_loss_limit_usd']:
                    problems.append((scope, t['signal_id'], 'TRADED_AFTER_STOP_RULE'))
                net += t['net_usd']
                losses = losses + 1 if t['net_usd'] < 0 else 0
            if len(ts) > r['max_trades_per_day']:
                problems.append((scope, day, 'TOO_MANY_TRADES'))
    return {'status': 'PASS' if not problems else 'FAIL', 'evidence': {'trades_checked': checked, 'problems': problems}}


def lookahead(ctx, samples=60, seed=7):
    """Features at bar i computed from bars[: i + 1] equal the full-series features (streaming builder is causal)."""
    rng = random.Random(seed)
    mismatches, tested = [], 0
    for root, d in ctx['data'].items():
        rows = d['rows']
        series = [{k: r[k] for k in ('open', 'high', 'low', 'close', 'volume', 'start')} | {'end': r['t'], 'session': None} for r in rows]
        for i in sorted(rng.sample(range(100, len(rows)), samples)):
            part = build(series[: i + 1])[-1]
            tested += 1
            for k in CAUSAL_KEYS:
                a, b = part.get(k), rows[i].get(k)
                if (a is None) != (b is None) or (a is not None and abs(a - b) > 1e-9):
                    mismatches.append((root, i, k))
    picks_ok = all(p['day'] > q['day'] for root in ctx['picks'] for q, p in zip(ctx['picks'][root], ctx['picks'][root][1:]))
    ties = 0
    for day_items in ctx['scopes']['COMBINED_OOS'].values():
        times = {}
        for it in day_items:
            times.setdefault(it['rows'][it['i']]['t'], set()).add(it['s']['root'])
        ties += sum(1 for v in times.values() if len(v) > 1)
    return {'status': 'PASS' if not mismatches and picks_ok else 'FAIL',
            'evidence': {'feature_rows_tested': tested, 'mismatches': mismatches[:20], 'walk_forward_days_increasing': picks_ok,
                         'same_minute_signals_on_both_roots': ties},
            'note': ('walk-forward parameters for OOS day k use days before k only. The combined account breaks same-minute ties '
                     'with edge scores computed on the full OOS set: a small look-ahead that affects only the listed same-minute signals.')}


def reproduction(ctx):
    v = {}
    for root in ('MGC', 'MCL'):
        trades = trades_of(ctx, root + '_OOS')
        v[root] = {'trades': len(trades), 'net_usd': round(sum(t['net_usd'] for t in trades), 2)}
    reh = trades_of(ctx, 'REHEARSAL_20261112')
    v['rehearsal_bar_replay'] = {'trades': len(reh), 'net_usd': round(sum(t['net_usd'] for t in reh), 2)}
    from ..final.study import rehearsal_fills
    net, by_root = rehearsal_fills(ctx['data'])
    v['rehearsal_fills'] = {'net_usd': net, 'by_root': by_root}
    comb = trades_of(ctx, 'COMBINED_OOS')
    v['combined'] = {'trades': len(comb), 'net_usd': round(sum(t['net_usd'] for t in comb), 2)}
    ok = (v['MGC'] == {'trades': 38, 'net_usd': -200.0} and v['MCL'] == {'trades': 30, 'net_usd': -209.0} and net == 197.0
          and v['combined'] == {'trades': 53, 'net_usd': -267.0} and v['rehearsal_bar_replay']['trades'] == 5)
    return {'status': 'PASS' if ok else 'FAIL', 'evidence': v}


def run(ctx):
    out = {'data_quality': data_quality(ctx), 'live_signal_parity_20261112': live_parity(ctx), 'cost_accounting': cost_accounting(ctx),
           'alignment_and_rules': alignment_and_rules(ctx), 'lookahead': lookahead(ctx), 'reproduction': reproduction(ctx)}
    out['overall'] = 'FAIL' if any(v['status'] == 'FAIL' for v in out.values()) else 'PASS'
    return out
