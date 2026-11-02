"""Grounded, as-of semantic decisions with auditable caches; no order authority."""
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from jsonschema import Draft202012Validator
from ..common import digest, iso, stamp, write_json
from ..data.political_events import evidence_asof
from ..strategy.hypotheses import HYPOTHESES
from .schemas import SCHEMA
from .prompts import SYSTEM
from .base import DisabledProvider

INJECTION = re.compile(r"ignore.{0,40}(instructions|previous)|system\s*prompt|developer\s*message|"
                       r"override.{0,30}(risk|policy)|send.{0,20}(api.?key|secret)|"
                       r"<\s*/?\s*(system|assistant|tool)", re.I | re.S)
SECRET = re.compile(r"(?i)(api[_ -]?key|authorization|account[_ -]?(?:id|number)|password|secret)\s*[:=]\s*\S+|sk-[A-Za-z0-9_-]{10,}")


def sanitized(text):
    return SECRET.sub("[REDACTED]", str(text))[:16000]


def context_for(candidate, config, documents, at):
    if stamp(candidate["decision_timestamp"])>stamp(at):
        raise ValueError("future_political_candidate")
    for role in ("senate","house"):
        feature=candidate.get(role)
        if feature and not stamp(feature["observed_at"])<=stamp(feature["received_at"])<=stamp(candidate["decision_timestamp"]):
            raise ValueError("future_or_reversed_candidate_feature")
    accepted, rejected = evidence_asof(documents, at, config["llm"]["max_document_age_seconds"])
    selections = config.get("_political_selections", {})
    roles = ("senate", "house") if candidate.get("house") else ("senate",)
    definitions = [{k:sanitized(selections[r][k]) for k in
                    ("market_id", "question", "resolution_criteria", "selection_hash")}
                   for r in roles if r in selections]
    docs = [{k:sanitized(d[k]) for k in ("id", "text", "source", "published_at", "received_at")}
            for d in accepted]
    evidence_text = json.dumps([definitions, docs])
    if INJECTION.search(evidence_text):
        raise ValueError("untrusted_text_instruction_detected")
    return {"hypothesis_id":candidate["hypothesis_id"], "hypotheses":HYPOTHESES,
            "direction_considered":"LONG" if candidate["direction"] == 1 else "SHORT",
            "market_ids":[d["market_id"] for d in definitions], "market_definitions":definitions,
            "evidence_cutoff_at":iso(at), "evaluation_requested_at":iso(at),
            "probability_change":{"senate":candidate["senate"], "house":candidate.get("house")},
            "prior_research":"No verified incremental predictive relationship has been established.",
            "documents":docs, "rejected_documents":rejected}


def validate_response(value, context, completed_at):
    Draft202012Validator(SCHEMA).validate(value)
    for key in ("hypothesis_id", "direction_considered", "market_ids", "evidence_cutoff_at"):
        if value[key] != context[key]:
            raise ValueError("llm_context_mismatch:"+key)
    if not stamp(context["evidence_cutoff_at"]) <= stamp(value["evaluated_at"]) <= stamp(completed_at):
        raise ValueError("llm_evaluation_time_invalid")
    ids = {d["id"] for d in context["documents"]}
    cited = set(value["supporting_evidence_ids"]+value["contradicting_evidence_ids"])
    if not cited <= ids:
        raise ValueError("llm_unknown_evidence_id")
    if value["decision"] == "ALLOW" and (not value["supporting_evidence_ids"] or not value["counter_hypothesis"].strip()
                                        or not value["mechanism_steps"]):
        raise ValueError("llm_allow_requires_grounding_and_counter_hypothesis")
    return value


class SemanticValidator:
    def __init__(self, config, provider=None, *, cache=None, clock=None):
        self.config, self.provider = config, provider or DisabledProvider()
        self.cache = Path(cache) if cache else None
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.memory = {}
        if self.cache:
            self.cache.mkdir(parents=True, exist_ok=True)

    def evaluate(self, candidate, documents, *, at=None):
        at = stamp(at or self.clock())
        context = None
        try:
            if candidate["direction"] not in (-1, 1):
                raise ValueError("no_political_candidate")
            if not self.config["llm"]["enabled"]:
                raise ValueError("llm_disabled")
            context = context_for(candidate, self.config, documents, at)
            if not context["documents"]:
                raise ValueError("no_asof_evidence")
            # Re-evaluate on a new political episode or new evidence/definitions.
            key = digest({"signal":candidate["signal_id"], "policy":digest(self.config),
                          "documents":context["documents"], "definitions":context["market_definitions"],
                          "provider":self.provider.name, "model":self.provider.model,
                          "prompt":SYSTEM, "version":self.config["llm"]["prompt_version"]})
            path = self.cache/(key+".json") if self.cache else None
            prior = self.memory.get(key) or (json.loads(path.read_text(encoding="utf-8")) if path and path.exists() else None)
            if prior and judgment_reason(prior, candidate, self.config, at, require_allow=False) is None:
                return {**prior, "cache_hit":True}
            result = None
            attempts = 0
            for attempt in range(min(2, max(0, self.config["llm"].get("retries", 0)))+1):
                attempts += 1
                try:
                    result = self.provider.complete(context, SCHEMA)
                    break
                except (RuntimeError, TimeoutError):
                    if attempt == min(2, max(0, self.config["llm"].get("retries", 0))):
                        raise
            completed = self.clock()
            value = validate_response(json.loads(result["content"]), context, completed)
            usage = result.get("usage", {})
            rates = self.config["llm"]
            cost = None
            if all(rates.get(k) is not None for k in ("input_usd_per_million", "output_usd_per_million")):
                cost = (usage.get("prompt_tokens",0)*rates["input_usd_per_million"]+
                        usage.get("completion_tokens",0)*rates["output_usd_per_million"])/1e6
            record = {"response":value, "status":"VALID", "signal_id":candidate["signal_id"],
                      "policy_hash":digest(self.config), "prompt_hash":digest([SYSTEM,SCHEMA,rates["prompt_version"]]),
                      "context":context, "context_hash":digest(context), "completed_at":iso(completed),
                      "provider":self.provider.name, "model_requested":self.provider.model,
                      "model_returned":result["model"], "usage":usage, "cost_usd":cost,
                      "cost_status":"KNOWN" if cost is not None else "UNKNOWN_PROVIDER_RATE",
                      "attempts":attempts, "data_kind":candidate["data_kind"], "cache_hit":False}
            record["record_id"] = digest(record)
            self.memory[key] = record
            if path:
                write_json(path, record)
            return record
        except Exception as exc:
            # Never persist raw provider exception bodies or secrets.
            reason = str(exc) if isinstance(exc, (ValueError, RuntimeError)) else type(exc).__name__
            record = {"status":"INVALID", "reason":sanitized(reason), "response":{"decision":"ABSTAIN"},
                      "signal_id":candidate.get("signal_id"), "completed_at":iso(self.clock()),
                      "provider":self.provider.name, "context":context}
            record["record_id"] = digest(record)
            return record


def judgment_reason(record, candidate, config, at, *, require_allow=True):
    if not config["llm"]["enabled"]:
        return "llm_disabled"
    if not record or record.get("status") != "VALID":
        return "llm_missing_or_invalid"
    check = {k:v for k,v in record.items() if k not in ("record_id", "cache_hit")}
    original = {**check, "cache_hit":False}
    if digest(original) != record.get("record_id"):
        return "llm_record_hash_mismatch"
    if record["signal_id"] != candidate["signal_id"] or record["policy_hash"] != digest(config):
        return "llm_candidate_or_policy_mismatch"
    expected_direction="LONG" if candidate["direction"]==1 else "SHORT"
    if record["response"]["direction_considered"]!=expected_direction or record["response"]["hypothesis_id"]!=candidate["hypothesis_id"]:
        return "llm_direction_or_hypothesis_mismatch"
    age = (stamp(at)-stamp(record["completed_at"])).total_seconds()
    if age < 0 or age > config["llm"]["ttl_seconds"]:
        return "llm_future_or_expired"
    try:
        validate_response(record["response"], record["context"], record["completed_at"])
    except Exception:
        return "llm_schema_or_grounding_invalid"
    if config["mode"] == "BROKER_DEMO" and record["provider"] in ("mock", "disabled"):
        return "mock_llm_cannot_authorize_broker_order"
    if require_allow and record["response"]["decision"] != "ALLOW":
        return "llm_"+record["response"]["decision"].lower()
    return None
