"""Submission strategy: fixed phase reference, probability-point crossings, no oil features."""
import json
from pathlib import Path
from ..common import stamp, iso, digest, KST
from .hypotheses import orientation


def validate_phases(config):
    phases=config.get("phases",[])
    if len(phases)!=3 or len({p["id"] for p in phases})!=3:
        raise ValueError("three_unique_election_phases_required")
    previous=None
    for p in phases:
        reference,start,entry,flatten,end=[stamp(p[k]) for k in
            ("reference_at","start","entry_end","flatten_at","end")]
        if not reference<start<entry<flatten<end or (previous and start<previous):
            raise ValueError("invalid_phase_times")
        if not 0<p["reference_tolerance_seconds"]<=60:
            raise ValueError("invalid_reference_capture_window")
        previous=end
    p=config["political"]
    if not 0<p["rearm_threshold"]<p["probability_threshold"]<1 or p["cooldown_seconds"]<0:
        raise ValueError("invalid_probability_crossing_policy")
    if config["llm"].get("execution_authority")!="SHADOW_ONLY":
        raise ValueError("submission_llm_must_be_shadow_only")


def phase_at(config, at):
    return next((p for p in config["phases"] if stamp(p["start"])<=stamp(at)<stamp(p["end"])),None)


def make_reference(config, phase, observation, *, collection_started_at, captured_at):
    """Called during official collection, not a backdated import operation."""
    current=stamp(captured_at);received=stamp(observation["received_at"])
    target=stamp(phase["reference_at"]);tolerance=phase["reference_tolerance_seconds"]
    if abs((received-target).total_seconds())>tolerance or abs((current-target).total_seconds())>tolerance:
        raise ValueError("reference_capture_window_missed_no_backfill")
    if not stamp(collection_started_at)<=received<=current:
        raise ValueError("reference_precedes_collection")
    from .political_features import PoliticalStore
    store=PoliticalStore(config)
    error=store.ingest(observation)
    row,reason=store.observation("senate",current)
    if error or reason:
        raise ValueError(error or reason)
    if observation["data_kind"] not in ("REAL_VERIFIED","SYNTHETIC") or observation.get("collection_mode")=="MANUAL_SNAPSHOT":
        raise ValueError("reference_not_eligible_for_auto_orders")
    value={"phase_id":phase["id"],"phase_hash":digest(phase),
           "target_at":iso(target),"captured_at":iso(current),
           "collection_started_at":iso(collection_started_at),
           "probability":row["midpoint"],"observation":dict(observation),
           "data_kind":observation["data_kind"]}
    value["reference_hash"]=digest(value)
    return value


def reference_reason(config, phase, reference, at, kind):
    if not reference:
        return "NO_VALID_SIGNAL:reference_missing"
    try:
        check={k:v for k,v in reference.items() if k!="reference_hash"}
        if digest(check)!=reference["reference_hash"] or reference["phase_hash"]!=digest(phase):
            return "NO_VALID_SIGNAL:reference_hash_mismatch"
        if reference["phase_id"]!=phase["id"] or reference["data_kind"]!=kind:
            return "NO_VALID_SIGNAL:reference_phase_or_provenance_mismatch"
        if stamp(reference["captured_at"])>stamp(at):
            return "NO_VALID_SIGNAL:future_reference"
        rebuilt=make_reference(config,phase,reference["observation"],
            collection_started_at=reference["collection_started_at"],captured_at=reference["captured_at"])
        if rebuilt["reference_hash"]!=reference["reference_hash"]:
            return "NO_VALID_SIGNAL:reference_integrity"
    except (ValueError,KeyError,TypeError):
        return "NO_VALID_SIGNAL:invalid_reference"
    return None


def load_references(path):
    if not path or not Path(path).exists():
        return {}
    return json.loads(Path(path).read_text(encoding="utf-8")).get("references",{})


class PhaseSignalEngine:
    def __init__(self,store,references=None):
        self.store,self.config=store,store.config
        self.references=references if references is not None else load_references(
            self.config["political"].get("reference_file"))
        self.phase_id=None
        self.band=0
        self.episode=None
        self.last_observation=None
        self.last_reference_hash=None

    def checkpoint(self):
        return {k:getattr(self,k) for k in ("phase_id","band","episode","last_observation","last_reference_hash")}

    def restore(self,state):
        for k in self.checkpoint():
            if k in state:setattr(self,k,state[k])

    def decision(self,at,**_):
        c=self.config;p=c["political"];phase=phase_at(c,at)
        current,error=self.store.observation("senate",at)
        reason="NO_VALID_SIGNAL:outside_phase" if not phase else error
        reference=self.references.get(phase["id"]) if phase else None
        if phase and not reason:
            reason=reference_reason(c,phase,reference,at,self.store.provenance)
        delta=None;direction=0
        if not reason:
            if self.phase_id!=phase["id"]:
                self.phase_id=phase["id"];self.band=0;self.episode=None;self.last_observation=None
                self.last_reference_hash=reference["reference_hash"]
            if self.last_reference_hash!=reference["reference_hash"]:
                reason="NO_VALID_SIGNAL:reference_changed_within_phase"
            else:
                delta=current["midpoint"]-reference["probability"]
                side=1 if delta>=p["probability_threshold"]-1e-12 else -1 if delta<=-p["probability_threshold"]+1e-12 else 0
                if current["received_at"]!=self.last_observation:
                    if abs(delta)<p["rearm_threshold"]:
                        self.band=0;self.episode=None
                    elif side and side!=self.band:
                        self.band=side;self.episode=current["received_at"]
                    self.last_observation=current["received_at"]
                direction=side*orientation(p["hypothesis"])
                if p["policy"]=="S0":
                    direction=0
        senate={"probability":current["midpoint"],"previous_probability":reference["probability"],
                "reference_probability":reference["probability"],"delta":delta,
                "shock":None,"received_at":current["received_at"],"observed_at":current["observed_at"],
                "market_id":current["market_id"],"selection_hash":current["selection_hash"],
                "data_kind":current["data_kind"]} if not reason else None
        if not reason and not direction:
            reason="no_political_signal"
        # S2 evaluates precisely the S1 candidate; it has no distinct order identity.
        sid=digest([p["experiment_version"],"S1",self.phase_id,self.last_reference_hash,self.episode,direction])
        return {"decision_timestamp":iso(at),"policy":"S0" if p["policy"]=="S0" else "S1",
            "hypothesis_id":p["hypothesis"],"event_phase":phase["id"] if phase else None,
            "direction":direction,"signal_id":sid,"bar_end":self.episode,
            "political_episode_at":self.episode,"senate":senate,"house":None,
            "reference_probability":reference["probability"] if reference else None,
            "current_probability":current["midpoint"] if current else None,"delta_p":delta,
            "reference_hash":reference.get("reference_hash") if reference else None,
            "political_score":delta,"stop_ticks":c["risk"]["fixed_stop_ticks"],
            "data_kind":self.store.provenance,"reason":reason,"valid":not reason,
            "policy_hash":digest(c),"source":"POLITICAL_PROBABILITY_ONLY","llm_record_id":None,
            "llm_execution_authority":"NONE_SHADOW_ONLY"}


def signal_engine(store,references=None):
    if store.config["political"]["policy"].startswith("S"):
        return PhaseSignalEngine(store,references)
    from .political_signals import PoliticalSignalEngine
    return PoliticalSignalEngine(store)


def phase_entry_reason(config,at,*,last_exit_at=None):
    phase=phase_at(config,at)
    if not phase:return "outside_phase"
    if stamp(at)>=stamp(phase["entry_end"]):return "phase_entry_cutoff"
    if last_exit_at and (stamp(at)-stamp(last_exit_at)).total_seconds()<config["political"]["cooldown_seconds"]:
        return "post_exit_cooldown"
    return None


def flatten_reason(config,at):
    # Include the end boundary: unresolved liquidation must remain unresolved.
    today=stamp(at).astimezone(KST).date()
    phase=next((p for p in config["phases"] if stamp(p["start"]).astimezone(KST).date()==today),None)
    if phase and stamp(at)>=stamp(phase["flatten_at"]):
        return "daily_2330_target_liquidation"
    return None


def liquidation_deadline_breached(config,at):
    today=stamp(at).astimezone(KST).date()
    return any(stamp(p["start"]).astimezone(KST).date()==today and stamp(at)>=stamp(p["end"])
               for p in config["phases"])
