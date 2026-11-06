"""Receipt-time replay using legacy quote/ledger execution, political entries only."""
from collections import Counter
from copy import deepcopy
from datetime import timedelta
import json
import math
from pathlib import Path
from statistics import mean
from ..common import stamp, iso, digest, write_json, write_csv, git_info, code_hash
from ..strategy.political_features import PoliticalStore, DATA_KINDS
from ..strategy.political_signals import PoliticalSignalEngine
from ..execution.paper_broker import PaperBroker
from ..llm.semantic_validator import SemanticValidator
from ..llm.mock import MockLLMProvider
from ..data.political_events import IDENTITY


def fixture(config, minutes=240):
    """Deterministic wiring fixture, intentionally NOT evidence of alpha."""
    start = stamp(config["event"]["start"])
    selections = {}
    for role in ("senate", "house"):
        s = {"role":role, "event_id":"synthetic-election", "market_id":"synthetic-"+role,
             "token_id":"synthetic-"+role+"-yes", "condition_id":"synthetic-"+role,
             "outcome":"Yes", "question":"Will Democrats control the "+role+" after 2026?",
             "resolution_criteria":"SYNTHETIC: test fixture, no real election or price claim."}
        s["selection_hash"] = digest({k:s[k] for k in IDENTITY})
        selections[role] = s
    events = []
    for i in range(minutes):
        at = start+timedelta(minutes=i)
        for role in selections:
            p = (.63 if role == "senate" else .58) + .17*math.sin(i/18+(0 if role == "senate" else .3))
            events.append({**selections[role], "kind":"probability", "active":True, "closed":False,
                "accepting_orders":True, "bid":p-.005, "ask":p+.005, "midpoint":p,
                "observed_at":iso(at), "received_at":iso(at), "data_kind":"SYNTHETIC",
                "data_quality":"SYNTHETIC_TEST_ONLY", "source":"DETERMINISTIC_FIXTURE",
                "update_id":role+str(i)})
        # Deliberately independent, differently phased oil path. No fitted parameter.
        price = round(80+.18*math.sin(i/11)+.05*math.cos(i/4), 2)
        for offset in (.1, 1.1):
            qt = at+timedelta(seconds=offset)
            events.append({"kind":"quote", "symbol":"MCL", "nh_symbol":"MCLZ26",
                "bid":price, "ask":round(price+.01,2), "session_open":True,
                "observed_at":iso(qt), "received_at":iso(qt), "data_kind":"SYNTHETIC",
                "source":"DETERMINISTIC_FIXTURE", "id":"q"+str(i)+"-"+str(offset)})
    doc = {"id":"synthetic-evidence", "text":"SYNTHETIC mechanism scenario only; H+ and H- remain unverified.",
           "source":"SYNTHETIC_FIXTURE", "published_at":iso(start-timedelta(minutes=2)),
           "received_at":iso(start-timedelta(minutes=1))}
    return selections, events, [doc]


def replay(config, events, *, documents=(), provider=None, semantic_records=None, fair_value_model=None):
    c = deepcopy(config)
    store, consumed, signals, judgments = PoliticalStore(c), set(), [], []
    engine = PoliticalSignalEngine(store)
    clock = [stamp(events[0]["received_at"])] if events else [stamp(c["event"]["start"])]
    validator = SemanticValidator(c, provider, clock=lambda:clock[0])
    records = dict(semantic_records or {})

    def decide(_store, at, _variant):
        model = None
        if c["political"]["policy"] == "P4" and fair_value_model:
            from .fair_value import fair_price
            senate, se = store.political_features(at)
            house, he = store.political_features(at,"house")
            q = store.latest.get(("quote","MCL"))
            if not se and not he and q and not store.quote_reason(q,at):
                try:
                    estimate=fair_price(fair_value_model,senate,house,at,(q["bid"]+q["ask"])/2,
                        roundtrip_usd=2*(c["costs"]["research_commission_per_side_usd"]+
                                        c["costs"]["research_slippage_ticks_per_side"])+1)
                    model={**fair_value_model,"return_hurdle":estimate["return_hurdle"]}
                except ValueError:
                    model=None
        row = engine.decision(at, fair_value=model)
        if c["political"]["policy"] == "P3" and row["direction"]:
            record = records.get(row["signal_id"])
            if record is None and provider is not None:
                # Only deterministic mock can be evaluated at a synthetic past clock.
                if isinstance(provider, MockLLMProvider) and store.provenance == "SYNTHETIC":
                    record = validator.evaluate(row, documents, at=at)
                    records[row["signal_id"]] = record
                    judgments.append(record)
            row = engine.decision(at, semantic=record)
        return row

    paper = PaperBroker(c, c["political"]["policy"],
        commission=c["costs"]["research_commission_per_side_usd"],
        slippage_ticks=c["costs"]["research_slippage_ticks_per_side"], decision_fn=decide)
    last = None
    policy=c["political"]["policy"]
    base=c["political"]["p3_base"] if policy=="P3" else policy
    required_roles={"senate","house"} if base in ("P2","P4") else {"senate"}
    for event in events:
        at = stamp(event["received_at"])
        if last and at < last:
            raise ValueError("replay_receive_order_reversal")
        last, clock[0] = at, at
        error = store.ingest(event)
        if error == "mixed_data_provenance":
            raise ValueError(error)
        paper.clock(at)
        row = decide(store, at, c["political"]["policy"])
        if paper.open_trade and paper.exit_signal is None:
            if row["direction"] == -paper.open_trade["side"]:
                paper.exit_signal = (at, "opposite_political_signal")
            elif c["political"]["exit_on_signal_decay"] and row["direction"] == 0:
                paper.exit_signal = (at, "political_signal_decay")
            elif error and (event["kind"]!="probability" or event.get("role") in required_roles):
                paper.exit_signal = (at, "data_outage")
        if event["kind"] == "quote":
            paper.quote(event, store)
            # Every fill must refer to its original political candidate.
            if paper.open_trade:
                consumed.add(paper.open_trade["signal_id"])
            reasons = [row["reason"], paper.guard(at), store.quote_reason(event, at)]
            row["blocking_reasons"] = [r for r in reasons if r]
            row["valid"] = not row["blocking_reasons"]
            if row["signal_id"] in consumed:
                row["valid"] = False
                row["blocking_reasons"].append("political_episode_consumed")
            if row["valid"]:
                paper.signal(row, at)
            signals.append(row)
    status = paper.finish(last or c["event"]["start"])
    pnls = [t["net_pnl"] for t in paper.trades]
    curve, peak, drawdown = 0, 0, 0
    for pnl in pnls:
        curve += pnl
        peak = max(peak, curve)
        drawdown = max(drawdown, peak-curve)
    metrics = {"policy":c["political"]["policy"], "hypothesis":c["political"]["hypothesis"],
        "data_kind":store.provenance, "trades":len(pnls), "net_pnl_usd":round(sum(pnls),6),
        "mean_net_usd":mean(pnls) if pnls else None,
        "win_rate":sum(v>0 for v in pnls)/len(pnls) if pnls else None,
        "max_closed_trade_drawdown_usd":round(drawdown,6),
        "exposure_seconds":sum((stamp(t["exit_time"])-stamp(t["entry_time"])).total_seconds() for t in paper.trades),
        "commission_usd":sum(t["commission"] for t in paper.trades),
        "slippage_usd":sum(t["slippage_cost"] for t in paper.trades),
        "cost_status":c["costs"]["cost_status"], **status,
        "risk_adjusted_mean_over_trade_std":None,
        "status":"FAIR_VALUE_NOT_ESTIMABLE" if c["political"]["policy"] == "P4" and not fair_value_model else "REPLAY_COMPLETED"}
    if len(pnls) >= 20:
        from statistics import stdev
        metrics["risk_adjusted_mean_over_trade_std"]=mean(pnls)/stdev(pnls) if stdev(pnls)>0 else None
    if metrics["status"]=="FAIR_VALUE_NOT_ESTIMABLE":
        metrics.update(net_pnl_usd=None,mean_net_usd=None,win_rate=None)
    return {"metrics":metrics, "signals":signals, "trades":paper.trades,
            "llm":judgments, "quality":dict(store.quality), "rejections":paper.rejections,
            "positions":paper.positions,"orders":paper.ledger.orders(),"fills":paper.ledger.fills(),
            "block_reasons":dict(Counter(r for s in signals for r in s["blocking_reasons"]))}


def compare(config, events, documents=(), *, mock_llm=False, semantic_records=None, fair_value_model=None):
    kinds = {e.get("data_kind") for e in events}
    if len(kinds) != 1 or not kinds <= DATA_KINDS:
        raise ValueError("mixed_or_missing_research_provenance")
    results = []
    for policy in ("P0", "P1", "P2", "P3", "P4"):
        for hypothesis in ("H+", "H-", "H0"):
            c = deepcopy(config)
            c["political"].update(policy=policy, hypothesis=hypothesis)
            if policy == "P3" and mock_llm:
                if kinds != {"SYNTHETIC"}:
                    raise ValueError("mock_llm_for_synthetic_only")
                c["llm"].update(enabled=True, provider="mock")
            results.append(replay(c, events, documents=documents,
                provider=MockLLMProvider() if policy=="P3" and mock_llm else None,
                semantic_records=semantic_records, fair_value_model=fair_value_model))
    return results


def save_research(output, config, events, results, *, statistics=None):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    with (output/"market_events.jsonl").open("w", encoding="utf-8") as f:
        for e in events:
            f.write(json.dumps(e,ensure_ascii=False)+"\n")
    write_json(output/"config_snapshot.json", config)
    write_json(output/"comparison.json", [r["metrics"] for r in results])
    write_csv(output/"comparison.csv", [r["metrics"] for r in results], ["policy","hypothesis"])
    for r in results:
        tag = r["metrics"]["policy"]+"_"+r["metrics"]["hypothesis"].replace("+","plus").replace("-","minus")
        folder = output/tag
        folder.mkdir()
        for key in ("signals","trades","llm","quality","positions","rejections","block_reasons","orders","fills"):
            write_json(folder/(key+".json"),r[key])
    write_json(output/"statistics.json", statistics or {"status":"BLOCKED_REAL_HISTORY_REQUIRED"})
    manifest = {"strategy":"PECO", "symbol":"MCLZ26", "data_kind":events[0]["data_kind"] if events else None,
                "mode":config["mode"], "evaluation":"EXPLORATORY_NOT_OOS",
                "config_hash":digest(config), "dataset_hash":digest(events), "code_hash":code_hash(),
                **git_info(), "actual_broker_orders":0, "actual_mcl_fills":0,
                "timestamp_policy":"UTC internal; KST = UTC+09:00",
                "independent_election_events":1 if events else 0,
                "live_data_status":"NOT_VERIFIED_BY_REPLAY"}
    write_json(output/"manifest.json", manifest)
    write_csv(output/"actual_mcl_orders.csv",[],["order_id","submitted_at","source"])
    write_csv(output/"actual_mcl_fills.csv",[],["order_id","executed_at","source"])
    from .political_report import charts
    charts(output, events, results)
    return manifest


def robustness(config, events):
    """Predeclared grid, all results retained; no winner relabeled OOS."""
    values=[]
    scenarios=[]
    for window in config["political"]["research_windows_minutes"]:
        scenarios.append(("window_minutes",window))
    for holding in (900,1800,3600):
        scenarios.append(("holding_seconds",holding))
    for threshold in config["research_peco"]["threshold_sensitivity"]:
        scenarios.append(("threshold",threshold))
    for commission in config["costs"]["assumed_commission_scenarios_per_side_usd"]:
        for slip in config["costs"]["slippage_ticks_per_side"]:
            scenarios.append(("cost",(commission,slip)))
    for key,value in scenarios:
        for hypothesis in ("H+","H-"):
            c=deepcopy(config);c["political"].update(policy="P1",hypothesis=hypothesis)
            if key=="window_minutes":c["political"][key]=value
            elif key=="holding_seconds":c["risk"][key]=value
            elif key=="threshold":c["political"].update(positive_threshold=value,negative_threshold=value)
            else:c["costs"].update(research_commission_per_side_usd=value[0],research_slippage_ticks_per_side=value[1])
            values.append({"parameter":key,"value":value,**replay(c,events)["metrics"]})
    return {"status":"PREDECLARED_GRID_EXPLORATORY_NOT_OOS","results":values}


def semantic_attribution(results):
    output=[]
    for hypothesis in ("H+","H-"):
        base=next(r for r in results if r["metrics"]["policy"]=="P1" and r["metrics"]["hypothesis"]==hypothesis)
        filtered=next(r for r in results if r["metrics"]["policy"]=="P3" and r["metrics"]["hypothesis"]==hypothesis)
        vetoed={s["political_episode_at"] for s in filtered["signals"]
                if str(s.get("reason","")).startswith("llm_")}
        affected=[t for t in base["trades"] if t["political_candidate"]["political_episode_at"] in vetoed]
        output.append({"hypothesis":hypothesis,
            "blocked_loss_usd":-sum(min(0,t["net_pnl"]) for t in affected),
            "missed_profit_usd":sum(max(0,t["net_pnl"]) for t in affected),
            "baseline_trades_blocked":len(affected),
            "net_pnl_delta_usd":filtered["metrics"]["net_pnl_usd"]-base["metrics"]["net_pnl_usd"],
            "interpretation":"Matched baseline episodes, not causal or portfolio counterfactual proof."})
    return output
