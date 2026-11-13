"""Supplemental loss/session limits; the original accept_decision still rechecks costs."""
from datetime import timedelta
from typing import Literal
from pydantic import AwareDatetime, Field
from week04.trading.llm_decision.decision_schema import Contract, Positive, Instrument, GuardResult
from week04.trading.llm_decision.decision_logger import instant
from week04.trading.llm_decision.assets import candidate_identity, matches_company

class CashSpreadRiskPolicy(Contract):
    policy_basis: Literal['manual_verified', 'native_quant'] = 'manual_verified'
    provenance: dict = Field(default_factory=dict)
    max_position_loss_krw: Positive | None = None
    min_reward_risk: Positive | None = None
    instruments: list[Instrument] = []
    cost_verified_at: AwareDatetime | None = None
    cost_reference: str | None = None


def cash_spread_guard(candidate, config, snapshot, now, policy, mode):
    """Recompute native midpoint-basis costs/target/stop; do not double count spread."""
    from opportunity.models import PairSnapshot
    row = snapshot if isinstance(snapshot, PairSnapshot) else PairSnapshot.from_dict(snapshot)
    company = candidate_identity(candidate)
    reasons = []
    native_quant = policy.policy_basis == 'native_quant'
    if native_quant:
        from opportunity.llm_runtime_context import runtime_policy_issues
        reasons.extend(runtime_policy_issues(policy, config, candidate, row, now))
    start, end = instant(candidate['created_at']), instant(candidate['expires_at'])
    if not start <= now < end:
        reasons.append('CANDIDATE_EXPIRED_OR_FUTURE')
    if mode not in {'MOCK', 'SHADOW'}:
        reasons.append('ORDER_MODE_NOT_SUPPORTED')
    if (candidate['data_kind'] == 'synthetic' or row.data_kind == 'synthetic') and mode != 'MOCK':
        reasons.append('SYNTHETIC_DATA')
    if row.source != candidate['source'] or ('synthetic' in {row.data_kind, candidate['data_kind']} and
                                            row.data_kind != candidate['data_kind']):
        reasons.append('DATA_PROVENANCE_CHANGED')
    if not candidate['model']['ready'] or not candidate['sizing']['ready'] or not candidate['trade_estimate']['ready']:
        reasons.append('QUANT_NOT_READY')
    if candidate['direction'] not in {'SHORT_SPREAD', 'LONG_SPREAD'}:
        raise ValueError('Unknown spread direction')
    expected_sides = ['SELL', 'BUY'] if candidate['direction'] == 'SHORT_SPREAD' else ['BUY', 'SELL']
    if len(candidate['legs']) != 2 or [l['side'] for l in candidate['legs']] != expected_sides:
        raise ValueError('Quant direction/legs mismatch')
    cash, cost, gross_notional = 0., 0., 0.
    dates = []
    for index, (leg, quote, instrument) in enumerate(zip(candidate['legs'], (row.naver, row.index),
                                                       (config.naver, config.index))):
        if leg['symbol'] != quote.symbol or quote.symbol != instrument.symbol or leg['multiplier'] != instrument.multiplier:
            raise ValueError('Quant contract/multiplier mismatch')
        if type(leg['quantity']) is not int or not 0 < leg['quantity'] <= instrument.max_contracts:
            raise ValueError('Invalid quant quantity')
        if any(x is None for x in (quote.bid, quote.ask, quote.bid_qty, quote.ask_qty, quote.quote_time)):
            raise ValueError('Missing quote/cost metadata')
        fee = instrument.fee_at(quote.ask)
        if fee is None:
            raise ValueError('Missing fee metadata')
        bid_tick, ask_tick = instrument.tick_at(quote.bid), instrument.tick_at(quote.ask)
        if bid_tick is None or ask_tick is None:
            raise ValueError('Missing quote tick rule')
        effective_tick = max(bid_tick, ask_tick)
        if not 0 <= (now-quote.quote_time).total_seconds() < min(5.0, config.max_quote_age_seconds) or quote.quote_time > row.observed_at:
            reasons.append('STALE_OR_FUTURE_QUOTE')
        if quote.bid >= quote.ask:
            reasons.append('INVALID_BOOK')
        if (quote.bid_qty if leg['side'] == 'SELL' else quote.ask_qty) < leg['quantity']:
            reasons.append('INSUFFICIENT_DEPTH')
        if any(abs(price/tick-round(price/tick)) > 1e-6
               for price, tick in ((quote.bid, bid_tick), (quote.ask, ask_tick))):
            reasons.append('INVALID_TICK_PRICE')
        dates.append(quote.quote_time)
        scale = leg['quantity']*instrument.multiplier
        cash += (1 if index == 0 else -1)*scale*(quote.bid+quote.ask)/2
        cost += scale*(quote.ask-quote.bid) + 2*config.slippage_ticks*scale*effective_tick + 2*leg['quantity']*fee
        gross_notional += scale*quote.ask
        if mode != 'MOCK' and not native_quant:
            verified = next((i for i in policy.instruments if i.contract_code == leg['symbol']), None)
            if verified is None:
                reasons.append('CONTRACT_SESSION_NOT_VERIFIED')
            else:
                from week04.trading.llm_decision.decision_guard import KST
                allowed_roles = {'NAVER', 'STOCK'} if index == 0 else {'INDEX'}
                if (verified.synthetic or verified.role not in allowed_roles or
                        verified.multiplier != instrument.multiplier or verified.tick_size != effective_tick or
                        verified.contract_month != str(leg['contract_month']).replace('-', '') or
                        verified.expiry_date.isoformat() != leg['expiry_date']):
                    reasons.append('CONTRACT_VERIFICATION_MISMATCH')
                if index == 0 and not matches_company(verified.product_name, company['asset_id']):
                    reasons.append('CONTRACT_COMPANY_MISMATCH')
                if verified.expiry_date <= now.astimezone(KST).date():
                    reasons.append('EXPIRY_DAY_OR_EXPIRED')
                if not 0 <= (now-verified.verified_at).total_seconds() <= 86400:
                    reasons.append('STALE_CONTRACT_VERIFICATION')
                if not verified.session_open <= now < verified.entry_cutoff:
                    reasons.append('OUTSIDE_VERIFIED_SESSION')
                if now+timedelta(seconds=config.max_holding_seconds) > verified.force_flat_at:
                    reasons.append('HOLDING_EXCEEDS_VERIFIED_SESSION')
    if abs((dates[0]-dates[1]).total_seconds()) > config.max_quote_skew_seconds:
        reasons.append('QUOTE_TIME_SKEW')
    if not 0 <= (now-row.naver.bar_end).total_seconds() <= config.max_bar_age_seconds:
        reasons.append('STALE_BAR')
    if gross_notional > config.max_gross_notional:
        reasons.append('GROSS_NOTIONAL_LIMIT')
    flatten_at = instant(candidate['risk_plan']['flatten_at'])
    holding_until = now + timedelta(seconds=config.max_holding_seconds)
    if native_quant:
        # max_holding_seconds는 최대치다. 당일 청산 시각이 더 이르면 실행기가
        # 먼저 청산하므로 남은 장중 구간만 보유 계획에 포함한다.
        holding_until = min(holding_until, flatten_at)
    if holding_until > flatten_at or holding_until <= now:
        reasons.append('HOLDING_EXCEEDS_DAY')
    if not native_quant and (policy.max_position_loss_krw is None or policy.min_reward_risk is None):
        reasons.append('RISK_LIMITS_NOT_CONFIGURED')
    if mode != 'MOCK' and not native_quant and (not policy.cost_reference or policy.cost_verified_at is None or
                          not 0 <= (now-policy.cost_verified_at).total_seconds() <= 86400):
        reasons.append('COST_NOT_VERIFIED')
    sign = 1 if candidate['direction'] == 'SHORT_SPREAD' else -1
    net = sign*(cash-candidate['frozen_spread']['target_cash_spread'])-cost
    loss = sign*(candidate['frozen_spread']['stop_cash_spread']-cash)+cost
    ratio = net/loss if loss > 0 else 0.
    # Native candidates use the same cost switch before review and after approval.
    # With native cost filtering off, all conditional PnL figures are diagnostic only.
    filter_estimated_profit = not native_quant or config.cost_filter_enabled
    if (filter_estimated_profit and
            (loss <= 0 or net <= 0 or
             (policy.min_reward_risk is not None and ratio < policy.min_reward_risk))):
        reasons.append('INVALID_NET_REWARD_RISK')
    if policy.max_position_loss_krw is not None and loss > policy.max_position_loss_krw:
        reasons.append('POSITION_LOSS_LIMIT')
    if now == start and abs(cost-candidate['trade_estimate']['round_trip_cost']) > 0.01:
        reasons.append('QUANT_COST_MISMATCH')
    return GuardResult(allowed=not reasons, reasons=sorted(set(reasons)), round_trip_cost_krw=cost,
        target_net_pnl_krw=net, stop_loss_krw=loss, reward_risk=ratio, expected_utility_status='NOT_ESTIMATED')
