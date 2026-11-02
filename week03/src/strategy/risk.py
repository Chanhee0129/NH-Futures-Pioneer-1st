import math
from decimal import Decimal
from ..common import finite, session_reason
from ..instruments import trade_spec

def stop_distance(atr, config):
    r, spec = config["risk"], trade_spec(config)
    if not finite(atr) or atr <= 0 or atr > config["quality"]["atr_max_points"]:
        return None, "atr_missing_or_extreme"
    ticks = max(r["stop_min_ticks"], min(r["stop_max_ticks"],
                math.ceil(Decimal(str(r["atr_multiple"]))*Decimal(str(atr))/Decimal(str(spec["tick"])))))
    if ticks*spec["tick_value"]*r["quantity"] > r["max_planned_loss_usd"]:
        return None, "planned_loss_limit"
    return ticks, None

def entry_guard(now, config, *, variant, entries=0, daily_pnl=0, occupied=False, emergency=False):
    if emergency:
        return "emergency_stop"
    if occupied:
        return "existing_position_or_pending"
    if entries >= config["risk"]["max_daily_entries"]:
        return "daily_entry_limit"
    if daily_pnl <= -config["risk"]["daily_loss_usd"]:
        return "daily_loss_limit"
    return session_reason(now, config, event_required=variant != "B0")
