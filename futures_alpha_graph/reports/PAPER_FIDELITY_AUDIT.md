# PAPER_FIDELITY_AUDIT — 원 논문과 현재 구현 비교

- 대상 논문: *Large Language Models and Futures Price Factors in China* (arXiv 2509.23609v1, doi 10.1002/fut.70061)
- 작성: 2026-11-29 (Overnight Research Phase). 추가 LLM 호출 0회, NH 주문 0건.
- 근거 산출물: `artifacts/paper/b1_audit.json` (Table B1 40개 행별 분류), `artifacts/audit/paper_audit.json`,
  `factors/paper_factors.py`, `research/track_a.py`, `configs/overnight_tracks.json`, `configs/overnight_universe_v2.json`
- 원칙: 논문 본문에서 확인되지 않은 수식·방법은 추측으로 채우지 않고 **가정(ASSUMED)** 또는 **재현 불가**로 기록한다.

## 1. 항목별 비교

| 항목 | 원 논문 | 현재 구현 (Track A, universe-v2) | 판정 |
|---|---|---|---|
| 데이터 기간 | 중국 상품선물, 수년 일봉 (IS/OOS 분리) | 해외 OV: 2022-08-23~2026-11-27 (NH 일봉, 상장 월물 이어붙임), 국내 KR: 2021-12-27~2026-11-27 (NH 연결선물 cidx_yn=1, 1,201 세션) | 기간은 유사한 수년 규모. 시장은 다름 |
| 연구 대상 | 중국 상품선물 횡단면 | OV 51개(노출군당 1개), KR 13개 (국내·해외 분리) | **변형** (시장·상품 다름) |
| 사용 변수 | OHLC, 거래량, 거래대금, 미결제약정, 현물·베이시스 등 | NH 일봉 OHLCV. 해외 거래대금 없음 → `volume×close×multiplier×FX` 대리변수. 미결제약정·현물·베이시스 없음 | **부분** (OI/현물 의존 팩터 재현 불가) |
| Factor 계산식 | Table B1 40개 (LLM 생성, 자연어 설명) | DSL 수식으로 구현, 행별 분류(아래 2절) | 2절 참조 |
| 정규화 | "normalize" (창 길이 미명시) | 60일 시계열 z-score (사전 등록 가정). 20일 결과는 사후 민감도로만 별도 보관 | **가정** |
| 신호·수익률 정렬 | t일 팩터 → t+1 수익률 | t일 종가 이후 신호 → t+1 시가 체결, 시가-시가 수익률 (주 결과), 종가-종가는 참고 | 보수적 변형 |
| 포트폴리오 | 상위 10% Long / 하위 10% Short, 단일·복수 팩터 | 동일: k = max(1, floor(0.1·n_eligible)), 레그 내 동일가중 (논문 가중 미명시 → 가정) | 재현 (가중 가정) |
| Long-only / Long-short | 둘 다 보고 | 둘 다 보고 (LO, LS) | 재현 |
| Static / Dynamic | Static(전 기간 극성) / Dynamic(시점별) | Static: 학습 구간 평균 순수익 부호. Dynamic: 거래 시점 이전 실현 수익 부호 (시가-시가 2세션 지연) | 재현 (미래정보 차단 강화) |
| 극성 결정 | 논문 기준 | 해당 시점 이전 데이터만 사용 (static은 train만) | 재현 |
| 거래비용 | 0.025% (편도/왕복 미명시) | C0 0, C1a 0.025%/편도, C1b 0.0125%/편도(=0.025% 왕복), C2 NH 수수료, C3 수수료+호가+슬리피지, C4 adverse | 확장 |
| 체결 시점 | 일봉 종가/시가 (명확치 않음) | 다음 세션 시가 | 보수적 |
| 리밸런싱 | 일 단위 | 일 단위. 동일 포지션 유지 시 재진입 비용 없음 (회전율 기반 비용) | 재현 |
| 계약 승수·정수 계약 | 다루지 않음 (연속 비중) | 연구용 연속 비중 + $1M 정수 계약 시뮬레이션(`contracts_C3`) 분리 | 확장 |
| 수익률 분모 | 명목 기준 (추정) | 레그 총 명목(gross notional) 대비 일 수익률 | 가정 |
| 연환산 | 명시 없음 | **CAGR과 산술 연환산을 분리 보고** (3절) | 수정 |
| IPCA-5 | 비교 모델로 사용 | 자체 ALS 구현 IPCA-1~5, 팩터 포트폴리오 알파 회귀 | 재현 (구현 세부 가정) |
| IS / OOS | 시간순 분리 | OV: train ~2026-06-30 / validation 2026-07-01~10-21 / **retrospective** 2026-10-23~11-27. KR: train ~2025-06-30 / validation 2025-07-01~2026-06-30 / test 2026-07-01~11-27 | 재현 (단, 개방된 holdout은 retrospective) |

## 2. Table B1 40개 팩터 분류

| 분류 | 개수 | 의미 |
|---|---|---|
| REPRODUCED (정확 재현) | 2 | CMDI, LPAI — 본문 설명대로 구현 (LPAI는 거래대금 대리변수 사용) |
| REPRODUCED_ASSUMED (가정 기반) | 8 | 결합 가중·정규화 창 등 미명시 부분을 가정으로 채움 |
| VARIANT (변형) | 7 | 현물/베이시스 등 없는 구성요소를 제거하고 나머지만 사용 |
| NOT_REPRODUCIBLE (재현 불가) | 23 | 미결제약정·현물가격·프리미엄·외부 데이터 필요 → 계산하지 않음 |

- 행별 근거(논문 설명, 필요 입력, 구현 수식, 구현 메모)는 `artifacts/paper/b1_audit.json`에 40행 모두 기록.
- **어느 팩터도 "논문 결과 재현 성공"으로 보고하지 않는다.** 정확 재현 2개도 시장·변수 차이 때문에 성과 비교 대상일 뿐이다.
- 거래대금 대리변수 문제: `volume/amount = 1/(계약 명목)`이 되어 MMLI의 유동성 항은 사실상 계약 크기 항(순위상관 0.9998)이고,
  LPAI의 거래대금 모멘텀은 거래량 모멘텀과 거의 같다(0.998). 두 팩터는 proxy로만 표시한다.

### 60일/120일 창 데이터 부족 문제 (Overnight에서 해결된 부분)

v1 paper track은 2026-07 이후 분봉에서 만든 일봉(53일 학습)만 써서 60일 정규화 팩터 10개가 FORMULA_INVALID였다.
이번에는 계산 창을 바꾸지 않고 **NH 일봉 장기 이력을 확보**해 해결했다 (warm-up과 평가 구간 분리).

| 상태 (B1) | v1 (60일, 53일 학습) | v1 사후 20일 민감도 | Track A OV (60일, 960일 학습) | Track A KR (60일, 855일 학습) |
|---|---|---|---|---|
| VALID | 7 | 17 | 17 | 17 |
| FORMULA_INVALID | 10 | 0 | 0 | 0 |
| NOT_REPRODUCIBLE | 23 | 23 | 23 | 23 |

20일 결과는 holdout을 본 뒤 계산한 사후 민감도이므로 증거로 쓰지 않는다 (`paper_audit.json` note).

## 3. 연환산 수익률이 −100% 미만으로 나온 사례

v1 보고서의 "연환산 수익률"은 **산술 연환산** `mean(daily) × 252`였다. 일 평균 수익률이 −0.4%를 넘게 나쁘면
이 값은 −100% 아래로 내려간다 (예: 26일간 매일 −3% → 산술 −756%). 이는 계산 오류가 아니라 정의 차이이며,
복리 기준으로는 원금 이상 잃을 수 없다.

- 수정: `backtest/portfolio.py::perf()`가 `ann_return`(산술)과 `cagr = (∏(1+r))^(252/n) − 1`(복리, ≥ −100%),
  `total`(단순합)과 `total_compound`(복리)를 함께 반환한다. 최대낙폭도 복리 자산곡선 기준.
- 로그수익률 합산 문제: 포트폴리오 수익률은 레그별 **단순수익률**(`expm1(log return)`)을 가중합해야 한다.
  `run_portfolio(..., simple=True)`로 수정했고 `tests/test_overnight.py::test_simple_return_aggregation`으로 검증.
- 보고서·웹사이트의 주 지표는 CAGR과 Sharpe이며, 산술 연환산은 비교용으로만 표시한다.
- 회귀 테스트: `test_cagr_bounded_while_arithmetic_can_go_below_minus_100`.

## 4. 논문 대비 결과 비교 (요약)

| 지표 | 원 논문 (중국 상품선물) | 현재 연구 (NH, Track A) |
|---|---|---|
| LLM 팩터 단일 성과 | 다수 팩터가 유의한 양의 수익 보고 | OV validation C3: B2(LLM) LS 중앙값 Sharpe −0.09, 20개 중 9개만 양수. KR validation C3 LS 중앙값 −0.11 |
| 복수 팩터 | Dynamic 조합이 우수 | OV/KR 모두 static·dynamic 부호가 기간마다 뒤집힘 (TRACK_A_REPORT 참조) |
| IPCA 대비 알파 | 유의한 알파 보고 | IPCA-5 대비 알파 대부분 비유의 (abs(t)<2) |
| 비용 민감도 | 0.025%에서 견고 | C1·C3에서는 일부 양수 유지, C4(adverse)에서는 모든 팩터·조합 음수 |

결론: 논문 방식에 최대한 가깝게 구성해도 NH 상품군에서는 LLM 팩터의 일관된 초과성과를 확인하지 못했다.
차이의 원인으로 (1) 시장·상품 구성 차이, (2) 미결제약정·현물 변수 부재로 23개 팩터 재현 불가, (3) 상품 수가
적어 십분위가 사실상 상·하위 1~5개 상품이라는 점(OV 편입 수: 학습 평균 3.6 → validation 29.1 → retrospective 51;
KR 13개)을 분리해 기록한다.
