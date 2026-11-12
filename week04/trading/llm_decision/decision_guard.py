"""LLM-independent cost, time, liquidity, contract and account guards."""
from datetime import timedelta, timezone
from decimal import Decimal
from .decision_schema import GuardResult, wire
from .decision_logger import digest

KST = timezone(timedelta(hours=9))


def fingerprint(candidate):
    return digest(wire(candidate))


class DecisionGuard:
    def __init__(self, *, max_quote_age_seconds=5, max_account_age_seconds=5,
                 max_market_age_seconds=10, max_contract_age_seconds=86400,
                 max_cost_age_seconds=86400, max_spread_ticks=10, min_volume=1):
        self.quote_age = max_quote_age_seconds
        self.account_age = max_account_age_seconds
        self.market_age = max_market_age_seconds
        self.contract_age = max_contract_age_seconds
        self.cost_age = max_cost_age_seconds
        self.max_spread_ticks, self.min_volume = max_spread_ticks, min_volume

    def check(self, candidate, now, mode, recheck=None):
        c, reasons = candidate, []
        if not c.quant_signal_valid or not c.quant_risk_valid:
            reasons.append('QUANT_RISK_FAILED')
        if not c.signal_time <= now < c.valid_until:
            reasons.append('CANDIDATE_EXPIRED_OR_FUTURE')
        market = recheck.market if recheck else c.market
        if not 0 <= (now - market.observed_at).total_seconds() <= self.market_age:
            reasons.append('STALE_MARKET')
        if not market.beta_stable:
            reasons.append('QUANT_BETA_UNSTABLE')
        quotes = {q.contract_code: q for q in market.quotes}
        if len(quotes) != len(market.quotes) or set(quotes) != {l.instrument.contract_code for l in c.legs}:
            reasons.append('QUOTE_CONTRACT_MISMATCH')
        cost = target = stop_pnl = Decimal('0')
        for leg in c.legs:
            i = leg.instrument
            q = quotes.get(i.contract_code)
            if i.synthetic and mode != 'MOCK':
                reasons.append('SYNTHETIC_CONTRACT')
            if not 0 <= (now-i.verified_at).total_seconds() <= self.contract_age:
                reasons.append('STALE_CONTRACT_VERIFICATION')
            if not 0 <= (now-leg.cost_verified_at).total_seconds() <= self.cost_age:
                reasons.append('STALE_FEE_VERIFICATION')
            today = now.astimezone(KST).date()
            if i.expiry_date <= today:
                reasons.append('EXPIRY_DAY_OR_EXPIRED')
            if i.session_open.astimezone(KST).date() != today or not i.session_open <= now < i.entry_cutoff:
                reasons.append('OUTSIDE_VERIFIED_SESSION')
            if now + timedelta(seconds=c.max_holding_seconds) > i.force_flat_at:
                reasons.append('HOLDING_EXCEEDS_INTRADAY_CUTOFF')
            if not q:
                reasons.append('MISSING_QUOTE')
                continue
            if not (0 <= (now-q.observed_at).total_seconds() <= self.quote_age and
                    q.observed_at <= q.received_at <= now):
                reasons.append('STALE_OR_FUTURE_QUOTE')
            if q.bid >= q.ask or (q.ask-q.bid)/i.tick_size > self.max_spread_ticks + 1e-8:
                reasons.append('INVALID_OR_WIDE_BOOK')
            if min(q.bid_quantity, q.ask_quantity) < leg.quantity or q.volume < self.min_volume:
                reasons.append('INSUFFICIENT_LIQUIDITY')
            for price in (leg.entry_price, leg.target_price, leg.stop_price):
                tick_ratio = Decimal(str(price)) / Decimal(str(i.tick_size))
                if tick_ratio != tick_ratio.to_integral_value():
                    reasons.append('INVALID_ORDER_TICK')
            entry = q.ask if leg.side == 'BUY' else q.bid
            if abs(entry-leg.entry_price) > i.tick_size * leg.slippage_ticks_per_side + 1e-8:
                reasons.append('ENTRY_MOVED_REQUIRES_NEW_CANDIDATE')
            qty, mult = Decimal(leg.quantity), Decimal(str(i.multiplier))
            sign = Decimal(1 if leg.side == 'BUY' else -1)
            # Target/stop are quant-provided executable prices, not midpoint forecasts.
            # Book spread is already paid in executable entry/exit; don't count it twice.
            cost += qty * 2 * (Decimal(str(leg.fee_per_contract_per_side)) +
                    Decimal(str(leg.slippage_ticks_per_side))*Decimal(str(i.tick_size))*mult)
            target += sign * (Decimal(str(leg.target_price))-Decimal(str(entry)))*mult*qty
            stop_pnl += sign * (Decimal(str(leg.stop_price))-Decimal(str(entry)))*mult*qty
        net, loss = target-cost, cost-stop_pnl
        ratio = float(net/loss) if loss > 0 else 0.0
        if net <= 0 or loss <= 0 or ratio < c.min_reward_risk:
            reasons.append('INVALID_NET_REWARD_RISK')
        if loss > Decimal(str(c.max_position_loss_krw)):
            reasons.append('POSITION_LOSS_LIMIT')
        if abs(float(cost)-c.expected_round_trip_cost_krw) > 0.01:
            reasons.append('QUANT_COST_MISMATCH')
        if recheck:
            if recheck.candidate_id != c.candidate_id or recheck.candidate_fingerprint != fingerprint(c):
                reasons.append('RECHECK_CANDIDATE_MISMATCH')
            if not 0 <= (now-recheck.checked_at).total_seconds() <= self.quote_age:
                reasons.append('STALE_QUANT_RECHECK')
            if not recheck.signal_valid or not recheck.risk_valid:
                reasons.append('LATEST_QUANT_RISK_FAILED')
            account = recheck.account
            if not 0 <= (now-account.checked_at).total_seconds() <= self.account_age:
                reasons.append('STALE_ACCOUNT')
            if not all((account.connected, account.margin_ok, account.position_limit_ok, account.flat)) or account.open_orders:
                reasons.append('ACCOUNT_NOT_READY')
            if account.environment != ('SYNTHETIC' if mode == 'MOCK' else 'DEMO'):
                reasons.append('DEMO_ACCOUNT_NOT_VERIFIED')
            if any(account.orderable_quantities.get(l.instrument.contract_code, 0) < l.quantity for l in c.legs):
                reasons.append('ORDERABILITY_FAILED')
        return GuardResult(allowed=not reasons, reasons=sorted(set(reasons)),
            round_trip_cost_krw=float(cost), target_net_pnl_krw=float(net), stop_loss_krw=float(loss),
            reward_risk=ratio, expected_utility_status='QUANT_VERIFIED' if c.estimate_reference else 'NOT_ESTIMATED')


def forced_position_action(position, now):
    # Called on EVERY position event/timer, before any model invocation or cached KEEP.
    if position.one_leg_filled:
        return 'RECOVER_LEGS', 'ONE_LEG_FILLED'
    if position.stop_triggered or position.quant_invalidation_triggered:
        return 'FORCE_EXIT', 'QUANT_STOP_OR_INVALIDATION'
    if position.position_anomaly:
        return 'FORCE_EXIT', 'POSITION_ANOMALY'
    if now >= position.opened_at + timedelta(seconds=position.candidate.max_holding_seconds) or any(
            now >= leg.instrument.force_flat_at for leg in position.candidate.legs):
        return 'FORCE_EXIT', 'TIME_EXIT'
    return 'NONE', ''
