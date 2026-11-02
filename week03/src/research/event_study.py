from ..instruments import trade_symbol
"""Ex-post labels, isolated from the strategy. Midpoint returns are NOT fill PnL."""
import math
from datetime import timedelta
from collections import defaultdict
from statistics import mean, median
from ..common import stamp, KST, date_split
from ..data.align import MarketStore
from .metrics import quantile

def study(events,config):
    store=MarketStore(config)
    anchors=[]
    quotes=[]
    last_shock=None
    # Pre-register a 10-minute de-clustering window for overlapping shock episodes.
    for e in events:
        if store.ingest(e):
            continue
        if e['kind']=='quote' and e.get('symbol')==trade_symbol(config) and not store.quote_reason(e,e['received_at']):
            quotes.append(e)
        if e["kind"]!="probability":
            continue
        now=stamp(e["received_at"])
        shock,reason=store.shock(now)
        if reason:
            continue
        is_shock=abs(shock)+1e-12>=config["research"]["shock_threshold"]
        if is_shock and last_shock and (now-last_shock).total_seconds()<600:
            continue
        if not is_shock and now.second!=0:
            continue
        q=store.latest.get(("quote",trade_symbol(config)))
        if store.quote_reason(q,now):
            continue
        anchors.append({"at":now,"shock":shock,"group":"shock" if is_shock else "normal",
                        "price":(q["bid"]+q["ask"])/2})
        if is_shock:
            last_shock=now
    def asof(at,tolerance=5):
        past=[q for q in quotes if stamp(q["received_at"])<=at
              and (at-stamp(q["received_at"])).total_seconds()<=tolerance]
        return past[-1] if past else None
    rows=[]
    for a in anchors:
        at=a["at"]
        before=asof(at-timedelta(minutes=5))
        prior=math.log(a["price"]/((before["bid"]+before["ask"])/2)) if before else None
        past=[q for q in quotes if at-timedelta(minutes=10)<=stamp(q["received_at"])<at]
        upper=max(((q["bid"]+q["ask"])/2 for q in past),default=None)
        lower=min(((q["bid"]+q["ask"])/2 for q in past),default=None)
        for h in config["research"]["horizons_minutes"]:
            target=at+timedelta(minutes=h)
            q=asof(target)
            path=[q for q in quotes if at<stamp(q["received_at"])<=target]
            prices=[a["price"]]+[(q["bid"]+q["ask"])/2 for q in path]
            timestamps=[at]+[stamp(q["received_at"]) for q in path]
            gap=any((b-a).total_seconds()>10 for a,b in zip(timestamps,timestamps[1:]))
            valid=q is not None and len(path)>0 and not gap
            valid = valid and date_split(at,config)==date_split(target,config)
            ret=math.log(((q["bid"]+q["ask"])/2)/a["price"]) if valid else None
            rv=math.sqrt(sum(math.log(b/a)**2 for a,b in zip(prices,prices[1:]))) if valid else None
            rows.append({"timestamp":at.isoformat(),"group":a["group"],"date_partition":date_split(at,config),"hour_kst":at.astimezone(KST).hour,
                "shock_5m":a["shock"],"shock_direction":"positive" if a["shock"]>0 else "negative" if a["shock"]<0 else "zero",
                "horizon_minutes":h,"forward_log_return":ret,"absolute_return":abs(ret) if ret is not None else None,
                "realized_volatility":rv,"pre_event_5m_return":prior,
                "up_breakout":int(max(prices)>upper) if valid and upper is not None else None,
                "down_breakout":int(min(prices)<lower) if valid and lower is not None else None,
                "label_status":"AVAILABLE_THEORETICAL" if valid else "MISSING_OR_GAPPED_FUTURE"})
    groups=defaultdict(list)
    for r in rows:
        if r["forward_log_return"] is not None:
            groups[(r['date_partition'],r["group"],r["horizon_minutes"],r["shock_direction"],r["hour_kst"])].append(r)
    aggregated=[]
    for (partition,group,h,direction,hour),rs in sorted(groups.items()):
        vals=[r["forward_log_return"] for r in rs]
        aggregated.append({"group":group,'date_partition':partition,"horizon_minutes":h,"shock_direction":direction,"hour_kst":hour,
            "n":len(vals),"mean_return":mean(vals),"median_return":median(vals),
            "p10_return":quantile(vals,.1),"p90_return":quantile(vals,.9),
            "mean_absolute_return":mean(abs(v) for v in vals),
            "mean_realized_volatility":mean(r["realized_volatility"] for r in rs),
            "up_breakout_frequency":mean(r["up_breakout"] for r in rs if r["up_breakout"] is not None),
            "down_breakout_frequency":mean(r["down_breakout"] for r in rs if r["down_breakout"] is not None)})
    return rows,aggregated

def correlation(pairs):
    if len(pairs)<3:
        return None
    xs,ys=zip(*pairs)
    mx,my=mean(xs),mean(ys)
    covariance=sum((x-mx)*(y-my) for x,y in pairs)
    denominator=math.sqrt(sum((x-mx)**2 for x in xs)*sum((y-my)**2 for y in ys))
    return covariance/denominator if denominator else None

def lead_lag(rows):
    result=[]
    for partition in ('train','test'):
        for h in (1,3,5,10):
            selected=[r for r in rows if r['date_partition']==partition and r['horizon_minutes']==h
                      and r['forward_log_return'] is not None]
            past=[(r['shock_5m'],r['pre_event_5m_return']) for r in selected if r['pre_event_5m_return'] is not None]
            result.append({'date_partition':partition,'horizon_minutes':h,'n':len(selected),
                'correlation_shock_future':correlation([(r['shock_5m'],r['forward_log_return']) for r in selected]),
                'correlation_shock_past':correlation(past),
                'interpretation':'DESCRIPTIVE_ONLY; overlapping observations; no causal or tradable-alpha claim'})
    return result
