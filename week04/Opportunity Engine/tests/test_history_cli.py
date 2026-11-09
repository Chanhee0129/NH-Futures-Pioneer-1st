"""과거 자료 점검이 웹소켓 연결·수신 대기 없이 끝나는지 검증한다."""
from contextlib import redirect_stdout
from dataclasses import replace
from datetime import datetime
import io
import json
from pathlib import Path
from types import SimpleNamespace
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import run
from opportunity.models import KST
from tests.helpers import config, history


class HistoryCheckTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.config = config()
        self.config_path = self.base / 'config.json'
        self.config_path.write_text(json.dumps(self.config.to_dict()), encoding='utf-8')
        today = datetime(2026, 11, 9, 12, 0, tzinfo=KST)
        self.now = today
        offset = today.replace(hour=9, minute=1) - history()[0].naver.bar_end
        self.rows = [replace(row, observed_at=row.observed_at + offset,
                             naver=replace(row.naver, bar_end=row.naver.bar_end + offset),
                             index=replace(row.index, bar_end=row.index.bar_end + offset)) for row in history()]
        self.reference_path = self.base / 'reference.jsonl'
        self.reference_path.write_text(''.join(json.dumps(replace(row, data_kind='live_market',
                                               source='NH_DOMESTIC_DEMO_WS').to_dict()) + '\n'
                                               for row in self.rows), encoding='utf-8')
        self.args = SimpleNamespace(config=str(self.config_path), env_file=None,
                                    history_reference=str(self.reference_path), output=str(self.base/'output'))

    def test_check_history_uses_token_without_websocket_key_or_event_loop(self):
        calls = []
        class Provider:
            def __init__(self, **kwargs):
                pass
            def get_access_token(self):
                calls.append('token')
                return 'private-test-token'
            def __call__(self):
                raise AssertionError('웹소켓 접속키를 발급하면 안 됩니다.')
        def prepare(cfg, token, refs, *, now, clock):
            calls.append('chart')
            return [replace(row, data_kind='recorded_market', source='NH_DOMESTIC_DEMO_REST',
                            observed_at=now) for row in self.rows], {
                'status': 'ready', 'sufficient_samples': True, 'requests': 2, 'time_label': 'start',
                'return_samples': len(self.rows)-1, 'required_return_samples': cfg.beta_window}
        from opportunity.bootstrap import warmup_live
        def fixed_warmup(*args, **kwargs):
            return warmup_live(*args, **kwargs, clock=lambda: self.now)
        with patch('opportunity.environment.load_live_environment', return_value={'NH_ENV': 'DEMO'}), \
             patch('opportunity.nh_websocket.DemoSessionProvider', Provider), \
             patch('opportunity.nh_websocket.NHWebSocketClient', side_effect=AssertionError('웹소켓 생성 금지')), \
             patch('opportunity.history.prepare_history', prepare), \
             patch('opportunity.bootstrap.warmup_live', fixed_warmup), \
             patch('asyncio.run', side_effect=AssertionError('수신 대기 금지')):
            directory, result = run.execute_check_history(self.args)
        self.assertEqual(calls, ['token', 'chart'])
        self.assertTrue(result['history_loaded'])
        self.assertTrue(result['calibration_ready'])
        self.assertFalse(result['websocket_connection_tested'])
        self.assertEqual(result['orders_sent'], 0)
        self.assertEqual(result['counts']['observations'], 0)
        self.assertNotIn('private-test-token', json.dumps(result))
        self.assertTrue((directory/'history_check_summary.json').exists())

    def test_partial_history_is_not_reported_as_beta_ready(self):
        result = run.history_check_summary({
            'history_loaded': True,
            'history': {'status': 'partial', 'reason': 'insufficient_history_samples',
                        'return_samples': 8, 'required_return_samples': 60, 'sufficient_samples': False},
            'seed': {'bars': 9, 'calibration': {'ready': False, 'samples': 8}}})
        self.assertTrue(result['history_loaded'])
        self.assertFalse(result['calibration_ready'])
        self.assertFalse(result['sufficient_samples'])
        self.assertEqual(result['reason'], 'insufficient_history_samples')

    def test_cli_reference_option_does_not_require_live_warmup_flag(self):
        summary = {'history_loaded': False, 'sufficient_samples': False, 'reason': 'insufficient_reference_overlap'}
        with patch.object(run, 'execute_check_history', return_value=(self.base, summary)), redirect_stdout(io.StringIO()) as output:
            code = run.main(['check-history', '--config', str(self.config_path),
                             '--history-reference', str(self.reference_path)])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(output.getvalue())['reason'], 'insufficient_reference_overlap')

    def test_http_status_and_safe_server_code_are_visible_in_summary(self):
        result = run.history_check_summary({
            'history_loaded': False, 'reason': 'history_http_error',
            'history': {'status': 'failed', 'http_status': 401,
                        'api_error_codes': {'errorCode': 'EGW036'}}})
        self.assertEqual(result['http_status'], 401)
        self.assertEqual(result['api_error_codes'], {'errorCode': 'EGW036'})


if __name__ == '__main__':
    unittest.main()
