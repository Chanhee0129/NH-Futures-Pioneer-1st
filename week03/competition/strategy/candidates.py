"""Research candidates for a higher-frequency entry structure. NOT used by the live runner.

    H1S   mandatory trend core + auxiliary score (replaces the all-AND H1 condition)
    H1C   continuation: re-entries while the trend core holds
          trigger 1  pullback into the EMA9 zone that resumes in trend direction
          trigger 2  momentum expansion: new 15-bar extreme close on volume
    H1SC  H1C triggers gated by the auxiliary score
    H2R   breakout with re-confirmation (research only; the FAIL H2 rule stays disabled)

CandidateEngine subclasses the live HypothesisEngine so stops, targets, the cost gate and the
signal format are identical; only the entry condition differs. Like the live engine it sees
completed bars only and keeps no knowledge of quotes after the bar close. LONG and SHORT are
exact mirrors of each other.
"""
import json
from pathlib import Path

from ..common import ROOT
from ..research.factors import Factor
from .hypotheses import LONG, SHORT, HypothesisEngine

NAMES = ('H1S', 'H1C', 'H1SC', 'H2R')


def load_candidates(path=None):
    return json.loads((Path(path) if path else ROOT / 'config' / 'candidates.json').read_text(encoding='utf-8'))


class CandidateEngine(HypothesisEngine):
    def __init__(self, root, instrument, config, *, overrides=None, enabled=('H1C',), candidates=None):
        overrides = overrides or {}
        super().__init__(root, instrument, config, overrides=overrides, enabled=tuple(h for h in enabled if h in ('H1', 'H2')))
        c = candidates or load_candidates()
        self.candidates_enabled = tuple(h for h in enabled if h in NAMES)
        self.core = {LONG: Factor(c['core']['long']), SHORT: Factor(c['core']['short'])}
        self.aux = {LONG: [Factor(t) for t in c['aux']['long']], SHORT: [Factor(t) for t in c['aux']['short']]}
        self.aux_params = {**c['aux']['params'], **overrides.get('aux', {})}
        self.params = {h: {**c[h]['params'], **overrides.get(h, {})} for h in NAMES}
        for h in NAMES:
            self.exits[h] = {**self.exit, **overrides.get('exit_' + h, {})}
        self.f_break = {LONG: Factor('close > hh30 and vol_q >= brk_vol'), SHORT: Factor('close < ll30 and vol_q >= brk_vol')}
        self._reset()

    def _reset(self):
        self.score_previous = {LONG: False, SHORT: False}
        self.trend = {d: {'bars': 0, 'pulled': 0, 'swing': None, 'last_signal_n': None} for d in (LONG, SHORT)}
        self.trend_sc = {d: {'bars': 0, 'pulled': 0, 'swing': None, 'last_signal_n': None} for d in (LONG, SHORT)}
        self.h2r = None

    def score(self, f, direction):
        return sum(1 for factor in self.aux[direction] if factor(f, self.aux_params) is True)

    def on_bar(self, f, *, spread_ticks=None):
        spread = self.config['costs']['spread_ticks'][self.root] if spread_ticks is None else spread_ticks
        out = []
        ready = f['ready'] and f['vol_q'] is not None and f['ema21_5m'] is not None and f['rv60'] is not None
        if not ready:
            self._reset()
        else:
            previous = self.previous
            for direction in (LONG, SHORT):
                core = self.core[direction](f, {}) is True
                score = self.score(f, direction) if core else 0
                if 'H1S' in self.candidates_enabled:
                    active = core and score >= self.params['H1S']['min_score']
                    if active and not self.score_previous[direction]:
                        out.append(self._candidate(f, 'H1S', 'core_plus_score_%d' % score, direction, spread,
                                                   ['trend core (EMA9/21 on 1 and 5 minutes)', 'auxiliary score %d of %d' % (score, len(self.aux[direction]))]))
                    self.score_previous[direction] = active
                for name, state in (('H1C', self.trend), ('H1SC', self.trend_sc)):
                    if name in self.candidates_enabled:
                        signal = self._continuation(f, previous, name, direction, core, score, state[direction], spread)
                        if signal:
                            out.append(signal)
            if 'H2R' in self.candidates_enabled:
                signal = self._h2r(f, previous, spread)
                if signal:
                    out.append(signal)
        out += super().on_bar(f, spread_ticks=spread_ticks)          # live H1/H2 if enabled; also stores self.previous
        return out

    def _candidate(self, f, hypothesis, variant, direction, spread, reasons, structural=None):
        sign = 1 if direction == LONG else -1
        if structural is None:
            structural = f['ema21'] - sign * 0.25 * f['atr']
        return self._signal(f, hypothesis, variant, direction, structural, reasons, spread)

    def _continuation(self, f, previous, name, direction, core, score, s, spread):
        p = self.params[name]
        sign = 1 if direction == LONG else -1
        if not core or previous is None:
            s.update(bars=0, pulled=0, swing=None)
            return None
        s['bars'] += 1
        # pullback: the bar's adverse extreme reaches the EMA9 zone while the close keeps the EMA21 side
        touch = f['low'] if direction == LONG else f['high']
        if (touch - f['ema9']) * sign <= p['pullback_atr'] * f['atr'] and (f['close'] - f['ema21']) * sign > 0:
            s['pulled'] = p['pullback_window']
            s['swing'] = touch if s['swing'] is None else (min(s['swing'], touch) if direction == LONG else max(s['swing'], touch))
        elif s['pulled']:
            s['pulled'] -= 1
            if not s['pulled']:
                s['swing'] = None
        if s['bars'] < p['min_trend_bars']:
            return None
        if s['last_signal_n'] is not None and f['n'] - s['last_signal_n'] < p['min_gap_bars']:
            return None
        if name == 'H1SC' and score < p['min_score']:
            return None
        variant = structural = None
        resumed = (f['close'] - previous['high' if direction == LONG else 'low']) * sign > 0 and (f['ret1'] or 0) * sign > 0
        if p['triggers'] in (1, 3) and s['pulled'] and s['swing'] is not None and resumed \
                and (f['vol_q'] or 0) >= self.aux_params['vol_min'] and (touch - s['swing']) * sign >= 0:
            variant, structural = 'pullback_resume', s['swing'] - sign * 0.25 * f['atr']
        elif p['triggers'] in (2, 3):
            extreme = f['hh15'] if direction == LONG else f['ll15']
            if extreme is not None and (f['close'] - extreme) * sign > 0 and (f['vol_q'] or 0) >= p['expansion_vol'] \
                    and (f['macd_hist'] or 0) * sign > 0:
                variant = 'momentum_expansion'
        if not variant:
            return None
        s.update(last_signal_n=f['n'], pulled=0, swing=None)
        reasons = ['trend core held for %d bars' % s['bars'],
                   'pullback into the EMA9 zone resumed beyond the prior bar' if variant == 'pullback_resume'
                   else 'new 15-bar extreme close with volume quantile >= %.2f' % p['expansion_vol']]
        if name == 'H1SC':
            reasons.append('auxiliary score %d >= %d' % (score, p['min_score']))
        return self._candidate(f, name, variant, direction, spread, reasons, structural)

    def _h2r(self, f, previous, spread):
        p = self.params['H2R']
        if self.h2r is None:
            for direction in (LONG, SHORT):
                sign = 1 if direction == LONG else -1
                level = f['hh30'] if direction == LONG else f['ll30']
                if self.f_break[direction](f, p) is True and self.core[direction](f, {}) is True \
                        and (f['close'] - f['vwap']) * sign > 0 and (f['close'] - level) * sign <= p['max_extension_atr'] * f['atr']:
                    self.h2r = {'direction': direction, 'level': level, 'n': f['n'], 'atr': f['atr'], 'break_close': f['close'],
                                'retested': False, 'bar_end': f['t']}
                    break
            return None                                               # never the breakout bar
        a = self.h2r
        sign = 1 if a['direction'] == LONG else -1
        age = f['n'] - a['n']
        touch = f['low'] if a['direction'] == LONG else f['high']
        # the retest must HOLD: any trade through the level by more than hold_atr cancels the setup
        if age > p['max_wait_bars'] or (touch - a['level']) * sign < -p['hold_atr'] * a['atr']:
            self.h2r = None
            return None
        if (touch - a['level']) * sign <= 0.5 * a['atr']:
            a['retested'] = True
        confirmed = (a['retested'] and age >= p['min_wait_bars'] and (f['close'] - a['break_close']) * sign > 0
                     and (f['vol_q'] or 0) >= p['confirm_vol'] and self.core[a['direction']](f, {}) is True)
        if not confirmed:
            return None
        self.h2r = None
        structural = a['level'] - sign * p['hold_atr'] * a['atr']
        return self._candidate(f, 'H2R', 'break_retest_reconfirm', a['direction'], spread, [
            '30-minute break at %s in the 5-minute trend direction, not over-extended' % a['level'],
            'retest held the level and the bar closed beyond the breakout close on volume',
            'breakout bar ended ' + a['bar_end'].isoformat()], structural)
