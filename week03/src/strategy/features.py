import math
from datetime import timedelta
from ..common import stamp, finite
from ..instruments import trade_symbol, confirmation_symbol

def features(store, now):
    c = store.config
    symbol = trade_symbol(c)
    bars = store.bars(symbol, now)
    needed = max(c["research"]["breakout_bars"]+1, c["risk"]["atr_period"]+1)
    if len(bars) < needed:
        return {}, "incomplete_or_insufficient_bars"
    b = bars[-needed:]
    if ("bar", symbol) in store.invalid:
        return {}, store.invalid[("bar", symbol)]
    latest = store.latest.get(("bar",symbol))
    if latest is not bars[-1] and latest != bars[-1]:
        return {}, "latest_bar_incomplete"
    for i, row in enumerate(b):
        if not all(finite(row.get(k)) and row[k] > 0 for k in ("open","high","low","close")):
            return {}, "invalid_ohlc"
        if row["low"] > min(row["open"],row["close"]) or row["high"] < max(row["open"],row["close"]):
            return {}, "invalid_ohlc"
        if stamp(row["end"])-stamp(row["start"]) != timedelta(minutes=1):
            return {}, "invalid_bar_duration"
        if i and stamp(row["end"])-stamp(b[i-1]["end"]) != timedelta(minutes=1):
            return {}, "bar_history_gap_or_duplicate"
    current = b[-1]
    if (stamp(now)-stamp(current["end"])).total_seconds() > c["quality"]["bar_max_age_seconds"]:
        return {}, "stale_bar"
    past = b[-1-c["research"]["breakout_bars"]:-1]  # exactly 10; excludes current.
    upper, lower = max(x["high"] for x in past), min(x["low"] for x in past)
    side = 1 if current["close"] > upper else -1 if current["close"] < lower else 0
    tr = [max(row["high"]-row["low"], abs(row["high"]-prev["close"]),
              abs(row["low"]-prev["close"])) for prev, row in zip(b[:-1], b[1:])]
    atr = sum(tr[-c["risk"]["atr_period"]:])/c["risk"]["atr_period"]
    result = {"upper":upper, "lower":lower, "close":current["close"], "side":side,
              "atr":atr, "true_range_current":tr[-1], "bar_end":current["end"], "symbol":symbol}
    return result, None

def confirmation(store, now, side, bar_end):
    c = store.config
    if c['research'].get('confirmation_mode') == 'range_expansion':
        f, why = features(store, now)
        if why or not finite(f.get('atr')) or f['atr'] <= 0:
            return None, why or 'atr_missing'
        ratio = f['true_range_current']/f['atr']
        return ratio, None if ratio <= c['research']['max_signal_tr_atr'] else 'signal_bar_range_expansion'
    if ("bar","MNQ") in store.invalid:
        return None, store.invalid[("bar","MNQ")]
    bars = store.bars("MNQ", now)
    if not bars:
        return None, "mnq_missing"
    latest = bars[-1]
    if store.latest.get(("bar","MNQ")) != latest:
        return None, "mnq_incomplete"
    if abs((stamp(latest["end"])-stamp(bar_end)).total_seconds()) > c["quality"]["cross_market_skew_seconds"]:
        return None, "cross_market_skew"
    if abs((stamp(latest["received_at"])-stamp(store.bars("MES",now)[-1]["received_at"])).total_seconds()) > c["quality"]["cross_market_skew_seconds"]:
        return None, "cross_market_receive_skew"
    target = stamp(latest["end"])-timedelta(seconds=c["research"]["mnq_seconds"])
    prior = [b for b in bars if stamp(b["end"]) <= target and
             (target-stamp(b["end"])).total_seconds() <= c["research"]["mnq_asof_tolerance_seconds"]]
    if not prior:
        return None, "mnq_history_missing"
    p, q = prior[-1]["close"], latest["close"]
    if not finite(p) or not finite(q) or min(p,q) <= 0:
        return None, "invalid_mnq_price"
    ret = math.log(q/p)
    return ret, None if side*ret > 0 else "mnq_direction_mismatch"
