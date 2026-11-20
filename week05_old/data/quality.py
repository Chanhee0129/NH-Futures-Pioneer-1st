from datetime import timedelta
from collections import defaultdict
from week05_old.models import instant


def canonical(bars):
    """Deduplicate identical records; conflicting closed versions fail, never overwrite."""
    unique={}; duplicates=0
    for b in bars:
        k=(b.symbol,b.start)
        if k in unique:
            prior=unique[k]
            if any(getattr(b,f)!=getattr(prior,f) for f in ('open','high','low','close','volume')):
                raise ValueError('CONFLICTING_CLOSED_BARS')
            duplicates+=1
            if b.available_at < prior.available_at:
                unique[k]=b
        else:
            unique[k]=b
    return sorted(unique.values(),key=lambda b:(b.symbol,b.start)),duplicates


def window(bars,symbol,start,end,as_of):
    start,end,as_of=map(instant,(start,end,as_of))
    rows,_=canonical(b for b in bars if b.symbol==symbol and start <= b.start < end)
    expected=int((end-start).total_seconds()/60)
    if len(rows)!=expected or any(b.start!=start+timedelta(minutes=i) for i,b in enumerate(rows)):
        raise ValueError('MISSING_BARS')
    if any(not b.label_verified for b in rows):
        raise ValueError('BAR_LABEL_NOT_VERIFIED')
    if any(b.available_at>as_of or b.end>as_of for b in rows):
        raise ValueError('LOOKAHEAD_DATA')
    return rows


def grouped_split(events,train_fraction=.6,validation_fraction=.2):
    groups=sorted({e.group for e in events})
    if len(groups)<5:
        raise ValueError('INSUFFICIENT_INDEPENDENT_EVENTS')
    a=max(1,int(len(groups)*train_fraction)); b=max(a+1,int(len(groups)*(train_fraction+validation_fraction)))
    if b>=len(groups):
        b=len(groups)-1
    return {name:[e for e in events if e.group in subset] for name,subset in
            [('train',set(groups[:a])),('validation',set(groups[a:b])),('test',set(groups[b:]))]}
