"""Render static research figures from saved evidence, not screenshots of a trading account."""
from collections import Counter
from datetime import timedelta
import json
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from week05_old.data.dataset import load,write
from week05_old.models import instant


def main():
    root=Path('week05_old/results');out=Path('week05_old/screenshots');out.mkdir(exist_ok=True)
    data,bars,events=load(root/'market_sample.json')
    inventory=json.loads((root/'data_inventory.json').read_text(encoding='utf-8'))
    coverage=[]
    for symbol in ('M6BZ26','6BZ26','MGCZ26'):
        times={b.start for b in bars if b.symbol==symbol}
        for e in events:
            expected=[e.event_time+timedelta(minutes=i) for i in range(-30,34)]
            coverage.append({'symbol':symbol,'event_id':e.event_id,'event_time':e.event_time.isoformat(),
                             'present':sum(t in times for t in expected),'expected':64,
                             'missing':sum(t not in times for t in expected),'event_type':e.kind})
    write(root/'window_coverage.json',coverage)
    fig,axes=plt.subplots(2,1,figsize=(11,7),layout='constrained')
    colors={'M6BZ26':'#c15e26','6BZ26':'#227c9d','MGCZ26':'#59965b'}
    for i,symbol in enumerate(colors):
        row=inventory['quality'][symbol];start=instant(row['first_utc']);end=instant(row['last_utc'])
        axes[0].plot([start,end],[i,i],lw=12,color=colors[symbol],solid_capstyle='butt')
        axes[0].text(end+timedelta(days=3),i,f"{row['unique_bars']:,} bars",va='center',fontsize=10)
    axes[0].set_yticks([0,1,2],list(colors));axes[0].set_xlim(instant('2026-05-01T00:00:00Z'),instant('2026-12-30T00:00:00Z'))
    axes[0].xaxis.set_major_formatter(mdates.DateFormatter('%Y-%m'));axes[0].set_title('Observed contract-bar span (UTC); gaps are not filled')
    axes[0].grid(axis='x',alpha=.2)
    for symbol in ('M6BZ26','6BZ26'):
        rows=[r for r in coverage if r['symbol']==symbol and r['present']]
        axes[1].scatter([instant(r['event_time']) for r in rows],[r['present']/64*100 for r in rows],label=symbol,color=colors[symbol],s=45)
    axes[1].axhline(100,color='#666',ls='--',lw=1,label='Complete 64-minute window')
    axes[1].set_ylim(0,110);axes[1].set_ylabel('Present minute bars (%)');axes[1].set_title('GBP event-window completeness; no validated trading windows')
    axes[1].xaxis.set_major_formatter(mdates.DateFormatter('%m-%d'));axes[1].legend(loc='lower left');axes[1].grid(alpha=.2)
    fig.savefig(out/'data_coverage.png',dpi=150);plt.close(fig)
    fallback=json.loads((root/'mgc_fallback.json').read_text(encoding='utf-8'))
    ratios=[r['volatility_ratio'] for r in fallback['observed']]
    fig,ax=plt.subplots(figsize=(9,4.5),layout='constrained')
    ax.hist(ratios,bins=16,color='#227c9d',edgecolor='white')
    ax.axvline(1,color='#333',ls='--',label='Post = pre')
    if ratios:ax.axvline(fallback['median_post_pre_volatility_ratio'],color='#c15e26',lw=2,label=f"Median {fallback['median_post_pre_volatility_ratio']:.3f}")
    ax.set(title=f"MGC London open: {len(ratios)} complete sessions (descriptive only)",xlabel='30-minute post-open / pre-open realized volatility',ylabel='Sessions')
    ax.legend();fig.savefig(out/'mgc_open_volatility.png',dpi=150);plt.close(fig)
    print('Rendered evidence figures; no account screenshots fabricated')


if __name__=='__main__':main()
