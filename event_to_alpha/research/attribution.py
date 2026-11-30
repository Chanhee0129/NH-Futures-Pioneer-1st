"""Return and risk attribution for the virtual portfolio. Every breakdown is checked to sum to the portfolio P&L."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
from scipy.optimize import brentq

from event_to_alpha import config as C

KTB_YEARS = {"KTB3": 3, "KTB10": 10}


def ktb_price(y: float, years: int) -> float:
    """KRX KTB futures theoretical price: 5% semiannual coupon, par 100, at yield y (decimal)."""
    n = 2 * years
    d = 1 + y / 2
    return sum(2.5 / d ** i for i in range(1, n + 1)) + 100 / d ** n


def ktb_yield(price: float, years: int) -> float:
    return brentq(lambda y: ktb_price(y, years) - price, -0.05, 0.5)


def ktb_dv01_krw(price: float, years: int, multiplier: float = 1_000_000) -> float:
    """KRW P&L per contract for a 1bp fall in yield."""
    y = ktb_yield(price, years)
    return (ktb_price(y - 1e-4, years) - ktb_price(y, years)) * multiplier


def pnl_attribution(trades: pd.DataFrame, events: dict[pd.Timestamp, dict]) -> dict:
    t = trades.copy()
    t["side"] = np.where(t.position > 0, "LONG", "SHORT")
    t["event_id"] = t.date.map(lambda d: events.get(pd.Timestamp(d), {}).get("event_id", "NO_NEWS_RECORD"))
    t["primary_shock"] = t.date.map(lambda d: events.get(pd.Timestamp(d), {}).get("primary_shock", "UNKNOWN"))
    total = float(t.net_pnl.sum())
    out = {"total_net_pnl": total, "total_gross_pnl": float(t.gross_pnl.sum()), "total_cost": float(t.cost.sum())}
    for k in ["asset", "side", "primary_shock", "event_id"]:
        g = t.groupby(k).agg(net_pnl=("net_pnl", "sum"), gross_pnl=("gross_pnl", "sum"), cost=("cost", "sum"), trades=("net_pnl", "size"))
        out[f"by_{k}"] = g.reset_index().to_dict("records")
        out[f"check_{k}_sums_to_total"] = bool(abs(g.net_pnl.sum() - total) < 1e-6 * max(1, abs(total)))
    return out


def risk_attribution(trades: pd.DataFrame, daily: pd.DataFrame, capital: float) -> dict:
    """Asset volatility contributions (Euler, from daily asset P&L covariance), rate/FX/equity exposures, margin, HHI."""
    p = trades.pivot_table(index="date", columns="asset", values="net_pnl", aggfunc="sum").reindex(daily.index).fillna(0.0)
    if p.shape[1] == 0:
        return {"status": "NO_TRADES"}
    cov = p.cov().values
    w = np.ones(p.shape[1])
    port_var = float(w @ cov @ w)
    contrib = (cov @ w) * w / port_var if port_var > 0 else np.zeros_like(w)
    vol_contrib = {a: round(float(c), 4) for a, c in zip(p.columns, contrib)}
    corr = p.corr().round(3).fillna(0).to_dict()
    t = trades.copy()
    t["dv01_krw"] = 0.0
    for a, yrs in KTB_YEARS.items():
        m = t.asset == a
        t.loc[m, "dv01_krw"] = [np.sign(pos) * c * ktb_dv01_krw(px, yrs) for pos, c, px in zip(t[m].position, t[m].contracts, t[m].open)]
    t["fx_delta_krw"] = np.where(t.asset == "USDKRW", np.sign(t.position) * t.contracts * t.notional_1, 0.0)
    t["equity_delta_krw"] = np.where(t.asset == "MINI_KOSPI200", np.sign(t.position) * t.contracts * t.notional_1, 0.0)
    by_day = t.groupby("date").agg(dv01=("dv01_krw", "sum"), fx=("fx_delta_krw", "sum"), eqd=("equity_delta_krw", "sum"),
                                   gross=("notional_1", lambda s: float((s * t.loc[s.index, "contracts"]).sum())))
    hhi = t.assign(g=t.contracts * t.notional_1).groupby(["date", "asset"]).g.sum().groupby("date").apply(
        lambda s: float(((s / s.sum()) ** 2).sum()) if s.sum() > 0 else np.nan)
    return {"vol_contribution_share": vol_contrib, "sum_vol_contribution": round(float(sum(contrib)), 6),
            "asset_pnl_correlation": corr,
            "rate_risk_dv01_krw_per_bp": {"mean_abs": float(by_day.dv01.abs().mean()), "max_abs": float(by_day.dv01.abs().max())},
            "fx_delta_krw": {"mean_abs": float(by_day.fx.abs().mean()), "max_abs": float(by_day.fx.abs().max())},
            "equity_delta_krw": {"mean_abs": float(by_day.eqd.abs().mean()), "max_abs": float(by_day.eqd.abs().max())},
            "gross_notional_over_capital": {"mean": float(by_day.gross.mean() / capital), "max": float(by_day.gross.max() / capital)},
            "margin_util": {"mean_active_days": float((daily.margin_used[daily.margin_used > 0] / capital).mean()) if (daily.margin_used > 0).any() else 0.0,
                            "max": float((daily.margin_used / capital).max())},
            "concentration_hhi_mean": float(hhi.mean()) if len(hhi) else None}
