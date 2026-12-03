"""Original posthoc capital audit; historical NH margin remains unverified."""
from .common import *
INITIAL=100000.

def account(g,scope,strategy):
    events=[]
    for r in g.itertuples():events.extend([(pd.Timestamp(r.entry_time),1,r),(pd.Timestamp(r.exit_time),-1,r)])
    active={};realized=0.;rows=[dict(scope=scope,strategy=strategy,time='INITIAL',event='INITIAL',trade_id='',ZT=0,MES=0,contracts=0,realized_USD=0,observed_equity_lower_USD=INITIAL,notional_at_entry_USD=0)]
    for t,sign,r in sorted(events,key=lambda z:(z[0],z[1],z[2].asset,z[2].trade_id)):
        if sign<0:
            assert r.trade_id in active
            del active[r.trade_id];realized+=r.C_USD
        else:
            assert r.trade_id not in active;active[r.trade_id]=r
        lower=INITIAL+realized+sum(v.conservative_open_contribution_USD for v in active.values())
        row=dict(scope=scope,strategy=strategy,time=t.isoformat(),event='ENTRY' if sign>0 else 'EXIT',trade_id=r.trade_id,ZT=sum(v.asset=='ZT' for v in active.values()),MES=sum(v.asset=='MES' for v in active.values()),contracts=len(active),realized_USD=realized,observed_equity_lower_USD=lower,notional_at_entry_USD=sum(v.entry_notional_USD for v in active.values()))
        rows.append(row)
    assert not active
    x=pd.DataFrame(rows)
    assert abs(realized-g.C_USD.sum())<1e-8
    result=dict(scope=scope,strategy=strategy,known_trades=len(g),trade_days=g.date.nunique(),peak_ZT=int(x.ZT.max()),peak_MES=int(x.MES.max()),peak_total_contracts=int(x.contracts.max()),max_gross_entry_notional_USD=float(x.notional_at_entry_USD.max()),min_observed_equity_lower_USD=float(x.observed_equity_lower_USD.min()),ending_equity_USD=INITIAL+realized,net_USD=realized,conditional_return_pct=realized/INITIAL*100,uniform_margin_capacity_USD=float((x.loc[x.contracts.gt(0),'observed_equity_lower_USD']/x.loc[x.contracts.gt(0),'contracts']).min()),historical_NH_verified=False,unverified_open_price_slots=int(g.unverified_open_slots.sum()))
    for margin in [5000,10000,25000]:
        x[f'free_equity_margin{margin}']=x.observed_equity_lower_USD-x.contracts*margin
        result[f'peak_margin_{margin}']=int(x.contracts.max()*margin)
        result[f'min_free_equity_{margin}']=float(x[f'free_equity_margin{margin}'].min())
        result[f'breach_events_{margin}']=int(x[f'free_equity_margin{margin}'].lt(0).sum())
    return result,rows
