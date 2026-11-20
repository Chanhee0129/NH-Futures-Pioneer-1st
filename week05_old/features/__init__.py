"""Event features use only completed, received bars."""
from dataclasses import dataclass
from datetime import timedelta
import math
import statistics
from types import SimpleNamespace
from week05_old.data.quality import window
from week05_old.models import instant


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


def carry_forward_pre_bars(bars,event,symbol,as_of):
    """발표 전 결측 분만 과거 관찰 종가로 채우는 특징 계산용 뷰를 만듭니다."""
    from week05_old.data.quality import canonical

    as_of=instant(as_of); t=event.event_time
    originals=list(bars)
    history,_=canonical(b for b in originals if b.symbol==symbol and
                        t-timedelta(minutes=60)<=b.start<t)
    pre_start=t-timedelta(minutes=30)
    if any(b.available_at>as_of or b.end>as_of for b in history if b.start>=pre_start):
        raise ValueError('LOOKAHEAD_DATA')
    known=[b for b in history if b.available_at<=as_of and b.end<=as_of]
    observed={b.start:b for b in known}
    previous=next((b for b in reversed(known) if b.start<pre_start),None)
    derived=[]
    for minute in range(30):
        start=pre_start+timedelta(minutes=minute)
        if start in observed:
            previous=observed[start]
            continue
        if previous is None:
            raise ValueError('MISSING_PRE_WINDOW_SEED')
        end=start+timedelta(minutes=1)
        carried=SimpleNamespace(symbol=symbol,start=start,end=end,
                                open=previous.close,high=previous.close,
                                low=previous.close,close=previous.close,volume=0.,
                                received_at=previous.received_at,
                                available_at=max(end,previous.available_at),
                                label_verified=previous.label_verified,
                                source='CAUSAL_PRE_CLOSE',synthetic=True,
                                carried_from_start=getattr(previous,'carried_from_start',previous.start))
        derived.append(carried)
        previous=carried
    return originals+derived


def reaction(bars,event,symbol,as_of,*,carry_pre_close=False):
    as_of=instant(as_of); t=event.event_time
    if as_of<t+timedelta(minutes=3):
        raise ValueError('INITIAL_OBSERVATION_WINDOW')
    if event.schedule_available_at is None or event.schedule_available_at>as_of:
        raise ValueError('EVENT_SCHEDULE_NOT_AVAILABLE')
    if carry_pre_close:
        bars=carry_forward_pre_bars(bars,event,symbol,as_of)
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
