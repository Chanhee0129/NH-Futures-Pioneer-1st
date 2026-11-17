"""Event features use only completed, received bars."""
from dataclasses import dataclass
from datetime import timedelta
import math
import statistics
from week05.data.quality import window
from week05.models import instant


@dataclass(frozen=True)
class Reaction:
    pre_price: float
    pre_high: float
    pre_low: float
    sigma_1m: float
    pre_rv5: float
    pre_volume: float | None
    pre_direction: float
    impulse: float
    z: float
    impulse_high: float
    impulse_low: float
    retracement: float
    post_vol_ratio: float | None
    volume_ratio: float | None
    current: float
    previous: float
    return_5m: float | None
    return_15m: float | None
    decision_time: object


def reaction(bars,event,symbol,as_of):
    as_of=instant(as_of); t=event.event_time
    if as_of<t+timedelta(minutes=3):
        raise ValueError('INITIAL_OBSERVATION_WINDOW')
    if event.schedule_available_at is None or event.schedule_available_at>as_of:
        raise ValueError('EVENT_SCHEDULE_NOT_AVAILABLE')
    pre=window(bars,symbol,t-timedelta(minutes=30),t,as_of)
    end=as_of.replace(second=0,microsecond=0)
    post=window(bars,symbol,t,end,as_of)
    if len(post)<3:
        raise ValueError('INITIAL_OBSERVATION_WINDOW')
    returns=[math.log(b.close/a.close) for a,b in zip(pre,pre[1:])]
    sigma=statistics.stdev(returns)
    if sigma<=0:
        raise ValueError('ZERO_EXPECTED_VOLATILITY')
    base,p3=pre[-1].close,post[2].close
    impulse=math.log(p3/base)
    initial=post[:3]; hi=max(b.high for b in initial); lo=min(b.low for b in initial)
    sign=1 if impulse>0 else -1
    extreme=hi if sign>0 else lo
    retrace=sign*(extreme-post[-1].close)/abs(extreme-base) if extreme!=base else 0
    prevol=statistics.mean(b.volume for b in pre) if all(b.volume is not None for b in pre) else None
    postvol=statistics.mean(b.volume for b in initial) if all(b.volume is not None for b in initial) else None
    postret=[math.log(initial[0].close/base)]+[math.log(b.close/a.close) for a,b in zip(initial,initial[1:])]
    return Reaction(base,max(b.high for b in pre),min(b.low for b in pre),sigma,
                    math.sqrt(sum(r*r for r in returns[-5:])),prevol,math.log(base/pre[0].close),
                    impulse,impulse/(sigma*math.sqrt(3)),hi,lo,retrace,statistics.stdev(postret)/sigma,
                    postvol/prevol if postvol is not None and prevol else None,
                    post[-1].close,post[-2].close,
                    math.log(post[-1].close/post[-6].close) if len(post)>=6 else None,
                    math.log(post[-1].close/post[-16].close) if len(post)>=16 else None,as_of)
