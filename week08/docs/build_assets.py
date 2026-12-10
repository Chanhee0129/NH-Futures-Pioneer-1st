"""Build README figures from committed result CSVs; no market/API/model calls.

Optional documentation dependencies: matplotlib, pillow.
Usage: python docs/build_assets.py (from week08, or any working directory).
"""
from pathlib import Path
import csv
from decimal import Decimal
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter
from matplotlib import font_manager

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'docs/assets'
OUT.mkdir(parents=True,exist_ok=True)
FONT=next((f.name for f in font_manager.fontManager.ttflist if f.name in ['Malgun Gothic','Noto Sans CJK KR','NanumGothic']), 'DejaVu Sans')
plt.rcParams.update({'font.family':FONT,'axes.unicode_minus':False,'svg.fonttype':'path','font.size':11,'figure.facecolor':'#101923','axes.facecolor':'#101923','text.color':'#e9eff5','axes.labelcolor':'#becbd8','xtick.color':'#becbd8','ytick.color':'#becbd8','axes.edgecolor':'#354354'})

def rows(name):
    with (ROOT/'results'/name).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))

trades=rows('actual_demo_trades.csv')
dates=sorted({t['entry_at'][:10] for t in trades}|{t['exit_at'][:10] for t in trades if t['exit_at']})
daily=[sum((Decimal(t['gross_usd']) for t in trades if t['status']=='CLOSED' and t['exit_at'][:10]==day),Decimal(0)) for day in dates]
cumulative=[];total=Decimal(0)
for value in daily:total+=value;cumulative.append(float(total))
assert total==Decimal('442.5000')
fig,ax=plt.subplots(figsize=(11.8,4.2),layout='constrained')
xs=list(range(len(dates)))
ax.plot(xs,cumulative,color='#67d4b4',linewidth=3,marker='o',markersize=7,zorder=3)
ax.fill_between(xs,cumulative,alpha=.11,color='#67d4b4')
for x,value in zip(xs,cumulative):ax.annotate(f'${value:,.2f}',(x,value),xytext=(0,12),textcoords='offset points',ha='center',color='#e9eff5',weight='bold')
ax.set_xticks(xs,[d[5:].replace('-','/') for d in dates]);ax.set_ylim(-35,525);ax.set_xlim(-.3,3.3)
ax.yaxis.set_major_formatter(FuncFormatter(lambda v,_:f'${v:,.0f}'));ax.grid(axis='y',color='#354354',alpha=.65,linewidth=.7)
ax.set_title('실제 NH 모의거래 · 누적 실현손익',loc='left',fontweight='bold',pad=18)
ax.set_xlabel('2026년 · 청산일 KST 기준 | 비용 전 · 4건 청산 · 마지막 거래비용 미확인',labelpad=14)
ax.spines[['top','right']].set_visible(False)
for ext in ['svg','png']:fig.savefig(OUT/f'actual-cumulative-pnl.{ext}',dpi=180,metadata={'Creator':'Semantic Alpha documentation'} if ext=='svg' else None)
plt.close(fig)

research=rows('prior_research_202609_11.csv')
labels=['선물 가격 추세','통계 관계 선정','LLM 관계 재정렬','LLM 방향 판단','LLM 관계·방향']
values=[float(t['net_usd']) for t in research]
assert round(values[2]-values[1],2)==284.06
fig,ax=plt.subplots(figsize=(11.8,4.5),layout='constrained')
bars=ax.barh(labels,values,color=['#8492a2','#709bc9','#67d4b4','#8492a2','#a99dcf'],height=.55)
ax.invert_yaxis();ax.axvline(0,color='#6a7b8d',linewidth=.8);ax.grid(axis='x',color='#354354',alpha=.65,linewidth=.7);ax.set_axisbelow(True)
for bar,value in zip(bars,values):ax.text(value+(25 if value>=0 else -25),bar.get_y()+bar.get_height()/2,f'{"+" if value>0 else "-"}${abs(value):,.2f}',va='center',ha='left' if value>=0 else 'right',weight='bold')
ax.set_xlim(-1100,1630);ax.xaxis.set_major_formatter(FuncFormatter(lambda v,_:f'${v:,.0f}'))
ax.set_title('공통 15일 · 비용 후 가상 손익',loc='left',fontweight='bold',pad=18)
ax.set_xlabel('2026년 9–11월 연구 | 실제 모의체결 아님 · LLM 재정렬 차이는 한 거래에서 발생',labelpad=14)
ax.spines[['top','right']].set_visible(False)
for ext in ['svg','png']:fig.savefig(OUT/f'research-comparison.{ext}',dpi=180,metadata={'Creator':'Semantic Alpha documentation'} if ext=='svg' else None)
plt.close(fig)

banner='''<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="320" viewBox="0 0 1200 320" role="img" aria-labelledby="title desc">
<title id="title">Semantic Alpha</title><desc id="desc">EVENT-DRIVEN FUTURES RESEARCH. NH Futures Pioneer, Team 10. Statistical discovery, semantic selection, verified execution.</desc>
<defs><linearGradient id="bg" x2="1" y2="1"><stop stop-color="#0a111b"/><stop offset="1" stop-color="#18283c"/></linearGradient></defs>
<rect width="1200" height="320" rx="18" fill="url(#bg)"/>
<g stroke="#a9dc60" stroke-width="9" stroke-linecap="round"><path d="M54 117V101M71 117V83M88 117V94M105 117V64"/></g>
<text x="140" y="112" fill="#f5f8fc" font-family="Segoe UI,Arial,sans-serif" font-weight="700" font-size="56" letter-spacing="-1.7">Semantic Alpha</text>
<text x="141" y="148" fill="#a9bdd3" font-family="Segoe UI,Arial,sans-serif" font-size="16" letter-spacing="3.6">EVENT-DRIVEN FUTURES RESEARCH</text>
<path d="M54 189H1146" stroke="#344458"/>
<text x="54" y="231" fill="#edf3f9" font-family="Segoe UI,Arial,sans-serif" font-size="21">Statistical discovery. Semantic selection. Verified execution.</text>
<text x="54" y="276" fill="#9cb0c5" font-family="Segoe UI,Arial,sans-serif" font-size="13" letter-spacing="1.6">NLP + QUANT RESEARCH</text>
<text x="1146" y="276" text-anchor="end" fill="#9cb0c5" font-family="Segoe UI,Arial,sans-serif" font-size="13" letter-spacing="1.2">NH FUTURES PIONEER / TEAM 10 / 2026</text>
<g fill="none" stroke="#536c88" stroke-width="1.2"><path d="M865 66C930 66 938 120 1004 120S1060 71 1123 71"/><path d="M865 120C933 120 938 66 1004 66S1060 120 1123 120"/></g>
<g fill="#a9dc60"><circle cx="865" cy="66" r="4"/><circle cx="1004" cy="120" r="4"/><circle cx="1123" cy="71" r="4"/></g>
<g fill="#7796b7"><circle cx="865" cy="120" r="4"/><circle cx="1004" cy="66" r="4"/><circle cx="1123" cy="120" r="4"/></g>
</svg>'''
(OUT/'semantic-alpha-banner.svg').write_text(banner,encoding='utf-8')
print('Generated 2 result figures (SVG/PNG) and the brand banner.')

# Matplotlib writes padded SVG path lines; trim them for clean Git diffs.
for svg in OUT.glob("*.svg"):
    svg.write_text("\n".join(line.rstrip() for line in svg.read_text(encoding="utf-8").splitlines())+"\n",encoding="utf-8")
