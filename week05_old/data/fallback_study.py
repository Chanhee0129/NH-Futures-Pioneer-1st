"""MGC London-open feasibility: paired pre/post volatility, never a substitute live order."""
import argparse
from dataclasses import asdict
from datetime import timedelta
from pathlib import Path
import math
import statistics
from week05_old.models import Event,LONDON,london_release
from week05_old.data.dataset import load,write
from week05_old.backtest.study import price_response
from week05_old.backtest.engine import bootstrap


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data',type=Path,default=Path('week05_old/runtime/dataset.json'))
    p.add_argument('--out',type=Path,default=Path('week05_old/results/mgc_fallback.json'))
    args=p.parse_args();data,bars,_=load(args.data)
    bars=[b for b in bars if b.symbol=='MGCZ26'];observed=[];excluded=[]
    if bars:
        as_of=max(b.received_at for b in bars)
        dates=sorted({b.start.astimezone(LONDON).date() for b in bars})
        for day in dates:
            if day.weekday()>=5:continue
            t=london_release(day,8)
            event=Event('london-open-'+day.isoformat(),'EUROPEAN_OPEN',t,None,None,None,
                        'deterministic://Europe/London/08:00',schedule_available_at=as_of)
            try:
                row=price_response(event,bars,'MGCZ26',as_of)
                if row['pre_volatility']>0:
                    row['volatility_ratio']=row['realized_volatility']/row['pre_volatility']
                    observed.append(row)
            except ValueError as exc:excluded.append({'date':day.isoformat(),'reason':str(exc)})
    ratios=[r['volatility_ratio'] for r in observed]
    write(args.out,{'status':'NO_GO','interpretation':'DESCRIPTIVE_OPEN_VS_PRE_OPEN; NOT_CAUSAL_AND_NOT_TRADING_PERFORMANCE',
          'symbol':'MGCZ26','covered_sessions':len(observed),'excluded_sessions':excluded,
          'median_post_pre_volatility_ratio':statistics.median(ratios) if ratios else None,
          'bootstrap_mean_ratio_95ci':bootstrap(ratios),'observed':observed,
          'six_month_same_clock_completeness':'NOT_MET','historical_active_contract':'NOT_VERIFIED',
          'other_strategy_ownership':'EXISTING_ACCOUNT_POSITION_UNTOUCHED','orders_sent':0})
    print('MGC completed same-clock windows:',len(observed),'NO_GO for deployment')


if __name__=='__main__':main()
