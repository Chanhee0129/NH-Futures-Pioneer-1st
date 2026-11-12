# QuantHarness 기반 단기 스프레드 전략 — 해외 DEMO 검증 2026-11-12

브랜치 `feat/week04-quantharness-intraday`, 기준 `fix/week04-runtime-and-analysis-stream-delay`(ChanHee 통합 브랜치 + 스트림 지연 포팅).
운영 명령은 [overseas/COMPETITION.md](overseas/COMPETITION.md), QuantHarness 어댑터는 [overseas/quantharness.py](overseas/quantharness.py)다.
주문번호·체결번호·계좌 값·원시 시세는 Git 제외 폴더에만 있다.

## 판정 요약

| 항목 | 결과 |
| --- | --- |
| 거래 상품 확정 | **M2KZ26 / MYMZ26 (2:1)** — 11/12 DEMO 실측 스크린에서 유일하게 통과 |
| MCL–NG | **불가**: 일별 수익률 베타 −0.047 (R² 0.002, rolling 편차 21배) → 헤지 관계 없음. NG는 full-size(승수 10,000·틱 10 USD·실물인도·증거금 3,367 USD)만 존재, 마이크로 NG 미상장 |
| MGC–SIL | **불가**: NH 마스터에 SIL(마이크로 실버) 없음. MGC–SI는 베타 0.50이나 SI 1계약 명목 2.56억원 > 1억원 한도 |
| MNQ–MES | **차단**: 베타 1.50(R² 0.86)이지만 5% 정수 헤지는 MNQ 4:MES 9(명목 7.6억원) 또는 MES 5:MNQ 2(4.1억원) → 1억원 한도 초과 |
| DEMO 신규주문·청산 (M2K/MYM) | **검증** — 두 레그 진입 3계약 체결, 청산 3계약 체결, 포지션 0·미체결 0, 손익 대사 일치(총 +3.5 / 수수료 12 / 순 **−8.5 USD**) |
| QuantHarness Claude 단일 호출 | **검증** — Sonnet 5.5 실호출 1회, 14.3초, 입력 3,122/출력 617 토큰, 약 0.012 USD, 구조화 응답 WAIT |
| 자연 후보 → Claude → NH 전략 주문 | 아래 "전략 실행 관측" 참조 |
| 회귀 테스트 | 기준 1,337 → 신규 포함 **(아래 갱신)** |

## 1. 기존 시스템 확인

기준 브랜치의 해외 패키지(`week04/overseas/`)는 11/10에 M2K/MYM DEMO 두 레그 스모크를 성공했고, 전략 연결(`strategy_run`)은
OOS `DATA_INSUFFICIENT`와 거시 이벤트 증거 게이트 때문에 자연 후보 0·주문 0이었다. 재사용한 것:

- `catalog.py` 실제 계약 탐색, `pair_selection.py` 일별 베타·정수 배분, `demo_risk.py`/`demo_execution.py` 증거금·주문가능수량·순차 두 레그·부분체결 복구,
  `strategy_run.py`/`strategy_execution.py` 원래 Quant 엔진→판단 조정자→실행기 연결, `stream.py`/`market_data.py` 봉 시각 검증.
- Week03 transport·Decimal parser·atomic journal·process lock, Opportunity Engine의 베타·Z·사이징·비용 계산은 변경하지 않았다.

## 2. 거래 상품 검증 (DEMO 실측, 08:54 KST)

읽기 전용 탐색 `discovery_20261112` (계좌 포지션 0·미체결 0, 기준환율 1,343.3 KRW/USD). 12월물 만기가 7일 남은 MCL/QM은 자동으로 1월물로 롤했다.

| 루트 | NH 계약 | 틱 / 틱가치 | 승수 | 통화 | 인도 | 호가(bid/ask, 잔량) | 신규 주문가능수량 | 증거금 USD | 거래시간(NH) |
| --- | --- | --- | ---: | --- | --- | --- | ---: | ---: | --- |
| MCL | MCLF27 | 0.01 / 1 | 100 | USD | 현금 | 85.08/85.10 (1/7) | 107 | 926 | 08:00~07:00 |
| NG | NGZ26 | 0.001 / 10 | 10,000 | USD | 실물 | 3.247/3.249 (5/8) | 29 | 3,367 | 08:00~07:00 |
| QG | QGZ26 | 0.005 / 12.5 | 2,500 | USD | 현금 | 3.245/3.250 (8/19) | 116 | 847 | 08:00~07:00 |
| MGC | MGCZ26 | 0.1 / 1 | 10 | USD | 실물 | 3985.2/3985.4 (1/4) | 45 | 2,209 | 08:00~07:00 |
| SI | SIZ26 | 0.005 / 25 | 5,000 | USD | 실물 | 51.285/51.295 (2/2) | 4 | 23,016 | 08:00~07:00 |
| MNQ | MNQZ26 | 0.25 / 0.5 | 2 | USD | 현금 | 28219.75/28220.75 (3/3) | 21 | 4,634 | 08:00~07:00 |
| MES | MESZ26 | 0.25 / 1.25 | 5 | USD | 현금 | 7608.75/7609.00 (11/7) | 34 | 2,935 | 08:00~07:00 |
| M2K | M2KZ26 | 0.1 / 0.5 | 5 | USD | 현금 | 2848.10/2848.30 (4/6) | 79 | 1,249 | 08:00~07:00 |
| MYM | MYMZ26 | 1 / 0.5 | 0.5 | USD | 현금 | 52565/52567 (2/2) | 59 | 1,692 | 08:00~07:00 |

MHG는 NH `product-detail`에서 유일 행을 찾지 못해 미검증. 모든 상품이 CME Globex 08:00~07:00 KST 응답이므로 한국시간 15~18시 거래는 가능하나,
그 시간대는 시카고 00~03시로 유동성이 얇다(위 잔량 참고). 수수료는 NH 공개 요율 온라인 E-micro 2 USD/편도, 일반 상품 8 USD/편도.

일별 종가 85표본(약 120일) 기준 페어 스크린:

| 페어 (기준/헤지) | beta | R² | 20일 rolling 편차 | 정수 헤지 | 판정 |
| --- | ---: | ---: | ---: | --- | --- |
| MCL/NG | −0.047 | 0.002 | 21.3 | — | NONPOSITIVE_BETA |
| MCL/QG | −0.048 | 0.002 | 19.4 | — | NONPOSITIVE_BETA |
| MGC/SI | 0.502 | 0.719 | 0.18 | 한도 초과 | NO_INTEGER_HEDGE_UNDER_CAP |
| MNQ/MES | 1.499 | 0.863 | 0.17 | 한도 초과 | NO_INTEGER_HEDGE_UNDER_CAP |
| MES/MNQ | 0.575 | 0.863 | 0.12 | 한도 초과 | NO_INTEGER_HEDGE_UNDER_CAP |
| **M2K/MYM** | **0.908** | 0.595 | 0.26 | **2:1, 7,321만원** | ELIGIBLE |

MNQ–MES를 쓰려면 총명목 한도를 약 4.1억원으로 올려야 한다(기존 위험 한도 변경이므로 이번에 하지 않았다).

## 3. QuantHarness 적용 방식

논문의 Indicator/Pattern/Trend/Risk 네 에이전트를 **Claude 1회 호출** 안의 네 항목으로 압축했다.

- `price_features()`가 엔진 이력(완료 1분봉)에서 스프레드 RSI(14), MACD(12/26/9, σ 단위), 5/15/30봉 모멘텀, 20봉 기울기·R², SMA10−SMA30,
  20봉 범위 위치·돌파·반전 플래그, 연속 봉 수, 변동성 비율, 각 레그 수익률·추세·거래량을 결정적으로 계산하고 hash를 남긴다.
- 모델 입력은 계산된 숫자표와 후보 요약(방향·수량·신호 Z·실행 Z·목표 도달 시 조건부 손익·왕복 비용)뿐이다. 뉴스·기업자료 수집은 없다.
- 출력 스키마(`QuantHarnessReview`): indicator/pattern/trend 각 `SUPPORTS_REVERSION|NEUTRAL|AGAINST_REVERSION`, risk `LOW|MEDIUM|HIGH`,
  verdict `FOLLOW_QUANT|WAIT|VETO`, confidence, rationale. 결정 정책은 코드가 고정한다: VETO→REJECT, WAIT→WAIT, FOLLOW_QUANT→ENTER,
  단 risk HIGH 또는 confidence<최소값이면 WAIT.
- 모델은 가격·수량·증거금·목표·손절을 바꾸지 못한다. ENTER 뒤에도 엔진의 `_trade_evaluation`(최신 호가 실행 Z·비용), `StrategyRisk.gate`
  (계좌·증거금·150 USD 손실 상한), 포트의 fresh permit이 그대로 적용된다.

실측: `quantharness_rehearsal.py --llm-env`로 합성 후보 1건을 실제 Sonnet 5.5에 보냈다. 모델은 "z가 5봉 만에 0→2.17로 가속, 돌파·반전봉 없음,
MACD 히스토그램 상승"을 근거로 `WAIT`(risk MEDIUM, confidence 0.72)를 돌려줬고, 엔진은 후보를 유지했다(`native_recheck=waiting`).

## 4. 기본 매매 전략 (유지)

완료 1분봉 60개 수익률 OLS 베타(기준 M2K, 헤지 MYM), 과거 60봉 스프레드 baseline Z, 진입 |Z|≥2.0·목표 0.5·손절 3.5·재무장 1.0,
정수 수량은 기존 `choose_quantities`(헤지 오차 5%, 총명목 1억원). 대회용 창만 바꿨다: 진입 15:00~17:25, 최대 보유 1,800초, 강제 청산 17:55.

## 5. DEMO 주문·체결·청산 실측

| 실행 | 시각(KST) | 결과 |
| --- | --- | --- |
| `smoke-…000438` | 09:04 | 1레그 M2K BUY 2 체결 → 2레그 MYM이 30초 TTL 초과로 로컬 거절 → 자동 청산 체결, 순 −9 USD, 평탄 |
| `smoke-…001006` (`--entry-ttl 90`) | 09:10 | M2K BUY 2 @2847.30, MYM SELL 1 @52538 체결(두 레그 완료) → 청산이 10틱 진입 envelope에 걸려 거절, MYM BUY 청산 2회 미체결·취소(취소 주문은 NH 내역에서 사라짐, F36) |
| `--recover` (수정 후) | 09:15~09:17 | 사라진 취소를 "미체결 0·포지션=원장 체결"일 때만 CANCELLED로 확정, M2K SELL 2 @2849.70, MYM BUY 1 @52579 체결 → RECONCILED, 포지션 0, 손익 대사 PASS |

관측된 사실과 수정:

1. DEMO 게이트웨이 REST 응답이 호출당 약 1초로, 계획 생성→계좌 조회→1레그 체결 확인→2레그까지 30초를 넘겼다. 스모크 `--entry-ttl`(30~120초), 전략 `--candidate-ttl`(기본 30, 대회 90초)로 명시했다. 가격 envelope(기준 중간가 ±10틱)은 그대로다.
2. 청산 주문에 진입 envelope을 적용하면 시장이 움직인 뒤 청산을 거부해 노출만 길어진다. 청산은 전략 경로와 같이 **갱신 호가 1틱 지정가 + 실제 보유 수량**만 검사하도록 바꿨다.
3. 재시작 복구에서 거절된 청산 키(`close-0-0`)가 재사용돼 같은 레그를 다시 청산하지 못했다. 재시도 키에 `-rN`을 붙였다.
4. 체결 대기 10초는 MYM 마켓어블 지정가도 놓쳤다(체결까지 5~15초). DEMO 대기 20초로 올렸다.
5. 공유 상태 폴더가 worktree 상위 폴더 기준이어서 worktree마다 달랐다. git common dir 기준 `D:\PycharmProjects\nh-overseas-demo-state`로 고정했다.

## 6. 전략 실행 관측 (QuantHarness · competition-mode · Paper)

(갱신 예정)

## 7. 내일 대회 실행 계획

[overseas/COMPETITION.md](overseas/COMPETITION.md)의 명령으로 14:45 KST에 시작한다. 당일 탐색·시각 검증(24시간 유효)을 새로 만들고,
`competition.py`가 그 결과로 `strategy_run`을 15:00~17:55 창에 연결한다. `--demo-strategy-orders` 없이 시작하면 Paper다.

한계: OOS 자격·거시 증거 게이트를 명시적으로 끈 구성이므로 수익성은 검증되지 않았다. 15~18시 KST의 M2K/MYM 호가 잔량은 2~6계약 수준이라
마켓어블 지정가도 수십 초 미체결이 날 수 있고, 그 경우 기존 규칙대로 취소·잔량 청산(부분 헤지 해소 비용)이 발생한다.
