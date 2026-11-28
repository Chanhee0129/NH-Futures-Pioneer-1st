# Papers 02–06 — 선행연구 접근 기록 및 방법론 노트

| 항목 | 내용 |
|---|---|
| 접근일 (date accessed) | **2026-11-29** |
| 대상 | P02 Commodity network / P03 HF stat-arb (China) / P04 AlphaAgent / P05 Intraday predictability (China) / P06 Deflated Sharpe Ratio |
| 접근 방법 | DOI → 출판사 페이지, 이후 open-access 사본(arXiv, 저자 홈페이지, 저널 미러, RePEc). 로그인 필요한 페이지는 시도하지 않음 |
| 기계판독용 요약 | `papers02_06_access.json` (같은 폴더) |

> **작성 규칙**: 원문 직접 인용은 15단어 미만, 극소수만 사용. 나머지는 모두 의역(paraphrase). "읽은 것"만 기록하며, 읽지 못한 부분은 "확인 못함"으로 명시. "(우리 관찰)" 표시는 논문 주장이 아니라 우리 판단임.

## 요약표

| ID | 논문 | 전문 확보 | 텍스트를 준 URL |
|---|---|---|---|
| P02 | Xu & Ye (2023), Commodity network and predictable returns, JFM 43(10) | **아니오 (ABSTRACT_ONLY)** | IDEAS/RePEc 초록만 |
| P03 | He, Wang, Liu & Huang (2023), JIK 8(4) 100429 | **예 (FULL_TEXT)** | elsevier.es 저널 미러 (수식은 이미지라 텍스트로 추출 불가) |
| P04 | Tang et al. (2025), AlphaAgent, KDD 2025 | **예 (FULL_TEXT)** | arXiv HTML v2 |
| P05 | 郭彪 (Guo) & 朱俊平 (Zhu) (2026), JBF 192, 107834 | **아니오 (ABSTRACT_ONLY + 서론 번역본)** | 제3자 중국어 재게재 페이지 (초록·서론·절 요약만) |
| P06 | Bailey & López de Prado (2014), JPM 40(5) | **예 (FULL_TEXT, 저자 사본)** | davidhbailey.com PDF (2014-07-31 버전) |

---

## P02 — Commodity Network and Predictable Returns

### 접근 상태

| URL | 상태 | 비고 |
|---|---|---|
| https://doi.org/10.1002/fut.22420 | FAILED | onlinelibrary.wiley.com 으로 302 리다이렉트 |
| https://onlinelibrary.wiley.com/doi/10.1002/fut.22420 | FAILED | HTTP 403 |
| https://ideas.repec.org/a/wly/jfutmk/v43y2023i10p1423-1449.html | ABSTRACT_ONLY | 초록, 서지정보 |
| https://econpapers.repec.org/RePEc:wly:jfutmk:v:43:y:2023:i:10:p:1423-1449 | ABSTRACT_ONLY | 초록 동일, working paper 링크 없음 |
| https://www.researchgate.net/search/publication?q=Commodity%20network%20and%20predictable%20returns | FAILED | HTTP 403 |

웹 검색에서도 SSRN/저자 홈페이지 working paper 사본은 찾지 못함.

### 서지

Qi Xu, Yang Ye. *Journal of Futures Markets* 43(10), 2023, pp. 1423–1449.

### 초록만으로 알 수 있는 것 (의역)

- **대상**: commodity 수익률 간 lead-lag 관계. **32개 commodity**.
- **네트워크**: commodity 간의 **dynamic + directional network**을 추정함. 즉 시간에 따라 변하는 방향성 있는 네트워크.
- **예측변수**: 이 네트워크로 "**commodity network momentum**"이라는 예측변수를 만들고, cross-commodity information spillover를 포착한다고 설명.
- **결과 (초록 주장)**: 기존 commodity characteristics를 통제해도 network momentum이 미래 수익률을 유의하게 예측함.
- **해석**: 기존 lead-lag 연구와 달리 underreaction이 아니라 **overreaction**에 부합한다고 주장. 효과는 attention-grabbing, lottery-like, limits to arbitrage가 큰 commodity에서 더 강하고, 연결된 commodity에서의 extrapolation이 기여한다고 함.

### 프로젝트 필요 항목 — 확인 불가

| 항목 | 상태 |
|---|---|
| 네트워크 구축 방법 (Granger causality / correlation / 회귀 등) | **확인 못함**. 초록에는 "dynamic and directional"이라는 말만 있음 |
| 추정 window 길이, 데이터 빈도, 표본 기간 | **확인 못함** |
| network momentum의 정확한 정의 (연결된 수익률의 가중합인지 등) | **확인 못함** |
| edge 방향의 의미 (leader → follower 등) | **확인 못함**. directional이라는 사실만 확인 |
| validation 설계, 거래비용 | **확인 못함** |
| 수치 결과 | **확인 못함** |

> (우리 관찰) "directional network"라는 표현만 보면 Granger-type 또는 lagged regression 기반 방향성 그래프일 *가능성*은 있지만, 이는 추측이므로 구현 근거로 쓰면 안 됨. 전문을 확보하기 전까지 P02는 "아이디어 출처(network momentum 개념)"로만 인용할 것.

---

## P03 — An Innovative High-Frequency Statistical Arbitrage in Chinese Futures Market

### 접근 상태

| URL | 상태 | 비고 |
|---|---|---|
| https://doi.org/10.1016/j.jik.2023.100429 | FAILED | linkinghub.elsevier.com 302 리다이렉트 |
| https://linkinghub.elsevier.com/retrieve/pii/S2444569X23001257 | FAILED | "Redirecting" 페이지만 반환 |
| https://www.sciencedirect.com/science/article/pii/S2444569X23001257 | FAILED | HTTP 403 (봇 차단; 논문 자체는 OA) |
| https://elsevier.es/es-revista-journal-innovation-knowledge-376-articulo-an-innovative-high-frequency-statistical-arbitrage-S2444569X23001257 | **FULL_TEXT** | 본문, 표 1–3, 결론, 한계 전체. **수식은 이미지라 텍스트로 추출 불가** |

### 서지

Chengying He, Tianqi Wang, Xinwen Liu, Ke Huang (corresponding). *Journal of Innovation & Knowledge* 8(4), 2023, 100429. 소속: Guangxi University 외.

### Data

- **시장**: 중국 commodity futures (3대 상품거래소. 본문에 거래소명은 개별 명시 안 됨).
- **종목**: **47개** commodity (Table 1). 귀금속/비철 8 (AU, AG, CU, AL, ZN, PB, NI, SN), 철강 6 (RB, I, HC, SS, SF, SM), 에너지 6 (ZC, J, JM, SC, FU, BU), 경공업 2 (FG, SP), 화공 10 (RU, L, TA, PP, EG, EB, MA, V, UR, SA), 곡물·유지 9 (C, A, CS, RR, M, Y, RM, OI, P), 소프트 3 (CF, SR, CY), 농부산물 3 (JD, AP, CJ).
- **빈도**: **5-minute** OHLCV + open interest. 야간장은 삭제해 하루 **45개 bar**.
- **출처**: JoinQuant. 연속가격은 롤오버 대신 **JoinQuant이 제공하는 commodity price index**를 사용했다고 서술 (price gap 회피 목적).
- **기간**: 처음에는 2019-01-04 – 2021-12-30 (22,455 obs)이라고 하고, 야간장·결측 제거 후 실제 span은 2019-12-09 – 2021-12-29라고 서술.
- **분할 (보고된 결과에 쓰인 것)**: IS 2019-12-09 09:00 – 2021-08-03 14:55 (17,963 obs, 80%) / OOS 2021-08-04 09:00 – 2021-12-29 14:55 (8,981 obs, 20%). 표 캡션 기준.
- 두 번째 분할(60/40)도 언급하지만 날짜 기술이 앞뒤가 맞지 않음 (우리 관찰).

### Method

1. **Pair 후보 전수조사**: 47개에서 가능한 **1,081개 pair 전부**(47×46/2)를 대상으로 함.
2. **검정**: spread에 대해 **ADF test**(stationarity), 그리고 **cointegration test**(Engle-Granger 1987 프레임 인용, ECM 형태 서술). 통과한 pair만 남김 → 본문은 **95개 pair**라고 쓰지만 Table 2에는 0–97번(98개)이 나열됨 (우리 관찰: 불일치). 유의수준은 명시 안 됨(Table 2 p-value는 모두 0.05 미만으로 보임). ADF lag 설정도 명시 안 됨.
   - 본문은 "통계적으로 유의하거나 **산업 논리에 맞는**" pair를 얻었다고 표현해, 순수 통계 필터만 쓴 것인지 판단 여지가 있음.
   - Johansen test의 eigenvector를 arbitrage ratio로 쓴다는 문장도 있으나, 이후 hedge ratio는 Kalman filter로 계산한다고 함. 둘의 관계가 본문에서 명확하지 않음.
3. **Hurst filter**: spread의 Hurst exponent **H < 0.5**(anti-persistent)인 pair만 사용. 계산법은 DFA 대신 **adaptive fractal analysis (AFA)** (Riley et al. 2012 인용). window 길이는 명시 안 됨.
4. **Kalman filter hedge ratio**: 일반 state-space 모형(signal eq. + state eq., 정규 오차, state는 1차 VAR)으로 **dynamic arbitrage ratio**를 추정한다고 서술. Kalman을 쓰면 window 길이를 정할 필요가 없다고 주장.
   - **구체적 사양(상태 벡터 구성, Q/R noise 분산, 초기값)은 본문 텍스트에서 확인 못함** (수식이 이미지로 들어가 있고, 서술은 교과서 수준 일반론).
5. **Spread**: Spread = Y − (Arbitrage Ratio)·X.
6. **Half-life**: spread를 lagged spread에 Kalman regression한 계수로 mean-reversion half-life 계산.
7. **Z-score**: half-life 길이의 rolling mean/std로 spread를 정규화.
8. **매매 규칙** (Gatev et al. 2006 방식 변형):
   - Z가 **+2.0**을 상향 돌파 → spread short. Z가 **−2.0**을 하향 돌파 → spread long. (본문 7번 단계는 "upper 2.0, lower 2.0"으로 표기 — 하단은 −2.0으로 해석)
   - **Z = 0** 복귀 시 청산.
   - **stop-loss 규칙 없음** (본문에서 찾지 못함). 장 마감 강제청산 여부도 명시 없음.
   - 포트폴리오는 pair별 **equal market value**.
9. 성과지표: cumulative compound return, Sharpe ratio.

### 거래비용

- 초록과 결론은 "**after considering transaction costs**"라고 반복하지만, **수수료율, 슬리피지, 증거금 가정은 본문 어디에도 수치로 나오지 않음** (텍스트 전체에서 cost/fee/commission/slippage 검색으로 확인).

### Validation 설계

- 단일 IS/OOS holdout. walk-forward나 재추정 주기 없음.
- 본문은 data snooping을 줄이려고 entry Z-score 수준과 spread 이동평균 window를 **IS와 OOS 데이터를 모두 사용해** 추정했다고 서술 → (우리 관찰) 이는 OOS 오염이며, OOS 결과의 독립성을 약화시킴.
- pair 선정(ADF/cointegration)이 어떤 구간 데이터로 이뤄졌는지 명확하지 않음 ("using the sample data").

### 결과 (Table 3, 보고값 그대로)

| 지표 | In-sample | Out-of-sample |
|---|---|---|
| cumulative_return | 0.811 | 0.214 |
| CAGR | 0.432 | 0.613 |
| max_drawdown | 0.01 | 0.02 |
| daily_sharpe | 34.25 | 37.43 |
| monthly_sharpe | 10.30 | 18.06 |
| daily_vol | 0.011 | 0.013 |

- 벤치마크: 같은 OOS 기간 Wenhua Commodity Index buy-and-hold는 수익 31%, MDD 15% (Fig. 8 관련 서술).
- 개별 pair: IS 최고 PB–AG 123.8%, OOS 최고 NI–ZN 47.9%.
- 문서 내 불일치 (우리 관찰): 초록은 OOS MDD "1% 이하"라고 하나 Table 3은 0.02. 본문 OOS daily Sharpe 37.25 vs 표 37.431.

### 저자가 밝힌 한계 (결론부)

- entry/exit Z-score 조합을 최적화·민감도 분석하지 않음.
- 5-minute 데이터만 사용 (1초–1분, 30분–1시간 등은 미검증).
- Kalman 외 다른 filter와 비교 안 함.
- training 기간 길이와 Kalman 재보정 주기를 연구하지 않음.
- main continuous contract 기준 백테스트 — 실거래에서는 월별 실제 계약에 대응해야 함.

### 우리 관찰 (프로젝트 관점 주의점)

- 데이터 섹션은 **비거래 가능한 price index**를 썼다고 하고, 한계 섹션은 **main contract**를 썼다고 함 — 어느 쪽이든 실제 체결 가능성과 롤 비용이 반영되지 않음.
- daily Sharpe 30 이상, MDD 1–2%는 거래비용 수치가 공개되지 않은 상태에서 매우 비현실적. **재현 근거가 아니라 "방법 템플릿"으로만** 참고할 것.
- 1,081 pair 전수검정 → 다중검정 문제(P06 DSR이 정확히 겨냥하는 상황). 논문은 이를 보정하지 않음.

---

## P04 — AlphaAgent: LLM-Driven Alpha Mining with Regularized Exploration to Counteract Alpha Decay (KDD 2025)

### 접근 상태

| URL | 상태 | 비고 |
|---|---|---|
| https://doi.org/10.1145/3711896.3736838 | FAILED | dl.acm.org 로 302 리다이렉트 |
| https://dl.acm.org/doi/10.1145/3711896.3736838 | FAILED | HTTP 403 — KDD 게재본과 arXiv v2 차이 **확인 못함** |
| https://arxiv.org/abs/2502.16789 | ABSTRACT_ONLY | 초록, v1 2025-02-24, v2 2025-06-09 |
| https://arxiv.org/html/2502.16789v2 | **FULL_TEXT** | 본문, 수식(LaTeX alt-text), Table 1–2 전부. 본 노트는 v2 기준 |

### 서지

Ziyi Tang, Zechuan Chen, Jiarui Yang, Jiayao Mai, Yongsen Zheng, Keze Wang, Jinrui Chen, Liang Lin. arXiv:2502.16789v2, KDD 2025.

### 목적함수 (Sec. 3.1)

$$f^{*}=\arg\max_{f\in\mathcal{F}}\;\mathcal{L}\bigl(f(\mathbf{X}),\mathbf{y}\bigr)-\lambda\,\mathcal{R}_{g}(f,h)$$

- $\mathcal{L}$: 예측력(예: IR/IC 류), $h\in\mathcal{H}$: market hypothesis, $\mathcal{R}_g$: complexity + hypothesis alignment + novelty.
- non-convex이므로 $\mathcal{L}$과 $\mathcal{R}_g$를 **alternating optimization**한다고 서술. 수렴 분석은 없음. λ 값 미보고.

### Factor 표현: AST + operator library (Sec. 3.2.1)

- hypothesis를 operator library $\mathcal{O}$(rolling min/max, moving average, conditional 등. 전체 목록은 본문에 없음)로 조립한 **abstract syntax tree (AST)** factor로 변환. leaf = raw feature (`$open, $high, $low, $close, $volume`), internal node = operator (예: `TS_MIN`, `SMA`).
- 절차: (1) hypothesis의 핵심 구절을 operator에 매핑 → (2) window 등 숫자 파라미터 할당 → (3) AST 조립.
- 코드 생성 대신 symbolic assembly를 쓰는 이유: 코드 실행 오류·패키지 버전 불일치 회피 (ablation에서 dev success rate 0.83 vs 0.75).

### 세 가지 regularization

**(1) Complexity control (Sec. 3.2.2, Eq. 4)**

$$\mathcal{R}_{g}(f,h)=\alpha_{1}\,\mathrm{SL}(f)+\alpha_{2}\,\mathrm{PC}(f)+\alpha_{3}\,\mathrm{ER}(f,h)$$

- SL = symbolic length (AST 크기 계열. 정확한 계산식은 미제시), PC = free parameter 개수(window 길이 등).
- α 값 미보고.

**(2) Originality — AST similarity로 중복 측정 (Eq. 5–6)**

$$s(f_i,f_j)=\max_{t_i\subseteq T(f_i),\,t_j\subseteq T(f_j)}\bigl\{\,|t_i| : t_i\cong t_j\bigr\}$$
$$S(f)=\max_{\phi\in\mathcal{Z}} s(f,\phi)$$

- **중복 측정 방법**: 두 factor AST 사이에서 **구조적으로 isomorphic한 가장 큰 공통 subtree의 노드 수**. 신규 factor의 originality 점수는 alpha zoo $\mathcal{Z}$ 안 모든 factor와의 최대값.
- alpha zoo 예시로 **Alpha101** (Kakushadze 2016)을 명시. 실험에서는 각 trial의 최적 factor를 zoo에 계속 추가함.
- $[0,1]$ 정규화는 "appropriate scaling"이라고만 함. **중복 기각 threshold는 제시되지 않음.**

**(3) Hypothesis–factor alignment (Eq. 7)**

$$\mathcal{C}(h,d,f)=\alpha\,c_{1}(h,d)+(1-\alpha)\,c_{2}(d,f),\quad \alpha=0.5$$

- $c_1$: factor 설명 $d$가 hypothesis $h$의 타당한 구현인가. $c_2$: 수식 $f$가 설명 $d$와 일치하는가. 둘 다 $[0,1]$, **LLM이 채점**(judge 모델·프롬프트·rubric은 미공개).
- 예: 설명은 liquidity를 말하는데 수식에 volume 등이 없으면 $c_2$가 낮음.

**결합 (Eq. 8)**

$$\mathrm{ER}(f,h)=\beta_{1}\,S(f)+\beta_{2}\,\mathcal{C}(h,d,f)+\beta_{3}\log\bigl(1+|\mathcal{F}_{f}|\bigr)$$

- $\mathcal{F}_f$: factor가 쓰는 raw feature 집합 (feature 과다 사용 벌점). β 값 미보고.
- 본문은 ER이 **낮을수록 좋다**고 함. (우리 관찰) 그런데 $\mathcal{C}$는 높을수록 정렬이 좋으므로 $+\beta_2$ 부호와 모순됨 — 구현 시 $1-\mathcal{C}$ 또는 $-\beta_2$로 해석해야 함. 논문은 이를 해명하지 않음.

### Agent loop (Sec. 3.3, Fig. 1)

- **Idea agent**: chain-of-thought로 hypothesis 생성. 4요소 = observations / knowledge / justification / specification(예: "10-day high/low" 같은 window). 사용자 지정 연구 방향으로 seed $h_0$을 만들고, 이후 과거 evaluation trace 피드백으로 수정.
- **Factor agent**: hypothesis당 **여러 후보 구현**(자연어 설명 + operator 수식) 생성 → complexity·alignment 기준으로 필터 → originality/alignment/complexity 제약을 만족할 때까지 수정. 성공/실패 사례 knowledge base 유지, 실패는 유형(hypothesis misalignment, structural complexity violation 등)별로 분류해 재발 방지.
- **Eval agent**: backtest로 predictive / return / risk 지표 산출, 유사 기존 factor 탐색, evaluation history를 idea agent에 피드백 → closed loop.
- 실험 운용: AlphaAgent와 RD-Agent 각각 **20 independent trials × 5 evolutionary rounds**, 각 trial의 최적 factor를 zoo에 넣고 최적 조합을 최종 결과로 사용 (Sec. 4.2).

### Data / Validation (Sec. 4.1, Table 1)

| 시장 | Train | Validation | Test |
|---|---|---|---|
| S&P 500 | 2015-01 – 2019-12 (1,258일) | 2020 (253일) | 2021-01 – 2025-01 (1,004일) |
| CSI 500 | 2015-01 – 2019-12 (1,219일) | 2020 (243일) | 2021-01 – 2025-01 (968일) |

- 주식(선물 아님), **daily**, OHLCV만 사용. Qlib. 데이터: Baostock(CSI 500), Yahoo Finance(S&P 500).
- 모델: base alpha 4개(intraday return, daily return, 20-day relative volume, normalized daily range) + 신규 alpha → **LightGBM (max depth 4)**, 다음날 수익률 예측, cross-sectional Z-score.
- 전략: **top-k dropout**, 상위 50종목, 하위 5종목 제외(교체).
- **거래비용**: CSI 500 매수 0.0005 / 매도 0.0015, S&P 500 매도만 0.0005.
- 기본 LLM: GPT-3.5-turbo (RD-Agent는 GPT-4-turbo).
- 단일 시간 분할 (walk-forward 아님).

### 주요 결과 (Table 2, test 기간)

| 시장 | 방법 | IC | ICIR | AR | IR | MDD |
|---|---|---|---|---|---|---|
| CSI 500 | AlphaAgent | 0.0212 | 0.1938 | 11.00% | 1.488 | −9.36% |
| S&P 500 | AlphaAgent | 0.0056 | 0.0552 | 8.74% | 1.0545 | −9.10% |

- Sec. 4.3 (Fig. 4): CSI 500에서 Alpha158·GP·RSI의 IC가 0.022–0.036에서 0 근처로 decay, AlphaAgent 15개 alpha는 IC ~0.02 유지.
- Sec. 4.5 ablation (100 rounds): hit ratio 0.29 vs 0.16(+81%), dev success 0.83 vs 0.75, token efficiency +23%.
- base LLM 비교(S&P 500): DeepSeek-R1이 ICIR 0.0615, AR 9.19%로 최고. RD-Agent 대비 IC 차이 t-test p = 0.0311 / 0.0109 / 0.0382.

### 한계 (별도 절 없음 — 본문에서 확인한 것)

- α, β, λ, SL 공식, similarity 정규화, 중복 threshold 미공개 → 그대로 재현 불가.
- LLM judge 미공개, LLM 출력의 확률성.
- 문서 내 불일치 (우리 관찰): 초록 "30% fewer tokens" vs Sec. 4.5 "23%"; test 기간 "2021–2024" vs "2021-01 – 2025-01"; ER 부호.
- 다중 trial(20×5) 결과 중 최적 조합을 보고 → 선택 편향 보정(DSR 등) 없음 (우리 관찰).

---

## P05 — Intraday Predictability in Commodity Futures: New Evidence from China's Retail-Dominated Market

### 접근 상태

| URL | 상태 | 비고 |
|---|---|---|
| https://doi.org/10.1016/j.jbankfin.2026.107834 | FAILED | linkinghub.elsevier.com 302 리다이렉트 |
| https://linkinghub.elsevier.com/retrieve/pii/S0378426626002086 | FAILED | "Redirecting"만 반환 |
| https://www.sciencedirect.com/science/article/pii/S0378426626002086 | FAILED | HTTP 403 |
| https://www.sciencedirect.com/science/article/abs/pii/S0378426626002086 | FAILED | HTTP 403 |
| https://n.ebiotrade.com/newsf/2026-10/20261002085336382.htm | ABSTRACT_ONLY | 제3자(生物通) 중국어 재게재: **초록 + 서론 전문 + 각 절 첫 1–2문장 + 결론 첫 문장 + CRediT**. 방법론·표·수치는 없음. 원문 영어가 아니라 **번역본**이므로 정확성 보증 불가 |

SSRN/working paper 사본은 검색에서 찾지 못함.

### 서지

郭彪 (Biao Guo로 추정되는 로마자), 朱俊平 (Junping Zhu로 추정). *Journal of Banking & Finance* 192, 107834 (2026). NSFC 72171225 지원. (영문 이름 표기는 중국어 페이지에서 확인한 한자 기준이며, 로마자 표기는 확인 못함)

### 초록 + 서론(번역본)에서 읽은 것

- **Data**: 중국 commodity futures **36개 계약**, **1-minute** 수익률, **2018–2024**.
- **예측변수**: **lagged cross-sectional returns** — 즉 다른 모든 계약의 과거 1분 수익률을 예측변수로 쓰는 lead-lag 설정. Chinco et al. (2019, 주식 1분 수익률 sparse 모형)을 commodity futures로 확장한 것이라고 스스로 위치시킴.
- **모델**: **Lasso, Elastic Net** 등 sparse linear 모형 vs random forest, gradient boosted regression trees, neural networks. **rolling window** 추정 + **out-of-sample 평가** + hyperparameter tuning (Gu et al. 2020 등 ML asset pricing 방식).
- **Horizon**: 예측력은 **1-minute horizon에서 가장 강하고 이후 빠르게 감소**. (다른 horizon의 구체 목록은 확인 못함)
- **결과 (초록 주장)**: sparse linear(Lasso/Elastic Net)가 비선형 모형보다 **일관되게 우수**. 신호는 짧지만 "합리적 거래비용"을 감안해도 살아남고 경제적으로 의미 있는 Sharpe를 낸다고 함.
- **Cross-sectional 특성**: 변동성 낮음, 유동성 낮음, open interest 높음, price dispersion 큼, retail 투기거래가 많은 계약에서 예측력이 강함. 만기 임박(증거금·포지션 한도 강화), 가격제한(limit-up/down) 사건 당일·익일에는 약함.
- **Robustness (절 요약)**: 거래 지연(trading delay) 도입 시 수익성, order book 변수 추가 효과, 장중 시간대별 변화(장 중반이 가장 강함), Lasso 선택 변수의 sparsity·persistence. **가장 중요한 cross-contract 신호는 경제적으로 연관된 같은 산업 내 계약에 집중**된다고 함.

### 프로젝트 필요 항목 — 확인 불가

| 항목 | 상태 |
|---|---|
| Lasso/Elastic Net 구체 사양 (lag 수, 표준화, λ·α 선택법, rolling window 길이) | **확인 못함** |
| out-of-sample R² 수치 및 정의 (벤치마크가 0인지 historical mean인지) | **확인 못함** |
| 거래비용 가정 수치 (틱, 수수료), 비용 전/후 Sharpe | **확인 못함** ("합리적 비용 후에도 유지"라는 주장만 확인) |
| 전략 구성 방식 (long-short, 보유기간) | **확인 못함** |

---

## P06 — The Deflated Sharpe Ratio: Correcting for Selection Bias, Backtest Overfitting and Non-Normality

### 접근 상태

| URL | 상태 | 비고 |
|---|---|---|
| https://doi.org/10.3905/jpm.2014.40.5.094 | FAILED | pm-research.com 으로 302 |
| https://www.pm-research.com/content/iijpormgmt/40/5/94 | FAILED | 로그인(SSO) 페이지로 리다이렉트 |
| https://papers.ssrn.com/sol3/papers.cfm?abstract_id=2460551 | FAILED | HTTP 403 |
| http://www.davidhbailey.com/dhbpapers/deflated-sharpe.pdf | **FULL_TEXT** | 저자 사본, 22쪽, "This version: July 31, 2014", JPM forthcoming 표기. PDF 텍스트 + 수식 페이지(7–10, 14쪽)를 이미지로 렌더링해 직접 확인 |

### 핵심 수식 (원문 Eq. 번호 유지)

**Eq. (1) — N개 독립 trial의 기대 최대 Sharpe** (N ≫ 1, trial SR들이 정규분포라고 가정)

$$
E\!\left[\max\{\widehat{SR}_n\}\right] \approx E\!\left[\{\widehat{SR}_n\}\right] + \sqrt{V\!\left[\{\widehat{SR}_n\}\right]}\left( (1-\gamma)\,Z^{-1}\!\left[1-\frac{1}{N}\right] + \gamma\, Z^{-1}\!\left[1-\frac{1}{N}e^{-1}\right] \right)
$$

- $\gamma \approx 0.5772$: **Euler-Mascheroni constant**, $Z$: 표준정규 CDF ($Z^{-1}$은 quantile), $e$: Euler 수.

**Eq. (2) — Deflated Sharpe Ratio = 기각 기준을 $\widehat{SR}_0$으로 둔 PSR**

$$
\widehat{DSR} \equiv \widehat{PSR}\!\left(\widehat{SR}_0\right) = Z\!\left[ \frac{\left(\widehat{SR}-\widehat{SR}_0\right)\sqrt{T-1}}{\sqrt{1-\hat{\gamma}_3\,\widehat{SR} + \dfrac{\hat{\gamma}_4-1}{4}\,\widehat{SR}^{2}}} \right]
$$

$$
\widehat{SR}_0 = \sqrt{V\!\left[\{\widehat{SR}_n\}\right]}\left( (1-\gamma)\,Z^{-1}\!\left[1-\frac{1}{N}\right] + \gamma\, Z^{-1}\!\left[1-\frac{1}{N}e^{-1}\right] \right)
$$

- $\widehat{SR}_0$은 Eq. (1)에서 귀무가설 $H_0: SR=0$ 하에서 평균항을 0으로 둔 것 (true SR이 0이어도 N번 시도의 최대값 기대치는 0보다 큼).
- $\widehat{SR}$: 선택된 전략의 추정 SR, $T$: 표본 길이(관측 수), $\hat\gamma_3$: 수익률 **skewness**, $\hat\gamma_4$: 수익률 **kurtosis** — **raw kurtosis (정규분포 = 3)**. 수치 예제에서 정규수익률을 $\hat\gamma_3=0, \hat\gamma_4=3$으로 둠.
- $V[\{\widehat{SR}_n\}]$: trial들 간 추정 SR의 분산, $N$: **독립** trial 수.
- **PSR (Probabilistic Sharpe Ratio)**: 사용자 지정 기준 $SR^*$보다 true SR이 클 확률 (Bailey & López de Prado 2012a). Eq. (2)는 이를 $SR^*=\widehat{SR}_0$에서 평가한 것. 일반형(우리가 Eq. 2에서 기준만 일반화해 적은 것):

$$
\widehat{PSR}(SR^*) = Z\!\left[ \frac{\left(\widehat{SR}-SR^*\right)\sqrt{T-1}}{\sqrt{1-\hat{\gamma}_3\,\widehat{SR} + \dfrac{\hat{\gamma}_4-1}{4}\,\widehat{SR}^{2}}} \right]
$$

- **단위 주의**: $\widehat{SR}$, $\widehat{SR}_0$, $V$, $T$는 같은 빈도(비연율화)여야 함. 예제에서 연율 SR 2.5 → $2.5/\sqrt{250}$, 연율 분산 1/2 → $1/(2\cdot 250)$.

**Appendix A.1 — 표준정규 최대값 근사 (Eq. 5–6)**: iid 표준정규 $N$개의 기대 최대값 $\approx (1-\gamma)Z^{-1}[1-1/N] + \gamma Z^{-1}[1-1/(Ne)]$, 여기에 $\mu + \sigma\cdot$(위 값)으로 확장. Appendix A.2 시뮬레이션: N이 작을 때(50 미만) 약간 과대추정(분산 1에서 0.05 미만), N=1000에서 오차 약 0.006.

**Appendix A.3 — 독립 trial 수 추정 (Eq. 8–9)**

$$
\rho = \frac{\sum_{i=1}^{M}\sum_{j=1}^{M}\rho_{i,j} - M}{M(M-1)} = \frac{2\sum_{i=1}^{M}\sum_{j=i+1}^{M}\rho_{i,j}}{M(M-1)}, \qquad \hat{N} = \hat{\rho} + (1-\hat{\rho})\,M
$$

- $M$개의 상관된 trial에서 평균 상관 $\hat\rho$로 implied independent trials $\hat N$을 보간 ($\rho\to1$이면 $N\to1$, $\rho\to0$이면 $N\to M$). M을 그대로 쓰면 $E[\max]$를 과대평가.
- 저자 경고: 상관은 선형 의존만 측정, $M > T$이면 상관행렬이 ill-conditioned → 차원 축소 후 평균 상관 계산하거나 information theory(entropy, multi-information) 기반 추정을 권함.

### 수치 예제 (원문 p. 9–10) — 우리가 재계산해 일치 확인

- 입력: $N=100$, $V[\{\widehat{SR}_n\}]=1/2$ (연율), $T=1250$ (일별 5년), $\hat\gamma_3=-3$, $\hat\gamma_4=10$, 연율 $\widehat{SR}=2.5$.
- $\widehat{SR}_0 \approx 0.1132$ (비연율), $\widehat{DSR} \approx 0.9004 < 0.95$ → 95% 수준에서 기각.
- N=46이면 DSR 0.9505 (통과). 정규수익률($\hat\gamma_3=0,\hat\gamma_4=3$)이면 N=88에서 DSR 0.9505.
- 우리 Python 재계산: SR0 = 0.11317, DSR = 0.90040, N=46 → 0.95050, 정규·N=88 → 0.95049. **원문 수치와 일치.**

### Validation 관련 주장 (의역)

- holdout(IS/OOS)과 k-fold CV는 한 번의 시도처럼 평가하므로 **backtest overfitting을 막지 못함**. holdout을 여러 번 적용하면 false positive가 예상되는 결과가 됨.
- 백테스트 보고 시 **시도한 trial 수**가 반드시 공개되어야 한다고 주장.
- memory effect(평균회귀)가 있는 금융 시계열에서는 overfit 전략이 OOS에서 손실을 극대화할 수 있다고 주장 (증명은 Bailey et al. 2014 참조로 돌림).
- 실무 지침: 이론적으로 정당화되는 설정 중 약 1/e(37%)를 무작위로 시험한 뒤, 그때까지의 최고를 처음 능가하는 설정에서 멈추라는 secretary problem 규칙 제안.
- Harvey & Liu (2014)의 FDR 기반 threshold로도 DSR을 계산할 수 있다고 하며 병행을 권함.

### 한계 (본문에서 읽은 것)

- trial SR들이 정규분포라는 가정, $E[\max]$ 근사는 N ≫ 1 전제 (작은 N에서 약간 과대).
- **독립 trial 수 N 추정이 핵심이자 약점**: 평균상관법은 선형성·ill-conditioning 문제.
- HL threshold와 대체·보완 관계라고 스스로 밝힘 (DSR이 유일 해법이 아님).

### 프로젝트 적용 메모 (우리 관찰)

- Futures Alpha Graph에서 LLM/탐색이 생성한 모든 후보 factor·전략 설정을 **trial ledger**로 기록해야 $N$과 $V[\{\widehat{SR}_n\}]$을 계산할 수 있음. P03(1,081 pair 전수검정)과 P04(20 trials × 5 rounds)는 모두 이 보정 없이 최적 결과를 보고한 사례임.
