"""Phase 3 — LLM factor generation (P01-style: schema + economic relations + literature, no data, no results).

The model writes each factor as a DSL expression (see factors/dsl.py), never as executable code. Prompts contain
the relation list, the data schema, the DSL grammar, existing factor expressions (for novelty) and trading
constraints (tick values, window, horizons). They never contain prices, returns, statistics or backtest output.
"""
from __future__ import annotations

import json

from futures_alpha_graph.factors import dsl
from futures_alpha_graph.graph import evidence
from futures_alpha_graph.graph.llm_relations import DATA_SCHEMA
from futures_alpha_graph.research import llm

CATEGORIES = ["RELATIVE_VALUE", "NETWORK_MOMENTUM", "CALENDAR_SPREAD", "RESIDUAL_MOMENTUM", "LEAD_LAG",
              "NOVEL_CONDITIONAL", "OTHER"]
FACTOR_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["factors"],
    "properties": {"factors": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["factor_id", "version", "factor_name", "factor_category", "economic_mechanism",
                     "source_references", "related_products", "relation_ids", "hypothesis", "mathematical_formula",
                     "required_fields", "feature_lookback", "prediction_horizon", "expected_direction",
                     "factor_calculation", "target", "proposed_entry_rule", "proposed_exit_rule",
                     "invalidation_conditions", "expected_transaction_cost_risk",
                     "novelty_against_existing_factors"],
        "properties": {
            "factor_id": {"type": "string"}, "version": {"type": "integer"},
            "factor_name": {"type": "string"},
            "factor_category": {"type": "string", "enum": CATEGORIES},
            "economic_mechanism": {"type": "string"},
            "source_references": {"type": "array", "items": {"type": "string"}},
            "related_products": {"type": "array", "items": {"type": "string"}},
            "relation_ids": {"type": "array", "items": {"type": "string"}},
            "hypothesis": {"type": "string"},
            "mathematical_formula": {"type": "string"},
            "required_fields": {"type": "array", "items": {"type": "string"}},
            "feature_lookback": {"type": "integer"},
            "prediction_horizon": {"type": "integer", "enum": [1, 3, 6, 12]},
            "expected_direction": {"type": "integer", "enum": [1, -1]},
            "factor_calculation": {"type": "string"},
            "target": {"type": "object", "additionalProperties": False,
                       "required": ["type", "product", "long_leg", "short_leg"],
                       "properties": {"type": {"type": "string", "enum": ["single", "pair"]},
                                      "product": {"type": "string"}, "long_leg": {"type": "string"},
                                      "short_leg": {"type": "string"}}},
            "proposed_entry_rule": {"type": "string"}, "proposed_exit_rule": {"type": "string"},
            "invalidation_conditions": {"type": "array", "items": {"type": "string"}},
            "expected_transaction_cost_risk": {"type": "string", "enum": ["LOW", "MEDIUM", "HIGH"]},
            "novelty_against_existing_factors": {"type": "string"},
        }}}},
}
SYSTEM = (
    "You are a quantitative researcher at a futures fund. You design investment factors from economic mechanisms "
    "and a data schema. You do not see any market data and must not guess how factors performed. Each factor must "
    "be a single expression in the provided restricted DSL, strictly causal, and its formula must implement the "
    "stated hypothesis. Avoid renaming standard factors: when a factor is close to an existing one, change the "
    "economic conditioning or variable combination, or do not propose it.")

DSL_DOC = dsl.__doc__


def generate(relations: list[dict], products: list[dict], existing: list[dict], *, n_factors: int, group: str,
             with_mechanism: bool = True, tick_info: str = "") -> dict:
    if with_mechanism:
        rel_txt = "\n".join(
            f"{r['relation_id']}: {r['source_product']} -> {r['target_product']} [{r['relationship_type']}, "
            f"{r.get('directionality')}] mechanism: {r.get('economic_mechanism', '')} | expected: "
            f"{r.get('expected_effect', '')} | unit note: {r.get('unit_note', '')} | intraday: "
            f"{r.get('intraday_relevance', '')}" for r in relations)
        rel_header = "Economic relations (LLM-extracted, status HYPOTHESIS or reviewed hypothesis):"
    else:
        rel_txt = "\n".join(f"{r['relation_id']}: {r['source_product']} <-> {r['target_product']} "
                            f"(statistically associated pair; no economic mechanism provided)" for r in relations)
        rel_header = "Product pairs selected by a purely statistical screen (no economic labels given):"
    ex_txt = "\n".join(f"- {e['factor_id']}: {e['factor_calculation']}" for e in existing)
    codes = sorted({p["code"] for p in products})
    user = f"""{rel_header}
{rel_txt}

Products you may reference (exact codes): {', '.join(codes)}
Term-structure second month series exist for: {', '.join(c for c in codes if c.endswith('_M2')) or 'none'}

{DATA_SCHEMA}

Factor DSL (the ONLY accepted form of factor_calculation):
{DSL_DOC}

Existing factors (do not duplicate; novelty is judged by structure and by correlation):
{ex_txt}

Literature (cite ids in source_references only where relevant):
{evidence.prompt_digest()}

Trading constraints: 5-minute bars, horizons 1/3/6/12 bars (5/15/30/60 min), entries only 15:00-18:00 KST, flat by
18:00 KST, positions sized in whole contracts, costs per contract side ~ commission 2.5 USD + 1 tick.
{tick_info}

Task: propose {n_factors} distinct factors grounded in the relations above. For each factor:
- target.type "single": set product to the traded code and long_leg/short_leg to "" ; "pair": set long_leg (bought
  when the factor implies a positive spread return) and short_leg, product "".
- expected_direction +1 if a high factor value predicts a positive target (or spread) return, -1 if negative.
- The engine z-scores your factor over the last 288 bars and enters when |z| exceeds a threshold; do not add your
  own thresholding unless it is part of the economic condition.
- mathematical_formula in LaTeX must describe exactly the DSL expression.
- relation_ids must list the relation(s) the factor is derived from.
- factor_id format {group}-F01, {group}-F02, ...; version 1."""
    res = llm.call_json(purpose=f"factor_generation_{group}", system=SYSTEM, user=user, schema=FACTOR_SCHEMA,
                        effort="high", max_tokens=64000)
    facs = res["data"]["factors"]
    for f in facs:
        f["origin"] = "LLM"
        f["llm_call_id"] = res["call_id"]
        f["llm_model"] = res["model"]
    return {"factors": facs, "call_id": res["call_id"], "cost_usd": res["cost_usd"], "model": res["model"]}


ALIGN_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["scores"],
    "properties": {"scores": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["factor_id", "hypothesis_vs_description", "description_vs_formula", "direction_consistent",
                     "comment"],
        "properties": {"factor_id": {"type": "string"},
                       "hypothesis_vs_description": {"type": "number"},
                       "description_vs_formula": {"type": "number"},
                       "direction_consistent": {"type": "boolean"}, "comment": {"type": "string"}}}}},
}


def alignment_review(factors: list[dict]) -> dict:
    """AlphaAgent-style alignment C = 0.5*c1(hypothesis, description) + 0.5*c2(description, formula), scored by a
    separate reviewer call that sees only the factor specs."""
    slim = [{k: f.get(k) for k in ("factor_id", "hypothesis", "economic_mechanism", "factor_calculation",
                                   "mathematical_formula", "expected_direction", "target")} for f in factors]
    user = ("Score each factor. hypothesis_vs_description in [0,1]: does the economic mechanism text support the "
            "hypothesis? description_vs_formula in [0,1]: does the DSL expression implement the described "
            "mechanism (variables, signs, horizons)? direction_consistent: does expected_direction match the "
            "hypothesis given how the formula is signed?\n\nDSL reference:\n" + DSL_DOC + "\n\nFactors:\n"
            + json.dumps(slim, ensure_ascii=False, indent=1))
    res = llm.call_json(purpose="factor_alignment_review", system=(
        "You are a strict reviewer checking that quantitative factor formulas implement their stated economic "
        "hypotheses. You do not see data or results."), user=user, schema=ALIGN_SCHEMA, effort="high",
        max_tokens=32000)
    return {"scores": res["data"]["scores"], "call_id": res["call_id"], "cost_usd": res["cost_usd"]}
