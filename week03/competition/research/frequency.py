"""Why does H1 trade so rarely? Clause-by-clause pass rates and the signal funnel.

For every entry-eligible completed bar (15:00-17:50 KST) the H1 factor is split into
its AND clauses and each clause is evaluated on its own, for LONG and for SHORT:

* pass rate of each clause, overall and per hour;
* sequential funnel in the written order;
* leave-one-out: bars that pass every clause except this one ("sole blocker");
* first-entry rule: bars where all clauses hold vs the False->True starts that fire;
* what happens to the fired signals (cost gate, position/cooldown, cutoff);
* long/short asymmetry on up days and down days.

Read-only analysis of recorded bars; nothing here changes a trading rule.
"""
from ..common import KST, parse_hm
from ..strategy.hypotheses import LONG, SHORT, WAIT, HypothesisEngine
from . import backtest
from .factors import Factor


def clauses(text):
    return [c.strip() for c in text.split(' and ')]


def eligible(rows, days, config):
    """(day, index) of bars on which an entry may be decided: window start <= bar end, next bar before the cutoff."""
    start, cutoff = parse_hm(config['window']['start']), parse_hm(config['window']['entry_cutoff'])
    out = []
    for day, span in sorted(days.items()):
        for i in span['window']:
            end = rows[i]['t'].astimezone(KST).time()
            if start <= end < cutoff:
                out.append((day, i))
    return out


def clause_table(rows, bars, texts, params):
    factors = [(t, Factor(t)) for t in texts]
    n = len(bars)
    hours = sorted({rows[i]['t'].astimezone(KST).hour for _, i in bars})
    passes = {t: 0 for t in texts}
    unknown = {t: 0 for t in texts}
    by_hour = {t: {h: [0, 0] for h in hours} for t in texts}
    sole = {t: 0 for t in texts}
    funnel = [0] * len(texts)
    all_pass = 0
    all_by_hour = {h: [0, 0] for h in hours}
    flags = []
    for day, i in bars:
        f = rows[i]
        hour = f['t'].astimezone(KST).hour
        results = [fac(f, params) for _, fac in factors]
        ok = [r is True for r in results]
        for (t, _), r, good in zip(factors, results, ok):
            passes[t] += good
            unknown[t] += r is None
            by_hour[t][hour][0] += good
            by_hour[t][hour][1] += 1
        alive = True
        for k, good in enumerate(ok):
            alive = alive and good
            funnel[k] += alive
        failed = [t for (t, _), good in zip(factors, ok) if not good]
        if len(failed) == 1:
            sole[failed[0]] += 1
        everything = not failed
        all_pass += everything
        all_by_hour[hour][0] += everything
        all_by_hour[hour][1] += 1
        flags.append(everything)
    pct = lambda a, b: round(100 * a / b, 2) if b else None
    return {'bars': n, 'all_clauses_pass_bars': all_pass, 'all_clauses_pass_pct': pct(all_pass, n),
            'all_clauses_pass_pct_by_hour': {str(h): pct(*v) for h, v in all_by_hour.items()},
            'clauses': [{'clause': t, 'pass_pct': pct(passes[t], n), 'unknown_bars': unknown[t],
                         'pass_pct_by_hour': {str(h): pct(*v) for h, v in by_hour[t].items()},
                         'sequential_survivors_pct': pct(funnel[k], n),
                         'sole_blocker_bars': sole[t],
                         'all_pass_pct_if_removed': pct(all_pass + sole[t], n)} for k, t in enumerate(texts)]}, flags


def attrition(day_signals, trades, rows, config):
    """Why an actionable signal did not become a trade (same rules as backtest.simulate_day)."""
    from datetime import datetime, timedelta
    cutoff = parse_hm(config['window']['entry_cutoff'])
    cooldown = timedelta(seconds=config['risk']['cooldown_seconds'])
    spans = [(datetime.fromisoformat(t['entry_time']), datetime.fromisoformat(t['exit_time'])) for t in trades]
    taken = {t['signal_id'] for t in trades}
    out = {LONG: {}, SHORT: {}}
    for i, sig in day_signals:
        if sig['signal_id'] in taken:
            continue
        nxt = rows[i + 1] if i + 1 < len(rows) else None
        if nxt is None or nxt['start'] != rows[i]['t']:
            reason = 'NO_CONTIGUOUS_NEXT_BAR'
        elif nxt['start'].astimezone(KST).time() >= cutoff:
            reason = 'AFTER_ENTRY_CUTOFF'
        elif any(a <= nxt['start'] < b for a, b in spans):
            reason = 'ALREADY_IN_POSITION'
        elif any(b <= nxt['start'] < b + cooldown for a, b in spans):
            reason = 'COOLDOWN_AFTER_EXIT'
        else:
            reason = 'DAILY_STOP (loss limit, 3 consecutive losses or 6 trades)'
        bucket = out[sig['direction']]
        bucket[reason] = bucket.get(reason, 0) + 1
    return out


def analyze(data, config):
    out = {}
    h1 = config['strategy']['H1']
    for root, d in data.items():
        rows, days, inst = d['rows'], d['days'], d['inst']
        bars = eligible(rows, days, config)
        fill = backtest.Fill(config, root)
        exit_config = config['strategy']['exit']
        signals = backtest.generate(root, inst, rows, days, config, 'H1', {}, exit_config)
        # every signal including WAIT ones (generate keeps only actionable): run the engine again for the funnel
        raw = {LONG: {'fired': 0, 'wait': {}, 'actionable': 0}, SHORT: {'fired': 0, 'wait': {}, 'actionable': 0}}
        start = parse_hm(config['window']['start'])
        cutoff = parse_hm(config['window']['entry_cutoff'])
        for day, span in days.items():
            engine = HypothesisEngine(root, inst, config, enabled=('H1',))
            for i in range(span['first'], span['window'][-1] + 1):
                for s in engine.on_bar(rows[i]):
                    if not start <= rows[i]['t'].astimezone(KST).time() < cutoff:
                        continue
                    r = raw[s['direction']]
                    r['fired'] += 1
                    if s['decision'] == WAIT:
                        r['wait'][s['wait_reason']] = r['wait'].get(s['wait_reason'], 0) + 1
                    else:
                        r['actionable'] += 1
        trades, lost = [], {LONG: {}, SHORT: {}}
        for day in sorted(days):
            day_trades = backtest.simulate_day(signals[day], rows, inst, config, fill, exit_config)
            trades += day_trades
            for direction, reasons in attrition(signals[day], day_trades, rows, config).items():
                for reason, count in reasons.items():
                    lost[direction][reason] = lost[direction].get(reason, 0) + count
        day_return = {}
        for day, span in days.items():
            window = span['window']
            day_return[day] = rows[window[-1]]['close'] / rows[window[0]]['open'] - 1
        sides = {}
        for direction, key in ((LONG, 'long'), (SHORT, 'short')):
            table, flags = clause_table(rows, bars, clauses(h1[key]), h1['params'])
            runs = starts = 0
            previous_day, previous_flag = None, False
            for (day, i), flag in zip(bars, flags):
                if day != previous_day:
                    previous_flag = False
                if flag and not previous_flag:
                    starts += 1
                runs += flag
                previous_day, previous_flag = day, flag
            traded = [t for t in trades if t['direction'] == direction]
            with_trend = sum(1 for (day, i), flag in zip(bars, flags) if flag and (day_return[day] > 0) == (direction == LONG))
            table.update({
                'first_entry_rule': {'bars_with_all_clauses_true': runs, 'false_to_true_starts': starts,
                                     'bars_suppressed_because_condition_was_already_true': runs - starts,
                                     'mean_run_length_bars': round(runs / starts, 2) if starts else None},
                'signal_funnel': {'fired_in_entry_window': raw[direction]['fired'], 'blocked_by': raw[direction]['wait'],
                                  'actionable': raw[direction]['actionable'], 'traded_in_backtest': len(traded),
                                  'actionable_not_traded_because': lost[direction]},
                'all_true_bars_on_days_moving_the_same_way': with_trend,
                'all_true_bars_on_days_moving_against': runs - with_trend,
                'traded_net_usd': round(sum(t['net_usd'] for t in traded), 2),
            })
            sides[direction] = table
        up = sum(1 for v in day_return.values() if v > 0)
        out[root] = {'days': len(days), 'up_days': up, 'down_days': len(days) - up, 'entry_eligible_bars': len(bars),
                     'default_params': h1['params'], 'LONG': sides[LONG], 'SHORT': sides[SHORT],
                     'trades_per_day_default_params': round(len(trades) / len(days), 2)}
    return out
