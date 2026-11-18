"""Render an evidence-counted report from completed recovery artifacts, offline."""
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path

from week05.historical_recovery.integrate import ROOT, read_csv, truth


def load(name):
    return json.loads((ROOT/name).read_text(encoding='utf-8'))


def main():
    verified = load('verified_events.json')
    ons = load('ons_recovery_summary.json')
    consensus = load('consensus_recovery_summary.json')
    market = load('market_recovery_summary.json')
    backtest = load('backtest_summary.json')
    status = read_csv('recovery_status.csv')
    events = read_csv('events_48.csv')
    coverage = read_csv('market_data_coverage.csv')
    actual = read_csv('ons_first_release.csv')
    survey = read_csv('consensus_pit.csv')
    grades = verified['counts']
    first_events = {r['event_id'] for r in status if truth(r['first_release_verified'])}
    verified_primary = {r['event_id'] for r in status if truth(r['consensus_verified'])}
    peaks = {p: max((r for r in coverage if r['product'] == p), key=lambda r: int(r['bars_available'])) for p in ('M6B', '6B')}
    metric_sources = Counter(r['source'] for r in survey)
    values_by_source = {source: len({r['event_id'] for r in survey if r['source'] == source and r.get('consensus_value')}) for source in metric_sources}
    timezone_counts = Counter(e['release_time_kst'][11:16] for e in events)
    generated = datetime.now(timezone.utc).isoformat()
    lines = [
        '# 영국 CPI·소매판매 48개 이벤트 과거 데이터 복원 보고서', '',
        f'검증 시각: {generated}. 작업 브랜치: `feat/week05-historical-recovery`. 기준 커밋: `3a7520a508cd9a64136484aa633ae98dbbf7ea27`.', '',
        '**판정: 현재 확보 자료로 비용 차감 수익성을 검증할 수 없다.** 48건 모두 조사했지만 완전한 가격 창·과거 호가·실제 수신 지연이 부족하다. '
        f'A {grades["A"]}건 / B {grades["B"]}건 / C {grades["C"]}건 / D {grades["D"]}건이다. '
        '이 판정은 전략이 손실이라는 의미가 아니며, 수익·손실 어느 쪽도 입증하지 못했다는 뜻이다.', '',
        '| 질문 | 실제 확인 결과 | 근거 |', '|---|---|---|',
        f'| 기존 48개가 맞는가? | CPI 24 + 소매판매 24, 중복 0. {events[0]["release_date"]}~{events[-1]["release_date"]} | [고정 목록](events_48.csv), [입력 해시](input_manifest.json) |',
        f'| ONS Actual은 얼마나 복원했는가? | {len(actual)}개 지표값. 두 필수 지표의 최초 버전까지 검증된 이벤트 {len(first_events)}건 | [Actual](ons_first_release.csv), [ONS 감사](ons_vintage_audit.json) |',
        f'| Consensus는 확보했는가? | 수치가 있는 기대치 {consensus["events_with_any_numeric_expectation"]}개 이벤트; 출처·게시시각·컨센서스 정의를 통과한 주지표 {len(verified_primary)}건. 발표 직전 최종 스냅샷은 별도 미검증 | [공급원별 기록](consensus_pit.csv), [요약](consensus_recovery_summary.json) |',
        f'| 실제 과거 가격은 있는가? | 기존 6B {market["local_bars_by_symbol"]["6BZ26"]:,}봉, M6B {market["local_bars_by_symbol"]["M6BZ26"]:,}봉 재사용. 48개×2상품 검사, 완전한 90분 창 0건, 과거 호가 0건 | [커버리지](market_data_coverage.csv), [원본 검증](market_recovery_summary.json) |',
        '| 백테스트·기준선 성과는? | 검증 파이프라인 실행. A/B 적격 표본 0건, 손익·승률·MDD는 NULL. 0달러 수익으로 해석할 수 없음 | [이벤트별 결과](backtest_results.csv), [기준선](baseline_comparison.csv) |',
        '| 실시간 세션에 영향이 있는가? | 별도 worktree. NH API·주문·결제 0건. 다른 브랜치·사용자 수정 파일 보존 | [작업 격리 감사](workspace_audit.json) |', '',
        '## 48개 목록과 시각', '',
        '기존 `week05/results/economic_events.csv`에서 CPI/소매판매 및 기존 Actual PASS 행만 고정했다. 원본 저장소의 기존 목록과 ID 집합을 비교해 일치 여부를 검사했다. '
        '오늘 2026-11-18 CPI와 2026-11-20 소매판매, 외부 무료 표본의 11월 거래일은 이 48개에 추가하지 않았다. '
        '참조 월은 두 지표 모두 2024-10~2026-09이다.', '',
        f'UTC와 KST는 같은 순간으로 비교한다. KST 시각 분포: {dict(sorted(timezone_counts.items()))}. 모든 발표를 16:00으로 가정하지 않았다. '
        'ONS JSON-LD의 자정 `datePublished`는 실제 07:00 London 발표 시각으로 간주하지 않는다. '
        '2025년 7월 소매판매는 ONS가 실제로 연기한 2025-09-05 발표를 유지했다.', '',
        '## ONS 최초 발표값과 수정값', '',
        f'CPI headline/core YoY와 소매판매 전체 판매량(자동차 연료 포함, 계절조정) MoM/YoY 총 {len(actual)}개 값을 공식 월별 원문에서 재추출했다. '
        '`actual_value`와 검증된 `first_release_actual_value`를 분리했다. 최초 버전 근거가 없으면 전자는 남기되 후자는 NULL이다. '
        f'두 지표 모두 최초 버전을 확인한 이벤트는 {len(first_events)}건이다. 나머지를 최초 발표값으로 승격하지 않았다.', '',
        '추가로 ONS 공식 자료표의 버전 이력을 실제 다운로드했다. 소매판매는 표지의 참조 월·07:00 발표 시각, CPI는 Contents의 참조 월·발표일을 확인했다. '
        '파일 내부의 발표 전 수정시각과 공식 버전 유효기간 시작이 이벤트 시각과 일치하는지도 검사했다. CPI의 07:00 시각은 엑셀 표지가 아니라 공식 버전 이력과 발표 캘린더에서 확인했다. '
        '버전 이력의 `Date superseded`는 유효기간의 끝이므로 원래 발표 시각으로 잘못 사용하지 않았다. '
        '[소매판매 셀·빈티지 근거](ons_dataset_cells.json), [CPI 셀·빈티지 근거](ons_cpi_vintage_cells.json)에 실제 셀 주소와 원본 해시가 있다. '
        '아직 이전 버전으로 고정되지 않은 current 파일은 같은 수치가 있어도 엄격한 최초 버전 검증과 구분했다.', '',
        '[ONS 복원 방법과 원본 링크](ons_recovery_notes.md), [요청 상태·SHA-256](ons_source_requests.json), [전체 값](ons_first_release.csv)에 세부 근거가 있다. '
        '2025년 4월 CPI는 최초 발표 3.5%를 보존하며 이후 공지의 가상 정정값을 과거 최초값으로 사용하지 않는다. '
        '같은 발표문에서 제시한 이전 값과 직전 월 발표문 값을 구별했다. 예를 들어 2026년 8월 소매판매 자체 발표 +0.5%와 9월 발표에서 수정된 8월 +0.7%는 서로 다른 빈티지다.', '',
        '## Consensus 출처와 Point-in-Time 한계', '',
        f'48건 중 숫자 기대치 {consensus["events_with_any_numeric_expectation"]}건, 발표 전 게시 기대치 {consensus["events_with_dated_pre_release_expectation"]}건, '
        f'적어도 한 지표의 명시적 컨센서스와 사전 게시시각을 확인한 이벤트 {consensus["events_with_verified_pre_release_consensus"]}건이다. '
        f'주지표를 선택할 수 있는 이벤트는 {len(verified_primary)}건이다. 2025년 3월 CPI의 MNI 2.62%와 Bloomberg 2.7%는 별도 조사값으로 보존하고 단일 값으로 합치지 않았다. '
        '발표 직전 최종 snapshot이 검증된 이벤트는 0건이다.', '',
        '| 출처 | 수치 기대치가 있는 이벤트 수 | 해석 |', '|---|---:|---|',
    ]
    for source, n in sorted(values_by_source.items()):
        note = ('현재 열람한 과거 캘린더. 발표 전 버전 시각 없음' if source == 'CME_ECONODAY_ARCHIVE' else
                '발표 전 게시·수정 시각 확인. Consensus/Forecast 혼용, 조사기관 정의 미확인' if source == 'KAOHOON_WEEKLY_CALENDAR' else
                '해당 행의 게시시각·poll 정의·verification_status 확인. 공급원별 값을 보존')
        lines.append(f'| {source} | {n} | {note} |')
    lines += ['',
        'CME Econoday의 `Consensus`와 별도 기관의 자체 예측을 섞지 않았다. `Forecast`와 `TEForecast`도 같은 필드로 취급하지 않는다. '
        '서로 다른 공급원의 값은 행별로 유지하며 평균을 만들지 않는다. 과거 기사에 실린 발표 전 기대치가 확인되더라도 발표 직전 마지막 컨센서스와 동일하다고 보증하지 않는다. '
        'Trading Economics의 인증된 PIT 조회는 기존 사용 가능한 키가 없어 수행하지 않았다. 문서 접근은 데이터 인증 성공이 아니다.', '',
        '실제 TE 공개 guest 과거조회는 HTTP 410(guest 계정 중단), PIT 문서는 HTTP 200, 가격 페이지는 HTTP 403이었다. '
        'CME 직접 HTTP는 timeout이었고 별도의 공개 페이지 추출로 44개 월별 기록을 확보했다. 88개 Actual 셀은 ONS 월별 값과 모두 일치했지만, 그 일치가 Forecast의 사전 존재 시각까지 증명하지는 않는다. '
        '[공급원 직접 요청 로그](consensus_provider_probe.json), [48개 이벤트별 조사](consensus_event_audit.csv), [출처 해석](CONSENSUS_NOTES.md)을 참조한다.', '',
        '원문 전문은 `_private/consensus_sources/`에 보존하며 Git에 올리지 않는다. Git에는 URL·수집시각·원문 해시·수치와 검증 상태를 저장한다. '
        '[직접 HTTP 로그](consensus_http_probe.json), [CME 조회 목록](consensus_cme_sources.json)을 참조한다.', '',
        '## 선물 월물과 이벤트 창', '',
        '복원 구간은 `[t−30분, t+60분)`의 90개 분봉이다. 기존 엔진의 엄격한 사전 검사에 필요한 `[t−30분, t+65분)` 95개 봉도 따로 검사했다. '
        '기존 입력은 월물별 6BZ26/M6BZ26이며 연속선물로 간주하지 않았다. 당시 분기 월물 후보를 만기 규칙으로 계산했지만, 과거 종목 정의·활성 월물·NH DEMO 주문 자격을 입증한 것으로 표시하지 않았다. '
        '관측된 Z26 거래와 규칙상 후보를 [월물 매핑](futures_contract_map.csv)에 각각 보존했다. 원월물이 실제 거래됐다는 관측과 당시 전략이 선택했을 월물의 검증은 별개다.', '',
        '| 상품 | 일부 봉이 있는 이벤트 | 최대 커버리지 | 90/90 창 | 당시 Bid/Ask |', '|---|---:|---:|---:|---:|',
    ]
    for p in ('M6B', '6B'):
        lines.append(f'| {p} | {market["any_bars_by_product"][p]} | {peaks[p]["bars_available"]}/90 ({float(peaks[p]["coverage_pct"]):.2f}%) | {market["full_90min_by_product"][p]} | 0 |')
    lines += ['',
        f'이벤트 창의 실제 {market["extracted_bars_95"]}봉을 `_private/event_bars.json`에 추출했다. UTC·OHLC·거래량·중복·결측 시각을 검사하고 원래 다운로드 수신시각을 유지했다. '
        '없는 봉은 `UNKNOWN_NO_TRADE_VS_FEED_LOSS`로 기록한다. 무거래를 가정한 0거래량 봉이나 이전 가격 복사 봉을 생성하지 않는다. '
        '[결측 분 단위 목록](market_gap_audit.json)에 96개 상품-이벤트 조합의 누락 구간이 있다.', '',
        '외부 FirstRate Data의 공개 B6 ZIP을 실제로 내려받아 13,630개 1분봉을 확인했다. 표본은 2026-11-01~16이므로 고정된 48개 발표와 겹치지 않는다. '
        '파일에 검증된 월물 ID·호가·조정 버전이 없어 대상 이벤트 복원 수를 늘리지 않았다. '
        '[추가 공급원 실증](market_additional_evidence.json), [요청 로그](market_source_probe.json)을 참조한다.', '',
        'Databento GLBX.MDP3 데이터셋·가격 페이지는 직접 HTTP 200으로 열었지만 인증키가 없어 역사 데이터·비용 견적 API는 호출하지 않았다. '
        'HFD 검색에서 나온 과거 제공 범위·가격은 직접 접속 실패와 구분하며 확정 견적으로 쓰지 않는다. '
        '[공급원 비교](provider_access.csv)와 [구체적 조달 요청 구간](market_procurement_plan.json)에 접근 결과를 기록했다.', '',
        '## 등급과 백테스트 실행', '',
        f'**A={grades["A"]}, B={grades["B"]}, C={grades["C"]}, D={grades["D"]}.** '
        'A는 최초 Actual·발표 전 검증된 Consensus·월물·완전한 가격·호가·수신 지연까지 확인한 경우다. '
        'B는 주요 PIT 자료와 가격이 완전하나 체결 근거가 부족한 경우다. C/D는 성과 계산 전에 제외한다.', '',
        f'현재 환경에서 요구 조건까지 완전히 복원한 이벤트는 {grades["A"]}건, 탐색용 B등급은 {grades["B"]}건, 추가 자료가 필요한 부분 복원은 {grades["C"]+grades["D"]}건이다. '
        '추가 공급원 권한이 생겨도 복원 불가능하다고 단정한 것은 아니다. 각 누락 이유와 확보 경로는 [recovery_status.csv](recovery_status.csv)에 남겼다.', '',
        '기존 `week05.features`, `week05.strategies`, `week05.backtest.engine`을 재사용하는 실행기를 실행했다. '
        'Continuation/Reversal 기본 파라미터를 고정했으며 최적화 시도는 0회다. 기존 엔진의 다음 분봉 진입, 미완성 봉 제외, 동일 봉 손절·익절 동시 발생 시 손절 우선 처리를 유지했다. '
        '다운로드 수신시각을 과거로 바꿔 PIT 검사를 통과시키지 않았다. 기존 봉 엔진은 양쪽 체결시점의 실제 과거 호가를 모두 소비하는 정식 체결 엔진이 아니므로, 향후 A 데이터가 생겨도 별도 호가 재생 검증이 필요하다.', '',
        f'원래 48개 날짜를 시간순 train {len(backtest["chronological_split"]["train"])} / validation {len(backtest["chronological_split"]["validation"])} / test {len(backtest["chronological_split"]["test"])}개로 고정했다. '
        '표본이 살아남은 뒤 임의로 날짜를 다시 나누지 않는다. CPI와 소매판매를 분리하고, 무거래(B0)·초기 모멘텀(B1)·Continuation/Reversal(B2)을 같은 적격 이벤트에서 비교하도록 했다. '
        '수수료 편도 USD 1·스프레드 2틱은 **검증되지 않은 가정**이고 슬리피지는 편도 1/2/3틱으로 분리했다. 실제 계좌 수수료나 과거 스프레드 측정값이 아니다.', '',
        f'실행 산출물은 이벤트별 {backtest["performance_rows"]}행과 기준선 비교 18행이다. 적격 데이터가 없어서 실제 모의 체결 {backtest["actual_simulated_trades"]}건이며, '
        '모든 제외 행의 거래 수·순손익·승률·MDD는 NULL이다. 무거래 기준선의 이론적 0도 비교할 적격 표본 없이 전략 성과로 보고하지 않는다. '
        '유의확률·신뢰구간·수익성을 계산할 표본이 없다.', '',
        '## 추가로 필요한 자료와 다음 단계', '',
        '1. [조달 명세](market_procurement_plan.json)의 96개 상품-이벤트 구간에 대해 dated-contract 정의와 1분봉·체결·MBP-1/BBO를 확보한다. '
        '최소 8,640개 분 버킷, 엔진 여유 구간은 9,120개다. 1초 호가 격자는 518,400칸이지만 실제 tick/MBP 메시지 수·바이트·비용은 견적 전 미확인이다.',
        '2. 공급원별 사전 Consensus의 게시·버전 시각과 최종 갱신 시각을 확보한다. 주간 기대치와 발표 직전 poll median을 분리한다. '
        '현재 계정의 Databento/TE 이용권·배포 권한과 실제 과금 견적을 확인한 뒤에만 유료 데이터 취득을 진행한다. 이번 작업은 가입·결제를 하지 않았다.',
        '3. 남은 ONS 최초 빈티지, 실제 시세 수신 지연, 당시 주문 가능 월물과 수수료를 채운 뒤 등급을 재산정한다. '
        '과거 호가가 없으면 스프레드·슬리피지는 가정 분석이며 체결 수익성 입증이 아니다.',
        '4. A/B가 생긴 뒤 같은 날짜의 기준선 비교를 다시 실행한다. 현재 단계의 우선 선택은 **GBP 발표 후 가격 반응 연구용 데이터 복원**이다. '
        'Macro Surprise의 경제적 내용과 사전 기대 차이로 수익성을 설명하려면 추가 PIT Consensus가 필요하다.', '',
        '## 작업 격리·원본·재현', '',
        '실시간 CPI worktree와 기존 H1/H2/H3·주문 코드를 변경하지 않았다. 소스 데이터는 복사 전·후·복사본 SHA-256 일치를 확인했다. '
        'API 키·토큰·계좌번호는 출력·저장하지 않았다. `_private/`는 Git에서 제외하며 NH 원시 시세·외부 표본·기사 전문·대형 원본은 로컬에 보존한다. '
        '공개 ONS 원문과 출처·해시·수치 검증 결과는 기록으로 남긴다.', '',
        '재현 명령과 공개/비공개 산출물 경계는 [README](README.md)에 있다. 실제 테스트 결과는 [검증 요약](verification_run.json)에 저장한다. '
        '외부 데이터 이용권과 가격·접근 가능성은 별도 시점의 상태이며 문서만으로 PASS 판정을 내리지 않았다.', '',
        '## 이벤트별 결과', '',
        '| 발표일 | 이벤트 | 참조 월 | 최초 Actual 두 지표 | 주지표 Consensus | 등급 |', '|---|---|---|---|---|---|',
    ]
    for e, s in zip(events, status):
        assert e['event_id'] == s['event_id']
        lines.append(f'| {e["release_date"]} | {e["event_type"]} | {e["reference_month"]} | {"검증" if truth(s["first_release_verified"]) else "부분/미검증"} | {"사전값 검증" if truth(s["consensus_verified"]) else "미검증"} | {s["grade"]} |')
    report_tmp = ROOT/'recovery_report.md.tmp'
    report_tmp.write_text('\n'.join(lines)+'\n', encoding='utf-8')
    report_tmp.replace(ROOT/'recovery_report.md')
    # This handoff is a read-only input for any other session. It never writes to it.
    handoff = dict(generated_at=generated, event_universe='Only frozen48; excludes current Nov18/Nov20 events',
        usage='Read-only research evidence. No live code/config update, execution recommendation or confirmed profitability.',
        final_grades=grades, first_release_verified_event_ids=sorted(first_events),
        verified_primary_consensus_event_ids=sorted(verified_primary),
        evidence_hashes=verified['input_hashes'],
        verification_status=load('verification_run.json')['status'] if (ROOT/'verification_run.json').exists() else 'PENDING_FINAL_CHECKS',
        reference_files=['events_48.csv', 'ons_first_release.csv', 'consensus_pit.csv', 'recovery_report.md'],
        current_live_schedule_or_trade_instructions_included=False)
    handoff_tmp = ROOT/'read_only_handoff.json.tmp'
    handoff_tmp.write_text(json.dumps(handoff, indent=2), encoding='utf-8')
    handoff_tmp.replace(ROOT/'read_only_handoff.json')
    print('Report and read-only handoff regenerated from measured artifacts.')


if __name__ == '__main__':
    main()
