import math
from statistics import mean, median

def quantile(values,p):
    x=sorted(values)
    if not x:
        return None
    i=(len(x)-1)*p
    lo=int(i)
    return x[lo]+(x[min(lo+1,len(x)-1)]-x[lo])*(i-lo)

def summary(trades,signals=(),broker=None):
    values=[t["net_pnl"] for t in trades]
    gains=sum(v for v in values if v>0)
    losses=-sum(v for v in values if v<0)
    equity=peak=mdd=0
    for v in values:
        equity+=v
        peak=max(peak,equity)
        mdd=max(mdd,peak-equity)
    orders=broker.ledger.orders() if broker else []
    entry_orders=[o for o in orders if o["purpose"]=="entry"]
    return {"signals_evaluated":len(signals),"valid_signals":sum(s["valid"] for s in signals),
        "invalid_signals":sum(not s["valid"] for s in signals),"closed_trades":len(values),
        "entries":len(entry_orders),"win_rate":sum(v>0 for v in values)/len(values) if values else None,
        "average_net_pnl":mean(values) if values else None,
        "gross_pnl":sum(t["gross_pnl"] for t in trades) if values else None,
        "net_pnl":sum(values) if values else None,
        "profit_factor":gains/losses if losses else None,
        "closed_trade_mdd_usd":mdd if values else None,
        "pnl_p10":quantile(values,.1),"pnl_median":quantile(values,.5),"pnl_p90":quantile(values,.9),
        "commission":sum(t["commission"] for t in trades) if values else None,
        "slippage_cost":sum(t["slippage_cost"] for t in trades) if values else None,
        "local_fill_rate":sum(broker.ledger.filled(o["id"]) for o in entry_orders)/sum(o["qty"] for o in entry_orders) if entry_orders else None,
        "broker_fill_rate":None,
        "average_signal_to_fill_seconds":mean(t["signal_to_fill_seconds"] for t in trades) if values else None,
        "average_broker_order_latency_seconds":None,
        "annualized_return":None}
