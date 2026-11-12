"""Quantity-aware, path-dependent replay of the recorded signals.

replay_day mirrors research/backtest.simulate_day line for line (same fill model, same exit order,
same daily rules) and adds what a larger order changes: P&L and fees scale with quantity, slippage
depends on quantity, and the entry checks of the live order port (execution/broker._authorize and
execution/machine.entry_guard / manage) can block or cut a trade. With Policy.baseline() the output
equals simulate_day exactly; that equality is asserted against the committed ledgers.
"""
from datetime import timedelta
import hashlib

from ..common import KST, parse_hm
from ..strategy.hypotheses import LONG, exit_levels, trail

BLOCKS = ('STRATEGY_LOSS_LIMIT', 'CONSECUTIVE_LOSS_STOP', 'MAX_TRADES_PER_DAY', 'POSITION_LIMIT', 'QUOTE_SIZE',
          'NOTIONAL_CAP', 'MARGIN_INSUFFICIENT', 'RISK_BUDGET_TOO_SMALL', 'PLANNED_LOSS_OVER_LIMIT')


class Account:
    """NH DEMO account facts used by the entry checks (values measured on 2026-11-12)."""

    def __init__(self, equity_usd, usdkrw, margins):
        self.equity_usd, self.usdkrw = float(equity_usd), float(usdkrw)
        self.margins = {k: float(v) for k, v in margins.items()}


class Policy:
    """One sizing experiment. Everything that differs between experiments lives here."""

    def __init__(self, name, quantity, *, loss_limit_usd, intratrade_limit=False, max_gross_krw=None, max_contracts=None,
                 margin_check=False, slip=None, quote_pass=None, seed=0, risk_per_trade_usd=None, stop_extra_ticks=0,
                 max_planned_loss_usd=None, partial=None, adaptive_cap=5, fill_fn=None):
        self.name, self.quantity = name, quantity                    # quantity: int, or 'ADAPTIVE'
        self.loss_limit_usd = float(loss_limit_usd)
        self.intratrade_limit = intratrade_limit                      # machine.manage: realized + unrealized <= -limit closes the trade
        self.max_gross_krw, self.max_contracts = max_gross_krw, max_contracts
        self.margin_check, self.slip, self.quote_pass, self.seed = margin_check, slip, quote_pass, seed
        self.risk_per_trade_usd, self.stop_extra_ticks = risk_per_trade_usd, stop_extra_ticks
        self.max_planned_loss_usd = max_planned_loss_usd                # risk-based position limit: q * (stop + costs) per trade
        self.partial = partial                                        # (probability, fraction): entry fills only part of the order
        self.adaptive_cap = adaptive_cap
        # fill_fn(root, side, quantity, signal_id, seed) -> (filled, extra_ticks, children[(bar_offset, qty, extra_ticks)]):
        # an execution model for large orders (partial fills, several book levels, child orders over later bars)
        self.fill_fn = fill_fn

    @classmethod
    def baseline(cls, config):
        """The committed 1-contract backtest: no extra checks, config slippage."""
        return cls('baseline_1', 1, loss_limit_usd=config['risk']['strategy_loss_limit_usd'])

    def stop_ticks(self, root):
        """Extra ticks lost when a stop fills late: a number, or {root: ticks}."""
        return self.stop_extra_ticks.get(root, 0) if isinstance(self.stop_extra_ticks, dict) else self.stop_extra_ticks

    def slip_ticks(self, root, quantity, fill):
        return fill.slip if self.slip is None else self.slip(root, quantity)

    def quote_ok(self, root, side, quantity, signal_id):
        if self.quote_pass is None:
            return True
        digest = hashlib.sha256(('%s|%s|%s' % (self.seed, signal_id, quantity)).encode()).digest()
        return int.from_bytes(digest[:8], 'big') / 2 ** 64 < self.quote_pass(root, side, quantity)

    def filled(self, quantity, signal_id):
        """Entry quantity actually filled (the live machine cancels the rest and manages what filled)."""
        if self.partial is None or quantity <= 1:
            return quantity
        probability, fraction = self.partial
        digest = hashlib.sha256(('partial|%s|%s|%s' % (self.seed, signal_id, quantity)).encode()).digest()
        if int.from_bytes(digest[:8], 'big') / 2 ** 64 < probability:
            return max(1, int(quantity * fraction))
        return quantity


def per_contract(signal, inst, fill, slip_ticks):
    """(planned stop loss, round-trip cost) in USD for one contract."""
    risk = signal['plan']['risk_ticks'] * inst['tick_value']
    cost = 2 * fill.fee + (fill.spread + 2 * slip_ticks) * inst['tick_value']
    return risk, cost


def adaptive_quantity(policy, signal, inst, fill, account, price, net_day, cap=5):
    """floor(risk budget / (stop distance value + round-trip cost)), then cut by cap, notional, margin, remaining budget."""
    quantity, reasons = 0, []
    for candidate in range(cap, 0, -1):                              # slippage depends on quantity, so search downward
        risk, cost = per_contract(signal, inst, fill, policy.slip_ticks(inst['root'], candidate, fill))
        if candidate * (risk + cost + policy.stop_ticks(inst['root']) * inst['tick_value']) <= policy.risk_per_trade_usd:
            quantity = candidate
            break
    if not quantity:
        return 0, ['RISK_PER_TRADE']
    if policy.max_gross_krw is not None:
        limit = int(policy.max_gross_krw // (price * inst['multiplier'] * account.usdkrw))
        if limit < quantity:
            quantity, reasons = limit, reasons + ['NOTIONAL']
    if policy.margin_check:
        limit = int((account.equity_usd + net_day - 100) // account.margins[inst['root']])
        if limit < quantity:
            quantity, reasons = limit, reasons + ['MARGIN']
    while quantity >= 1:                                             # remaining strategy loss budget
        risk, cost = per_contract(signal, inst, fill, policy.slip_ticks(inst['root'], quantity, fill))
        if quantity * (risk + cost + policy.stop_ticks(inst['root']) * inst['tick_value']) <= policy.loss_limit_usd + net_day:
            break
        quantity, reasons = quantity - 1, reasons + ['REMAINING_BUDGET']
    return max(quantity, 0), sorted(set(reasons))


def replay_day(day_signals, config, policy, account):
    """Trades and blocked entries for one day.

    day_signals: time-ordered dicts {'i', 's', 'rows', 'inst', 'fill', 'exit'}; they may mix roots
    (one position at a time, shared daily state), which is how the live loop runs.
    """
    w = config['window']
    cutoff, flatten = parse_hm(w['entry_cutoff']), parse_hm(w['flatten'])
    r = config['risk']
    trades, blocked, free_at, net_day, losses = [], [], None, 0.0, 0
    for item in day_signals:
        i, s, rows, inst, fill, exit_config = (item[k] for k in ('i', 's', 'rows', 'inst', 'fill', 'exit'))
        if i + 1 >= len(rows):
            continue
        nxt = rows[i + 1]
        if free_at is not None and nxt['start'] < free_at:
            continue                                               # still in a position or cooling down
        if nxt['start'] != rows[i]['t'] or nxt['start'].astimezone(KST).time() >= cutoff:
            continue                                               # no contiguous next bar, or past the entry cutoff
        note = {'signal_id': s['signal_id'], 'root': s['root'], 'entry_time': nxt['start'].isoformat()}
        if net_day <= -policy.loss_limit_usd:
            blocked.append({**note, 'reason': 'STRATEGY_LOSS_LIMIT'})
            continue
        if losses >= r['max_consecutive_losses']:
            blocked.append({**note, 'reason': 'CONSECUTIVE_LOSS_STOP'})
            continue
        if len(trades) >= r['max_trades_per_day']:
            blocked.append({**note, 'reason': 'MAX_TRADES_PER_DAY'})
            continue
        if nxt['volume'] < fill.min_volume:
            continue
        tick, mult = inst['tick'], inst['multiplier']
        sign = 1 if s['direction'] == LONG else -1
        side = 'BUY' if sign == 1 else 'SELL'
        half = fill.spread / 2 * tick
        base = nxt['open'] + (nxt['close'] - nxt['open']) * fill.delay / 60
        cuts, decision = [], None
        if callable(policy.quantity):                               # a sizing policy decides per signal
            quantity, decision = policy.quantity({'item': item, 'signal': s, 'inst': inst, 'fill': fill, 'account': account,
                                                  'price': base + sign * half, 'net_day': net_day, 'losses': losses,
                                                  'trades_today': len(trades), 'policy': policy})
            if quantity < 1:
                blocked.append({**note, 'reason': decision.get('block', 'SIZE_ZERO'), 'decision': decision})
                continue
        elif policy.quantity == 'ADAPTIVE':
            quantity, cuts = adaptive_quantity(policy, s, inst, fill, account, base + sign * half, net_day, cap=policy.adaptive_cap)
            if quantity < 1:
                blocked.append({**note, 'reason': 'RISK_BUDGET_TOO_SMALL', 'cuts': cuts})
                continue
        elif isinstance(policy.quantity, dict):                    # a fixed quantity per root, e.g. {'MGC': 1, 'MCL': 2}
            quantity = policy.quantity[s['root']]
        else:
            quantity = policy.quantity
        if policy.max_contracts is not None and quantity > policy.max_contracts:
            blocked.append({**note, 'reason': 'POSITION_LIMIT', 'quantity': quantity})
            continue
        if not policy.quote_ok(s['root'], side, quantity, s['signal_id']):
            blocked.append({**note, 'reason': 'QUOTE_SIZE', 'quantity': quantity})
            continue
        if policy.max_planned_loss_usd is not None:
            risk_usd, cost_usd = per_contract(s, inst, fill, policy.slip_ticks(s['root'], quantity, fill))
            if quantity * (risk_usd + cost_usd + policy.stop_ticks(s['root']) * inst['tick_value']) > policy.max_planned_loss_usd:
                blocked.append({**note, 'reason': 'PLANNED_LOSS_OVER_LIMIT', 'quantity': quantity})
                continue
        ordered = quantity
        slip_ticks = policy.slip_ticks(s['root'], ordered, fill)
        slip = slip_ticks * tick
        entry = base + sign * (half + slip)
        notional = (base + sign * half + sign * tick) * mult * quantity * account.usdkrw      # live limit price: touch plus one tick
        if policy.max_gross_krw is not None and notional > policy.max_gross_krw:
            blocked.append({**note, 'reason': 'NOTIONAL_CAP', 'quantity': quantity, 'notional_krw': round(notional)})
            continue
        margin = account.margins[s['root']] * quantity
        if policy.margin_check and account.equity_usd + net_day < margin + 100:
            blocked.append({**note, 'reason': 'MARGIN_INSUFFICIENT', 'quantity': quantity})
            continue
        quantity = policy.filled(quantity, s['signal_id'])            # checks above used the ordered quantity
        children = None
        if policy.fill_fn is not None:
            quantity, extra, children = policy.fill_fn(s['root'], side, ordered, s['signal_id'], policy.seed)
            if quantity < 1:
                blocked.append({**note, 'reason': 'NOT_FILLED', 'quantity': ordered})
                continue
            slip_ticks = fill.slip + extra
            slip = slip_ticks * tick
            entry = base + sign * (half + slip)
            if children and any(off for off, _, _ in children):     # child orders on later bars: volume-weighted entry
                legs = [(rows[min(i + 1 + off, len(rows) - 1)]['open'] + sign * (half + (fill.slip + x) * tick), qty) for off, qty, x in children]
                entry = sum(px * qty for px, qty in legs) / sum(qty for _, qty in legs)
        margin = account.margins[s['root']] * quantity
        assert nxt['start'] >= s['bar_end'], 'lookahead: entry bar starts before the signal bar closed'
        # Stop and target sit where the 1-contract run puts them (from the entry at the config slippage). Extra
        # slippage for size only worsens the fill prices; otherwise tick rounding of an off-grid average entry
        # would move the levels by up to half a tick and hide the slippage effect behind rounding noise.
        reference = base + sign * (half + fill.slip * tick)
        levels = exit_levels(s, reference, tick)
        guard = None
        if policy.intratrade_limit:
            guard = entry - sign * (policy.loss_limit_usd + net_day) / (mult * quantity)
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
            stop_level, stop_reason = levels['stop'], ('TRAILING_STOP' if levels.get('trailing') else 'STOP')
            if guard is not None and (guard - stop_level) * sign > 0:
                stop_level, stop_reason = guard, 'STRATEGY_LOSS_LIMIT'
            if (exit_side_low - stop_level) * sign <= 0:
                worst_open = bar['open'] - sign * half
                level = min(stop_level, worst_open) if sign == 1 else max(stop_level, worst_open)
                reason, price, exit_time = stop_reason, level - sign * (slip + policy.stop_ticks(s['root']) * tick), bar['t']
                break
            if (exit_side_high - levels['target']) * sign >= 0:
                reason, price, exit_time = 'TARGET', levels['target'] - sign * slip, bar['t']
                break
            if (bar['t'] - nxt['start']).total_seconds() >= exit_config['max_holding_seconds']:
                reason, price, exit_time = 'MAX_HOLDING', bar['close'] - sign * (half + slip), bar['t']
                break
            levels = trail(levels, s['direction'], bar, exit_config, reference, tick)
            if j + 1 >= len(rows) or rows[j + 1]['start'] - bar['start'] > timedelta(minutes=10):
                reason, price, exit_time = 'DATA_GAP_EXIT', bar['close'] - sign * (half + slip), bar['t']
                break
            j += 1
        gross = (price - entry) * sign * mult * quantity
        fees = 2 * fill.fee * quantity
        net = gross - fees
        risk_usd, cost_usd = per_contract(s, inst, fill, slip_ticks)
        trades.append({'root': s['root'], 'hypothesis': s['hypothesis'], 'variant': s['variant'], 'direction': s['direction'],
                       'signal_bar_end': s['bar_end'].isoformat(), 'entry_time': nxt['start'].isoformat(), 'exit_time': exit_time.isoformat(),
                       'entry': round(entry, 6), 'exit': round(price, 6), 'reason': reason, 'gross_usd': round(gross, 4),
                       'fees_usd': fees, 'spread_cost_usd': fill.spread * inst['tick_value'] * quantity,
                       'slippage_cost_usd': round(2 * slip_ticks * inst['tick_value'] * quantity, 4),
                       'net_usd': round(net, 4), 'mae_usd': round(mae * quantity, 2), 'mfe_usd': round(mfe * quantity, 2),
                       'hold_seconds': (exit_time - nxt['start']).total_seconds(), 'risk_ticks': s['plan']['risk_ticks'],
                       'signal_id': s['signal_id'], 'quantity': quantity, 'slip_ticks': round(slip_ticks, 4),
                       'notional_krw': round(notional), 'margin_usd': margin,
                       'planned_loss_usd': round(quantity * (risk_usd + cost_usd), 2),
                       'budget_before_usd': round(policy.loss_limit_usd + net_day, 2), 'size_cuts': cuts,
                       'ordered_quantity': ordered, 'realized_before_usd': round(net_day, 4),
                       'decision': decision, 'children': children})
        net_day += net
        losses = losses + 1 if net < 0 else 0
        free_at = exit_time + timedelta(seconds=r['cooldown_seconds'])
    return trades, blocked


def summarize(trades, blocked, *, equity_usd, live_limit_usd, live_cap_krw):
    """The comparison metrics of the report for one experiment."""
    nets = [t['net_usd'] for t in trades]
    equity = peak = drawdown = 0.0
    for x in nets:
        equity += x
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
    by_day = {}
    for t in trades:
        by_day[t['entry_time'][:10]] = by_day.get(t['entry_time'][:10], 0.0) + t['net_usd']
    reasons = {}
    for b in blocked:
        reasons[b['reason']] = reasons.get(b['reason'], 0) + 1
    overshoot = [(-t['net_usd']) - t['planned_loss_usd'] for t in trades if t['reason'] == 'STOP' and t['net_usd'] < 0]
    return {
        'trades': len(trades), 'net_usd': round(sum(nets), 2), 'mean_net_usd': round(sum(nets) / len(nets), 3) if nets else 0.0,
        'win_rate': round(sum(1 for x in nets if x > 0) / len(nets), 4) if nets else None,
        'max_drawdown_usd': round(drawdown, 2), 'worst_day_usd': round(min(by_day.values()), 2) if by_day else 0.0,
        'worst_trade_usd': round(min(nets), 2) if nets else 0.0,
        'max_planned_loss_usd': max((t['planned_loss_usd'] for t in trades), default=0.0),
        'return_pct': round(100 * sum(nets) / equity_usd, 4),
        'max_margin_usd': max((t['margin_usd'] for t in trades), default=0.0),
        'max_notional_krw': max((t['notional_krw'] for t in trades), default=0),
        'days_over_live_loss_limit': sum(1 for v in by_day.values() if v < -live_limit_usd),
        'trades_over_live_notional_cap': sum(1 for t in trades if t['notional_krw'] > live_cap_krw),
        'trades_planned_loss_over_budget': sum(1 for t in trades if t['planned_loss_usd'] > t['budget_before_usd']),
        'max_stop_overshoot_usd': round(max(overshoot), 2) if overshoot else 0.0,
        'blocked_total': len(blocked), 'blocked': reasons, 'days_traded': len(by_day),
        'mean_quantity': round(sum(t['quantity'] for t in trades) / len(trades), 3) if trades else 0.0}
