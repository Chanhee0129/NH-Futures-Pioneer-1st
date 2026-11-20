"""저장된 NH 모의계좌 응답만 읽어 CPI 거래를 분석한다. API 및 주문 호출은 없다."""
import csv
from datetime import datetime, timedelta
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from week05_old.data.dataset import load
from week05_old.execution.feed import MarketFeed
from week05_old.features import reaction
from week05_old.models import KST, gbp_instrument, instant
from week05_old.strategies import Parameters, candidates


def write_csv(path, rows):
    if not rows:
        return
    with path.open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def draw_prices(output, observed, event, fills):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    import matplotlib.dates as dates
    from matplotlib import font_manager
    font = Path('C:/Windows/Fonts/malgun.ttf')
    if font.exists():
        font_manager.fontManager.addfont(str(font))
        plt.rcParams['font.family'] = font_manager.FontProperties(fname=font).get_name()
    plt.rcParams['axes.unicode_minus'] = False
    start = event.event_time - timedelta(minutes=15)
    end = event.event_time + timedelta(minutes=32)
    times = [start + timedelta(minutes=i) for i in range(int((end-start).total_seconds()/60)+1)]
    # A bar's close is placed at its end, never at its start. Missing minutes remain blank.
    closes = {bar.end: bar.close for bar in observed.values()}
    fig, ax = plt.subplots(figsize=(12, 5.7))
    ax.plot(times, [closes.get(t, float('nan')) for t in times], color='#315A83', linewidth=1.6,
            label='실제 확보한 1분봉 종가 (봉 종료시각)')
    ax.axvline(event.event_time, color='#60656C', linestyle='--', linewidth=1.1, label='CPI 발표 16:00')
    ax.axvspan(event.event_time, event.event_time+timedelta(minutes=3), color='#DAE7F1', alpha=.7)
    last_end = max(bar.end for bar in observed.values())
    ax.axvspan(last_end, end, color='#F1F1F1', alpha=.8, label='이후 분봉 미수집: 시세 경로 표시 안 함')
    for i, fill in enumerate(fills):
        when, price = instant(fill['time_kst']), float(fill['price'])
        trade = i//2 + 1
        entry = i%2 == 0
        color = '#A84C4C' if entry else '#2C7B68'
        ax.scatter(when, price, color=color, marker='v' if entry else 'X', s=80, zorder=5)
        text = f"{trade}차 {'매도' if entry else '청산'} {fill['time_kst'][11:19]}\n{price:.4f}"
        offset = (0, -43) if entry else (0, 21)
        ax.annotate(text, (when, price), xytext=offset, textcoords='offset points',
                    ha='center', fontsize=9, color=color)
    ax.set_xlim(start, end)
    ax.xaxis.set_major_formatter(dates.DateFormatter('%H:%M', tz=KST))
    ax.xaxis.set_major_locator(dates.MinuteLocator(byminute=range(0,60,5)))
    ax.set_ylabel('GBP/USD 선물 가격')
    ax.set_xlabel('한국시간 · 선은 확보된 종가만, 표식은 실제 체결만 표시')
    ax.set_title('영국 CPI 이후 6BZ26 모의매매: 수동 청산 1회와 자동 손절 1회', loc='left', pad=15)
    ax.grid(axis='y', alpha=.2)
    ax.spines[['top', 'right']].set_visible(False)
    ax.margins(y=.3)
    ax.legend(loc='upper left', fontsize=9, frameon=False)
    fig.tight_layout()
    fig.savefig(output/'price_and_fills.png', dpi=180)
    plt.close(fig)


def main():
    runtime = ROOT / 'week05_old/runtime/cpi_6B_20261118_1600/research_demo'
    output = ROOT / 'week05_old/results/cpi_20261118_live'
    output.mkdir(parents=True, exist_ok=True)
    probe_path = runtime / 'nh_api_probe.json'
    calls = json.loads(probe_path.read_text(encoding='utf-8'))['calls']
    db_path = runtime / 'orders.sqlite'
    with sqlite3.connect(db_path.resolve().as_uri() + '?mode=ro', uri=True, timeout=3) as db:
        state = json.loads(db.execute('SELECT payload FROM state WHERE id=1').fetchone()[0])
        audit = [(seq, kind, json.loads(payload)) for seq, kind, payload in
                 db.execute('SELECT seq,kind,payload FROM audit ORDER BY seq')]
    symbol = '6BZ26'
    histories = [call for call in calls if call.get('path', '').endswith('order-history')]
    account_call = next(call for call in reversed(calls) if call.get('path', '').endswith('open-interest'))
    rows = histories[-1].get('response', {}).get('Occurs1', [])
    fills = []
    for row in rows:
        if row.get('occurs1_sym') != symbol:
            continue
        quantity = int(Decimal(row.get('occurs1_exec_qty', '0')))
        if not quantity:
            continue
        time = datetime.strptime(row['occurs1_exec_tm'], '%Y%m%d%H%M%S').replace(tzinfo=KST)
        fills.append({'time_kst': time.isoformat(), 'symbol': symbol,
                      'side': 'BUY' if row['occurs1_trd_tp'] == '1' else 'SELL',
                      'quantity': quantity, 'price': str(Decimal(row['occurs1_ord_avg_pric'])),
                      'status': row['occurs1_ord_sts'],
                      'remaining': int(Decimal(row['occurs1_ord_rem_qty']))})
    fills.sort(key=lambda row: row['time_kst'])
    if len(fills) != 4 or any(row['quantity'] != 1 or row['remaining'] != 0 for row in fills):
        raise ValueError('현재 분석은 실측된 1계약 체결 4건을 대상으로 하므로 주문 내역을 다시 확인해야 합니다.')
    trades = []
    for index in range(0, len(fills), 2):
        entry, exit = fills[index:index + 2]
        if entry['side'] != 'SELL' or exit['side'] != 'BUY':
            raise ValueError('매도 진입과 매수 청산의 체결 순서가 예상과 다릅니다.')
        gross = (Decimal(entry['price']) - Decimal(exit['price'])) * Decimal(62500)
        seconds = int((instant(exit['time_kst']) - instant(entry['time_kst'])).total_seconds())
        trades.append({'trade': index // 2 + 1, 'symbol': symbol, 'direction': 'SHORT', 'quantity': 1,
                       'entry_kst': entry['time_kst'], 'exit_kst': exit['time_kst'],
                       'entry_price': entry['price'], 'exit_price': exit['price'],
                       'holding_seconds': seconds, 'gross_ticks': str(gross / Decimal('6.25')),
                       'gross_usd': str(gross), 'assumed_fee_usd': '2.00',
                       'net_with_assumed_fee_usd': str(gross - Decimal(2)),
                       'exit_reason': 'MANUAL_AFTER_RESPONSE_MISCLASSIFICATION' if index == 0 else 'STOP_EXIT',
                       'included_in_bot_pnl': index != 0})

    _, _, events = load(ROOT / 'week05_old/results/market_sample.json')
    event = next(e for e in events if e.event_id == 'consumerpriceinflationukoctober2026')
    instrument = gbp_instrument(symbol, '2026-12-14')
    computations, observed = [], {}
    stream_started = False
    for call in calls:
        if call.get('label') == 'auth':
            stream_started = False
        if call.get('label') == 'runtime_ws_key':
            stream_started = True
        if not call.get('path', '').endswith('chart-minute') or call.get('request', {}).get('sym') != symbol:
            continue
        if call.get('http_status') != 200:
            continue

        class StoredResponse:
            def query(self, *_):
                return call['response'], call

        received = instant(call['received_at'])
        bars = MarketFeed(StoredResponse(), symbol).bars(received, True)
        for bar in bars:
            observed[bar.start] = bar
        if not stream_started or not event.event_time + timedelta(minutes=3) <= received <= event.event_time + timedelta(minutes=30):
            continue
        try:
            feature = reaction(bars, event, symbol, received, carry_pre_close=True)
            signals, status = candidates(feature, event, instrument, Parameters())
            computations.append({'observed_at_kst': received.astimezone(KST).isoformat(),
                                 'status_recomputed': status, 'z': feature.z,
                                 'sigma_1m': feature.sigma_1m, 'impulse_return': feature.impulse,
                                 'pre_price': feature.pre_price, 'pre_high': feature.pre_high,
                                 'pre_low': feature.pre_low, 'initial_high': feature.impulse_high,
                                 'initial_low': feature.impulse_low, 'current_close': feature.current,
                                 'previous_close': feature.previous,
                                 'strategy': signals[0].strategy if signals else '',
                                 'side': signals[0].side if signals else '',
                                 'stop_ticks': signals[0].stop_ticks if signals else '',
                                 'target_ticks': signals[0].target_ticks if signals else ''})
        except ValueError:
            continue
    counts = {}
    for _, kind, _ in audit:
        counts[kind] = counts.get(kind, 0) + 1
    gross = sum(Decimal(row['gross_usd']) for row in trades)
    summary = {'as_of_kst': datetime.now(KST).isoformat(timespec='seconds'),
               'event_kst': event.event_time.astimezone(KST).isoformat(),
               'symbol': symbol, 'round_trips': len(trades), 'filled_orders': len(fills),
               'gross_usd': str(gross), 'actual_commission_usd': None,
               'assumed_commission_per_side_usd': '1.00',
               'net_with_assumed_fee_usd': str(gross - Decimal(2 * len(trades))),
               'bot_recorded_net_usd': round(state['day_pnl'], 2),
               'bot_position': state['position'], 'bot_pending': bool(state['pending']),
               'bot_blocked': state['blocked'],
               'latest_account_response_kst': instant(account_call['received_at']).astimezone(KST).isoformat(),
               'latest_account_symbol_rows': sum(row.get('occurs1_sym') == symbol for row in
                                                  account_call.get('response', {}).get('Occurs1', [])),
               'independent_macro_events': 1, 'uninterrupted_automated_round_trips': 1,
               'last_actual_minute_bar_kst': max(observed).astimezone(KST).isoformat(),
               'audit_counts': counts,
               'source': {'probe': str(probe_path.relative_to(ROOT)),
                          'probe_sha256': hashlib.sha256(probe_path.read_bytes()).hexdigest(),
                          'journal': str(db_path.relative_to(ROOT))},
               'notes': ['첫 거래는 응답 오분류 후 수동 청산이므로 순수 자동 전략 성과와 구분한다.',
                         '실제 체결가에 반영된 스프레드·슬리피지를 손익에서 다시 차감하지 않는다.']}
    write_csv(output / 'fills.csv', fills)
    write_csv(output / 'trades.csv', trades)
    write_csv(output / 'signal_reconstruction.csv', computations)
    (output / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    draw_prices(output, observed, event, fills)
    initial = computations[0] if computations else None
    table = '\n'.join(f"| {t['trade']} | {t['entry_kst'][11:19]} | {t['exit_kst'][11:19]} | {t['entry_price']} | {t['exit_price']} | {t['holding_seconds']//60}분 {t['holding_seconds']%60}초 | {Decimal(t['gross_usd']):+.2f} | {Decimal(t['net_with_assumed_fee_usd']):+.2f} | {'수동' if t['trade']==1 else '자동 손절'} |" for t in trades)
    report = f'''# 2026년 11월 18일 영국 CPI 모의매매 결과

분석 시점은 {summary['as_of_kst']}이다. 저장된 NH 주문·체결 응답과 SQLite 원장을 읽어 대조했으며, 추가 API 호출이나 주문은 하지 않았다. 프로그램 종료 전 중간 집계이지만 최신 계좌 응답과 원장에 보유·미체결이 없고 신규 진입 시간은 16:30에 종료됐다.

## 실제 체결 결과

상품은 표준 파운드 선물 2026년 12월물 6BZ26, 각 1계약이다. 계약 승수는 62,500 GBP, 틱 크기는 0.0001, 틱가치는 6.25 USD다. 모든 시각은 한국시간이며 체결시각은 NH 응답의 실제 체결시각이다.

| 거래 | 진입 시각 | 청산 시각 | 매도 진입가 | 매수 청산가 | 보유 시간 | 수수료 전 USD | 편도 1달러 가정 USD | 청산 |
|---|---|---|---:|---:|---|---:|---:|---|
{table}
| 합계 | | | | | | {gross:+.2f} | {gross-Decimal(4):+.2f} | |

수수료 전 합계는 **{gross:.2f}달러**다. 실제 수수료 자료는 없으므로 순손익은 확정하지 않았다. 편도 수수료 1달러를 적용한 가정 순손익은 **{gross-Decimal(4):.2f}달러**다. 실제 체결가에 포함된 스프레드·슬리피지는 다시 차감하지 않았다.

봇의 `day_pnl`은 **{state['day_pnl']:.2f}달러**이며 두 번째 거래만 포함한다. 첫 거래는 실제 체결됐지만 프로그램이 거절로 기록해 원장에 진입이 남지 않았고 사용자가 수동 청산했다. 따라서 봇 집계만 전체 계좌 성과로 제시하면 안 된다.

## 신호와 청산 규칙

발표 전 30분의 1분 로그수익률 표준편차를 계산하고, 최초 3분 로그수익률을 `표준편차 × √3`으로 나눈 Z점수를 사용했다. Z 임계값은 1.5다. 발표 전 누락 분은 이전 실제 종가를 유지하는 계산 옵션을 사용했으며 발표 후 누락 분은 채우지 않았다. 이 처리는 실측 봉과 별개인 계산 가정이다. 분봉 시각은 기존 실행과 동일하게 봉 시작시각으로 해석했다.

두 진입은 모두 하락 추세 지속(continuation SHORT) 신호였다. 첫 거래는 발표 후 13분 40초, 두 번째는 23분 7초 뒤 체결됐다. 초기 반응을 곧바로 거래한 결과와 구분해야 한다. 두 신호의 손절 거리는 3틱, 익절 거리는 6틱이었다. 두 번째 거래의 손절 기준 1.3182에서 실제 청산됐고, 시간 청산 예정 시각보다 먼저 종료됐다.

{'초기 관측의 재계산 Z점수는 '+format(initial['z'],'.4f')+', 최초 3분 로그수익률은 '+format(initial['impulse_return']*100,'.4f')+'%다. 원래 API 응답 수신시각을 기준으로 재계산했으며 미래 봉을 사용하지 않았다.' if initial else '초기 지표 재계산 자료가 충분하지 않아 별도 수치를 제시하지 않았다.'}

이 Z점수는 최초 3분 반응에 대해 한 번 정한 값이며 후속 진입마다 최근 3분 강도를 새로 측정한 값은 아니다. 최초 3분 고저 범위는 19틱이었고 손절 거리는 발표 전 변동성을 기준으로 산출된 3틱이었다. 두 수치의 측정 구간이 다르므로 단순 비율로 적정 손절 폭을 결정하지 않는다.

분 단위 계산값은 `signal_reconstruction.csv`에 보관했다. 이 파일은 저장된 분봉을 이용한 재계산 결과이며 실제 주문 가능 여부·체결 결과를 대신하지 않는다. 신호 계산에 사용한 분봉 종료시각과 주문 체결시각은 다르다.

![확보된 분봉과 실제 체결](price_and_fills.png)

그래프는 실제 확보한 분봉 종가를 봉 종료시각에 표시한다. 회색 구간은 분봉 미수집 구간이며 선을 만들어 연결하지 않았다. 해당 구간의 청산 표식은 실제 NH 체결 응답에 근거한다.

## 실행 경로와 오류

- 비용 대비 목표 폭 필터에 의한 진입 차단은 {counts.get('TARGET_BELOW_COST_BUFFER',0)}회였다. 이후 `--rules-only`로 비용·스프레드·금액·횟수 진입 필터를 건너뛰었다. 서로 다른 실행 설정을 하나의 고정 전략 성과로 취급하지 않는다.
- 첫 주문은 프로그램에서 거절로 기록됐지만 NH 주문내역에서는 실제 체결이 확인됐다. 성공 코드 문자열을 오류로 처리하는 구현 결함을 수정했으며 당시 주문 응답 원문이 없어 정확한 반환 코드값은 확인하지 못했다. 사용자 수동 청산 후 재시작했다. 해당 거래의 손실을 정상 작동한 자동 손절의 결과로 평가하지 않는다.
- 두 번째 거래에서는 신호→주문 접수→체결 인식→손절 판단→청산 체결→잔고 0 확인까지 이어졌다.
- 호가 신선도 조건에 따른 `DATA_UNAVAILABLE_ENTRIES_HALTED` 경고가 {counts.get('DATA_UNAVAILABLE_ENTRIES_HALTED',0)}회 기록됐다. 이는 독립적인 연결 장애 {counts.get('DATA_UNAVAILABLE_ENTRIES_HALTED',0)}건이라는 뜻이 아니다. 같은 상태가 반복 기록될 수 있다. 원장의 신규 진입 차단 상태는 현재도 유지된다.
- 청산 처리 중 `ORDER_STATE_UNKNOWN` 1회 뒤 체결·잔량·계좌를 다시 대조해 포지션 0을 확인했다. 모든 오류가 없었던 실행으로 기술하지 않는다.

## 해석과 한계

계좌 기준으로 2회 왕복 모두 손실이었고, 정상 자동 진입·청산을 확인한 거래는 1회다. 두 번째 거래의 자동 손절은 설정된 3틱에서 실제로 체결됐다. 수익성 검증과 주문 실행 검증은 구분해야 한다.

발표 직전 변동성으로 계산한 3틱 손절은 18.75달러, 6틱 익절은 37.50달러의 가격 손익에 해당한다. 오늘은 해당 손절에 도달한 사실까지만 확인된다. 손절 폭을 넓혔다면 수익이 났을 것이라고 결론 내릴 자료는 없다.

독립된 경제 이벤트는 CPI 발표 **1회**다. 두 거래는 같은 이벤트에 속하고 첫 거래에 수동 개입이 있으므로 일반적인 승률·기대수익·전략 우열을 추정할 수 없다. 발표 이후 실제 체결이 발생한 규칙 기반 모의 실행 사례로는 사용할 수 있다.

실제 수집된 마지막 완료 분봉은 {summary['last_actual_minute_bar_kst']}다. 보유 중 전체 호가·체결 흐름은 저장하지 않았으므로 MFE/MAE, 정확한 손절 감지 지연, 매 순간의 슬리피지는 산출하지 않았다. 보고서에 없는 시세 구간을 보간하여 성과를 재구성하지 않았다.

## 근거 파일

- `fills.csv`: NH 최종 주문내역의 4개 실제 체결. 계좌번호·주문번호·키를 제외했다.
- `trades.csv`: 2회 왕복 매매의 체결가 기준 손익.
- `signal_reconstruction.csv`: 각 실제 분봉 조회 시점의 규칙 재계산.
- `summary.json`: 집계, 원장 상태, 원본 경로와 응답 파일 해시.
- 원본: `{summary['source']['probe']}`, `{summary['source']['journal']}`.
'''
    (output / 'report.md').write_text(report, encoding='utf-8')
    print(json.dumps({'output': str(output), 'round_trips': len(trades), 'gross_usd': str(gross),
                      'assumed_net_usd': str(gross-Decimal(4)), 'features_rows': len(computations),
                      'first_feature': initial, 'last_bar': summary['last_actual_minute_bar_kst']},
                     ensure_ascii=False))


if __name__ == '__main__':
    main()
