from ..instruments import trade_symbol, feed_symbols
import json
import hashlib
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from ..common import stamp, digest, git_info, code_hash, write_json, write_csv, date_split
from ..data.align import MarketStore
from ..strategy.signals import decision, VARIANTS
from ..execution.paper_broker import PaperBroker
from .metrics import summary
from .event_study import study, lead_lag

def read_events(path):
    records=[json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]
    if not records:
        raise ValueError("empty_dataset")
    if any(e.get("data_kind") not in ("REAL","SYNTHETIC") for e in records):
        raise ValueError("missing_data_provenance")
    if len({e["data_kind"] for e in records})!=1:
        raise ValueError("mixed_real_and_synthetic_data")
    if any("received_at" not in e for e in records):
        raise ValueError("missing_local_availability_time")
    # Stable sort; receipt is the information clock. Provider time is never used to order replay.
    return sorted(records,key=lambda e:stamp(e["received_at"]))

def run(events,config,*,slippage=0,commission=0):
    if any(e['kind'] in ('bar','quote') and e.get('symbol') not in feed_symbols(config) for e in events):
        raise ValueError('dataset_instrument_mismatch')
    store=MarketStore(config)
    brokers={v:PaperBroker(config,v,slippage_ticks=slippage,commission=commission) for v in VARIANTS}
    signals=[]
    rejected=[]
    for e in events:
        now=stamp(e["received_at"])
        error=store.ingest(e)
        for broker in brokers.values():
            broker.clock(now) # exits get priority over candidate generation
        if error:
            rejected.append({"id":e.get("id"),"reason":error,"at":e["received_at"]})
            continue
        if e["kind"]=="quote" and e.get("symbol")==trade_symbol(config):
            for broker in brokers.values():
                broker.quote(e,store)
        if e["kind"]=="bar" and e.get("symbol")==trade_symbol(config):
            for v,broker in brokers.items():
                row=decision(store,now,v)
                row['date_partition'] = date_split(now, config)
                signals.append(row)
                if row['date_partition'] == 'test':
                    broker.signal(row,now)
    return store,brokers,signals,rejected

def evaluate(events,config,out,*,freeze=None,input_sha256=None):
    if not events or len({e.get('data_kind') for e in events})!=1 or events[0].get('data_kind') not in ('REAL','SYNTHETIC'):
        raise ValueError('invalid_or_mixed_data_provenance')
    events=sorted(events,key=lambda e:stamp(e['received_at']))
    out=Path(out)
    out.mkdir(parents=True,exist_ok=False)
    kind=events[0]["data_kind"]
    prefix="synthetic_" if kind=="SYNTHETIC" else ""
    now=datetime.now(timezone.utc)
    metadata={**git_info(),"code_sha256":code_hash(),"config_hash":digest(config),"execution_mode":"REPLAY",
        "trade_symbol":trade_symbol(config),"strategy_revision":config.get("universe",{}).get("strategy_revision","LEGACY_EQUITY"),"data_kind":kind,"data_sources":sorted({e.get("source","UNSPECIFIED") for e in events}),
        "run_timestamp":now.isoformat(),"evaluation_start":events[0]["received_at"],
        "evaluation_end":events[-1]["received_at"],"input_sha256":input_sha256,
        "verification_status":"SYNTHETIC_FUNCTIONAL_ONLY" if kind=="SYNTHETIC" else "EXPLORATORY_NOT_VERIFIED",
        "empirical_performance":"NOT VERIFIED","broker_orders_sent":0,"oos_status":"NOT VERIFIED"}
    if freeze:
        first=stamp(events[0]["received_at"])
        valid=(freeze.get('oos_eligible') is True and freeze.get('freeze_scope')=='FULL_EXPERIMENT'
               and freeze["config_hash"]==digest(config) and freeze["code_sha256"]==code_hash()
               and stamp(freeze["frozen_at"])<stamp(config["event"]["start"])
               and freeze.get("commit_sha") is not None and not freeze.get("working_tree_dirty")
               and kind=="REAL" and config.get('_selection') is not None
               and freeze.get('selection_hash') == config['_selection']['selection_hash'])
        metadata["oos_status"]="PRE_REGISTERED_EXPLORATORY" if valid else "NOT VERIFIED"
    meta_columns={k:metadata[k] for k in ("execution_mode","data_kind","commit_sha","code_sha256","config_hash","run_timestamp","verification_status")}
    def csvfile(name,rows,fields):
        write_csv(out/(prefix+name+".csv"),({**r,**meta_columns} for r in rows),fields)
    store,brokers,signals,rejected=run(events,config)
    comp=[]
    alltrades=[]
    for slip in config["costs"]["slippage_ticks_per_side"]:
        for fee in config["costs"]["assumed_commission_scenarios_per_side_usd"]:
            if slip==0 and fee==0:
                bs,ss=brokers,signals
            else:
                _,bs,ss,_=run(events,config,slippage=slip,commission=fee)
            baseline=None
            rows=[]
            for v,b in bs.items():
                row={"strategy":v,"slippage_ticks_per_side":slip,"commission_per_side_usd":fee,
                     "cost_status":"ASSUMED_SCENARIO","other_fees_per_side_usd":config['costs']['other_verified_fees_per_side_usd'] or 0,
                     **summary(b.trades,[s for s in ss if s["strategy"]==v],b),
                     **b.finish(events[-1]["received_at"])}
                if v=="B0":
                    baseline=row["net_pnl"]
                row["incremental_net_vs_B0"]=(row["net_pnl"]-baseline
                    if row["net_pnl"] is not None and baseline is not None else None)
                rows.append(row)
                alltrades.extend(b.trades)
            comp.extend(rows)
    es,aggregate=study(events,config)
    correlations=lead_lag(es)
    csvfile("signal_log",signals,["signal_id","decision_timestamp","strategy","valid","reason"])
    csvfile("orders",[{**o,"strategy":v,"execution_source":"LOCAL_SIMULATION"} for v,b in brokers.items() for o in b.ledger.orders()],["id","signal_id","strategy","status"])
    csvfile("fills",[{**f,"strategy":v,"execution_source":"LOCAL_SIMULATION"} for v,b in brokers.items() for f in b.ledger.fills()],["id","order_id","qty","price","executed","received"])
    csvfile("positions",[{**p,"strategy":v} for v,b in brokers.items() for p in b.positions],["at","strategy","quantity","state"])
    csvfile("trade_summary",alltrades,["signal_id","strategy","gross_pnl","net_pnl"])
    csvfile("strategy_comparison",comp,["strategy","slippage_ticks_per_side","commission_per_side_usd","net_pnl"])
    csvfile("event_study",es,["timestamp","group","horizon_minutes","forward_log_return"])
    csvfile("event_study_summary",aggregate,["group","horizon_minutes","n","mean_return"])
    csvfile('lead_lag',correlations,['horizon_minutes','n','correlation_shock_future','correlation_shock_past'])
    csvfile("execution_blocks",[{**r,"strategy":v} for v,b in brokers.items() for r in b.rejections],["at","strategy","reason"])
    write_json(out/(prefix+"data_quality.json"),{"metadata":metadata,
        "ingestion_counts":dict(store.quality),"ingestion_rejections":rejected,
        "signal_reasons":dict(Counter(s["reason"] or "valid" for s in signals)),
        "termination":{v:b.finish(events[-1]["received_at"]) for v,b in brokers.items()},
        "missing_costs":["verified commission","other verified fees"],
        "statistical_significance":"NOT ESTIMATED; one election; overlapping controls"})
    write_json(out/(prefix+"run_manifest.json"),metadata)
    report=("# EIST 실행 검증\n\n"
        f"- 데이터: **{kind}**\n- 실증 성과: **NOT VERIFIED**\n"
        f"- 모드: REPLAY / 브로커 주문 0\n- 입력 관측: {len(events)}\n"
        f"- 코드 SHA: {metadata['commit_sha']}\n- 코드 내용 해시: {metadata['code_sha256']}\n"
        f"- 설정 해시: {metadata['config_hash']}\n"
        "- 모든 체결은 다음 유효 호가를 사용한 로컬 시뮬레이션. 실제 NH 체결 아님.\n"
        "- 수수료/추가 비용은 미확인. 비용 표는 가정별 민감도 분석.\n"
        "- 아래 실행은 단위테스트 통과 보고가 아님. 테스트 결과는 tests_report.json 참조.\n"
        "- MDD는 완료 거래 누적손익 기준이며 장중 평가손실을 포함하지 않음.\n"
        "- 선거 1회. 통계적 유의성 및 연율화 지표를 산출하지 않음.\n\n"
        "|전략|완료 거래|순손익 USD (수수료 0·추가 슬리피지 0 가정)|종료 상태|\n"
        "|---|---:|---:|---|\n")
    for v,b in brokers.items():
        report+=f"|{v}|{len(b.trades)}|{sum(t['net_pnl'] for t in b.trades) if b.trades else 'N/A'}|{b.ledger.state}|\n"
    (out/(prefix+"validation_report.md")).write_text(report,encoding="utf-8",newline='\n')
    plot(events,comp,es,out,prefix,brokers,config)
    # Hash the artifacts after rendering; the manifest cannot hash itself.
    metadata["artifacts"]={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(out.iterdir())
                           if p.is_file() and p.name!=prefix+"run_manifest.json"}
    write_json(out/(prefix+"run_manifest.json"),metadata)
    return metadata,comp

def plot(events,comparison,event_study,out,prefix,brokers,config):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return
    prob=[e for e in events if e["kind"]=="probability" and e.get("bid") is not None and e.get("ask") is not None]
    quotes=[e for e in events if e["kind"]=="quote" and e.get("symbol")==trade_symbol(config)]
    fig,axes=plt.subplots(4,1,figsize=(11,11))
    if prob:
        axes[0].plot([stamp(e["received_at"]) for e in prob],[(e["bid"]+e["ask"])/2 for e in prob],label="YES midpoint")
        second=axes[0].twinx()
        second.plot([stamp(e["received_at"]) for e in quotes],[(e["bid"]+e["ask"])/2 for e in quotes],color="orange",label=trade_symbol(config))
    shock_times={r["timestamp"] for r in event_study if r["group"]=="shock"}
    for at in shock_times:
        axes[0].axvline(stamp(at),color="red",alpha=.3)
    rs=[r for r in event_study if r["group"]=="shock" and r["forward_log_return"] is not None]
    axes[1].scatter([r["horizon_minutes"] for r in rs],[r["forward_log_return"] for r in rs])
    axes[1].set(xlabel="Horizon (minutes)",ylabel="Forward log return (theoretical)")
    for v in VARIANTS:
        rows=[r for r in comparison if r["strategy"]==v and r["commission_per_side_usd"]==1]
        axes[2].plot([r["slippage_ticks_per_side"] for r in rows],
                     [r["net_pnl"] if r["net_pnl"] is not None else float("nan") for r in rows],marker="o",label=v)
    axes[2].set(xlabel="Additional slippage ticks / side; assumed fee USD 1 / side",ylabel="Scenario net PnL (USD)")
    axes[2].legend()
    for i,(variant,broker) in enumerate(brokers.items()):
        axes[3].bar([n+1+i*.18 for n in range(len(broker.trades))],
                    [t['net_pnl'] for t in broker.trades],width=.18,label=variant)
    axes[3].set(xlabel='Trade number; assumed zero fee / additional slippage',ylabel='Local trade PnL (USD)')
    axes[3].legend()
    fig.suptitle("SYNTHETIC FUNCTIONAL TEST - NOT EMPIRICAL PERFORMANCE" if prefix else "EXPLORATORY - NOT VERIFIED")
    fig.tight_layout()
    fig.savefig(out/(prefix+"diagnostics.png"),dpi=130)
    plt.close(fig)
