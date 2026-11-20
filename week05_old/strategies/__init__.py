from dataclasses import dataclass
from datetime import timedelta
import math
from week05_old.models import Candidate


@dataclass(frozen=True)
class Parameters:
    z_threshold: float = 1.5
    breakout_ticks: int = 1
    reversal_fraction: float = .5
    stop_vol_multiplier: float = 1.5
    reward_risk: float = 2
    holding_minutes: int = 15

    def __post_init__(self):
        if self.holding_minutes not in (5,15,30) or self.z_threshold<=0 or self.breakout_ticks<1 or not 0<self.reversal_fraction<1:
            raise ValueError('INVALID_RESEARCH_PARAMETERS')


def resolve(candidates):
    if len(candidates)>1:
        return [],'SIGNAL_CONFLICT'
    return candidates,'CANDIDATE' if candidates else 'NO_TRADE'


def candidates(f,event,instrument,p=Parameters(),baseline='B2'):
    if abs(f.z)<p.z_threshold:
        return [],'SMALL_IMPULSE'
    long=f.impulse>0
    stop=max(1,math.ceil(f.sigma_1m*math.sqrt(3)*f.current*p.stop_vol_multiplier/instrument.tick))
    target=math.ceil(stop*p.reward_risk)
    def make(strategy,side):
        return Candidate(strategy,side,f.decision_time,stop,target,p.holding_minutes,f.pre_price)
    if baseline=='B1':
        return [make('momentum','LONG' if long else 'SHORT')],'CANDIDATE'
    if baseline=='B0':
        return [],'NO_TRADE'
    # A later completed candle must break the fixed initial three-minute extreme.
    if f.decision_time<=event.event_time+timedelta(minutes=3):
        return [],'WAIT_CONFIRMATION'
    buffer=p.breakout_ticks*instrument.tick
    continuation=((long and f.current>=f.impulse_high+buffer and f.current>f.pre_high and f.current>f.previous) or
                  (not long and f.current<=f.impulse_low-buffer and f.current<f.pre_low and f.current<f.previous))
    # Reversal requires a retracement AND a new closing move against the initial shock.
    reversal=f.retracement>=p.reversal_fraction and ((long and f.current<f.previous and f.current>f.pre_price) or
                                                  (not long and f.current>f.previous and f.current<f.pre_price))
    result=[]
    if continuation:
        result.append(make('continuation','LONG' if long else 'SHORT'))
    if reversal:
        c=make('reversal','SHORT' if long else 'LONG')
        c=Candidate(c.strategy,c.side,c.signal_time,c.stop_ticks,max(1,int(abs(f.current-f.pre_price)/instrument.tick)),c.holding_minutes,c.structure_price)
        result.append(c)
    return resolve(result)
