"""Phase 2.3 — LLM economic relation extraction + independent skeptical verification.

Inputs to the LLM: NH product metadata (codes, names, exchange, class, contract unit, tick, hours), relation type
definitions, the evidence digest, and the data schema. No prices, returns or statistics are shown.
Every relation starts as HYPOTHESIS. Status changes only by (1) the verifier call and (2) deterministic spec
checks — data-based layers (statistical / predictive) are stored separately and never overwrite this status.
"""
from __future__ import annotations

from futures_alpha_graph.graph import evidence
from futures_alpha_graph.research import llm
from futures_alpha_graph.settings import ARTIFACTS, now_kst_iso, write_json, read_json

OUT = ARTIFACTS / "graph"
REL_TYPES = {
    "SAME_UNDERLYING": "same underlying asset in different contract sizes or venues",
    "TERM_STRUCTURE": "different maturities of the same product (near vs next month)",
    "SUPPLY_CHAIN": "production / refining / processing link (input-output)",
    "SUBSTITUTE": "goods or assets that substitute for each other in demand",
    "COMMON_EXPOSURE": "shared exposure to a common market factor (e.g. US equity beta, USD)",
    "MACRO_SENSITIVITY": "both priced off the same macro variable (rates, inflation, growth) with known sign",
    "HEDGING_FLOW": "structural hedging or rebalancing demand linking the two markets",
    "INFORMATION_DIFFUSION": "hypothesis that news is priced first in one market and diffuses to the other",
}
DATA_SCHEMA = """Available data per product (5-minute bars, timestamps = bar start, UTC; continuous series built from
NH listed contracts with no-look-ahead volume roll):
  open, high, low, close (actual contract prices), adj_close (ratio back-adjusted, features only),
  volume (contracts per bar), ret (5-min log return inside one contract; NaN across rolls/gaps).
Not available from NH: spot prices, inventories, basis, overseas market-wide open interest, order book history.
Trading window studied first: 15:00-18:00 KST (= 06:00-09:00 UTC; European morning, before US cash open).
Positions are intraday and flat by the window end."""

REL_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["relations"],
    "properties": {"relations": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["relation_id", "source_product", "target_product", "relationship_type", "economic_mechanism",
                     "directionality", "expected_effect", "supporting_evidence", "applicability_conditions",
                     "potential_failure_conditions", "required_data", "uncertainty", "unit_note",
                     "intraday_relevance"],
        "properties": {
            "relation_id": {"type": "string"},
            "source_product": {"type": "string"}, "target_product": {"type": "string"},
            "relationship_type": {"type": "string", "enum": list(REL_TYPES)},
            "economic_mechanism": {"type": "string"},
            "directionality": {"type": "string", "enum": ["SOURCE_TO_TARGET", "BIDIRECTIONAL", "UNDIRECTED"]},
            "expected_effect": {"type": "string"},
            "supporting_evidence": {"type": "array", "items": {"type": "string"}},
            "applicability_conditions": {"type": "array", "items": {"type": "string"}},
            "potential_failure_conditions": {"type": "array", "items": {"type": "string"}},
            "required_data": {"type": "array", "items": {"type": "string"}},
            "uncertainty": {"type": "string", "enum": ["LOW", "MEDIUM", "HIGH"]},
            "unit_note": {"type": "string"},
            "intraday_relevance": {"type": "string"},
        }}}},
}
VERIFY_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["reviews"],
    "properties": {"reviews": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["relation_id", "mechanism_is_standard", "evidence_consistency", "unit_check", "issues",
                     "verdict"],
        "properties": {
            "relation_id": {"type": "string"},
            "mechanism_is_standard": {"type": "boolean"},
            "evidence_consistency": {"type": "string", "enum": ["SUPPORTED", "PARTIAL", "UNSUPPORTED"]},
            "unit_check": {"type": "string"},
            "issues": {"type": "array", "items": {"type": "string"}},
            "verdict": {"type": "string", "enum": ["KEEP_AS_ECONOMIC_HYPOTHESIS", "WEAK", "REJECT"]},
        }}}},
}

SYSTEM_EXTRACT = (
    "You are a futures quant researcher building an economic knowledge graph. You identify economic links between "
    "futures products and explain the mechanism. You never forecast prices and you have no access to market data. "
    "Only use products from the provided NH list, use exact product codes, and be explicit about uncertainty. "
    "Cite evidence ids from the provided list only when the source actually covers the point; otherwise cite "
    "GENERAL_KNOWLEDGE.")
SYSTEM_VERIFY = (
    "You are a skeptical senior reviewer of an economic knowledge graph for futures. For each proposed relation, "
    "check whether the mechanism is standard financial economics, whether the cited evidence (as summarised) "
    "actually covers it, and whether the units/contract specs make the stated relation computable. You have no "
    "market data and must not judge profitability.")


def product_card(p: dict) -> str:
    def f(x, nd=6):
        return "?" if x is None else (f"{x:.{nd}g}" if isinstance(x, float) else str(x))
    return (f"{p['code']}: {p['name']} | {p['exchange']} | {p['asset_class']} | {p.get('currency') or '?'} | "
            f"contract unit {f(p.get('contract_size'))} | tick {f(p.get('tick_size'))} = {f(p.get('tick_value'))} "
            f"{p.get('currency') or ''} | hours KST {p.get('trading_hours_kst') or '?'} | "
            f"delivery {p.get('delivery') or '?'}")


def extract(products: list[dict], *, max_relations: int = 24) -> dict:
    cards = "\n".join(product_card(p) for p in products)
    types = "\n".join(f"- {k}: {v}" for k, v in REL_TYPES.items())
    user = f"""NH-listed futures products in the research universe (one representative per underlying family):
{cards}

Relation types:
{types}

Evidence available (cite by id):
{evidence.prompt_digest()}

{DATA_SCHEMA}

Task: propose up to {max_relations} economic relations between these products that a futures researcher could turn
into testable intraday hypotheses. Prefer a small set with clear, defensible mechanisms over coverage. Rules:
- source_product and target_product must be codes from the list above (TERM_STRUCTURE may use the same code;
  then write the target as CODE:M2 meaning the next listed month).
- Do not include SAME_UNDERLYING pairs (families are already collapsed).
- directionality SOURCE_TO_TARGET only when you have a reason to expect the source to move first.
- unit_note: how contract units/price quotes must be converted to compare the two legs (e.g. barrels vs gallons).
- intraday_relevance: why the link could matter within 5-60 minutes in the 15:00-18:00 KST window, or say it
  probably does not.
- relation_id format R01, R02, ..."""
    res = llm.call_json(purpose="relation_extraction", system=SYSTEM_EXTRACT, user=user, schema=REL_SCHEMA,
                        effort="high", max_tokens=48000)
    return {"relations": res["data"]["relations"], "call_id": res["call_id"], "cost_usd": res["cost_usd"],
            "model": res["model"]}


def verify(relations: list[dict], products: list[dict]) -> dict:
    cards = "\n".join(product_card(p) for p in products)
    import json
    user = f"""Products (NH metadata):
{cards}

Evidence summaries:
{evidence.prompt_digest()}

Proposed relations (JSON):
{json.dumps(relations, ensure_ascii=False, indent=1)}

Review every relation. Use SUPPORTED only if a cited source as summarised covers the mechanism; GENERAL_KNOWLEDGE
citations are at most PARTIAL. Verdict REJECT for mechanisms that are wrong or not computable from the data."""
    res = llm.call_json(purpose="relation_verification", system=SYSTEM_VERIFY, user=user, schema=VERIFY_SCHEMA,
                        effort="high", max_tokens=32000)
    return {"reviews": res["data"]["reviews"], "call_id": res["call_id"], "cost_usd": res["cost_usd"]}


def spec_check(rel: dict, by_code: dict) -> list[str]:
    issues = []
    for k in ("source_product", "target_product"):
        code = rel[k].split(":")[0]
        if code not in by_code:
            issues.append(f"{k} {rel[k]} not in NH research universe")
    if rel["relationship_type"] == "TERM_STRUCTURE" and rel["source_product"].split(":")[0] != \
            rel["target_product"].split(":")[0]:
        issues.append("TERM_STRUCTURE must link maturities of one product")
    valid_ev = {e["id"] for e in evidence.all_evidence()} | {"GENERAL_KNOWLEDGE"}
    bad = [e for e in rel["supporting_evidence"] if e not in valid_ev]
    if bad:
        issues.append(f"unknown evidence ids {bad}")
    return issues


def status_of(rel: dict, review: dict | None, spec_issues: list[str]) -> str:
    if spec_issues:
        return "REJECTED_SPEC"
    if review is None:
        return "HYPOTHESIS"
    if review["verdict"] == "REJECT":
        return "REJECTED_REVIEW"
    if review["verdict"] == "KEEP_AS_ECONOMIC_HYPOTHESIS" and review["mechanism_is_standard"]:
        return "ECONOMIC_HYPOTHESIS_REVIEWED"
    return "HYPOTHESIS"


def run(products: list[dict]) -> dict:
    ext = extract(products)
    rels = ext["relations"]
    ver = verify(rels, products)
    by_code = {p["code"]: p for p in products}
    rev = {r["relation_id"]: r for r in ver["reviews"]}
    for r in rels:
        r["spec_issues"] = spec_check(r, by_code)
        r["review"] = rev.get(r["relation_id"])
        r["status"] = status_of(r, r["review"], r["spec_issues"])
        r["origin"] = "LLM"
        r["llm_call_id"] = ext["call_id"]
    out = {"generated_at": now_kst_iso(), "model": ext["model"], "extract_call_id": ext["call_id"],
           "verify_call_id": ver["call_id"], "cost_usd": round(ext["cost_usd"] + ver["cost_usd"], 4),
           "n_products_in_prompt": len(products), "relations": rels}
    write_json(OUT / "llm_relations.json", out)
    return out


# Relations defined in the project brief (Section 5.2 examples) — the B2 "human-defined" set. Written before any
# data analysis; mapped to NH family representatives at run time.
BRIEF_RELATIONS = [
    {"relation_id": "H01", "source_product": "WTI", "target_product": "RB", "relationship_type": "SUPPLY_CHAIN",
     "economic_mechanism": "crude oil is refined into gasoline (crack spread)", "directionality": "SOURCE_TO_TARGET"},
    {"relation_id": "H02", "source_product": "WTI", "target_product": "WTI:M2", "relationship_type": "TERM_STRUCTURE",
     "economic_mechanism": "near vs next month crude (storage, carry)", "directionality": "UNDIRECTED"},
    {"relation_id": "H03", "source_product": "GOLD", "target_product": "SILVER", "relationship_type": "COMMON_EXPOSURE",
     "economic_mechanism": "precious-metal common demand", "directionality": "UNDIRECTED"},
    {"relation_id": "H04", "source_product": "SP500", "target_product": "NASDAQ100",
     "relationship_type": "COMMON_EXPOSURE", "economic_mechanism": "common US equity market exposure",
     "directionality": "UNDIRECTED"},
    {"relation_id": "H05", "source_product": "GOLD", "target_product": "ZN", "relationship_type": "MACRO_SENSITIVITY",
     "economic_mechanism": "gold and Treasury futures both respond to real-rate changes",
     "directionality": "UNDIRECTED"},
]
