"""Bounded PECO demo runner. Default operation is read-only preflight."""
import json
import os
from datetime import datetime
from pathlib import Path
import time
import subprocess
from contextlib import ExitStack
from ..common import ROOT, KST, stamp, iso, digest, code_hash, git_info, write_json, write_csv
from ..data.political_events import PoliticalMarkets
from ..data.b4_observations import MCLReadOnlySource
from ..research.shadow import account_check
from ..instruments import trade_spec
from .b3_runner import verify_master
from .broker import SingleWriter
from .nh_demo import NHBrokerDemo, now
from .ledger import ExecutionError
from .demo_executor import DemoExecutor
from .political_demo import PoliticalDemoEngine


def freeze_reason(config, frozen):
    if not config.get("_political_selections", {}).get("senate"):
        return "political_selections_not_frozen"
    if not frozen or frozen.get("freeze_scope") != "FULL_EXPERIMENT" or frozen.get("oos_eligible") is not True:
        return "full_experiment_freeze_missing"
    expected = {"config_hash":digest(config),"code_sha256":code_hash(),
                "selection_hash":digest(config["_political_selections"])}
    if any(frozen.get(k)!=v for k,v in expected.items()):
        return "experiment_freeze_mismatch"
    if not stamp(frozen["frozen_at"]) < stamp(config["event"]["start"]) or stamp(frozen["frozen_at"]) > now():
        return "experiment_not_preregistered"
    info=git_info()
    if info["working_tree_dirty"] or not frozen.get("commit_sha") or frozen["commit_sha"]!=info["commit_sha"]:
        return "uncommitted_or_changed_strategy"
    return None


def snapshot(api, config, semantics=None):
    source=MCLReadOnlySource(api.reader(), config, semantics)
    records,events,errors=source.sample()
    quotes=[]
    for e in events:
        if e["kind"]=="quote":
            from ..strategy.political_features import PoliticalStore
            reason=PoliticalStore(config).quote_reason(e,e["received_at"])
            if reason:
                errors.append(reason)
            else:
                quotes.append({**e,"data_kind":"REAL_VERIFIED"})
    return records,quotes,errors


def expiry_check(api):
    """Observed NH expiry fields; stop before expiry date, no guessed intraday cutoff."""
    rows=api.rows("product-expiry",{"nxt_key":"","rem_dy":"","sym":"MCLZ26","fut_opt_div_cd":"F"})
    exact=[r for r in rows if r.get("occurs1_sym")=="MCLZ26" and r.get("occurs1_prd_cd")=="MCL"]
    if len(exact)!=1:
        raise ExecutionError("expiry_contract_not_unique")
    row=exact[0]
    try:
        expiry=datetime.strptime(row["occurs1_exp_dt"],"%Y%m%d").replace(tzinfo=KST)
        settlement=datetime.strptime(row["occurs1_lst_sett_dt"],"%Y%m%d").replace(tzinfo=KST)
        if row["occurs1_sett_nm"]!="현금" or row["occurs1_exch_cd"]!="CME" or now()>=min(expiry,settlement):
            raise ExecutionError("expiry_or_financial_settlement_not_valid")
    except (ValueError,KeyError):
        raise ExecutionError("expiry_schema_not_verified") from None
    return {"status":"VERIFIED","rows":exact,"entry_cutoff":iso(min(expiry,settlement)),
            "basis":"NH product-expiry observed fields; conservative start-of-expiry-date cutoff"}


def preflight(config, output, *, semantics=None, frozen=None, include_nh=True):
    path=Path(output);path.mkdir(parents=True,exist_ok=False)
    result={"strategy":"PECO","orders_enabled":False,"actual_mcl_fills":0,
            "checked_at":iso(now()),"polymarket":{},"nh":{"status":"NOT_CHECKED"},
            "freeze":freeze_reason(config,frozen),"blocking_reasons":[]}
    markets=PoliticalMarkets()
    selected=config.get("_political_selections")
    if not selected:
        discovery=markets.discover()
        write_json(path/"discovery.json",discovery)
        selected=discovery["selections"]
        result["blocking_reasons"].append("political_selections_not_frozen")
    quotes=[]
    for role,selection in selected.items():
        try:
            quotes.append(markets.book(selection))
            result["polymarket"][role]={"status":"REAL_VERIFIED","market_id":selection["market_id"]}
        except Exception as exc:
            result["polymarket"][role]={"status":"BLOCKED","reason":str(exc)[:200]}
    write_json(path/"political_books.json",quotes)
    if include_nh:
        try:
            api=NHBrokerDemo(enable_demo_orders=False,contract=trade_spec(config))
            api.connect()
            master=verify_master(config)
            account=account_check(api,config)
            records,events,errors=snapshot(api,config,semantics)
            expiry=expiry_check(api)
            write_json(path/"nh_market_reads.json",records)
            write_json(path/"nh_quotes.json",events)
            write_json(path/"nh_expiry.json",expiry)
            result["nh"]={"status":"QUOTE_VERIFIED" if events else "BLOCKED", "master":master,
                          "account_status":account["status"],"errors":errors,"expiry":expiry["status"],
                          "actual_mcl_fill":"NOT_VERIFIED"}
        except Exception as exc:
            # Credential-file and transport failures are reported without secret values.
            result["nh"]={"status":"BLOCKED","reason":type(exc).__name__,
                          "actual_mcl_fill":"NOT_VERIFIED"}
    result["live_data_status"]="VERIFIED" if any(q.get("role")=="senate" for q in quotes) and result["nh"]["status"]=="QUOTE_VERIFIED" else "BLOCKED"
    result["execution_ready"]=False # history, freeze, expiry and P3 evaluation are separate gates
    write_json(path/"api_validation.json",result)
    from ..research.event_results import export_run
    nh_events=json.loads((path/"nh_quotes.json").read_text(encoding="utf-8")) if (path/"nh_quotes.json").exists() else []
    export_run(config,path,quotes+nh_events,manifest=result,mode="READ_ONLY_PREFLIGHT")
    return result


def run(config, output, *, enable_demo_orders=False, frozen=None, semantics=None,
        seconds=120, interval=5, semantic_records=None, documents=()):
    if not enable_demo_orders:
        return preflight(config,output,semantics=semantics,frozen=frozen)
    if config["mode"]!="BROKER_DEMO" or not 10<=seconds<=57600 or not 2<=interval<=30:
        raise ExecutionError("explicit_bounded_broker_demo_required")
    if config["political"]["policy"]!="S1" or config["political"]["hypothesis"]!="H+":
        raise ExecutionError("submission_broker_requires_S1_Hplus_shadow_only")
    path=Path(output);path.mkdir(parents=True,exist_ok=False)
    runtime=ROOT/"runtime/peco_demo"
    result={"mode":"BROKER_DEMO","data_kind":"REAL_VERIFIED","actual_mcl_fill_verified":False,
            "started_at":iso(now()),"status":"BLOCKED","blocking_reasons":[]}
    api=NHBrokerDemo(enable_demo_orders=True,contract=trade_spec(config),
                     audit_path=runtime/"broker_audit.jsonl")
    common=Path(subprocess.check_output(["git","rev-parse","--git-common-dir"],
                                       cwd=ROOT.parent,text=True).strip()).resolve()
    # PECO worktrees share an account lock, in addition to the legacy local lock.
    with ExitStack() as stack:
        stack.enter_context(SingleWriter(common.parent/"data/llm_risk"/("peco_"+api.identity+".lock")))
        stack.enter_context(SingleWriter(ROOT/"runtime/broker_demo.lock"))
        api.connect()
        executor=DemoExecutor(api,config,runtime)
        engine=PoliticalDemoEngine(executor,semantic_records=semantic_records)
        reviewer=None
        try:
            from ..research.shadow_comparison import ShadowReviewer
            reviewer=ShadowReviewer(config,documents,path/"llm_shadow.jsonl")
        except Exception as exc:
            result["shadow_initialization_error"]=type(exc).__name__
        events_out=[]
        write_json(path/"config_snapshot.json",config)
        write_json(path/"references.json",{"references":engine.political.references})
        event_log=stack.enter_context((path/"events.jsonl").open("x",encoding="utf-8"))
        signal_log=stack.enter_context((path/"signals.jsonl").open("x",encoding="utf-8"))
        try:
            executor.refresh()
            if executor.state["active"]:
                engine.stopping=True
                raise ExecutionError("recovery_only_existing_trade")
            verify_master(config)
            expiry=expiry_check(api)
            engine.entry_blockers=[]
            if stamp(config["event"]["end"])>=stamp(expiry["entry_cutoff"]):
                raise ExecutionError("event_overlaps_expiry_cutoff")
            blockers=[freeze_reason(config,frozen)]
            if expiry["status"]!="VERIFIED":
                blockers.append(expiry["status"])
            if (runtime/"STOP").exists():
                blockers.append("emergency_stop_file_present")
            engine.entry_blockers=[b for b in blockers if b]
            result["blocking_reasons"]=engine.entry_blockers
            if engine.entry_blockers:
                raise ExecutionError("preflight_blocked_no_new_entry")
            client=PoliticalMarkets()
            p=config["political"]
            base=p["p3_base"] if p["policy"]=="P3" else p["policy"]
            required={"senate","house"} if base in ("P2","P4") else {"senate"}
            deadline=time.monotonic()+seconds
            day=now().astimezone(KST).date()
            phase=next((p for p in config["phases"] if stamp(p["start"]).astimezone(KST).date()==day),None)
            if not phase or now()>=stamp(phase["end"]):
                raise ExecutionError("no_operating_phase_today")
            while time.monotonic()<deadline:
                if (runtime/"STOP").exists() or now()>=stamp(phase["end"]):
                    break
                account_check(api,config)
                _,events,errors=snapshot(api,config,semantics)
                for role,selected in config["_political_selections"].items():
                    try:
                        observation=client.book(selected)
                        events.append(observation)
                        if role=="senate" and config["political"].get("reference_file"):
                            from ..political_cli import capture_reference
                            capture_reference(config,observation,config["political"]["reference_file"],
                                              result["started_at"],now())
                    except Exception as exc:
                        if role in required:
                            errors.append(str(exc)[:200])
                        else:
                            result.setdefault("auxiliary_errors",[]).append({"role":role,"reason":str(exc)[:200]})
                events_out.extend(events)
                for event in events:
                    event_log.write(json.dumps(event)+"\n")
                event_log.flush();os.fsync(event_log.fileno())
                row=engine.step(events,feed_errors=errors)
                signal_log.write(json.dumps(row)+"\n");signal_log.flush();os.fsync(signal_log.fileno())
                if reviewer:
                    try:
                        reviewer.submit(row);reviewer.poll()
                    except Exception as exc:
                        result["shadow_error"]=type(exc).__name__
                if any("451" in e for e in errors):
                    break
                time.sleep(interval)
            result["status"]="BOUNDED_RUN_COMPLETED"
        except (Exception,KeyboardInterrupt) as exc:
            result["failure"]=str(exc) if isinstance(exc,ExecutionError) else type(exc).__name__
        finally:
            engine.stopping=True;engine.candidate=None
            for _ in range(15):
                try:
                    engine.step()
                except Exception as exc:
                    result["drain_error"]=type(exc).__name__
                if executor.state["safe_to_stop"]:
                    break
                time.sleep(1)
            try:
                executor.refresh()
            except ExecutionError:
                result["status"]="UNRESOLVED_ACCOUNT"
            result["execution"]=engine.report()
            if reviewer:
                try:
                    reviewer.close()
                except Exception as exc:
                    result["shadow_close_error"]=type(exc).__name__
            if not executor.state["safe_to_stop"]:
                result["status"]="UNRESOLVED_POSITION_OR_ORDER_RISK"
            trades=[*executor.state["trades"]]+([executor.state["active"]] if executor.state["active"] else [])
            legs=[{**leg,"purpose":purpose,"signal_id":t["signal"]["signal_id"]}
                  for t in trades for purpose,leg in t["legs"].items()]
            fills=[l["fill"] for l in legs if l.get("fill")]
            result["actual_mcl_fill_verified"]=bool(fills)
            write_json(path/"manifest.json",result)
            write_json(path/"signals.json",engine.signals)
            write_json(path/"market_events.json",events_out)
            records=[json.loads(line) for line in (path/"llm_shadow.jsonl").read_text(encoding="utf-8").splitlines()] if (path/"llm_shadow.jsonl").exists() else []
            from ..research.event_results import export_run
            export_run(config,path,events_out,signals=engine.signals,trades=trades,llm=records,
                       manifest=result,mode="BROKER_DEMO")
    return result
