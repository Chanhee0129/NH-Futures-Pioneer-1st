"""Original relation votes; portfolio assembly is in research.py."""
from .common import *
from decimal import Decimal

def relation(r,date,panel,trigger,metadata):
 t=pd.Timestamp(date);d=panel[r['leader']].reindex([t-pd.Timedelta(days=1),t]);f=panel[r['follower']].reindex([t]).iloc[0];old,now=d.iloc[0],d.iloc[1];m=metadata;cut=cutoff(t)
 expired=any(cut>=pd.Timestamp(m[k]['close_time']) or cut<pd.Timestamp(m[k]['open_time']) for k in [r['leader'],r['follower']]);out=dict(old_price=old.P1,new_price=now.P1,follower_price=f.P1,old_timestamp=old.last_timestamp,new_timestamp=now.last_timestamp,follower_timestamp=f.last_timestamp,delta_pp=(now.P1-old.P1)*100,leader_sign=np.nan,stat_sign=r['co_movement'],llm_sign=r['llm_sign'],mapping_sign=r['mapping_sign'],stat_vote=np.nan,llm_vote=np.nan)
 if expired:return dict(out,status='EXPIRED_INELIGIBLE',stat_vote=0,llm_vote=0)
 if any(pd.isna(x) for x in [old.P1,now.P1,f.P1]):return dict(out,status='INPUT_UNAVAILABLE')
 if old.P1<=0:return dict(out,status='ZERO_PREVIOUS_UNDEFINED')
 delta=Decimal(str(now.P1))-Decimal(str(old.P1));sign=int(np.sign(float(delta)));out['leader_sign']=sign;fired=delta!=0 if trigger=='nonzero' else abs(delta)>Decimal('.10')
 if not fired:return dict(out,status='WAIT_NO_SIGNAL',stat_vote=0,llm_vote=0)
 return dict(out,status='SIGNAL',stat_vote=sign*int(r['co_movement'])*int(r['mapping_sign']),llm_vote=sign*int(r['llm_sign'])*int(r['mapping_sign']) if pd.notna(r['llm_sign']) else np.nan)
