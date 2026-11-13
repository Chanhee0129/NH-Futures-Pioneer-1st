"""Contract count for one entry: fixed (default, unchanged behaviour) or ATR risk budget (opt-in).

ATR_RISK (Turtle-style volatility scaling expressed as a per-trade dollar risk budget):

    risk_budget     = min(equity * risk_fraction, remaining_daily_loss, trade_risk_cap_usd)
    unit_risk       = stop_ticks * tick_value                        # the plan's real stop (ATR or structure, 8-40 ticks)
                    + 2 * fee + spread_ticks * tick_value            # round-trip cost, counted once
                    + (2 * slippage_ticks + extra_slippage_ticks) * tick_value
    N_risk          = floor(risk_budget / unit_risk)
    N_final         = max(0, min(N_risk, N_margin, N_liquidity, N_notional, N_position, N_hypothesis, hard_cap))

* The stop distance is already ATR-scaled by the hypothesis plan; nothing here scales by ATR a second time.
* With extra_slippage_ticks = 0, unit_risk equals the plan's own `risk_usd` (no cost counted twice).
* 0 is a normal answer (no trade). It is never rounded up to 1. Any missing, non-finite or non-positive
  input gives 0 with the reason (fail closed).
* Nothing from an LLM enters the calculation; H3 is capped by its own per-hypothesis limit (default 1).
"""
from dataclasses import dataclass, field, asdict
from decimal import Decimal
from math import floor, isfinite
import json
from pathlib import Path

HARD_CAP_MAX = 5


def _num(x):
    if isinstance(x, Decimal):
        x = float(x)
    if isinstance(x, str):
        x = float(x)
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not isfinite(x):
        raise ValueError('NOT_A_NUMBER')
    return float(x)


@dataclass
class SizingInputs:
    hypothesis: str
    stop_ticks: float
    tick_value_usd: float
    fee_per_side_usd: float
    spread_ticks: float
    slippage_ticks: float
    equity_usd: float
    realized_net_usd: float
    daily_loss_limit_usd: float
    margin_per_contract_usd: float
    orderable_cash_usd: float
    top_of_book_qty: float
    price: float
    multiplier: float
    usdkrw: float
    max_gross_krw: float
    max_contracts_config: int
    open_contracts: int = 0
    unrealized_usd: float = 0.0
    open_risk_usd: float = 0.0


@dataclass
class SizingDecision:
    contracts: int
    binding: str
    reason: str = ''
    components: dict = field(default_factory=dict)

    def record(self):
        return asdict(self)


def risk_size(inp: SizingInputs, p: dict) -> SizingDecision:
    """Pure function. `p` is the ATR_RISK parameter block (see config/sizing.json)."""
    try:
        positive = {k: _num(getattr(inp, k)) for k in ('stop_ticks', 'tick_value_usd', 'equity_usd', 'daily_loss_limit_usd',
                                                         'margin_per_contract_usd', 'price', 'multiplier', 'usdkrw', 'max_gross_krw')}
        nonneg = {k: _num(getattr(inp, k)) for k in ('fee_per_side_usd', 'spread_ticks', 'slippage_ticks', 'orderable_cash_usd',
                                                       'top_of_book_qty', 'open_risk_usd')}
        signed = {k: _num(getattr(inp, k)) for k in ('realized_net_usd', 'unrealized_usd')}
        params = {k: _num(p[k]) for k in ('risk_fraction', 'trade_risk_cap_usd', 'extra_slippage_ticks', 'top_of_book_fraction',
                                          'margin_buffer_usd')}
        hard_cap = int(p['hard_cap'])
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        return SizingDecision(0, 'INPUT', 'SIZING_INPUT_INVALID:' + type(exc).__name__ + ':' + str(exc)[:40])
    bad = [k for k, v in positive.items() if v <= 0] + [k for k, v in nonneg.items() if v < 0]
    bad += [k for k in ('risk_fraction', 'trade_risk_cap_usd', 'top_of_book_fraction') if params[k] <= 0]
    bad += ['extra_slippage_ticks'] if params['extra_slippage_ticks'] < 0 else []
    if bad or not 0 <= hard_cap <= HARD_CAP_MAX or not isinstance(inp.max_contracts_config, int) or inp.open_contracts < 0:
        return SizingDecision(0, 'INPUT', 'SIZING_INPUT_INVALID:' + ','.join(bad or ['caps']))
    tv = positive['tick_value_usd']
    round_trip = 2 * nonneg['fee_per_side_usd'] + nonneg['spread_ticks'] * tv
    slippage = (2 * nonneg['slippage_ticks'] + params['extra_slippage_ticks']) * tv
    stop_risk = positive['stop_ticks'] * tv
    unit_risk = stop_risk + round_trip + slippage
    remaining = positive['daily_loss_limit_usd'] + signed['realized_net_usd'] + min(signed['unrealized_usd'], 0.0) - nonneg['open_risk_usd']
    budget = min(positive['equity_usd'] * params['risk_fraction'], remaining, params['trade_risk_cap_usd'])
    per_hyp = (p.get('max_contracts_by_hypothesis') or {}).get(inp.hypothesis, 0)
    notional = positive['price'] * positive['multiplier'] * positive['usdkrw']
    caps = {
        'risk': floor(budget / unit_risk + 1e-9) if budget > 0 else 0,
        'margin': floor(max(nonneg['orderable_cash_usd'] - params['margin_buffer_usd'], 0.0) / positive['margin_per_contract_usd'] + 1e-9),
        'liquidity': floor(nonneg['top_of_book_qty'] * params['top_of_book_fraction'] + 1e-9),
        'notional': floor(positive['max_gross_krw'] / notional + 1e-9),
        'position': max(inp.max_contracts_config - inp.open_contracts, 0),
        'hypothesis': int(per_hyp),
        'hard_cap': hard_cap,
    }
    binding = min(caps, key=lambda k: (caps[k], list(caps).index(k)))
    n = max(0, min(caps.values()))
    comps = {'risk_budget_usd': round(budget, 2), 'remaining_daily_loss_usd': round(remaining, 2), 'unit_risk_usd': round(unit_risk, 2),
             'stop_risk_usd': round(stop_risk, 2), 'round_trip_cost_usd': round(round_trip, 2), 'slippage_buffer_usd': round(slippage, 2),
             'notional_krw_per_contract': round(notional), 'caps': caps}
    return SizingDecision(n, binding, '' if n else 'SIZING_ZERO:' + binding.upper(), comps)


def load_sizing(path=None):
    """None -> FIXED (the unchanged behaviour: every entry uses risk.max_contracts)."""
    if not path:
        return {'mode': 'FIXED'}
    cfg = json.loads(Path(path).read_text(encoding='utf-8'))
    if cfg.get('mode') not in ('FIXED', 'ATR_RISK'):
        raise ValueError('SIZING_MODE_INVALID')
    if cfg['mode'] == 'ATR_RISK':
        p = cfg['atr_risk']
        if not 0 <= int(p['hard_cap']) <= HARD_CAP_MAX:
            raise ValueError('SIZING_HARD_CAP_OUT_OF_RANGE')
        if int((p.get('max_contracts_by_hypothesis') or {}).get('H3', 0)) > 1:
            raise ValueError('SIZING_H3_ABOVE_ONE_CONTRACT_NOT_VALIDATED')
    return cfg


class Sizer:
    """Live adapter: gathers the inputs from the account, the book and the machine, then calls risk_size()."""

    def __init__(self, config, sizing=None):
        self.config, self.sizing = config, sizing or {'mode': 'FIXED'}
        self.mode = self.sizing['mode']

    def quantity(self, signal, *, broker, demo, machine, instrument):
        if self.mode == 'FIXED':
            return self.config['risk']['max_contracts'], {'mode': 'FIXED', 'contracts': self.config['risk']['max_contracts']}
        p = self.sizing['atr_risk']
        try:
            snap = demo.snapshot()
            dep = snap['deposit']
            book = broker.book(signal['symbol'], wait_seconds=5)
            side_qty = book['ask_qty'] if signal['direction'] == 'LONG' else book['bid_qty']
            price = book['ask'] if signal['direction'] == 'LONG' else book['bid']
            spread_ticks = float((Decimal(str(book['ask'])) - Decimal(str(book['bid']))) / Decimal(str(instrument['tick'])))
            c, r = self.config['costs'], self.config['risk']
            inp = SizingInputs(
                hypothesis=signal['hypothesis'], stop_ticks=signal['plan']['risk_ticks'], tick_value_usd=instrument['tick_value'],
                fee_per_side_usd=c['fee_per_side_usd'], spread_ticks=spread_ticks, slippage_ticks=c['slippage_ticks'],
                equity_usd=dep.get('tot_acc_aset_wth_amt'), realized_net_usd=machine.data['realized_net_usd'],
                daily_loss_limit_usd=r['strategy_loss_limit_usd'], margin_per_contract_usd=(getattr(demo, 'margins', {}) or {}).get(instrument['root']),
                orderable_cash_usd=dep.get('ord_psb_amt'), top_of_book_qty=side_qty, price=price, multiplier=instrument['multiplier'],
                usdkrw=dep.get('ref_exrt'), max_gross_krw=r['max_gross_krw'], max_contracts_config=int(r['max_contracts']),
                open_contracts=sum(abs(v) for v in (snap.get('positions') or {}).values()))
        except Exception as exc:                               # missing data or a failed read: no trade
            return 0, {'mode': 'ATR_RISK', 'contracts': 0, 'binding': 'INPUT',
                       'reason': 'SIZING_DATA_UNAVAILABLE:' + type(exc).__name__ + ':' + str(exc)[:60]}
        d = risk_size(inp, p)
        return d.contracts, {'mode': 'ATR_RISK', **d.record(), 'inputs': {k: (str(v) if isinstance(v, Decimal) else v)
                                                                            for k, v in asdict(inp).items()}}
