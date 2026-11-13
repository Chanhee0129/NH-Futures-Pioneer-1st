"""Constrain generated evidence IDs to supplied IDs; still validate responses in code."""
from copy import deepcopy
from datetime import datetime


def bind_evidence_ids(output_model, evidence_ids, *, as_of=None):
    allowed = sorted(set(evidence_ids))
    if as_of is not None:
        from week04.trading.llm_decision.decision_logger import instant
        if isinstance(as_of, datetime):
            if as_of.tzinfo is None or as_of.utcoffset() is None:
                raise ValueError('Output as_of binding requires an aware timestamp')
            expected_as_of = as_of.isoformat()
        else:
            expected_as_of = instant(as_of).isoformat()
    else:
        expected_as_of = None

    class EvidenceBoundOutput(output_model):
        @classmethod
        def model_json_schema(cls, **kwargs):
            schema = deepcopy(output_model.model_json_schema(**kwargs))
            def visit(node):
                if isinstance(node, dict):
                    for name, prop in node.get('properties', {}).items():
                        if name in {'evidence_id', 'source_id'}:
                            if allowed:
                                prop['enum'] = allowed
                        elif (name.endswith('evidence_ids') or name == 'market_observation_ids') and prop.get('type') == 'array':
                            if allowed:
                                prop['items']['enum'] = allowed
                            else:
                                prop['maxItems'] = 0
                    for value in node.values():
                        visit(value)
                elif isinstance(node, list):
                    for value in node:
                        visit(value)
            visit(schema)
            if expected_as_of is not None and 'as_of' in schema.get('properties', {}):
                schema['properties']['as_of']['enum'] = [expected_as_of]
            return schema
    return EvidenceBoundOutput
