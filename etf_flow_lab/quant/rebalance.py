"""H1 — daily-reset exposure adjustment of leveraged / inverse ETFs (accounting approximation).

For a fund with target multiple L and assets A at the last reset, an underlying return r since that reset moves
exposure from L*A to L*A*(1+r) while assets become A*(1+L*r). Restoring exposure L*A*(1+L*r) requires

    dE = L * (L - 1) * A * r

This ignores flows (creations/redemptions), trades already executed intraday, tracking error, swap resets and
fees. It is an *estimate of required adjustment*, never an observed institutional order.

Important structural fact: L*(L-1) >= 0 for every L <= 0 or L >= 1, so for +2x, -1x and -2x funds the required
adjustment always has the SAME sign as r. Reset flow is therefore momentum-signed by construction; the only
information it can add beyond the sign of r is magnitude (assets x leverage) relative to liquidity.
"""
from __future__ import annotations

from dataclasses import dataclass

from etf_flow_lab.quant.contracts import MULTIPLIER

# Execution-share scenarios: what fraction of the required adjustment is executed in futures. The disclosed
# futures share of a creation basket is NOT assumed to equal the execution share; it is one scenario of several.
EXEC_SCENARIOS = ("none", "disclosed_share", "all_futures")


def reset_adjustment(leverage: float, assets: float, ret: float) -> float:
    """Required exposure change in KRW (positive = buy underlying exposure)."""
    return leverage * (leverage - 1.0) * assets * ret


@dataclass(frozen=True)
class FundState:
    etf_code: str
    underlying: str            # e.g. "005930"
    leverage: float            # +2, -1, -2 ...
    assets: float              # KRW net assets at the last reset (previous official NAV x shares)
    futures_share: float | None = None   # disclosed futures notional / total directional notional, in [0, 1]


def futures_contracts(adj_krw: float, futures_price: float, exec_share: float) -> float:
    """Adjustment executed in futures, in contracts (fractional; rounding is the trading engine's job)."""
    if futures_price <= 0:
        raise ValueError("futures price must be positive")
    return adj_krw * exec_share / (futures_price * MULTIPLIER)


def exec_share_for(fund: FundState, scenario: str) -> float | None:
    if scenario == "none":
        return 0.0
    if scenario == "all_futures":
        return 1.0
    if scenario == "disclosed_share":
        return fund.futures_share   # None when no disclosure is available -> caller must treat as missing
    raise ValueError(f"unknown scenario {scenario}")


def aggregate_flow(funds: list[FundState], ret_by_underlying: dict[str, float],
                   price_by_underlying: dict[str, float], scenario: str) -> dict[str, dict]:
    """Net expected futures demand per underlying (contracts and KRW), summed over funds.

    Returns {underlying: {"krw": total adjustment, "contracts": futures contracts or None, "n_funds": k,
    "missing_share": number of funds without a disclosed share}}.
    """
    out: dict[str, dict] = {}
    for f in funds:
        r = ret_by_underlying.get(f.underlying)
        p = price_by_underlying.get(f.underlying)
        if r is None or p is None:
            continue
        adj = reset_adjustment(f.leverage, f.assets, r)
        rec = out.setdefault(f.underlying, {"krw": 0.0, "contracts": 0.0, "n_funds": 0, "missing_share": 0})
        rec["krw"] += adj
        rec["n_funds"] += 1
        share = exec_share_for(f, scenario)
        if share is None:
            rec["missing_share"] += 1
            continue
        rec["contracts"] += futures_contracts(adj, p, share)
    return out


def flow_pressure(contracts: float, reference_volume: float | None) -> float | None:
    """Expected net contracts / liquidity known at signal time (never the full-day volume of the same day)."""
    if reference_volume is None or reference_volume <= 0:
        return None
    return contracts / reference_volume
