"""Build the Korean recovery report, procurement specification and provisional handoff."""
import argparse
from collections import Counter
from datetime import datetime, timedelta
import json
import subprocess
from pathlib import Path

from .audit import OUT, read_csv, read_json, sha, write_json
from .contracts import CANONICAL, UTC, instant


def procurement(master, mappings):
    providers = [
        {'priority': 1, 'provider': 'Existing licensed NH archive/export', 'access': 'LOCAL_ARCHIVES_READ_ONLY; no new NH query',
         'cost': 'No incremental acquisition spend in this run; expired-contract export availability/price requires NH confirmation',
         'required': 'Dated contract definitions and original minute/trade/BBO records; no current-contract substitution',
         'rights': 'Existing broker/exchange storage and research permissions must be confirmed before redistribution',
         'evidence': 'request_response_audit.csv: 8 past-contract responses ETR029; not proof of a universal retention limit'},
        {'priority': 2, 'provider': 'Databento', 'dataset': 'GLBX.MDP3', 'access': 'NOT_AUTHENTICATED_NOT_REQUESTED; no signup or purchase',
         'cost_usd': None, 'cost': 'Metered USD/GB by schema plus applicable licensing. Exact or defensible total estimate unavailable without authenticated metadata.get_cost.',
         'advertised_floor': 'General historical-data marketing starts at USD 0.50/GB; NOT a verified CME schema rate or project quote',
         'estimate_method': 'get_cost for exact symbols/schemas; use 10-minute-aligned quote bounds and midnight-aligned definition/status quotes, retain canonical 95-minute analysis window',
         'source_url': 'https://databento.com/docs/datasets/glbx-mdp3',
         'cost_source_url': 'https://databento.com/docs/api-historical/metadata/metadata-get-cost',
         'rights': 'Require CME historical, non-display research, storage and derived-output entitlements; raw redistribution not assumed',
         'required': 'definition, statistics (pre-event daily volume/OI), trades, mbp-1, status; optional ohlcv-1m cross-check',
         'timestamp_note': 'Trades ts_event and provider capture-server ts_recv must remain distinct from local downloaded_at. OHLCV ts_event is interval start based on trade ts_recv; no-trade intervals are omitted.',
         'bar_source_url': 'https://databento.com/docs/schemas/ohlcv'},
        {'priority': 3, 'provider': 'CME DataMine', 'access': 'DOCUMENTATION_ONLY; no account or paid request',
         'cost_usd': None, 'cost': 'Product/date/schema quote required; no verified public total for this 48-event selection',
         'source_url': 'https://www.cmegroup.com/datamine.html',
         'required': 'Historical instrument security definitions, dated-contract trades and top-of-book, daily volume/OI and exchange calendar',
         'rights': 'Exchange licence and permitted local research/storage scope; no raw redistribution'},
        {'priority': 4, 'provider': 'FirstRate Data B6', 'access': 'Previously downloaded public sample rechecked; current product page fetch timed out',
         'cost_usd': None, 'cost': 'Initial dataset price unavailable in static page. Prior cached page advertises USD 99.95/year for ongoing updates; this is NOT initial acquisition price.',
         'source_url': 'https://firstratedata.com/i/futures/B6', 'format_source_url': 'https://firstratedata.com/about/FAQ',
         'required': 'Individual unadjusted contracts, explicit symbol mapping, time-zone/label/roll metadata; verify M6B coverage separately',
         'limitation': 'Existing 13,630-row sample is 2026-11-01..16, outside target events; symbol/adjustment identity and historical BBO absent',
         'rights': 'Commercial download entitlement and private-use terms required; no raw sample redistribution'},
        {'priority': 5, 'provider': 'Trading Economics / licensed economist survey vintage archive',
         'access': 'DOCUMENTATION_ONLY; no credential use, subscription or purchase',
         'cost_usd': None, 'cost': 'API subscription quotation depends on features, requests and distribution. A verified numeric PIT-calendar price was not exposed.',
         'source_url': 'https://docs.tradingeconomics.com/economic_calendar/point-in-time/',
         'cost_source_url': 'https://tradingeconomics.com/analytics/api.aspx?source=footer',
         'required': 'Survey provider, metric/unit, reference period, Forecast (not TEForecast), pre-release snapshot/version and update sequence, source publication/availability timestamps',
         'limitation': 'Historical API or a dated preview alone does not prove the last pre-release consensus snapshot',
         'rights': 'Survey storage, backtesting and derived-output licence; no redistribution of full survey/raw articles'},
    ]
    windows = []
    for m in mappings:
        e = next(e for e in master if e['event_id'] == m['event_id'])
        t = instant(e['event_time'])
        windows.append({'event_id': e['event_id'], 'product': m['product'], 'calendar_candidate_only': m['candidate_contract'],
            'provider_instrument_id': None, 'provider_raw_symbol': None, 'definition_status': 'UNRESOLVED',
            'start_utc': t-timedelta(minutes=30), 'end_utc_exclusive': t+timedelta(minutes=65),
            'selection_history_start_utc': t-timedelta(days=7), 'selection_cutoff_utc': t-timedelta(minutes=30)})
    return {'status': 'SPECIFICATION_ONLY_NO_PURCHASE', 'target_start_utc': master[0]['event_time'],
        'target_end_utc': master[-1]['event_time'], 'canonical_window': CANONICAL, 'event_product_windows': 96,
        'required_minute_buckets': 9120, 'minute_bucket_note': 'Count is a grid requirement, not a claim that illiquid contracts traded each minute',
        'one_second_quote_grid_buckets': 547200, 'actual_tick_count_bytes': None,
        'contracts': sorted({r['candidate_contract'] for r in mappings}),
        'contract_selection_rule_to_validate': 'Select using only pre-event instrument status, prior-session volume/OI and pre-event BBO liquidity; include neighboring quarterly and available 6B serial contracts for comparison',
        'mandatory_market_fields': ['venue', 'instrument_id', 'raw_symbol', 'contract_month', 'expiration', 'tick_size',
            'multiplier', 'ts_event', 'ts_recv', 'downloaded_at', 'sequence', 'trade_price', 'trade_size',
            'bid_price', 'bid_size', 'ask_price', 'ask_size', 'session_status', 'correction_or_trade_break', 'adjustment_flag'],
        'mandatory_macro_fields': ['event_id', 'reference_period', 'metric', 'unit', 'event_time', 'initial_actual',
            'revised_actual_separate', 'survey_provider', 'consensus', 'snapshot_version', 'published_at', 'received_at', 'available_at'],
        'providers': providers, 'windows': windows, 'purchase_or_registration_performed': False,
        'documentation_checked_date_kst': '2026-11-18'}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--implementation-sha')
    p.add_argument('--remote-implementation-sha')
    p.add_argument('--schema', type=Path)
    args = p.parse_args()
    audit, backtest = read_json(OUT/'data_source_audit.json'), read_json(OUT/'backtest_report.json')
    verification = read_json(OUT/'verification.json')
    master, maps = read_csv(OUT/'event_master.csv'), read_csv(OUT/'historical_contract_map.csv')
    pit, coverage = read_csv(OUT/'pittime_audit.csv'), read_csv(OUT/'event_window_coverage.csv')
    summary = audit['summary']
    plan = procurement(master, maps)
    write_json('provider_requirements.json', plan)
    observed = [r for r in coverage if 'OBSERVED' in r['symbol_role']]
    metrics = '\n'.join(f'| {k} | {summary[k]} |' for k in ('eligible_price_events','eligible_surprise_events','contract_verified_count',
        'actual_first_release_verified','actual_decision_time_usable_count','consensus_pit_verified','backtest_real_event_count','orders_sent','real_model_calls','new_nh_requests'))
    window_rows = []
    for product in ('6B','M6B'):
        for contract in ('W05_DESCRIPTION_64_V1','W05_FEASIBILITY_90_V1',CANONICAL):
            rows = [r for r in observed if r['product'] == product and r['window_contract_id'] == contract]
            window_rows.append(f"| {product} | {contract} | {sum(int(r['actual_valid_complete_bars']) > 0 for r in rows)} | {max(int(r['actual_valid_complete_bars']) for r in rows)}/{rows[0]['required_bars']} | 0 |")
    provider_rows = '\n'.join(f"| {r['priority']} | [{r['provider']}]({r.get('source_url', 'request_response_audit.csv')}) | {r['cost']} | {r['access']} |" for r in plan['providers'])
    event_rows = []
    for e in master:
        cv = lambda product: next(r for r in observed if r['event_id'] == e['event_id'] and r['product'] == product and r['window_contract_id'] == CANONICAL)
        a = next(x for x in pit if x['event_id'] == e['event_id'])
        event_rows.append(f"| {e['event_time'][:10]} | {e['event_type']} | {e['event_time'][11:16]} | {e['release_datetime_kst'][11:16]} | {e['6B_candidate']} / {e['M6B_candidate']} | {cv('6B')['actual_valid_complete_bars']} / {cv('M6B')['actual_valid_complete_bars']} | {a['actual_first_release_verified']} | BARS·CONTRACT·PIT·CONSENSUS |")
    counts = Counter(e['partition'] for e in master)
    text = f"""GBP48 과거 사건 복구 및 백테스트 감사

판정은 **NO_GO**다. 대상 48건 중 PIT 가격 전략 적격 사건은 **0건**, macro surprise 적격 사건은 **0건**이다. 실제 사건을 사용한 백테스트는 `NOT_RUN_INSUFFICIENT_DATA`이며 성과 필드는 NULL이다. 48은 CPI 24건·소매판매 24건의 대상 목록 수다. 무거래 전략의 이론적 0과 관측 표본이 없는 성과를 구분했다.

| 지표 | 확인값 |
|---|---:|
{metrics}

기본 Windows 저장소 HEAD는 `{audit['repositories']['windows_repo_head']}`다. 이 HEAD에는 요청한 Week05 파일이 없고, 작업폴더에도 `week05/data_feasibility`만 있다. 공통 Week05 기준은 기존 `feat/week05-macro-event-trading`의 `{audit['repositories']['shared_week05_head']}`이며, 여기서 독립 브랜치 `feat/week05-gbp48-history`를 만들었다. 기존 `feat/week05-historical-recovery`의 `a37aa99` 자료는 읽기 전용 근거로 사용했다. 해당 세션의 ONS 수집·Consensus 검색·외부 샘플 다운로드를 이번 작업의 신규 성과로 세지 않았고 cherry-pick하지 않았다.

발견한 ZIP은 `NH-Futures-Pioneer-1st-feat-week03-standalone-run.zip`이다. Week05 항목이 없으므로 요청한 2026-11-17 Week05 ZIP과 동일하다고 주장할 수 없다. 원본 ZIP 해시와 파일별 HEAD 존재 여부는 [data_source_audit.json](data_source_audit.json)에 있다. `00_START_HERE.md`, `01_SHARED_PROTOCOL.md`, `contracts_handoff.schema.json`은 프로젝트·다운로드·문서 경로 및 로컬 Git 이력에서 찾지 못했다. 경로를 요청했으며, 이 파일들을 읽었다거나 handoff의 지정 스키마 준수를 검증했다고 표시하지 않는다.

발표시각은 ONS 원본 캐시의 release calendar 항목과 48건 모두 다시 대조했다. 범위는 2024-11-20~2026-10-23이다. 영국 07:00 발표는 GMT에 UTC 07:00/KST 16:00, BST에 UTC 06:00/KST 15:00이다. 원래 CSV의 56행 중 미래 발표·동시발표 보조항목 8행은 대상에서 제외했다. [event_master.csv](event_master.csv)는 출처 URL, 시간대, 월물 후보, 요구 봉 수, 차단 사유를 포함한다.

창 차이는 실제 코드에서 확인했다. 모든 창은 1분봉 시작시각 기준 반개구간이며 결측을 보간하지 않는다.

| 계약 ID | 범위 | 요구 봉 | 의미·코드 |
|---|---|---:|---|
| W05_DESCRIPTION_64_V1 | [t−30, t+34) | 64 | `backtest/study.py:price_response`; 최초 3분 반응 이후 30분 전방 수익률은 +32봉 종가, +33봉까지 검증하는 기존 기술 연구 창 |
| W05_FEASIBILITY_90_V1 | [t−30, t+60) | 90 | `data/feasibility/validate_event_windows.py:window_coverage`; 기존 95% 전체 커버리지와 선택된 계산 입력 검사. 완전한 체결 창 증거가 아님 |
| GBP48_EXECUTION_95_V1 | [t−30, t+65) | 95 | `backtest/engine.py:replay`; 기존 거래 연구 전체 창. +3~+30분 신호, 다음 봉 진입, 최대 30분 보유와 종료 여유를 유지 |

이번 비교의 canonical은 **95봉**이다. 가격 결과를 좋게 만들기 위한 창 축소는 하지 않았다. 64/90봉 집계는 별도 계약의 진단값이다. [window_contracts.json](window_contracts.json)에 정의와 코드 출처를 고정했다.

원시 NH 캡처를 읽기 전용 복사하고 복사 전·후 SHA-256을 확인했다. 재파싱한 GBP 관측치는 {audit['raw_gbp_observations']:,}행이다. 중복을 제거하면 6BZ26은 65,501개 시각 중 미완성 1개를 제외한 **65,500봉**, M6BZ26은 **19,623봉**이다. 원래 보고의 65,501은 미완성 봉을 포함한 수다. 검증한 완성 버전 충돌·비양수 가격·음수/0 거래량·잘못된 OHLC 및 이상치 진단 수는 원본 감사 JSON에 있다. 큰 가격 범위나 tick 불일치 진단은 수익률을 보고 임의 삭제하는 필터로 사용하지 않았다.

6BZ26 완성봉 범위는 2026-05-17T22:16Z~2026-11-17T15:17Z, M6BZ26은 2026-07-06T23:07Z~2026-11-17T15:15Z다. 기존 WS 대조에서 6B는 KST 시작 라벨이 관찰됐지만 M6B는 미검증이다. 이 경험적 대조는 2026-11-17 관측의 의미이며 과거 수신 지연이나 활성 월물의 증명이 아니다. 봉 종료는 시작+1분으로 정의하고, 다운로드 시각은 `received_at`/`available_at`에 그대로 보존했다. `market_available_at`은 증거가 없어 NULL이다.

| 상품 | 창 계약 | 일부 봉 존재 사건 | 최대 확보/요구 | 완전한 창 |
|---|---|---:|---:|---:|
{chr(10).join(window_rows)}

canonical 창 내 실제 472봉(6B 364, M6B 108)을 비공개 `_private/event_bars.json`에 추출했다. 이는 48개 사건의 복구 완료 수가 아니다. 후보 월물과 관측 Z26은 별도 행이며, 합쳐서 봉을 채우지 않았다. [event_window_coverage.csv](event_window_coverage.csv)의 {len(coverage)}행에는 사건×월물×창별 결측 구간이 있다. 빠진 분은 무거래인지 피드 손실인지 확인되지 않아 `UNKNOWN_NO_TRADE_VS_FEED_LOSS`다.

기존 GBP 분봉 호출 228건을 대조했으며, 216건에는 요청 범위 밖의 응답 봉이 있었다. 날짜 인자를 기간 보장으로 해석하지 않았고 실제 응답 시간을 사용했다. 커서 페이지가 요청일에 도달하기 전인 경우도 있어 범위 불일치를 모두 오류로 단정하지 않는다. 과거 U26/M26/Z25/Z24 각 두 상품 조회 8건의 응답은 `ETR029`(해당 종목정보를 찾을 수 없음), 0행이다. 이는 해당 캡처에서의 실패이며 NH 전체 보유기간이나 모든 과거 상품의 영구 조회 불가를 증명하지 않는다. 신규 NH 조회는 0건이다.

기존 CSV·JSONL·외부 샘플과 작은 SQLite 아카이브도 확인했다. 기존 FirstRate B6 샘플은 13,630봉이지만 2026-11-01~16 구간이어서 48건과 겹치지 않는다. 현재 수집 WS도 대상 발표 창과 겹치지 않아 당시 호가 수는 0이다. live 경로·WAL DB·큰 비Week05 DB는 접근 예산과 작업 보호 때문에 제외했으며 전체 PC를 완전 검색했다고 주장하지 않는다. 범위와 개별 결과는 [additional_source_audit.json](additional_source_audit.json)에 있다.

2026년 12월물 Z26이 당시 상장·거래됐을 가능성과 당시 선택해야 할 활성 월물은 다르다. 이를 2024~2025년 사건에 자동 매핑하지 않았다. [historical_contract_map.csv](historical_contract_map.csv)는 최근 미만기 분기물이라는 **달력 후보**만 제시하고 활성 계약·만기 휴일 예외·롤 날짜·거래량 우위·호가 유동성·NH 당시 주문 가능 여부를 모두 미검증으로 둔다. CME의 [6B 규정](https://www.cmegroup.com/rulebook/CME/III/250/251/251.pdf)과 [M6B 규정](https://www.cmegroup.com/rulebook/CME/III/250/290/290.pdf)은 만기 월 세 번째 수요일 전 두 번째 영업일 및 휴일 예외를 정한다. 이 규정만으로 실제 활성 월물이나 롤 날짜를 확정할 수 없다. 가격 조정은 적용하지 않았다.

ONS Actual은 선행 세션이 확보한 엑셀 원본 48개를 다시 해시 검증하고, 실제 셀·발표 표지·수정 메타데이터·원본 버전목록의 유효 구간을 대조했다. 최초 발표 빈티지 46건이 확인됐고 2026년 9월분 CPI/소매판매(10월 발표) 2건은 현재판이어서 최초 버전 보존 증거가 부족하다. 원본 버전목록의 `date superseded`를 최초 공개일로 오인하지 않고 인접 버전의 종료시각으로 시작을 재구성했다. 이는 선행 수집물의 독립 재검증이며 새 다운로드가 아니다.

[pittime_audit.csv](pittime_audit.csv)는 최초 발표값과 나중에 내려받은 bulletin 값, 이전 기간 값, 현재 수정 시계열 미사용 상태를 구분한다. `published_at`은 공식 공개 근거, `received_at`은 실제 다운로드 수신, `available_at`은 그 수신 이후다. 46건의 빈티지 검증을 과거 수신 가능성으로 소급하지 않았으므로 의사결정 시점에 사용 가능한 Actual은 0건이다. 출처는 ONS이며 [OGL 및 예외 범위](https://www.ons.gov.uk/help/terms-conditions)를 따른다.

선행 Consensus 검색에는 주지표의 사전 poll 후보가 있는 사건 15건이 있지만 최종 발표 직전 제공자·버전·수신 시각이 검증된 사건은 0건이다. 후보의 원문 해시와 제공자별 값은 보존했으며 서로 다른 poll을 평균하거나 임의로 하나를 고르지 않았다. 모든 사건은 엄격 기준에서 `CONSENSUS_UNAVAILABLE`이다. 따라서 macro_surprise 결과는 보고하지 않는다.

동시 발표 캐시를 재검사해 CPI와 PPI가 같은 시각인 17건, 소매판매와 공공재정이 같은 시각인 10건을 확인했다. 나머지는 이 캐시에 없다는 뜻이며 겹치는 발표가 없다는 증명은 아니다. CPI 세부항목 및 소매판매 세부항목은 같은 발표의 묶음으로 표시했다. 동시발표가 있는 사건의 가격 움직임을 단일 headline에 귀속시키지 않는다.

비교 엔진은 새 디렉터리의 [experiment.py](experiment.py)에만 작성했다. 무거래, 최초 3분 충격 방향 추세·반전, 기존 Week05 Continuation/Reversal 각각 및 결합 전략을 같은 사건·같은 비용으로 비교하도록 구성했다. 기존 전략의 기본값은 고정하고 탐색 횟수는 0이다. 단순 기준선은 최초 충격 부호, 10tick 손절·20tick 익절·15분 보유다. 서로 다른 위험 규칙을 가진 기준선이라는 점을 실험 계약에 명시했다.

최초 신호는 t+3분+1ms 이후다. 입력 완성·수신 시각을 기다리고 다음 분 시가보다 앞서 체결했다고 계산하지 않는다. 구조 이탈 청산도 해당 종가의 수신 이후 다음 시가를 사용한다. OHLC 한 봉에서 stop/take가 모두 닿으면 stop 우선, gap은 불리한 시가를 반영한다. OHLC만으로 실제 호가·Bid-Ask bounce·intrabar 순서를 알아냈다고 하지 않는다. 실제 호가가 주어지면 stale/crossed/future quote는 거부하고 스프레드를 중복 부과하지 않는다. 현재 호가 데이터는 없으므로 실제 체결 성과는 없다.

| 비용 | 편도 수수료 USD | 전체 스프레드 tick | 편도 슬리피지 tick | 6B 왕복 USD | M6B 왕복 USD |
|---|---:|---:|---:|---:|---:|
| 0 | 0 | 0 | 0 | 0 | 0 |
| 기본 | 1 | 2 | 1 | 27 | 4.5 |
| 2× | 2 | 4 | 2 | 54 | 9 |
| 4× | 4 | 8 | 4 | 108 | 18 |

위 비용은 **실제 NH 계정 수수료가 아닌 미검증 가정**이다. 동일 사건의 모든 전략×비용 계산이 성공해야 함께 비교에 포함한다. 데이터 부족을 특정 전략의 무거래 성과로 바꾸지 않는다.

분할은 발표일 단위 시간순 train {counts['train']} / validation {counts['validation']} / sealed_test {counts['sealed_test']}로 고정했다. 같은 날짜의 1분봉을 서로 다른 분할에 넣지 않는다. Test의 가격 품질·커버리지만 감사했고 성과 계산이나 튜닝에는 쓰지 않았다. 기존 검증 기준은 train·validation 각각 최소 12건인데 validation 대상이 10건이므로, 이 48건만으로는 해당 배포 기준을 충족할 수 없다. 기준을 낮추지 않았고 Test를 봉인했다. [backtest_report.json](backtest_report.json)의 실제 평가 사건과 체결은 0이며 OOS 수익성은 입증되지 않았다.

후속 조달 명세는 [provider_requirements.json](provider_requirements.json)에 있다. 96개 사건×상품의 정확한 95분 구간(9,120개 분 버킷), 사전 7일의 계약 선택 자료, dated contract·trade·BBO·수신시각·정정 정보가 필요하다. 공급자가 무거래 분을 생략하는 경우 tick/호가로 이유를 입증해야 하며, 이 계약의 결측을 임의로 채우지 않는다. [Databento OHLCV 문서](https://databento.com/docs/schemas/ohlcv)는 봉 시작 라벨과 무거래 분 생략을 명시한다. 공급자 수신시각이 있어도 NH 경로의 당시 실제 지연까지 증명하는 것은 아니다.

| 우선순위 | 공급자 | 비용 확인 범위 | 접근 상태 |
|---:|---|---|---|
{provider_rows}

대략적인 총액을 뒷받침할 인증 견적은 확보하지 못했다. 공개 시작 단가·업데이트 구독료를 프로젝트 구매가격으로 대체하지 않았다. 가입·구매·유료 다운로드·접근 제한 우회는 하지 않았다. 원시 시세·기사·빈티지 파일은 `_private/`에만 보관하고 Git에서 제외했다. 공개 커밋은 코드·테스트·README·감사 메타데이터다.

새 디렉터리 밖의 코드나 A의 프로세스·PID·포트·WS·토큰은 변경하지 않았다. CPU 관련 환경변수는 실행한 자식 프로세스에서 1로 제한했다. GBP 근거를 C의 MGC나 D의 European Open Train 근거로 재사용하지 않으며, E에는 이 보고서의 실증 범위와 NO_GO만 전달할 수 있다. 다른 에이전트에게 메시지나 코드를 자동 전송하지 않았다.

테스트 결과는 **{verification['unit_tests']}개 통과**, 산출물 일관성 검사 **{len(verification['artifact_checks'])}개 통과**다. 테스트는 네트워크 연결을 차단한 합성 fixture이며 실제 사건 성과에 포함되지 않는다. 검사 로그는 [verification.json](verification.json), [test_results.txt](test_results.txt)에 있다. 중단된 감사의 이전 출력이 정상 결과로 재사용되지 않도록 완료 상태와 산출물 해시를 확인한다.

재현은 이 worktree의 저장소 루트에서 `powershell -NoProfile -File week05/results/gbp48_recovery/run_recovery.ps1`로 수행한다. 세부 명령·입력 경로·공개 clone의 한계는 [README.md](README.md)에 있다. handoff의 implementation SHA는 코드·데이터 감사 결과 커밋을 가리키고, 이후 delivery 메타데이터 커밋의 최종 HEAD는 `git rev-parse HEAD`와 원격 ref로 확인한다.

아래 확보 봉은 **관측된 Z26의 진단값**이다. 왼쪽의 달력 후보가 실제 활성 계약이라는 뜻이 아니다. 모든 행은 95봉이 필요하다. 약어 BARS/CONTRACT/PIT/CONSENSUS는 각각 `BLOCKED_MISSING_BARS`, `BLOCKED_CONTRACT`, `BLOCKED_PIT`, `BLOCKED_CONSENSUS`다.

| 날짜 | 사건 | UTC | KST | 달력 후보 6B / M6B | 관측 Z26 봉 6B / M6B | 최초 Actual 검증 | 차단 |
|---|---|---|---|---|---:|---|---|
{chr(10).join(event_rows)}
"""
    (OUT/'recovery_report.md').write_text(text, encoding='utf-8')
    artifacts = ['event_master.csv','event_window_coverage.csv','historical_contract_map.csv','pittime_audit.csv',
                 'data_source_audit.json','backtest_report.json','recovery_report.md','verification.json','provider_requirements.json','experiment_lock.json']
    handoff = {'agent': 'B', 'workstream': 'GBP48_HISTORY', 'branch': 'feat/week05-gbp48-history',
        'schema_validation': {'status': 'BLOCKED_SCHEMA_UNAVAILABLE', 'required_file': 'contracts_handoff.schema.json',
                              'reason': 'Required schema not supplied or found; do not claim conformance'},
        'implementation_sha': args.implementation_sha, 'remote_implementation_sha': args.remote_implementation_sha,
        'base_sha': audit['repositories']['branch_base_sha'], 'verdict': 'NO_GO', 'backtest_status': backtest['status'],
        'metrics': summary, 'orders_sent': 0, 'real_model_calls': 0, 'new_nh_requests': 0,
        'canonical_window_contract': CANONICAL, 'test_status': 'SEALED_NOT_RUN',
        'blockers': ['BLOCKED_MISSING_BARS','BLOCKED_CONTRACT','BLOCKED_PIT','BLOCKED_CONSENSUS',
                     'FIRST_WEEK05_ZIP_UNAVAILABLE','SHARED_PROTOCOL_FILES_UNAVAILABLE','HANDOFF_SCHEMA_UNAVAILABLE'],
        'artifacts': {n: {'path': 'week05/results/gbp48_recovery/'+n, 'sha256': sha(OUT/n)} for n in artifacts},
        'prior_work_attribution': audit['prior_work_attribution'],
        'scope_constraints': ['A live collector/auth/WS untouched', 'No MGC coverage claim', 'Not European Open Train evidence',
                              'No real trading activation or profitability certification', 'No raw files pushed'],
        'final_head_note': 'Implementation SHA identifies the content commit; delivery metadata commit HEAD is resolved externally to avoid self-referential hashes'}
    if args.schema:
        import jsonschema
        handoff['schema_validation'] = {'status': 'VALIDATED', 'schema_sha256': sha(args.schema), 'schema_path': str(args.schema)}
        jsonschema.validate(handoff, read_json(args.schema))
    write_json('handoff_B.json', handoff)
    print('NO_GO report and handoff written; schema status:', handoff['schema_validation']['status'])


if __name__ == '__main__':
    main()
