"""Strict schema: no quantity, order instruction, confidence or invented IDs."""
STRING_FIELDS = ("hypothesis_id", "evaluated_at", "evidence_cutoff_at", "direction_considered",
                 "counter_hypothesis", "semantic_assessment", "decision")
LIST_FIELDS = ("market_ids", "mechanism_steps", "supporting_evidence_ids",
               "contradicting_evidence_ids", "assumptions", "unverified_claims")
SCHEMA = {
    "type":"object", "additionalProperties":False,
    "properties":{**{k:{"type":"string"} for k in STRING_FIELDS},
                  **{k:{"type":"array","items":{"type":"string"}} for k in LIST_FIELDS}},
    "required":list(STRING_FIELDS+LIST_FIELDS),
}
SCHEMA["properties"]["decision"]["enum"] = ["ALLOW", "VETO", "ABSTAIN"]
SCHEMA["properties"]["direction_considered"]["enum"] = ["LONG", "SHORT"]
SCHEMA["properties"]["hypothesis_id"]["enum"] = ["H+", "H-", "H0"]
