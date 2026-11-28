"""Independent risk layer. The LLM has no write access to any of these values.

Every check returns (ok, reason). The trading engine must call `pre_trade` before every order and stops
trading on any failed hard check.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time as dtime
from pathlib import Path

from futures_alpha_graph.settings import KST, PKG

KILL_SWITCH = PKG / "trading_state" / "KILL_SWITCH"


@dataclass
class RiskConfig:
    max_contracts_per_leg: int = 1           # Beta: minimum size
    max_open_strategies: int = 1
    max_daily_loss_usd: float = 300.0        # per account per day; sized for micro contracts (see report)
    max_trade_loss_usd: float = 200.0        # soft per-trade stop used by the engine (not a guarantee)
    entry_window_kst: tuple = ("15:00", "18:00")
    no_new_entry_after_kst: str = "17:40"
    flatten_by_kst: str = "17:55"
    max_quote_age_s: float = 20.0
    max_bar_delay_s: float = 90.0            # latest completed bar must be this fresh
    leg_fill_timeout_s: float = 20.0
    max_hedge_error: float = 0.35
    allowed_symbols: set = field(default_factory=set)


@dataclass
class RiskState:
    realised_pnl_today: float = 0.0
    open_positions: dict = field(default_factory=dict)       # symbol -> signed qty
    open_orders: list = field(default_factory=list)
    sent_signal_ids: set = field(default_factory=set)
    halted: bool = False
    halt_reason: str = ""


def _t(s: str) -> dtime:
    return dtime.fromisoformat(s)


def kill_switch_on() -> bool:
    return KILL_SWITCH.exists()


def pre_trade(cfg: RiskConfig, st: RiskState, *, now: datetime, signal_id: str, symbols: list[str],
              quantities: list[int], quote_ages_s: list[float | None], bar_delay_s: float | None,
              is_entry: bool) -> tuple[bool, str]:
    k = now.astimezone(KST).time()
    if kill_switch_on():
        return False, "kill switch file present"
    if st.halted:
        return False, f"strategy halted: {st.halt_reason}"
    if signal_id in st.sent_signal_ids:
        return False, "duplicate signal id (order already sent for this signal)"
    if st.open_orders:
        return False, f"{len(st.open_orders)} unfilled order(s) outstanding; resolve before sending more"
    if any(s not in cfg.allowed_symbols for s in symbols):
        return False, f"symbol outside approved set {sorted(cfg.allowed_symbols)}"
    if any(q < 1 or q > cfg.max_contracts_per_leg for q in quantities):
        return False, f"quantity outside 1..{cfg.max_contracts_per_leg}"
    if bar_delay_s is None or bar_delay_s > cfg.max_bar_delay_s:
        return False, f"bar data stale ({bar_delay_s}s > {cfg.max_bar_delay_s}s)"
    if any(a is None or a > cfg.max_quote_age_s for a in quote_ages_s):
        return False, f"quote stale or missing ({quote_ages_s})"
    if is_entry:
        if not (_t(cfg.entry_window_kst[0]) <= k < _t(cfg.no_new_entry_after_kst)):
            return False, f"outside new-entry time ({cfg.entry_window_kst[0]}-{cfg.no_new_entry_after_kst} KST)"
        if st.realised_pnl_today <= -cfg.max_daily_loss_usd:
            return False, f"daily loss budget used ({st.realised_pnl_today:.0f} USD)"
        if len([v for v in st.open_positions.values() if v]) >= cfg.max_open_strategies * len(symbols):
            return False, "position limit reached"
    return True, "ok"


def must_flatten(cfg: RiskConfig, now: datetime) -> bool:
    return now.astimezone(KST).time() >= _t(cfg.flatten_by_kst)


def leg_risk_policy() -> dict:
    """Documented policy for two-leg trades (orders are never assumed atomic)."""
    return {
        "order_of_legs": "send the less liquid leg first as a market order; send the second leg only after the "
                         "first is confirmed FILLED in order-history",
        "first_leg_unfilled": "if not filled within leg_fill_timeout_s: cancel remaining quantity, re-read "
                              "order-history; if any quantity filled, flatten it with a market order; halt strategy",
        "second_leg_failed": "if the second leg is rejected / unknown / not filled within the timeout: cancel its "
                             "remainder, flatten the first leg at market, record LEG_RISK_RECOVERY, halt for the day",
        "unknown_send_result": "never re-send automatically; read order-history and open-interest first",
        "end_of_window": "all legs flattened by flatten_by_kst; residual positions reported in reconciliation",
    }
