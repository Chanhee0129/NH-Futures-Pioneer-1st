"""Deterministic SYNTHETIC data only. Never exported as historical performance."""
from dataclasses import replace
from datetime import datetime,timedelta,timezone
from week05_old.models import Bar,Event,Quote,Candidate,EdgeEvidence,Instrument

T=datetime(2026,11,18,7,tzinfo=timezone.utc)
NOW=T+timedelta(minutes=5,milliseconds=1)
I=Instrument(expiry='2026-12-14')


def event(t=T,kind='CPI'):
    return Event('synthetic-'+kind+'-'+t.date().isoformat(),kind,t,t,t,t,'fixture://event',
                 actual=2.5,consensus=2.3,consensus_available_at=t-timedelta(minutes=1),
                 first_release_verified=True,schedule_available_at=t-timedelta(days=1))


def bars(path='continuation',t=T):
    result=[];prev=1.3
    for minute in range(-30,67):
        if minute<0:close=1.3+(minute%2)*.0001
        elif minute<3:close=1.301+minute*.001
        elif path=='continuation':close=1.3028 if minute==3 else 1.304+(minute-4)*.0001
        else:close=1.3025 if minute==3 else max(1.299,1.3014-(minute-4)*.0001)
        start=t+timedelta(minutes=minute)
        result.append(Bar(I.symbol,start,prev,max(prev,close)+.0001,min(prev,close)-.0001,close,
                          10 if minute<0 else 30,start+timedelta(minutes=1),start+timedelta(minutes=1),
                          'fixture://bars',synthetic=True))
        prev=close
    return result


def quote(now=NOW):return Quote(I.symbol,1.304,1.3041,now,now)


def candidate(side='LONG',strategy='continuation'):
    return Candidate(strategy,side,NOW,8,30,15,1.3)


def edge(c=None):
    c=c or candidate()
    return EdgeEvidence(15,24,T-timedelta(days=30),c.strategy,c.side,c.holding_minutes,True,'fixture://trained',True)


def packet(c=None):
    c=c or candidate()
    return {'as_of':NOW.isoformat(),'event_id':event().event_id,'portfolio':{'position':0},
            'allowed_reasons':['CONTINUATION_CONFIRMED','REVERSAL_CONFIRMED','INSUFFICIENT_EDGE','UNCERTAIN','THESIS_INVALIDATED','POSITION_VALID'],
            'evidence':{'market':{'available_at':NOW.isoformat()}},'candidates':[]}


def decision(action='ENTER_LONG',**overrides):
    value={'event_id':event().event_id,'decision_id':'synthetic-decision-1','decision_time':NOW.isoformat(),
           'action':action,'side':'LONG','quantity':1,'strategy_type':'continuation','expected_holding_minutes':15,
           'confidence':.6,'reason':'CONTINUATION_CONFIRMED','evidence_refs':['market'],
           'invalidation_conditions':['STOP','TIME_LIMIT']}
    if action in ('NO_TRADE','HOLD'):value.update(quantity=0,side='FLAT',expected_holding_minutes=0,strategy_type='none',reason='UNCERTAIN')
    value.update(overrides);return value


class Provider:
    def __init__(self,value=None,failure=None,delay=0):
        self.value=value or decision();self.failure=failure;self.delay=delay;self.calls=0
    def complete(self,packet,timeout):
        import time
        self.calls+=1
        if self.delay:time.sleep(self.delay)
        if self.failure:raise self.failure
        return self.value


class Broker:
    synthetic=True
    def __init__(self):
        self.sent=[];self.position=0;self.foreign=False;self.failure=None;self.cancelled=[]
        self.order_state={'status':'ACCEPTED','filled':0,'remaining':1,'average_price':None}
    def snapshot(self,symbol,owned_order=None):return {'position':self.position,'foreign_orders':self.foreign}
    def submit(self,symbol,side,quantity,price,decision_id):
        self.sent.append({'side':side,'quantity':quantity,'price':price})
        if self.failure:raise self.failure
        return {'order_id':str(len(self.sent))}
    def order(self,order_id):return self.order_state
    def cancel(self,*args):self.cancelled.append(args)
    def fill(self,qty=1,price=1.3041):
        sign=1 if self.sent[-1]['side']=='LONG' else -1
        self.position+=sign*qty
        self.order_state={'status':'FILLED' if qty==1 else 'PARTIAL','filled':qty,'remaining':1-qty,'average_price':price}
