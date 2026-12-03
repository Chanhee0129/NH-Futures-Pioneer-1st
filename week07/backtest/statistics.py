"""Unchanged SSR F model; optional common two-direction calendar mask."""
import numpy as np
from scipy.stats import f as fdist
from statsmodels.tsa.stattools import adfuller
from .common import longest

def transform(prob,cfg):
 p=np.asarray(prob,float);p=np.clip(p,cfg['epsilon'],1-cfg['epsilon']);x=np.log(p/(1-p));a,b=longest(np.isfinite(x))
 r=dict(longest_run=b-a,level_p=np.nan,difference_p=np.nan,difference_order=0,difference_run=0,clipped=int(((np.asarray(prob)<cfg['epsilon'])|(np.asarray(prob)>1-cfg['epsilon'])).sum()),status='INSUFFICIENT_LEVEL_RUN')
 if b-a<20:return np.full(len(x),np.nan),r
 if np.ptp(x[a:b])<1e-12:r['status']='CONSTANT';return np.full(len(x),np.nan),r
 try:
  r['level_p']=float(adfuller(x[a:b],maxlag=1,regression='c',autolag=None)[1])
  if r['level_p']<.05:r['status']='OK';return x,r
  d=np.r_[np.nan,np.diff(x)];a,b=longest(np.isfinite(d));r.update(difference_order=1,difference_run=b-a)
  if b-a<20:r['status']='INSUFFICIENT_DIFFERENCE_RUN';return np.full(len(x),np.nan),r
  if np.ptp(d[a:b])<1e-12:r['status']='CONSTANT_DIFFERENCE';return np.full(len(x),np.nan),r
  r['difference_p']=float(adfuller(d[a:b],maxlag=1,regression='c',autolag=None)[1])
  if r['difference_p']<.05:r['status']='OK';return d,r
  r['status']='NONSTATIONARY_AFTER_DIFFERENCE'
 except (ValueError,np.linalg.LinAlgError):r['status']='ADF_NUMERICAL'
 return np.full(len(x),np.nan),r

def design(x,y,lag,shared=True):
 n=len(x);xl=np.column_stack([np.r_[np.full(j,np.nan),x[:-j]] for j in range(1,lag+1)]);yl=np.column_stack([np.r_[np.full(j,np.nan),y[:-j]] for j in range(1,lag+1)])
 mask=np.isfinite(y)&np.isfinite(xl).all(axis=1)&np.isfinite(yl).all(axis=1)
 if shared:mask&=np.isfinite(x)
 r=np.column_stack([np.ones(mask.sum()),yl[mask]]);u=np.column_stack([r,xl[mask]])
 return mask,y[mask],r,u

def fit(x,y,lag,shared=True):
 mask,target,r,u=design(x,y,lag,shared);n=len(target);k=2*lag+1
 bits=sum(1<<int(i) for i in np.flatnonzero(mask));out=dict(nobs=n,residual_df=n-k,sample_mask=hex(bits),f_stat=np.nan,p_value=np.nan,condition_number=np.nan,status='TOO_FEW_OBSERVATIONS')
 if n<20 or n-k<10:return out
 out['condition_number']=float(np.linalg.cond(u))
 if np.linalg.matrix_rank(u)!=k or out['condition_number']>1e12:out['status']='SINGULAR_OR_ILL_CONDITIONED';return out
 er=target-r@np.linalg.lstsq(r,target,rcond=None)[0];eu=target-u@np.linalg.lstsq(u,target,rcond=None)[0];ssr=float(er@er);ssu=float(eu@eu)
 if ssu<=np.finfo(float).eps*max(1,float(target@target)):out['status']='ZERO_RESIDUAL';return out
 f=max(0,(ssr-ssu)/lag/(ssu/(n-k)));out.update(f_stat=f,p_value=float(fdist.sf(f,lag,n-k)),status='OK');return out

def holm(values,planned):
 p=np.asarray(values,float);order=np.argsort(p,kind='stable');out=np.empty(len(p));running=0.
 for k,i in enumerate(order):running=max(running,(planned-k)*p[i]);out[i]=min(1.,running)
 return out
