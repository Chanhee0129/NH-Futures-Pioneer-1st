"""계좌 연결 점검, 합성 리허설, 명시적 국내 모의 1회 거래 실행."""
from datetime import datetime
import json
import sys
from pathlib import Path
from uuid import uuid4
import threading

from .models import EngineConfig, KST
from .io import read_json


class _SharedSession:
    """웹소켓과 계좌 작업자가 토큰을 중복 발급하지 않도록 인증 캐시를 공유한다."""
    def __init__(self, provider):
        self.provider, self.environ = provider, provider.environ
        self.lock = threading.RLock()

    def get_access_token(self, **kwargs):
        with self.lock:
            return self.provider.get_access_token(**kwargs)

    def __call__(self):
        with self.lock:
            return self.provider()


def _directory(base, output, mode):
    stamp = datetime.now(KST).strftime('%Y%m%d_%H%M%S')
    path = Path(output) if output else Path(base)/'results'/f'{mode}_{stamp}_{uuid4().hex[:6]}'
    path.mkdir(parents=True, exist_ok=False)
    return path


def _write(path, value):
    with path.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, allow_nan=False, indent=2)
        stream.write('\n')


def check_account(args, base):
    from .demo_broker import DemoPairBroker
    config = EngineConfig.from_dict(read_json(args.config))
    app_authentication = None
    if getattr(args, 'use_app_token', False):
        from .app_token import load_app_token
        from .environment import load_live_environment
        credentials = load_live_environment(Path(base).parent / '.env', env_file=args.env_file)
        token, app_authentication = load_app_token(credentials)
        # 파일이나 프로세스 환경을 변경하지 않고 이 검사 인스턴스에만 적용한다.
        credentials = {**credentials, 'NH_ACCESS_TOKEN': token}
        broker = DemoPairBroker(credentials=credentials, timeout=args.timeout, orders_enabled=False)
    else:
        broker = DemoPairBroker(env_file=args.env_file, timeout=args.timeout, orders_enabled=False)
    directory = _directory(base, args.output, 'domestic_demo_account_check')
    try:
        report = broker.account_preflight([{'symbol': config.stock.symbol}, {'symbol': config.index.symbol}])
        report['success'] = bool(report.get('authentication_succeeded') and report.get('account_queries_succeeded'))
    except Exception as exc:
        broker.probe_failed_authorization()
        report = {'success': False, **broker.failure_report(exc),
                  'notice': '계좌 연결 검사를 완료하지 못했습니다. 인증값과 응답 원문은 저장하지 않습니다.'}
    if app_authentication is not None:
        report['authentication'] = app_authentication
    else:
        metadata = getattr(broker.provider, 'authentication_metadata', None)
        if isinstance(metadata, dict):
            report['authentication'] = metadata
    report.update(mode='domestic_demo_account_check', llm_calls=0,
                  fee_sources=[config.stock.fee_source, config.index.fee_source],
                  estimated_fees_not_account_verified=True)
    _write(directory/'report.json', report)
    return directory, report


def execution_demo(args, base):
    from .execution import PairExecutor
    from .execution_rehearsal import RehearsalBroker
    from .synthetic import demo_config, demo_snapshots
    from .engine import OpportunityEngine
    config = demo_config()
    directory = _directory(base, args.output, 'synthetic_execution_rehearsal')
    engine, broker = OpportunityEngine(config), RehearsalBroker()
    rows = demo_snapshots()
    clock = [rows[0].observed_at]
    executor = PairExecutor(config, broker, directory/'execution.jsonl', now=lambda: clock[0],
                            lock_path=directory/'rehearsal.lock')
    attempted = False
    try:
        for row in rows:
            clock[0] = row.observed_at
            broker.set_snapshot(row)
            result = engine.update(row)
            if not attempted and result.get('status') == 'candidate':
                candidate = result['candidate']
                _write(directory/'candidate.synthetic.json', candidate)
                executor.enter(candidate, now=row.observed_at)
                engine.set_position_active(True, row.observed_at)
                attempted = True
            if attempted:
                for _ in range(3):
                    executor.step(row, now=row.observed_at)
                if executor.summary()['phase'] in {'CLOSED', 'RECOVERY_REQUIRED'}:
                    break
        if executor.summary()['phase'] not in {'CLOSED', 'RECOVERY_REQUIRED', 'IDLE'}:
            executor.force_exit('rehearsal_finished', now=clock[0])
            for _ in range(8):
                executor.step(broker.snapshot, now=clock[0])
        details = executor.summary()
        report = {'mode': 'synthetic_execution_rehearsal', 'success': details['phase'] == 'CLOSED',
                  'execution_mode': 'synthetic', 'orders_sent': 0, 'llm_calls': 0,
                  'simulated_orders': broker.orders_sent, 'execution': details,
                  'notice': '합성 시세·합성 체결 결과입니다. NH 모의계좌 거래나 전략 수익률이 아닙니다.'}
        _write(directory/'summary.json', report)
    finally:
        executor.close()
    return directory, report


def trade_demo(args, base):
    import asyncio
    from .calibration import validate_daily_calibration
    from .demo_broker import DemoPairBroker
    from .execution import PairExecutor
    from .execution_runtime import TradeCoordinator
    from .environment import load_live_environment
    from .io import RunRecorder
    from .streaming import StreamOpportunity
    from .nh_websocket import DemoSessionProvider, NHWebSocketClient

    if not args.demo_orders or not args.quant_only:
        raise ValueError('trade-demo에는 --demo-orders --quant-only가 모두 필요합니다.')
    if not 0 < args.duration <= 23400:
        raise ValueError('실행 시간은 0초 초과 23400초 이하입니다.')
    config = EngineConfig.from_dict(read_json(args.config))
    now = datetime.now(KST)
    if config.beta_calibration is not None:
        validate_daily_calibration(config.beta_calibration, config, now)
    for instrument in (config.stock, config.index):
        if (instrument.symbol.startswith('SYN_') or 'REQUIRED' in instrument.symbol or
                instrument.multiplier is None or instrument.expiry_date is None or
                instrument.expiry_date <= now.date().isoformat()):
            raise ValueError('현재 거래 가능한 두 실제 종목 설정이 필요합니다.')
        if instrument.fee_per_contract is None and instrument.fee_rate is None:
            raise ValueError('비용 추정에 사용할 수수료 설정이 필요합니다.')
    if now.weekday() >= 5 or now.strftime('%H:%M') >= config.entry_cutoff:
        raise ValueError('신규 진입 마감 이후에는 trade-demo를 시작하지 않습니다. live로 관측할 수 있습니다.')
    credentials = load_live_environment(Path(base).parent/'.env', env_file=args.env_file)
    provider = _SharedSession(DemoSessionProvider(environ=credentials))
    client = NHWebSocketClient([config.stock.symbol, config.index.symbol], session_provider=provider)
    recorder = RunRecorder(args.output, Path(base), 'domestic_demo_quant_execution', config.to_dict())
    # 계좌조회·주문은 전용 작업자에서 수행하며 시세 수신 스레드를 막지 않는다.
    broker = DemoPairBroker(session_provider=provider, orders_enabled=True,
                            max_order_quantity=max(config.stock.max_contracts, config.index.max_contracts))
    executor = coordinator = None
    error = None
    joined = True
    started = False
    try:
        # 결과 폴더가 달라져도 미종결 주문 기록을 이어 읽어 재진입을 차단한다.
        state_path = Path(base)/'results'/'domestic_demo_execution_state.jsonl'
        executor = PairExecutor(config, broker, state_path)
        if executor.summary().get('recovery_required'):
            raise RuntimeError('이전 미종결 거래 기록을 먼저 확인해야 합니다.')
        # run.py를 가져오지 않아 명령행 코드와 순환 참조를 만들지 않는다.
        def emit(event):
            if event.get('type') == 'snapshot':
                recorder.emit('observations', event['snapshot'])
            elif event.get('type') == 'engine':
                result = dict(event['result'])
                recorder.emit('events', result)
                if result.get('status') == 'candidate':
                    recorder.emit('candidates', result['candidate'])
            elif event.get('type') == 'ws_message':
                recorder.emit('ws_messages', {'received_at': event['received_at'], 'message': event['message']})
            else:
                recorder.emit('events', event)
            if coordinator:
                coordinator.capture(event)
        stream = StreamOpportunity(config, emit)
        coordinator = TradeCoordinator(config, stream.engine, executor, recorder=recorder)
        if args.warmup:
            from .bootstrap import warmup_live
            warmup_live(config, provider, stream, recorder, base, reference_path=args.history_reference)
        coordinator.start()
        started = True
        print('국내 모의계좌 · LLM 미사용 · 최대 한 페어 진입 · 시세 수신 시작', file=sys.stderr, flush=True)
        def drain():
            for event in coordinator.drain():
                if event.get('status') in {'state_changed', 'entry_blocked', 'execution_candidate_queued',
                                            'execution_candidate_blocked', 'execution_worker_failed'}:
                    print(json.dumps({key: event[key] for key in ('status', 'phase', 'reason') if key in event},
                                     ensure_ascii=False), file=sys.stderr, flush=True)
        def on_message(message, at):
            stream.feed(message, at)
            drain()
        def on_idle(at):
            stream.advance(at)
            drain()
        def on_disconnect(at, reason):
            stream.reset(at, 'feed_disconnected')
            coordinator.invalidate_feed('feed_disconnected')
            drain()
        asyncio.run(client.run(on_message, on_disconnect, duration=args.duration, on_idle=on_idle))
    except KeyboardInterrupt:
        error = '사용자 종료 요청'
    except Exception as exc:
        error = type(exc).__name__ + ': 거래 실행을 완료하지 못했습니다.'
    finally:
        if coordinator:
            coordinator.request_stop('run_finished')
            joined = coordinator.join(timeout=60)
            coordinator.drain()
        details = coordinator.summary() if started else (executor.summary() if executor else {})
        if executor and not started:
            executor.close()
        broker_orders = getattr(broker, 'orders_sent', 0)
        execution = {'execution_mode': 'domestic_demo', 'orders_sent': broker_orders,
                     'llm_calls': 0, 'strategy_mode': 'quant_only', 'worker_joined': joined,
                     'execution': details, 'recovery_required': not joined or details.get('recovery_required', False),
                     'fees_estimated': True,
                     'execution_journal': str(Path(base)/'results'/'domestic_demo_execution_state.jsonl'),
                     'notice': '국내 모의계좌 퀀트 단독 실행. 체결·청산 확인은 execution 기록으로 판정합니다.'}
        report = recorder.finish(error=error, execution=execution)
    return recorder.directory, report
