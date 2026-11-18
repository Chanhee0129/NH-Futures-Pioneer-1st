"""AlphaTrend-inspired, narrowly-scoped LLM proposal generator.

Actual model calls require explicit opt-in (--provider). No fake LLM runs and
no unrestricted model-generated executable code. Only audited parameter JSON.
"""
from __future__ import annotations
from dataclasses import asdict
from datetime import datetime,timezone
import hashlib
import json
import os
from pathlib import Path
from .core import Proposal

SYSTEM = """You are an independent quant-research hypothesis generator, NOT a live trader.
Only study London 08:00 equity-market open and MGC gold futures microstructure.
The real market effect is unproven. State falsifiable directional mechanisms, and
propose parameterized variants of two pre-implemented strategy templates only:
opening_breakout, failed_breakout_fade. Do not claim an edge or guarantee profit.
You MUST NOT use future validation/test results, assume unusual execution fills,
or invent prices/news. Use only training-only context provided.
Return a JSON object {\"proposals\":[...]} with 2 to 4 distinct proposals.
Every item must have exactly the fields strategy,break_ticks,reentry_ticks,
volume_ratio_min,stop_atr_multiplier,reward_risk,holding_minutes,
macro_policy,hypothesis,falsifier. Follow parameter ranges in the provided spec.
"""

PARAMETERS = {
    "strategy":["opening_breakout","failed_breakout_fade"],
    "break_ticks":[1,8],"reentry_ticks":[1,5],"volume_ratio_min":[0,3],
    "stop_atr_multiplier":[0.5,4],"reward_risk":[0.5,4],
    "holding_minutes":[5,10,15,30],"macro_policy":["exclude","include","only"]
}
ALLOWED=set(PARAMETERS)|{"hypothesis","falsifier"}

PROPOSAL_JSON_SCHEMA = {
    "type":"object","additionalProperties":False,
    "properties":{"proposals":{"type":"array","minItems":1,"maxItems":4,"items":{
        "type":"object","additionalProperties":False,
        "properties":{
            "strategy":{"type":"string","enum":["opening_breakout","failed_breakout_fade"]},
            "break_ticks":{"type":"integer"},"reentry_ticks":{"type":"integer"},
            "volume_ratio_min":{"type":"number"},"stop_atr_multiplier":{"type":"number"},
            "reward_risk":{"type":"number"},"holding_minutes":{"type":"integer","enum":[5,10,15,30]},
            "macro_policy":{"type":"string","enum":["exclude","include","only"]},
            "hypothesis":{"type":"string"},"falsifier":{"type":"string"}},
        "required":sorted(ALLOWED)}}},"required":["proposals"]}


def strict_json(value):
    def no_duplicate(pairs):
        d={}
        for k,v in pairs:
            if k in d:raise ValueError("DUPLICATE_JSON_KEY")
            d[k]=v
        return d
    def no_nonfinite(x):raise ValueError("NONFINITE_JSON_VALUE")
    return json.loads(value,object_pairs_hook=no_duplicate,parse_constant=no_nonfinite)


def decode_proposals(raw):
    doc=strict_json(raw) if isinstance(raw,str) else raw
    if not isinstance(doc,dict) or set(doc)!={"proposals"}:raise ValueError("INVALID_PROPOSALS_RESPONSE")
    proposals=doc["proposals"]
    if not isinstance(proposals,list) or not 1<=len(proposals)<=4:raise ValueError("INVALID_PROPOSAL_COUNT")
    result=[];ids=set()
    for item in proposals:
        if not isinstance(item,dict) or set(item)!=ALLOWED:raise ValueError("INVALID_PROPOSAL_FIELDS")
        p=Proposal(**item)
        if p.id() in ids:raise ValueError("DUPLICATE_PROPOSAL")
        ids.add(p.id());result.append(p)
    return result


def preregistered():
    """Auditable comparators. NEVER label these as LLM-generated."""
    return [
        Proposal("opening_breakout",break_ticks=2,volume_ratio_min=1.0,
                 stop_atr_multiplier=1.25,reward_risk=1.5,holding_minutes=15,
                 hypothesis="London participation increase may continue a confirmed opening breakout",
                 falsifier="Fails after costs or on unaffected non-news days"),
        Proposal("opening_breakout",break_ticks=3,volume_ratio_min=1.5,
                 stop_atr_multiplier=1.5,reward_risk=2,holding_minutes=10,
                 hypothesis="Strong participation might make the first price discovery move persist",
                 falsifier="Stronger volume does not improve next-bar returns"),
        Proposal("failed_breakout_fade",break_ticks=2,reentry_ticks=1,volume_ratio_min=0.0,
                 stop_atr_multiplier=1,reward_risk=1.5,holding_minutes=15,
                 hypothesis="False initial breakout may revert once opening imbalances clear",
                 falsifier="Return inside range does not forecast future reversal"),
        Proposal("failed_breakout_fade",break_ticks=3,reentry_ticks=2,volume_ratio_min=0.5,
                 stop_atr_multiplier=1.5,reward_risk=1.2,holding_minutes=30,
                 hypothesis="Only larger false breakouts may be profitable after spread",
                 falsifier="Longer holding time erodes risk-adjusted net return"),
    ]


def call_model(provider,train_info,run_no,model=None):
    """Use existing repository model transports; never place orders or run code."""
    packet={"research_topic":"European Open MGC, 08:00 Europe/London",
            "parameters":PARAMETERS,"training_only_summary":train_info,
            "run_index":run_no,"do_not_use_test_or_validation":True}
    prompt=json.dumps(packet,ensure_ascii=False,allow_nan=False,sort_keys=True)
    if provider=="openai":
        model=model or os.environ.get("OPENAI_MODEL")
        key=os.environ.get("OPENAI_API_KEY")
        if not model or not key:raise ValueError("OPENAI_CREDENTIAL_OR_MODEL_MISSING")
        from riskcollector.llm import call_openai
        status,body=call_openai({"model":model,"store":False,"max_output_tokens":2000,
            "input":[{"role":"system","content":SYSTEM},{"role":"user","content":prompt}],
            "text":{"format":{"type":"json_schema","name":"european_open_proposals",
                              "strict":True,"schema":PROPOSAL_JSON_SCHEMA}}},key,timeout=60)
        if status!=200 or body.get('status')!='completed':raise ValueError("OPENAI_MODEL_CALL_FAILED")
        result=''.join(p.get('text','') for item in body.get('output',[]) for p in item.get('content',[]) if p.get('type')=='output_text')
        usage=body.get("usage",{})
    elif provider=="anthropic":
        model=model or os.environ.get("ANTHROPIC_MODEL")
        key=os.environ.get("ANTHROPIC_API_KEY")
        if not model or not key:raise ValueError("ANTHROPIC_CREDENTIAL_OR_MODEL_MISSING")
        from week04.llm_decision.anthropic_provider import call_anthropic,response_text,wire_schema
        status,body=call_anthropic({"model":model,"max_tokens":2200,"system":SYSTEM,
             "messages":[{"role":"user","content":prompt}],
             "output_config":{"format":{"type":"json_schema",
                                         "schema":wire_schema(PROPOSAL_JSON_SCHEMA)}}},key,timeout=60)
        if status!=200:raise ValueError("ANTHROPIC_MODEL_CALL_FAILED")
        result=response_text(status,body)
        usage=body.get('usage',{})
    else:raise ValueError("UNSUPPORTED_PROVIDER")
    proposals=decode_proposals(result)
    audit={"timestamp":datetime.now(timezone.utc).isoformat(),"provider":provider,"model":model,
           "request_sha256":hashlib.sha256(prompt.encode()).hexdigest(),
           "response_sha256":hashlib.sha256(result.encode()).hexdigest(),
           "usage":usage,"proposals":[asdict(p) for p in proposals],"run_index":run_no}
    return proposals,audit
