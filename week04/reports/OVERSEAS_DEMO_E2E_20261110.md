# 해외 두 레그 DEMO E2E 실측 — 2026-11-10

## 판정

| 항목 | 실측 결과 |
|---|---|
| DEMO_API_E2E_SUCCESS | **성공** — 실제 NH DEMO 두 레그 체결·청산·잔고 대사 |
| STRATEGY_E2E_SUCCESS | **NOT VERIFIED** — API 시험과 구분 |
| 인증 | paper.overseas 자동 발급, DEMO scope S 확인 |
| 상품 | M2KZ26 2계약 / MYMZ26 1계약, 만기 2026-12-18 |
| 주문 / 접수 | 4 / 4건 |
| 진입 체결 / 청산 체결 | 각 2건, 각 3계약 |
| 실제 부분 체결·취소 관측 | 0건. 중간 상태가 전혀 없었다는 보장은 아님 |
| 최종 계좌 | 포지션 0계약, 미체결 0건, 당일 주문 4건 |
| 최종 독립 재조회 | 18:53:39 KST, 읽기 전용 |
| 실현 매매손익 / 수수료 / 순손익 | +1 / 12 / **-11 USD**, 예탁자산·결제손익·비용 증감과 일치 |
| 자연 후보 / 실제 Claude | 생성 0 / 호출 0. 시각 검증에서 관측 차단 |
| 테스트 | 기준 919 + 신규 91 = **1,010 passed, 491 subtests passed** |

실제 실행 ID는 `smoke-20261110T093801-59e4a1`이다. `smoke:` candidate ID를 사용해 정상 전략 후보와 구분했다. 브로커 주문번호·체결 ID·계좌 값·개별 체결 원장은 로컬에만 보관하며 이 문서에는 집계만 공개한다. 단일 시험의 손익은 전략 성과 추정치가 아니다.

## 보존과 수정 범위

출발 커밋은 `3ee56d69fc247e0cb17d66ca77fa9cd8a5bdca6b`, 새 브랜치는 `feat/week04-overseas-demo-e2e`다. 별도 worktree에서 작업했다. `fix/week04-error-fix`, 이전 해외 브랜치, 원래 작업 폴더의 README/week02 수정과 미추적 앱·자료를 보존했다.

이번 변경에서 `week03/`, `week04/trading/Opportunity Engine/`, `week04/trading/llm_decision/` 소스 diff는 **0**이다. 기존 Quant의 계산·비용 검증·후보·TTL·국내 주문 로직을 바꾸지 않았다. 새 파일은 해외 패키지와 전용 테스트에 있다. 기존 해외 파일 수정은 read-only 조회 2종 추가, 선택 페어 시각 교정, RSS 1.0/RDF 수집과 소스 주입, 의존성/안내 문서다.

Week03 transport·Decimal parser·durable atomic write·process lock을 재사용했다. 기존 MCL 거래나 MES 단일 계약 왕복을 두 레그 성공의 근거로 삼지 않았다. 이번 성공은 별도 실행의 4개 실제 주문·체결·청산·계좌 대사 결과다.

## 페어 선정

NH 마스터에서 2026-12 월물을 찾고 NH 상세 정보, 만기, 거래시간, 양 방향 주문 가능 수량, 호가, 분봉·일봉을 실제로 조회했다. CME 규격과 승수/틱/결제 방식을 대조했다. MYM의 상장 거래소는 CBOT이나 NH 조회/주문 라우팅은 FCME/CME로 제공된다. 이를 추측 코드로 대체하지 않았다.

모든 베타는 **기준 상품 수익률 = beta × 헤지 상품 수익률 + 잔차** 방향이다. 회귀 방향을 바꾸면 추정 오차가 달라져 역수 관계가 아니다. 두 방향과 1~30계약 조합을 모두 열거한 뒤 계약 수·명목금액·위험·호가 조건으로 API 시험 대상을 골랐다.

| 기준 / 헤지 | 일별 beta | 판단 |
|---|---:|---|
| MYM / M2K | 0.655815 | 한도 내 5% 정수 헤지 없음 |
| **M2K / MYM** | **0.903749** | **2:1 가능**, 최초 얕은 호가 측정은 보존; 주문 전 충분한 실제 수량 재확인 |
| MES / MYM | 0.854994 | 한도 내 5% 정수 헤지 없음 |
| M6E / M6B | 0.772926 | 필요한 계약 조합이 한도 초과 |
| MNQ / MES | 1.491096 | 최소 두 레그부터 한도 초과 |
| MCL / QM | 0.999894 | 실제 크기에 맞는 5:1 헤지가 한도 초과 |
| M6E / MCD | 0.731794 | 2:3, 약 6,694만원·오차 3.34%; 실제 Paper에서 stale/skew 때문에 지속 실행 부적합 |
| M6A 포함 조합 | 조합별 | rolling beta 불안정 등으로 차단 |
| MSF 포함 조합 | UNKNOWN | 유효 일별 샘플 부족 |

M2K/MYM 완료 일별 수익률 85개(7/13~11/09), R² 0.592692, 20일 rolling beta 0.729137~0.972860, 최대 상대편차 19.32%다. 이는 최소 시험의 노출 헤지 진단이다. 일별 공적분 p=0.432871, 잔차 ADF p=0.628730으로 수렴 근거를 확정하지 못했다. 25개 일별 OOS 잔차 표준편차는 0.009146이며 **intraday OOS 거래손익·독립 수렴 에피소드는 UNKNOWN/0**이다.

실제 진입 평균가격으로 재계산한 헤지 오차 **2.22275%**, 총명목 **74,379,124.8 KRW**로 기존 한도를 통과한다. NH 예수금의 당일 USD/KRW 기준환율 1355.7을 사용했고 조회 시각을 기록했다. 거래 가능한 현물환 호가로 주장하지 않는다. NH 공개 개시증거금은 M2K 1,246×2 + MYM 1,694 = **4,186 USD**이며 실제 모의계좌 가용금액·양 방향 주문 가능 수량을 별도로 확인했다. 실제 모의 증거금률은 홈페이지 실계좌 수치와 다를 수 있어 공개 수치만으로 승인하지 않았다.

## Paper와 실제 주문

FX Paper의 stale/skew 실패 기록을 보존했다. 호가 TTL 5초와 진입 skew 2초를 낮추지 않았다. 이미 청산한 레그의 오래된 호가가 남은 레그 청산까지 막는 문제는, 청산할 실제 상품만 현재 호가/보유 수량으로 검사하도록 수정했다.

M2K/MYM 실제 호가 + Paper는 2개 진입과 2개 청산, 가상 잔량 0을 확인했다. 가상 순손익은 -17 USD이며 NH 주문은 0건이다. 이어진 첫 DEMO 실행 시도는 로컬 사전 검사에서 거절되어 wire 주문 0건으로 종료됐다. 해당 시도의 세부 거절 코드는 당시 기록되지 않아 원인을 확정하지 않으며, 이후 로컬 거절 코드와 최종 지정가의 durable 기록을 보강했다.

실제 성공 실행에서는 먼저 MYM의 체결을 확인한 후 M2K를 제출했다. 서버 기록상 전체 진입부터 마지막 청산까지 18:38:12~18:38:44 KST다. 접수·체결을 구분했고 최종 잔고/미체결·예수금 대사를 확인했다. 18:53:39에 다시 조회해 포지션 0, 미체결 0, 당일 주문 4건을 확인했다. 추가 주문은 하지 않았다.

모든 주문은 가격 제한이 있는 지정가다. 시험 전에 기록한 가격 범위 손실 한도는 비용 포함 42 USD이며 **미체결 포지션의 gap 손실까지 보장하는 한도는 아니다**. 실제 가격은 정해진 범위 내였고 최종 순손익은 -11 USD다. 실제 주문 가격과 서버 평균 체결가격은 로컬 원장에서 확인 가능하다. Paper와 실제 실행은 시각/가격이 다르므로 -17 vs -11을 체결 우열이나 전략 성과로 해석하지 않는다.

부분 체결, 둘째 레그 거절, 취소 중 체결, timeout 후 접수, 중복 응답, 단절·재시작 복구, 청산 중 부분 체결과 잔고 불일치는 오프라인 테스트로 검증했다. 이번 실서버 실행에서는 해당 장애를 의도적으로 만들지 않았다. 실제 O1 websocket은 연결하지 않았으며 REST 조회가 체결/잔고의 판단 근거다.

## 이벤트 복구와 전략 차단

- BLS 공식 RSS, 발표 원문, 일정: **HTTP 403 유지**. GET, 유한 timeout, 공식 URL만 사용했다. 우회하지 않았다.
- BLS Public API v1/v2: **HTTP 200 / REQUEST_SUCCEEDED**. v1은 공개 무등록 경로다. 월별 관측과 수정 여부를 첫 수집 시각/버전으로 보존하지만 발표 시각·vintage가 없어 **발표 자료를 대체하지 않는다**.
- Fed: 6건 검증, COMPLETE.
- ECB: 신뢰 CA bundle로 TLS 검증을 유지하면서 접속 복구. 8건 확인, 7건 격리, PARTIAL.
- BoC: 공식 RSS 1.0/RDF 지원 후 2건 검증, COMPLETE.
- 상품별 발표 일정의 완전한 수집 및 명시적인 NOT_APPLICABLE 규칙은 미완성이다. 필수 실패/부분 검증을 COMPLETE로 바꾸지 않았다.

M2K/MYM 분봉 시각을 200초 동안 각 19개 snapshot으로 검사했다. 두 상품 모두 3회 분 전환과 닫힌 봉의 안정화를 관측했고 닫힌 봉 수정은 없었다. 그러나 2초 허용 밖 label 차이가 M2K 1회, MYM 2회 있어 `NOT_VERIFIED`다. 후속 원본 OpportunityEngine 관측기는 `CLOCK_UNVERIFIED`에서 중단했다. 따라서 유효한 장중 beta/Z는 **UNKNOWN**, 자연 후보 생성 0이며 이것은 장중에 신호가 없었다는 결론이 아니다.

이번 실제 Claude 호출·토큰·비용은 모두 0, 응답 지연은 N/A다. FOLLOW_QUANT/VETO/PENDING 모두 0이다. 승인된 Sonnet 5.5 설정과 이전 실제 판단 검증은 보존했다. 데이터·이벤트 게이트를 우회해 호출하거나 정상 전략 주문을 만들지 않았다. 새 페어의 전략 실행 연결은 검증된 intraday qualification과 이벤트 정책/모델 입력 범위를 마련한 뒤 수행해야 한다.

## 테스트와 다음 단계

```powershell
python -m pytest -q week04/tests 'week04/trading/Opportunity Engine/tests' --tb=short
```

출발 브랜치에서 **919 passed / 491 subtests**를 재현했다. 최종 동일 범위는 **1,010 passed / 491 subtests**, 41.12초다. 신규 파일의 91개 테스트가 추가됐고 기존 테스트는 변경하지 않았다. 중간 C: 디스크 부족에 따른 SQLite 오류는 실제 실패로 확인했고, D: 임시 경로로 전체 재실행했다. 기대값이나 위험 기준을 완화하지 않았다.

우선순위는 (1) 분봉 label 지연/시각 근거와 다일 intraday 데이터 확보, (2) 비용을 포함한 독립 수렴 에피소드 및 OOS 검증, (3) 공식 일정·BLS 발표 원문 확보와 상품별 완전성 검증, (4) 해당 페어의 Claude/전략 승인 어댑터 연결, (5) 실제 O1/부분 체결·취소·장애 복구 운영 시험이다. 정상 전략의 DEMO E2E는 이 조건을 만족하기 전 **NOT VERIFIED**다.

명령·상태 파일·복구·킬스위치 설명은 [운영 안내](../overseas/DEMO_E2E.md), 민감정보를 제외한 수치는 [집계 JSON](../validation/overseas_demo_e2e_20261110.json)을 참고한다.

공식 기준: [CME Micro E-mini FAQ](https://www.cmegroup.com/articles/faqs/micro-e-mini-equity-index-futures-frequently-asked-questions.html), [CME FX Guide](https://www.cmegroup.com/markets/fx/fx-product-guide), [NH 수수료](https://www.futures.co.kr/content/Getcontent.do?content=3000167), [NH 증거금](https://www.futures.co.kr/content/Getcontent.do?content=3000017), [NH 모의거래 안내](https://www.futures.co.kr/content/Getcontent.do?content=3000053), [BLS Public API 안내](https://www.bls.gov/developers/).
