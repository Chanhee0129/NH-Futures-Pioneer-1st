from dataclasses import dataclass
from datetime import time,timedelta,date
from decimal import Decimal,ROUND_CEILING,ROUND_FLOOR
from week05_old.models import KST,instant,finite


@dataclass(frozen=True)
class Limits:
    max_contracts: int = 1
    loss_per_trade: float = 25
    loss_per_day: float = 75
    entries_per_day: int = 3
    max_holding_minutes: int = 30
    max_notional: float = 10000
    max_spread_ticks: float = 3
    safety_buffer_usd: float = 1


def limits_for_instrument(instrument):
    if instrument.product=='6B':
        return Limits(loss_per_trade=250,loss_per_day=750,max_notional=100000)
    return Limits()


def limit_price(quote,side,instrument,protection_ticks=1):
    tick=Decimal(str(instrument.tick))
    price=Decimal(str(quote.ask if side=='LONG' else quote.bid))
    price+=tick*protection_ticks*(1 if side=='LONG' else -1)
    return float((price/tick).to_integral_value(rounding=ROUND_CEILING if side=='LONG' else ROUND_FLOOR)*tick)


def check_entry(candidate,event,instrument,quote,state,edge,cost,now,limits=Limits(),allow_synthetic=False,*,require_edge=True,allow_research_demo=False,allow_standard_gbp=False):
    now=instant(now); local=now.astimezone(KST)
    if instrument.product!='M6B' and not (instrument.product=='6B' and allow_standard_gbp):return 'UNVALIDATED_INSTRUMENT_RISK'
    if instrument.expiry is None:return 'EXPIRY_NOT_VERIFIED'
    if local.date()>=date.fromisoformat(instrument.expiry)-timedelta(days=2):return 'EXPIRY_BUFFER'
    if limits.max_contracts<1:return 'CONTRACT_LIMIT'
    if not event.event_time+timedelta(minutes=3)<=now<=event.event_time+timedelta(minutes=30):return 'EVENT_ENTRY_WINDOW'
    if local.time().replace(tzinfo=None)>=time(17,30):return 'ENTRY_CUTOFF'
    if local.date()!=event.event_time.astimezone(KST).date():return 'EVENT_DATE_MISMATCH'
    if candidate.signal_time>now or now-candidate.signal_time>timedelta(seconds=15):return 'STALE_OR_FUTURE_SIGNAL'
    if quote.symbol!=instrument.symbol or not quote.valid(now):return 'INVALID_OR_STALE_QUOTE'
    if (quote.ask-quote.bid)/instrument.tick>limits.max_spread_ticks+1e-8:return 'WIDE_SPREAD'
    if state.get('blocked') or state.get('pending'):return 'ORDER_STATE_UNKNOWN'
    if state.get('position',0):return 'POSITION_ALREADY_OPEN'
    if not state.get('reconciled') or not state.get('ownership_ok'):return 'ACCOUNT_NOT_RECONCILED'
    if not finite(state.get('day_pnl'),state.get('unrealized',0)):return 'UNKNOWN_ACCOUNT_RISK'
    if state['day_pnl']+state.get('unrealized',0)<=-limits.loss_per_day:return 'DAILY_LOSS_LIMIT'
    if state.get('entries_today',limits.entries_per_day)>=limits.entries_per_day:return 'DAILY_ENTRY_LIMIT'
    if candidate.holding_minutes>limits.max_holding_minutes:return 'HOLD_LIMIT'
    if candidate.target_ticks*instrument.tick_value<=cost+limits.safety_buffer_usd:return 'TARGET_BELOW_COST_BUFFER'
    if limit_price(quote,candidate.side,instrument)*instrument.multiplier>limits.max_notional:return 'NOTIONAL_LIMIT'
    loss=candidate.stop_ticks*instrument.tick_value+cost
    if loss>limits.loss_per_trade or loss>limits.loss_per_day+state['day_pnl']+state.get('unrealized',0):return 'TRADE_LOSS_LIMIT'
    if require_edge or not (allow_synthetic or allow_research_demo):
        if edge is None or not edge.permits(candidate,cost,limits.safety_buffer_usd,now,allow_synthetic):
            return 'UNVERIFIED_OR_INSUFFICIENT_EDGE'
    return 'PASS'
