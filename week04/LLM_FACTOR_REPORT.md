# 4주차 · LLM Quant Researcher 기반 국내 선물 스프레드 전략

> **요약 (2026-11-12 장중 기준)**
> Claude가 제한된 팩터 DSL로 스프레드 팩터 20개를 제안했고, 그중 일부는 표본 외에서도 **예측력(Rank IC)** 이 유지됐다.
> 그러나 오늘 삼성전자 주식선물이 200,000원을 넘어 호가단위가 100원 → 500원(약 24bp)으로 바뀌면서, 두 레그를 시장가로 왕복하는 비용(약 51bp)이 1분봉 스프레드의 전형적 되돌림(약 22bp)을 크게 넘는다.
> 사전에 정한 선정 규칙에 따라 **기준선(Baseline)도 LLM 팩터도 비용 차감 검증을 통과하지 못했고, 전략은 `SHADOW`(신규 주문 중단, 실시간 신호 기록)로 고정**했다.
> 전략 주문은 0건이다. 별도로 승인받은 **주문 경로 검증 1회**(12월물, 주문 4건·34계약 전량 체결·평탄·계좌 대사)를 실행했고 실측 순손익은 −113,981원이다.
> 수익이 난 것처럼 보이게 하려고 비용 가정이나 임계값을 사후에 바꾸지 않았다.

이전 엔진 운영 문서는 [ENGINE_OPERATIONS.md](ENGINE_OPERATIONS.md), 통합 실행 안내는 [PIPELINE_RUN.md](PIPELINE_RUN.md), 2026-11-11 DEMO 검증은 [DOMESTIC_DEMO_VALIDATION_20261111.md](DOMESTIC_DEMO_VALIDATION_20261111.md)에 있다.

---

## 1. 프로젝트 목표

1. **연구** — LLM이 선물 스프레드용 수학적 팩터 가설을 만들고, 결정론적 엔진이 미래정보 차단·거래비용·표본 외 기준으로 검증한다.
2. **전략** — 검증을 통과한 팩터만 두 상품 스프레드 전략에 반영한다. 통과하지 못하면 기준선을 유지하고, 기준선도 실패하면 주문을 멈춘다.
3. **실행** — NH선물 국내 DEMO에서 두 레그 주문·체결·포지션 관리·청산·계좌 대사를 수행한다. 실계좌는 대상이 아니다.

LLM은 팩터의 **가설과 수식**만 제안한다. 계약 수량·증거금·손절·주문은 결정론적 Risk Engine과 실행기가 정한다.

## 2. 4주차 과제 요구사항과 충족 여부

상태 단계: `BACKTEST_VERIFIED` → `SHADOW_VERIFIED` → `DEMO_ORDER_VERIFIED` → `DEMO_FILL_VERIFIED` → `DEMO_ROUNDTRIP_VERIFIED` → `DEMO_RECONCILED`. 증거가 있는 단계까지만 표시한다.

| 항목 | 완료 기준 | 상태 | 근거 |
|---|---|---|---|
| 국내 상품 확인 | 두 상품 유효 코드·월물 | 완료 | 12월물 `A116C000`·`A056C000`, [instrument_selection.json](results/instrument_selection.json) |
| 국내 API | DEMO 인증·시세 수신 | 완료 | 09:00 인증·마스터·시세, 09:04 계좌 9건 조회, 웹소켓 수신 |
| 연구 구현 | 논문 기반 팩터 생성·DSL | 완료 | [research/](research/), [factor_candidates.json](results/factor_candidates.json) |
| 팩터 검증 | 미래정보 차단·비용·표본 외 | 완료 | [factor_validation.csv](results/factor_validation.csv), 13절 테스트 |
| 전략 선정 | 선택 이유·비교 성과 | 완료 | [selected_strategy.json](results/selected_strategy.json), [strategy_comparison.csv](results/strategy_comparison.csv) |
| Quant 실행 | 실시간 신호 생성 | 14절 참조 | [signals.csv](results/signals.csv) |
| 위험관리 | 사전 검증·손절·중단 | 완료(테스트·SHADOW) | 11·13절 |
| 주문 | NH DEMO가 실제 주문 수신 | 완료(주문 경로 검증) | 09:57 주문 4건 접수, [orders.csv](results/orders.csv) |
| 체결 | 실제 체결내역 확인 | 완료(주문 경로 검증) | 4건·34계약 전량 체결, 계좌 주문내역의 체결가·시각 [fills.csv](results/fills.csv) |
| 두 레그 | 두 계약 모두 체결·수량 대사 | 완료(주문 경로 검증) | 삼성전자 16 / 미니 1 진입·청산, 실행기 `positions_match` |
| 청산 | 두 레그 청산·최종 잔고 확인 | 완료(주문 경로 검증) | 보유 0·미체결 0, [account/](results/account/) |
| 손익 | 수수료 포함 순손익 | 완료 | −113,981원(계산 −113,981.41원과 일치), [pnl_summary.json](results/pnl_summary.json) |
| **전략 신호에 의한 주문** | 검증된 전략의 DEMO 거래 | **없음** | 선정 결과 SHADOW — 전략 주문 0건 |
| 재현성 | 설정·팩터 버전·데이터 범위 | 완료 | DSL 버전·팩터 해시·프롬프트 해시·분봉 원본·`--replay` |
| 제출 | README·코드·results·screenshots | 완료 | 이 문서, [results/](results/), [screenshots/](screenshots/) |
| GitHub | 작업 브랜치 커밋·푸시 | 완료 | `feat/week04-domestic-llm-factor-trading` |

**`E2E PASS`는 표시하지 않는다.** 오늘 도달한 단계는 14절에 적는다.

## 3. 주 논문 및 참고 연구

| 구분 | 논문 | 가져온 방법 | 가져오지 않은 것 |
|---|---|---|---|
| 주 논문 | *Large Language Models and Futures Price Factors in China* ([arXiv:2509.23609](https://arxiv.org/abs/2509.23609)) | LLM의 정량 팩터 가설 생성, 가격·거래량 정보 사용, 단일·복합 팩터, **예측력(IC)과 투자 성과의 분리 보고**, Long–Short 관점 | 중국 상품선물 횡단면 유니버스, 베이시스·기간구조 팩터(두 상품 장중 스프레드에는 해당 자료가 없음), 논문의 성과 수치 |
| 검증 방법론 | *From Hypotheses to Factors: Constrained LLM Agents in Cryptocurrency Markets* ([arXiv:2604.26747](https://arxiv.org/abs/2604.26747)) | 검증 가능한 가설, **제한된 팩터 DSL**, 결정론적 계산, 고정 Train/Validation/Test, Walk-forward, 비용 반영, **실패 가설 기록**, 반복 횟수 제한 | 암호화폐 데이터·에이전트 구조의 세부 |

- 두 논문의 방법을 **혼합해 응용**한 것이며, 어느 논문도 재현했다고 주장하지 않는다.
- 주 논문은 중국 선물시장의 팩터 연구다. **국내 주식선물–지수선물의 장중 1분봉 스프레드에 적용한 것은 이 프로젝트의 새로운 응용**이고, 논문이 보고한 성과와 아래 우리 결과는 무관하다.

## 4. 기존 전략과의 차이

| | 3주차까지 / 4주차 기존 엔진 | 이번 작업 |
|---|---|---|
| 신호 | Rolling Z-score 평균회귀 1종 | 기준선 + 상대 모멘텀 대조군 + LLM 단일·복합 팩터를 **같은 데이터·체결·비용 모형**으로 비교 |
| LLM 역할 | 장중 후보 검토(ENTER/REJECT) | **사전 팩터 연구자**(가설·수식 제안). 장중 검토는 SHADOW 기록만 |
| 검증 | 당일 관측 | 22거래일 1분봉, 시간순 분할, Walk-forward, 비용 시나리오 4종 |
| 전략 투입 조건 | 엔진 게이트 통과 | 게이트 + **사전 등록된 선정 정책**(표본 외 순손익·거래 수·비용 스트레스·하루 집중도) |
| 운영 | 단일 프로세스, 시세 이상 시 종료 | 감독 프로세스(재시작·당일 분봉 이어받기), 대시보드·운영자 제어, BACKTEST/SHADOW/DEMO 모드 |

기존 엔진(시세·후보·주문·체결·복구)은 그대로 쓰고, 연구·선정·운영 계층을 추가했다. 엔진 변경은 운영자 제어 연결과 재시작 이어받기 두 가지뿐이다.

## 5. 거래 상품·거래소·월물

오늘(11/12)은 11월물 만기일이라 엔진이 11월물 신규 진입을 차단한다. NH 공개 마스터와 시세 응답으로 12월물을 확인했다(추측으로 코드를 넣지 않음).

| 레그 | 상품 | 코드 | 거래소 | 월물 | 최종거래일 | 확인 경로 |
|---|---|---|---|---|---|---|
| A (주식) | 삼성전자 주식선물 | `A116C000` | KRX | 2026-12 | 2026-12-10 | 공개 마스터 `stk_fut_opt.mst` + `/domestic/price` 교차 확인 |
| B (지수) | 미니코스피200 선물 | `A056C000` | KRX | 2026-12 | 2026-12-10 | `/domestic/price-all-futures`(prd 05) + `/domestic/price` |

후보 세 쌍을 [instruments.py](research/instruments.py)로 비교했다. 기준은 변동성이 아니라 **비용 차감 기회(전형적 되돌림 ÷ 비용 게이트 요구폭)와 체결 가능성**이다.

| 후보 | 정수 헤지(오늘 가격) | 왕복비용 (A 레그 명목 대비) | 비용 게이트 요구폭 | Z=2 전형적 되돌림 | 기회/비용 | 비용 0 가정 기준선 (21일) | 판정 |
|---|---|---|---|---|---|---|---|
| 삼성전자–미니코스피200 | 19 : 1 (총명목 8,160만원, 오차 3.9%) | 51.2bp | 76.8bp | 22.4bp | 0.29 | 194건 +245.6만원 (건당 +1.3만원) | **선정** — 기존 엔진·주문 경로 그대로 사용 |
| 삼성전자–SK하이닉스 | 9 : 1 (3,140만원, 3.9%) | 61.5bp | 92.2bp | 32.3bp | 0.35 | 153건 −4.6만원 (우위 없음) | 제외 — 비용 0에서도 우위 없음, DEMO 주문 경로 미검증 |
| SK하이닉스–미니코스피200 | 현재 한도에서 **불가** (미니 1계약·1억원·오차 5%) | 19.5bp (5:2 가정) | 29.3bp | 26.2bp | 0.89 | 87건 +83.6만원 | 제외 — 한도 변경(미니 2~3계약, 총명목 1.5~2.3억원)은 승인·기록이 필요 |

- 기회/비용 비율은 삼성전자–SK하이닉스(0.35)가 근소하게 높지만, 비용 0 가정에서도 평균회귀 우위가 없고(−4.6만원) 주문 경로가 검증되지 않아 **실행 재사용을 동률 판정 기준**으로 삼성전자–미니코스피200을 골랐다.
- 실시간 호가폭 실측(오늘 12,629개 관측): 삼성전자 500원(1틱, 23.8bp), 미니코스피200 중앙값 0.08(4틱, 1.0bp). 백테스트의 호가폭 가정(1틱·4틱)과 일치한다.

## 6. 계약승수·틱·증거금·거래시간

| 항목 | 삼성전자 주식선물 | 미니코스피200 선물 | 출처 |
|---|---|---|---|
| 계약승수 | 10주 | 50,000원 × 지수 | 마스터·시세·`product-detail` |
| 호가단위 | 가격대별: 5만~20만원 100원, **20만~50만원 500원**, 50만원 이상 1,000원 | 0.02pt (틱가치 1,000원) | KRX 주식선물 규칙, `product-detail` |
| 오늘 가격·틱 | 약 209,000~213,000원 → 500원 ≈ **23.9bp** | 약 840~845pt → 0.02 ≈ 0.24bp | 09:01 시세 |
| 1계약 명목 | 약 209만원 | 약 4,200만원 | 계산 |
| 증거금 | 주문가능수량 128계약 / 예수금 1억원 → 계약당 약 78만원(추정) | 개시 21%·유지 14%, 계약당 개시증거금 8,802,360원 | `orderable-quantity`, `product-detail` |
| 수수료(추정) | 0.0085% | 0.00145% | NH 공개 HTS 요율(2026-09-07). 11/11 DEMO 실측 7,123원 vs 추정 7,130원 |
| 거래시간 | 09:00~15:45 | 08:45~15:45 (동시호가 08:30~08:45, 15:35~15:45, 최종거래일 15:20 종료) | `product-detail` |
| 전략 운영 시간 | 진입 09:00~15:00, 강제청산 15:30 | 동일 | [config/domestic_demo.yaml](config/domestic_demo.yaml) |

삼성전자 주식선물 가격이 11/10(198,900원)까지 20만원 아래였다가 11/11(206,500원)부터 넘어서 **호가단위가 5배**가 됐다. 과거 표본 대부분은 100원 틱 구간이므로, 오늘 주문 여부는 "오늘 호가단위" 비용으로 다시 계산한 결과로 판단했다(9절).

## 7. 스프레드의 수학적 정의

신호용 정규화 스프레드(무차원)와 화폐단위 손익을 구분한다.

```text
S(t)  = log(P_A(t)/P_A(ref)) − β · log(P_B(t)/P_B(ref))        ref = 당일 첫 분봉
Z(t)  = (S(t) − μ_60(t)) / σ_60(t)                              t 시점까지의 60봉
PnL   = side · [ q_A·m_A·(P_A,exit − P_A,entry) − q_B·m_B·(P_B,exit − P_B,entry) ] − 수수료     (원)
```

- **β**: 연구에서는 해당 세션 **이전** 최대 5거래일의 5분 로그수익률 회귀 기울기. 당일 자료는 쓰지 않는다. 실시간 엔진은 당일 이전 20개 일별 수익률 회귀(오늘 1.1854, R² 0.962)를 쓴다 — 추정 방식이 다른 점은 한계로 남긴다.
- **헤지 수량**: `N_B = β · N_A`가 되도록 정수 계약을 고른다. 미니 1계약 기준 삼성전자 17~19계약, 헤지 오차 5% 초과 또는 총명목 1억원 초과면 거래를 거부한다. 방향 노출은 유효 베타로 상쇄되고, 잔차 노출(`residual_notional`)은 거래별로 기록한다.
- **평균회귀 가정의 근거**: 학습 구간에서 60봉 Z와 30봉 뒤 스프레드 변화의 순위상관 −0.24(유효표본 기준 t −2.4), AR(1) 회귀속도 반감기 약 10봉. 다만 Test에서는 −0.11로 약해졌다.
- 통계량은 봉 t까지의 자료로 만들고 주문은 **봉 t+1 시가**에 체결된다고 가정한다. 같은 봉의 과거 가격에 체결됐다고 가정하지 않는다.

**기준선(Baseline)**: |Z| ≥ 2.0(3.5 미만) 진입, 진입 시점 평균·표준편차를 고정해 |Z| ≤ 0.5 목표·3.5 손절, 최대 30분 보유, |Z| ≤ 1.0에서 재준비. **상대 모멘텀(대조군)**: 10봉 스프레드 변화의 Z ≥ 1.5 + 거래량 확대(5봉/30봉 ≥ 1.2) + 방향 지속일 때 추종, 목표 1.5σ·손절 1.0σ. 대조군 파라미터는 사전에 고정했고 평균회귀 손실을 피하려고 사후에 전환하지 않는다.

## 8. LLM 팩터 생성

구현: [factor_generator.py](research/factor_generator.py) · [factor_dsl.py](research/factor_dsl.py). 기존 Claude 전송부(`llm_decision/anthropic_provider.py`)를 재사용했다. 모델 `claude-sonnet-5-5`, 2라운드 × 10개, 추정 비용 라운드당 약 0.03달러.

**입력(학습 구간만)**: 스프레드 변화 표준편차(1·5·10·30·60봉), 자기상관, Z와 미래 변화의 상관, 두 레그 수익률 상관·변동성 비, 이전 세션 베타 목록, 시간대별 변동·거래량 분포, 무거래 봉 비율, **오늘 호가단위 기준 왕복비용과 비용 게이트 요구폭**, DSL 명세, 기존 팩터 목록. Validation/Test 자료는 넣지 않는다. 2라운드에는 **학습 구간 진단**(Train IC·거부 사유)만 되돌려 준다.

**제한된 Factor DSL (v1.0)** — LLM이 만든 문자열은 실행하지 않는다. 파이썬 `ast`로 구문만 읽어 자체 AST로 바꾼 뒤 검증·계산한다(`eval`/`exec` 없음).

| 구분 | 내용 |
|---|---|
| 입력 열 | `a_/b_` × `open, high, low, close, volume`, `spread`, `tod` |
| 연산 | `lag, delta, log_return, rolling_mean/std/sum/min/max/zscore, ema, rolling_corr, rolling_beta, abs, sign, log, since_open, min, max, clip, + − × ÷` |
| 인과성 | lag·window는 **양의 정수 상수**만. 음수 lag·0·실수·열 참조 거부. 롤링은 `min_periods = window`, **세션마다 초기화**(전일·야간 갭 미사용) |
| 타입·차원 | 가격·거래량·로그·무차원 차원 추적. 가격+거래량, 가격×가격, 로그의 로그 거부. **최종 팩터는 무차원**이어야 함 |
| 복잡도 | 노드 ≤ 40, 깊이 ≤ 8, lookback ≤ 300봉, 연산 비용 상한 |
| 수치 안전 | 0 나누기·비양수 로그·분산 0 → NaN (Inf 없음). NaN이면 신호 차단 |
| 금지 | 속성 접근·인덱싱·키워드 인자·문자열·비교·조건식·람다·임의 함수(`eval`, `exec`, `__import__`, `open` 등) |
| 식별 | 정규형(교환법칙 정렬) → `sha256("dsl1.0:" + 정규형)` 해시. 동일 수식·학습 구간 상관/순위상관 ≥ 0.95는 중복 |

팩터마다 `factor_id, hypothesis, formula, input_columns, lookback, expected_direction, holding_horizon, failure_conditions, generation_model, generation_prompt_hash, generated_at, data_cutoff, dsl_version`을 [factor_candidates.json](results/factor_candidates.json)에 저장한다. 사람이 쓴 참조 팩터 8개(범주별 1개: Spread Z-score, Relative Momentum, Relative Volume Shock, Volatility Ratio, Beta Stability, Mean-Reversion Speed, Spread Volatility Expansion, Time-of-Day)는 `generation_model: seed_library`로 구분해 LLM 기여와 섞지 않는다.

**생성 결과 (삼성전자–미니코스피200)**: 제안 20개 → 유효 14, 중복 5, DSL 거부 1(`log(a_volume + 1)`: 상수와 거래량의 덧셈). 거부·중복도 사유와 함께 기록한다.

LLM이 제안한 대표 팩터:

| 팩터 | 수식 | 가설 | 실패 조건(LLM 기술) |
|---|---|---|---|
| `jump_zscore_bounce` | `-rolling_zscore(delta(spread,1),60) * clip(abs(rolling_zscore(delta(spread,1),60)),0,4)` | 큰 1봉 점프는 다음 몇 봉에 일부 되돌린다 | 추세가 음의 자기상관을 깨는 경우, 장 초·말의 넓은 호가 |
| `short_ema_deviation_squared` | `clip(rolling_zscore(spread - ema(spread,30),120),-4,4) * abs(rolling_zscore(spread - ema(spread,30),120))` | 단기 EMA 대비 급한 이탈은 빠르게 되돌린다 | 뉴스로 재평가가 영구적인 경우 |
| `extreme_z120_squared` | `clip(rolling_zscore(spread,120),-4,4) * abs(rolling_zscore(spread,120))` | 비용을 넘길 만큼 큰 극단 이탈만 신호로 쓴다 | 추세 세션에서 극단이 계속 확대 |

## 9. 팩터 검증 방법

구현: [factor_validator.py](research/factor_validator.py) · [backtest.py](research/backtest.py) · [pipeline.py](research/pipeline.py).

**데이터** — NH 국내 DEMO `chart-minute` 1분봉(OHLC·거래량), 6종목 × 22거래일(2026-10-13~11-11), [data/research/minute_bars/](data/research/minute_bars/). 세션별로 근월물(11월물)을 쓰고 두 레그는 항상 같은 월물이다. 첫 세션은 베타 추정에만 쓰여 거래 가능 세션은 21일.

**분할(시간순, 섞지 않음)** — Train 10일(10/14~10/27) · Validation 5일(10/28~11/03) · Test 6일(11/04~11/11). 추가로 Train 이후 11일에 대해 확장 창 Walk-forward(전일까지로 표준화·기울기 재추정, 임계값 고정).

> **표본 경고**: 21거래일은 성과의 확정적 근거가 아니다. 거래 20건·거래일 20일 미만이면 Sharpe·Sortino를 계산하지 않고 승률에도 "신뢰 불가" 표시를 붙인다.

**미래정보 차단**
1. DSL이 미래 참조를 표현할 수 없다(8절).
2. 모든 후보에 **절단 재계산 검사**를 돌린다: 임의 시점까지 자른 자료로 계산한 값이 전체 자료로 계산한 같은 시점 값과 일치해야 한다(불일치 0건이어야 유효).
3. 표준화 평균·표준편차·기대 기울기(γ)·임계값(θ)은 Train에서만 정한다. θ는 Train 격자 {1.0, 1.5, 2.0, 2.5, 3.0}에서 고르고 Validation/Test로 다시 최적화하지 않는다.
4. 미래 라벨 `S(t+h) − S(t)`는 평가에만 쓰고 세션을 넘지 않는다.

**공정한 비교** — 모든 전략이 같은 봉·같은 체결 규칙(신호 다음 봉 시가)·같은 비용·같은 정수 헤지·같은 한도를 쓴다.

**거래비용(양쪽 레그, 진입·청산 각각)**

| 요소 | 모형 |
|---|---|
| Bid/Ask | 체결가를 호가폭의 절반만큼 불리하게 이동(삼성 1틱, 미니 4틱 폭 — 실시간 실측과 일치) |
| 슬리피지 | 체결당 추가 0.5틱(기본). 0틱(11/11 실측 수준)·1틱(엔진 보수 가정) 시나리오 병행 |
| 수수료 | 체결 금액 × 요율 |
| 미체결·부분체결 | 백테스트는 전량 체결 가정(한계). 실행기는 10초 내 미헤지 해소·취소 후 체결분만 되돌림 |
| 헤지 불일치 | 정수 계약으로 실제 손익 계산, 헤지 오차·잔차 노출 기록 |
| 비용 게이트 | 엔진 규칙과 동일: 기대 총이익 > 왕복비용 × 1.5 일 때만 진입 |

과거 호가 자료가 없으므로 호가폭은 **가정**이며 실제 체결 수익과 구분한다. 중간가 체결은 쓰지 않는다. 주 시나리오는 `today_tick_base`(오늘 호가단위 + 0.5틱)다.

**평가 지표** — 순손익·계좌 수익률·거래 수·승률·평균 이익/손실·기대손익·Profit Factor·최대낙폭·평균 보유·수수료·최대 역행(MAE)·강제청산 손익·헤지 오차·하루 집중도·IC/Rank IC(유효표본 t)·Sharpe/Sortino(표본 충분 시).

**선정 정책(사전 등록, [factor_selector.py](research/factor_selector.py))**
1. LLM 전략이 기준선을 대체하려면: Validation·Test 순손익이 모두 기준선보다 크고, Test 거래 ≥ 5건, 표본 외 순손익 > 0, 슬리피지 1틱 스트레스에서도 > 0, Test 수익의 하루 집중도 ≤ 60%, Walk-forward 순손익 > 0.
2. 아니면 기준선 유지 — 단 기준선도 표본 외 거래 ≥ 8건·순손익 > 0·Test > 0·스트레스 > 0을 만족해야 한다.
3. 아니면 **신규 주문 중단, SHADOW**.
후보 순위는 Validation만으로 정하고 Test는 최종 확인에 한 번만 읽는다.

## 10. 선정된 최종 전략

**결과: `baseline_zscore`, `live_mode = SHADOW`** — [selected_strategy.json](results/selected_strategy.json) (2026-11-12 09:36 고정, 이후 변경은 `history`에 누적).

### 10.1 예측력 (Rank IC, 괄호는 유효표본 t)

| 팩터 | 출처 | 보유(봉) | Train | Validation | Test | 방향 일치 |
|---|---|---|---|---|---|---|
| `seed_spread_z60` (기준선 신호) | 참조 | 30 | −0.237 (−2.4) | −0.232 (−1.6) | −0.111 (−0.8) | 예 |
| `jump_zscore_bounce` | **LLM** | 5 | +0.383 (10.6) | +0.377 (7.4) | +0.225 (4.5) | 예 |
| `short_ema_deviation_squared` | **LLM** | 10 | −0.435 (−7.3) | −0.388 (−4.5) | −0.156 (−1.8) | 예 |
| `ema_deviation_burst` | **LLM** | 10 | −0.386 (−5.9) | −0.365 (−3.9) | −0.127 (−1.4) | 예 |
| `extreme_z120_squared` | **LLM** | 10 | −0.237 (−3.9) | −0.260 (−3.1) | −0.188 (−2.4) | 예 |
| `seed_relmom_10` (모멘텀 가설) | 참조 | 10 | −0.309 (−5.7) | −0.224 (−2.9) | −0.132 (−1.8) | **아니오** — 모멘텀이 아니라 반전 |

LLM 팩터 여러 개가 기준선 신호보다 높은 IC를 **표본 외에서도** 유지했다. 가장 강한 `jump_zscore_bounce`는 삼성전자 500원 틱의 **호가 왕복(bid-ask bounce)** 을 잡는 신호여서, 시장가로 호가를 건너는 순간 사라진다.

### 10.2 투자 성과 (주 시나리오: 오늘 호가단위 + 0.5틱, 비용 게이트 적용)

| 전략 | Train | Validation | Test | Walk-forward | 판정 사유 |
|---|---|---|---|---|---|
| Baseline Z-score | 0건 | 1건 −35.2만원 | 2건 −50.7만원 | 3건 −85.9만원 | 표본 외 거래 3건 < 8건, 순손익 ≤ 0 |
| Relative Momentum | 0건 | 0건 | 0건 | 0건 | 비용 게이트 통과 0건 |
| LLM Single (`extreme_z120_squared`) | 0건 | 0건 | 0건 | 0건 | 비용 게이트 통과 0건 |
| LLM Multi (상관 낮은 유효 팩터 최대 3개 평균) | 0건 | 0건 | 0건 | 0건 | 비용 게이트 통과 0건 |

비용이 지배적이라는 점은 게이트를 끈 진단에서 드러난다(`today_tick_base_nogate`): 기준선 Train 101건의 비용 0 총손익은 +236.6만원(건당 +2.3만원)인데 호가·슬리피지 비용이 1,809.6만원(건당 17.9만원)이다. 슬리피지 0 시나리오에서도 기준선은 Train −82.6만원(11건)·Test −130.7만원(9건)이다. 과거(100원 틱) 호가단위 그대로 계산해도 Test 10건 −139.2만원이다.

### 10.3 결론

- **LLM 기여**: 예측력 측면에서는 있음(더 높은 표본 외 IC, 해석 가능한 수식), **비용 차감 투자 성과 측면에서는 확인되지 않음**.
- 정책 3항에 따라 신규 주문을 멈추고 SHADOW로 실시간 신호만 기록한다. 장중에 새 팩터를 만들더라도 승인된 정책에 자동 반영하지 않는다.
- 선정된 LLM 팩터가 없으므로 엔진에 팩터 게이트를 연결하지 않았다(`factor_gate: null`). 고정된 유효 팩터들의 실시간 값은 [factor_signals.csv](results/factor_signals.csv)에 `applied_to_orders=false`로 남긴다.
- 다른 쌍도 같은 결론이다: SK하이닉스–미니코스피200은 비용이 낮아 게이트 통과 거래가 많지만 기준선 표본 외 28건 −469.7만원, 삼성전자–SK하이닉스는 표본 외 2건 −64.9만원. 세부는 `results/research_*/`.

## 11. 주문·체결·위험관리 구조

```text
NH 웹소켓(KA/KB) → 1분봉·호가 → Quant 후보(Z, 정수 헤지, 비용 게이트)
   → [선택] LLM 검토(ENTER/REJECT/WAIT) → 승인 재검사(최신 호가·비용·계좌)
   → 두 레그 주문(PairExecutor) → 체결 확인 → 목표/손절/시간/15:30 청산 → 계좌 대사
감독(supervisor) ── 중단 시 재시작 판단 · 일일 손실 한도 · 당일 분봉 이어받기
대시보드 ── 읽기 전용 상태판 + 명령 파일로 중지/청산/재조회/대사 요청
```

**두 레그 상태 머신** — NH는 원자적 스프레드 주문을 주지 않으므로 두 개의 독립 주문으로 보내고 하나의 논리적 거래 ID(`candidate_id`)로 묶는다. 과제 예시 상태와의 대응:

| 과제 상태 | 구현 |
|---|---|
| CANDIDATE / VALIDATED | 엔진 `candidate` → 승인 재검사 통과 |
| SUBMITTING / PARTIALLY_FILLED | 실행기 `ENTERING`(주문 접수와 체결을 구분) |
| HEDGED / OPEN | `OPEN`(두 레그 체결 수량 확인) |
| EXITING / CLOSED | `EXITING` → `CLOSED` + `flat_verified` |
| RECOVERY_REQUIRED / HALTED | `RECOVERY_REQUIRED`, `pipeline_halted`, 운영자 `halt_entries` |

한쪽만 체결되면: 신규 진입 중단 → 미체결 주문 상태 재조회 → 10초 안에 해소되지 않으면 **미체결 레그 취소** → 체결분만 반대매매 → 잔고·주문 대사 → 평탄 확인 전까지 추가 거래 금지. 주문 응답 시간초과는 거절로 단정하지 않고 **재전송 없이** 주문내역을 조회하며, 결과가 불명확하면 `RECOVERY_REQUIRED`로 멈춘다. 계좌 잠금 파일과 실행 원장으로 중복 실행·중복 주문을 막는다.

**위험 한도** ([config/domestic_demo.yaml](config/domestic_demo.yaml), 실행 중 변경 불가, 엔진 설정이 더 느슨하면 DEMO 시작 거부)

| 한도 | 값 | 적용 위치 |
|---|---|---|
| 거래당 최대 손실 | 300,000원 | 엔진 `WEEK04_MAX_POSITION_LOSS_KRW`(진입 직전 최신 호가로 재검사) |
| 일일 최대 손실 | 600,000원 | 감독 프로세스(도달 시 재시작 금지) |
| 최대 총명목 | 1억원 | 엔진 사이징·승인 재검사 |
| 상품별 최대 계약·주문당 수량 | 삼성 30, 미니 1 | 엔진 사이징 |
| 두 레그 순노출 | 헤지 오차 ≤ 5% | 엔진 사이징 |
| 최대 미헤지 시간 | 10초 | 실행기 |
| 최대 호가 나이·레그 간 시차 | 5초·2초 | 엔진 |
| 슬리피지 가정·비용 버퍼 | 1틱·1.5배 | 엔진 비용 게이트 |
| 주문 재시도 | 0회 | 실행기 |
| 최대 보유·청산 여유 | 30분·15:30(마감 15분 전) | 실행기 |

손절·시간청산·강제청산은 LLM 호출과 무관하게 동작한다. 재시작하면 실행기가 원장과 실제 계좌(보유·미체결)를 먼저 대조하고, 다르면 진입하지 않는다.

**LLM 장중 활용(선택 기능)** — 기존 LLM Bridge의 두 단계 검토(사건 분석 → 후보 검토)를 유지한다. 결정은 `ENTER/REJECT/WAIT`(과제의 `ALLOW/VETO/DEFER`에 대응)이고 근거·유효시간·모델 버전을 검증한다. 장중 검토의 효과는 검증되지 않았으므로 설정상 `intraday_reviewer: shadow`다.

**대시보드** — `python -X utf8 -m week04.dashboard.server`(127.0.0.1 전용) 또는 `week04.dashboard.console`. 실행 모드·연결·장 상태·상품·호가·스프레드·Z·선정 전략·최근 신호·LLM 결과·주문 상태·보유·손익·수수료·한도 잔여·마지막 오류·다음 점검 시각을 보여 준다. 제어(신규 진입 중지·재개, 긴급 청산 요청, 주문 상태 재조회, 계좌 대사)는 `control_commands.jsonl`에 **요청만 기록**하고, 매매 프로세스가 자기 주문 스레드에서 한 번씩 처리한다. 대시보드가 죽어도 매매·위험관리는 계속된다.

## 12. 실행 방법

Python 3.12, 프로젝트 루트에서 실행한다. 인증값은 `week04/.env`에만 둔다([.env.example](.env.example)).

```powershell
py -3.12 -m venv week04/.venv
& "week04/.venv/Scripts/python.exe" -m pip install -r "week04/Opportunity Engine/requirements.txt" numpy pandas tzdata
```

**BACKTEST — 저장 자료만 사용(네트워크·주문 없음)**

```powershell
# 저장된 LLM 제안을 API 호출 없이 그대로 재검증(오늘 결과 재현)
python -X utf8 week04/run_strategy.py --mode BACKTEST
# 새 LLM 제안으로 다시 연구(Claude API 비용 발생)
python -X utf8 -m week04.research.pipeline research --pair samsung_mini --a-price-today 209000 --llm --rounds 2
python -X utf8 -m week04.research.pipeline promote --pair samsung_mini
```

**당일 준비(읽기 전용 NH 호출)**

```powershell
cd "week04/Opportunity Engine"
python -X utf8 run.py check-api --config config.local.json
python -X utf8 run.py compare-stocks --config config.local.json --output results/compare_YYYYMMDD
python -X utf8 run.py prepare-stock --config config.local.json --report results/compare_YYYYMMDD/stock_comparison_report.json --stock samsung --output results/prepare_YYYYMMDD
python -X utf8 run.py check-account --config results/prepare_YYYYMMDD/config.prepared.json --timeout 10
```

**SHADOW — 실제 시세·가상 체결(NH 주문 없음)**

```powershell
python -X utf8 week04/run_strategy.py --mode SHADOW
python -X utf8 -m week04.dashboard.server      # http://127.0.0.1:8765
```

**DEMO — NH 국내 모의계좌 주문**

```powershell
python -X utf8 week04/run_strategy.py --mode DEMO --confirm-demo-orders
```

DEMO는 ① 설정 `mode: DEMO`와 `demo.orders_approved` 승인 기록(승인자·시각·범위), ② 선정 전략 `live_mode = DEMO_ELIGIBLE`, ③ 엔진 설정이 위험 한도 이내, ④ `--confirm-demo-orders`가 모두 있어야 시작한다. **현재 선정 결과가 SHADOW이므로 이 명령은 주문 없이 거부된다.**

**결과 정리**

```powershell
python -X utf8 -m week04.reporting --date 2026-11-12 --runs "shadow_quant_20261112*"
```

## 13. 테스트 결과

`week04/tests` + `week04/Opportunity Engine/tests` **1,029건 통과, 실패 0건**(하위 검사 491건 포함, 2026-11-12 09:44, Python 3.12). 테스트별 PASS 목록은 [results/tests/pytest_full.log](results/tests/pytest_full.log), JUnit은 [results/tests/junit.xml](results/tests/junit.xml). 모두 외부 접속 없는 단위·통합 테스트이며 **실제 DEMO 주문 검증과는 별개**다(14절).

| 요구 항목 | 테스트 |
|---|---|
| 현재 시점 이후 데이터 사용 방지 | `test_factor_dsl.py::test_values_do_not_change_when_future_bars_are_removed`, `::test_changing_future_bars_does_not_change_past_values`, `::test_sessions_are_independent` |
| 음수 lag 차단 | `::test_negative_or_invalid_lag_and_window_rejected` (10개 수식) |
| 0 나누기·NaN·Inf | `::test_division_by_zero_gives_nan_not_inf`, `::test_zero_variance_gives_nan`, `::test_nan_and_inf_inputs_never_produce_inf` |
| 중복 팩터 탐지 | `::test_canonical_form_and_hash`, `::test_duplicate_factors_detected` |
| 잘못된 DSL 거부 | `::test_invalid_expressions_rejected` (26개), `::test_dimension_errors_rejected` (11개), `::test_complexity_limits` |
| 데이터 부족 시 신호 차단 | `::test_insufficient_history_blocks_the_signal` |
| 결정론적 계산 | `::test_evaluation_is_deterministic` |
| 스프레드·헤지 비율·승수·정수 계약 | `test_spread_backtest.py::test_spread_is_beta_hedged_log_return`, `::test_hedge_ratio_uses_multipliers_and_integer_contracts`, `::test_infeasible_hedge_is_refused`, `::test_tick_rule_changes_at_200k` |
| 평균회귀·모멘텀 신호, 진입 후 청산 | `::test_mean_reversion_signal_direction`, `::test_momentum_signal_follows_the_move`, `::test_entry_then_exit_and_fills_use_next_bar_open`, `::test_no_position_left_open_at_session_end` |
| 거래비용 반영·비용 초과 시 진입 거부 | `::test_costs_are_charged_on_both_legs_entry_and_exit`, `::test_entry_refused_when_cost_exceeds_expected_profit` |
| 표본 외 데이터 누출 방지 | `::test_fitted_parameters_ignore_validation_and_test_data`, `::test_forward_label_never_crosses_sessions`, `::test_chronological_split_has_no_overlap`, `::test_prior_beta_uses_earlier_sessions_only` |
| 선정 정책 | `::test_selection_keeps_baseline_unless_llm_adds_value`, `::test_selection_goes_shadow_when_baseline_fails_costs`, `::test_selection_rejects_concentrated_or_cost_fragile_strategies` |
| 정상 두 레그 체결 | `test_two_leg_scenarios.py::test_normal_two_leg_fill_then_exit_ends_flat`, `test_execution.py::test_filled_pair_force_exit_and_verified_pnl` |
| 첫 번째 레그만 체결 | `test_execution.py::test_second_leg_rejected_flattens_first_filled_leg` |
| 두 번째 레그만 체결 | `test_two_leg_scenarios.py::test_only_second_leg_filled_is_unwound_without_new_entry` |
| 부분체결 | `::test_partial_entry_is_cancelled_then_actual_fills_closed`, `::test_fill_during_cancel_uses_final_filled_quantity`, `::test_partial_exit_recovery_is_bounded` |
| 주문 거절 | `::test_rejected_first_leg_has_no_second_entry` |
| 주문 응답 타임아웃·중복 주문 방지 | `::test_unknown_send_is_never_retried`, `::test_ack_without_order_id_blocks_all_further_sends`, `::test_account_lock_blocks_second_executor` |
| 정정·취소 실패 | `::test_cancel_ack_without_original_terminal_status_does_not_close` |
| 연결 끊김·재연결 | `test_nh_websocket.py`(29건), `test_streaming.py`(28건), `test_supervisor.py::test_stream_halt_is_restarted` |
| 프로그램 재시작 | `test_execution.py::test_restart_incomplete_journal_requires_recovery`, `test_bootstrap.py::LiveResumeTests`(5건), `test_supervisor.py`(14건) |
| 외부에서 포지션 변경 | `::test_account_interference_never_liquidates_unowned_position`, `::test_existing_position_and_margin_shortfall_block_without_order` |
| 청산 후 잔고 불일치 | `::test_flat_cannot_be_claimed_with_unsettled_order` |
| 운영자 제어·대시보드 | `test_operator_control.py`(16건), `test_dashboard.py`(23건) |
| DEMO 시작 조건 | `test_run_strategy.py`(13건) |

## 14. 실제 국내 DEMO 거래 결과

> 이 절의 값은 2026-11-12 10:00 기준이다. 장 마감까지의 최종 수치(SHADOW 15:32 종료, 검증 거래 2건·주문 8건, 15:34 계좌 대사)는 [README 19장](README.md#19-장-마감-운영과-증거자료-2026-11-12)과 [results/evidence/close_run_summary.md](results/evidence/close_run_summary.md)에 있다.

오늘 DEMO 주문은 두 종류로 나눠 보고한다. **전략 신호에 의한 주문은 0건**이고, 사용자 승인을 받아 **전략과 분리된 주문 경로 검증(smoke) 1회**를 12월물로 실행했다.

| 항목 | 값 |
|---|---|
| 선택 상품·월물 | 삼성전자 주식선물 `A116C000` – 미니코스피200 선물 `A056C000`, 2026-12 |
| 국내 DEMO 계좌 | 09:04·09:54 조회 성공: 보유 0·미체결 0·주문내역 0, 주문가능현금 1억원, 주문가능수량 삼성 128 / 미니 11 |
| 프로그램 가동 | 09:04 SHADOW 시작(Quant Only, 실제 시세·가상 체결) |
| 전략 DEMO 주문 | **0건** — 선정 결과가 SHADOW라 전략 주문 경로를 열지 않음 |
| 주문 경로 검증 | **주문 4건, 체결 4건(34계약), 왕복 1회** — 09:57:13 시작, 09:57:25 평탄 확인 |
| 실현손익 | 총손익 −107,000원, 수수료 6,981원, **순손익 −113,981원** (계좌 주문가능현금 100,000,000 → 99,886,019원) |
| 미청산 포지션·미체결 | 0 · 0 (09:58 계좌 조회) |
| 도달 단계(주문 경로) | `DEMO_ORDER_VERIFIED` · `DEMO_FILL_VERIFIED` · `DEMO_ROUNDTRIP_VERIFIED` · `DEMO_RECONCILED` |
| 도달 단계(전략) | `BACKTEST_VERIFIED`, SHADOW 실행 중. **전략 거래의 DEMO 검증은 없음** |

### 주문 경로 검증 1회 (2026-11-12, 승인 범위: 1회·4건·즉시 청산)

전략 신호·수익성 게이트는 쓰지 않고, 전략과 같은 정수 헤지 사이징·호가 신선도·잔량·총명목 한도·계좌 사전검사·두 레그 체결 추적·평탄 확인을 그대로 거친다. 체결가와 시각은 **계좌 주문내역 조회**에서 가져왔다.

| 순서 | 거래소 체결시각 | 종목 | 방향 | 수량 | 체결가 | 구분 |
|---|---|---|---|---|---|---|
| 1 | 09:57:15.201 | A116C000 | 매도 | 16 | 211,500 | 진입 |
| 2 | 09:57:17.377 | A056C000 | 매수 | 1 | 842.90 | 진입 |
| 3 | 09:57:22.789 | A116C000 | 매수 | 16 | 212,000 | 청산 |
| 4 | 09:57:23.938 | A056C000 | 매도 | 1 | 842.36 | 청산 |

- 헤지: 미니 1계약(약 4,214만원) 대 삼성전자 16계약(약 3,384만원), 총명목 7,609만원(한도 1억원), 유효 베타 1.2445로 베타 1.1854 대비 오차 4.99%(한도 5%). 사이징 규칙이 한도 안에서 총명목이 가장 작은 조합을 고르기 때문에 오차가 한도에 붙었다. 첫 레그 체결부터 두 번째 레그 체결까지 약 2.2초 동안 미헤지였다(원자적 체결이 아님).
- 손익 분해: 삼성전자 16 × 10 × (211,500 − 212,000) = −80,000원(호가 1틱), 미니 50,000 × (842.36 − 842.90) = −27,000원(호가폭 + 6초간 가격 이동), 수수료 6,981원.
- **대사**: 체결가로 계산한 순손익 −113,981.41원, 계좌 주문가능현금 변동 −113,981원(차이 0.41원은 수수료 반올림). 계좌 수수료 항목 6,981원은 공개 요율 추정 6,981.41원과 일치한다. 실행기 자체 손익은 NH 응답에서 계약당 평균체결가를 검증하지 못해 null이며, 그 값을 채워 넣지 않았다.
- 승인 요청 때 예상 손실을 약 8~10만원으로 안내했으나 실제는 11.4만원이었다(미니 레그의 6초간 가격 이동 2.7만원이 예상보다 컸다). 수량도 약 17계약이 아니라 16계약이었다(당시 가격 기준 정수 헤지).
- 이 결과는 "12월물 주문 API 경로가 DEMO 서버에서 접수·체결·청산·대사까지 동작한다"는 증거이며 **전략 수익 검증이 아니다**.

**오늘 운영 기록**
- 09:04 첫 SHADOW 실행은 09:11에 DEMO 웹소켓 호가 1건이 허용 지연(2초)을 넘겨 도착해 엔진이 스스로 멈췄다(`delayed_stream_message`, fail-stop). 허용 지연을 11/11과 같은 5초로 두고 감독 프로세스로 재가동했다.
- NH DEMO REST 분봉(`chart-minute`)이 **오늘자 삼성전자 12월물에 대해 09:39까지 5행만** 돌려줘(미니는 40행) 과거 분봉 초기 공급이 실패했다. 그래서 재시작 때 같은 파이프라인이 당일 웹소켓으로 만든 완료 분봉을 이어받는 대체 경로를 추가했다(09:46 재시작에서 27봉 이어받음).
- DEMO 피드에서 미니코스피200 체결 틱이 간헐적으로 빠져 완료 분봉의 약 30%가 폐기된다(기존 무결성 규칙 유지). 기준선 60봉을 채우는 데 시간이 걸린다.
- 실행별 신호는 [signals.csv](results/signals.csv), 계좌 스냅샷은 [account_snapshots.csv](results/account_snapshots.csv), 주문·체결·거래는 [orders.csv](results/orders.csv)·[fills.csv](results/fills.csv)·[trades.csv](results/trades.csv)(DEMO 원장만, 가상 체결은 섞지 않음)에 있다.

**참고 — 2026-11-11(11월물) 실증 범위**: 주문 경로 스모크로 NH DEMO 주문 4건(삼성전자 17계약 매도·미니 1계약 매수 → 반대매매) 전량 체결, 평탄 확인, 장 마감 대사 완료. 계좌 실측 손익 −79,123원(수수료 7,123원 포함). 전략 주문은 0건이었다. 상세는 [DOMESTIC_DEMO_VALIDATION_20261111.md](DOMESTIC_DEMO_VALIDATION_20261111.md).

## 15. 수익률·거래비용·손익 분석

**실거래(오늘)**: 전략 주문 0건. 주문 경로 검증 왕복 1회의 계좌 실측 순손익 −113,981원(계좌 수익률 −0.114%), 그중 수수료 6,981원. 이 왕복 1회의 실측 비용은 삼성전자 레그 명목(약 3,384만원) 대비 약 34bp로, 아래 모형의 "호가폭 교차" 25bp와 "0.5틱 슬리피지 포함" 51bp 사이에 있다.

**백테스트(삼성전자–미니코스피200, 21거래일, 오늘 호가단위)** — 미니 1계약 + 삼성전자 약 19계약(총명목 약 8,160만원) 1회 왕복 기준:

| 비용 요소 | 금액 | A 레그 명목 대비 |
|---|---|---|
| 호가폭 교차(삼성 1틱 × 190주분 + 미니 4틱) | 약 9.9만원 | 약 25bp |
| 슬리피지(체결당 0.5틱 × 4회) | 약 9.6만원 | 약 24bp |
| 수수료(4회) | 약 0.8만원 | 약 2bp |
| **왕복 합계** | **약 20.3만원** | **약 51bp** |
| 비용 게이트 요구 기대이익(× 1.5) | 약 30.5만원 | 약 77bp |
| Z=2에서 목표까지 전형적 되돌림(1.5σ) | 약 8.9만원 | 약 22bp |

- 60분 스프레드 표준편차는 중앙값 15bp, 상위 10% 25bp다. 요구폭 77bp에 닿으려면 표준편차가 약 51bp여야 하므로 게이트를 통과하는 봉은 전체의 0.07%뿐이다.
- 비용 0 가정에서 기준선은 21일 194건 +245.6만원(승률 60%, 건당 +1.3만원)이다. **총 우위는 왕복 비용의 약 6%** 다.
- 11/11 DEMO 실측(17계약, 틱 500원)은 왕복 −72,000원 + 수수료 7,123원으로, "호가폭 교차만" 모형(약 9만원)과 같은 크기다. 슬리피지 0 시나리오가 DEMO 체결에 가깝고, 0.5틱·1틱은 보수 가정이다. 어느 시나리오에서도 결론은 같다.
- 수익이 특정 하루에 몰렸는지(하루 집중도), 최대낙폭, 강제청산 손익은 [strategy_comparison.csv](results/strategy_comparison.csv)에 전략·분할·시나리오별로 있다. 거래 수가 적어 Sharpe·승률은 성능 증거로 쓰지 않는다.

## 16. LLM 사용에 따른 추가 가치

| 비교 | 결과 | 근거 |
|---|---|---|
| 팩터 예측력(IC) | **있음** — 기준선 신호 Test −0.11 대비 LLM 팩터 절댓값 0.13~0.23, Validation에서도 방향 일치 | 10.1절 |
| 비용 차감 투자 성과 | **확인되지 않음** — LLM 단일·복합 모두 표본 외 거래 0건(비용 게이트) | 10.2절 |
| 기준선 대체 | 없음(기준선도 실패 → SHADOW) | `selected_strategy.json` |
| Quant Only vs Quant + LLM VETO (장중 검토) | 차이 없음 — 11/11 진입 구간 9봉을 읽기 전용 재생한 결과 9/9 `FOLLOW_QUANT`, 어느 쪽이든 주문 0건. VETO 분기는 실제 모델로 관측되지 않음 | [reports/llm_shadow_20261111/](reports/llm_shadow_20261111/README.md) |
| 연구 생산성 | 2라운드 약 36초·약 0.06달러로 서로 다른 기제 14개의 유효 수식. 1라운드 실패(차원 오류)·중복을 2라운드에서 줄임 | `factor_candidates.json`의 `llm_rounds` |

팩터 생성 효과(사전 연구)와 장중 위험 검토 효과(VETO)는 따로 측정했고 섞지 않았다. LLM이 준 것은 "수익"이 아니라 **검증 가능한 가설의 폭과, 그 가설이 왜 비용 앞에서 무너지는지에 대한 설명 가능한 증거**다.

## 17. 실패 사례·한계·개선 방향

**실패 사례**
- 모멘텀 가설(`seed_relmom_10`)은 방향이 반대였다(반전). LLM도 2라운드에서 이를 반영해 반전형으로 고쳤고, 순위가 같은 변형은 중복으로 걸러졌다.
- IC가 가장 높은 팩터가 호가 왕복 효과였다. IC만으로 팩터를 고르면 체결 불가능한 신호를 고르게 된다.
- 기준선 평균회귀는 게이트를 통과한 표본 외 3건이 모두 손실이었다(변동성이 큰 구간은 되돌림이 아니라 추세였다).
- 첫 SHADOW 실행은 지연 틱 1건으로 7분 만에 멈췄고, REST 분봉 초기 공급은 NH 응답 문제로 실패했다.

**한계**
- 표본 21거래일. 최근 급등락 구간(코스피200 선물 일 3~5% 변동)에 치우쳐 있다.
- 과거 호가·체결 자료가 없어 호가폭·슬리피지는 가정이다. 백테스트는 전량 체결을 가정한다.
- 과거 대부분은 삼성전자 100원 틱 구간이다. 오늘 비용은 bp로 환산해 적용했지만 500원 틱에서의 가격 이산화는 재현하지 못한다.
- 연구 베타(이전 5세션 5분 수익률)와 실시간 엔진 베타(20일 일별 수익률)가 다르다.
- 실시간 분봉은 종가·거래량만 있어 OHLC를 쓰는 팩터는 SHADOW 기록에서 종가로 대체된다.
- 실행기는 NH 응답에서 계약당 평균체결가를 검증하지 못하면 손익을 null로 둔다. 손익은 계좌 예수금 변동으로 확인한다.
- 운영자 제어는 가상 브로커로만 검증했다. 신규 진입 중지는 감독 프로세스가 재시작 직후 새 실행에 다시 전달하지만, 새 프로세스가 명령 채널을 열기 전 몇 초 동안은 적용되지 않는다.
- 선정된 LLM 팩터가 없어 "검증된 팩터의 실거래 반영"은 SHADOW 기록까지만 구현했다.

**개선 방향**
1. 삼성전자 레그를 지정가(수동 호가)로 바꿔 틱 비용을 지불하지 않는 체결 모형 — 부분체결·미체결 위험과 함께 검증.
2. 비용이 낮은 SK하이닉스–미니코스피200(왕복 약 20bp)을 한도 변경 승인 후 재검토. 다만 기준선은 이 쌍에서도 표본 외 손실이었다.
3. 5분·15분 봉과 더 긴 보유로 신호 크기를 비용 위로 올리는 방향의 LLM 탐색.
4. 표본 60거래일 이상 확보 후 Block Bootstrap으로 유의성 재평가.
5. 실시간 호가를 계속 저장해 비용 가정을 실측으로 교체.

---

## 폴더 구성

```text
week04/
├── README.md                     이 문서
├── run_strategy.py               BACKTEST / SHADOW / DEMO 진입점
├── supervisor.py                 재시작 감독(재시작 조건·일일 손실 한도·분봉 이어받기)
├── reporting.py                  실행 근거 → results/ 정리
├── config/domestic_demo.yaml     모드·월물·위험 한도·승인 기록
├── research/                     factor_dsl · factor_generator · factor_validator · factor_selector
│                                 backtest · data · pipeline · instruments · collect_bars
├── dashboard/                    state · console · server · control · page.html
├── Opportunity Engine/           기존 엔진(시세·후보·LLM 검토·주문·체결·복구) + operator_control
├── data/research/minute_bars/    NH 1분봉 원본(6종목 × 22거래일)
├── results/                      instrument_selection · factor_candidates · factor_validation
│                                 strategy_comparison · selected_strategy · signals · factor_signals
│                                 orders · fills · trades · account_snapshots · pnl_summary
│                                 execution_report · research_<pair>/ · tests/
├── screenshots/                  실제 대시보드 화면
└── tests/                        연구·감독·대시보드·모드 테스트
```

실행 폴더(`Opportunity Engine/results/…`)의 원시 웹소켓·원장은 Git에 넣지 않는다. 결과 파일의 주문번호는 해시로 가리고 계좌번호·인증값은 기록하지 않는다.
