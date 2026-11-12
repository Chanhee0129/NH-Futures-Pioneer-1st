"""H0 WAIT / H1 Trend / H2 Breakout-Pullback / H3 event-conditioned weighting.

One engine per instrument, fed completed 1-minute feature rows in order. The same
object drives the backtest and the live loop, so both see identical signals.
The engine never sees quotes after the bar close, the unfinished bar, or news.
Entry conditions are factor-DSL strings from the config (research/factors.py).

H1 fires on the bar where the trend factor first becomes true (not every bar).
H2 never buys the breakout bar itself: a breakout arms a level, and an entry
needs either a retest that holds (pullback) or several closes beyond the level
ending at a new extreme close (continuation). H3 only re-weights H1/H2 and only
when the event state is EVENT_VERIFIED; otherwise H1/H2 are untouched.
"""
from math import ceil

from ..market.features import public
from ..research.factors import Factor

LONG, SHORT, WAIT = 'LONG', 'SHORT', 'WAIT'


def round_to_tick(price, tick):
    return round(round(price / tick) * tick, 10)


class HypothesisEngine:
    def __init__(self, root, instrument, config, *, overrides=None, enabled=('H1', 'H2')):
        s = config['strategy']
        self.root, self.instrument, self.config = root, instrument, config
        self.enabled = tuple(enabled)
        self.h1 = {**s['H1']['params'], **(overrides or {}).get('H1', {})}
        self.h2 = {**s['H2']['params'], **(overrides or {}).get('H2', {})}
        self.exit = {**s['exit'], **(overrides or {}).get('exit', {})}
        # a research-selected exit set may differ per hypothesis (exit_H1 / exit_H2)
        self.exits = {h: {**self.exit, **(overrides or {}).get('exit_' + h, {})} for h in ('H1', 'H2')}
        self.f_h1 = {LONG: Factor(s['H1']['long']), SHORT: Factor(s['H1']['short'])}
        self.f_h2 = {LONG: Factor(s['H2']['break_long']), SHORT: Factor(s['H2']['break_short'])}
        self.h1_previous = {LONG: False, SHORT: False}
        self.armed = None
        self.previous = None
        self.sequence = 0

    # ---- risk geometry -------------------------------------------------------------
    def _plan(self, f, direction, structural, spread_ticks, exit_config):
        tick, value = self.instrument['tick'], self.instrument['tick_value']
        sign = 1 if direction == LONG else -1
        atr_stop = f['close'] - sign * exit_config['stop_atr'] * f['atr']
        # the more conservative (closer) of the ATR stop and the hypothesis invalidation level
        stop = max(atr_stop, structural) if direction == LONG else min(atr_stop, structural)
        distance = (f['close'] - stop) * sign
        if distance <= 0:
            return None, 'STRUCTURE_ALREADY_INVALID'
        ticks = min(max(ceil(distance / tick - 1e-9), exit_config['min_stop_ticks']), exit_config['max_stop_ticks'])
        costs = self.config['costs']
        cost = 2 * costs['fee_per_side_usd'] + (spread_ticks + 2 * costs['slippage_ticks']) * value
        reward = exit_config['target_r'] * ticks * value
        plan = {'risk_ticks': ticks, 'risk_usd': ticks * value + cost, 'reward_usd': reward, 'cost_usd': cost,
                'target_ticks': int(round(exit_config['target_r'] * ticks)), 'reward_to_cost': reward / cost,
                'stop_basis': 'ATR' if stop == atr_stop else 'STRUCTURE'}
        if plan['reward_to_cost'] < exit_config['min_reward_to_cost']:
            return plan, 'REWARD_BELOW_COST_MULTIPLE'
        return plan, None

    def _signal(self, f, hypothesis, variant, direction, structural, reasons, spread_ticks):
        exit_config = self.exits[hypothesis]
        plan, blocked = self._plan(f, direction, structural, spread_ticks, exit_config)
        self.sequence += 1
        base = {'signal_id': f"{self.root}-{f['t'].strftime('%Y%m%dT%H%M')}-{hypothesis}-{self.sequence}",
                'root': self.root, 'symbol': self.instrument['symbol'], 'hypothesis': hypothesis,
                'variant': variant, 'bar_end': f['t'], 'reference_price': f['close'], 'atr': f['atr'],
                'reasons': reasons, 'features': public(f), 'weight': 1.0, 'event': 'NOT_APPLIED',
                'exit': {k: exit_config[k] for k in ('trail_after_r', 'trail_atr', 'max_holding_seconds')}}
        if blocked:
            return {**base, 'decision': WAIT, 'direction': direction, 'wait_reason': blocked, 'plan': plan}
        return {**base, 'decision': direction, 'direction': direction, 'plan': plan}

    # ---- hypotheses ----------------------------------------------------------------
    def on_bar(self, f, *, spread_ticks=None):
        """Signals produced by the bar that just closed (possibly empty = H0 WAIT)."""
        spread = self.config['costs']['spread_ticks'][self.root] if spread_ticks is None else spread_ticks
        out = []
        if not f['ready'] or f['vol_q'] is None or f['ema21_5m'] is None or f['rv60'] is None:
            self.previous = f
            self.h1_previous = {LONG: False, SHORT: False}
            self.armed = None
            return out
        if 'H1' in self.enabled:
            for direction in (LONG, SHORT):
                now = self.f_h1[direction](f, self.h1) is True
                if now and not self.h1_previous[direction]:
                    sign = 1 if direction == LONG else -1
                    structural = f['ema21'] - sign * 0.25 * f['atr']
                    out.append(self._signal(f, 'H1', 'trend_alignment', direction, structural, [
                        'EMA9/21 and 5-minute EMA aligned', '5/15-minute returns same sign', 'MACD histogram confirms',
                        'price on the trend side of session VWAP', 'volume quantile >= %.2f' % self.h1['vol_min'],
                        'short-horizon volatility not contracting'], spread))
                self.h1_previous[direction] = now
        if 'H2' in self.enabled:
            signal = self._h2(f, spread)
            if signal:
                out.append(signal)
        self.previous = f
        return out

    def _h2(self, f, spread):
        p = self.h2
        if self.armed is None:
            for direction in (LONG, SHORT):
                if self.f_h2[direction](f, p) is True:
                    self.armed = {'direction': direction, 'level': f['hh30'] if direction == LONG else f['ll30'],
                                  'n': f['n'], 'atr': f['atr'], 'held': 0, 'retested': False,
                                  'extreme': f['close'], 'bar_end': f['t']}
                    break
            return None                      # never the breakout bar itself
        a = self.armed
        sign = 1 if a['direction'] == LONG else -1
        level, atr = a['level'], a['atr']
        if f['n'] - a['n'] > p['max_wait_bars'] or (f['close'] - level) * sign < -p['invalid_atr'] * atr:
            self.armed = None                # stale or failed breakout
            return None
        touch = f['low'] if a['direction'] == LONG else f['high']
        if (touch - level) * sign <= p['retest_atr'] * atr:
            a['retested'] = True
        beyond = (f['close'] - level) * sign > 0
        a['held'] = a['held'] + 1 if beyond else 0
        new_extreme = (f['close'] - a['extreme']) * sign > 0
        if new_extreme:
            a['extreme'] = f['close']
        resumed = self.previous is not None and (f['close'] - self.previous['close']) * sign > 0
        variant = None
        if a['retested'] and beyond and resumed and f['n'] - a['n'] >= 2:
            variant = 'pullback_retest'
        elif a['held'] >= p['continuation_bars'] and new_extreme:
            variant = 'continuation'
        if not variant:
            return None
        self.armed = None
        structural = level - sign * p['invalid_atr'] * atr
        return self._signal(f, 'H2', variant, a['direction'], structural, [
            '30-minute range break at %s with volume quantile >= %.2f' % (level, p['brk_vol']),
            'entry only after ' + ('a retest that held the level' if variant == 'pullback_retest'
                                   else '%d closes beyond the level and a new extreme close' % p['continuation_bars']),
            'breakout bar ended ' + a['bar_end'].isoformat()], spread)


def apply_event(signal, event_state):
    """H3: scale an H1/H2 signal only on a verified event; unverified leaves it untouched."""
    out = dict(signal)
    modifier = (event_state or {}).get('modifier')
    if (event_state or {}).get('status') != 'EVENT_VERIFIED' or not modifier:
        out['event'] = (event_state or {}).get('status', 'EVENT_UNVERIFIED')
        return out
    agree = modifier['direction'] == signal['direction']
    strength = min(max(float(modifier['strength']), 0.0), 1.0)
    out['weight'] = signal['weight'] * (1 + strength if agree else 1 - strength)
    out['event'] = 'EVENT_VERIFIED_' + ('SUPPORT' if agree else 'CONTRADICT')
    out['event_evidence_id'] = modifier.get('evidence_id')
    if out['decision'] != WAIT and out['weight'] < 0.5:
        out['decision'], out['wait_reason'] = WAIT, 'H3_VERIFIED_EVENT_CONTRADICTS'
    return out


def exit_levels(signal, entry_price, tick):
    """Stop/target from the ACTUAL fill price, on the tick grid."""
    sign = 1 if signal['direction'] == LONG else -1
    plan = signal['plan']
    return {'stop': round_to_tick(entry_price - sign * plan['risk_ticks'] * tick, tick),
            'target': round_to_tick(entry_price + sign * plan['target_ticks'] * tick, tick),
            'initial_stop': round_to_tick(entry_price - sign * plan['risk_ticks'] * tick, tick)}


def trail(levels, direction, f, exit_config, entry_price, tick):
    """Ratchet the stop behind price once the trade is trail_after_r in profit."""
    sign = 1 if direction == LONG else -1
    risk = abs(entry_price - levels['initial_stop'])
    if (f['close'] - entry_price) * sign < exit_config['trail_after_r'] * risk:
        return levels
    candidate = round_to_tick(f['close'] - sign * exit_config['trail_atr'] * f['atr'], tick)
    better = candidate > levels['stop'] if direction == LONG else candidate < levels['stop']
    return {**levels, 'stop': candidate, 'trailing': True} if better else levels


def select(signals, edge_table, mode, universe):
    """One instrument at a time: pick the best actionable signal, explain the rest.

    mode VERIFIED_ONLY trades only (root, hypothesis) cells whose edge is VERIFIED;
    EXPERIMENTAL_DEMO also allows INSUFFICIENT cells (1 contract, clearly labelled)
    but never a cell whose out-of-sample result is FAIL.
    """
    allowed = {'VERIFIED'} if mode == 'VERIFIED_ONLY' else {'VERIFIED', 'INSUFFICIENT'}
    ranked, rejected = [], []
    for s in signals:
        cell = (edge_table or {}).get(s['root'] + ':' + s['hypothesis'], {'status': 'INSUFFICIENT', 'score': None})
        if s['decision'] == WAIT:
            rejected.append({'signal_id': s['signal_id'], 'reason': s.get('wait_reason', 'WAIT')})
        elif cell['status'] not in allowed:
            rejected.append({'signal_id': s['signal_id'], 'reason': 'EDGE_' + cell['status'] + '_NOT_TRADABLE_IN_' + mode})
        else:
            score = cell.get('score')
            ranked.append(((score if score is not None else float('-inf')) * s['weight'],
                           1 if universe[s['root']]['role'] == 'primary' else 0,
                           s['plan']['reward_to_cost'] * s['weight'], s))
    if not ranked:
        return None, rejected
    ranked.sort(key=lambda x: x[:3], reverse=True)
    for item in ranked[1:]:
        rejected.append({'signal_id': item[3]['signal_id'],
                         'reason': 'LOWER_RANK_THAN_' + ranked[0][3]['signal_id'] + ' (edge score, primary role, reward/cost)'})
    return ranked[0][3], rejected
