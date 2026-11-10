from dataclasses import replace
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
import json
import sys
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from opportunity.execution_commands import check_account, execution_demo, trade_demo, _SharedSession
from opportunity.models import KST
from opportunity.nh_websocket import DemoSessionProvider
from opportunity.synthetic import demo_config


class ExecutionCommandTests(unittest.TestCase):
    def temp(self):
        base = Path(__file__).resolve().parents[1]/'results'
        base.mkdir(exist_ok=True)
        tmp = TemporaryDirectory(prefix='execution_commands_', dir=base)
        self.addCleanup(tmp.cleanup)
        return Path(tmp.name)

    def test_rehearsal_closes_pair_without_network_or_llm(self):
        base = self.temp()
        with patch('urllib.request.OpenerDirector.open', side_effect=AssertionError('network forbidden')):
            path, result = execution_demo(SimpleNamespace(output=None), base)
        self.assertTrue(result['success'])
        self.assertEqual(result['orders_sent'], 0)
        self.assertEqual(result['llm_calls'], 0)
        self.assertEqual(result['simulated_orders'], 4)
        self.assertTrue(result['execution']['flat_verified'])
        self.assertTrue((path/'summary.json').is_file())

    def test_account_check_is_read_only_and_saves_redacted_failure(self):
        base = self.temp()
        cfg = base/'config.json'
        cfg.write_text(json.dumps(demo_config().to_dict()), encoding='utf-8')
        args = SimpleNamespace(config=str(cfg), output=None, env_file=None, timeout=10)
        with patch('opportunity.demo_broker.DemoPairBroker') as klass:
            klass.return_value.account_preflight.side_effect = RuntimeError('SECRET_SHOULD_NOT_APPEAR')
            klass.return_value.failure_report.return_value = {
                'error_type': 'RuntimeError', 'reason': 'unexpected_error',
                'authentication_succeeded': False, 'account_queries_succeeded': False,
                'failed_stage': 'access_token', 'stages': [], 'last_request': {},
                'requests_attempted': 0, 'orders_sent': 0, 'cancels_sent': 0}
            directory, report = check_account(args, base)
        self.assertFalse(klass.call_args.kwargs['orders_enabled'])
        self.assertFalse(report['success'])
        klass.return_value.failure_report.assert_called_once()
        self.assertEqual(report['failed_stage'], 'access_token')
        self.assertNotIn('SECRET_SHOULD_NOT_APPEAR', (directory/'report.json').read_text(encoding='utf-8'))

    def test_account_check_saves_stage_and_error_code_using_real_failure_report(self):
        from opportunity.demo_broker import DemoPairBroker
        base = self.temp()
        cfg = base/'config.json'
        cfg.write_text(json.dumps(demo_config().to_dict()), encoding='utf-8')
        args = SimpleNamespace(config=str(cfg), output=None, env_file=None, timeout=10)
        def transport(path, payload, authorization):
            return 403, {'errorCode': 'EAU001', 'message': 'PRIVATE_BODY_TOKEN', 'acct_no': '123456789012'}
        broker = DemoPairBroker(credentials={'NH_ENV': 'DEMO', 'NH_ACCESS_TOKEN': 'PRIVATE_AUTH_TOKEN'},
                                transport=transport, min_request_interval=0,
                                clock=lambda: datetime(2026, 11, 9, 14, 0, tzinfo=KST))
        with patch('opportunity.demo_broker.DemoPairBroker', return_value=broker), \
             patch('urllib.request.OpenerDirector.open', side_effect=AssertionError('network forbidden')):
            directory, report = check_account(args, base)
        self.assertFalse(report['success'])
        self.assertTrue(report['token_obtained'])
        self.assertFalse(report['authentication_succeeded'])
        self.assertEqual(report['failed_stage'], 'open-interest')
        self.assertEqual(report['last_request']['http_status'], 403)
        self.assertEqual(report['last_request']['codes'], {'errorCode': 'EAU001'})
        saved = (directory/'report.json').read_text(encoding='utf-8')
        for secret in ('PRIVATE_BODY_TOKEN', 'PRIVATE_AUTH_TOKEN', '123456789012'):
            self.assertNotIn(secret, saved)
        self.assertEqual(json.loads(saved)['orders_sent'], 0)

    def test_app_token_account_check_never_issues_token_or_writes_credentials(self):
        from opportunity.demo_broker import DemoPairBroker
        base = self.temp()
        cfg = base / 'config.json'
        market = demo_config()
        market = replace(market, naver=replace(market.stock, symbol='A116B000'),
                         index=replace(market.index, symbol='A056B000'))
        cfg.write_text(json.dumps(market.to_dict()), encoding='utf-8')
        args = SimpleNamespace(config=str(cfg), output=None, env_file=None, timeout=10, use_app_token=True)
        credentials = {'NH_ENV': 'DEMO', 'NH_APP_KEY': 'FAKE_APP_KEY', 'NH_APP_SECRET': 'FAKE_SECRET'}
        app_auth = {'source': 'app_cache', 'token_obtained': True, 'key_pair_matches_configuration': True}
        for rejected in (False, True):
            with self.subTest(rejected=rejected):
                calls = []
                def transport(path, payload, authorization):
                    name = path.rsplit('/', 1)[-1]
                    calls.append(name)
                    self.assertEqual(authorization, 'Bearer FAKE_APP_CACHED_TOKEN')
                    if rejected:
                        return 401, {'errorCode': 'EGW023', 'errorMessage': 'Invalid token'}
                    if name in ('open-interest', 'order-history'):
                        return 200, {'nrec': '0', 'Occurs1': [], 'nxt_key': ''}
                    if name == 'price':
                        return 200, {'sym_exch': payload['sym'], 'last_pric': '1000'}
                    if name == 'orderable-quantity':
                        return 200, {'ord_psb_qty': '1'}
                    if name == 'deposit':
                        return 200, {'ord_psb_tot_amt': '10000000'}
                    raise AssertionError('추가 API 호출 금지')
                def make_broker(**kwargs):
                    return DemoPairBroker(**kwargs, transport=transport, min_request_interval=0,
                                          clock=lambda: datetime(2026, 11, 9, 14, 0, tzinfo=KST))
                with patch('opportunity.environment.load_live_environment', return_value=credentials), \
                     patch('opportunity.app_token.load_app_token', return_value=('FAKE_APP_CACHED_TOKEN', app_auth)), \
                     patch('opportunity.demo_broker.DemoPairBroker', side_effect=make_broker), \
                     patch('urllib.request.OpenerDirector.open', side_effect=AssertionError('외부 연결 금지')):
                    directory, report = check_account(args, base)
                self.assertEqual(report['success'], not rejected)
                self.assertEqual(report['authentication_succeeded'], not rejected)
                self.assertTrue(report['token_obtained'])
                self.assertEqual(report['authentication']['source'], 'app_cache')
                self.assertEqual(report['orders_sent'], 0)
                self.assertEqual(report['cancels_sent'], 0)
                self.assertEqual(report['llm_calls'], 0)
                self.assertNotIn('NH_ACCESS_TOKEN', credentials)
                self.assertNotIn('token', calls)
                self.assertFalse(any(name in {'order', 'cancel'} for name in calls))
                saved = (directory/'report.json').read_text(encoding='utf-8')
                for secret in ('FAKE_APP_CACHED_TOKEN', 'FAKE_APP_KEY', 'FAKE_SECRET'):
                    self.assertNotIn(secret, saved)
                if not rejected:
                    self.assertEqual(report['order_history_count'], 0)

    def test_missing_explicit_order_flags_never_constructs_broker(self):
        for order, quant in ((False, False), (False, True), (True, False)):
            with patch('opportunity.demo_broker.DemoPairBroker') as klass:
                with self.assertRaises(ValueError):
                    trade_demo(SimpleNamespace(demo_orders=order, quant_only=quant), self.temp())
                klass.assert_not_called()

    def test_shared_ws_rest_session_issues_only_one_token(self):
        calls = []
        def transport(method, path, body=None, token=None):
            calls.append(path)
            return {'access_token': 'test-token', 'expires_in': 3600} if 'token' in path else {'access_key': 'test-ws-key'}
        provider = _SharedSession(DemoSessionProvider(environ={'NH_ENV':'DEMO','NH_APP_KEY':'fake','NH_APP_SECRET':'fake'}, transport=transport))
        threads = [threading.Thread(target=provider.get_access_token) for _ in range(8)]
        for thread in threads: thread.start()
        for thread in threads: thread.join(2)
        provider()
        self.assertEqual(calls.count('/auth-service/v1/token'), 1)

    def test_warmup_exception_releases_executor_and_uses_persistent_journal(self):
        base = self.temp()
        cfg = demo_config()
        cfg = replace(cfg, naver=replace(cfg.stock, symbol='A116B000', expiry_date='2026-11-12'),
                      index=replace(cfg.index, symbol='A056B000', expiry_date='2026-11-12'))
        config_path = base/'config.json'
        config_path.write_text(json.dumps(cfg.to_dict()), encoding='utf-8')
        args = SimpleNamespace(config=str(config_path), output=None, env_file=None, demo_orders=True,
                               quant_only=True, duration=60, warmup=True, history_reference=None)
        class Date:
            @staticmethod
            def now(tz): return datetime(2026,11,9,10,0,tzinfo=KST)
        with patch('opportunity.execution_commands.datetime', Date), \
             patch('opportunity.environment.load_live_environment', return_value={'NH_ENV':'DEMO'}), \
             patch('opportunity.demo_broker.DemoPairBroker') as broker, \
             patch('opportunity.execution.PairExecutor') as executor, \
             patch('opportunity.execution_runtime.TradeCoordinator') as runtime, \
             patch('opportunity.bootstrap.warmup_live', side_effect=RuntimeError('warmup failed')):
            broker.return_value.orders_sent = 0
            executor.return_value.summary.return_value = {'phase':'IDLE','recovery_required':False}
            runtime.return_value.join.return_value = True
            _, report = trade_demo(args, base)
        executor.return_value.close.assert_called_once()
        runtime.return_value.start.assert_not_called()
        self.assertEqual(executor.call_args.args[2], base/'results'/'domestic_demo_execution_state.jsonl')
        self.assertIn('session_provider', broker.call_args.kwargs)
        self.assertIsNotNone(report['error'])


if __name__ == '__main__':
    unittest.main()
