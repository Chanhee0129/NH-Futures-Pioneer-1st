# DATABENTO_COST_QUOTE — CME 계열 데이터 비용 견적 (Phase 2, 구매 안 함)

작성 2026-11-29. **계정 생성 0, API 키 0, 다운로드 0, 결제 0.** 사용자 지시로 Databento·해외 유료 데이터 구매는 보류됐다. 이 문서는 견적 기록이다.

## 1. 출처와 방법

| 항목 | 출처 (2026-11-29 조회) |
|---|---|
| 견적 | Databento 요금 페이지(databento.com/pricing)의 공개 견적 요청 `POST api.databento.com/v0/batch/quote_job` — 로그인 없이 웹사이트가 보여 주는 것과 같은 견적. 공식 `Historical.metadata.get_cost()`는 같은 계산을 사용자 키로 하는 것으로, 최종 확인은 키 발급 후 get_cost로 한다 |
| 단가 | `databento.com/api/v0/dataset/schema/GLBX.MDP3?unit_price=true`: ohlcv-1d **$190/GB**, statistics **$1/GB**, definition **$1.7/GB**, trades $28/GB (비압축 DBN 바이트 기준) |
| 요금제 | `.../service_offerings/cme`: Standard **$199/월**(1개월 약정, 셀프서비스), Plus $1,750/월(12개월), Unlimited $4,500/월(12개월) |
| 무료 크레딧 | 신규 가입 **$125**, 과거 데이터 또는 요금제 첫 달에 사용, 6개월 후 만료, 팀당 1회 (Databento FAQ) |
| GLBX.MDP3 제공 시작 | **2010-06-06** (요금제 `history_from`). 2017-05-21 이전은 FIX 파일 기반으로 수집 타임스탬프 없음 |
| 재현 | `python -m futures_alpha_graph.track1.databento_quote` (응답은 git 제외 캐시에 저장) |

모든 견적 응답의 `standard_plan_cost_usd`가 **0**이었다. 즉 Standard 요금제($199/월)에는 아래 요청이 모두 포함된다(16년 이상 L0 = OHLCV 1초~1일, definition, statistics, status).

## 2. NH 거래 가능 CME 계열 상품 매핑

NH 해외 CME 계열 77개 중 67개를 Globex 루트로 매핑했다(NH 연결 시리즈가 ERROR인 나노 지수 4개, NOK/SEK, Bloomberg 신용 4개는 NH에서 조회 불가로 제외).
NH 코드와 Globex 코드가 다른 상품: **KW→KE**(KC HRW 밀), **DA→DC**(Class III 우유), **FF→ZQ**(30일 연방기금), **MSI→SIL**(마이크로 은). 이 네 개는 NH 코드로 조회하면 데이터가 0이라 매핑이 필요함을 견적으로 확인했다.

## 3. 비용 (USD, 2026-11-29 견적)

`all_contracts` = 부모 심볼 `ROOT.FUT`(모든 개별 월물 + 거래소 스프레드). `cont v.0+v.1` = 거래량 기준 주력·차주력 연속(Databento 연속 가격은 롤 조정 없는 원 가격).

| Universe | 루트 수 | 기간 | 전 월물 ohlcv-1d | 전 월물 statistics | 전 월물 definition | **전 월물 합계** | **연속 v.0+v.1 합계** | n.0+n.1 | c.0+c.1 |
|---|---|---|---|---|---|---|---|---|---|
| NH CME 전체 | 67 | 2021–2026 | 29.74 | 31.85 | 73.50 | **135.10** | **6.60** | 6.57 | 6.03 |
| NH CME 전체 | 67 | 2011–2026 | 64.06 | 61.85 | 156.55 | **282.46** | **13.56** | 13.49 | 12.45 |
| NH CME 전체 (노출군당 1개) | 49 | 2011–2026 | 60.24 | 51.02 | 120.31 | 231.57 | 10.30 | 10.25 | 9.31 |
| NH CME 원자재 | 27 | 2011–2026 | 49.43 | 50.66 | 129.77 | 229.86 | 5.76 | 5.70 | 4.98 |
| NH CME 원자재 (노출군당 1개) | 21 | 2021–2026 | 19.41 | 20.68 | 41.22 | 81.31 | 2.05 | 2.03 | 1.73 |
| NH CME 원자재 (노출군당 1개) | 21 | 2011–2026 | 46.71 | 41.45 | 93.92 | 182.08 | 4.77 | 4.72 | 4.11 |
| 원 논문형 원자재 (NH 21 + BZ·ALI·HRC·LBR·CSC·UX) | 27 | 2011–2026 | 51.24 | 51.56 | 144.53 | 247.33 | 5.32 | 5.21 | 4.61 |

상품별 금액: [DATABENTO_COST_BY_ROOT.csv](DATABENTO_COST_BY_ROOT.csv), 연속 견적: [DATABENTO_COST_CONTINUOUS.csv](DATABENTO_COST_CONTINUOUS.csv), 요약: [DATABENTO_COST_ESTIMATE.csv](DATABENTO_COST_ESTIMATE.csv).

해석:
- **주력·차주력 연속(v.0/v.1)만이면 2011–2026 전체가 약 $14** — 무료 크레딧 $125 안이다.
- 전 월물(기간구조 전체 + 만기·상장일 정의)은 2011–2026 약 $282. definition이 절반 이상인데, 부모 심볼이 스프레드 정의까지 포함하기 때문이다. ohlcv-1d + statistics만이면 약 $126(크레딧과 비슷).
- **Standard 요금제 한 달($199, 크레딧 적용 시 순 $74)이면 위 전부가 포함**된다. 1분봉(OHLCV-1m)도 포함되어, 분봉 거래량 × 가격 합으로 거래대금을 재구성할 수 있다.

## 4. 실제 거래대금과 현물 (항목 7)

| 방법 | 비용 | 성격 |
|---|---|---|
| Databento trades(틱 체결) | ES 2021–2026만 $880, CL $541 (견적) | 정확한 거래대금. 전 Universe는 수천 달러 |
| Databento OHLCV-1m 합산 | 사용량 과금 ES 연속 2011–2026 $20, Standard 요금제 포함($0) | 분 단위 가격 × 거래량 합 — 실측에 매우 가까운 재구성(근사임을 표시해야 함) |
| Massive Basic `dollar_volume` | $0 (사용자 기존 키) | 계약별 실측 거래대금, 단 2024-12-02 이후, 개인 용도 |
| NH 해외 | — | 일봉에 거래대금 없음(분봉 `cum_trd_amt`만 당일) |

추가로 확인한 무료 현물(실제 내려받아 확인, git 제외 저장): FRED Nikkei 225(1949~), DJIA(최근 10년), Cboe VIX(1990~), FRED BRL(DEXBZUS), EIA NY Harbor RBOB·난방유 현물, FRED SOFR·연방기금·3개월 국채(금리선물 내재금리 비교용). LBMA 금 고시가는 FRED에서 삭제됨(404). 금속·곡물·축산은 공식 무료 일별 현물이 없다.

## 5. API 키 발급 방법 (사용자가 직접)

1. https://databento.com/signup 에서 가입(결제 정보 요구 여부는 공개 문서에서 확인 못 함).
2. 포털 → API Keys → "Create a new key" → 이름 입력 → Create.
3. 키는 이 저장소의 git 제외 파일(예: `secrets/databento.env`, `DATABENTO_API_KEY=`)에 직접 입력. 채팅에 붙여 넣지 않는다.
4. 키가 생기면 `metadata.get_cost`로 위 견적을 재확인한 뒤, 실제 다운로드는 사용자 승인 후에만 진행한다.
