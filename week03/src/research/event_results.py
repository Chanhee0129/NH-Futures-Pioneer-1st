"""Public, credential-free event exports; broker truth is kept distinct from replay."""
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
from ..common import stamp, iso, digest, code_hash, git_info, write_json, write_csv, KST
from ..strategy.phase_signals import PhaseSignalEngine, phase_at, load_references
from ..strategy.political_features import PoliticalStore


def export_run(config, path, events, *, signals=(), trades=(), llm=(), manifest=None, mode="READ_ONLY_COLLECTION"):
    path=Path(path);path.mkdir(parents=True,exist_ok=True)
    kinds={e.get("data_kind") for e in events}
    if kinds and kinds!={"REAL_VERIFIED"}:
        raise ValueError("public_live_export_requires_real_verified_observations")
    at=datetime.now(timezone.utc)
    refs=load_references(config["political"].get("reference_file"))
    write_json(path/"config_snapshot.json",config)
    write_json(path/"references.json",{"references":refs})
    events=sorted(events,key=lambda e:stamp(e["received_at"]))
    if not (path/"events.jsonl").exists():
        with (path/"events.jsonl").open("x",encoding="utf-8") as f:
            for e in events:f.write(json.dumps(e)+"\n")
    rows=[]
    for e in events:
        if e["kind"]!="probability":continue
        phase=phase_at(config,e["received_at"])
        ref=refs.get(phase["id"]) if phase and e.get("role")=="senate" else None
        probability=(e["bid"]+e["ask"])/2
        rows.append({**e,"probability":probability,"event_phase":phase["id"] if phase else None,
            "reference_probability":ref["probability"] if ref else None,
            "delta_p":probability-ref["probability"] if ref else None,"execution_mode":mode})
    signals=list(signals)
    if not signals and config["political"]["policy"].startswith("S"):
        store=PoliticalStore(config);engine=PhaseSignalEngine(store,refs)
        for e in events:
            store.ingest(e)
            signals.append(engine.decision(e["received_at"]))
    signals=[{**r,"data_kind":"REAL_VERIFIED","execution_mode":mode} for r in signals]
    public=[];orders=[];fills=[]
    for trade in trades:
        signal=trade["signal"];sid=signal["signal_id"]
        entry=trade["legs"].get("entry",{});exit_=trade["legs"].get("exit",{})
        ef=entry.get("fill",{});xf=exit_.get("fill",{})
        public.append({"signal_id":sid,"decision_timestamp":signal["decision_timestamp"],
            "event_phase":signal.get("event_phase"),"direction":trade["side"],"quantity":1,
            "entry_order_id":entry.get("broker_id"),"exit_order_id":exit_.get("broker_id"),
            "entry_time":ef.get("execution_timestamp"),"exit_time":xf.get("execution_timestamp"),
            "entry_price":ef.get("price"),"exit_price":xf.get("price"),
            "gross_pnl_usd":trade.get("gross_pnl_usd"),"net_pnl_usd":trade.get("net_pnl_usd"),
            "observed_fee_usd":trade.get("observed_fee_usd"),"fees_verified":trade.get("fees_verified",False),
            "exit_reason":trade.get("exit_reason"),"completion_reason":trade.get("completion_reason"),
            "position_closed_verified":bool(trade.get("completed_at") and xf),
            "data_kind":"REAL_VERIFIED","execution_mode":mode})
        for purpose,leg in trade["legs"].items():
            orders.append({"signal_id":sid,"purpose":purpose,**{k:leg.get(k) for k in
                ("side","quantity","submitted_at","sent_at","broker_id","status")},
                "failure_reason":"broker_rejected" if leg["status"]=="REJECTED" else
                    "unknown_no_resubmit" if leg["status"]=="UNKNOWN" else None,
                "data_kind":"REAL_VERIFIED","execution_mode":mode})
            if leg.get("fill"):
                fields=("order_id","confirmation_id","quantity","price","price_source","execution_timestamp",
                        "received_at","timestamp_resolution","source")
                fills.append({"signal_id":sid,"purpose":purpose,**{k:leg["fill"].get(k) for k in fields},
                              "data_kind":"REAL_VERIFIED","execution_mode":mode})
    llm=list(llm)
    write_json(path/"public_trades.json",public)
    write_json(path/"llm_records.json",llm)
    write_json(path/"signals.json",signals)
    write_csv(path/"political_probabilities.csv",rows,["event_phase","market_id","token_id","probability","reference_probability","delta_p","data_kind","execution_mode"])
    write_csv(path/"political_signals.csv",signals,["signal_id","decision_timestamp","direction","reason","data_kind","execution_mode"])
    write_csv(path/"llm_shadow.csv",[{"signal_id":r["signal_id"],"completed_at":r.get("completed_at"),
        "decision":r.get("response",{}).get("decision","ABSTAIN"),"reason":r.get("reason") or r.get("response",{}).get("semantic_assessment"),
        "model":r.get("model_returned"),"prompt_hash":r.get("prompt_hash"),"usage":r.get("usage"),"cost_usd":r.get("cost_usd"),
        "supporting_evidence_ids":r.get("response",{}).get("supporting_evidence_ids",[]),
        "data_kind":"REAL_VERIFIED","execution_mode":"SHADOW_ONLY"} for r in llm],
        ["signal_id","completed_at","decision","reason","data_kind","execution_mode"])
    for name,values in (("orders",orders),("fills",fills),("trades",public)):
        write_csv(path/(name+".csv"),values,["signal_id","data_kind","execution_mode"])
    closed=[t for t in public if t["position_closed_verified"]]
    net=sum(t["net_pnl_usd"] for t in closed) if all(t["net_pnl_usd"] is not None for t in closed) else None
    if any(t["entry_time"] and not t["position_closed_verified"] for t in public):net=None
    metrics=[{"strategy":"S0","entries":0,"net_pnl_usd":0,"execution_mode":"NO_TRADE"},
        {"strategy":"S1","entries":sum(f["purpose"]=="entry" for f in fills),"completed_trades":len(closed),
         "net_pnl_usd":net,"execution_mode":mode},
        {"strategy":"S2","entries":None,"net_pnl_usd":None,"execution_mode":"SHADOW_NOT_YET_ESTIMATED"}]
    write_csv(path/"strategy_comparison.csv",[{**m,"data_kind":"REAL_VERIFIED"} for m in metrics],
              ["strategy","data_kind","execution_mode","entries","net_pnl_usd"])
    reference_status={p["id"]:("CAPTURED" if p["id"] in refs else "NO_VALID_SIGNAL:reference_capture_missed" if
        (at-stamp(p["reference_at"])).total_seconds()>p["reference_tolerance_seconds"] else "AWAITING_SCHEDULED_CAPTURE") for p in config.get("phases",[])}
    summary={"data_verification":"PARTIAL" if events else "BLOCKED",
        "execution_verification":"FILLS_RECORDED_RECONCILIATION_REQUIRED" if fills else "NO_ACTUAL_MCL_FILLS",
        "actual_mcl_order_intents":len(orders),"actual_mcl_fills":len(fills),"reference_status":reference_status,
        "signal_block_reasons":dict(Counter(r for s in signals for r in s.get("blocking_reasons",[s.get("reason")]) if r))}
    write_json(path/"validation_summary.json",summary)
    result={**(manifest or {}),"strategy":"PECO-EVENT-v2","data_kind":"REAL_VERIFIED","execution_mode":mode,
        "provenance_scope":"Accepted observations only; missing political data is not verified",
        "created_at":iso(at),"created_at_kst":at.astimezone(KST).isoformat(),
        "config_hash":digest(config),"data_hash":digest(events),"code_hash":code_hash(),**git_info(),
        "actual_mcl_order_intents":len(orders),"actual_mcl_fills":len(fills),
        "ledger_scope":"Cumulative durable PECO executor ledger at snapshot" if trades else "This read-only run",
        "reference_status":reference_status,"long_running_process_started":False}
    write_json(path/"run_manifest.json",result)
    (path/"report.md").write_text("# PECO 실제 관측 기록\n\n"
        f"모드: {mode}. 적격 관측 {len(events)}개, 정치 확률 {len(rows)}개. 실제 MCL 주문 intent {len(orders)}개, 체결 확인 {len(fills)}개.\n\n"
        "REAL_VERIFIED는 저장된 개별 관측의 출처 구분이며, 미수신 확률이나 전체 거래 준비 완료를 뜻하지 않는다.\n\n"
        "기준확률 상태: "+json.dumps(reference_status,ensure_ascii=False)+"\n\n"
        "S1 순손익 USD: "+str(net)+". 미청산·비용 미확인은 계산 불가. S2는 후속 호가와 판단 완료시각을 사용한 별도 분석 대상이다.\n",
        encoding="utf-8")
    return result


def analyze_run(run, output=None):
    """Export a finished run without changing frozen runtime inputs; no network or orders."""
    run=Path(run)
    if output:
        output=Path(output)
        if output.exists():raise ValueError("report_output_must_be_new")
        shutil.copytree(run,output)
        run=output
    def read(name):return json.loads((run/name).read_text(encoding="utf-8"))
    manifest=read("run_manifest.json")
    if manifest["execution_mode"]!="BROKER_DEMO":return {"status":"SAVED_REPORT","path":str(run)}
    from .event_replay import replay,save
    events=[json.loads(line) for line in (run/"events.jsonl").read_text(encoding="utf-8").splitlines()]
    if not events:return {"status":"NOT_ESTIMABLE_NO_OBSERVATIONS"}
    records={r["signal_id"]:r for r in read("llm_records.json")}
    result=replay(read("config_snapshot.json"),events,read("references.json")["references"],saved_records=records)
    analysis=run/"shadow_analysis"
    if analysis.exists():raise ValueError("analysis_already_exists_use_new_report_output")
    save(analysis,result)
    actual=read("public_trades.json")
    affected=[t for t in actual if t["position_closed_verified"] and t["net_pnl_usd"] is not None and
        records.get(t["signal_id"],{}).get("response",{}).get("decision") in ("VETO","ABSTAIN")]
    # A sparse quote tape cannot identify stop fills or a feasible delayed entry.
    insufficient=[]
    for trade in result["s2"].trades:
        quotes=[stamp(e["received_at"]) for e in events if e["kind"]=="quote" and
                stamp(trade["entry_time"])<=stamp(e["received_at"])<=stamp(trade["exit_time"])]
        if len(quotes)<2 or any((b-a).total_seconds()>30 for a,b in zip(quotes,quotes[1:])):
            insufficient.append(trade["signal_id"])
    summary={"actual_S1_completed_trades":sum(t["position_closed_verified"] for t in actual),
        "blocked_baseline_loss_usd":-sum(min(0,t["net_pnl_usd"]) for t in affected),
        "missed_baseline_profit_usd":sum(max(0,t["net_pnl_usd"]) for t in affected),
        "attribution_is_retrospective_not_executable_pnl":True,
        "S2_executable_net_pnl_usd":None if insufficient else result["comparison"]["s2_net_pnl_usd"],
        "insufficient_quote_path_signal_ids":insufficient,
        "S2_source":"COUNTERFACTUAL_NEXT_QUOTES_NOT_NH_FILLS",
        "S1_replay_is_separate_from_actual_broker_ledger":True}
    write_json(analysis/"actual_S1_vs_shadow.json",summary)
    return {"status":"ANALYZED","path":str(analysis),**summary}
