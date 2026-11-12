"""Cost-aware walk-forward research on recorded NH 1-minute bars (15:00-18:00 KST).

Method (arXiv:2604.26747 style): every hypothesis is an explicit factor expression
with a falsifier, every evaluated parameter set is appended to experiments.jsonl,
parameters for day k are chosen only from days before k (expanding walk-forward),
and the concatenated day-k results are the out-of-sample record. Nothing is
optimised on the out-of-sample days.

Fill model (no perfect high/low capture):
* a signal uses bar t's close; the order fills at bar t+1's OPEN plus half the
  observed spread and the slippage ticks (buy at ask, sell at bid);
* a stop triggers when the bid-side price trades through it and fills at the
  stop (or a worse open) minus slippage; a target needs the bid to reach it and
  earns no price improvement; if both lie inside one bar the stop wins;
* the half-spread is inside the prices, so only fees are deducted on top (no
  double counting of the bid/ask cost).
"""
from datetime import datetime, timedelta
from itertools import product
from math import sqrt
from pathlib import Path
import json

from ..common import KST, REPO, RESULTS, UTC, append_jsonl, load_config, parse_hm, sha, stamp
from ..market import bars as bars_mod
from ..market.contracts import instruments as resolve
from ..market.features import build
from ..strategy.hypotheses import LONG, WAIT, HypothesisEngine, exit_levels, trail

GRID = {
    'H1': {'rsi_max': (68, 75), 'vol_min': (0.5, 0.7), 'gap_min': (0.3, 0.6)},
    'H2': {'brk_vol': (0.6, 0.8), 'continuation_bars': (2, 3), 'retest_atr': (0.3, 0.6)},
    'exit': {'stop_atr': (1.5, 2.5), 'target_r': (1.5, 2.5)},
}
REGISTRY = {
    'H1': {'statement': 'When EMA9/21, the 5-minute EMAs, 5/15-minute returns, MACD histogram, VWAP side, volume quantile and '
                        'volatility all align, the next 5-40 minutes continue in that direction by more than round-trip cost.',
           'falsifier': 'Out-of-sample mean net P&L per trade (after fees, spread, slippage) has a 95% upper bound below zero.'},
    'H2': {'statement': 'A 30-minute range break on high same-minute volume that is retested and holds (or keeps closing beyond the level) '
                        'continues by more than round-trip cost; the breakout bar itself is never bought.',
           'falsifier': 'Out-of-sample mean net P&L per trade has a 95% upper bound below zero.'},
    'H3': {'statement': 'A Polymarket probability change with a statistically verified lead over the futures return improves H1/H2.',
           'falsifier': 'No market passes the Bonferroni-corrected lead-lag test on timestamps available before the bar close.'},
    'H0': {'statement': 'Not trading is optimal when no cell has a verified positive net expectancy.', 'falsifier': 'A cell reaches VERIFIED.'},
}


class Fill:
    def __init__(self, config, root, *, extra_slip=0, delay=0, min_volume=0, fee_mult=1.0):
        c = config['costs']
        self.spread = c['spread_ticks'][root]
        self.slip = c['slippage_ticks'] + extra_slip
        self.fee = c['fee_per_side_usd'] * fee_mult
        self.delay, self.min_volume = delay, min_volume

    def label(self):
        return {'spread_ticks': self.spread, 'slippage_ticks': self.slip, 'fee_per_side_usd': self.fee,
                'delay_seconds': self.delay, 'min_next_bar_volume': self.min_volume}


def day_windows(rows, config):
    """{kst date: (first index at/after warm-up, [indices inside the session window])}."""
    warm, start, end = (parse_hm(config['window'][k]) for k in ('warmup_from', 'start', 'end'))
    days = {}
    for i, f in enumerate(rows):
        local = f['start'].astimezone(KST)
        if warm <= local.time() < end:
            d = days.setdefault(local.date(), {'first': i, 'window': []})
            if local.time() >= start:
                d['window'].append(i)
    return {d: v for d, v in days.items() if len(v['window']) >= 150}


def generate(root, inst, rows, days, config, hypothesis, h_params, exit_params):
    """Signals per day for one parameter set. The engine restarts at warm-up each day."""
    out = {}
    start = parse_hm(config['window']['start'])
    for day, span in days.items():
        engine = HypothesisEngine(root, inst, config, overrides={hypothesis: h_params, 'exit': exit_params}, enabled=(hypothesis,))
        found = []
        last = span['window'][-1]
        for i in range(span['first'], last + 1):
            for s in engine.on_bar(rows[i]):
                if s['decision'] != WAIT and rows[i]['t'].astimezone(KST).time() >= start:
                    found.append((i, s))
        out[day] = found
    return out


def simulate_day(day_signals, rows, inst, config, fill, exit_config, *, state=None):
    """Trades for one day from time-ordered (index, signal) pairs; one position at a time."""
    w = config['window']
    cutoff, flatten = parse_hm(w['entry_cutoff']), parse_hm(w['flatten'])
    r = config['risk']
    tick, mult = inst['tick'], inst['multiplier']
    half = fill.spread / 2 * tick
    slip = fill.slip * tick
    trades, free_at, net_day, losses = [], None, 0.0, 0
    state = state if state is not None else {}
    for i, s in day_signals:
        if i + 1 >= len(rows):
            continue
        nxt = rows[i + 1]
        if free_at is not None and nxt['start'] < free_at:
            continue                                               # still in a position or cooling down
        if nxt['start'] != rows[i]['t'] or nxt['start'].astimezone(KST).time() >= cutoff:
            continue                                               # no contiguous next bar, or past the entry cutoff
        if net_day <= -r['strategy_loss_limit_usd'] or losses >= r['max_consecutive_losses'] or len(trades) >= r['max_trades_per_day']:
            break
        if nxt['volume'] < fill.min_volume:
            continue
        sign = 1 if s['direction'] == LONG else -1
        base = nxt['open'] + (nxt['close'] - nxt['open']) * fill.delay / 60
        entry = base + sign * (half + slip)
        assert nxt['start'] >= s['bar_end'], 'lookahead: entry bar starts before the signal bar closed'
        levels = exit_levels(s, entry, tick)
        mae = mfe = 0.0
        reason = price = exit_time = None
        j = i + 1
        while True:
            bar = rows[j]
            local = bar['start'].astimezone(KST).time()
            if local >= flatten:
                reason, price, exit_time = 'TIME_FLATTEN', bar['open'] - sign * (half + slip), bar['start']
                break
            exit_side_low = (bar['low'] - half) if sign == 1 else (bar['high'] + half)      # worst exit-side price in the bar
            exit_side_high = (bar['high'] - half) if sign == 1 else (bar['low'] + half)     # best exit-side price in the bar
            mae = min(mae, (exit_side_low - entry) * sign * mult)
            mfe = max(mfe, (exit_side_high - entry) * sign * mult)
            if (exit_side_low - levels['stop']) * sign <= 0:
                worst_open = bar['open'] - sign * half
                level = min(levels['stop'], worst_open) if sign == 1 else max(levels['stop'], worst_open)
                reason, price, exit_time = ('TRAILING_STOP' if levels.get('trailing') else 'STOP'), level - sign * slip, bar['t']
                break
            if (exit_side_high - levels['target']) * sign >= 0:
                reason, price, exit_time = 'TARGET', levels['target'] - sign * slip, bar['t']
                break
            if (bar['t'] - nxt['start']).total_seconds() >= exit_config['max_holding_seconds']:
                reason, price, exit_time = 'MAX_HOLDING', bar['close'] - sign * (half + slip), bar['t']
                break
            levels = trail(levels, s['direction'], bar, exit_config, entry, tick)
            if j + 1 >= len(rows) or rows[j + 1]['start'] - bar['start'] > timedelta(minutes=10):
                reason, price, exit_time = 'DATA_GAP_EXIT', bar['close'] - sign * (half + slip), bar['t']
                break
            j += 1
        gross = (price - entry) * sign * mult
        fees = 2 * fill.fee
        net = gross - fees
        trades.append({'root': s['root'], 'hypothesis': s['hypothesis'], 'variant': s['variant'], 'direction': s['direction'],
                       'signal_bar_end': s['bar_end'].isoformat(), 'entry_time': nxt['start'].isoformat(), 'exit_time': exit_time.isoformat(),
                       'entry': round(entry, 6), 'exit': round(price, 6), 'reason': reason, 'gross_usd': round(gross, 4),
                       'fees_usd': fees, 'spread_cost_usd': fill.spread * inst['tick_value'], 'slippage_cost_usd': 2 * fill.slip * inst['tick_value'],
                       'net_usd': round(net, 4), 'mae_usd': round(mae, 2), 'mfe_usd': round(mfe, 2),
                       'hold_seconds': (exit_time - nxt['start']).total_seconds(), 'risk_ticks': s['plan']['risk_ticks'],
                       'signal_id': s['signal_id']})
        net_day += net
        losses = losses + 1 if net < 0 else 0
        free_at = exit_time + timedelta(seconds=r['cooldown_seconds'])
    return trades


def metrics(trades, z=1.96):
    n = len(trades)
    if not n:
        return {'trades': 0, 'net_usd': 0.0}
    nets = [t['net_usd'] for t in trades]
    mean = sum(nets) / n
    sd = sqrt(sum((x - mean) ** 2 for x in nets) / (n - 1)) if n > 1 else 0.0
    se = sd / sqrt(n) if n > 1 else None
    wins = [x for x in nets if x > 0]
    losses = [x for x in nets if x < 0]
    equity = peak = drawdown = 0.0
    for x in nets:
        equity += x
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
    by_day, by_hour, reasons = {}, {}, {}
    for t in trades:
        day = t['entry_time'][:10]
        hour = datetime.fromisoformat(t['entry_time']).astimezone(KST).strftime('%H')
        by_day[day] = round(by_day.get(day, 0) + t['net_usd'], 2)
        by_hour[hour] = round(by_hour.get(hour, 0) + t['net_usd'], 2)
        reasons[t['reason']] = reasons.get(t['reason'], 0) + 1
    return {'trades': n, 'win_rate': round(len(wins) / n, 4), 'net_usd': round(sum(nets), 2), 'mean_net_usd': round(mean, 3),
            'se': round(se, 3) if se is not None else None,
            'ci95': [round(mean - z * se, 3), round(mean + z * se, 3)] if se else None,
            'profit_factor': round(sum(wins) / -sum(losses), 3) if losses else None, 'max_drawdown_usd': round(drawdown, 2),
            'avg_mae_usd': round(sum(t['mae_usd'] for t in trades) / n, 2), 'avg_mfe_usd': round(sum(t['mfe_usd'] for t in trades) / n, 2),
            'avg_hold_seconds': round(sum(t['hold_seconds'] for t in trades) / n, 1),
            'gross_usd': round(sum(t['gross_usd'] for t in trades), 2), 'fees_usd': round(sum(t['fees_usd'] for t in trades), 2),
            'spread_cost_usd': round(sum(t['spread_cost_usd'] for t in trades), 2),
            'slippage_cost_usd': round(sum(t['slippage_cost_usd'] for t in trades), 2),
            'by_day': by_day, 'by_entry_hour_kst': by_hour, 'exit_reasons': reasons, 'days_traded': len(by_day)}


def classify(m, config):
    e = config['edge']
    if m['trades'] >= e['min_oos_trades_verified'] and m.get('ci95') and m['ci95'][0] > 0:
        return 'VERIFIED'
    if m['trades'] >= e['min_oos_trades_fail'] and m.get('ci95') and m['ci95'][1] < 0:
        return 'FAIL'
    return 'INSUFFICIENT'


def score(trades):
    """Selection score on past days only: mean net minus one standard error (needs >= 5 trades)."""
    n = len(trades)
    if n < 5:
        return None
    nets = [t['net_usd'] for t in trades]
    mean = sum(nets) / n
    sd = sqrt(sum((x - mean) ** 2 for x in nets) / (n - 1))
    return mean - sd / sqrt(n)


def load(args, config):
    discovery = json.loads(Path(args.discovery).read_text(encoding='utf-8'))
    insts, _ = resolve(discovery, config)
    data = {}
    for root in args.roots.split(','):
        inst = insts[root]
        series, report = bars_mod.load_history(Path(args.history) / (root + '.jsonl'), inst['symbol'], inst['exchange_code'])
        rows = build(series)
        days = day_windows(rows, config)
        data[root] = {'inst': inst, 'rows': rows, 'days': days, 'report': {**report, **bars_mod.quality(series)}}
    return data


def grid(hypothesis):
    h_keys, e_keys = list(GRID[hypothesis]), list(GRID['exit'])
    for h_values in product(*(GRID[hypothesis][k] for k in h_keys)):
        for e_values in product(*(GRID['exit'][k] for k in e_keys)):
            yield dict(zip(h_keys, h_values)), dict(zip(e_keys, e_values))


def research(args):
    config = load_config(getattr(args, 'config', None))
    now = datetime.now(UTC)
    out = Path(args.out) if args.out else RESULTS / ('research_' + now.astimezone(KST).strftime('%Y%m%d'))
    out.mkdir(parents=True, exist_ok=True)
    data = load(args, config)
    hypotheses = args.hypotheses.split(',')
    exit_base = config['strategy']['exit']
    cells, report, live_params, oos_signals = {}, {'cells': {}}, {}, {}
    log = out / 'experiments.jsonl'
    for root, d in data.items():
        inst, rows, days = d['inst'], d['rows'], d['days']
        order = sorted(days)
        base_fill = Fill(config, root)
        for hyp in hypotheses:
            table = []                                           # one row per parameter set: {day: trades}, cached signals
            for h_params, e_params in grid(hyp):
                exit_config = {**exit_base, **e_params}
                signals = generate(root, inst, rows, days, config, hyp, h_params, exit_config)
                per_day = {day: simulate_day(signals[day], rows, inst, config, base_fill, exit_config) for day in order}
                table.append({'h': h_params, 'e': e_params, 'signals': signals, 'per_day': per_day, 'exit': exit_config})
                everything = [t for day in order for t in per_day[day]]
                m = metrics(everything)
                append_jsonl(log, {'at': now.isoformat(), 'experiment_id': sha([root, hyp, h_params, e_params, d['report']['source_hash']])[:16],
                                   'root': root, 'hypothesis': hyp, 'statement': REGISTRY[hyp]['statement'], 'falsifier': REGISTRY[hyp]['falsifier'],
                                   'params': {**h_params, **e_params}, 'split': 'ALL_DAYS_IN_SAMPLE_DIAGNOSTIC (never used as evidence)',
                                   'data_hash': d['report']['source_hash'], 'days': len(order), 'trades': m['trades'],
                                   'net_usd': m['net_usd'], 'mean_net_usd': m.get('mean_net_usd'), 'fill': base_fill.label()})
            # ---- expanding walk-forward: parameters for day k come from days < k only ----
            oos, choices, picked_signals = [], [], {}
            for k in range(args.min_train_days, len(order)):
                past = order[:k]
                best, best_score = None, None
                for row in table:
                    sc = score([t for day in past for t in row['per_day'][day]])
                    if sc is not None and (best_score is None or sc > best_score):
                        best, best_score = row, sc
                day = order[k]
                if best is None or best_score <= 0:
                    # no parameter set had a positive risk-adjusted past result: H0 (no trade) for this day
                    choices.append({'day': day.isoformat(), 'decision': 'H0_NO_TRADE', 'best_past_score': best_score})
                    picked_signals[day] = (None, [])
                    continue
                choices.append({'day': day.isoformat(), 'decision': 'TRADE', 'params': {**best['h'], **best['e']},
                                'past_score': round(best_score, 3), 'oos_trades': len(best['per_day'][day])})
                oos += best['per_day'][day]
                picked_signals[day] = (best, best['signals'][day])
            # the same walk-forward but always trading the best past set even when its score is <= 0 (diagnostic of the raw rule)
            forced = []
            for k in range(args.min_train_days, len(order)):
                past = order[:k]
                ranked = [(score([t for day in past for t in row['per_day'][day]]), i) for i, row in enumerate(table)]
                ranked = [x for x in ranked if x[0] is not None]
                row = table[max(ranked)[1]] if ranked else table[0]
                forced += row['per_day'][order[k]]
            m_oos, m_forced = metrics(oos), metrics(forced)
            status = classify(m_forced if m_forced['trades'] else m_oos, config)
            # live parameters: chosen on every recorded day (used for the next session only)
            final_best, final_score = None, None
            for row in table:
                sc = score([t for day in order for t in row['per_day'][day]])
                if sc is not None and (final_score is None or sc > final_score):
                    final_best, final_score = row, sc
            key = root + ':' + hyp
            ci = m_forced.get('ci95')
            cells[key] = {'status': status, 'score': ci[0] if ci else None, 'oos_trades': m_forced['trades'],
                          'oos_mean_net_usd': m_forced.get('mean_net_usd'), 'oos_ci95': ci,
                          'gated_oos_trades': m_oos['trades'], 'gated_oos_net_usd': m_oos['net_usd']}
            live_params[key] = None if final_best is None else {'h': final_best['h'], 'exit': final_best['e'],
                                                                'in_sample_score': round(final_score, 3)}
            # ---- stress on the forced walk-forward selection (same signals, harsher fills) ----
            stress = {}
            def rerun(fill):
                acc = []
                for k in range(args.min_train_days, len(order)):
                    past = order[:k]
                    ranked = [(score([t for day in past for t in row['per_day'][day]]), i) for i, row in enumerate(table)]
                    ranked = [x for x in ranked if x[0] is not None]
                    row = table[max(ranked)[1]] if ranked else table[0]
                    acc += simulate_day(row['signals'][order[k]], rows, inst, config, fill, row['exit'])
                m = metrics(acc)
                return {k2: m.get(k2) for k2 in ('trades', 'net_usd', 'mean_net_usd', 'win_rate')}
            for extra in (0, 1, 2, 3):
                stress['extra_slippage_ticks_%d' % extra] = rerun(Fill(config, root, extra_slip=extra))
            for delay in (1, 3, 10, 20):
                stress['delay_seconds_%d' % delay] = rerun(Fill(config, root, delay=delay))
            for vol in (5, 10):
                stress['min_next_bar_volume_%d' % vol] = rerun(Fill(config, root, min_volume=vol))
            stress['fee_x2'] = rerun(Fill(config, root, fee_mult=2.0))
            report['cells'][key] = {'status': status, 'oos_walk_forward_forced': m_forced, 'oos_walk_forward_gated': m_oos,
                                    'choices': choices, 'stress': stress, 'live_params': live_params[key],
                                    'parameter_sets_tested': len(table), 'fill_model': base_fill.label()}
            with (out / ('oos_trades_' + root + '_' + hyp + '.jsonl')).open('w', encoding='utf-8', newline='\n') as f:
                for t in forced:
                    f.write(json.dumps(t) + '\n')
            oos_signals[key] = forced
    # ---- baselines ----
    all_forced = sorted((t for v in oos_signals.values() for t in v), key=lambda t: t['entry_time'])
    b1, busy_until = [], None
    for t in all_forced:                                           # single position across instruments, first signal wins
        start = datetime.fromisoformat(t['entry_time'])
        if busy_until is None or start >= busy_until:
            b1.append(t)
            busy_until = datetime.fromisoformat(t['exit_time']) + timedelta(seconds=config['risk']['cooldown_seconds'])
    statuses = [c['status'] for c in cells.values()]
    edge_status = 'VERIFIED' if 'VERIFIED' in statuses else ('FAIL' if statuses and all(s == 'FAIL' for s in statuses) else 'INSUFFICIENT')
    days_all = {r: len(d['days']) for r, d in data.items()}
    baselines = {
        'B0_no_trade': {'trades': 0, 'net_usd': 0.0},
        'B1_price_quant': metrics(b1),
        'B2_price_plus_verified_event': {'status': 'IDENTICAL_TO_B1', 'reason': 'no Polymarket market passed lead-lag verification '
                                         '(price history API unavailable from this network: EVENT_API_UNAVAILABLE); H3 never modified a signal'},
        'B3_price_event_llm_filter': {'status': 'NOT_RUN', 'reason': 'run research --llm-env to replay OOS signals through the advisory reviewer'},
        'B4_week03_election_rule': {'status': 'CONTEXT_ONLY_NOT_REPLAYED', 'reason': 'the 2026 Senate market is resolved; the rule in week03/run.py '
                                    '(MCLZ26, Polymarket Senate probability) is not applied to any order here; see week03/README.md for its record'},
    }
    edge = {'generated': stamp(now), 'edge_status': edge_status, 'cells': cells, 'live_params': live_params,
            'data': {r: {'window_days': days_all[r], 'first_bar': d['report']['first_bar'], 'last_bar': d['report']['last_bar'],
                         'source_hash': d['report']['source_hash']} for r, d in data.items()},
            'method': 'expanding walk-forward, min_train_days=%d; fills at next-bar open +/- half spread + slippage; fees on top' % args.min_train_days,
            'verdict': 'NO VERIFIED EDGE' if edge_status != 'VERIFIED' else 'VERIFIED EDGE IN AT LEAST ONE CELL'}
    report.update(edge_status=edge_status, baselines=baselines, registry=REGISTRY, grid=GRID, generated=stamp(now),
                  data_quality={r: d['report'] for r, d in data.items()}, b1_trades=b1)
    from .studies import studies
    report['studies'] = studies(data, config, args.min_train_days)
    if getattr(args, 'llm_env', None):
        from .llm_replay import replay
        baselines['B3_price_event_llm_filter'] = {**replay(b1, data, config, args, out), 'replayed_at': stamp(now)}
    elif (out / 'report.json').is_file():
        # keep the last real-call replay instead of discarding paid evidence on a re-run without --llm-env
        previous = json.loads((out / 'report.json').read_text(encoding='utf-8')).get('baselines', {}).get('B3_price_event_llm_filter', {})
        if previous.get('status') == 'REPLAYED_SMALL_SAMPLE':
            baselines['B3_price_event_llm_filter'] = {**previous, 'carried_over_from_earlier_run': True}
    (out / 'edge.json').write_text(json.dumps(edge, indent=2, default=str), encoding='utf-8')
    (out / 'report.json').write_text(json.dumps(report, indent=2, default=str), encoding='utf-8')
    printable = {'out': str(out), 'edge_status': edge_status, 'verdict': edge['verdict'],
                 'data_days': days_all, 'cells': {k: {'status': v['status'], 'oos_trades': v['oos_trades'], 'oos_mean_net_usd': v['oos_mean_net_usd'],
                                                      'oos_ci95': v['oos_ci95'], 'gated_oos_trades': v['gated_oos_trades'],
                                                      'gated_oos_net_usd': v['gated_oos_net_usd']} for k, v in cells.items()},
                 'B1': {k: baselines['B1_price_quant'].get(k) for k in ('trades', 'win_rate', 'net_usd', 'mean_net_usd', 'ci95', 'profit_factor',
                                                                        'max_drawdown_usd')},
                 'B3': baselines['B3_price_event_llm_filter'] if isinstance(baselines['B3_price_event_llm_filter'], dict) else None}
    return {'printable': printable, 'edge': edge, 'report': report}


def single(args):
    """Fixed default parameters over every recorded day (in-sample diagnostic)."""
    config = load_config(getattr(args, 'config', None))
    data = load(args, config)
    out = {}
    for root, d in data.items():
        for hyp in args.hypotheses.split(','):
            exit_config = config['strategy']['exit']
            signals = generate(root, d['inst'], d['rows'], d['days'], config, hyp, {}, exit_config)
            trades = [t for day in sorted(d['days']) for t in simulate_day(signals[day], d['rows'], d['inst'], config, Fill(config, root), exit_config)]
            m = metrics(trades)
            out[root + ':' + hyp] = {k: m.get(k) for k in ('trades', 'win_rate', 'net_usd', 'mean_net_usd', 'ci95', 'profit_factor',
                                                           'max_drawdown_usd', 'avg_hold_seconds', 'exit_reasons', 'days_traded')}
    return {'note': 'default parameters, all recorded days, in-sample diagnostic only', 'days': {r: len(d['days']) for r, d in data.items()},
            'results': out}
