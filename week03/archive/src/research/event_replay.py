"""Submission S0/S1/S2 replay. No Granger, fair-value or parameter optimization."""
from collections import Counter
from copy import deepcopy
from datetime import timedelta
import json
import math
from pathlib import Path
from ..common import stamp,iso,digest,write_json,write_csv,git_info,code_hash,KST
from ..strategy.political_features import PoliticalStore
from ..strategy.phase_signals import PhaseSignalEngine,make_reference,phase_entry_reason,flatten_reason
from ..execution.paper_broker import PaperBroker
from ..llm.semantic_validator import SemanticValidator,judgment_reason
from ..llm.mock import MockLLMProvider
from .shadow_comparison import compare_shadow
from .political_backtest import fixture as research_fixture


class EventPaper(PaperBroker):
    def guard(self,now):
        reason=super().guard(now)
        last=self.trades[-1]["exit_time"] if self.trades else None
        return reason or phase_entry_reason(self.config,now,last_exit_at=last)

    def clock(self,now):
        super().clock(now)
        if self.open_trade and self.exit_signal is None and flatten_reason(self.config,now):
            self.exit_signal=(stamp(now),"daily_2330_target_liquidation")


def fixture(config):
    selections,_,_=research_fixture(config,1)
    c=deepcopy(config);c["_political_selections"]=selections
    events=[];references={}
    for phase_index,phase in enumerate(c["phases"]):
        base=.52+.03*phase_index;ref_at=stamp(phase["reference_at"])
        def probability(at,p,role="senate"):
            return {**selections[role],"kind":"probability","bid":p-.001,"ask":p+.001,
                "active":True,"closed":False,"accepting_orders":True,
                "received_at":iso(at),"observed_at":iso(at),"data_kind":"SYNTHETIC",
                "source":"SYNTHETIC_EVENT_FIXTURE","update_id":role+iso(at)}
        reference=probability(ref_at,base)
        references[phase["id"]]=make_reference(c,phase,reference,
            collection_started_at=ref_at-timedelta(minutes=1),captured_at=ref_at)
        times=[stamp(phase["start"])+timedelta(minutes=i) for i in range(270)]
        times.extend([stamp(phase["flatten_at"]),stamp(phase["flatten_at"])+timedelta(seconds=2)])
        for i,at in enumerate(times):
            p=base+.07*math.sin(i/30)
            events.extend([probability(at,p),probability(at,.6+.02*math.sin(i/40),"house")])
            price=round(80+.17*math.sin(i/17+phase_index),2)
            for delay in (.1,1.1):
                t=at+timedelta(seconds=delay)
                events.append({"kind":"quote","symbol":"MCL","nh_symbol":"MCLZ26",
                    "bid":price,"ask":round(price+.01,2),"session_open":True,
                    "received_at":iso(t),"observed_at":iso(t),"data_kind":"SYNTHETIC",
                    "source":"SYNTHETIC_EVENT_FIXTURE","id":"q"+iso(t)})
    first=stamp(c["phases"][0]["start"])
    docs=[{"id":"synthetic-mechanism","source":"SYNTHETIC_FIXTURE",
           "published_at":iso(first-timedelta(hours=1)),"received_at":iso(first-timedelta(minutes=59)),
           "text":"Synthetic fixture only: both political pressure and congressional constraint are unverified."}]
    return selections,references,events,docs


def replay(config,events,references,*,documents=(),mock_llm=False,llm_delay_seconds=2,
           mock_decision="ALLOW",saved_records=None):
    if config["political"]["policy"] not in ("S0","S1","S2"):
        raise ValueError("event_replay_requires_submission_policy")
    c=deepcopy(config)
    kinds={e.get("data_kind") for e in events}
    if len(kinds)!=1 or not kinds<={"REAL_VERIFIED","SYNTHETIC","HISTORICAL_RESEARCH"}:
        raise ValueError("mixed_replay_provenance")
    if mock_llm and kinds!={"SYNTHETIC"}:raise ValueError("mock_requires_synthetic_fixture")
    if mock_llm:c["llm"].update(enabled=True,provider="mock")
    store=PoliticalStore(c);engine=PhaseSignalEngine(store,references)
    records=dict(saved_records or {});signals=[];candidates={};consumed={"S1":set(),"S2":set()}
    tick=[stamp(events[0]["received_at"])]
    provider=MockLLMProvider(mock_decision) if mock_llm else None
    validator=SemanticValidator(c,provider,clock=lambda:tick[0]+timedelta(seconds=llm_delay_seconds if mock_llm else 0))

    def decision(_store,at,variant):
        row=engine.decision(at)
        if variant=="S2" and row["valid"]:
            why=judgment_reason(records.get(row["signal_id"]),row,c,at)
            row.update(valid=not why,reason=why)
        return row
    kwargs={"commission":c["costs"]["research_commission_per_side_usd"],
            "slippage_ticks":c["costs"]["research_slippage_ticks_per_side"],"decision_fn":decision}
    s1=EventPaper(c,"S1",**kwargs);s2=EventPaper(c,"S2",**kwargs)
    last=None
    for event in events:
        at=stamp(event["received_at"]);tick[0]=at
        if last and at<last:raise ValueError("receive_timestamp_reversal")
        last=at
        error=store.ingest(event)
        if error=="mixed_data_provenance":raise ValueError(error)
        candidate=engine.decision(at)
        if candidate["valid"] and candidate["signal_id"] not in candidates:
            candidates[candidate["signal_id"]]=deepcopy(candidate)
            if candidate["signal_id"] not in records:
                records[candidate["signal_id"]]=validator.evaluate(candidate,documents,at=at)
        for paper in (s1,s2):
            paper.clock(at)
            if paper.open_trade and paper.exit_signal is None:
                if candidate["direction"]==-paper.open_trade["side"]:
                    paper.exit_signal=(at,"opposite_political_signal")
                elif error and event.get("role")!="house":
                    paper.exit_signal=(at,"data_outage")
            if event["kind"]!="quote":continue
            paper.quote(event,store)
            if paper.open_trade:consumed[paper.variant].add(paper.open_trade["signal_id"])
            row=decision(store,at,paper.variant)
            reasons=[row["reason"],paper.guard(at),store.quote_reason(event,at)]
            if row["signal_id"] in consumed[paper.variant]:reasons.append("political_episode_consumed")
            row.update(valid=not any(reasons),blocking_reasons=[x for x in reasons if x],strategy=paper.variant,
                       execution_mode="REPLAY",quantity=1)
            if row["valid"]:paper.signal(row,at)
            signals.append(row)
    metrics=[]
    for paper in (s1,s2):
        status=paper.finish(last)
        trades=paper.trades;pnls=[t["net_pnl"] for t in trades]
        metrics.append({"strategy":paper.variant,"data_kind":next(iter(kinds)),"execution_mode":"REPLAY",
            "candidate_signals":len(candidates),"entries":sum(paper.daily_entries.values()),
            "completed_trades":len(trades),"gross_pnl_usd":sum(t["gross_pnl"] for t in trades),
            "net_pnl_usd":sum(pnls),"loss_trades":sum(p<0 for p in pnls),"worst_trade_usd":min(pnls,default=0),
            "holding_seconds":sum((stamp(t["exit_time"])-stamp(t["entry_time"])).total_seconds() for t in trades),
            "commission_usd":sum(t["commission"] for t in trades),
            "slippage_usd":sum(t["slippage_cost"] for t in trades),**status})
    comparison=compare_shadow(s1,s2,records,candidates,signals)
    metrics[1]["net_pnl_usd"]=comparison["s2_net_pnl_usd"]
    metrics[1]["execution_mode"]="SHADOW_COUNTERFACTUAL"
    metrics.insert(0,{"strategy":"S0","data_kind":next(iter(kinds)),"execution_mode":"NO_TRADE",
                      "entries":0,"completed_trades":0,"gross_pnl_usd":0,"net_pnl_usd":0,"safe_to_stop":True})
    return {"config":c,"events":events,"references":references,"metrics":metrics,"signals":signals,
            "candidates":list(candidates.values()),"llm":list(records.values()),"s1":s1,"s2":s2,
            "comparison":comparison,"quality":dict(store.quality),
            "blocking_reasons":dict(Counter(r for s in signals if s["strategy"]=="S1" for r in s["blocking_reasons"]))}


def save(output,result):
    output=Path(output);output.mkdir(parents=True,exist_ok=False)
    c=result["config"];kind=result["metrics"][0]["data_kind"]
    def rows(values,mode="REPLAY"):
        return [{**v,"data_kind":kind,"execution_mode":mode} for v in values]
    write_json(output/"config_snapshot.json",c)
    write_json(output/"references.json",{"references":result["references"]})
    with (output/"market_events.jsonl").open("w",encoding="utf-8") as f:
        for e in result["events"]:f.write(json.dumps(e)+"\n")
    political=[{**e,"probability":(e["bid"]+e["ask"])/2} for e in result["events"] if e["kind"]=="probability"]
    from ..strategy.phase_signals import phase_at
    for e in political:
        phase=phase_at(c,e["received_at"]);e["event_phase"]=phase["id"] if phase else None
        ref=result["references"].get(e["event_phase"]) if e.get("role")=="senate" else None
        e["reference_probability"]=ref["probability"] if ref else None
        e["delta_p"]=e["probability"]-ref["probability"] if ref else None
    write_csv(output/"political_probabilities.csv",rows(political),["event_phase","market_id","probability","reference_probability","delta_p"])
    write_csv(output/"political_signals.csv",result["signals"],["signal_id","strategy","decision_timestamp","direction","reason"])
    write_json(output/"candidates.json",result["candidates"])
    write_json(output/"llm_records.json",result["llm"])
    llm_rows=[{"signal_id":r.get("signal_id"),"model":r.get("model_returned"),"completed_at":r.get("completed_at"),
               "decision":r.get("response",{}).get("decision","ABSTAIN"),"reason":r.get("reason") or r.get("response",{}).get("semantic_assessment"),
               "evidence_ids":r.get("response",{}).get("supporting_evidence_ids",[]),"prompt_hash":r.get("prompt_hash"),
               "usage":r.get("usage"),"cost_usd":r.get("cost_usd"),"status":r["status"]} for r in result["llm"]]
    write_csv(output/"llm_shadow.csv",rows(llm_rows,"SHADOW_ONLY"),["signal_id","decision","reason"])
    for name,values in (("orders",result["s1"].ledger.orders()),("fills",result["s1"].ledger.fills()),("trades",result["s1"].trades)):
        write_csv(output/(name+".csv"),rows(values),["signal_id","data_kind","execution_mode"])
    write_csv(output/"shadow_trades.csv",rows(result["s2"].trades,"SHADOW_COUNTERFACTUAL"),["signal_id","net_pnl"])
    write_csv(output/"strategy_comparison.csv",result["metrics"],["strategy","data_kind","execution_mode","entries","net_pnl_usd"])
    write_json(output/"shadow_comparison.json",result["comparison"])
    write_json(output/"validation_summary.json",{"research_implementation":"PASS_SYNTHETIC_E2E" if kind=="SYNTHETIC" else "REPLAY_COMPLETED",
        "data_verification":"NOT_ASSERTED_BY_REPLAY","execution_verification":"NO_BROKER_ORDERS",
        "quality":result["quality"],"blocking_reasons":result["blocking_reasons"]})
    manifest={"strategy":"PECO-EVENT-v2","data_kind":kind,"execution_mode":"REPLAY",
              "source":"DETERMINISTIC_FIXTURE" if kind=="SYNTHETIC" else "SUPPLIED_RECORDED_OBSERVATIONS",
              "actual_broker_orders":0,"actual_mcl_fills":0,"hypothesis":c["political"]["hypothesis"],
              "threshold":c["political"]["probability_threshold"],
              "config_hash":digest(c),"data_hash":digest(result["events"]),"code_hash":code_hash(),**git_info(),
              "future_fixture_is_not_observed_election":kind=="SYNTHETIC"}
    write_json(output/"run_manifest.json",manifest)
    lines=["# PECO 이벤트 replay","",f"데이터: **{kind}**. 실제 브로커 주문·체결: **0건**.",
           "S1 방향은 단계별 기준확률 대비 ±5%p이다. S2는 주문 권한 없는 반사실적 비교다.","",
           "| 전략 | 진입 | 순손익 USD |","|---|---:|---:|"]
    lines.extend(f"| {m['strategy']} | {m['entries']} | {m['net_pnl_usd']} |" for m in result["metrics"])
    lines.extend(["","합성 결과는 실제 선거 성과가 아니다. 지연된 LLM ALLOW는 이후 호가를 사용한다.",
                  "호가 부족·미청산 ALLOW의 S2 순손익은 계산 불가로 남긴다."])
    (output/"report.md").write_text("\n".join(lines)+"\n",encoding="utf-8")
    charts(output,result)
    return manifest


def charts(output,result):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    out=Path(output)/"figures";out.mkdir()
    kind=result["metrics"][0]["data_kind"]
    fig,ax=plt.subplots(figsize=(11,4))
    p=[e for e in result["events"] if e.get("role")=="senate"]
    q=[e for e in result["events"] if e["kind"]=="quote"]
    ax.plot([stamp(e["received_at"]) for e in p],[(e["bid"]+e["ask"])/2 for e in p],color="blue")
    ax.set_ylabel("Democratic Senate probability");ax.set_xlabel("UTC (KST = UTC + 9h)")
    twin=ax.twinx();twin.plot([stamp(e["received_at"]) for e in q],[(e["bid"]+e["ask"])/2 for e in q],color="orange")
    twin.set_ylabel("MCL USD/barrel");ax.set_title(kind+" | Political expectations and MCL; not proof of lead-lag")
    fig.tight_layout();fig.savefig(out/"political_vs_mcl.png",dpi=140);plt.close(fig)
    fig,ax=plt.subplots(figsize=(7,4))
    metrics=result["metrics"];ax.bar([m["strategy"] for m in metrics],[m["net_pnl_usd"] or 0 for m in metrics])
    for i,m in enumerate(metrics):
        if m["net_pnl_usd"] is None:ax.text(i,0,"NOT ESTIMABLE",ha="center")
    ax.set_title(kind+" | S0 / S1 / S2 (S2 counterfactual only)");ax.set_ylabel("Net USD, assumed costs")
    fig.tight_layout();fig.savefig(out/"strategy_comparison.png",dpi=140);plt.close(fig)
    fig,ax=plt.subplots(figsize=(7,4));v=result["comparison"]
    ax.bar(["Blocked baseline losses","Missed baseline profits"],[v["blocked_loss_usd"],v["missed_profit_usd"]])
    ax.set_title(kind+" | Shadow attribution, not causal efficacy");ax.set_ylabel("USD")
    fig.tight_layout();fig.savefig(out/"llm_shadow.png",dpi=140);plt.close(fig)
