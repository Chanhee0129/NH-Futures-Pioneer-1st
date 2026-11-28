# Paper 01 — Large Language Models and Futures Price Factors in China

| 항목 | 내용 |
|---|---|
| 저자 | Yuhan Cheng, Yanchu Liu (corresponding), Heyang Zhou |
| 버전 | arXiv:2509.23609v1 [q-fin.PR], 2025-09-28 제출, 46 pages |
| 저널 | Journal of Futures Markets, DOI 10.1002/fut.70061 (저널판 본문은 열람하지 못함 — 아래 참조) |
| 접근일 | 2026-11-29 |

## 접근 상태 (Access status)

| URL | 상태 | 비고 |
|---|---|---|
| https://arxiv.org/html/2509.23609v1 | **FULL_TEXT** | HTML 본문 + Online Appendix A/B/C(표 A1, B1, C1–C5) 전체 확보. 본 노트의 모든 내용은 이 버전 기준 |
| https://arxiv.org/abs/2509.23609 | **ABSTRACT_ONLY** | 초록·메타데이터(제출일, 46 pages, 1 figure, q-fin.PR / cs.LG) |
| https://doi.org/10.1002/fut.70061 | **FAILED** | doi.org → onlinelibrary.wiley.com 302 리다이렉트 후 HTTP 403 (Cloudflare bot challenge). 저널 게재본이 arXiv v1과 다른지 **확인하지 못함** |

> 인용 규칙: 원문 인용은 15단어 미만, 소수만 사용. 나머지는 모두 의역. 수치는 arXiv v1 본문/표에 적힌 값만 기재.

---

## 1. Data (Section 4, Appendix A)

- **시장**: 중국 선물시장. 모든 stock index futures + 유동성 있는 commodity futures.
- **계약**: 104개 *leading and secondary continuous contracts* (주력·차주력 연속계약). 품목별 코드와 상장일은 Table A1. 104는 "계약 시리즈" 수이며, 품목 수(commodity 수)는 본문에 별도로 명시되어 있지 않음 (주력+차주력이므로 대략 절반 수준으로 추정되나, 이는 우리 추정이며 논문 수치 아님).
- **출처**: Wind financial database.
- **빈도**: **daily**.
- **변수**: futures name, date, basis, spot, futures premium and discount, open, high, low, close, volume, amount, return.
- **표본 기간**: 2010/01/04 – 2023/04/07 (일부 계약은 전 기간을 커버하지 않음).
- **분할**:
  - 신호/부호 결정용 기간: 2010/01/04 – 2017/12/29.
  - 저자들이 "In-Sample"이라 부르는 백테스트 기간: 2018/01/02 – 2023/04/07. 여기서 In-Sample은 "GPT 학습 cutoff 이전" 이라는 뜻(Table 2 notes). 즉 팩터 성과 평가 기간이면서 LLM의 사전지식 기준으로는 in-sample.
  - "Out-of-Sample" 기간: 2023/05/04 – 2024/10/31 (Section 5.2). GPT 학습 데이터 cutoff(2023년 4월) 이후.
  - OOS static 다중팩터의 부호 결정 기간: 2023/05/04 – 2023/12/31 (Table 10 notes).
- **문서 내 불일치(우리 관찰)**: Table 2/3 notes에는 "historical data from 2010 to 2021 used for reference"라고 되어 있어 본문(2017/12/29까지)과 다름. Table 1 IC는 2010–2023 전체 기간으로 계산됨(Table 1 notes).

## 2. LLM이 팩터를 생성하는 방식 (Section 3.1, Figure 1, Section 7)

- **LLM**: 주 실험은 GPT-4 (논문은 "GPT"로 지칭). 학습 데이터 cutoff를 2023년 4월로 기술. 비교 실험(7.1)에서는 GPT-4o, Copilot, Claude (본문 "Claude 3", Appendix C는 "Claude 3.5"로 표기 불일치).
- **정보 제공 원칙**: 실제 데이터는 주지 않고 **data schema(컬럼 이름과 의미)만** 제공. 저자들은 이를 zero-shot이라 부르며, 모델이 사용자 데이터와 학습 데이터를 교차참조할 위험을 제거한다고 주장(Section 1, 3.1). 선행연구 Cheng and Tang (2024)의 방법을 따름.
- **Prompt 설계 (Section 3.1, 의역)**:
  - 역할 부여: 선물에 투자하는 fund manager로서 새로운 risk factor를 brainstorm하라.
  - 데이터 형태: 여러 선물의 panel data가 `data`라는 DataFrame에 들어있다고 설명.
  - 출력 형식: 새 컬럼 하나를 factor로 생성하는 **Python 프로그램**을 달라.
  - 제약: 컬럼(futuresname, date, basis, spot price, futures premium and discount, open, high, low, close, volume, amount) 중 **최소 2개 이상** 사용, 팩터 이름과 구성 설명 제공, **독창성(originality)을 최우선**으로.
  - 프롬프트 뒤에 basis / spot price / premium-discount 용어 정의를 덧붙임.
  - 수학적 표기 대신 계산 알고리즘(f)을 코드로 직접 받음 — 시점 t와 그 이전 정보로 전 종목의 factor 벡터를 산출하는 함수.
- **반복 루프**: 이후 같은 대화에서 "Please generate another factor."로 반복 요청. 약 10개 이후 GPT가 schema 밖 변수를 쓰기 시작해, 컬럼 목록을 다시 상기시키는 프롬프트로 수정함.
- **코드 검증/디버깅 (Section 3.1)**:
  - GPT 코드에 **forward-looking bias(미래 데이터 사용)**가 자주 있었음 → 실행 전 forward-looking bias check, 그리고 저자들이 **코드를 수동 검토·수정**(Section 1).
  - 실행 중 division by zero, 무한 루프, 메모리 초과로 인한 segmentation fault 발생 → sparse/이상 출력 팩터는 제외.
  - 기존 문헌과의 중복 여부를 사람이 수동 검토(novelty check).
  - 성과 기반 피드백을 LLM에 되돌려주는 루프는 **기술되어 있지 않음** (생성 → 사람 검증 → 백테스트의 단방향).
- **생성 수**: 여러 개를 생성해 코드 구조에 맞는 **40개**를 최종 채택(Section 4). 총 생성 시도 수와 탈락 수는 기재되지 않음.

## 3. 팩터 예시와 카테고리 (Section 6.2–6.3, Table B1)

- 카테고리: momentum, volatility, sentiment, liquidity, others (Table B1 설명).
- Table B1은 **수식이 아니라 문장 설명**만 제공. 실제 Python 코드는 공개되지 않음.
- 예시(의역, Table B1 기준):
  - **IMVSI** (Innovative Momentum Volatility Sentiment Indicator, 본문에서 Factor 1): 5일-20일 종가 MA 차이(momentum) + 일간수익률 10일 표준편차(volatility) + premium/spot 비율(sentiment)을 정규화해 결합.
  - **ALOWS**: volume/open(유동성), 14일 ATR/spot(가격 진동), premium-discount 비율의 10일 EMA(sentiment)를 결합·정규화.
  - **MRSI** (본문 Factor 6): 10일 최고/최저 대비 괴리(극단 움직임) × 10일 평균 대비 거래량 이상치 × 가격-거래량 변화 상관(sentiment).
  - **FSI** (본문 Factor 7): Basis Impact, Premium/Discount Impact, Price Momentum, Volume and Amount Impact를 결합·정규화.
  - **MMLI** (본문 Factor 10): 일간 가격변화율 7일 평균(momentum) + volume/amount(유동성) 정규화 결합.
  - **FMAT** (본문 Factor 34): 일간 가격움직임, basis, 유동성 지표를 정규화 후 평균.
  - **FCSR**: close/spot − 1 (가장 단순한 basis형 팩터).
  - 기타: VASI(5일/30일 변동성비 × 상승/하락 합 비 × 가격-거래량 상관), BAVO(거래량 EMA 오실레이터 × basis/spot), SFCD(basis/basis MA × 10기간 거래량 변화율) 등.
- **번호 매핑 불일치(우리 관찰)**: Table B1의 행 순서와 본문 Factor 번호가 일치하지 않음. 예: FSI는 B1의 4번째 행이지만 본문은 Factor 7, FMAT은 B1의 25번째 행이지만 본문은 Factor 34. 따라서 B1 행 순서로 Table 2/7 성과를 매칭하면 안 됨.
- **저자 해석 (6.2)**: 고성과 팩터(1, 9, 17, 18, 22, 28, 31)는 가격·거래량·sentiment를 momentum/volatility와 다기간 MA·표준편차로 결합. 저성과 팩터는 단순 price-volume + 단순 정규화. 고성과 팩터는 **basis를 핵심으로 쓰지 않는 경향** → GPT가 선물 고유 메커니즘보다 주식식 price/volume 논리에 기운다고 해석.

## 4. 평가 방법 (Section 3.2, 4, 5)

- **단일팩터 포트폴리오**: 매일 factor 값으로 순위화 → long-short = 상위 10% long / 하위 10% short, long-only = 상위 10%. 즉 **daily 재구성**.
- **가중 방식**: 본문에 명시 없음 (equal-weight 여부 미기재).
- **다중팩터 (Cheng and Tang 2024 방식)**:
  - Static: 첫 구간의 long-short 연환산 수익률로 각 팩터 부호(polarity) 결정 → 표준화한 신호를 합산해 composite score.
  - Dynamic: 누적 과거 수익률에 따라 부호를 **매일** 재조정 후 종목별 평균 factor 값 산출. 부호 기준을 long-short 수익률로 할지 long-only 수익률로 할지 두 버전.
- **지표**: Annualized Return, Sharpe Ratio, Max Drawdown, 그리고 Spearman IC mean / IR (Table 1). 거래비용 0.025% 반영 버전 병기(단, 편도/왕복 여부 미기재).
- **Benchmark**: Fama-French·momentum·carry·basis 팩터나 Fama-MacBeth는 **사용하지 않음**. 대신 **IPCA (Kelly et al. 2017)**, IPCA-1~5 중 성과가 가장 좋은 **IPCA-5**를 벤치마크로 alpha 측정. IPCA 입력 특성은 GPT가 접근한 컬럼과 맞추고, 학습 기간 = 부호 결정 기간, 테스트 기간 = 백테스트 기간으로 정렬.
- **통계 검정**: alpha에 ***/**/* (1/5/10%) 유의성 표기만 있음. 회귀식, 표준오차 종류(Newey-West 등), t-stat 값은 **기재되지 않음**. multiple testing 보정도 없음.

## 5. 주요 결과 (본문/표에 적힌 값만)

**IC / IR (Table 1, 2010–2023 전체)**: Factor 22 IC 0.1673 / IR 0.6756, Factor 34 IC 0.3021 / IR 1.2645, Factor 7 IC −0.5821 / IR −3.5624.

**In-Sample 단일팩터 (2018/01/02–2023/04/07, Table 2–4)**
- Long-short: 40개 중 28개 양(+), 12개 음(−) 수익률. Factor 22 연환산 7.4961, Sharpe 8.8570 (최고). Factor 9 3.4037. 연환산 >1 팩터 7개. Factor 17 MDD 0.0298 (최저).
- Long-only: Factor 18 연환산 5.7249, Sharpe 11.4682. Sharpe >1 팩터 19개. Factor 7, 34는 음수 수익률, MDD 1.0.
- 거래비용 반영 예: Factor 1 long-short 2.8014 → 2.3534.
- IPCA alpha (Table 4): long-short에서 Factor 1, 2, 4, 9, 13, 14, 17, 18, 22, 28, 31, 38이 1% 유의. Factor 9 0.2551***, Factor 28 0.2281***, Factor 22 0.3812***. Factor 7 −1.1335***. Long-only: Factor 18 1.3927***, Factor 22 1.1835***.

**In-Sample 다중팩터 (Table 5–6)** (연환산 / Sharpe / MDD, 비용 전)
- Static long-only 0.6528 / 2.26 / 0.2704; static long-short 0.8111 / 3.0218 / 0.1623.
- Dynamic(long-short 기준) long-only 0.6533 / 2.7674 / 0.1596; long-short 1.3082 / 4.1289 / 0.0844.
- Dynamic(long-only 기준) long-only 0.5553 / 2.4939 / 0.2452; long-short 0.7121 / 2.6781 / 0.2189.
- IPCA long-short alpha: static 0.1330***, dynamic(long-only base) 0.1468***, dynamic(long-short base) 0.1248***.

**Out-of-Sample (2023/05/04–2024/10/31, Table 7–11)**
- 저자 요약: 대부분 팩터가 높은 수익·Sharpe 유지, in-sample에서 좋았던(나빴던) 팩터가 OOS에서도 상대적으로 좋음(나쁨).
- 단일 long-short 예 (Table 7): Factor 22 15.1197 / 8.8804, Factor 9 4.5350 / 8.0580, Factor 34 22.1293 / 13.5809, Factor 7 −0.9947 / MDD 0.9993.
- 다중팩터 (Table 10): static long-short 1.5955 / 3.4423 / 0.1489; dynamic(long-only 기준) long-short 2.1175 / 4.0800 / 0.0981.
- 다중팩터 IPCA alpha (Table 11, long-short): static 0.3022***, dynamic(long-only base) 0.1754***, dynamic(long-short base) 0.3418***.

**Robustness (Section 7, Appendix C)**
- 7.1 LLM 비교 (Table C1, LLM당 5개 팩터): 저자 평가는 GPT-4o가 가장 일관적, Copilot은 음수 수익 빈도 높음, Claude는 극단적 변동.
- 7.2 temperature/대화창: 10개 독립 대화 × 5개 팩터. 편차가 큼 (예: Factor1-2 long-short 연환산 24.3286 / Sharpe 16.4453, Factor2-2 −0.5450). 저자는 결론적으로 대화 차이가 성과에 큰 영향 없다고 주장.
- 7.3 Prompt: 역할·독창성 지시를 뺀 simplified prompt는 성과가 불안정하고 RSI·MACD 같은 기존 지표를 내놓는 경향. 4가지 주제(trend, statistical, stochastic, behavioral)의 specific prompt는 변동성이 크고 outlier가 있으나 평균적으로 simplified보다 낫다고 평가.

**우리 관찰 (논문 주장 아님, 해석 시 주의)**
- 연환산 수익률 7.5(=750%), 15.1, 22.1 및 Sharpe 8~13 수준은 일반적 선물 팩터 문헌 대비 비현실적으로 큼. 수익률 계산 방식(레버리지, 복리, 생존/연속계약 roll 처리)이 기술되지 않아 재현성 판단 불가.
- Factor 34는 IC 0.3021로 가장 높지만 in-sample long-short는 −0.9688 / MDD 1.0, OOS는 +22.13 — IC 부호와 포트폴리오 성과가 맞지 않음. Factor 7도 IC가 크게 음수인데 단일팩터 포트폴리오에 부호 반전이 적용되지 않은 것으로 보임 (단일팩터에는 polarity 미적용 추정).
- OOS static 다중팩터의 부호 결정 기간(2023/05/04–2023/12/31)이 OOS 평가 기간과 **겹침** → 해당 OOS 수치에는 look-ahead 소지.
- Table 3(long-only) notes에 short 포지션 문구가 복사되어 있고, Section 3.1에 "stock returns" 표현, Section 1 로드맵이 존재하지 않는 Section 9–10을 언급 — 편집 오류가 많음.
- 40개 팩터 중 사람이 선별한 집합이며 탈락 팩터 수·선별 기준이 불명확 → selection bias 가능.

## 6. 저자가 밝힌 한계 / bias 처리

- **Look-ahead (코드 수준)**: GPT 코드가 미래 데이터를 자주 썼다고 인정, 수동 검토·수정으로 처리(Section 1, 3.1).
- **LLM 학습 데이터 leakage**: 데이터를 주지 않는 zero-shot이므로 큰 우려가 아니라고 주장하고, cutoff(2023년 4월) 이후 약 1년 반을 OOS로 두어 검증(Section 1, 5.2). 저자들은 이 방식이 information leakage / data snooping 위험을 제거한다고 표현함 — 이는 저자 주장이며, 팩터 선별·부호 결정의 snooping은 다루지 않음.
- **GPT의 선물 이해 부족**: 고성과 팩터가 basis를 거의 쓰지 않음 → 선물 고유 메커니즘 이해에 gap이 있다고 인정(6.2).
- **출력 불안정**: 대화/temperature에 따른 편차, 지나치게 구체적인 prompt는 일반화가 떨어질 수 있음(7.2, 7.3).
- **기술적 실패**: 0으로 나누기, 무한 루프, segfault 등 → 필터링 필요(3.1).
- 명시적 "Limitations" 절은 없음. Multiple testing, 거래비용 가정의 현실성, 유동성/슬리피지, 연속계약 roll 효과는 논의되지 않음.

---

## Methods we will reuse (논문에서 그대로 가져올 것)

1. **Schema-only prompting**: 실제 가격/수익률은 주지 않고 컬럼 이름·정의만 제공, 출력은 `DataFrame → 새 factor 컬럼`을 만드는 Python 함수로 강제.
2. **역할 + 독창성 + 최소 2개 컬럼 사용** 제약, 팩터 이름과 설명 동시 요구. 반복 생성 중 schema 이탈이 생기면 컬럼 목록을 매 요청마다 재주입.
3. **실행 전 forward-looking bias 검사**와 **실행 안전성 필터**(0 나누기, 무한 루프, 메모리, sparse/이상 출력 제외).
4. **단일팩터 decile long-short / long-only** 평가 + Spearman IC / IR, 비용 반영 전/후 병기.
5. **Static vs dynamic polarity**를 이용한 다중팩터 합성 (단, 부호 결정 구간은 평가 구간과 반드시 분리).
6. **LLM 지식 cutoff 이후 구간을 별도 OOS**로 두는 설계, 그리고 LLM·prompt·대화창(temperature) 변화에 대한 robustness 실험 구조.
7. 저차원 latent-factor 벤치마크(IPCA)와 **입력 특성·기간을 정렬**해서 비교하는 원칙.

## What we must adapt for intraday NH futures (5-minute bars) — **[우리 제안, 논문 내용 아님]**

1. **Schema 교체**: basis / spot / premium-discount 일간 필드 대신 5분봉 OHLCV, 거래대금, 미결제약정(가능 시), 호가/체결 기반 필드(spread, imbalance), 세션 내 시각(bar index, 개장 후 경과분), 만기까지 잔존일. spot이 없는 해외선물은 basis 컬럼 제거 또는 근월-차월 calendar spread로 대체.
2. **Cross-section 축 재정의**: 논문은 104개 계약 cross-section 순위화. NH에서 실제 거래 가능한 종목 수는 적으므로 decile 정렬이 불가능 → (a) 시계열 신호(z-score 임계값) 평가, (b) 소수 종목 rank/pair 평가, (c) IC는 time-series IC 또는 pooled IC로 전환.
3. **Look-ahead 검사 강화**: 5분봉에서는 같은 bar의 close로 신호를 만들고 같은 bar에서 체결하는 오류가 핵심 위험. 신호 t → 체결 t+1 bar open(또는 보수적 체결가) 고정, rolling 창은 `shift(1)` 강제, 세션 경계(야간/주간, 휴장)를 넘는 rolling 차단, 자동 테스트(미래 데이터를 섞었을 때 신호가 바뀌는지)로 검증.
4. **거래비용 현실화**: 0.025% 고정 대신 종목별 tick size, 수수료, 슬리피지(최소 1 tick)를 명시. 과거 메모에서 확인된 tick 비용 문제를 감안하면 5분 회전율에서는 비용이 성과를 지배할 가능성이 큼 → 회전율·평균 보유시간을 필수 지표로.
5. **Leakage 기준 재설정**: 사용할 LLM의 지식 cutoff를 기록하고, cutoff 이후 구간만 진짜 OOS로 취급. 부호/임계값/파라미터 결정 구간과 평가 구간은 완전히 분리(논문 OOS static의 겹침 반복 금지). 생성·탈락된 **모든** 팩터를 로그로 남겨 selection bias 및 multiple testing(예: Deflated Sharpe, Bonferroni/FDR) 보정.
6. **연환산/Sharpe 계산**: 5분 수익률은 세션 길이 기준으로 연환산하고, 자기상관 보정 Sharpe와 일 단위 집계 Sharpe를 병기. 논문 수준의 극단적 Sharpe가 나오면 우선 버그(look-ahead, 체결가)로 간주.
7. **벤치마크**: IPCA는 소수 종목·intraday에 맞지 않을 수 있으므로 단순 기준(intraday momentum/reversal, 개장 범위 돌파, volume-weighted 기준)을 baseline으로 두고 alpha는 HAC(Newey-West) 표준오차로 보고.
8. **안전 경계**: 생성 팩터는 offline 백테스트·SHADOW까지만. 실주문/DEMO 주문은 별도 승인 절차 없이는 연결하지 않음.
