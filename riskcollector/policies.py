"""Explicit, non-executable policy comparisons on the same frozen opportunity."""
from .store import stable_id, instant


def record_rules(store, oid):
    proposal = store.get(oid)["payload"]
    snapshot = store.get(proposal["snapshot_id"])["payload"]
    records = [store.get(x["id"]) for x in snapshot["inputs"]]
    quotes = [r for r in records if r["kind"] == "quote" and r["payload"]["symbol"] == proposal["symbol"]]
    reasons = []
    if not quotes or any(r["payload"].get("quality_flags") for r in quotes):
        reasons.append("missing_or_invalid_quote")
    elif (instant(snapshot["input_cutoff"])-instant(quotes[-1]["available_at"])).total_seconds() > 10:
        reasons.append("quote_older_than_10_seconds")
    if not proposal.get("price_multiplier"):
        reasons.append("unknown_contract_multiplier")
    if proposal.get("risk_budget_krw") is None:
        reasons.append("risk_budget_not_configured")
    if proposal.get("relation_id"):
        relation = store.get(proposal["relation_id"])["payload"]
        if relation.get("p_value_adjusted", 1) > .05:
            reasons.append("relation_not_significant_after_BH_at_0_05")
    if proposal["signal"].get("direction") not in {"BUY", "SELL"}:
        reasons.append("no_directional_signal")
    return store.put("decision", {"opportunity_id": oid, "policy": "rules_shadow",
        "rules_version": "data_and_budget_v1", "action": "abstain" if reasons else "allow",
        "size_fraction": 0 if reasons else 1, "quantity": 0 if reasons else proposal["quantity"],
        "reason_codes": reasons, "decided_at": store.clock(), "order_authority": False},
        record_id=stable_id("decision", oid, "rules_shadow"), refs=[(oid, "opportunity")])


def record_combined(store, oid, assessment_id):
    rules = store.get(stable_id("decision", oid, "rules_shadow"))
    assessment = store.get(assessment_id)["payload"]
    output = assessment.get("parsed_output", {}) if assessment["status"] == "valid" else {}
    permitted = rules and rules["payload"]["action"] == "allow" and assessment["status"] == "valid"
    fraction = output.get("size_fraction", 0) if permitted else 0
    quantity = int(store.get(oid)["payload"]["quantity"] * fraction)
    return store.put("decision", {"opportunity_id": oid, "assessment_id": assessment_id,
        "policy": "rules_and_llm_shadow", "status": assessment["status"],
        "action": output.get("action", "abstain") if permitted and quantity else "abstain",
        "size_fraction": fraction, "quantity": quantity, "quantity_rule": "floor_to_whole_contracts",
        "rules_passed": bool(permitted), "decided_at": store.clock(), "order_authority": False},
        refs=[(oid, "opportunity"), (assessment_id, "assessment"), (rules["id"] if rules else None, "rules")])
