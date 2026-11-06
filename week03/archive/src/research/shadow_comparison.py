"""S2 is an observer/counterfactual only. This module has no broker order interface."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import os
from pathlib import Path
from ..common import stamp, iso, digest
from datetime import datetime, timezone
from ..llm.base import DisabledProvider
from ..llm.mock import MockLLMProvider
from ..llm.openai_compatible import OpenAICompatibleProvider
from ..llm.semantic_validator import SemanticValidator, judgment_reason


def provider_for(config, *, mock=False):
    if mock:
        return MockLLMProvider()
    if not config["llm"]["enabled"]:
        return DisabledProvider()
    return OpenAICompatibleProvider(config["llm"])


class ShadowReviewer:
    """One bounded background inference; risk/order loops never wait for it."""
    def __init__(self,config,documents,output,provider=None):
        self.config=deepcopy(config);self.documents=deepcopy(documents)
        self.validator=SemanticValidator(self.config,provider or provider_for(config))
        self.output=Path(output);self.output.parent.mkdir(parents=True,exist_ok=True)
        self.pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix="peco-shadow-only")
        self.pending={};self.seen=set()

    def submit(self,candidate):
        sid=candidate["signal_id"]
        if sid in self.seen or not candidate.get("political_candidate_valid",candidate["valid"]):
            return
        self.seen.add(sid)
        if self.pending:
            self._save({"signal_id":sid,"status":"INVALID","response":{"decision":"ABSTAIN"},
                        "reason":"shadow_worker_busy","data_kind":candidate["data_kind"]})
            return
        self.pending[sid]=self.pool.submit(self.validator.evaluate,deepcopy(candidate),deepcopy(self.documents),
                                           at=candidate["decision_timestamp"])

    def _save(self,record):
        record.setdefault("completed_at",iso(datetime.now(timezone.utc)))
        record["execution_authority"]="NONE_SHADOW_ONLY"
        record["record_id"]=digest({k:v for k,v in record.items() if k!="record_id"})
        with self.output.open("a",encoding="utf-8") as f:
            f.write(json.dumps(record,ensure_ascii=False)+"\n");f.flush();os.fsync(f.fileno())

    def poll(self):
        for sid,future in list(self.pending.items()):
            if future.done():
                try:record=future.result()
                except Exception:record={"signal_id":sid,"status":"INVALID","response":{"decision":"ABSTAIN"},"reason":"shadow_failure"}
                record["execution_authority"]="NONE_SHADOW_ONLY"
                self._save(record);del self.pending[sid]

    def close(self):
        self.poll()
        for sid in self.pending:
            self._save({"signal_id":sid,"status":"PENDING_AT_SHUTDOWN",
                        "response":{"decision":"ABSTAIN"},"reason":"not_available_before_runner_exit"})
        self.pool.shutdown(wait=False,cancel_futures=True)


def compare_shadow(s1,s2,records,candidates,signals=()):
    vetoed={sid for sid,r in records.items() if r.get("response",{}).get("decision") in ("VETO","ABSTAIN")}
    affected=[t for t in s1.trades if t["signal_id"] in vetoed]
    allowed={sid for sid,r in records.items() if r.get("response",{}).get("decision")=="ALLOW"}
    entered={t["signal_id"] for t in s2.trades}
    if s2.open_trade:entered.add(s2.open_trade["signal_id"])
    unavailable=set();known_blocks={}
    risk_codes={"daily_entry_limit","post_exit_cooldown","existing_position_or_pending",
                "phase_entry_cutoff","outside_phase","daily_loss_limit","political_episode_consumed"}
    for sid in allowed-entered:
        completed=records[sid].get("completed_at")
        later=[r for r in signals if r.get("strategy")=="S2" and r["signal_id"]==sid
               and completed and stamp(r["decision_timestamp"])>=stamp(completed)]
        codes={v for r in later for v in r.get("blocking_reasons",[])}
        if later and codes&risk_codes:
            known_blocks[sid]=sorted(codes&risk_codes)
        else:
            unavailable.add(sid)
    counts={d:sum(r.get("response",{}).get("decision")==d for r in records.values())
            for d in ("ALLOW","VETO","ABSTAIN")}
    return {"decisions":counts,"blocked_loss_usd":-sum(min(0,t["net_pnl"]) for t in affected),
            "missed_profit_usd":sum(max(0,t["net_pnl"]) for t in affected),
            "baseline_trades_matched":len(affected),
            "not_executed_allow_signal_ids":sorted(unavailable),
            "allow_blocked_by_independent_risk":known_blocks,
            "s2_executable_pnl_status":"NOT_ESTIMABLE" if unavailable or s2.open_trade else "ESTIMATED_FROM_NEXT_VALID_QUOTES",
            "s2_net_pnl_usd":None if unavailable or s2.open_trade else sum(t["net_pnl"] for t in s2.trades),
            "s2_fill_source":"COUNTERFACTUAL_LOCAL_SIMULATION",
            "interpretation":"Veto attribution uses matched S1 trades; delayed ALLOW uses later quotes and independent risk limits."}
