"""Outcomes are computed after replay; labels never enter candidate/LLM inputs."""
from bisect import bisect_left
from collections import defaultdict
from statistics import mean, median
from ..common import stamp, iso
from ..strategy.political_features import PoliticalStore
from .lead_lag import correlation, granger, hac_regression
from .fair_value import fit_fair_value


def event_rows(events, config):
    store=PoliticalStore(config)
    snapshots=[]
    last_minute=None
    previous_price=None
    for e in events:
        store.ingest(e)
        if e["kind"]!="quote" or store.quote_reason(e,e["received_at"]):
            continue
        at=stamp(e["received_at"])
        minute=at.replace(second=0,microsecond=0)
        if minute==last_minute:
            continue
        last_minute=minute
        senate,reason=store.political_features(at)
        house,hreason=store.political_features(at,"house")
        price=(e["bid"]+e["ask"])/2
        oil_return=price/previous_price-1 if previous_price else 0
        previous_price=price
        if reason:
            continue
        selected=config["_political_selections"]["senate"]
        snapshots.append({"at":iso(at),"price":price,"p_senate":senate["probability"],
            "delta_S":senate["delta"],"shock_S":senate["shock"],
            "shock_H":house["shock"] if not hreason else None,"oil_return":oil_return,
            "event_id":selected["event_id"],"data_kind":e["data_kind"],
            "availability_verified":e["data_kind"]!="SYNTHETIC"})
    rows=[]
    times=[stamp(r["at"]).timestamp() for r in snapshots]
    for row in snapshots:
        for horizon in config["research_peco"]["horizons_minutes"]:
            if horizon==1440:
                continue # a trading day requires a verified historical session calendar
            target=stamp(row["at"]).timestamp()+60*horizon
            idx=bisect_left(times,target)
            if idx==len(times) or times[idx]-target>60:
                continue
            path=[s for s in snapshots if stamp(row["at"])<stamp(s["at"])<=stamp(snapshots[idx]["at"])]
            rows.append({**row,"horizon_minutes":horizon,
                "forward_return":snapshots[idx]["price"]/row["price"]-1,
                "label_available_at":snapshots[idx]["at"],
                "long_stop_adjusted_label":int(snapshots[idx]["price"]>row["price"] and
                    min(s["price"] for s in path)>row["price"]-.01*config["risk"]["fixed_stop_ticks"]),
                "short_stop_adjusted_label":int(snapshots[idx]["price"]<row["price"] and
                    max(s["price"] for s in path)<row["price"]+.01*config["risk"]["fixed_stop_ticks"])})
    return snapshots,rows


def study(events,config):
    snapshots,rows=event_rows(events,config)
    groups=defaultdict(list)
    for r in rows:
        sign="positive" if r["shock_S"]>0 else "negative" if r["shock_S"]<0 else "zero"
        magnitude="large" if abs(r["shock_S"])>=.12 else "small"
        groups[(r["horizon_minutes"],sign,magnitude,stamp(r["at"]).hour)].append(r["forward_return"])
    summaries=[{"horizon_minutes":k[0],"shock_sign":k[1],"magnitude":k[2],"hour_utc":k[3],
                "n_overlapping":len(v),"mean":mean(v),"median":median(v)} for k,v in groups.items()]
    base=[r for r in rows if r["horizon_minutes"]==15]
    # Exact, causal delayed-information placebos; never shuffle observations.
    bytime={stamp(r["at"]).timestamp():r for r in base}
    placebos=[]
    for delay in config["research_peco"]["placebo_delays_minutes"]:
        pairs=[(bytime[stamp(r["at"]).timestamp()-delay*60]["shock_S"],r["forward_return"])
               for r in base if stamp(r["at"]).timestamp()-delay*60 in bytime]
        placebos.append({"delay_minutes":delay,"n":len(pairs),
                         "correlation":correlation([a for a,b in pairs],[b for a,b in pairs])})
    return {"status":"DESCRIPTIVE_ONLY_NOT_PREDICTIVE_VALIDATION",
        "data_kind":events[0]["data_kind"] if events else None,
        "event_count":len({r["event_id"] for r in snapshots}),"outcomes":rows,"groups":summaries,
        "shock_forward_correlation":correlation([r["shock_S"] for r in base],[r["forward_return"] for r in base]),
        "level_forward_correlation":correlation([r["p_senate"] for r in base],[r["forward_return"] for r in base]),
        "senate_house_correlation":correlation([r["shock_S"] for r in snapshots],[r["shock_H"] if r["shock_H"] is not None else float("nan") for r in snapshots]),
        "reverse_oil_to_future_political":reverse_correlation(snapshots),
        "delayed_placebos":placebos,"unrelated_market_placebo":"BLOCKED_NO_VERIFIED_CONTROL_SERIES",
        "granger":granger(snapshots,config),
        "hac":hac_regression([r for r in base if r["shock_H"] is not None],config),
        "fair_value":fit_fair_value(rows,config["event"]["start"],config),
        "one_trading_day":"NOT_ESTIMABLE_VERIFIED_HISTORICAL_SESSION_CALENDAR_REQUIRED",
        "stop_adjusted_labels":"Sampled midpoint path diagnostic; actual spread/stop fills evaluated separately."}


def reverse_correlation(rows):
    lookup={stamp(r["at"]).timestamp():r for r in rows}
    pairs=[(r["oil_return"],lookup[stamp(r["at"]).timestamp()+900]["shock_S"])
           for r in rows if stamp(r["at"]).timestamp()+900 in lookup]
    return correlation([a for a,b in pairs],[b for a,b in pairs])
