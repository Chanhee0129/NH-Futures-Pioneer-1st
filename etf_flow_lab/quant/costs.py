"""Transaction-cost models C0–C4 for KRX single-stock futures (per contract, per side).

Fee inputs (see research/sources/SOURCE_NOTES_KRX.md):
  * NH선물 stock-futures commission is NOT publicly listed. We use 0.0057% of notional (the lowest published
    online rate found, KIS) as C1's base and flag it UNVERIFIED; C4 doubles it.
  * Exchange/related-agency fee 0.0015697% of notional (secondary source).
Spread cost per side = half of the observed quoted spread when a quote snapshot exists, otherwise
`spread_ticks` ticks (C2/C3 assume a one-tick market -> half a tick per side; C4 charges a full tick per side).
The previous project's "whole-day range charged as open slippage" is not used.
"""
from __future__ import annotations

from dataclasses import dataclass

from etf_flow_lab.quant.contracts import MULTIPLIER, tick_size

COMMISSION_RATE = 0.000057       # UNVERIFIED for NH; lowest public online broker rate found
EXCHANGE_FEE_RATE = 0.000015697  # secondary source


@dataclass(frozen=True)
class CostModel:
    name: str
    commission: bool
    spread_ticks: float          # ticks paid per side for crossing the spread
    slippage_ticks: float        # extra adverse ticks per side
    fee_multiplier: float = 1.0
    description: str = ""


MODELS = {
    "C0": CostModel("C0", False, 0.0, 0.0, description="no cost"),
    "C1": CostModel("C1", True, 0.0, 0.0, description="commission + exchange fee only"),
    "C2": CostModel("C2", True, 0.5, 0.0, description="fees + half a one-tick quoted spread per side"),
    "C3": CostModel("C3", True, 0.5, 1.0, description="fees + half spread + 1 tick slippage per side"),
    "C4": CostModel("C4", True, 1.0, 2.0, fee_multiplier=2.0,
                    description="stress: doubled fees, full tick spread, 2 ticks slippage per side"),
}


def cost_per_side(price: float, contracts: int, model: CostModel, quoted_spread: float | None = None) -> float:
    """KRW cost of one side (entry or exit) for |contracts| contracts."""
    q = abs(int(contracts))
    if q == 0:
        return 0.0
    notional = price * MULTIPLIER * q
    fees = (COMMISSION_RATE + EXCHANGE_FEE_RATE) * notional * model.fee_multiplier if model.commission else 0.0
    tick = tick_size(price)
    if model.spread_ticks == 0:
        half_spread = 0.0
    elif quoted_spread is not None:
        half_spread = max(quoted_spread / 2.0, 0.0)
    else:
        half_spread = model.spread_ticks * tick
    slip = model.slippage_ticks * tick
    return fees + (half_spread + slip) * MULTIPLIER * q


def round_trip_cost(entry_price: float, exit_price: float, contracts: int, model: CostModel) -> float:
    return cost_per_side(entry_price, contracts, model) + cost_per_side(exit_price, contracts, model)


def breakeven_ticks(price: float, model: CostModel) -> float:
    """Round-trip cost expressed in ticks of price movement for one contract."""
    rt = round_trip_cost(price, price, 1, model)
    return rt / (tick_size(price) * MULTIPLIER)
