# 4주차 · Cost-Aware Adaptive Spread Trading (국내 선물)

> **결론 (2026-11-12, run `ca_20261112_115610`)**
> 기존 Z-score 스프레드 전략의 검증 오류(베타 불일치·분봉 공백·Z 정의·손실 한도)를 고치고, 상품쌍을 9개로 넓혀 **거래비용을 뺀 조건부 기대손익**으로 다시 평가했다.
> 평가 가능한 38개 상품쌍·전략 조합 가운데 **표본 외에서 비용을 넘는 조합은 없었다.** 상품쌍을 확정하지 않고 `SHADOW`를 유지한다.
> 개선된 것은 수익률이 아니라 **손실 위험**이다: 기존 백테스트의 표본 외 3건 −858,589원이, 엔진과 같은 정의로 맞춘 뒤에는 0건이 된다.
> 전략 신호에 의한 DEMO 주문은 0건이다. 주문 경로는 오전에 삼성전자–미니코스피200 12월물로 1회 실증했다(전략 거래 아님, −113,981원).
> **장 마감까지의 운영(19장):** `SHADOW`로 15:32까지 운영했고 전략 주문은 끝까지 0건이다. 13:40에 운영자 승인 검증 거래를 1회 더 실행해(−82,257원, 전략 성과 제외) 주문·체결·보유·청산·계좌 대사의 증거를 남겼다. 15:34 계좌 조회에서 보유 0·미체결 0, 계좌 현금 변화 −196,238원과 계산 손익 −196,239.11원이 일치한다.

- 최종 보고: [results/cost_aware/final_report.md](results/cost_aware/final_report.md)
- 오전 작업(LLM Quant Researcher·팩터 DSL·DEMO 주문 경로 검증) 보고서: [LLM_FACTOR_REPORT.md](LLM_FACTOR_REPORT.md)
- 엔진 운영: [ENGINE_OPERATIONS.md](ENGINE_OPERATIONS.md) · [PIPELINE_RUN.md](PIPELINE_RUN.md)

---

## 1. 전략 목표

**국내 선물 상품쌍 탐색 → 수학적 관계 분석 → 전략 후보 → 조건부 순기대손익 검증 → 상품쌍·전략 선정 → NH 국내 DEMO 주문·체결·청산 → 수익성 평가**를 한 흐름으로 구현한다.

고정 Z-score 임계값 대신 "지금 이 신호·시장 상태·계약 수량으로 실제로 거래하면 기대되는 원화 순손익" `E[NetPnL | x]`를 추정해, 그 값과 보수적 하한이 모두 양수일 때만 진입한다. 검증에 실패하면 주문하지 않는다.

## 2. 기존 전략 실패 원인

저장된 결과 파일에서 기준값이 그대로 재현된다(오늘 호가단위, 슬리피지 0.5틱, 표본 외).

| 상품쌍 | 거래 수 | 비용 차감 전 | 비용 차감 후 |
|---|---:|---:|---:|
| 삼성전자–미니코스피200 | 3 | −322,000원 | −858,589원 |
| 삼성전자–SK하이닉스 | 2 | −260,000원 | −649,190원 |
| SK하이닉스–미니코스피200 | 28 | −1,565,000원 | −4,697,491원 |

원인을 두 층으로 나눴다.

**(가) 경제적 원인 — 고쳐지지 않는 것**
- 삼성전자 주식선물 호가단위가 20만원 위에서 500원(약 24bp). 미니 1계약 + 삼성전자 17계약 왕복비용 182,399원(50.3bp) 대 Z=2 전형적 되돌림 27bp.
- 비용을 빼기 전에도 표본 외 손익이 음수(−322,000원). 신호 자체가 표본 외에서 약하다.

**(나) 검증 오류 — 이번에 고친 것 (P0)**

| 문제 | 실측 | 수정 |
|---|---|---|
| 베타 불일치 | 백테스트는 직전 5세션 5분 수익률(11/11 1.030), 엔진은 일별 20개 OLS(1.175) | 추정기를 [`opportunity/hedge_beta.py`](<Opportunity Engine/opportunity/hedge_beta.py>) 하나로 통합. 엔진과 백테스트가 같은 함수 사용 |
| 분봉 공백 | 10/15·11/06 전 종목 29분 누락(395봉 중 366봉). 12월물은 거의 매일 무체결 분 누락. 기존 패널은 공백 양쪽을 연속 봉으로 처리 | 세션을 1분 격자에 올리고 누락 분은 빈 행으로 둠. 롤링 통계는 창의 75% 이상이 있을 때만 계산 |
| Z 정의 차이 | 엔진은 현재 봉을 **직전** 60봉과 비교, 백테스트는 현재 봉을 창에 포함 | 백테스트를 엔진 정의로 통일 |
| 엔진 기준선 | 엔진은 "최근 60개 봉"을 써서 봉이 폐기되면 창이 60분보다 길어짐 | `baseline_min_coverage` 설정 시 실제 60분 창 사용, 창이 비면 신호 없음 |
| 손실 한도 | 백테스트에 거래당·일일 한도 없음 | 계획 손실(손절 거리 + 왕복비용)이 30만원을 넘으면 진입 거부, 일 실현손실 60만원 도달 시 신규 진입 중단. 실시간도 동일(감독 프로세스가 실행 중에도 중지) |
| 월물 | 연구는 11월물, 주문은 12월물 | 세션별 연구 월물과 주문 월물을 [contract_map.csv](results/cost_aware/contract_map.csv)에 기록. 스프레드는 세션마다 기준을 다시 잡아 월물 교체 갭이 들어가지 않음 |

**일치 검증**: 오늘 실시간 원장 119봉을 엔진 클래스와 백테스트 코드로 각각 재생 → Z-score 최대 차이 2.2e-15, 진입 구간 판정 불일치 0건 ([engine_parity.json](results/cost_aware/engine_parity.json)).

비용 게이트를 풀거나 임계값을 낮춰 거래를 늘리는 방법은 쓰지 않았다. 실제로 풀면 손실이 커진다(삼성전자–미니: 비용 버퍼 1.5→1.0이면 8건 −1,740,188원, 슬리피지 0이면 18건 −1,536,274원).

## 3. 선행연구 및 활용 방법

| 연구 | 가져온 것 | 구현 | 재현 여부 |
|---|---|---|---|
| A. Stübinger & Endres (2018), *Pairs trading with a mean-reverting jump-diffusion model on high-frequency data* | 상관계수가 아니라 스프레드 자체의 평균회귀 속도·점프·안정성으로 쌍을 평가, 비용 차감 성과로 최종 선택 | [ou.py](research/ou.py) `diagnose` | 응용(점프-확산 모형 추정은 하지 않고 점프 빈도를 로버스트 척도로 계수) |
| B. Leung & Li (2015), *Optimal mean reversion trading with transaction costs and stop-loss exit* | 비용·손절을 포함한 진입·청산 수준, 보유시간별 기대손익 | [ou.py](research/ou.py) `optimal_boundaries` | 응용(연속시간 자유경계 해가 아니라 추정한 OU 과정의 1분 이산 전이를 고정 시드로 시뮬레이션) |
| C. Raudys et al. (2017), *Atomic order execution tactics in futures markets* | 시장가·지정가의 체결확률·대기·역선택을 포함한 실행비용 비교 | [execution_model.py](research/execution_model.py) | 응용(하루치 DEMO 틱) |
| D. *Large Language Models and Futures Price Factors in China* | LLM의 수학적 팩터 생성, 예측력과 투자 성과 분리 | [factor_generator.py](research/factor_generator.py) (기존) | 응용 |
| E. *From Hypotheses to Factors: Constrained LLM Agents* | 제한된 DSL, 미래정보 차단, 고정 분할, Walk-forward, 실패 가설 기록 | [factor_dsl.py](research/factor_dsl.py) (기존) | 응용 |

어느 연구의 성과도 국내 선물 수익률로 재현했다고 주장하지 않는다.

## 4. 상품쌍 후보 비교

**탐색 범위는 결과를 보기 전에 고정했다** ([universe_pairs.py](research/universe_pairs.py)): 기존 3쌍, 과제가 지정한 지수 쌍, 그리고 11:11 시세판(295개 상품, [futures_board.csv](results/cost_aware/futures_board.csv))에서 "12월물 거래대금 300억원 이상·호가폭 1틱·8bp 이하"인 주식선물(SK하이닉스, NAVER, 한미반도체, KB금융)과 미니코스피200의 조합, 같은 업종 1쌍. 총 9쌍 + 시세판 단계 탈락 1쌍.

| 상품쌍 (A–B) | 주문 코드 | 베타(직전 세션) | 정수 헤지 | 총명목 | 한도 내 가능 | 왕복비용 | 반감기(학습) | 30분 내 되돌림 | 기회/비용 | 판정 |
|---|---|---:|---|---:|---|---:|---:|---:|---:|---|
| 삼성전자–미니코스피200 | A116C000 / A056C000 | 1.175 | 17:1 | 0.79억 | 가능 | 182,399원 (50.3bp) | 6.2분 | 87% | 0.36 | 비용 초과 |
| 삼성전자–SK하이닉스 | A116C000 / A506C000 | 0.617 | 10:1 | 0.34억 | 가능 | 125,811원 (58.9bp) | 11.5분 | 67% | 0.39 | 비용 초과 |
| SK하이닉스–미니코스피200 | A506C000 / A056C000 | 1.437 | 2:1 | 0.68억 | **불가** (헤지 오차 14.9%) | 50,591원 (19.7bp) | 25.6분 | 49% | 0.82 | Gate 1 탈락 |
| 코스닥150–미니코스피200 | A066C000 / A056C000 | 0.952 | 4:1 | 0.89억 | 세션의 32%만 가능 | 19,588원 (4.2bp) | 43.1분 | 28% | 3.47 | 평균회귀 약함 |
| 미니코스피200–코스피200 | A056C000 / A016C000 | 1.003 | 5:1 | 4.24억 | **불가** (명목 한도) | 74,793원 (3.5bp) | 2.3분 | 95% | 0.39 | Gate 1 탈락 |
| NAVER–미니코스피200 | A566C000 / A056C000 | 0.135 | – | – | **불가** (관계 없음) | – | 39.4분 | 52% | – | Gate 1 탈락 |
| 한미반도체–미니코스피200 | A0Z6C000 / A056C000 | 1.263 | 18:1 | 0.76억 | 가능 | 47,860원 (14.5bp) | 32.7분 | 54% | 1.68 | 표본 외 손실 |
| KB금융–미니코스피200 | A466C000 / A056C000 | 0.261 | – | – | **불가** (30계약으로도 헤지 불가) | – | 41.6분 | 39% | – | Gate 1 탈락 |
| 한미반도체–SK하이닉스 | A0Z6C000 / A506C000 | 0.767 | 9:1 | 0.29억 | 가능 | 42,996원 (26.0bp) | 34.0분 | 47% | 1.17 | 표본 외 손실 |
| 코스피200 근월–차월 | A016C000 / A0173000 | – | – | – | 시세판 탈락 | – | – | – | – | 차월물 거래량 12계약 |

- "기회/비용" = Z=2 전형적 되돌림 ÷ (왕복비용 × 1.5). 1을 넘어도 수익을 뜻하지 않는다(한미반도체 쌍은 1.2~1.7이지만 표본 외 손실).
- 상품별 계약승수·틱 가치·호가·잔량·거래량·증거금·DEMO 주문가능수량은 [instrument_feasibility.csv](results/cost_aware/instrument_feasibility.csv). 9개 상품 모두 DEMO 주문가능수량이 조회된다(코스닥150 40계약, 코스피200 2계약, SK하이닉스 17계약 등).
- 평균회귀가 강한 쌍(삼성전자 계열, 같은 지수 쌍)은 비용이 크거나 명목이 한도를 넘고, 비용이 낮은 쌍(코스닥150)은 평균회귀가 약하다.

## 5. 최종 상품쌍 선정 근거

**선정 없음.** 5개 게이트를 모두 적용했다([selected_pair_strategy.json](results/cost_aware/selected_pair_strategy.json)에 54개 평가 전부와 탈락 사유).

| 게이트 | 기준 | 결과 |
|---|---|---|
| 1 Instrument Feasibility | 시세판 등재·거래량·정수 헤지·명목 한도 | 5쌍 통과, 4쌍 탈락 |
| 2 Signal Validity | 미래정보 차단, 표본 외 거래 ≥ 8건, 학습 구간 평균회귀 유효 | 5개 조합 통과 |
| 3 Economic Viability | 표본 외·Test·Walk-forward 순손익 > 0, 슬리피지 1틱 스트레스 > 0, 기준선 대비 개선, 일 단위 부트스트랩 P(평균≤0) ≤ 0.05/38 | **0개 통과** |
| 4 Risk Feasibility | 손실 한도 초과 체결 없음, 낙폭, 헤지 오차 | 대부분 통과 |
| 5 Execution Readiness | 해당 쌍의 DEMO 주문·체결·청산 실증 | 삼성전자–미니만 실증 |

후보를 38개 평가했으므로 유의수준을 38로 나눴다(다중비교 보정). 가장 가까운 후보는 코스닥150–미니의 반감기 필터 전략(표본 외 2건 +117,290원)이지만 거래 2건, Test 구간 0건, P = 0.362로 근거가 되지 못한다.

## 6. 스프레드 수학적 정의

```text
S(t) = P_A(t)/P_A,ref − 1 − β · (P_B(t)/P_B,ref − 1)            ref = 세션 첫 분봉 (엔진과 같은 식)
Z(t) = (S(t) − μ) / σ,   μ·σ = t 직전 60분의 평균·표본표준편차 (현재 봉 제외, 창의 75% 이상 존재)
N_B  = β · N_A   → 정수 계약 (q_A, q_B), 헤지 오차 ≤ 5%, 총명목 ≤ 1억원
PnL  = side · [ q_A·m_A·ΔP_A − q_B·m_B·ΔP_B ] − 수수료                                  (원)
```

- β 추정기는 4종(일별 20개 OLS, 5분 OLS 5세션, 5분 Huber 5세션, 5분 EWMA 10세션)이며 **학습 구간에서만** 고른다. 기준은 손익이 아니라 다음 세션의 헤지 잔차 표준편차다. 엔진 추정기(일별 OLS)가 최적과 2% 이내면 엔진 것을 유지한다. 삼성전자–미니: 19.04bp(일별) 대 19.21~19.26bp → 일별 OLS 유지. 쌍별 결과는 [spread_model_comparison.csv](results/cost_aware/spread_model_comparison.csv).
- 모든 β는 해당 세션 이전 자료로만 계산한다. 공용 추정기로 계산한 11/11 값 1.175403은 어제 엔진이 쓴 값과 같다.

## 7. 평균회귀 반감기 및 안정성 평가

OU 모형 `dS = κ(μ − S)dt + σ dW`를 연속한 분봉 전이에만 적합한다(공백은 전이로 쓰지 않음). `0 < 기울기 < 1`이고 단위근을 기각할 때만 반감기 `ln2/κ`를 보고한다. 학습 구간 결과([mean_reversion_diagnostics.csv](results/cost_aware/mean_reversion_diagnostics.csv)):

| 상품쌍 | AR(1) 기울기 | 반감기 | 평형 σ | 세션별 ADF 5% 기각 | 1분 변화 자기상관 | 점프/세션 | 베타 변동계수 | 30분 내 목표 도달 | 도달 전 최대 역행(중앙값) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 삼성전자–미니 | 0.894 | 6.2분 | 33.9bp | 9% | −0.41 | 0.3 | 0.03 | 87% | 0bp |
| 삼성전자–SK하이닉스 | 0.941 | 11.5분 | 50.8bp | 20% | −0.33 | 1.1 | 0.04 | 67% | −8bp |
| SK하이닉스–미니 | 0.973 | 25.6분 | 42.5bp | 40% | −0.15 | 2.4 | 0.08 | 49% | −19bp |
| 코스닥150–미니 | 0.984 | 43.1분 | 57.1bp | 0% | 0.00 | 8.6 | 0.12 | 28% | −32bp |
| 미니–코스피200 | 0.739 | 2.3분 | 2.0bp | 45% | −0.46 | 0.8 | 0.01 | 95% | 0bp |
| NAVER–미니 | 0.983 | 39.4분 | 54.4bp | 30% | −0.04 | 9.1 | 0.11 | 52% | −8bp |
| 한미반도체–미니 | 0.979 | 32.7분 | 87.5bp | 10% | −0.12 | 3.4 | 0.05 | 54% | −20bp |
| KB금융–미니 | 0.983 | 41.6분 | 62.8bp | 11% | −0.06 | 5.7 | 0.46 | 39% | −21bp |
| 한미반도체–SK하이닉스 | 0.980 | 34.0분 | 95.3bp | 0% | −0.11 | 4.7 | 0.11 | 47% | −28bp |

- 삼성전자 계열의 빠른 "평균회귀"(반감기 6분, 자기상관 −0.41)는 대부분 500원 틱의 호가 왕복이다. 시장가로 건너는 순간 사라진다.
- 세션 단위 ADF는 대부분 단위근을 기각하지 못한다(삼성전자–미니 9%). 풀링한 AR(1)은 유의하지만 세션 안의 스프레드는 정상 과정이라고 보기 어렵다. 검정 결과만으로 수익성을 주장하지 않는다.
- 보유시간 10/15/30/45/60분 비교는 [sensitivity_analysis.csv](results/cost_aware/sensitivity_analysis.csv)의 `train_holding_time`. 코스닥150–미니 최선 조합(15분, 목표 1σ, 손절 2σ)도 사건당 비용 차감 전 +4,848원, 비용 19,751원으로 순 −14,903원이다.

## 8. 거래비용 모델

| 요소 | 모형 | 근거 |
|---|---|---|
| Bid/Ask | 체결가를 호가폭 절반만큼 불리하게 이동. 삼성전자 1틱, 미니 4틱(0.08), 코스닥150 2틱, 코스피200 2틱 | 오늘 실시간 호가 12,629개 관측: 삼성전자 500원, 미니 중앙값 0.08 |
| 슬리피지 | 체결당 0.5틱(기본), 0틱·1틱 시나리오 | 09:57 실제 왕복: 삼성전자 레그 정확히 1틱(−80,000원), 미니 −27,000원 |
| 수수료 | 주식선물 0.0085%, 지수선물 0.00145% | 계좌 수수료 6,981원 = 추정 6,981.41원 |
| 호가단위 | 주식선물은 오늘 가격의 틱(bp)으로 과거 전체를 평가 | 삼성전자 100원 → 500원 구간 변경 |
| 비용 중복 방지 | `frictionless`(조정 전 시가 손익)와 `cost`를 따로 기록, `net = frictionless − cost − fees` | 테스트 `test_net_equals_frictionless_minus_costs_and_costs_are_counted_once` |

미니 1계약 + 삼성전자 17계약 왕복: 호가폭 89,000원 + 슬리피지 86,000원 + 수수료 7,399원 = 182,399원. 과거 호가 자료가 없어 호가폭은 가정이고, 실제 체결 수익과 구분한다. 중간가 체결은 쓰지 않는다.

## 9. 조건부 순기대손익 모델

구현: [expectancy.py](research/expectancy.py), [sim.py](research/sim.py).

```text
E[Net | x] = P(win | x)·E[gross gain | win] − P(loss | x)·E[gross loss | loss] − E[cost]
```

- **라벨(미래 경로)**: 모든 후보 신호에 대해 시뮬레이터가 실제로 했을 일을 그대로 계산한다 — 다음 분 시가 진입, 목표·손절·최대 보유·15:30 청산 중 먼저 오는 것(Triple barrier), 정수 계약, 호가·슬리피지·수수료. 미래 가격은 라벨에만 쓴다.
- **특징(신호 시점까지)**: |Z|, 신호 반대 방향 모멘텀, 60분 σ, **비용/σ**, σ 확대, 거래량 충격, 변동성 비, 회귀 기울기, 시간대, 잔여 시간.
- **추정기**: 구간별 경험적 평균(수축), 릿지 로지스틱 P(win) × 조건부 평균, 릿지 회귀. 학습 구간에서 적합하고 **검증 구간의 예측–실현 순위상관**으로 하나를 고른다(손익으로 고르지 않음).
- **불확실성**: 거래일 단위 블록 부트스트랩 100회 재적합의 5% 분위를 보수적 하한으로 쓴다.
- **진입 조건**: `E[Net] > 0.25 × 왕복비용` 그리고 `하한 > 0`. 학습 사건이 80건 미만이면 모형을 만들지 않는다.

표본 외(Validation+Test) 사건 평균([conditional_expectancy.csv](results/cost_aware/conditional_expectancy.csv)):

| 상품쌍 | 사건 수 | P(win) | 평균 이익 | 평균 손실 | 평균 비용 | **E[Net]** | 모형 예측 | 보수적 하한 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 삼성전자–미니 | 1,824 | 0.61 | 78,298 | 83,702 | 181,132 | **−166,859** | −163,377 | −182,922 |
| 삼성전자–SK하이닉스 | 1,918 | 0.60 | 61,560 | 69,763 | 133,914 | **−125,163** | −125,999 | −147,265 |
| 코스닥150–미니 | 190 | 0.30 | 101,696 | 153,535 | 19,860 | **−101,670** | −16,334 | −43,724 |
| 한미반도체–미니 | 1,626 | 0.53 | 78,630 | 91,235 | 48,336 | **−50,271** | −43,641 | −61,158 |
| 한미반도체–SK하이닉스 | 1,876 | 0.62 | 84,661 | 127,277 | 49,057 | **−45,163** | −50,752 | −83,495 |

(단위 원. 정수 헤지가 불가능한 4쌍은 라벨을 만들 수 없어 모형이 없다.)

어느 쌍·어느 |Z| 구간에서도 기대값이 양수가 아니다. 삼성전자 계열은 승률이 60%여도 평균 이익(약 7만원)이 비용(13~18만원)의 절반이다. 코스닥150–미니는 비용이 2만원뿐이지만 표본 외 승률이 30%로 떨어졌다.

## 10. 최적 진입·청산

- **기존**: `|Z| ≥ 2.0` 진입, `|Z| ≤ 0.5` 청산, 3.5 손절, 30분.
- **OU 수준(전략 O)**: 학습 구간의 κ·σ와 왕복비용으로, 진입 d·청산 b·손절·보유시간 격자에서 기대 순이익을 계산하고 **기대 순이익 × 그 수준에 도달할 확률**이 가장 큰 수준을 고른다. 기대값이 음수인 수준은 후보가 아니다.

  | 상품쌍 | 비용 반영 최적(30분) | OU 기대 순이익 | 비용 0일 때 |
  |---|---|---:|---:|
  | 삼성전자–미니 | 진입 1.75σ(약 59bp), 청산 0σ | +13.2bp | 진입 1.0σ, +40.8bp |
  | 코스닥150–미니 | 진입 1.0σ(약 57bp) | +17.9bp | +36.2bp |
  | 한미반도체–미니 | 진입 1.0σ(약 87bp) | +27.5bp | +65.0bp |

  비용이 진입 경계를 바깥으로 민다(삼성전자–미니 1.0σ → 1.75σ). 그러나 **모형의 약속은 실현되지 않았다**: 전략 O의 표본 외 결과는 삼성전자–미니 1건 −279,646원, 삼성전자–SK하이닉스 8건 −512,638원, 한미반도체–SK하이닉스 5건 −633,898원이다. 세션 전체에 적합한 OU는 60분 이동평균 주변의 실제 되돌림을 과대평가한다.
- **비용 인식 진입(전략 C)**: 9절의 조건. 진입 임계값이 변동성·비용·시장 상태에 따라 달라지고, 조건을 만족한 표본 외 사건은 0건이었다.
- **청산**: 목표 도달, 손절, 최대 보유시간, 15:30, 운영자 청산. 청산 판단에 LLM을 호출하지 않는다. 장 종료까지 남은 시간이 부족하면(15:00 이후) 진입하지 않는다.

## 11. LLM Factor Researcher

기존 Claude 생성기·DSL·검증기를 유지하고, **선정 기준을 IC에서 비용 차감 기대손익 기여로 바꿨다.**

- 역할: 팩터 가설과 수식 제안, 실패 조건 기술. 주문·수량·증거금은 다루지 않는다. 수식은 DSL(v1.0, coverage 0.75)에서만 계산한다.
- 새 프롬프트는 학습 구간 통계와 함께 "왕복비용 N bp, 2σ 이탈의 전형적 되돌림 M bp — 비용을 넘는 소수의 이탈을 가려내는 팩터"를 요구한다.
- 채택 규칙(사전 고정): 팩터를 모형 C의 특징으로 추가했을 때 **검증 구간 순위상관이 0.01 넘게 오르면** "정보 추가"로 보고, 상위 3개까지 전략 D에 넣는다. Test는 마지막에 한 번만 본다.

| 출처 | 평가 | DSL 거부 | 중복 | 정보 추가 없음 | 정보 추가 |
|---|---:|---:|---:|---:|---:|
| 오전 제안 60개 × 5쌍 | 300 | 5 | 15 | 271 | 9 |
| 비용 인식 신규 50개 | 50 | 7 | 0 | 42 | 1 |

- "정보 추가" 10건은 모두 한미반도체–미니다. 상위 3개(`open_quarter_overshoot`, `aligned_momentum_30_10`, `deviation_and_momentum_agreement`)로 전략 D를 만들었고 검증 순위상관은 0.094 → 최대 0.189로 올랐지만, **진입 조건을 통과한 사건이 없어 거래 0건**이다.
- `z60_hinge_early_fade`는 5쌍에 다시 적용했다. 한미반도체–미니에서만 +0.011(상위 3개 밖), 나머지는 개선 없음. 우수 팩터로 지정할 근거가 없다.
- 신규 생성은 9쌍 × 10개 = 90개였다. 기대손익 모형이 없는 4쌍의 40개는 평가 대상이 아니었고 원문을 보존하지 못했다(이후 실행에서는 모형이 없는 쌍에 요청하지 않도록 고쳤다).
- 결과: [factor_candidates.json](results/cost_aware/factor_candidates.json), [factor_validation.csv](results/cost_aware/factor_validation.csv). 재현은 `--replay llm_proposals_cost_aware_20261112.json`.

## 12. 시장가·지정가 체결 정책

오늘 DEMO 웹소켓 틱(약 140분, 삼성전자 체결 16,849건·호가 23,967건)으로 오프라인 비교했다([execution_study.md](results/cost_aware/execution_study.md), [execution_cost_comparison.csv](results/cost_aware/execution_cost_comparison.csv)).

| 진입 → 시장가 청산 (17:1 계약, 수수료 제외) | 엄격 | 보수적 | 낙관적 | 진입 체결확률 |
|---|---:|---:|---:|---|
| 시장가 | 89,472원 | – | – | 1.00 |
| 지정가 대기 후 시장가 전환(30초) | 88,941원 | 76,179원 | 21,061원 | 1.00 |
| 지정가 대기 후 취소(30초) | 56,522원 | 32,749원 | 8,602원 | 0.10 / 0.30 / 0.86 |

- 체결 규칙: 엄격 = 지정가를 뚫은 체결량이 내 수량 이상, 보수적 = 뚫는 체결 또는 반대호가 도달, 낙관적 = 내 가격 체결 포함(대기열 무시).
- **검증된 절감 없음(8개 전술 모두 `not_verified`)**. 대기 후 취소는 체결확률이 50% 미만이고, 대기 후 전환은 엄격 기준에서 절감이 0에 가깝다. 삼성전자 최우선 호가에는 중앙값 4,992계약이 쌓여 있고 60초 동안 그 가격에서 체결되는 수량은 291계약이다.
- 미헤지: 삼성전자가 체결되기를 기다리는 동안 미니 가격이 평균 1.9~3.5만원 움직인다.
- NH API는 지정가를 지원하지만 엔진 주문 경로는 시장가(`ord_tp_cd 2`)만 허용한다. 지정가 체결을 한 건도 관측하지 못했으므로 **주문 엔진을 바꾸지 않았다.**

## 13. NH DEMO 주문 구조

기존 주문 엔진을 그대로 쓴다(재작성 없음).

```text
웹소켓 → 1분봉·호가 → 후보(Z, 정수 헤지, 비용 게이트) → [LLM 검토] → 승인 재검사
   → 두 레그 주문(PairExecutor) → 체결 확인 → 청산 → 계좌 대사
감독 프로세스: 재시작 판단 · 당일 분봉 이어받기 · 일일 손실 한도(실행 중에도) · 운영자 중지 상태 유지
```

- NH는 원자적 스프레드 주문을 제공하지 않는다. 두 개의 독립 주문을 하나의 거래 ID로 묶고, 한쪽만 체결되면 10초 안에 미체결 레그를 취소하고 체결분을 되돌린다. 시간초과는 재전송 없이 주문내역을 조회한다.
- 실행 모드([run_strategy.py](run_strategy.py)): `BACKTEST` · `SHADOW`(기본) · `DEMO` · `HALTED`(첫 순간부터 신규 진입 중단, 보유 포지션 관리만).
- `DEMO`·`HALTED` 시작 조건: 설정의 mode와 승인 기록, 선정 전략 `DEMO_ELIGIBLE`(DEMO만), 엔진 한도가 위험 한도 이내, `--confirm-demo-orders`, `.env`의 거래당 손실 한도가 설정과 같음, 엔진이 백테스트와 같은 기준선 정의 사용. **현재는 선정 결과가 SHADOW라 주문 없이 거부된다.**

```powershell
python -X utf8 week04/run_strategy.py --mode SHADOW                        # 실제 시세, 주문 없음
python -X utf8 -m week04.research.adaptive_report --replay week04/results/cost_aware/llm_proposals_cost_aware_20261112.json
python -X utf8 -m week04.research.parity --config <config.prepared.json> --runs "shadow_quant_20261112*"
python -X utf8 week04/run_strategy.py --mode DEMO --confirm-demo-orders    # 현재는 거부됨
```

신규 상품쌍의 주문 경로(코스닥150 등)는 검증하지 않았다. 선정된 쌍이 없으므로 주문을 만들지 않았고, 오전의 1회 승인을 새 주문 승인으로 쓰지 않았다.

## 14. 위험관리

[config/domestic_demo.yaml](config/domestic_demo.yaml)이 정본이며 백테스트와 실시간에 같은 값을 쓴다.

| 한도 | 값 | 백테스트 | 실시간 |
|---|---|---|---|
| 거래당 최대 손실 | 300,000원 | 계획 손실(손절 거리 + 왕복비용) 초과 시 진입 거부 | 엔진 `WEEK04_MAX_POSITION_LOSS_KRW` 동일 규칙 |
| 일일 최대 손실 | 600,000원 | 도달 후 당일 진입 없음 | 감독 프로세스가 실행 중 `halt_entries`, 재시작 금지 |
| 총 명목노출 | 1억원 | 사이징 | 사이징·승인 재검사 |
| 헤지 오차 | 5% | 사이징 | 사이징 |
| 최대 보유 | 30분(기준선) | 실제 경과 분 | 실제 경과 초 |
| 진입 시간 | 09:00~15:00, 15:30 청산 | 동일 | 동일 |

손절은 원하는 가격에 체결된다고 가정하지 않는다: 백테스트의 손절·청산은 다음 분 시가에 불리한 방향으로 체결되고, 자료 공백 중에는 체결되지 않는다(공백 뒤 첫 봉까지 지연). 한도를 넘는 실현손실은 `loss_limit_breaches`로 센다.

## 15. 백테스트 비교 결과

같은 자료·월물·공백 처리·계좌·한도·수량·비용·체결 모형에서 비교했다. 분할: Train 10~11일 / Validation 5~6일 / Test 5~6일(시간순). 표본 외 = Validation + Test, 오늘 호가단위·슬리피지 0.5틱([strategy_comparison.csv](results/cost_aware/strategy_comparison.csv), [walk_forward_results.csv](results/cost_aware/walk_forward_results.csv)).

| 상품쌍 | A 기준선 Z | B 반감기 필터 | O OU 수준 | C 비용 인식 | C′ 모멘텀 | D LLM 추가 |
|---|---|---|---|---|---|---|
| 삼성전자–미니 | 0건 | 0건 | 1건 −279,646 | 0건 | 0건 | 추가 팩터 없음 |
| 삼성전자–SK하이닉스 | 3건 −268,081 | 1건 +23,461 | 8건 −512,638 | 0건 | 0건 | 추가 팩터 없음 |
| SK하이닉스–미니 | 6건 −679,116 | 3건 +44,564 | 4건 −547,297 | 모형 없음 | 모형 없음 | – |
| 코스닥150–미니 | 5건 −84,277 | 2건 +117,290 | 1건 −279,848 | 0건 | 0건 | 추가 팩터 없음 |
| 한미반도체–미니 | 47건 −2,152,555 | 29건 −1,237,766 | 2건 −38,089 | 0건 | 0건 | 0건 |
| 한미반도체–SK하이닉스 | 49건 −2,845,942 | 17건 −743,552 | 5건 −633,898 | 0건 | 0건 | 추가 팩터 없음 |

(SK하이닉스–미니는 과거 일부 세션에서만 정수 헤지가 가능했고 오늘 가격으로는 불가능하다. 미니–코스피200, NAVER–미니, KB금융–미니는 전 전략 0건.)

- **A → B**: 반감기 필터는 손실을 줄인다(한미반도체–미니 −215만 → −124만원, 한미반도체–SK하이닉스 −285만 → −74만원). 양수가 된 세 경우는 거래 1~3건이다.
- **A → C**: 비용 인식 진입은 거래를 하지 않아 손실이 0이 된다. 수익을 만들지는 못한다.
- **민감도**([sensitivity_analysis.csv](results/cost_aware/sensitivity_analysis.csv)): 슬리피지 0/0.25/1틱, 비용 버퍼 1.0/2.0, 베타 ±10%, 진입 시간 09:30~14:30, 보유 10~60분, 손실 한도 해제, 거래일 하나씩 제외. 한미반도체–미니 기준선은 어느 경우에도 −137만 ~ −292만원이다. 코스닥150–미니는 베타를 ±10% 흔들면 거래가 23~43건으로 늘고 −96만 ~ −217만원이 된다.
- 거래 수가 적어 Sharpe·Sortino는 계산하지 않았다(`sharpe_reliable = False`).

## 16. 실제 DEMO 실행 결과

| 항목 | 값 (2026-11-12 12:00 기준) |
|---|---|
| NH DEMO 인증·계좌 조회 | 성공 |
| 전략 신호에 의한 주문 | **0건** (선정 전략 없음, SHADOW) |
| 주문 경로 검증 | 09:57 1회(오전 작업, 사용자 승인): 삼성전자 16계약·미니 1계약 진입·청산, 4건 34계약 전량 체결 |
| 실현 순손익 | 전략 0원 / 주문 경로 검증 −113,981원(수수료 6,981원 포함) |
| 계좌 대사 | 계산 −113,981.41원 = 계좌 −113,981원, 보유 0·미체결 0 ([account_reconciliation.json](results/cost_aware/account_reconciliation.json)) |
| SHADOW | 09:04부터 가동. 실시간 봉 135개, Z 계산 75봉, 범위 −3.25 ~ +2.09, 진입 구간 6봉 모두 엔진 게이트에서 차단, 가상 주문 0건 |
| 엔진 설정 | 11:39부터 시간 창 기준선(`baseline_min_coverage 0.75`)으로 가동 |

주문 경로 검증 1회의 손익은 전략 기대수익의 표본이 아니다. DEMO 원장은 [demo_orders.csv](results/cost_aware/demo_orders.csv)·[demo_fills.csv](results/cost_aware/demo_fills.csv)·[demo_trades.csv](results/cost_aware/demo_trades.csv)에 `purpose = order_path_verification`으로 구분해 두었다. 장 마감 후 수치는 [results/execution_report.md](results/execution_report.md)에서 갱신한다.

위 표는 12:00 기준이다. 그 뒤 장 마감까지의 운영, 13:40의 두 번째 검증 거래, 15:34 계좌 대사는 [19장](#19-장-마감-운영과-증거자료-2026-11-12)에 있으며, 위 DEMO 원장 파일들도 장 마감 뒤 두 거래(주문 8건)를 모두 담도록 다시 썼다.

## 17. 성과·실패 사례

**성과**
- 검증 오류 5건을 고치고 엔진·백테스트 판정 일치를 실제 원장으로 확인했다.
- 손실 거래를 걸러 냈다: 삼성전자–미니 표본 외 −858,589원(3건) → 0원(0건).
- 9쌍에 대해 "왜 안 되는지"를 수치로 분리했다: 비용 초과(삼성전자 계열), 약한 평균회귀(코스닥150), 헤지 불가(NAVER·KB금융·SK하이닉스–미니), 명목 한도(코스피200).
- 운영: 실행 중 일일 손실 한도, 재시작 뒤 운영자 중지 유지, HALTED 모드.

**실패 사례**
- 조건부 기대손익이 양수인 조건을 찾지 못했다. 전략 C·C′·D는 전부 무거래다.
- OU 최적 수준은 양의 기대이익을 예측했지만 표본 외에서 손실이었다.
- 기회/비용 비율이 1을 넘는 한미반도체 쌍도 손실이었다. 비율은 필요조건일 뿐이다.
- 패시브 지정가의 비용 절감은 검증되지 않았다.
- LLM 팩터는 한 쌍에서만 예측을 개선했고 손익에는 기여하지 못했다.

## 18. 한계 및 향후 연구

**한계**
- 표본 22거래일, 최근 급등락 구간. 표본 외 11일은 유의성을 말하기에 부족하다.
- 과거 호가 자료가 없다. 호가폭·슬리피지는 가정이며 전량 체결을 가정한다.
- 연구는 11월물(지수 분기물은 12월물), 주문은 12월물이다. 12월물이 근월물이 된 뒤의 미시구조는 다를 수 있다.
- 체결 연구는 하루치 DEMO 틱이며 실제 지정가 체결을 관측하지 못했다.
- 신규 후보 상품의 웹소켓 구독·주문 접수는 검증하지 않았다.
- 실행기는 평균체결가를 검증하지 못하면 손익을 null로 둔다(계좌 조회로 확인).
- 엔진 변경(시간 창 기준선)은 SHADOW에서만 가동했다.

**향후 연구**
1. 실시간 호가·체결을 계속 저장해 지정가 체결확률을 여러 날에 걸쳐 추정하고, 엄격 기준에서 절감이 확인되면 삼성전자 레그의 지정가 실행을 DEMO로 검증.
2. 코스닥150–미니: 헤지 입도 문제(미니 1계약)를 풀 수 있는 한도 설정을 사용자 승인 하에 재검토. 평균회귀가 약하므로 모멘텀·체제 전환 가설 위주.
3. 5분·15분 봉으로 신호 크기를 비용 위로 올리는 방향.
4. 60거래일 이상 표본으로 조건부 기대손익 모형 재추정.

---

<!-- close-run:start -->

## 19. 장 마감 운영과 증거자료 (2026-11-12)

> 전략은 구현·검증을 마쳤지만 **자동매매 전략으로 선정된 것은 없다**(18장까지의 결론 그대로). 그래도 이 시스템은 NH 국내 DEMO에서 **주문 → 체결 → 청산 → 계좌 대사**를 끝까지 수행할 수 있다. 이를 장중 `SHADOW` 운영과 **운영자 승인 검증 거래 2건**으로 확인했고, 근거는 실제 화면 캡처·실제 API 응답·계좌 대사다. 완료 단계: `SHADOW_EVIDENCE_COLLECTED`, `DEMO_VALIDATION_EVIDENCE_COLLECTED`, `END_OF_DAY_RECONCILED`.

이 장의 수치는 모두 `python -X utf8 -m week04.evidence.summary --day 20261112` 가 기록 파일에서 계산한 값이다. 가짜 화면·주문·체결은 만들지 않았다. ‘화면’은 두 종류뿐이다: (1) 자체 운영 대시보드의 실제 캡처, (2) 읽기 전용 API 응답·실행 원장을 표로 옮긴 화면(머리말에 증권사 HTS 화면이 아님을 명시).

### 19.1 거래를 두 종류로 구분

| 구분 | 뜻 | 오늘 | 순손익 | 전략 성과 포함 |
|---|---|---|---|---|
| A. 전략 신호 거래 (`trade_category=strategy`) | 선정 게이트를 통과한 전략이 낸 주문 | 0건 (주문 0건) | 0원 | 예 |
| B. 운영자 승인 검증 거래 (`trade_category=validation`) | 주문·체결·청산 경로와 증거 확보용, 최소 수량·즉시 청산 | 2건 (주문 8건) | -196,239원 | **아니오** |

`results/evidence/trade_log_enriched.csv`와 `trades/<거래 ID>/trade.json`의 모든 거래에는 `trade_category`, `counts_for_strategy_performance`, `counts_for_execution_evidence`가 있다. 기존 `results/cost_aware/demo_trades.csv`는 같은 거래를 `purpose = order_path_verification`으로 구분한다. 두 손익은 어디에서도 합산하지 않는다.

### 19.2 표 A. 일일 운영 요약

| 항목 | 값 |
|---|---|
| 운영일 / 대상 | 2026-11-12 · 삼성전자 주식선물 12월(A116C000) – 미니코스피200 선물 12월(A056C000) |
| 기본 운용 상태 | SHADOW (선정 전략 없음 → 자동 주문 없음) |
| 감독 구간 (감독 프로세스 기록 기준) | 09:57:59 ~ 15:32:01 |
| 감독 실행 수 (실시간 수신 있음 / 없음) | 57 (6 / 51) |
| 실시간 수신 운영 시간 | 243.5분 |
| 중단 사유 | market_stream_invalid 53회, market_connection_lost 2회, summary_missing 1회, finished 1회 |
| 기록 분봉 (웹소켓 / REST 보충) | 374 (247 / 127) |
| 엔진 실시간 판정 봉 | 186 |
| Z 범위 | -3.25 ~ +2.96 |
| 진입 구간 봉 / 비용 차감 후 남는 봉 | 24 / 0 |
| 전략 후보 / 전략 주문 | 0 / 0 |
| 운영자 승인 검증 거래 | 2건 · 주문 8건 · 손익 -196,239원 (전략 성과 제외) |
| 전략 신호 거래 | 0건 · 손익 0원 |
| 종료 시 보유 / 미체결 | 0 / 0 |
| 계좌 현금 변화 / 원장 계산 / 차이 | -196,238 / -196,239 / 1.11원 |
| 신규 진입 중지의 재시작 후 유지 | 확인 |

### 19.3 그림

![그림 1.](screenshots/curated/figure_01_instrument_overview.png)

*그림 1. 삼성전자 주식선물 12월물과 미니코스피200 선물 12월물의 당일 1분봉(기록 자료)과 상품 사양. 왕복 거래비용은 레그 A 명목 대비 50.25 bp다.*

![그림 2.](screenshots/curated/figure_02_pre_entry_signal.png)

*그림 2. 운영자 승인 DEMO 검증 거래 직전의 스프레드 Z와 호가. 진입 직전 Z는 +0.02로 전략 진입 조건을 충족하지 않았으며, 이 거래는 주문 경로 확인용이다.*

![그림 3.](screenshots/curated/figure_03_order_and_fill.png)

*그림 3. 검증 거래의 두 레그 시장가 진입 주문과 체결. 체결가와 거래소 체결시각은 계좌 주문내역 응답이고 주문 요청·접수 시각은 실행 원장 기록이다.*

![그림 4.](screenshots/curated/figure_04_position_and_exit.png)

*그림 4. 검증 거래의 보유 구간과 두 레그 청산. 순손익 -82,258원은 주문 경로를 확인한 비용이며 전략 성과에 넣지 않는다.*

![그림 5.](screenshots/curated/figure_05_account_reconciliation.png)

*그림 5. 당일 계좌 시작·종료 상태와 거래별 손익 대사. 종료 시점 보유 0·미체결 0이며 계좌 현금 변화와 원장 계산 손익의 차이는 +1.11원이다.*

![그림 6.](screenshots/curated/figure_06_shadow_signal_no_trade.png)

*그림 6. SHADOW 운영 중 스프레드 Z와 진입 구간에 든 24개 봉. 왕복 비용 50.25 bp를 빼면 남는 봉이 0개여서 전략 주문은 0건이다.*

패널은 `week04/evidence/figures.py`가 기록 자료만으로 만든다. 차트는 기록된 1분봉으로 그린 것이며 증권사 화면을 흉내 내지 않는다.

### 19.4 표 B. 이벤트 증거 목록 (원본 캡처)

| 이벤트 시각 | 캡처 시각 | 이벤트 | 파일 | 구분 | 설명 |
|---|---|---|---|---|---|
| 09:41:15 | 09:41:15 | shadow_dashboard_morning | [dashboard_shadow_20261112_0941.png](screenshots/dashboard_shadow_20261112_0941.png) | 운영 | 오전 SHADOW 대시보드 — 실시간 시세 수신 중 |
| 09:57:13 | 12:33:52 | order_entry_legA | [04_order_entry_legA_20261112_095713.png](screenshots/close_run/04_order_entry_legA_20261112_095713.png) | 검증 | 진입 주문 — 레그 A 삼성전자 주식선물 2026-12 |
| 09:57:15 | 12:33:53 | order_entry_legB | [05_order_entry_legB_20261112_095715.png](screenshots/close_run/05_order_entry_legB_20261112_095715.png) | 검증 | 진입 주문 — 레그 B 미니코스피200 선물 2026-12 |
| 09:57:19 | 12:33:53 | fill_confirmation | [06_fill_confirmation_20261112_095719.png](screenshots/close_run/06_fill_confirmation_20261112_095719.png) | 검증 | 진입 체결 확인 — 두 레그 |
| 09:57:19 | 12:33:54 | exit_order | [08_exit_order_20261112_095719.png](screenshots/close_run/08_exit_order_20261112_095719.png) | 검증 | 청산 주문 — 두 레그 |
| 09:57:25 | 12:33:55 | exit_fill | [09_exit_fill_20261112_095725.png](screenshots/close_run/09_exit_fill_20261112_095725.png) | 검증 | 청산 체결·평탄 확인·손익 대사 |
| 10:43:25 | 10:43:25 | shadow_dashboard_zscore | [dashboard_shadow_20261112_1043_zscore.png](screenshots/dashboard_shadow_20261112_1043_zscore.png) | 운영 | 오전 SHADOW 대시보드 — 스프레드 Z와 최근 탈락 사유(10:37 executable_signal_not_valid) |
| 12:21:06 | 12:21:06 | account_snapshot_start | [01_account_start.png](screenshots/close_run/01_account_start.png) | 운영 | 장중 운영 시작 시점 계좌 조회: 보유 0·미체결 0, 오전 주문 경로 검증 4건 체결 내역 |
| 12:21:07 | 12:21:07 | shadow_dashboard_start | [02_shadow_dashboard_start.png](screenshots/close_run/02_shadow_dashboard_start.png) | 운영 | 장중 운영 시작 시점 SHADOW 대시보드 |
| 12:35:00 | 12:35:00 | stream_degraded | [03_stream_degraded_dashboard_20261112_123500.png](screenshots/close_run/03_stream_degraded_dashboard_20261112_123500.png) | 운영 | 시세 수신 지연(이 PC 회선의 패킷 손실)으로 SHADOW가 fail-stop·재시작을 반복하는 구간의 대시보드 |
| 12:47:22 | 12:47:22 | operator_halt_active | [03_operator_halt_dashboard_20261112_124717.png](screenshots/close_run/03_operator_halt_dashboard_20261112_124717.png) | 운영 | 운영자 신규 진입 중지가 감독 재시작 뒤에도 유지된 상태의 대시보드 |
| 12:55:35 | 12:55:35 | quote_snapshot | [03_quote_snapshot_rest_20261112_125535.png](screenshots/close_run/03_quote_snapshot_rest_20261112_125535.png) | 운영 | 두 종목 현재가·호가 스냅샷 (REST 조회 응답) |
| 12:56:51 | 12:56:51 | quote_snapshot | [03_quote_snapshot_rest_20261112_125651.png](screenshots/close_run/03_quote_snapshot_rest_20261112_125651.png) | 운영 | 두 종목 현재가·최우선 호가 스냅샷 (REST 조회 응답) |
| 12:58:04 | 12:58:04 | account_snapshot_mid | [03_account_mid_20261112_125803.png](screenshots/close_run/03_account_mid_20261112_125803.png) | 운영 | 장중 중간 계좌 점검 — 보유 0·미체결 0 |
| 12:58:05 | 12:58:05 | shadow_dashboard_mid | [03_shadow_dashboard_mid_20261112_125804.png](screenshots/close_run/03_shadow_dashboard_mid_20261112_125804.png) | 운영 | 장중 중간 SHADOW 대시보드 (시세 수신 지연 구간) |
| 13:36:47 | 13:36:47 | quote_snapshot | [03_quote_snapshot_rest_20261112_133647.png](screenshots/close_run/03_quote_snapshot_rest_20261112_133647.png) | 운영 | 두 종목 현재가·최우선 호가 스냅샷 (REST 조회 응답) |
| 13:36:47 | 13:36:47 | shadow_dashboard_live | [03_shadow_dashboard_live_20261112_133645.png](screenshots/close_run/03_shadow_dashboard_live_20261112_133645.png) | 운영 | 시세 복구 후 SHADOW 대시보드 — 실시간 호가·Z 표시 |
| 13:38:06 | 13:38:06 | pre_trade_account_check | [03_pre_trade_account_20261112_133800.png](screenshots/close_run/03_pre_trade_account_20261112_133800.png) | 검증 | 검증 거래 직전 계좌 — 보유 0·미체결 0 확인 |
| 13:40:11 | 13:40:11 | validation_candidate_dashboard | [03_signal_snapshot_20261112_134011.png](screenshots/close_run/03_signal_snapshot_20261112_134011.png) | 검증 | 검증 거래 후보 생성 시점의 운영 대시보드 (전략 신호 아님) |
| 13:40:13 | 13:41:04 | order_entry_legA | [04_order_entry_legA_20261112_134013.png](screenshots/close_run/04_order_entry_legA_20261112_134013.png) | 검증 | 진입 주문 — 레그 A 삼성전자 주식선물 2026-12 |
| 13:40:14 | 13:40:14 | order_entry_dashboard | [04_order_entry_dashboard_20261112_134014.png](screenshots/close_run/04_order_entry_dashboard_20261112_134014.png) | 검증 | 진입 주문 접수 시점의 운영 대시보드 |
| 13:40:15 | 13:41:04 | order_entry_legB | [05_order_entry_legB_20261112_134015.png](screenshots/close_run/05_order_entry_legB_20261112_134015.png) | 검증 | 진입 주문 — 레그 B 미니코스피200 선물 2026-12 |
| 13:40:19 | 13:41:05 | fill_confirmation | [06_fill_confirmation_20261112_134019.png](screenshots/close_run/06_fill_confirmation_20261112_134019.png) | 검증 | 진입 체결 확인 — 두 레그 |
| 13:40:21 | 13:41:06 | position_open | [07_position_open_20261112_134021.png](screenshots/close_run/07_position_open_20261112_134021.png) | 검증 | 포지션 보유 — 진입 후 청산 전 계좌 잔고 |
| 13:40:22 | 13:40:22 | position_open_dashboard | [07_position_open_dashboard_20261112_134022.png](screenshots/close_run/07_position_open_dashboard_20261112_134022.png) | 검증 | 두 레그 체결·포지션 보유 시점의 운영 대시보드 |
| 13:40:38 | 13:41:07 | exit_order | [08_exit_order_20261112_134038.png](screenshots/close_run/08_exit_order_20261112_134038.png) | 검증 | 청산 주문 — 두 레그 |
| 13:40:41 | 13:40:41 | exit_order_dashboard | [08_exit_order_dashboard_20261112_134041.png](screenshots/close_run/08_exit_order_dashboard_20261112_134041.png) | 검증 | 청산 주문 접수 시점의 운영 대시보드 |
| 13:40:44 | 13:41:07 | exit_fill | [09_exit_fill_20261112_134044.png](screenshots/close_run/09_exit_fill_20261112_134044.png) | 검증 | 청산 체결·평탄 확인·손익 대사 |
| 13:40:47 | 13:40:47 | exit_fill_dashboard | [09_exit_fill_dashboard_20261112_134047.png](screenshots/close_run/09_exit_fill_dashboard_20261112_134047.png) | 검증 | 청산 체결·평탄 확인 시점의 운영 대시보드 |
| 13:41:08 | 13:41:08 | post_trade_account_check | [09b_post_trade_account_20261112_133800.png](screenshots/close_run/09b_post_trade_account_20261112_133800.png) | 검증 | 검증 거래 직후 계좌 — 보유 0·미체결 0, 주문내역 반영 |
| 14:10:31 | 14:10:31 | shadow_dashboard_live | [03_shadow_dashboard_live_20261112_141031.png](screenshots/close_run/03_shadow_dashboard_live_20261112_141031.png) | 운영 | VPN 해제 후 SHADOW 대시보드 — 실시간 호가·Z |
| 14:18:26 | 14:18:26 | shadow_signal_entry_band | [03_signal_snapshot_20261112_141826.png](screenshots/close_run/03_signal_snapshot_20261112_141826.png) | 운영 | SHADOW 주요 신호 — Z +2.27 (진입 기준 2) · 엔진 판정 blocked/executable_signal_not_valid |
| 14:32:19 | 14:32:19 | shadow_signal_entry_band | [03_signal_snapshot_20261112_143219.png](screenshots/close_run/03_signal_snapshot_20261112_143219.png) | 운영 | SHADOW 주요 신호 — Z +2.31 (진입 기준 2) · 엔진 판정 blocked/cost_exceeds_opportunity |
| 14:38:12 | 14:38:12 | shadow_signal_entry_band | [03_signal_snapshot_20261112_143812.png](screenshots/close_run/03_signal_snapshot_20261112_143812.png) | 운영 | SHADOW 주요 신호 — Z +2.71 (진입 기준 2) · 엔진 판정 blocked/cost_exceeds_opportunity |
| 15:16:16 | 15:16:16 | shadow_signal_entry_band | [03_signal_snapshot_20261112_151616.png](screenshots/close_run/03_signal_snapshot_20261112_151616.png) | 운영 | SHADOW 주요 신호 — Z -2.55 (진입 기준 2) · 엔진 판정 blocked/outside_entry_window |
| 15:19:24 | 15:19:24 | shadow_signal_entry_band | [03_signal_snapshot_20261112_151924.png](screenshots/close_run/03_signal_snapshot_20261112_151924.png) | 운영 | SHADOW 주요 신호 — Z -2.55 (진입 기준 2) · 엔진 판정 blocked/outside_entry_window |
| 15:19:26 | 15:19:26 | entries_halted_before_close | [03_entries_halted_dashboard_20261112_151926.png](screenshots/close_run/03_entries_halted_dashboard_20261112_151926.png) | 운영 | 15:19 신규 진입 중지 후 SHADOW 대시보드 (장 마감 전) |
| 15:23:12 | 15:23:12 | shadow_signal_entry_band | [03_signal_snapshot_20261112_152312.png](screenshots/close_run/03_signal_snapshot_20261112_152312.png) | 운영 | SHADOW 주요 신호 — Z -2.42 (진입 기준 2) · 엔진 판정 blocked/outside_entry_window |
| 15:34:37 | 15:34:37 | shadow_dashboard_end | [10_shadow_dashboard_end.png](screenshots/close_run/10_shadow_dashboard_end.png) | 운영 | 장 마감 후 SHADOW 대시보드 — 실행 종료 상태 |
| 15:34:38 | 15:34:38 | quote_snapshot_end | [10_quote_snapshot_end_20261112_153438.png](screenshots/close_run/10_quote_snapshot_end_20261112_153438.png) | 운영 | 장 마감 무렵 두 종목 현재가·최우선 호가 (REST 조회 응답) |
| 15:34:50 | 15:34:50 | account_reconciliation_end | [10_account_reconciliation_end.png](screenshots/close_run/10_account_reconciliation_end.png) | 운영 | 장 마감 계좌 대사 — 보유 0·미체결 0, 당일 주문 8건(검증 거래 2건) 전량 체결 |

이벤트 시각과 캡처 시각이 다른 행은 저장된 실행 원장·계좌 응답으로 그 이벤트의 화면을 나중에 만든 것이다(오전 검증 거래). 전체 목록(정리 패널 포함, 필드: file_name, captured_at, instrument_a, instrument_b, month, event_type, strategy_trade, operator_approved_demo_validation, caption, related_order_id, related_trade_id, notes): [results/evidence/evidence_manifest.csv](results/evidence/evidence_manifest.csv).

### 19.5 표 C. 거래 상세

| 거래 | 구분 | 단계 | 종목 | 매매 | 수량 | 유형 | 거래소 체결시각 | 체결가 | 미체결 | 주문번호(해시) |
|---|---|---|---|---|---|---|---|---|---|---|
| smoke-a5adc96d… | 검증 | 진입 | A116C000 | SELL | 16 | 시장가 | 09:57:15.201 | 211500.0 | 0 | ord_f5c3d492f8 |
| smoke-a5adc96d… | 검증 | 진입 | A056C000 | BUY | 1 | 시장가 | 09:57:17.377 | 842.9 | 0 | ord_f940aabc34 |
| smoke-a5adc96d… | 검증 | 청산 | A116C000 | BUY | 16 | 시장가 | 09:57:22.789 | 212000.0 | 0 | ord_da40d715b2 |
| smoke-a5adc96d… | 검증 | 청산 | A056C000 | SELL | 1 | 시장가 | 09:57:23.938 | 842.36 | 0 | ord_74bead704c |
| smoke-a671dccb… | 검증 | 진입 | A116C000 | SELL | 17 | 시장가 | 13:40:14.354 | 209000.0 | 0 | ord_b2f41ed599 |
| smoke-a671dccb… | 검증 | 진입 | A056C000 | BUY | 1 | 시장가 | 13:40:17.638 | 834.64 | 0 | ord_8502e7746f |
| smoke-a671dccb… | 검증 | 청산 | A116C000 | BUY | 17 | 시장가 | 13:40:41.802 | 209500.0 | 0 | ord_c3fcd2137d |
| smoke-a671dccb… | 검증 | 청산 | A056C000 | SELL | 1 | 시장가 | 13:40:42.862 | 834.84 | 0 | ord_d774a7f604 |

### 19.6 손익과 계좌 대사

| 항목 | 값 |
|---|---|
| 시작 ↔ 종료 조회 | 2026-11-12T09:54:57 ↔ 2026-11-12T15:34:35 |
| 종료 시 보유 / 미체결 | 0 / 0 |
| 계좌 주문내역 건수 / 실행 원장 주문 수 | 8 / 8 |
| 계좌 현금 변화 | -196,238원 |
| 원장 체결가로 계산한 순손익 | -196,239원 |
| 차이 | 1.11원 |
| 전략 손익 / 검증 거래 손익 | 0원 / -196,239원 |
| 대사 결과 | 일치 |

원본: [results/evidence/account_reconciliation_end.json](results/evidence/account_reconciliation_end.json).

### 19.7 실운영 경험과 한계

**검증 거래 2건 (전략 거래 아님)**

| | 09:57 거래 | 13:40 거래 |
|---|---|---|
| 승인 근거 | 09:54 사용자 승인(주문 경로 검증 1회) | 장 마감 운영 브리프의 제한적 검증 거래 허용(왕복 2회 이내) |
| 수량 | 삼성전자 선물 16계약 매도 + 미니코스피200 1계약 매수 | 17계약 매도 + 1계약 매수 |
| 보유 | 체결 확인 즉시 청산 (첫 체결→마지막 체결 8.7초) | 15초 보유 요청 (첫 체결→마지막 체결 28.5초) |
| 보유 중 계좌 잔고 증거 | 없음(원장의 잔고 대사 기록만) | 있음 — 13:40:21 open-interest 응답에 매도 17·매수 1 |
| 순손익(계산 / 계좌) | −113,981.41원 / −113,981원 | −82,257.70원 / −82,257원 |

두 거래 모두 진입 직전 Z가 진입 기준 안쪽이었다. 즉 전략이 낸 주문이 아니며, 손익은 호가 스프레드와 수수료로 이루어진 **경로 확인 비용**이다. 13:40 거래에는 스모크 실행기에 `--hold-seconds`를 추가해, 보유 중 계좌 잔고를 같은 세션으로 읽기만 하는 조회를 넣었다(별도 프로세스로 조회하면 토큰을 다시 발급하게 되므로 피했다).

**시세 스트림 지연과 fail-stop (12:19 ~ 13:30)**

- 12:19:02에 웹소켓이 끊긴 뒤 13:30:26까지 71분 동안, 다시 연결해도 메시지가 5~58초 늦게 도착했다. 엔진은 거래소 시각 대비 지연이 한도를 넘는 메시지를 받으면 판단을 멈추도록 되어 있어(`delayed_stream_message`), 그동안의 실행은 모두 주문 0건으로 중단됐고 감독 프로세스가 재시작을 반복했다.
- 같은 시간대에 이 PC에서 측정한 값: NH 호스트 TCP 연결 10회 중 2~3회가 1.1초 이상(SYN 재전송), ping 손실 16%(1회 측정). 복구 후(13:35)에는 10회 모두 143~162ms였다. 활성 어댑터에 VPN 터널이 있었고 왕복 지연은 전후 모두 약 145ms였다. 손실의 원인 자체는 확인하지 못했다 — 확인한 것은 **서버가 아니라 이 PC의 회선 쪽에서 패킷 손실이 있었다**는 점까지다.
- 14:00에 운영자가 VPN을 껐다(웹소켓이 한 번 끊기고 5초 뒤 재접속). 그 뒤 측정은 TCP 연결 6~27ms, 시세 수신 지연 중앙값 0.32초·99% 1.06초로, VPN 경유 때(연결 약 145ms, 지연 중앙값 0.6초)보다 짧다.
- 그 사이 분봉은 재시작 때마다 REST 분봉으로 받아 신호 기록을 이었다. 다만 그 분들은 엔진이 실시간으로 판정하지 못했으므로 `shadow_signal_log.csv`에 `not_observed_live`로 구분해 두었다(Z는 같은 식으로 재계산, 호가 반영 판정은 없음).
- 12:26부터 SHADOW 전용 설정의 지연 한도를 5초 → 10초(허용 최대)로 올렸지만 이 구간의 지연은 그보다 컸다. 주문을 내는 경로(스모크·DEMO)는 5초를 유지했다.
- 손실이 있는 회선에서는 "즉시 청산 가능" 조건을 보장할 수 없어, 두 번째 검증 거래는 시세가 5분 넘게 정상인 것을 확인한 뒤(13:30 복구 → 13:38 시작) 실행했다.

**신규 진입 중지의 유지**

12:44:33에 운영자 명령으로 신규 진입을 중지했고, 그 뒤 감독 프로세스의 재시작 두 번(12:46, 12:48)에서 중지가 다시 전달됐다(`operator_halt_carried: true`, `operator_halt_reissued`). 12:48:39에 재개한 뒤의 재시작에는 중지가 이어지지 않았다. 한계: 명령 파일 기록부터 엔진 반영까지 24~42초가 걸렸다(시세 지연 구간). 그 사이에는 엔진이 진입을 막지 않으므로, 주문 모드에서는 `--halt-entries`로 시작하는 편이 안전하다. 시세가 정상이던 15:19:11의 마감 전 중지는 1초 만에 반영됐다(15:19:12). 엔진의 신규 진입 시간은 설정상 15:00에 이미 끝나 있었고, 이 중지는 그 위에 운영자가 명시적으로 건 것이다.

**증거 화면의 성격**

- 증권사 HTS 화면은 없다. 화면은 (1) 자체 운영 대시보드의 실제 캡처, (2) 읽기 전용 API 응답·실행 원장을 표로 옮긴 화면 두 종류이고, (2)는 머리말에 그 사실을 적었다. 오전 거래의 주문·체결 화면은 저장된 원장과 계좌 응답으로 12:33에 만든 것이라 표 B에 이벤트 시각과 캡처 시각을 따로 적었다.
- 운영 대시보드는 검증 거래 실행 폴더의 모드를 인식하지 못해 그 구간 캡처에 "모드 미확인"으로 나온다. 시세·후보·수량은 표시되지만 실행기 상태는 표시되지 않으므로, 주문·체결의 근거는 계좌 응답 화면이다.
- 자동 신호 캡처가 13:40:11에 검증 거래의 후보를 SHADOW 후보로 잘못 분류했다. 그림은 그대로 두고 목록의 분류만 `validation_candidate_dashboard`로 바로잡았으며, 감시기가 검증 후보를 무시하도록 고쳤다.
- 호가는 최우선 호가만 있다. 호가창 조회(`price-bid`)는 요청 형식이 달라 HTTP 400이 나와 추측 호출 없이 제외했다.

**그 밖에 드러난 것**

- 기존 `signals.csv`는 신호 시각으로 기준선의 마지막 봉을 쓰고 있어 한 봉 일렀다. 판정한 봉의 시각으로 고쳤다.
- 장중에 시스템 드라이브(C:)의 여유 공간이 0이 됐다. 실행 기록은 다른 드라이브에 있어 영향이 없었고, 캡처용 브라우저 프로필을 그쪽으로 옮겼다. 14:05에 운영자 확인을 받아 패키지 캐시 등을 지워 공간을 확보했다.
- 수수료는 공개 요율 추정이다. 계좌는 거래마다 원 단위로 끊어 기록하므로 계산값과의 차이는 거래당 1원 미만이다.
- 하루 운영이다. DEMO의 시장가 체결은 실거래의 체결 품질을 대표하지 않으며, 전략 선정 결론(선정 없음)은 이 장의 운영 결과로 바뀌지 않는다.

### 19.8 산출물과 재현

| 파일 | 내용 |
|---|---|
| `results/evidence/close_run_summary.json` · `.md` | 일일 운영 요약, 표 A–C |
| `results/evidence/trade_log_enriched.csv` | 거래별 구분 플래그·체결가·손익·대사 |
| `results/evidence/shadow_signal_log.csv` | 분봉별 Z, 엔진 판정, 비용 차감 값 |
| `results/evidence/evidence_manifest.csv` · `screenshots_manifest.jsonl` | 증거 파일 목록 |
| `results/evidence/account_reconciliation_end.json` | 장 마감 계좌 대사 |
| `results/evidence/run_status_{start,mid,end}.json` | 시작·중간·종료 상태 |
| `results/evidence/operator_halt_persistence.json` | 신규 진입 중지의 재시작 후 유지 기록 |
| `results/evidence/trades/<거래 ID>/trade.json` | 거래 1건의 증거 묶음 |
| `results/evidence/README_figure_captions.md` | 그림 캡션 초안 |
| `screenshots/close_run/` · `screenshots/curated/` | 원본 캡처 · 정리 패널 |

```bash
python -X utf8 -m week04.evidence.summary --day 20261112        # 요약·거래 로그·증거 목록 (오프라인)
python -X utf8 -m week04.evidence.figures --day 20261112        # 정리 패널 6장 (오프라인)
python -X utf8 -m week04.evidence.readme_section --day 20261112 # 이 장 다시 쓰기
```

<!-- close-run:end -->

## 결과 파일

모두 [results/cost_aware/](results/cost_aware/)에 있으며 `run_id`·코드 커밋·자료 범위·비용 가정은 [run_metadata.json](results/cost_aware/run_metadata.json)에 있다. 오전 결과(`results/*.json|csv`, `results/research_*/`)는 그대로 두었다.

| 파일 | 내용 |
|---|---|
| candidate_pairs.csv · instrument_feasibility.csv · futures_board.csv | 후보 쌍, 상품별 실행 가능성, 시세판 스캔 |
| market_data_quality.csv · contract_map.csv | 종목·세션별 누락 분·공백, 연구 월물과 주문 월물 |
| spread_model_comparison.csv · mean_reversion_diagnostics.csv | 베타 추정기 비교·OU 수준, 평균회귀 진단 |
| conditional_expectancy.csv | |Z| 구간별 승률·이익·손실·비용·기대값·하한 |
| execution_cost_comparison.csv · execution_study.md | 시장가·지정가 비교 |
| factor_candidates.json · factor_validation.csv · llm_proposals_cost_aware_20261112.json | LLM 팩터 |
| strategy_comparison.csv · walk_forward_results.csv · sensitivity_analysis.csv · backtest_trades.csv | 전략 비교 |
| selected_pair_strategy.json | 게이트 평가와 판정 |
| engine_parity.json | 엔진·백테스트 일치 |
| demo_orders.csv · demo_fills.csv · demo_trades.csv · account_reconciliation.json | DEMO 원장(주문 경로 검증) |
| final_report.md · tests/ | 최종 보고, 테스트 로그(1,099건 통과) |
