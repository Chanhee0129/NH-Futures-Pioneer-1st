"""Export reviewed, credential-free decision examples from local runtime logs."""
import json
from pathlib import Path
from .decision_logger import DecisionLogger


def export(root=Path(__file__).resolve().parents[1]/'data'/'week04_decision',
           destination=Path(__file__).resolve().parent/'examples'/'validated_decisions.json'):
    examples = {}
    for index in sorted(root.rglob('index.sqlite')):
        log = DecisionLogger(index.parent)
        try:
            provider_results = log.store.records('w4_provider_status')
            completed = any(r['payload']['status'] == 'completed' for r in provider_results)
            requests = log.store.records('w4_model_request')
            model = requests[-1]['payload']['model_version'] if requests else 'mock:deterministic-v1'
            for row in log.store.records('w4_evaluation'):
                value = row['payload']
                decision = value.get('decision')
                if decision:
                    label = ('configured_model_' if completed else 'mock_') + decision['action'].lower()
                    examples[label] = {'input_classification': 'SYNTHETIC_TEST_ONLY',
                        'model_requested': model, 'decision': decision,
                        'guard_at_response': value['guard'], 'orders_sent': 0,
                        'disclaimer': 'Synthetic fixture, not actual NAVER Q3 earnings or a verified trading opportunity.'}
        finally:
            log.close()
    destination.write_text(json.dumps(examples, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print(json.dumps({'exported': sorted(examples), 'path': str(destination)}, ensure_ascii=False))


if __name__ == '__main__':
    export()
