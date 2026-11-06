"""Eight exportable scientific figures. Synthetic labels cannot be removed."""
from collections import Counter
from pathlib import Path
import json


def charts(output, events, results):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from ..common import stamp
    folder=Path(output)/"figures"
    folder.mkdir(exist_ok=True)
    kind=events[0]["data_kind"] if events else "NO_DATA"
    def save(name,title):
        plt.title(kind+" | "+title+"\nExploratory; no alpha claim")
        plt.tight_layout()
        plt.savefig(folder/(name+".png"),dpi=140)
        plt.close()
    for role,index in (("senate",1),("house",2)):
        rows=[e for e in events if e.get("role")==role]
        plt.figure(figsize=(9,4))
        plt.plot([stamp(e["received_at"]) for e in rows],[(e["bid"]+e["ask"])/2 for e in rows])
        plt.ylabel("Democratic control probability");plt.xlabel("UTC")
        save(str(index)+"_"+role,role)
    ps=[e for e in events if e.get("role")=="senate"]
    qs=[e for e in events if e["kind"]=="quote"]
    fig,ax=plt.subplots(figsize=(9,4))
    ax.plot([stamp(e["received_at"]) for e in ps],[(e["bid"]+e["ask"])/2 for e in ps],color="blue")
    ax.set_ylabel("Senate probability",color="blue")
    ax2=ax.twinx();ax2.plot([stamp(e["received_at"]) for e in qs],[(e["bid"]+e["ask"])/2 for e in qs],color="orange")
    ax2.set_ylabel("MCL USD/barrel",color="orange");ax.set_xlabel("UTC")
    save("3_probability_oil","Common time axis")
    stats=json.loads((Path(output)/"statistics.json").read_text(encoding="utf-8"))
    rows=[r for r in stats.get("outcomes",[]) if r["horizon_minutes"]==15]
    plt.figure(figsize=(7,4));plt.scatter([r["shock_S"] for r in rows],[r["forward_return"] for r in rows],s=8)
    plt.xlabel("15-minute log-odds shock");plt.ylabel("Forward 15-minute return")
    save("4_shock_return","Overlapping descriptive observations")
    plt.figure(figsize=(10,4))
    plt.bar([r["metrics"]["policy"]+r["metrics"]["hypothesis"] for r in results],
            [r["metrics"]["net_pnl_usd"] or 0 for r in results])
    for i,r in enumerate(results):
        if r["metrics"]["net_pnl_usd"] is None:
            plt.text(i,0,"N/E",ha="center",va="bottom",fontsize=8)
    plt.xticks(rotation=60);plt.ylabel("Net USD, assumed costs")
    save("5_strategy_comparison","P4 bars are NOT ESTIMABLE, not measured performance")
    plt.figure(figsize=(7,4))
    subset=[r for r in results if r["metrics"]["policy"] in ("P1","P3") and r["metrics"]["hypothesis"]!="H0"]
    plt.bar([r["metrics"]["policy"]+r["metrics"]["hypothesis"] for r in subset],[r["metrics"]["net_pnl_usd"] for r in subset])
    save("6_llm_comparison","P3 Mock is a wiring check, not LLM efficacy")
    plt.figure(figsize=(9,4))
    for r in results:
        if r["metrics"]["policy"]=="P1" and r["metrics"]["hypothesis"]=="H+":
            pnls=[t["net_pnl"] for t in r["trades"]]
            equity=[0]
            for x in pnls: equity.append(equity[-1]+x)
            dd=[x-max(equity[:i+1]) for i,x in enumerate(equity)]
            plt.bar(range(1,len(pnls)+1),pnls,alpha=.4,label="Trade PnL")
            plt.plot(equity,label="Closed-trade equity");plt.plot(dd,label="Drawdown")
    plt.legend();plt.ylabel("USD");plt.xlabel("Trade")
    save("7_pnl_drawdown","P1 H+")
    blocks=Counter()
    for r in results: blocks.update(r["block_reasons"])
    pairs=blocks.most_common(10)
    plt.figure(figsize=(10,5));plt.barh([k for k,v in pairs],[v for k,v in pairs])
    save("8_block_reasons","Decision blocks (not independent signals)")
