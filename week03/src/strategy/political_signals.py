"""PECO direction has no oil price inputs. Quotes are checked by execution."""
from ..common import stamp, iso, digest
from .hypotheses import orientation


class PoliticalSignalEngine:
    def __init__(self, store):
        self.store, self.config = store, store.config
        self.last_observation = None
        self.last_direction = 0
        self.episode = None
        self.upper_armed = False
        self.lower_armed = False
        self.last_level = None
        self.level_side = 0

    def decision(self, at, *, semantic=None, fair_value=None):
        c, p = self.config, self.config["political"]
        policy, hypothesis = p["policy"], p["hypothesis"]
        base = p["p3_base"] if policy == "P3" else policy
        senate, reason = self.store.political_features(at)
        house = None
        if base in ("P2", "P4") and not reason:
            house, reason = self.store.political_features(at, "house")
            if not reason and abs((stamp(senate["received_at"])-stamp(house["received_at"])).total_seconds()) > c["quality"]["cross_market_skew_seconds"]:
                reason = "chamber_time_skew"
        raw, score = 0, None
        if not reason:
            if base == "P0":
                value = senate["probability"]
                key = senate["received_at"]
                if key != self.last_observation:
                    self.level_side = 0
                    if self.last_level is not None:
                        if self.upper_armed and self.last_level < p["upper_level"] <= value:
                            self.level_side, self.upper_armed = 1, False
                        elif self.lower_armed and self.last_level > p["lower_level"] >= value:
                            self.level_side, self.lower_armed = -1, False
                    if value <= p["upper_level"]-p["hysteresis"]:
                        self.upper_armed = True
                    if value >= p["lower_level"]+p["hysteresis"]:
                        self.lower_armed = True
                    self.last_level = value
                raw = self.level_side
            elif base in ("P1", "P2"):
                score = senate["shock"] if base == "P1" else p["senate_weight"]*senate["shock"]+p["house_weight"]*house["shock"]
                raw = 1 if score >= p["positive_threshold"] else -1 if score <= -p["negative_threshold"] else 0
            elif base == "P4":
                reason = "FAIR_VALUE_NOT_ESTIMABLE"
                if fair_value and fair_value.get("status") == "ESTIMATED_TRAIN_ONLY":
                    from ..research.fair_value import expected_return
                    # P4 is opt-in; estimate supplies its own validated train cutoff.
                    predicted = expected_return(fair_value, senate, house, at)
                    score = predicted
                    # Return-space cost threshold supplied by the research price comparison.
                    hurdle = fair_value.get("return_hurdle")
                    if hurdle is not None:
                        raw = 1 if predicted > hurdle else -1 if predicted < -hurdle else 0
                        reason = None
        direction = raw * orientation(hypothesis)
        current_key = senate["received_at"] if senate else None
        # Missing/invalid data cannot re-arm an already consumed political episode.
        if not reason and current_key != self.last_observation:
            if direction and direction != self.last_direction:
                self.episode = current_key
            elif not direction:
                self.episode = None
            self.last_direction, self.last_observation = direction, current_key
        if not reason and not direction:
            reason = "H0_no_entry" if hypothesis == "H0" else "no_political_signal"
        sid = digest([p["experiment_version"], policy, hypothesis, self.episode, direction])
        row = {"decision_timestamp":iso(at), "policy":policy, "hypothesis_id":hypothesis,
               "direction":direction, "signal_id":sid, "bar_end":self.episode,
               "political_episode_at":self.episode, "senate":senate, "house":house,
               "political_score":score, "stop_ticks":c["risk"]["fixed_stop_ticks"],
               "data_kind":self.store.provenance, "reason":reason,
               "policy_hash":digest(c), "valid":not reason,
               "source":"POLITICAL_PROBABILITY_ONLY", "llm_record_id":None}
        if policy == "P3" and not reason:
            from ..llm.semantic_validator import judgment_reason
            reason = judgment_reason(semantic, row, c, at)
            row.update(reason=reason, valid=not reason,
                       llm_record_id=semantic.get("record_id") if semantic else None)
        return row

    def checkpoint(self):
        return {k:getattr(self,k) for k in ("last_observation","last_direction","episode",
                "upper_armed","lower_armed","last_level","level_side")}

    def restore(self, state):
        for key in self.checkpoint():
            if key in state:
                setattr(self,key,state[key])
