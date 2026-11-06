"""Explicit offline/online boundaries for PECO commands."""
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import time
from .common import ROOT, write_json, stamp, iso, digest, code_hash, git_info
from .peco_config import load_peco
from .data.political_events import PoliticalMarkets, load_selections
from .execution.broker import SingleWriter


def register(sub):
    for name, help_text in {
        "political-discover":"Read official Senate/House metadata; no prices or orders",
        "political-inspect":"Read official books and NH MCL preflight; no orders",
        "political-collect":"Bounded locked political collection; optional read-only MCL",
        "political-replay":"Offline S0/S1/S2 event comparison; synthetic or explicit recorded data",
        "political-shadow":"Bounded read-only political/MCL collection and replay",
        "political-llm-eval":"Evaluate saved candidate with as-of evidence; no orders",
        "political-report":"Inspect/export a saved run and analyze broker shadow with later quotes",
        "political-demo":"Read-only preflight by default; explicit gated NH demo opt-in",
        "political-freeze":"Freeze committed PECO code, policy and definitions before event",
        "political-manual-snapshot":"Import evidence-backed manual probability for research only; no orders",
    }.items():
        p=sub.add_parser(name,help=help_text)
        p.add_argument("--peco-config",type=Path,default=ROOT/"config/peco.yaml")
        p.add_argument("--output",type=Path)
        p.add_argument("--selection",type=Path,help="Reviewed immutable multi-market selection JSON")
        p.add_argument("--references",type=Path,help="Immutable phase reference records captured at declared times")
        if name in ("political-replay","political-shadow","political-report"):
            p.add_argument("--data",type=Path,default=None)
        if name=="political-replay":
            p.add_argument("--synthetic",action="store_true")
            p.add_argument("--mock-llm",action="store_true",help="Synthetic wiring fixture only")
            p.add_argument("--documents",type=Path)
            p.add_argument("--semantic-records",type=Path)
            p.add_argument("--fair-value-model",type=Path,help="Training-only verified historical model JSON")
            p.add_argument("--robustness",action="store_true",help="Evaluate all predefined window/holding/cost/threshold scenarios")
        if name in ("political-inspect","political-demo","political-shadow","political-collect"):
            p.add_argument("--semantics",type=Path,help="Existing NH bar-clock evidence; live order gate retained")
            p.add_argument("--include-nh",action="store_true",help="Collect NH DEMO quotes read-only")
        if name in ("political-collect","political-shadow"):
            p.add_argument("--count",type=int,default=3)
            p.add_argument("--interval",type=float,default=5)
            p.add_argument("--reference-output",type=Path,help="Capture eligible reference windows without backfill")
        if name=="political-demo":
            p.add_argument("--enable-demo-orders",action="store_true",default=False)
            p.add_argument("--execution-mode",choices=["REPLAY","SIMULATE","BROKER_DEMO"],default="REPLAY")
            p.add_argument("--freeze-file",type=Path,default=None)
            p.add_argument("--semantic-records",type=Path)
            p.add_argument("--documents",type=Path,help="As-of evidence for independent LLM shadow only")
            p.add_argument("--seconds",type=int,default=120,help="Bounded 10..57600 seconds; daily phase end also stops the runner")
            p.add_argument("--interval",type=float,default=5)
        if name=="political-llm-eval":
            p.add_argument("--candidate",type=Path,required=True)
            p.add_argument("--documents",type=Path,required=True)
            p.add_argument("--provider",choices=["disabled","mock","openai-compatible"],default="disabled")
            p.add_argument("--cache",type=Path,default=ROOT/"runtime/peco_llm")
        if name=="political-report":
            p.add_argument("--run",type=Path,required=True)
        if name=="political-manual-snapshot":
            p.add_argument("--snapshot",type=Path,required=True)


def read(path,default=None):
    return json.loads(Path(path).read_text(encoding="utf-8")) if path else default


def run(args):
    c=load_peco(args.peco_config)
    if args.selection:
        c["_political_selections"]=load_selections(args.selection)
    if args.references:
        c["political"]["reference_file"]=str(args.references.resolve())
    out=args.output or ROOT/"results"/datetime.now(timezone.utc).strftime("peco_%Y%m%dT%H%M%S_%fZ")
    command=args.command
    if command=="political-manual-snapshot":
        from .data.manual_snapshot import import_snapshot
        result=import_snapshot(args.snapshot,out,now=datetime.now(timezone.utc))
    elif command=="political-discover":
        result=PoliticalMarkets().discover()
        out.mkdir(parents=True,exist_ok=False)
        write_json(out/"selections.json",result)
    elif command in ("political-inspect","political-demo"):
        from .execution.political_runner import preflight, run as demo_run
        semantics=read(args.semantics)
        if command=="political-inspect":
            result=preflight(c,out,semantics=semantics,include_nh=args.include_nh)
        else:
            c["mode"]=args.execution_mode
            result=demo_run(c,out,enable_demo_orders=args.enable_demo_orders,
                semantics=semantics,frozen=read(args.freeze_file),
                semantic_records=read(args.semantic_records,{}),seconds=args.seconds,interval=args.interval,
                documents=read(args.documents,[]))
    elif command in ("political-collect","political-shadow"):
        result=collect(c,out,count=args.count,interval=args.interval,
                       include_nh=args.include_nh or command=="political-shadow",semantics=read(args.semantics),
                       reference_output=args.reference_output)
    elif command=="political-replay":
        if c["political"]["policy"].startswith("S"):
            return event_replay_command(args,c,out)
        from .research.political_backtest import fixture, compare, save_research, robustness, semantic_attribution
        from .research.political_event_study import study
        if args.synthetic and args.data:
            raise ValueError("choose_synthetic_or_explicit_data")
        if args.synthetic:
            selected,events,documents=fixture(c)
            c["_political_selections"]=selected
        elif args.data:
            events=[json.loads(line) for line in args.data.read_text(encoding="utf-8").splitlines() if line.strip()]
            documents=read(args.documents,[])
            if not c.get("_political_selections"):
                raise ValueError("historical_or_real_replay_requires_selection")
        else:
            raise ValueError("replay_requires_--synthetic_or_--data")
        results=compare(c,events,documents,mock_llm=args.mock_llm,
                        semantic_records=read(args.semantic_records,{}),fair_value_model=read(args.fair_value_model))
        stats=study(events,c)
        stats["llm_attribution"]=semantic_attribution(results)
        if args.robustness:
            stats["robustness"]=robustness(c,events)
        result=save_research(out,c,events,results,statistics=stats)
    elif command=="political-llm-eval":
        from .llm.base import DisabledProvider
        from .llm.mock import MockLLMProvider
        from .llm.openai_compatible import OpenAICompatibleProvider
        from .llm.semantic_validator import SemanticValidator
        candidate=read(args.candidate)
        c["llm"].update(enabled=args.provider!="disabled",provider=args.provider.replace("-","_"))
        provider=DisabledProvider() if args.provider=="disabled" else (
            MockLLMProvider() if args.provider=="mock" else OpenAICompatibleProvider(c["llm"]))
        result=SemanticValidator(c,provider,cache=args.cache).evaluate(candidate,read(args.documents,[]))
        out.mkdir(parents=True,exist_ok=False)
        write_json(out/"semantic_record.json",result)
    elif command=="political-freeze":
        from .execution.nh_demo import now
        info=git_info()
        if info["working_tree_dirty"] or not info["commit_sha"] or now()>=stamp(c["event"]["start"]):
            raise ValueError("freeze_requires_clean_committed_pre_event_code")
        if not c.get("_political_selections"):
            raise ValueError("freeze_requires_reviewed_political_selection")
        c["mode"]="BROKER_DEMO"
        result={**info,"freeze_scope":"FULL_EXPERIMENT","oos_eligible":True,
                "frozen_at":iso(now()),"config_hash":digest(c),"code_sha256":code_hash(),
                "selection_hash":digest(c["_political_selections"])}
        out.parent.mkdir(parents=True,exist_ok=True)
        with out.open("x",encoding="utf-8") as f:
            json.dump(result,f,indent=2)
    elif command=="political-report":
        if (args.run/"run_manifest.json").exists():
            from .research.event_results import analyze_run
            analysis=analyze_run(args.run,out if args.output else None)
            result={"run":str(args.run),"report":str(args.run/"report.md"),
                    "manifest":read(args.run/"run_manifest.json"),"analysis":analysis}
            print(json.dumps(result,ensure_ascii=True))
            return 0
        from .research.political_report import charts
        events=[json.loads(line) for line in (args.run/"market_events.jsonl").read_text(encoding="utf-8").splitlines()]
        results=[]
        for m in read(args.run/"comparison.json"):
            tag=m["policy"]+"_"+m["hypothesis"].replace("+","plus").replace("-","minus")
            results.append({"metrics":m,"trades":read(args.run/tag/"trades.json"),
                            "block_reasons":read(args.run/tag/"block_reasons.json")})
        charts(args.run,events,results)
        result={"figures":str(args.run/"figures")}
    else:
        raise ValueError("unknown_political_command")
    print(json.dumps({"output":str(out),"result":result},ensure_ascii=True))
    return 2 if result.get("live_data_status")=="BLOCKED" or result.get("status") in ("BLOCKED","INVALID") else 0


def collect(config,output,*,count=3,interval=5,include_nh=False,semantics=None,reference_output=None):
    from .execution.political_runner import snapshot
    from .execution.nh_demo import NHBrokerDemo, now
    from .instruments import trade_spec
    if not 1<=count<=3600 or not 2<=interval<=60:
        raise ValueError("bounded_collection_required")
    selected=config.get("_political_selections")
    if not selected:
        raise ValueError("locked_senate_selection_required")
    output=Path(output);output.mkdir(parents=True,exist_ok=False)
    client=PoliticalMarkets();api=None
    collection_started_at=now()
    errors=[];events=[]
    if include_nh:
        try:
            api=NHBrokerDemo(enable_demo_orders=False,contract=trade_spec(config))
            api.connect()
        except Exception as exc:
            api=None
            errors.append({"at":iso(now()),"role":"MCL","reason":"nh_setup_"+type(exc).__name__})
    with SingleWriter(str(output)+".lock"), (output/"events.jsonl").open("x",encoding="utf-8") as f:
        for cycle in range(count):
            batch=[]
            for role,s in selected.items():
                try:
                    batch.append(client.book(s))
                except Exception as exc:
                    errors.append({"at":iso(now()),"role":role,"reason":str(exc)[:200]})
            if api:
                raw,quotes,failures=snapshot(api,config,semantics)
                batch.extend(quotes)
                write_json(output/("nh_reads_"+str(cycle)+".json"),raw)
                errors.extend({"at":iso(now()),"role":"MCL","reason":v} for v in failures)
            batch.sort(key=lambda e:stamp(e["received_at"]))
            for event in batch:
                f.write(json.dumps(event)+"\n")
                if reference_output and event.get("role")=="senate":
                    try:
                        capture_reference(config,event,reference_output,collection_started_at,now())
                    except (ValueError,RuntimeError) as exc:
                        errors.append({"at":iso(now()),"role":"reference","reason":str(exc)[:200]})
            f.flush()
            import os
            os.fsync(f.fileno())
            events.extend(batch)
            if any("451" in e["reason"] for e in errors):
                break # no access-limit bypass/repeated probing
            if cycle+1<count:
                time.sleep(interval)
    result={"status":"BLOCKED" if errors else "COLLECTED","data_kind":"REAL_VERIFIED",
            "events":len(events),"errors":errors,"broker_orders_sent":0}
    if include_nh and any(e["kind"]=="probability" and e.get("role")=="senate" for e in events) and not config["political"]["policy"].startswith("S"):
        from .research.political_backtest import compare, save_research
        from .research.political_event_study import study
        c=deepcopy(config);c["mode"]="SIMULATE"
        results=compare(c,events)
        result["shadow_replay"]=save_research(output/"shadow_replay",c,events,results,statistics=study(events,c))
    write_json(output/"manifest.json",result)
    from .research.event_results import export_run
    exported_config=deepcopy(config)
    if reference_output:
        exported_config["political"]["reference_file"]=str(Path(reference_output).resolve())
    export_run(exported_config,output,events,manifest={**result,"collection_started_at":iso(collection_started_at)},mode="READ_ONLY_COLLECTION")
    return result


def capture_reference(config,event,path,started,at):
    from .strategy.phase_signals import make_reference,load_references
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    for phase in config.get("phases",[]):
        if abs((stamp(at)-stamp(phase["reference_at"])).total_seconds())>phase["reference_tolerance_seconds"]:
            continue
        with SingleWriter(str(path)+".lock"):
            references=load_references(path)
            if phase["id"] in references:
                continue
            record=make_reference(config,phase,event,collection_started_at=started,captured_at=at)
            references[phase["id"]]=record
            pending=path.with_suffix(".pending")
            write_json(pending,{"references":references})
            pending.replace(path)


def event_replay_command(args,c,out):
    from .research import event_replay
    from .strategy.phase_signals import load_references
    if args.robustness:
        raise ValueError("parameter_grid_is_research_extension_not_submission")
    if args.synthetic and args.data:
        raise ValueError("choose_synthetic_or_recorded_data")
    if args.synthetic:
        selections,references,events,documents=event_replay.fixture(c)
        c["_political_selections"]=selections
    elif args.data:
        events=[json.loads(line) for line in args.data.read_text(encoding="utf-8").splitlines() if line.strip()]
        references=load_references(args.references);documents=read(args.documents,[])
    else:
        raise ValueError("replay_requires_--synthetic_or_--data")
    result=event_replay.replay(c,events,references,documents=documents,mock_llm=args.mock_llm,
                             saved_records=read(args.semantic_records,{}))
    manifest=event_replay.save(out,result)
    print(json.dumps({"output":str(out),"manifest":manifest,"comparison":result["metrics"]},ensure_ascii=True))
    return 0
