"""PECO entry adapter over the existing durable NH one-contract state machine."""
from ..common import stamp
from ..strategy.political_features import PoliticalStore
from ..strategy.political_signals import PoliticalSignalEngine
from ..strategy.phase_signals import signal_engine, phase_entry_reason, flatten_reason, liquidation_deadline_breached
from ..strategy.risk import entry_guard
from .b3_demo import B3DemoEngine
from .nh_demo import NHBrokerDemo


class PoliticalDemoEngine(B3DemoEngine):
    def __init__(self, executor, *, entry_blockers=(), semantic_records=None):
        super().__init__(executor, entry_blockers=entry_blockers)
        self.store = PoliticalStore(self.config)
        self.political = signal_engine(self.store)
        self.political.restore(executor.state.get("political_checkpoint", {}))
        self.required_kind = "REAL_VERIFIED" if isinstance(executor.api, NHBrokerDemo) else "SYNTHETIC"
        self.semantic_records = semantic_records or {}

    def political_row(self, at):
        row = self.political.decision(at)
        if self.config["political"]["policy"] == "P3":
            row = self.political.decision(at, semantic=self.semantic_records.get(row["signal_id"]))
        self.executor.state["political_checkpoint"] = self.political.checkpoint()
        self.executor.save()
        return row

    def step(self, events=(), *, feed_errors=(), probability_error=None):
        p=self.config["political"]
        base=p["p3_base"] if p["policy"]=="P3" else p["policy"]
        required={"senate","house"} if base in ("P2","P4") else {"senate"}
        required_events=[]
        for e in events:
            if e.get("kind")=="probability" and e.get("role") not in required:
                # Auxiliary chamber outages cannot become a P1 trading dependency.
                if e.get("data_kind")==self.required_kind and stamp(e["received_at"])<=self.executor.clock():
                    self.store.ingest(e)
            else:
                required_events.append(e)
        return super().step(required_events,feed_errors=feed_errors,probability_error=probability_error)

    def assess(self, at, account):
        row = self.political_row(at)
        s = self.executor.state
        q = self.store.latest.get(("quote", "MCL"))
        risk = entry_guard(at, self.config, variant="PECO",
            entries=s["entries_by_day"].get(self.executor.day(), 0),
            daily_pnl=account.get("daily_pnl", 0),
            occupied=bool(s["active"]) or bool(account.get("position")) or bool(account.get("pending")),
            emergency=s["emergency"] or self.stopping or account.get("status") != "VERIFIED")
        reasons = [row["reason"], risk, self.store.quote_reason(q, at),
                   *self.entry_blockers, *self.current_errors]
        row["political_candidate_valid"]=row["valid"]
        if self.config["political"]["policy"].startswith("S"):
            completed=[t["completed_at"] for t in s["trades"] if t.get("completed_at")]
            reasons.append(phase_entry_reason(self.config,at,last_exit_at=max(completed) if completed else None))
            if self.required_kind=="REAL_VERIFIED" and (
                self.config["political"]["policy"]!="S1" or self.config["political"]["hypothesis"]!="H+"):
                reasons.append("only_preregistered_S1_Hplus_broker_orders")
        if self.required_kind == "REAL_VERIFIED" and self.config["mode"] != "BROKER_DEMO":
            reasons.append("explicit_broker_demo_mode_required")
        row["blocking_reasons"] = list(dict.fromkeys(r for r in reasons if r))
        row["valid"] = not row["blocking_reasons"]
        row["reason"] = next(iter(row["blocking_reasons"]), None)
        return row

    def _manage_risk(self, at):
        if self.config["political"]["policy"].startswith("S") and self.executor.state["active"] and liquidation_deadline_breached(self.config,at):
            self.executor.state.setdefault("liquidation_deadline_breaches",[])
            day=self.executor.day()
            if day not in self.executor.state["liquidation_deadline_breaches"]:
                self.executor.state["liquidation_deadline_breaches"].append(day)
                self.executor.save()
        # Existing stops, maximum holding, outage exits, emergency, query truth.
        super()._manage_risk(at)
        active = self.executor.state["active"]
        if not active or self.executor.state["state"] != "OPEN":
            return
        if self.config["political"]["policy"].startswith("S") and flatten_reason(self.config,at):
            self.executor.request_exit("daily_2330_target_liquidation")
            return
        row = self.political_row(at)
        # LLM can never veto a risk-reducing exit.
        if row["direction"] == -active["side"]:
            self.executor.request_exit("opposite_political_signal")
        elif self.config["political"]["exit_on_signal_decay"] and row["direction"] == 0:
            self.executor.request_exit("political_signal_decay")

    def report(self):
        result = super().report()
        result.update(data_kind=self.required_kind,
                      execution_mode="BROKER_DEMO" if self.required_kind == "REAL_VERIFIED" else "MOCK_BROKER_INTEGRATION",
                      strategy="PECO", actual_mcl_fill_verified=False)
        if self.config["political"]["policy"].startswith("S"):
            from ..strategy.phase_signals import phase_at
            result["liquidation_deadline_breaches"]=self.executor.state.get("liquidation_deadline_breaches",[])
            if liquidation_deadline_breached(self.config,self.executor.clock()) and not result["safe_to_stop"]:
                result["manual_action_required"]=True
        return result
