# DATA_ACQUISITION_COST_ESTIMATE — 유료 데이터 필요 범위와 비용

결제·계정 생성은 하지 않았다. 아래 금액은 **실제로 확인한 값만** 적고, 확인하지 못한 값은 UNKNOWN으로 둔다.

## 1. 무엇이 부족하고 어디서 채울 수 있나

| 부족분 | 필요한 범위 | 무료로 가능한 범위 | 유료 후보 |
|---|---|---|---|
| 차주력·전 월물 이력 (기간구조, 롤 수익률) | NH 연구 대상 주력 상품(해외 약 100개, CME 계열 중심) × 2011–2026 일봉 | Massive Basic: CME 계열 2024-12 이후, 개인용 / EIA: 에너지 4개 1–4번 월물 | Databento CME(GLBX.MDP3) 일봉·통계 스키마; Massive 상위 등급; CME DataMine |
| 실측 거래대금 | 같은 범위 | Massive Basic `dollar_volume` (2년) | Databento trades → 집계, 또는 공급원의 거래대금 필드 |
| 해외 미결제약정 | 같은 범위 | 없음 | Databento statistics 스키마, CME DataMine |
| 금·은·구리 현물 | 3개 노출군 일봉 | 없음 (LBMA 삭제, 구리 월간만) | LBMA 라이선스, LME 데이터 |
| 곡물 현물 | 4–5개 노출군 | USDA 지역 현금가(주간) — 단일 일간 현물 아님 | 데이터 공급사 |
| 국내 만기 계약·지수 현물 | KOSPI200·KOSDAQ150·국채·통화 | KRX Data (등록, 비상업) — 사용자 등록 필요 | — |
| Eurex·HKEX·SGX·ICE 2021 이전 | 해당 상품 | 없음 | 각 거래소 역사 데이터 |

## 2. 확인한 가격 정보

| 공급원 | 확인된 사실 | 정확한 비용 |
|---|---|---|
| Databento | 신규 가입 시 $125 무료 크레딧 (GLBX.MDP3 데이터셋 페이지, 2026-11-29 확인). 이용량 기반 과금 | **UNKNOWN** — 요금표가 클라이언트 렌더링. 계정 생성 후 `metadata.get_cost(dataset="GLBX.MDP3", schema="ohlcv-1d"/"statistics", symbols=..., start="2011-01-01")`로 정확한 견적 산출 필요 |
| Massive | Futures Basic $0 (개인용, 약 2년). 정적 가격 페이지에서 선물 상위 등급 금액은 읽지 못함 (주식 등급 $199/월 등만 노출) | **UNKNOWN** (선물 상위 등급) |
| CME DataMine, ICE, Eurex, JPX, HKEX, SGX | 견적 방식 | **UNKNOWN** |
| Bloomberg / LSEG / Wind | 구독 | **UNKNOWN** (대학 단말 접근 미확인) |

## 3. 권장 구매 범위 (사용자 결정 사항)

가장 작은 유효 범위는 **CME 계열 주력 상품의 2011–2026 전 월물 일봉 + 통계(정산가·미결제약정)**이다. 일봉은 데이터량이 작아
$125 크레딧 안에 들어갈 가능성이 있으나, 견적 전에는 단정하지 않는다. 결제나 계정 생성은 사용자 승인 후에만 진행한다.
