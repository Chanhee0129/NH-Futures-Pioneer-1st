"""Run from repository root: python -m week03.src.main --help"""
import argparse
import hashlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from .common import ROOT, load_config, digest, write_json, git_info, code_hash, stamp
from .synthetic import write_fixture
from .research.backtest import read_events, evaluate
from .data.polymarket import Polymarket, selection, freeze_selection, load_selection
from .data.http import ReadError
from .data.nh_overseas import NHOverseas, CATALOG
from .execution.broker import BrokerDemo, SingleWriter
from .execution.ledger import ExecutionError
from .instruments import trade_symbol

def parser():
    p=argparse.ArgumentParser(description="PECO: political-only default offline replay; legacy EIST commands preserved")
    p.add_argument("--mode",choices=["REPLAY","SIMULATE","BROKER_DEMO"],default="REPLAY")
    p.add_argument("--config",type=Path,default=ROOT/"config/strategy.yaml")
    p.add_argument("--data",type=Path)
    p.add_argument("--output",type=Path)
    p.add_argument("--freeze-file",type=Path)
    p.add_argument("--enable-demo-orders",action="store_true")
    sub=p.add_subparsers(dest="command")
    from .political_cli import register
    register(sub)
    sub.add_parser("legacy-replay", help="Explicit legacy EIST B0-B3 reproduction")
    f=sub.add_parser('build-review-set', help='Capture public market definitions and blank human-review forms; no LLM or orders')
    f.add_argument('--output', type=Path, required=True)
    f.add_argument('--sampling', type=Path, default=ROOT/'config/review_dataset.yaml')
    f.add_argument('--raw-output', type=Path, help='Optional private raw search archive')
    f=sub.add_parser('audit-review-set', help='Verify original blank review dataset and provenance')
    f.add_argument('directory', type=Path)
    f=sub.add_parser('b4-observe', help='Read-only real-data collection and bounded LLM annotations; no orders')
    f.add_argument('--b4-config', type=Path, default=ROOT/'config/b4.yaml')
    f.add_argument('--semantics', type=Path)
    f.add_argument('--cycles', type=int, default=12)
    f.add_argument('--interval', type=float, default=5)
    f.add_argument('--output', type=Path, required=True)
    f.add_argument('--cache', type=Path, help='Local provider persistent cache and daily attempt ledger')
    f=sub.add_parser('b4-local-evaluate', help='Local annotations of saved public metadata; no market or broker connection')
    f.add_argument('--source', type=Path, required=True)
    f.add_argument('--output', type=Path, required=True)
    f.add_argument('--b4-config', type=Path, default=ROOT/'config/b4_local.yaml')
    f.add_argument('--cache', type=Path)
    f=sub.add_parser('b4-local-audit', help='Verify local evaluation artifacts without model calls')
    f.add_argument('directory', type=Path)
    f.add_argument('--b4-config', type=Path, default=ROOT/'config/b4_local.yaml')
    f=sub.add_parser('b4-audit-replay', help='Recompute saved B3-to-B4 decisions without network or LLM calls')
    f.add_argument('--b4-config', type=Path, default=ROOT/'config/b4.yaml')
    f.add_argument('directory', type=Path)
    f=sub.add_parser('polymarket-diagnose', help='Fixed public HTTP probes; no proxy or region changes')
    f.add_argument('--output', type=Path, required=True)
    f=sub.add_parser('b3-demo', help='Bounded commodity B3 to MCL DEMO execution with persistent recovery')
    f.add_argument('--enable-demo-orders', action='store_true', default=argparse.SUPPRESS)
    f.add_argument('--semantics', type=Path, required=True)
    f.add_argument('--freeze-file', type=Path, default=argparse.SUPPRESS)
    f.add_argument('--seconds', type=int, default=120)
    f.add_argument('--interval', type=float, default=5)
    f.add_argument('--output', type=Path, required=True)
    f=sub.add_parser('shadow-validate', help='Bounded real-data B3 validation; broker order permission disabled')
    f.add_argument('--semantics', type=Path, required=True)
    f.add_argument('--seconds', type=int, default=120)
    f.add_argument('--interval', type=float, default=5)
    f.add_argument('--output', type=Path, required=True)
    f=sub.add_parser('demo-roundtrip', help='DISABLED legacy MES validation command; use commodity configuration')
    f.add_argument('--enable-demo-orders', action='store_true', default=argparse.SUPPRESS)
    f.add_argument('--resume', action='store_true', help='Reconcile the existing run; never repeat a send intent')
    f=sub.add_parser("make-fixture")
    f.add_argument("path",type=Path)
    sub.add_parser("api-status")
    f=sub.add_parser("freeze")
    f.add_argument("path",type=Path)
    f.add_argument('--parameters-only',action='store_true')
    f=sub.add_parser("polymarket-discover")
    f.add_argument("--query",default="senate 2026")
    f=sub.add_parser("polymarket-inspect")
    f.add_argument("market_id")
    f.add_argument("--save",type=Path)
    f=sub.add_parser("polymarket-lock")
    f.add_argument("market_id")
    f.add_argument("path",type=Path)
    f.add_argument("--rationale",required=True)
    f=sub.add_parser("polymarket-collect")
    f.add_argument("selection",type=Path)
    f.add_argument("path",type=Path)
    f.add_argument("--count",type=int,default=3)
    f.add_argument("--interval",type=float,default=5)
    return p

def main(argv=None):
    args=parser().parse_args(argv)
    try:
        if args.command and args.command.startswith("political-"):
            from .political_cli import run
            return run(args)
        if args.command is None and args.data is None and args.mode == "REPLAY":
            return main(["political-replay", "--synthetic"])
        if args.command in ('build-review-set', 'audit-review-set'):
            if args.enable_demo_orders or args.mode != 'REPLAY':
                raise ValueError('review_dataset_has_no_order_mode')
            from .research.review_dataset import build_review_set, audit_review_set, load_sampling
            result = (audit_review_set(args.directory) if args.command == 'audit-review-set' else
                      build_review_set(args.output, policy=load_sampling(args.sampling),
                                       raw_directory=args.raw_output))
            print(json.dumps(result, ensure_ascii=True))
            return 2 if result['status'] == 'PARTIAL' else 0
        if args.command in ('b4-local-evaluate', 'b4-local-audit'):
            if args.enable_demo_orders or args.mode != 'REPLAY':
                raise ValueError('b4_observation_has_no_order_mode')
            from .llm.semantic import load_policy
            from .research.b4_local_eval import evaluate_saved, audit_saved
            policy=load_policy(args.b4_config)
            if args.command == 'b4-local-audit':
                result=audit_saved(args.directory, policy)
            else:
                result=evaluate_saved(args.source, args.output, policy, cache_path=args.cache)
            print(json.dumps(result, ensure_ascii=True))
            return 0 if result['status'] == 'PASS' else 2
        if args.command in ('b4-observe', 'b4-audit-replay'):
            if args.enable_demo_orders or args.mode != 'REPLAY':
                raise ValueError('b4_observation_has_no_order_mode')
            from .llm.semantic import load_policy
            from .research.b4_observe import run_observation, audit_replay
            policy=load_policy(args.b4_config)
            if args.command == 'b4-audit-replay':
                result=audit_replay(args.directory, policy)
            else:
                evidence=json.loads(args.semantics.read_text(encoding='utf-8')) if args.semantics else None
                result=run_observation(load_config(args.config), policy, args.output,
                    evidence=evidence, cycles=args.cycles, interval=args.interval, cache_path=args.cache)
            print(json.dumps(result, ensure_ascii=True))
            return 2 if result.get('status') == 'PARTIAL' else 0
        if args.command == 'polymarket-diagnose':
            from .data.diagnostics import diagnose
            if args.output.exists():
                raise ValueError('diagnostic_output_exists')
            result = diagnose()
            args.output.parent.mkdir(parents=True, exist_ok=True)
            write_json(args.output, result)
            print(json.dumps(result, ensure_ascii=True))
            return 0
        if args.command == 'b3-demo':
            from .execution.b3_runner import run
            evidence = json.loads(args.semantics.read_text(encoding='utf-8'))
            frozen = json.loads(args.freeze_file.read_text(encoding='utf-8')) if args.freeze_file else None
            result = run(load_config(args.config), evidence, args.output,
                enable_demo_orders=args.enable_demo_orders, frozen=frozen, seconds=args.seconds, interval=args.interval)
            print(json.dumps(result, ensure_ascii=True))
            return 0 if result['verification']=='BOUNDED_LOOP_COMPLETED' and result['execution']['safe_to_stop'] else 2
        if args.command == 'shadow-validate':
            if args.enable_demo_orders:
                raise ExecutionError('shadow_cannot_enable_broker_orders')
            from .research.shadow import run_shadow
            c=load_config(args.config)
            evidence=json.loads(args.semantics.read_text(encoding='utf-8'))
            result=run_shadow(c, evidence, args.output, seconds=args.seconds, interval=args.interval)
            print(json.dumps(result,ensure_ascii=True))
            return 0 if result['read_only_validation']=='PASS' else 1
        if args.command == 'demo-roundtrip':
            raise ExecutionError('legacy_MES_roundtrip_disabled_assignment_is_commodities')
        if args.command=="make-fixture":
            args.path.parent.mkdir(parents=True,exist_ok=True)
            write_fixture(args.path, load_config(args.config))
            print("SYNTHETIC fixture:",args.path)
            return 0
        if args.command=="api-status":
            print(json.dumps(CATALOG,indent=2))
            return 0
        if args.command and args.command.startswith("polymarket-"):
            client=Polymarket()
            if args.command=="polymarket-discover":
                raw=client.search(args.query)
                print(json.dumps({"events":[{"id":e.get("id"),"title":e.get("title"),
                    "market_ids":[m.get("id") for m in e.get("markets",[])]} for e in raw.get("events",[])],
                    "pagination":raw.get("pagination")},indent=2))
            elif args.command=="polymarket-inspect":
                s=selection(client.market(args.market_id),"Candidate inspected; not yet selected")
                b=client.book(s)
                result={"candidate":s,"book":b,"status":"READ_ONLY_OBSERVED_NO_TRADES"}
                if args.save:
                    with args.save.open("x",encoding="utf-8",newline='\n') as f:
                        json.dump(result,f,indent=2,ensure_ascii=False)
                print(json.dumps({k:s[k] for k in ("market_id","question","liquidity","volume")},ensure_ascii=True))
                print(json.dumps({k:b[k] for k in ("bid","ask","midpoint","spread","received_at","provider_timestamp")}))
            elif args.command=="polymarket-lock":
                s=selection(client.market(args.market_id),args.rationale)
                b=client.book(s)
                c=load_config(args.config)
                from .data.align import MarketStore
                c['_selection'] = s
                why=MarketStore(c).probability_valid(b,b["received_at"])
                if why:
                    raise ReadError("selection_book_invalid:"+why)
                s["initial_book"]={k:b[k] for k in ("bid","ask","midpoint","spread","received_at","provider_timestamp")}
                freeze_selection(args.path,s)
                print("Market identity frozen:",args.path)
            else:
                if args.count<1 or args.interval<1:
                    raise ValueError("count>=1 and interval>=1 required")
                s=load_selection(args.selection)
                with SingleWriter(str(args.path)+".lock"), args.path.open("x",encoding="utf-8",newline='\n') as f:
                    for n in range(args.count):
                        row=client.book(s)
                        f.write(json.dumps(row,ensure_ascii=False)+"\n")
                        f.flush()
                        if n+1<args.count:
                            time.sleep(args.interval)
                print("REAL probability observations only; no futures PnL:",args.path)
            return 0
        c=load_config(args.config)
        if args.command=="freeze":
            info=git_info()
            if info["working_tree_dirty"] or info["commit_sha"] is None:
                raise ValueError("freeze_requires_clean_committed_code")
            if datetime.now(timezone.utc)>=stamp(c["event"]["start"]):
                raise ValueError("cannot_preregister_after_event")
            if not args.parameters_only and not c["polymarket"]["selection_file"]:
                raise ValueError("freeze_requires_locked_real_market")
            selected=load_selection(ROOT/c["polymarket"]["selection_file"]) if c['polymarket']['selection_file'] else None
            record={**info,"config_hash":digest(c),"code_sha256":code_hash(),
                    "selection_hash":selected['selection_hash'] if selected else None,
                    'freeze_scope':'PARAMETERS_ONLY' if args.parameters_only else 'FULL_EXPERIMENT',
                    'oos_eligible':not args.parameters_only and selected is not None,
                    "frozen_at":datetime.now(timezone.utc).isoformat()}
            with args.path.open("x",encoding="utf-8",newline='\n') as f:
                json.dump(record,f,indent=2)
            print("Pre-event freeze:",args.path)
            return 0
        if args.mode=="BROKER_DEMO":
            BrokerDemo(enable_demo_orders=args.enable_demo_orders)
        if args.mode=="SIMULATE":
            NHOverseas().read("session",{})
        data=args.data or ROOT/('fixtures/synthetic_mcl_events.jsonl' if trade_symbol(c)=='MCL' else 'fixtures/synthetic_events.jsonl')
        events=read_events(data)
        frozen=json.loads(args.freeze_file.read_text()) if args.freeze_file else None
        out=args.output or ROOT/"results"/datetime.now(timezone.utc).strftime("replay_%Y%m%dT%H%M%S_%fZ")
        manifest,_=evaluate(events,c,out,freeze=frozen,
                            input_sha256=hashlib.sha256(data.read_bytes()).hexdigest())
        print(json.dumps({"output":str(out),"data_kind":manifest["data_kind"],
                          "empirical_performance":manifest["empirical_performance"],
                          "broker_orders_sent":0},ensure_ascii=True))
        return 0
    except (ReadError,ExecutionError,ValueError,OSError,KeyError) as exc:
        # Exception messages in adapters contain codes only, never HTTP credentials.
        print("BLOCKED:",str(exc),file=sys.stderr)
        return 2

if __name__=="__main__":
    raise SystemExit(main())
