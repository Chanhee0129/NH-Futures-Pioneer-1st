import json
from .base import Provider


class MockLLMProvider(Provider):
    name, model = "mock", "deterministic-fixture-v1"

    def __init__(self, decision="ALLOW"):
        self.decision, self.calls = decision, 0

    def complete(self, context, schema):
        self.calls += 1
        ids = [d["id"] for d in context["documents"]]
        decision = self.decision if ids else "ABSTAIN"
        result = {k:context[k] for k in ("hypothesis_id", "evidence_cutoff_at", "market_ids", "direction_considered")}
        result.update(evaluated_at=context["evaluation_requested_at"],
                      mechanism_steps=["SYNTHETIC TEST: political expectations may affect oil supply premium."],
                      supporting_evidence_ids=ids[:1], contradicting_evidence_ids=[],
                      counter_hypothesis="H- may reverse H+; H0 may hold.",
                      assumptions=["TEST ONLY; no empirical causal evidence"],
                      unverified_claims=["Political to commodity transmission is unverified."],
                      semantic_assessment="Deterministic integration fixture, not a model finding.",
                      decision=decision)
        return {"content":json.dumps(result), "model":self.model,
                "usage":{"prompt_tokens":0, "completion_tokens":0}}
