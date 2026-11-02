# NH선물 REST API Pioneer 3주차 — 원자재 EIST-OIL

**최종 과제 주제: 원자재 / 거래상품: Micro WTI 원유 MCLZ26 1계약.**

2026-11-02 변경. 미국 주가지수 주제가 마감됐다는 과제 조건과 팀의 원유 선택을 반영했다.
기본 설정·합성 데이터·손익·주문 경로를 원유로 전환했다. 이전 MES/MNQ 결과는
[과거 보고서](LEGACY_EQUITY_REPORT.md)와 기존 results에 보존하며 **원유 검증 실적으로 사용하지 않는다**.
현재 실증 성과와 실제 MCL 모의체결은 **NOT VERIFIED**. 실계좌 주문은 없다.

**한 달 수집:** [원유 관측 수집 보고서와 실행 방법](MONTH_COLLECTION_README.md).
MCL 두 월물과 Gamma 13개 시장을 읽기 전용으로 수집한다. CLOB HTTP 451과 MCL 봉 시각
엄격 검증은 아직 해결되지 않아, 완전한 선후행 데이터셋 또는 B4 실증 검증으로 보지 않는다.

## 1. 프로젝트 개요

선거 확률 충격이 원유 선물의 단기 수익률·변동성에 추가 정보를 주는지 검증한다.
중동전쟁·공급차질·제재 및 외교정책 기대와 원유의 관련성은 팀이 선택한 연구 동기다.
이번 선거의 핵심 의제가 무엇인지, 특정 정당이 유가를 어느 방향으로 움직이는지는 검증하지 않았다.
**선거 확률 상승을 원유 매수로 직접 연결하지 않는다.** 방향은 MCL 가격에서 결정한다.

## 2. 해외 거래소·상품·월물

|항목|주력 원유|과제 내 비교 상품(미거래)|
|---|---|---|
|상품|Micro WTI Crude Oil|Micro Gold|
|상장 거래소|NYMEX(CME Group)|COMEX(CME Group)|
|월물 / 표준 코드|2026-12 / MCLZ26|2026-12 / MGCZ26|
|NH 공개 마스터 코드|MCLZ26|MGCZ26|
|NH 시세용 거래소 코드|FCME|FCME|
|승수|100배럴 × USD/배럴|10트로이온스 × USD/온스|
|최소 가격틱|0.01 USD/배럴|0.1 USD/온스|
|1계약 틱 가치|1 USD|1 USD|
|거래통화|USD|USD|
|NH 상품군|FG6(에너지)|FG4(금속)|

[CME 공식 MCL FAQ](https://www.cmegroup.com/education/articles-and-reports/micro-wti-crude-oil-futures-faq),
[CME MCL fact card](https://www.cmegroup.com/trading/energy/files/micro-wti-crude-oil-futures-fact-card.pdf),
[CME MGC 명세](https://www.cmegroup.com/content/dam/cmegroup/market-regulation/files/gold-futures-and-options-fact-card.pdf).
NH의 FCME 표기를 실제 상장 거래소 NYMEX와 구분한다. MCL은 현금결제이며 표준 WTI 만기 하루 전에 만기된다.
연구는 11/4 당일·최대 10분 보유이며 월물 자동 교체는 없다. 장기 운용에는 정확한 만기·휴장일 추가 검증이 필요하다.
과거 FAQ의 증거금 예시는 현재 증거금으로 사용하지 않는다.

## 3. 연구 가설

- H1: 상원 선거 확률의 급변이 MCL 미래 수익률/변동성에 추가 예측 정보를 제공한다.
- H2: 돌파봉의 과도한 가격 범위 확장을 제외하면 충격 직후 추격 진입의 손실을 줄일 수 있다.
- H3: 확률 충격 필터가 가격 전략보다 거래비용 차감 후 성과를 개선한다.

모두 미검증이다. 상원 다수당 시장은 전쟁·공급차질 자체의 시장이 아니므로 정보 연결이 약할 수 있다.
유가는 선거와 무관한 공급·수요·뉴스에 반응할 수 있다. 같은 뉴스에 동시 반응한 상관관계를 선행 알파로 해석하지 않는다.

## 4. 선행연구와 범위

[LLM as a Risk Manager](https://aclanthology.org/2026.acl-industry.68/)의 의미 필터를 확장하는
**B4 관측 실험**을 추가했다. 기존 B3의 설정·신호·위험 관리·주문 경로는 유지한다.
B4는 공개 시장 설명을 실제 LLM으로 평가해 B3 후보를 추가로 제외할 수 있으며,
주문 기능 없이 입력·응답·지연·차단 사유를 기록한다.
현재는 논문의 Granger 후보 선별·재순위 실험을 재현하지 않았으며 뉴스 분류기도 아니다.
구체적인 실행 방법과 검증 범위는 [B4 보고서](B4_README.md)를 참조한다.

## 5. Polymarket 데이터

Gamma로 미국 상원 다수당 이진 시장 후보 562793을 확인했으나 CLOB /book이 HTTP 451이다.
[기존 원인 진단](../results/b3_integration_20261102/polymarket_diagnostic.json)은 Cloudflare 1026을 기록했다.
[Cloudflare 공식 분류](https://developers.cloudflare.com/fundamentals/reference/error-responses/)상 legal 범주다.
구체 국가·법적 근거는 미확인. 접근 제한을 우회하지 않는다. [Polymarket 데이터 문서](https://docs.polymarket.com/market-data/overview).

시장·YES 토큰 최종 잠금과 5분 확률 이력은 아직 없다. Gamma 가격/과거 종가/합성값으로 실시간 호가를 대체하지 않는다.
시장이 비활성·종료되거나 정의/토큰이 바뀌면 차단한다. Polymarket은 읽기 전용이며 계정·주문 기능이 없다.

## 6. 신호와 B0~B3

`p(t) = (YES best_bid + best_ask)/2`, `shock_5m = p(t) - p(t-300초)`.
수신 시각 기준 5분 전 이하의 최근 관측을 선택하고 최대 시간차 30초, 충격 기준 0.03(3%p)을 적용한다.
완료된 현재 MCL 1분봉을 제외한 직전 10봉 최고/최저를 종가가 돌파하면 각각 매수/매도 후보다.
현재 봉을 제외한 범위는 `bars[-11:-1]`. 시각·완료 여부가 검증되지 않은 실제 봉은 사용하지 않는다.

|변형|진입 규칙|
|---|---|
|B0|MCL 가격 돌파 + 공통 데이터/위험 한도|
|B1|B0 + 선거 관찰 시간대|
|B2|B1 + 유효한 Polymarket 확률 충격|
|B3|B2 + 돌파봉 `TR / ATR14 <= 2.0`|

B3가 모의 실행 후보다. 금·원유 동행이나 주가지수 확인을 요구하지 않는다.
현재 TR은 high-low와 전봉 종가 대비 gap의 최댓값이며 ATR14는 현재 완료봉까지의 14개 TR 평균이다.
2.0은 미최적화 초기 제한이다. B3가 차단되면 B0~B2로 자동 강등하지 않는다.
이 변경은 **EIST-OIL-v1**이며 MES/MNQ의 H2·B3와 다른 전략 버전이다.

## 7. 거래시간·타임존

UTC 내부 기준, ET/CT/KST는 zoneinfo로 변환하며 11/1 미국 DST 종료를 반영한다.
MCL 공식 거래시간은 CT 일~금 17:00~16:00, 매일 16:00~17:00 중단이다.
11/4 KST로는 07:00~08:00 정기 중단이며 재개 직후 08:00~08:15 진입도 차단한다.
NH 조회에서 MCL `08:00 ~ 07:00` 표기를 확인했다. 과제 모의 운영시간 07:00~24:00도 별도 적용한다.
주가지수 전용 15:15~15:30 CT 보수적 중단 규칙은 원유에 상속하지 않는다.

선거 관찰 구간은 11/4 **09:00~14:00 KST**다. 투표 종료 예정·뉴스 관측·확률 수신·선물 수신·결정·전송·체결을 구분한다.
[events.csv](../config/events.csv)는 기존 검증 출처와 함께 보존하며 투표 종료를 개표 결과 발표로 간주하지 않는다.

## 8. NH API 검증

공식 [NH SDK](https://github.com/NHFutures/Rest-Api-SDK)와 기존 해외 명세를 사용한다.
국내 주문 필드를 전용하지 않는다. `api-status`는 현재 MCL의 조회·주문 검증 범위를 구분한다.

- MCLZ26 공개 마스터·0.01 가격틱·1달러 틱 가치: 확인.
- 모의 인증, MCL 호가·분봉 조회, FG6 세션: 확인.
- 모의 주문가능수량: 조회 당시 매수/매도 각각 94계약. 주문·체결 증거가 아니다.
- 분봉 시각 calibration: **NOT VERIFIED**. 30회 중 일부에서 새 분의 봉이 늦게 나타났다.
- MCL 주문·체결·실제 비용, 취소, 서버 보호주문: **NOT VERIFIED**.

진행봉 변동과 완료봉 안정화는 관측했지만 엄격한 시각 검사에서 2초 허용 범위를 초과한 5회가 있었다.
이것이 무거래에 따른 봉 부재인지 API 갱신 지연인지는 확정하지 않았다. 허용시간을 늘리거나 MES 증빙을 복사하지 않는다.
따라서 현재 실제 MCL 봉을 신호 엔진에 넣는 경로는 차단된다. 후속 정상 관측으로 새 증빙을 만들어야 한다.

## 9. 실행 구조

`API → 수신 시각 정렬 → 공통 features/signals/risk → 다음 유효 호가 → 실행 원장 → 체결/잔고 대조`.
REPLAY는 B0~B3 로컬 시뮬레이션, `shadow-validate`는 주문 없는 실제 데이터 검사,
`b3-demo`는 명시적 모의 활성화와 사전검증을 요구하는 실행 경로다. 기본 REPLAY다.

종목·틱·승수는 설정에서 읽는다. Decimal을 사용해 0.01 가격틱의 손익·손절 경계 반올림 문제를 피한다.
기존 MES/MNQ 설정은 `config/equity_legacy.yaml`에서 회귀 테스트용으로만 보존한다.
기존 MES `demo-roundtrip` 명령과 네트워크 주가지수 주문을 비활성화했다.
MCL 상태 경로는 `runtime/b3_demo_mcl/`이며 이전 계정·종목 상태를 가져오면 차단한다.

## 10. 위험 관리

최대 MCL 1계약, 미체결 진입 1개, 하루 신규 진입 최대 2회, 하루 손실 -50 USD에서 신규 진입 중단.
`stop_ticks = clamp(ceil(0.75 * ATR14 / 0.01), 8, 20)`, 익절은 1.5배, 최대 보유 10분.
계약당 손절 거리는 비용 전 **8~20 USD**, 계획 손실 상한 25 USD 이내다. 갭·수수료로 실제 손실은 초과할 수 있다.
ATR14가 0.50 USD/배럴 초과면 차단한다. 이는 운영용 초기 제한이며 최적화된 값이 아니다.

실계좌 host를 허용하지 않고 `paper.overseas` 및 `https://apidemo.futures.co.kr`만 사용한다.
주문 intent를 먼저 원자적으로 저장하고, 응답 유실 시 자동 재전송하지 않는다. 주문번호·수량·잔고를 대조한다.
손절·익절·보유시간·데이터 장애·종료 요청의 위험 청산이 신규 진입보다 우선한다.
청산 실패 시 safe_to_stop=false. 서버 STOP/OCO는 미검증이므로 프로세스/통신 장애 중 보호를 보장하지 않는다.

## 11. 평가·재현성

훈련 날짜 <=11/3, 테스트 >=11/4(KST). 미래 봉·미완성 봉·사후에 선택한 시장을 사용하지 않는다.
신호 종가 체결을 가정하지 않고 다음 유효 bid/ask를 사용한다. 시세 없으면 실행 가능 PnL을 주장하지 않는다.
확률 충격 후 1/3/5/10분 수익률·변동성, 시간대·충격 부호·정상 구간·가격 선행을 분석한다.
관측 수신 지연과 체결 시각을 구분한다. 단 한 번의 선거로 통계적 알파나 연율화 수익률을 주장하지 않는다.

종목·B3 정의 변경으로 이전 freeze는 무효다. 이벤트 전에 시장/토큰 잠금, 설정 커밋 후 FULL_EXPERIMENT freeze를 다시 해야 한다.
code/config/selection/calendar hash와 코드 commit을 저장한다. 이벤트 후 변경값은 같은 사건의 OOS로 인정하지 않는다.

## 12. 결과의 범위

최신 결과는 `results/commodity_oil_20261102/`에 저장한다. `synthetic_`는 전부 발명한 가격과 Mock/로컬 체결이다.
B0~B3 및 0/1/2틱 추가 슬리피지 × 편도 0/1/2.5 USD 가정 비용으로 36개 비교 행을 만든다.
실제 MCL 체결 성과는 아직 없다. 기존 MES 왕복 -10.25 USD 등 과거 계정 손익은 원유 전략 성과에 포함하지 않는다.

|실제로 실행한 검증|결과|
|---|---|
|전체 테스트|195 PASS / 0 FAIL / 0 SKIP|
|MCL B0~B3 합성 REPLAY|각 2거래, 비용 0 가정 gross/net -19 USD, FLAT|
|MCL B3 Mock 실행 연결|주문 4·체결 4·완료 거래 2, gross -19 USD / net -27 USD|
|Mock 비용 가정|편도 2 USD, 추가 슬리피지 0틱|
|실제 MCL 실행 사전검사|11/2 12:24:48~12:24:56 KST, 차단 정상 확인|
|실제 원유 주문/체결|0 / 0, 종료 보유 0·미체결 0|

합성 비교에서 네 전략이 같은 손실을 기록한 것은 필터 효과의 증거가 아니다.
실제 명령은 CLOB 451·시장 미고정·분봉 시각 미검증으로 초기 검사에서 끝났으며 정상 자동매매를 완료했다고 표시하지 않는다.
[통합 판정](../results/commodity_oil_20261102/validation_summary.json),
[실제 조회 검증](../results/commodity_oil_20261102/read_validation.json),
[원유 시각 검사](../results/commodity_oil_20261102/bar_semantics.json),
[실제 실행 manifest](../results/commodity_oil_20261102/live/run_manifest.json),
[합성 실행](../results/commodity_oil_20261102/mock/synthetic_run_manifest.json),
[합성 그래프](../results/commodity_oil_20261102/replay/synthetic_diagnostics.png)를 구분해 확인한다.

## 13. 거래비용과 손익

`gross = (exit-entry) * side * 100 * quantity`, 0.01 가격 변동은 1 USD다.
매수 다음 ask/매도 다음 bid, 청산 반대 호가에 추가 슬리피지를 적용한다. spread/슬리피지를 이중 차감하지 않는다.
실제 MCL 수수료는 미확인이다. 합성 분석은 명시된 비용 가정이며 실증 순손익이 아니다.
총 신호·차단 사유·진입·거래손익·승률·PF·완료거래 MDD·B3-B0 증분을 보고하고 계산 불가 지표는 N/A다.

## 14. 제한과 실패 사례

CLOB HTTP 451, 실제 시장 미고정, MCL 분봉 시각 엄격 검사 실패로 실제 자동 진입이 차단된다.
원유 일시 중단·휴일·가격 제한·음수 가격·만기 자동 전환의 전체 운영 범위는 미검증이다.
현재 엔진은 비양수 가격을 차단한다. 호가 대기열·깊이·시장 충격은 모형화하지 않았다.
전쟁 뉴스 텍스트나 실시간 개표 발표 시각을 수집하지 않으므로 선거/전쟁/공급 뉴스의 인과를 분리하지 못한다.
스크린샷을 만들어내지 않는다. 실제 화면 증빙은 `screenshots/` 안내를 따른다.

## 15. 실행 방법

저장소 루트, Python 3.10 이상. 출력은 존재하지 않는 새 경로를 지정한다.

```powershell
python -m week03.src.main --output week03/runtime/oil_replay_next
python -m week03.tests.replay_oil_integration --output week03/runtime/oil_mock_next
python -m week03.src.main api-status
python -m week03.src.main polymarket-diagnose --output week03/runtime/oil_http_next.json
```

실제 MCL 분봉 검증이 완료되기 전 다음 경로는 차단되는 것이 정상이다.

```powershell
python -m week03.src.main b3-demo --enable-demo-orders --semantics week03/results/commodity_oil_20261102/bar_semantics.json --seconds 120 --output week03/runtime/oil_demo_next
```

정상 CLOB 접근과 분봉 증빙 확보 후 `polymarket-lock`, 설정 반영·커밋, `freeze PATH` 순서로 진행한다.
관리 경로의 freeze도 커밋하고 `--freeze-file PATH`로 전달한다. 실시간 확률 수신 이력은 최소 5분이 필요하다.
운영 중 `runtime/b3_demo_mcl/STOP` 생성 또는 Ctrl+C는 신규 진입 중단·자체 보유 청산 요청이다.
잠금/상태 파일을 임의 삭제해 기존 주문을 잊게 하지 않는다. 자동 시작 작업은 등록하지 않았다.

## 16. 테스트

```powershell
python -m pytest week03/tests -q
```

기존 주가지수 안전성 테스트는 명시적 legacy 설정으로 유지하고 원유 전용 테스트를 추가했다.
기본 상품·승수·틱·비용·B3 급변 필터, 원유 Mock 진입/청산, 잘못된 종목/상태/시각 증빙 차단을 확인한다.
최신 실제 실행 테스트 개수와 결과는 `results/commodity_oil_20261102/tests_report.json`을 따른다.
현재 **195개 통과**이며 기존 173개 + 원유 전용 22개다.
합성 데이터의 정상 거래 경로와 실제 API 조회·차단 결과를 구분한다.

## 17. 판단

원자재 과제에 맞춰 MCL 원유로 구현을 정정했다. 코드가 작동하는 것과 실제 원유 모의체결·수익성은 별개다.
실제 거래 검증은 데이터 접근과 MCL 시각 증빙 문제가 해결된 뒤 진행해야 한다.
