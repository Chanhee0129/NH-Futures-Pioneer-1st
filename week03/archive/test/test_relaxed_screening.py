"""완화 정책의 경계와 기존 엄격 정책·캐시 호환성을 외부 호출 없이 확인한다."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest

from week03.src.llm import relationship_screening as screening
from week03.src.llm.local_cache import LocalAnnotationStore
from week03.src.research import semantic_screening as runner

ROOT = Path(__file__).resolve().parents[1]
AT = datetime(2026, 11, 3, 18, tzinfo=timezone.utc)


def relative_allow(payload, policy):
    value = screening.abstain(payload, policy['model'], 'Synthetic relative-judgment test only.')
    value.update(semantic_decision='ALLOW', economic_plausibility='UNCERTAIN',
                 transmission_direction=payload['proposed_direction'], horizon_assessment='NOT_ESTABLISHED')
    for name in ('H_PLUS', 'H_MINUS'):
        value['hypotheses'][name]['assessment'] = 'POSSIBLE'
    return value


class Client:
    provider = 'ollama_local'
    inference_kind = 'MOCK'

    def __init__(self, factory=relative_allow, error=None):
        self.factory, self.error, self.calls = factory, error, 0

    def infer(self, payload, policy):
        self.calls += 1
        if self.error:
            raise self.error
        return {'text': json.dumps(self.factory(payload, policy)), 'tool_calls': 0,
                'model_digest': policy['model_digest'], 'runtime_version': 'OFFLINE_TEST',
                'usage': {'input_tokens': 0, 'output_tokens': 0},
                'cost_usd': 0, 'cost_status': 'SYNTHETIC_TEST_ONLY'}


class RelaxedScreeningTests(unittest.TestCase):
    def setUp(self):
        test_root = ROOT / 'runtime' / 'relaxed_policy_tests'
        test_root.resolve().relative_to(ROOT.resolve())
        test_root.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=test_root)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.strict = screening.load_policy(ROOT / 'config/peco_risk_manager.yaml', enable=True)
        self.relaxed = screening.load_policy(ROOT / 'config/peco_risk_manager_relaxed.yaml', enable=True)
        for policy in (self.strict, self.relaxed):
            policy['cache_path'] = str(self.root / 'shared.sqlite')
        market = json.loads((ROOT / 'config/peco_screening_market.json').read_text(encoding='utf-8'))
        self.items = screening.prepare(market, 60, authored_at=AT - timedelta(minutes=10), trade_directions=True)

    def validate(self, value, item=None, policy=None):
        policy = policy or self.relaxed
        return screening.validate_response(value, (item or self.items[0])['payload'],
                                           policy['_schema'], policy['model'],
                                           decision_policy=policy['decision_policy'])

    def test_relative_judgment_allowed_but_strict_policy_rejects_it(self):
        for item in self.items:
            with self.subTest(direction=item['payload']['candidate_direction']):
                value = relative_allow(item['payload'], self.relaxed)
                self.assertEqual(self.validate(value, item)['semantic_decision'], 'ALLOW')
                with self.assertRaises(ValueError):
                    self.validate(value, item, self.strict)

    def test_incompatibility_and_unsupported_proposed_path_still_block_allow(self):
        original = relative_allow(self.items[0]['payload'], self.relaxed)
        variants = [deepcopy(original) for _ in range(4)]
        variants[0]['horizon_assessment'] = 'INCOMPATIBLE'
        variants[1]['economic_plausibility'] = 'IMPLAUSIBLE'
        variants[2]['hypotheses']['H_PLUS']['assessment'] = 'UNSUPPORTED'
        variants[3]['transmission_direction'] = 'NEGATIVE'
        for value in variants:
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    self.validate(value)

    def test_model_relationship_horizon_and_extra_order_fields_remain_checked(self):
        for key, value in [('model', 'other-model'), ('relationship_id', 'other-relation'),
                           ('horizon_minutes', 120), ('quantity', 1)]:
            response = relative_allow(self.items[0]['payload'], self.relaxed)
            response[key] = value
            with self.subTest(key=key):
                with self.assertRaises(ValueError):
                    self.validate(response)

    def test_voluntary_abstain_is_preserved(self):
        value = screening.abstain(self.items[0]['payload'], self.relaxed['model'], 'No relative preference in this synthetic test.')
        self.assertEqual(self.validate(value)['semantic_decision'], 'ABSTAIN')

    def test_veto_requires_a_stated_reason_and_does_not_reverse_a_trade(self):
        value = relative_allow(self.items[0]['payload'], self.relaxed)
        value.update(semantic_decision='VETO', transmission_direction='NEGATIVE')
        self.assertEqual(self.validate(value)['semantic_decision'], 'VETO')
        value['hypotheses']['H_MINUS']['assessment'] = 'UNSUPPORTED'
        with self.assertRaises(ValueError):
            self.validate(value)

    def test_transport_error_stays_error_and_freezes_as_incomplete(self):
        rows = screening.evaluate_repeats(self.items[0], self.relaxed,
                    LocalAnnotationStore(self.relaxed['cache_path']),
                    client=Client(error=TimeoutError()), clock=lambda: AT)
        frozen = screening.freeze(self.items[0], rows, self.relaxed, clock=lambda: AT)
        self.assertEqual(rows[0]['record']['status'], 'ERROR')
        self.assertEqual(frozen['semantic_decision'], 'ABSTAIN')
        self.assertEqual(frozen['consistency_status'], 'INCOMPLETE')

    def test_strict_and_relaxed_caches_are_separate_and_relaxed_cache_is_valid(self):
        store = LocalAnnotationStore(self.relaxed['cache_path'])
        strict_client = Client(factory=lambda payload, policy: screening.abstain(payload, policy['model'], 'Synthetic strict test.'))
        relaxed_client = Client()
        screening.evaluate_repeats(self.items[0], self.strict, store, client=strict_client, clock=lambda: AT)
        first = screening.evaluate_repeats(self.items[0], self.relaxed, store, client=relaxed_client, clock=lambda: AT)
        second = screening.evaluate_repeats(self.items[0], self.relaxed, store, client=relaxed_client, clock=lambda: AT + timedelta(minutes=1))
        self.assertEqual((strict_client.calls, relaxed_client.calls), (1, 1))
        self.assertEqual(first[0]['record']['response']['semantic_decision'], 'ALLOW')
        self.assertTrue(second[0]['cache_hit'])
        self.assertFalse(second[0]['inference_attempted'])
        self.assertEqual(first[0]['record'], second[0]['record'])

    def test_frozen_relaxed_result_is_reused_without_new_calls(self):
        path = self.root / 'relationships.json'
        path.write_text(json.dumps({'relationships': self.items, 'horizon_source': 'SYNTHETIC_TEST'}), encoding='utf-8')
        output = self.root / 'screened'
        client = Client()
        first = runner.screen(path, output, self.relaxed, client=client, clock=lambda: AT)
        second = runner.screen(path, output, self.relaxed, client=client, clock=lambda: AT)
        self.assertEqual(client.calls, 2)
        self.assertEqual(second['status'], 'FROZEN_REUSED')
        self.assertEqual(second['new_inference_calls'], 0)
        self.assertEqual(first['summary'], second['summary'])
        self.assertEqual(first['summary']['frozen_relationships'][0]['policy'], self.relaxed['decision_policy'])
        with self.assertRaisesRegex(ValueError, 'frozen_run_changed'):
            runner.screen(path, output, self.strict, client=client, clock=lambda: AT)

    def test_model_options_and_context_budget_match_the_intended_comparison(self):
        for key in ('model', 'model_digest', 'temperature', 'seed', 'num_ctx', 'num_predict', 'think', 'repeat_count'):
            self.assertEqual(self.strict[key], self.relaxed[key])
        for item in self.items:
            size = len((self.relaxed['_prompt_file'] + 'INPUT:\n' + json.dumps(item['payload'], ensure_ascii=False)
                        + json.dumps(self.relaxed['_schema'], ensure_ascii=False)).encode()) + 512 + self.relaxed['num_predict']
            self.assertLessEqual(size, self.relaxed['num_ctx'])


if __name__ == '__main__':
    unittest.main()
