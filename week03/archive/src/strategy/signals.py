from ..common import digest, iso
from .features import features, confirmation
from .risk import stop_distance, entry_guard
from ..instruments import trade_symbol

VARIANTS = ("B0","B1","B2","B3")

def decision(store, now, variant):
    c = store.config
    row = {"decision_timestamp": iso(now), "strategy": variant, "config_hash":digest(c),
           "valid":False, "direction":0, "reason":None}
    f, reason = features(store, now)
    row.update(f)
    row["signal_id"] = digest([variant, iso(now), f.get("bar_end"), digest(c)])[:24]
    if reason:
        row["reason"] = reason
        return row
    row["direction"] = f["side"]
    ticks, atr_reason = stop_distance(f["atr"], c)
    row["stop_ticks"] = ticks
    reason = entry_guard(now,c,variant=variant) or atr_reason
    reason = reason or store.quote_reason(store.latest.get(("quote",trade_symbol(c))),now)
    if not f["side"]:
        reason = reason or "no_breakout"
    if variant in ("B2","B3"):
        shock, shock_reason = store.shock(now)
        row["shock_5m"] = shock
        reason = reason or shock_reason
        if shock is not None and abs(shock)+1e-12 < c["research"]["shock_threshold"]:
            reason = reason or "shock_below_threshold"
    if variant == "B3":
        ret, why = confirmation(store,now,f["side"],f["bar_end"])
        field = 'signal_bar_tr_atr' if c['research'].get('confirmation_mode') == 'range_expansion' else 'mnq_return_3m'
        row[field] = ret
        row['confirmation_mode'] = c['research'].get('confirmation_mode','cross_market_momentum')
        reason = reason or why
    row["reason"], row["valid"] = reason, reason is None
    return row
