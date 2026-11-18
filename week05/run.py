"""Run the Week 05 rules around a scheduled time in Korea."""

import argparse
import asyncio
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import re
import sys
from tempfile import mkdtemp

WEEK = Path(__file__).resolve().parent
if not __package__:
    sys.path.insert(0, str(WEEK.parent))

from week05 import run_demo
from week05.backtest.costs import Costs
from week05.data.dataset import load
from week05.data.feasibility.common import DemoClient
from week05.execution.paper import PaperBroker
from week05.models import Event, Instrument, KST, instant
from week05.strategies import Parameters


def manual_event(value: str, now: datetime) -> Event:
    if re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]', value) is None:
        raise ValueError('시각을 HH:MM 형식으로 입력해 주세요. 예 14:00')
    hour, minute = map(int, value.split(':'))
    scheduled = instant(now).astimezone(KST).replace(hour=hour, minute=minute, second=0, microsecond=0)
    if now >= scheduled + timedelta(minutes=30):
        raise ValueError('지정한 시각의 진입 구간이 종료됐습니다. 오늘의 다른 시각을 지정해 주세요.')
    return Event(f'manual-{scheduled:%Y%m%d-%H%M}', 'MANUAL_TEST', scheduled,
                 None, None, None, 'OPERATOR_SCHEDULE', schedule_available_at=now)


def display_status(status, when, **fields):
    print(json.dumps({'time_kst': when.astimezone(KST).isoformat(timespec='seconds'),
                      'status': status, **fields}, ensure_ascii=False), flush=True)


async def start(event, config, args):
    event_time = event.event_time
    now = datetime.now(timezone.utc)
    start_at = event_time - timedelta(minutes=5)
    end_at = event_time + timedelta(minutes=65)
    llm_mode = getattr(args,'decision_mode','quant') == 'llm'
    if args.demo_orders:
        mode = 'LLM_DECISION_NH_DEMO' if llm_mode else 'RESEARCH_DEMO'
    else:
        mode = 'LLM_DECISION_LOCAL_PAPER' if llm_mode else 'LOCAL_PAPER'
    symbol = config['symbol']
    display_status('SCHEDULED', now, mode=mode, symbol=symbol, event_id=event.event_id,
                   reference_kst=event_time.astimezone(KST).isoformat(),
                   entry_from_kst=(event_time + timedelta(minutes=3)).astimezone(KST).isoformat(),
                   end_by_kst=end_at.astimezone(KST).isoformat())
    if now < start_at:
        await asyncio.sleep((start_at - now).total_seconds())
    now = datetime.now(timezone.utc)
    if now >= event_time + timedelta(minutes=30):
        raise RuntimeError('진입 구간이 종료되어 실행할 수 없습니다.')
    seconds = math.ceil((end_at - now).total_seconds())

    if args.demo_orders and llm_mode and getattr(args,'paper_e2e_test',False):
        args.seconds = seconds
        args.mode = 'LLM_DECISION'
        args.runtime = args.runtime / 'paper_e2e'
        state = await run_demo.run_paper_e2e(config, args, event=event, on_status=display_status)
    elif args.demo_orders and llm_mode:
        # The model's action decides real NH DEMO orders; no research-demo edge bypass.
        args.seconds = seconds
        args.mode = 'LLM_DECISION'
        args.runtime = args.runtime / 'llm_demo'
        state = await run_demo.run_llm_demo(config, args, event=event, on_status=display_status,
                                            exploration_approval=getattr(args, 'research_exploration_approval', None))
    elif args.demo_orders:
        args.seconds = seconds
        args.mode = 'QUANT_BASELINE'
        args.runtime = args.runtime / 'research_demo'
        state = await run_demo.run_research_demo(config, args, event=event, on_status=display_status)
    else:
        paper_root = args.runtime / 'paper'
        paper_root.mkdir(parents=True, exist_ok=True)
        args.runtime = Path(mkdtemp(prefix=f'{event_time.astimezone(KST):%Y%m%d-%H%M}-', dir=paper_root))
        instrument = Instrument(symbol=symbol, expiry=config['expiry_date'])
        commission = getattr(args,'commission_per_side',None)
        if commission is None:
            commission = config['commission_per_side_usd']
        costs = Costs(1.0 if commission is None else commission, 2, 1)
        display_status('PAPER_ASSUMPTIONS', now, bar_timestamp='NH 분봉 시각을 봉 시작으로 해석',
                       commission_per_side_usd=costs.commission_per_side, fill='MARKETABLE_LIMIT',
                       journal=str(args.runtime / 'orders.sqlite'))
        client = DemoClient(args.runtime, budget=200)
        auth = await asyncio.to_thread(client.authenticate)
        if auth != 'PASS':
            raise RuntimeError(f'NH 모의 API 인증 실패 ({auth}). week05/.env를 확인해 주세요.')
        seconds = max(1, math.ceil((end_at - datetime.now(timezone.utc)).total_seconds()))
        llm = run_demo.DecisionEngine(run_demo.ConfiguredProvider()) if llm_mode else None
        state = await run_demo.run_session(event, PaperBroker(client), instrument, costs, seconds,
                                           args.runtime / 'orders.sqlite', labels_verified=True,
                                           paper=True, on_status=display_status, llm=llm,
                                           history_stats=run_demo.load_train_stats() if llm_mode else None,
                                           strategy_params=getattr(args,'strategy_params',None),
                                           carry_pre_close=getattr(args,'carry_pre_close',False))
    display_status('SESSION_FINISHED', datetime.now(timezone.utc), mode=mode,
                   entries_today=state['entries_today'], position=state['position'],
                   order_pending=bool(state['pending']), pnl_today_usd=round(state['day_pnl'], 4),
                   journal=str(args.runtime / 'orders.sqlite'))


def main(argv=None):
    parser = argparse.ArgumentParser(description='지정한 한국시간을 기준으로 Week05 규칙매매를 실행합니다.')
    parser.add_argument('--event-time', '--time', metavar='HH:MM', help='오늘의 테스트 기준 시각 (한국시간)')
    parser.add_argument('--demo-orders', action='store_true', help='NH 해외 모의계좌에서 연구용 1계약 규칙매매')
    parser.add_argument('--config', type=Path, default=WEEK / 'config/demo.example.json')
    parser.add_argument('--data', type=Path, default=WEEK / 'results/market_sample.json')
    parser.add_argument('--event-id', default='consumerpriceinflationukoctober2026')
    parser.add_argument('--runtime', type=Path, default=WEEK / 'runtime')
    parser.add_argument('--z-threshold', type=float, default=1.5, help='초기 3분 반응의 절대 Z-score 진입 임계값')
    parser.add_argument('--holding-minutes', type=int, choices=(5,15,30), default=15, help='최대 보유 분')
    parser.add_argument('--reversal-fraction', type=float, default=.5, help='반전 확인에 필요한 되돌림 비율')
    parser.add_argument('--stop-vol-multiplier', type=float, default=1.5, help='사전 변동성 기준 손절 거리 배수')
    parser.add_argument('--carry-pre-close', action='store_true', help='발표 전 결측 분을 과거 마지막 종가로 보완')
    parser.add_argument('--commission-per-side', type=float, help='연구용 편도 수수료 USD 가정, 기본 1달러')
    parser.add_argument('--paper-e2e-test', action='store_true',
                        help='기술 검증 전용 PAPER_E2E_TEST: 수익성 게이트만 분리, 실제 LLM(Codex CLI)이 NH 모의주문 결정, 1계약 1회')
    parser.add_argument('--decision-mode', choices=('quant','llm'), default='quant',
                        help='quant: 기존 규칙 주문(LLM 호출 0). llm: LLM 결정이 주문·보류·청산을 직접 결정')
    parser.add_argument('--research-exploration-approval', type=Path, default=None,
                        help='수익성 미입증(edge UNVALIDATED) 상태의 LLM 탐색적 모의주문 승인 파일. '
                             '--demo-orders --decision-mode llm 과 함께만 유효, 1계약·1회 진입, 안전성 검증 기록 필수')
    args = parser.parse_args(argv)
    try:
        if not math.isfinite(args.z_threshold):
            raise ValueError('Z-score 임계값은 유한한 양수여야 합니다.')
        if not math.isfinite(args.stop_vol_multiplier) or args.stop_vol_multiplier<=0:
            raise ValueError('손절 거리 배수는 유한한 양수여야 합니다.')
        if args.commission_per_side is not None and (not math.isfinite(args.commission_per_side) or args.commission_per_side<0):
            raise ValueError('수수료 가정은 0 이상의 유한한 값이어야 합니다.')
        args.strategy_params=Parameters(z_threshold=args.z_threshold,holding_minutes=args.holding_minutes,
                                        reversal_fraction=args.reversal_fraction,
                                        stop_vol_multiplier=args.stop_vol_multiplier)
        config = json.loads(args.config.read_text(encoding='utf-8-sig'))
        now = datetime.now(timezone.utc)
        if args.paper_e2e_test and not (args.demo_orders and args.decision_mode == 'llm'):
            raise ValueError('--paper-e2e-test는 --demo-orders --decision-mode llm과 함께만 사용합니다')
        if args.paper_e2e_test:
            reasons = run_demo.research_admission(config)
            if reasons:
                raise ValueError('PAPER_E2E 차단 (' + ', '.join(reasons) + ')')
        elif args.research_exploration_approval is not None and not (args.demo_orders and args.decision_mode == 'llm'):
            raise ValueError('--research-exploration-approval 는 --demo-orders --decision-mode llm 과 함께만 사용할 수 있습니다.')
        if args.paper_e2e_test:
            pass  # user-approved 2026-11-18 PAPER_E2E_TEST: research DEMO admission checked above
        elif args.research_exploration_approval is not None:
            reasons, _ = run_demo.exploration_admission(config, args.research_exploration_approval, now)
            if reasons:
                raise ValueError('LLM 탐색적 모의주문 차단 - 승인·안전성 조건 미충족 (' + ', '.join(reasons) + ')')
        elif args.demo_orders and args.decision_mode == 'llm':
            reasons = run_demo.llm_demo_admission(config)
            if reasons:
                raise ValueError('LLM 모의주문 차단 - NH 전송 전 게이트 미충족 (' + ', '.join(reasons) + ')')
        elif args.demo_orders:
            reasons = run_demo.research_admission(config)
            if reasons:
                raise ValueError('NH 연구 모의계좌 설정을 확인하세요 (' + ', '.join(reasons) + ')')
        if args.decision_mode == 'llm' and not args.paper_e2e_test:
            run_demo.ConfiguredProvider()  # fail fast: model and credential must be configured
        if args.event_time is not None:
            event = manual_event(args.event_time, now)
        else:
            _, _, events = load(args.data)
            event = next((item for item in events if item.event_id == args.event_id), None)
            if event is None:
                raise ValueError('지정한 경제지표 발표를 찾을 수 없습니다.')
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    try:
        asyncio.run(start(event, config, args))
    except KeyboardInterrupt:
        raise SystemExit('실행을 중단했습니다.') from None
    except (RuntimeError,ValueError) as exc:
        raise SystemExit(str(exc)) from None


if __name__ == '__main__':
    main()
