"""H3 decision for one completed futures bar: Polymarket probability change -> LONG / SHORT / WAIT.

Conditions (every evaluation records which ones held and the first that failed):
  A  a real probability change: two recorder observations `w` minutes apart, |delta| >= threshold(w),
     enough observations inside the window, the move is recent, and the 5-minute change does not reverse it
  B  data quality: latest observation fresh, Gamma bid/ask spread small, liquidity large, probability not at an extreme
  C  relevance: Claude says the event is DIRECT for this asset
  D  economics: Claude gives a clear transmission path and a LONG/SHORT direction (UNKNOWN is never traded)
  E  the futures price already moved the expected way over the same window (completed bars only)
  F  expected reward covers costs (the live cost gate: reward >= 2 x round-trip fees, spread and slippage)
  G  account risk limits: checked later by the order machine and the broker at order time
Several markets moving the same asset the opposite way is a conflict and gives WAIT.
"""
import json
from datetime import datetime, timedelta
from math import log
from pathlib import Path

from ..common import ROOT
from ..strategy.hypotheses import LONG, SHORT, WAIT, HypothesisEngine

FLIP = {LONG: SHORT, SHORT: LONG}


def load_h3_config(path=None):
    return json.loads((Path(path) if path else ROOT / 'config' / 'h3.json').read_text(encoding='utf-8'))


def futures_return(rows_by_end, f, minutes):
    """log(close now / close `minutes` earlier) from completed bars, or None if that bar is missing."""
    past = rows_by_end.get(f['t'] - timedelta(minutes=minutes))
    return None if past is None else log(f['close'] / past['close'])


CONFIDENCE = {'LOW': 'HIGH', 'MEDIUM': 'MEDIUM', 'HIGH': 'LOW'}          # model uncertainty -> confidence


def view_record(market_id, info, asset, view, change, direction):
    """Claude's usable view in the operator's structure. Built only from a view that passed validation (DIRECT, clear
    transmission, LONG/SHORT, uncertainty not HIGH, cited evidence ids); anything else never reaches this point."""
    return {'market_id': market_id, 'event_summary': '%s: YES %+.1f pp in %d min (%.3f -> %.3f)' % (
                info.get('question'), 100 * change['delta'], change['minutes'], change['p_past'], change['p_now']),
            'affected_asset': asset, 'direction_if_yes_rises': view['direction'], 'expected_direction': direction,
            'transmission_mechanism': view['thesis'], 'supporting_evidence': view.get('supporting_evidence'),
            'counter_evidence': view['counter_thesis'], 'relevance': view['relevance'],
            'confidence': CONFIDENCE.get(view['uncertainty'], 'LOW'), 'valid_until': view.get('valid_until'),
            'analysed_question': view.get('analysed_question')}


class H3Engine(HypothesisEngine):
    def __init__(self, root, instrument, config, h3_config, reader, analyst):
        super().__init__(root, instrument, config, enabled=())
        self.h3, self.reader, self.analyst = h3_config, reader, analyst
        self.exits['H3'] = {**self.exit, **h3_config.get('exit', {})}
        self.last_candidate = {}                 # (market_id, direction) -> bar time of the last candidate

    def markets(self):
        return {mid: info for mid, info in self.reader.markets.items() if self.root in (info.get('roots') or [])}

    def evaluate(self, f, rows_by_end, now, *, spread_ticks=None):
        """(decision records for every market, actionable H3 signals after conflict handling)."""
        spread = self.config['costs']['spread_ticks'][self.root] if spread_ticks is None else spread_ticks
        decisions, candidates = [], []
        for market_id, info in sorted(self.markets().items()):
            d = self._one(market_id, info, f, rows_by_end, now, spread)
            decisions.append(d)
            if d.get('signal') is not None:
                candidates.append(d)
        directions = {d['signal']['direction'] for d in candidates}
        if len(directions) > 1:
            for d in candidates:
                d.update(decision=WAIT, reason='EVENT_CONFLICT_BETWEEN_MARKETS', conflict_with=[c['market_id'] for c in candidates if c is not d])
                d['signal'] = None
            return decisions, []
        if not candidates:
            return decisions, []
        best = max(candidates, key=lambda d: abs(d['change']['delta']) / d['threshold'])
        for d in candidates:
            if d is not best:
                d.update(decision=WAIT, reason='SUPERSEDED_BY_STRONGER_EVENT:' + best['market_id'])
                d['signal'] = None
        self.last_candidate[(best['market_id'], best['signal']['direction'])] = f['t']
        return decisions, [best['signal']]

    def _one(self, market_id, info, f, rows_by_end, now, spread):
        h = self.h3
        d = {'market_id': market_id, 'question': info.get('question'), 'outcome': (info.get('outcomes') or ['Yes'])[0],
             'asset': self.root, 'symbol': self.instrument['symbol'], 'bar_end': f['t'].isoformat(), 'evaluated_at': now.isoformat(),
             'conditions': {}, 'decision': WAIT, 'signal': None, 'edge_status': 'UNVERIFIED'}

        def wait(reason, **extra):
            d.update(reason=reason, **extra)
            return d
        # ---- 0: identity and market status (before any probability is used) ----
        outcomes = info.get('outcomes') or []
        if not outcomes or str(outcomes[0]).strip().lower() != 'yes':
            return wait('B_OUTCOME_NOT_YES', outcomes=outcomes)          # prices[0] is the YES probability only for Yes/No markets
        end = info.get('end_date')
        try:
            end_dt = datetime.fromisoformat(str(end).replace('Z', '+00:00')) if end else None
        except ValueError:
            end_dt = None
        if end_dt is None or end_dt.tzinfo is None:
            return wait('B_MARKET_END_UNKNOWN', end_date=end)
        if end_dt <= now:
            return wait('B_MARKET_EXPIRED', end_date=end)
        latest = self.reader.latest(market_id, now)
        if latest is None:
            return wait('NO_OBSERVATION')
        if latest.get('market_id') not in (None, market_id):
            return wait('B_MARKET_ID_MISMATCH', observed_id=latest.get('market_id'))
        if latest.get('closed') or latest.get('active') is False:
            return wait('B_MARKET_CLOSED_OR_INACTIVE')
        d['observation'] = {k: latest.get(k) for k in ('p', 'best_bid', 'best_ask', 'spread', 'liquidity', 'volume_24h', 'updated_at')}
        d['observation']['received_at'] = latest['t'].isoformat()
        # ---- A: a real probability change ----
        changes = {w: self.reader.change(market_id, now, w) for w in h['windows_minutes']}
        d['changes_pp'] = {str(w): (None if c is None else round(100 * c['delta'], 2)) for w, c in changes.items()}
        if all(c is None for c in changes.values()):
            span = self.reader.history_span(market_id, now)
            return wait('A_NO_PAST_OBSERVATION', history_minutes=None if span is None else round((span[1] - span[0]).total_seconds() / 60, 1))
        chosen = None
        for w in h['windows_minutes']:
            c = changes[w]
            threshold = h['min_change_pp'][str(w)] / 100
            if c is None or abs(c['delta']) < threshold:
                continue
            if c['observations_in_window'] < h['min_coverage'] * w:
                d['conditions']['A_coverage_%d' % w] = False
                continue
            chosen, d['threshold'] = c, threshold
            break
        if chosen is None:
            d['conditions']['A'] = False
            return wait('A_NO_PROBABILITY_MOVE')
        d['change'] = {k: (v.isoformat() if hasattr(v, 'isoformat') else v) for k, v in chosen.items()}
        short = changes.get(5)
        if short is not None and chosen['minutes'] != 5 and short['delta'] * chosen['delta'] < 0 and \
                abs(short['delta']) >= h['reversal_fraction'] * h['min_change_pp']['5'] / 100:
            return wait('A_PROBABILITY_REVERSAL')
        moved = self.reader.last_move(market_id, now)
        if moved is None or (now - moved).total_seconds() > h['fresh_move_seconds']:
            return wait('A_MOVE_NOT_FRESH', last_move=None if moved is None else moved.isoformat())
        # The threshold must be crossed now, not earlier: if the same window already showed the move one freshness period
        # ago, this is an old event (a small new tick would otherwise re-arm it, e.g. after a restart at 15:00).
        earlier = self.reader.change(market_id, chosen['t_now'] - timedelta(seconds=h['fresh_move_seconds']), chosen['minutes'])
        if earlier is not None and abs(earlier['delta']) >= d['threshold'] and earlier['delta'] * chosen['delta'] > 0:
            return wait('A_EVENT_ALREADY_SEEN', earlier_delta_pp=round(100 * earlier['delta'], 2), earlier_at=earlier['t_now'].isoformat())
        d['conditions']['A'] = True
        # ---- B: data quality ----
        age = (now - latest['t']).total_seconds()
        bid, ask = latest.get('best_bid'), latest.get('best_ask')
        width = (ask - bid) if bid is not None and ask is not None else latest.get('spread')
        lo, hi = h['probability_range']
        if age > h['max_observation_age_seconds']:
            return wait('B_OBSERVATION_STALE', observation_age_seconds=round(age, 1))
        if width is None or width > h['max_spread']:
            return wait('B_EVENT_SPREAD_WIDE', event_spread=width)
        if (latest.get('liquidity') or 0) < h['min_liquidity_usd']:
            return wait('B_EVENT_LIQUIDITY_LOW')
        if not lo <= latest['p'] <= hi or latest.get('closed'):
            return wait('B_PROBABILITY_EXTREME_OR_CLOSED')
        d['conditions']['B'] = True
        d['observation_age_seconds'] = round(age, 1)
        # ---- C, D: Claude's transmission view ----
        view, reason = self.analyst.view(market_id, self.root, now, question=info.get('question'))
        if view is None:
            return wait('CD_' + reason)
        d['conditions']['C'] = d['conditions']['D'] = True
        direction = view['direction'] if chosen['delta'] > 0 else FLIP[view['direction']]
        d['llm'] = {k: view.get(k) for k in ('direction', 'relevance', 'thesis', 'counter_thesis', 'uncertainty', 'validity_window_minutes')}
        d['claude_view'] = view_record(market_id, info, self.root, view, chosen, direction)
        d['direction'] = direction
        # ---- E: futures confirmation ----
        ret = futures_return(rows_by_end, f, chosen['minutes'])
        if ret is None:
            return wait('E_FUTURES_HISTORY_MISSING')
        signed = ret if direction == LONG else -ret
        d['futures_return_bp'] = round(1e4 * ret, 2)
        if signed <= h['futures_confirm_min_return']:
            return wait('E_FUTURES_NOT_CONFIRMING')
        d['conditions']['E'] = True
        if not f['ready'] or not f['atr']:
            return wait('FEATURES_NOT_READY')
        last = self.last_candidate.get((market_id, direction))
        if last is not None and (f['t'] - last).total_seconds() < h['dedupe_minutes'] * 60:
            return wait('DUPLICATE_EVENT_SIGNAL', previous_candidate_bar=last.isoformat())
        # ---- F: costs (shared live cost gate) ----
        sign = 1 if direction == LONG else -1
        structural = f['close'] - sign * h['stop_atr'] * f['atr']
        reasons = ['%s: YES probability %+.1f pp in %d min (%.3f -> %.3f), real observations only' % (
                       info.get('question'), 100 * chosen['delta'], chosen['minutes'], chosen['p_past'], chosen['p_now']),
                   'Claude: %s if YES rises; %s' % (view['direction'], view['thesis']),
                   'counter: ' + view['counter_thesis'], 'futures %+.1f bp over the same window' % (1e4 * ret),
                   'H3 edge UNVERIFIED']
        s = self._signal(f, 'H3', 'event:' + market_id, direction, structural, reasons, spread)
        s['event'] = {'market_id': market_id, 'question': info.get('question'), 'outcome': d['outcome'], 'window_minutes': chosen['minutes'],
                      'p_past': chosen['p_past'], 'p_now': chosen['p_now'], 'delta_pp': round(100 * chosen['delta'], 2),
                      't_past': chosen['t_past'].isoformat(), 't_observed': chosen['t_now'].isoformat(),
                      'observation_age_seconds': round(age, 1), 'event_spread': width, 'liquidity': latest.get('liquidity'),
                      'llm_direction_if_yes_rises': view['direction'], 'futures_return_bp': round(1e4 * ret, 2)}
        s['edge_status'] = 'UNVERIFIED'
        if s['decision'] == WAIT:
            return wait('F_' + s.get('wait_reason', 'COST_GATE'), plan=s.get('plan'))
        d['conditions']['F'] = True
        d.update(decision=direction, reason='CANDIDATE', signal=s, plan=s['plan'])
        return d

    def path_test_signal(self, f, direction, spread_ticks=None):
        """Explicitly labelled DEMO path test: an H3-format candidate without a real event. Never a strategy signal."""
        spread = self.config['costs']['spread_ticks'][self.root] if spread_ticks is None else spread_ticks
        sign = 1 if direction == LONG else -1
        s = self._signal(f, 'H3', 'h3_path_test', direction, f['close'] - sign * self.h3['stop_atr'] * f['atr'],
                         ['DEMO_H3_PATH_TEST: injected event, not a Polymarket signal'], spread)
        s['event'] = {'market_id': 'TEST', 'question': 'injected path test', 'injected': True}
        s['edge_status'] = 'UNVERIFIED'
        s['purpose'] = 'DEMO_H3_PATH_TEST'
        return s
