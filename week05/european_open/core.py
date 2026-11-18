"""Strict point-in-time European open research on MGC futures.

No NH API calls, no online data, and no order transport. Each outcome uses a
complete, verified, per-session historical contract and a conservative fill.
"""
from __future__ import annotations
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from math import ceil, isfinite
from zoneinfo import ZoneInfo
import csv
import hashlib
import json
from pathlib import Path
from typing import Iterable

UTC=timezone.utc
LONDON=ZoneInfo("Europe/London")
KST=ZoneInfo("Asia/Seoul")
TICK=0.10
MULTIPLIER=10.0  # Micro Gold = 10 troy oz; $1 per $0.10 tick.


def stamp(value):
    value=datetime.fromisoformat(value.replace("Z","+00:00")) if isinstance(value,str) else value
    if not isinstance(value,datetime) or value.tzinfo is None: raise ValueError("NAIVE_TIMESTAMP")
    return value.astimezone(UTC)


def finite(x):
    return isinstance(x,(int,float)) and not isinstance(x,bool) and isfinite(x)


@dataclass(frozen=True)
class Bar:
    symbol:str
    start:datetime
    open:float
    high:float
    low:float
    close:float
    volume:float
    market_available_at:datetime
    timestamp_verified:bool

    def __post_init__(self):
        object.__setattr__(self,"start",stamp(self.start))
        object.__setattr__(self,"market_available_at",stamp(self.market_available_at))
        if not self.symbol.startswith("MGC") or not all(finite(x) for x in (self.open,self.high,self.low,self.close,self.volume)):
            raise ValueError("INVALID_MARKET_BAR")
        if not (0<self.low<=min(self.open,self.close)<=max(self.open,self.close)<=self.high) or self.volume<0:
            raise ValueError("INVALID_MARKET_BAR")
        if self.market_available_at<self.end:
            raise ValueError("BAR_VISIBLE_BEFORE_COMPLETED")

    @property
    def end(self): return self.start+timedelta(minutes=1)


@dataclass(frozen=True)
class Session:
    london_date:date
    symbol:str
    contract_verified:bool
    lse_open_verified:bool
    macro_calendar_verified:bool
    macro_event:bool

    @property
    def open_time(self):
        return datetime.combine(self.london_date,datetime.min.time(),LONDON).replace(hour=8).astimezone(UTC)


@dataclass(frozen=True)
class Proposal:
    strategy:str
    break_ticks:int=1
    reentry_ticks:int=1
    volume_ratio_min:float=0.0
    stop_atr_multiplier:float=1.5
    reward_risk:float=1.5
    holding_minutes:int=15
    macro_policy:str="exclude"
    hypothesis:str=""
    falsifier:str=""

    def __post_init__(self):
        if self.strategy not in ("opening_breakout","failed_breakout_fade"):
            raise ValueError("UNSUPPORTED_STRATEGY")
        if type(self.break_ticks)!=int or not 1<=self.break_ticks<=8 or type(self.reentry_ticks)!=int or not 1<=self.reentry_ticks<=5:
            raise ValueError("PARAMETER_OUT_OF_RANGE")
        if not finite(self.volume_ratio_min) or not 0<=self.volume_ratio_min<=3:
            raise ValueError("PARAMETER_OUT_OF_RANGE")
        if not finite(self.stop_atr_multiplier) or not 0.5<=self.stop_atr_multiplier<=4:
            raise ValueError("PARAMETER_OUT_OF_RANGE")
        if not finite(self.reward_risk) or not 0.5<=self.reward_risk<=4:
            raise ValueError("PARAMETER_OUT_OF_RANGE")
        if self.holding_minutes not in (5,10,15,30) or self.macro_policy not in ("exclude","include","only"):
            raise ValueError("PARAMETER_OUT_OF_RANGE")
        if len(self.hypothesis)>600 or len(self.falsifier)>400:
            raise ValueError("EXPLANATION_TOO_LONG")

    def id(self):
        content=asdict(self);content.pop('hypothesis');content.pop('falsifier')
        return hashlib.sha256(json.dumps(content,sort_keys=True).encode()).hexdigest()[:12]


BASELINE=Proposal(strategy="opening_breakout",break_ticks=1,volume_ratio_min=0.0,
                  stop_atr_multiplier=1.5,reward_risk=1.5,holding_minutes=15,
                  hypothesis="Fixed opening-range breakout comparator, not an optimized strategy")


@dataclass(frozen=True)
class Costs:
    fee_per_side:float=1.0
    spread_ticks:float=2.0
    slippage_ticks_per_side:float=1.0

    def __post_init__(self):
        if not all(finite(x) and x>=0 for x in (self.fee_per_side,self.spread_ticks,self.slippage_ticks_per_side)):
            raise ValueError("INVALID_COSTS")

    def fill(self,price,side):
        adverse=(self.spread_ticks/2+self.slippage_ticks_per_side)*TICK
        return price+adverse if side=="LONG" else price-adverse

    def round_trip_usd(self):
        return 2*self.fee_per_side+(self.spread_ticks+2*self.slippage_ticks_per_side)*TICK*MULTIPLIER


@dataclass(frozen=True)
class Trade:
    london_date:str
    symbol:str
    proposal_id:str
    strategy:str
    side:str
    signal_time:str
    entry_time:str
    exit_time:str
    entry_price:float
    exit_price:float
    stop_price:float
    target_price:float
    net_usd:float
    gross_usd:float
    cost_usd:float
    exit_reason:str
    simulated:bool=True


def read_bars(path):
    """Mandatory source market availability, not archive download timestamp."""
    result=[]
    with Path(path).open(encoding="utf-8-sig",newline="") as file:
        reader=csv.DictReader(file)
        must={"timestamp_utc","symbol","open","high","low","close","volume","market_available_at_utc","timestamp_verified"}
        if not must.issubset(reader.fieldnames or []): raise ValueError("BAR_SCHEMA_MISSING_COLUMNS")
        for item in reader:
            verified=item["timestamp_verified"].strip().lower()=="true"
            result.append(Bar(symbol=item["symbol"],start=stamp(item["timestamp_utc"]),
                open=float(item["open"]),high=float(item["high"]),low=float(item["low"]),
                close=float(item["close"]),volume=float(item["volume"]),
                market_available_at=stamp(item["market_available_at_utc"]),timestamp_verified=verified))
    return result


def read_sessions(path):
    result=[]
    with Path(path).open(encoding="utf-8-sig",newline="") as file:
        reader=csv.DictReader(file)
        must={"london_date","symbol","contract_verified","lse_open_verified","macro_calendar_verified","macro_event"}
        if not must.issubset(reader.fieldnames or []): raise ValueError("SESSION_SCHEMA_MISSING_COLUMNS")
        for item in reader:
            flag=lambda name:item[name].strip().lower()=="true"
            result.append(Session(london_date=date.fromisoformat(item["london_date"]),symbol=item["symbol"],
                contract_verified=flag("contract_verified"),lse_open_verified=flag("lse_open_verified"),
                macro_calendar_verified=flag("macro_calendar_verified"),macro_event=flag("macro_event")))
    if len(set(s.london_date for s in result))!=len(result):raise ValueError("DUPLICATE_SESSION")
    return sorted(result,key=lambda s:s.london_date)


def validate_window(session,bars):
    """Preopen 30m, open+60m, plus 09:00 executable time exit = 91 bars."""
    t=session.open_time
    if session.london_date.weekday()>=5 or not(session.contract_verified and session.lse_open_verified and session.macro_calendar_verified):
        raise ValueError("UNVERIFIED_SESSION_OR_CONTRACT")
    start=t-timedelta(minutes=30)
    relevant=[b for b in bars if b.symbol==session.symbol and start<=b.start<=t+timedelta(minutes=60)]
    relevant.sort(key=lambda b:b.start)
    if len(relevant)!=91 or any(b.start!=start+timedelta(minutes=i) for i,b in enumerate(relevant)):
        raise ValueError("INCOMPLETE_91_MINUTE_WINDOW")
    if any(not b.timestamp_verified for b in relevant):raise ValueError("UNVERIFIED_BAR_TIMESTAMP")
    if any(b.market_available_at-b.end>timedelta(seconds=15) for b in relevant):
        raise ValueError("DELAYED_MARKET_AVAILABILITY")
    return relevant


def trade_for_session(session,all_bars,proposal,costs=Costs()):
    """Research-only. No live order or LLM calls. One candidate/position per day."""
    if proposal.macro_policy=="exclude" and session.macro_event:return None
    if proposal.macro_policy=="only" and not session.macro_event:return None
    t=session.open_time
    bars=validate_window(session,all_bars)
    pre=bars[:30]; opening=bars[30:35]
    high=max(b.high for b in opening);low=min(b.low for b in opening)
    atr=sum(b.high-b.low for b in pre)/30
    if atr<=0:return None
    prev_mean_vol=sum(b.volume for b in pre)/30
    open_mean_vol=sum(b.volume for b in opening)/5
    if proposal.volume_ratio_min>0 and (prev_mean_vol<=0 or open_mean_vol/prev_mean_vol<proposal.volume_ratio_min):
        return None
    side=None;signal_i=None
    buffer=proposal.break_ticks*TICK
    high_exit=high+buffer;low_exit=low-buffer
    ever_high=False;ever_low=False
    for i in range(35,60):  # completed 08:05..08:30 London
        b=bars[i];previous=bars[i-1]
        if proposal.strategy=="opening_breakout":
            if b.close>high_exit and previous.close<=high_exit:side="LONG";signal_i=i;break
            if b.close<low_exit and previous.close>=low_exit:side="SHORT";signal_i=i;break
        else:
            up_before=ever_high;down_before=ever_low
            ever_high|=b.close>high_exit
            ever_low|=b.close<low_exit
            reentry=proposal.reentry_ticks*TICK
            if up_before and b.close<high-reentry and previous.close>=high-reentry:
                side="SHORT";signal_i=i;break
            if down_before and b.close>low+reentry and previous.close<=low+reentry:
                side="LONG";signal_i=i;break
    if side is None:return None
    b=bars[signal_i]
    if not b.timestamp_verified:raise ValueError("UNVERIFIED_SIGNAL_BAR")
    decision_time=b.market_available_at
    # Never fill at the next minute's open when signal processing happens AFTER that open.
    entries=[x for x in bars if x.start>=decision_time and x.start<=decision_time+timedelta(minutes=2)]
    if not entries:raise ValueError("NO_EXECUTABLE_ENTRY_AFTER_DECISION")
    first=entries[0]
    if first.start>=t+timedelta(minutes=30):return None
    sign=1 if side=="LONG" else -1
    entry=costs.fill(first.open,side)
    stop_ticks=max(1,ceil(atr*proposal.stop_atr_multiplier/TICK))
    target_ticks=max(1,ceil(stop_ticks*proposal.reward_risk))
    stop=entry-sign*stop_ticks*TICK;target=entry+sign*target_ticks*TICK
    deadline=min(first.start+timedelta(minutes=proposal.holding_minutes),t+timedelta(minutes=60))
    if deadline<=first.start:return None
    exit_raw=None;exit_time=None;why=None
    for x in bars:
        if not first.start<=x.start<deadline:continue
        hit_stop=x.low<=stop if sign>0 else x.high>=stop
        hit_take=x.high>=target if sign>0 else x.low<=target
        if hit_stop:
            exit_raw=min(stop,x.open) if sign>0 else max(stop,x.open)
            exit_time=x.end;why="STOP_FIRST_AMBIGUOUS" if hit_take else "STOP";break
        if hit_take:
            exit_raw=target;exit_time=x.end;why="TARGET";break
    if exit_raw is None:
        exit_bar=next((x for x in bars if x.start>=deadline),None)
        if exit_bar is None:raise ValueError("NO_TIME_EXIT_BAR")
        exit_raw=exit_bar.open;exit_time=exit_bar.start;why="TIME_EXIT"
    exit_price=costs.fill(exit_raw,"SHORT" if sign>0 else "LONG")
    gross=sign*(exit_raw-first.open)*MULTIPLIER
    net=sign*(exit_price-entry)*MULTIPLIER-2*costs.fee_per_side
    return Trade(london_date=session.london_date.isoformat(),symbol=session.symbol,proposal_id=proposal.id(),
                 strategy=proposal.strategy,side=side,signal_time=decision_time.isoformat(),
                 entry_time=first.start.isoformat(),exit_time=exit_time.isoformat(),
                 entry_price=entry,exit_price=exit_price,stop_price=stop,target_price=target,
                 net_usd=round(net,6),gross_usd=round(gross,6),cost_usd=round(gross-net,6),exit_reason=why)


def group_bars(bars):
    result={}
    for b in bars:
        key=(b.symbol,b.start)
        if key in result:raise ValueError("DUPLICATE_MARKET_BAR")
        result[key]=b
    return result


def run_proposal(sessions,bar_index,proposal,costs):
    trades=[];returns={};excluded={}
    for s in sessions:
        try:
            rows=[bar_index[(s.symbol,s.open_time-timedelta(minutes=30)+timedelta(minutes=i))] for i in range(91)]
            t=trade_for_session(s,rows,proposal,costs)
            if t:trades.append(asdict(t))
            returns[s.london_date.isoformat()]=t.net_usd if t else 0.0
        except (ValueError,KeyError) as exc:
            excluded[s.london_date.isoformat()]=str(exc) if isinstance(exc,ValueError) else "INCOMPLETE_91_MINUTE_WINDOW"
    return {'proposal_id':proposal.id(),'trades':trades,'daily_net_usd':returns,'excluded':excluded}
