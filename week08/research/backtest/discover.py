"""Frozen E3 model: portable input adapter; no acquisition or new tuning."""
from .common import *
from .statistics import transform, fit, holm
from itertools import combinations

def supplement_prices(raw,m):
 dates=pd.date_range('2026-09-04',END);cuts=pd.DatetimeIndex([cutoff(d) for d in dates]);raw=raw.copy();raw['created_time']=pd.to_datetime(raw.created_time,utc=True);raw=raw[raw.created_time.ge(pd.Timestamp(m['open_time']))&raw.created_time.lt(pd.Timestamp(m['close_time']))&raw.yes_price.between(0,1)&raw['count'].gt(0)].sort_values(['created_time','trade_id']).drop_duplicates('trade_id');raw['ambiguous_last']=raw.created_time.map(raw.groupby('created_time').yes_price.nunique()).gt(1)
 z=pd.merge_asof(pd.DataFrame({'date':dates,'cutoff_utc':cuts}),raw.drop_duplicates('created_time',keep='last'),left_on='cutoff_utc',right_on='created_time',direction='backward');age=(z.cutoff_utc-z.created_time).dt.total_seconds()/3600;repeat=z.trade_id.eq(z.trade_id.shift())&z.trade_id.notna();life=(cuts>=pd.Timestamp(m['open_time']))&(cuts<pd.Timestamp(m['close_time']));ok=life&age.le(24)&~repeat&~z.ambiguous_last.eq(True)
 stamps=raw.created_time.astype('int64').to_numpy();end=cuts.astype('int64').to_numpy();lo=np.searchsorted(stamps,end-86400*10**9,side='right');hi=np.searchsorted(stamps,end,side='right');v=np.r_[0,np.cumsum(raw['count'])]
 z['P1']=z.yes_price.where(ok);z['ticker']=m['ticker'];z['last_age_hours']=age;z['last_repeated']=repeat;z['life_valid']=life;z['last_timestamp']=z.created_time;z['last_trade_id']=z.trade_id;z['last_count']=z['count'];z['daily_trades']=hi-lo;z['daily_volume']=v[hi]-v[lo];return z

def run(base, data, metadata, complete, quality, mapping, windows, expected):
 ms = metadata
 original_panels = {t: g.set_index('date') for t,g in base.groupby('ticker')}
 panels = {t: g.set_index('date') for t,g in data.groupby('ticker')}
 mapping = mapping[mapping.tier.eq('A') & mapping.futures_asset.isin(['ZT','MES'])].set_index('ticker')
 conf = read(FROZEN/'protocol_v26.json')
 oldr = expected
 windowrows=[];allc=[];allf=[];alla=[];audit=[]
 for w in windows.to_dict('records'):
  dates=pd.date_range(w['train_start'],w['train_end']);asof=cutoff(w['eval_start']);ps=original_panels if w['window']!='W060' else panels
  if w['window']!='W060':chosen=sorted(quality[quality.window.eq(w['window'])&quality.L0].ticker)
  else:
   chosen=[]
   for t,m in ms.items():
    if t not in ps:continue
    z=ps[t].reindex(dates);life=pd.Timestamp(m['open_time'])<=asof<pd.Timestamp(m['close_time']);trades=float(z.daily_trades.fillna(0).sum());active=int(z.daily_trades.fillna(0).gt(0).sum());ok=life and complete.get(t,False) and trades>=30 and active>=12
    audit.append(dict(window=w['window'],ticker=t,life=life,complete=complete.get(t,False),trades=trades,active_days=active,eligible=ok))
    if ok:chosen.append(t)
   chosen.sort()
  trans={};ad=[]
  for t in chosen:
   z=ps[t].reindex(dates);m=ms[t];assert pd.Timestamp(m['open_time'])<=asof<pd.Timestamp(m['close_time']) and z.daily_trades.sum()>=30 and z.daily_trades.gt(0).sum()>=12
   x,a=transform(z.P1.to_numpy(),conf);ad.append(dict(window=w['window'],ticker=t,**a))
   if a['status']=='OK':trans[t]=x
  raw=[]
  for a,b in combinations(sorted(trans),2):
   x,y=trans[a],trans[b];mask=np.isfinite(x)&np.isfinite(y);corr=np.corrcoef(x[mask],y[mask])[0,1] if mask.sum()>1 and np.std(x[mask])>0 and np.std(y[mask])>0 else np.nan
   for leader,follower in [(a,b),(b,a)]:
    if follower not in mapping.index:continue
    for lag in range(1,6):raw.append(dict(window=w['window'],leader=leader,follower=follower,lag=lag,co_movement=int(np.sign(corr)) if np.isfinite(corr) else 0,same_event=event_id(ms[leader])==event_id(ms[follower]),**fit(trans[leader],trans[follower],lag,True)))
  f=pd.DataFrame(raw,columns=['window','leader','follower','lag','co_movement','same_event','nobs','residual_df','sample_mask','f_stat','p_value','condition_number','status']);g=f[f.status.eq('OK')].sort_values(['p_value','leader','follower','lag'],kind='stable').drop_duplicates(['leader','follower']).copy();planned=sum(a!=b and b in mapping.index for a in chosen for b in chosen)
  if len(g):
   g['p_within']=np.minimum(1,g.p_value*5);g['p_holm_window']=holm(g.p_within,planned);g['rank']=range(1,len(g)+1);g=g.head(100);g['asset']=g.follower.map(mapping.futures_asset);g['mapping_sign']=g.follower.map(mapping.expected_direction).astype(int);g['leader_title']=g.leader.map(lambda t:ms[t]['title']);g['follower_title']=g.follower.map(lambda t:ms[t]['title']);g['train_end']=w['train_end'];g['eval_start']=w['eval_start'];g['eval_end']=w['eval_end'];allc.extend(g.to_dict('records'))
  same=None
  if w['window']!='W060':
   o=oldr[oldr.window.eq(w['window'])].sort_values('rank');same=len(o)==len(g) and (not len(g) or o[['leader','follower','lag','co_movement']].to_records(index=False).tolist()==g[['leader','follower','lag','co_movement']].to_records(index=False).tolist());assert same
   if len(g):assert np.allclose(o.p_value,g.p_value,rtol=1e-7,atol=1e-9)
  windowrows.append(dict(**w,L0=len(chosen),ADF=len(trans),successful_F=int(f.status.eq('OK').sum()),K=len(g),M=min(20,len(g)//5),active=len(g)>=10,original_match=same,planned_relationships=planned));allf.extend(raw);alla.extend(ad);print(windowrows[-1],flush=True)
 return pd.DataFrame(allc), pd.DataFrame(windowrows), pd.DataFrame(allf), pd.DataFrame(alla)
