"""Disclosed exposure from a Portfolio Deposit File (PDF = 납부자산구성내역, the creation basket).

The PDF lists the basket for ONE creation unit (CU). Holdings are converted to per-CU notional and divided by the
CU's value (NAV per share x CU shares) to obtain exposure ratios. This is the *disclosed basket*, not the fund's
executed trades or real-time position.

Definitions used in this project (our definitions; the paper's exact formula was not accessible):
  stock_exposure    = stock notional in basket / CU value
  futures_exposure  = signed futures notional in basket / CU value   (multiplier 10, price = disclosure-date close)
  total_exposure    = stock_exposure + futures_exposure (+ swap exposure if disclosed)
  futures_share     = |futures notional| / (|stock notional| + |futures notional| + |swap notional|)
  lw_futures_exposure (leverage-weighted disclosed futures exposure) = futures_exposure, which already scales with
                      leverage: a 2x fund entirely in futures has 2.0, a -1x fund entirely in futures has -1.0.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from etf_flow_lab.quant.contracts import MULTIPLIER


@dataclass
class Holding:
    kind: str                 # "STOCK" | "FUTURES" | "SWAP" | "CASH" | "ETF" | "OTHER"
    name: str
    code: str | None
    quantity: float           # shares, contracts (signed: negative = short) or KRW for cash
    price: float | None = None
    value: float | None = None   # KRW value as disclosed (preferred when present)
    multiplier: float | None = None


@dataclass
class Basket:
    etf_code: str
    as_of: str                # disclosure base date (YYYY-MM-DD)
    cu_shares: float          # ETF shares per creation unit
    nav_per_share: float | None
    holdings: list[Holding] = field(default_factory=list)
    source: str = ""


def holding_notional(h: Holding) -> float | None:
    """KRW notional (signed) of one holding."""
    if h.kind == "FUTURES":
        if h.price is None:
            return None
        mult = h.multiplier or MULTIPLIER
        return h.quantity * h.price * mult
    if h.value is not None:
        return h.value
    if h.price is not None:
        return h.quantity * h.price
    if h.kind == "CASH":
        return h.quantity
    return None


def basket_exposure(b: Basket) -> dict:
    """Exposure ratios for one basket. Missing inputs give None, never 0."""
    stock = fut = swap = 0.0
    missing = []
    for h in b.holdings:
        n = holding_notional(h)
        if n is None:
            missing.append(h.name)
            continue
        if h.kind == "STOCK":
            stock += n
        elif h.kind == "FUTURES":
            fut += n
        elif h.kind == "SWAP":
            swap += n
    cu_value = b.nav_per_share * b.cu_shares if b.nav_per_share and b.cu_shares else None
    directional = abs(stock) + abs(fut) + abs(swap)
    out = {"etf_code": b.etf_code, "as_of": b.as_of, "stock_notional": stock, "futures_notional": fut,
           "swap_notional": swap, "cu_value": cu_value, "missing_holdings": missing,
           "futures_share": (abs(fut) / directional) if directional > 0 else None}
    if cu_value:
        out.update(stock_exposure=stock / cu_value, futures_exposure=fut / cu_value,
                   swap_exposure=swap / cu_value, total_exposure=(stock + fut + swap) / cu_value)
    else:
        out.update(stock_exposure=None, futures_exposure=None, swap_exposure=None, total_exposure=None)
    out["lw_futures_exposure"] = out["futures_exposure"]
    return out


def fund_futures_contracts(futures_qty_per_cu: float, shares_outstanding: float, cu_shares: float) -> float:
    """Scale the per-CU futures quantity to the whole fund (assumes the fund mirrors its basket)."""
    if cu_shares <= 0:
        raise ValueError("cu_shares must be positive")
    return futures_qty_per_cu * shares_outstanding / cu_shares
