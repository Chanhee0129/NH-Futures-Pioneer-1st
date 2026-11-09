"""Constrain generated evidence IDs to supplied IDs; still validate responses in code."""
from copy import deepcopy


def bind_evidence_ids(output_model, evidence_ids):
    allowed = sorted(set(evidence_ids))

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
            return schema
    return EvidenceBoundOutput
