# Futures Alpha Graph — Beta 최종 연구 보고서

**LLM-guided Economic Graph for Intraday Futures Alpha Discovery** · NH선물 REST API Pioneer 최종 프로젝트 · 2026-11-29

> **최신 판정 (Overnight, 0절)**: Track A/B/C 모두 유효한 증거 없음 → NO-GO, 신규 LLM 호출 0회, NH 주문 0건.
>
> Beta 단계 한 줄 결론: 파이프라인(NH 전체 상품 탐색 → LLM 경제 관계·팩터 생성 → 정적·통계 검증 → 비용 반영 백테스트 → 동결 → Holdout → DEMO 게이트)은 실제 NH 데이터로 끝까지 작동한다. 그러나 **5개월 데이터(105 거래일)에서 비용과 선택 편향(DSR)을 견딘 전략은 없다.** LLM 경제 그래프·LLM 팩터가 통계적 관계나 사람이 정의한 관계, 기존 팩터보다 낫다는 증거는 **얻지 못했다.** 26일 Holdout에서 순손익이 양(+)인 전략 3개(CL·RB 자기 모멘텀, 사람 정의 관계 기반 MGC 네트워크 모멘텀)는 모두 DSR ≈ 0이라 우연과 구분되지 않는다. NH DEMO 주문은 보내지 않았다.

세부 수치는 자동 생성 보고서에 있다: [data_quality_report.md](data_quality_report.md) · [backtest_report.md](backtest_report.md) · [paper_track_report.md](paper_track_report.md) · [factor_registry_report.md](factor_registry_report.md) · [literature_access.md](literature_access.md). 화면 캡처는 [screenshots/](screenshots/).

## 0. Overnight Research Phase 업데이트 (2026-11-29) — 최종 판정

이 절이 최신 판정이며, 아래 1~11절은 Beta 단계(v1/v2) 기록으로 그대로 보존한다.
세부 보고서: [PAPER_FIDELITY_AUDIT.md](PAPER_FIDELITY_AUDIT.md) · [DAILY_UNIVERSE_AUDIT.md](DAILY_UNIVERSE_AUDIT.md) ·
[TRACK_A_REPORT.md](TRACK_A_REPORT.md) · [TRACK_B_REPORT.md](TRACK_B_REPORT.md) · [TRACK_C_REPORT.md](TRACK_C_REPORT.md) ·
[CROSS_TRACK_COMPARISON.md](CROSS_TRACK_COMPARISON.md) · [FINAL_RECOMMENDATION.md](FINAL_RECOMMENDATION.md) ·
[FACTOR_PERFORMANCE.csv](FACTOR_PERFORMANCE.csv) · [TRANSACTION_COST_COMPARISON.csv](TRANSACTION_COST_COMPARISON.csv) · [PHASE2_AUDIT.md](PHASE2_AUDIT.md)

### 0.1 원 논문과 현재 연구의 차이
상위/하위 10% 횡단면 포트폴리오, LS/LO, static/dynamic, IPCA-5는 논문 구조를 따른다. 차이: 시장(중국 상품 → NH 해외·국내 선물),
변수(미결제약정·현물·거래대금 없음 → Table B1 40개 중 정확 재현 2, 가정 8, 변형 7, 재현 불가 23), 다음 세션 시가 체결,
비용 C0~C4(+C3L/C4L), CAGR과 산술 연환산 분리(v1의 −100% 미만 "연환산"은 산술 정의 때문).

### 0.2 Track A/B/C 실제 결과 (모두 탐색적, 2026-10-23~11-27은 RETROSPECTIVE)

| Track | 핵심 결과 | 판정 |
|---|---|---|
| A 일봉 횡단면 (OV 51 / KR 13, universe-v2) | 단일 LS validation 비용 후 중앙 SR: OV B0 0.36 · B1 0.31 · B2(LLM) −0.09 / KR 0.42 · 0.02 · −0.11. DSR 최고 0.71(KR B0). 복수 팩터 최고 조합은 다음 구간에 부호 반전, C4에서 전부 손실 | 실패 |
| B 장중 graph-guided (v2) | PROPOSED validation 통과 0. 페어 거래당 gross −$0.6 vs 비용 $129.5. 저회전 B-LT v1도 전 그룹 retro 음수 | 실패 |
| C 일봉 순위 → 15–18 KST 1회 | dev C3L SR: C0 −0.42, C1(LLM) −3.29, C2(그래프) −2.89, C3 −1.52. Rank IC 모두 abs(t) < 1.2 | 실패 |

### 0.3 비교 실험 및 비용 분석
실패의 1차 원인은 예측력 부족(Rank IC ≈ 0, 페어 비용 전 이익 ≈ 0), 2차 원인은 얇은 엣지 대비 비용(장중 단일 상품
gross $28.5 vs 비용 $22.2, Track C C0 4.45bp vs 4.51bp). 일봉 정수 계약 결과는 연구용 비중과 거의 같아 계약 제약은 일봉의 원인이 아니다.
원월물(7~8월) 비용은 1틱 가정의 약 2배(유동성 계층 C3L).

### 0.4 기존 연구 대비 개선 여부
방법은 개선: 장기 NH 일봉 확보(B1 VALID 7 → 17, 창 길이 변경 없음), holdout 누수 없는 universe-v2와 시점별 편입, 국내·해외 분리,
세션 경계 중복·결측 분류, 유동성 계층 비용, CAGR/복리 MDD, 단순수익률 합산 수정. 성과는 개선 없음.

### 0.5 가장 유망한 금융공학적 가설 (forward 전용 후보, 증거 아님)
(1) 저회전 해외 일봉 횡단면 모멘텀/반전 (2) 국내 베타 중립 상대가치 (3) 단순 모멘텀 기반 15–18 KST 1회 거래.
LLM 팩터와 경제 그래프 특징은 기준선보다 낫지 않아 알파 후보에서 제외한다.

### 0.6 실패 원인 및 한계
예측력 부족 · 비용 · 얇은 표본(OV 학습 편입 평균 3.6개, 장중 5개월) · KR의 주식 방향성 집중(13개 중 8개) · 해외 만기 월물 미제공 ·
Track B는 holdout 포함 선정된 구 37개 universe에서 동결.

### 0.7 실제 NH API 활용 범위
읽기 전용: 종목 master, chart-daily(해외 상장 월물 전체, 국내 연결선물 cidx_yn=1), chart-minute(5분봉 페이징), 시세·주문가능수량 조회,
DEMO 계좌 읽기 점검. 주문 API는 이번 단계에서 호출하지 않았다.

### 0.8 LLM 비용
누적 **$1.9617** (9회, 상한 $50). Overnight 단계 **신규 LLM API 호출 0회 · 추가 비용 $0** — `configs/llm_policy.json`이 호출 전에 차단하며
테스트 `test_llm_policy_blocks_new_calls`로 검증.

### 0.9 테스트 결과
`pytest futures_alpha_graph/tests` **55 passed** (팩터 DSL·예견 방지, 다음 봉 체결, 비용·승수·Tick value, 정수 헤지 수량,
포트폴리오 리밸런싱·극성, 장중 보유 연장·창 종료 청산, Track C 실험군 공통 규칙·이전 세션 점수, LLM 차단, NH 주문 게이트,
동결 스냅샷 SHA-256, 웹사이트 API와 산출물 일치). Playwright로 9개 페이지 16개 화면 검사: 콘솔 오류 0, API 오류 0, 가로 넘침 0
(`screenshots/browser_check.json`).

### 0.10 NH DEMO 투입 가능성 및 다음 계획
**NO-GO.** 승인된 전략이 없어 주문 게이트가 닫혀 있다(REAL·DEMO 주문 0건). 다음 단계: 동결 Forward 프로토콜 2개를 2026-11-30부터
변경 없이 관찰 → 필요 시 universe-v2 후보를 새 버전으로 사전 등록·동결 → 최소 60거래일 forward 후 DSR·비용 기준 통과 시에만 DEMO 소액 검토.

---

## 1. 실제 확인한 선행연구

| ID | 논문·문서 | 접근 | 사용 |
|---|---|---|---|
| P01 | LLM and Futures Price Factors in China | arXiv v1 전문 + Appendix A/B/C (Wiley DOI 403) | Schema-only zero-shot 팩터 생성, Table B1 40개 팩터, 10% 분위 포트폴리오, static/dynamic 다중 팩터, IPCA-5 |
| P02 | Commodity Network and Predictable Returns | **초록만** (Wiley 403) | 네트워크 모멘텀 아이디어만. 구성 방법은 읽지 못해 우리 설계로 표기 |
| P03 | High-Frequency Statistical Arbitrage in Chinese Futures | 전문 (elsevier.es) | 전체 페어 5분봉 ADF + EG 공적분, 동적 헤지, z 진입·청산, 반감기 |
| P04 | AlphaAgent (KDD 2025) | arXiv v2 전문 (ACM 403) | AST 최대 공통 부분트리 중복 검사, 가설-수식 정합성 C, 복잡도 통제 |
| P05 | Intraday Predictability in Commodity Futures | **초록만** (ScienceDirect 403) | 상품 간 시차 수익률, Lasso / Elastic Net 비교 (설정은 우리 선택) |
| P06 | The Deflated Sharpe Ratio | 저자 PDF 전문 | SR0·DSR 공식 (논문 예제 SR0 = 0.1132 재현, 테스트 포함) |
| D01 | NHFutures Rest-Api-SDK docs/API.md | 전문 | 요청 필드, 페이지네이션 |

P02와 P05는 초록 외 세부 내용(수식·수치)을 인용하지 않았다. P01의 높은 수익률(예: Sharpe 8~13)은 재현 대상이 아니다. 노트에는 P01의 OOS 부호 결정 구간이 OOS와 겹치는 문제를 기록했다.

## 2. 방법론 구분 (수정 지침 §6)

**① 원 논문(P01)에서 직접 재사용**
- 데이터 없이 컬럼 이름·의미만 주는 zero-shot 생성. 역할(펀드매니저), 최소 2개 변수 사용, 독창성, 이름·경제적 의미·수식·코드 요구 (B2).
- 단면 순위 → 상위 10% 매수 / 하위 10% 매도, 상위 10% Long-only, 단일 팩터 포트폴리오.
- Static(학습 구간 성과로 부호 고정), Dynamic(실현 누적 수익률로 부호 갱신; LS 기준과 LO 기준을 구분).
- IPCA-1..5 적합 후 IPCA-5 대비 알파.

**② NH 데이터에 맞게 변경**
- 일봉 13년(중국 104개) → NH에서 확보 가능한 2026-07-01~11-27, 37개 대표 상품. 해외 만기 월물은 NH가 제공하지 않아 더 긴 이력을 얻을 수 없다.
- 현물·Basis·프리미엄·OI 없음 → Table B1 40개 중 **2개 그대로 재현, 8개 가정 포함 재현, 7개 변형(해당 요소 제거), 23개 재현 불가.**
- amount 미제공 → 거래량 × 종가 × 승수(USD)로 대체. 이 때문에 MMLI의 volume/amount는 1/(가격 × 승수)로 퇴화한다(보고서에 명시).
- 체결: 논문식 종가 체결(낙관적)과 다음 세션 시가 체결(주 결과)을 둘 다 보고.
- IPCA 특성은 같은 컬럼에서 만든 B0 6개 + 상수(논문 특성 목록 미기재).

**③ 다른 선물 연구에서 도입**
- P03: 페어 스프레드 z-score 평균회귀, ADF/EG, 반감기, (선택) Kalman 헤지.
- P05: 시차 수익률 예측(자체 과거 수익률·미국 주가지수 통제, HAC t), Lasso / Elastic Net.
- P04: 구조적 중복 검사, 가설-수식 정합성 검토, 복잡도 상한.
- P06: DSR. 실험군별 시도 수(팩터 × 12개 설정)로 계산.

**④ 우리 프로젝트의 새로운 제안 (확장 연구, 원 논문 재현 아님)**
- LLM Economic Knowledge Graph: 관계 유형 8종, 메커니즘·방향·적용·실패 조건·단위 주석, 별도 LLM 검토자 판정, 경제·통계·예측 3계층 분리 저장.
- Graph-guided Factor Generation: 관계·메커니즘을 근거로 한 장중 5분봉 팩터. 실행 코드가 아닌 **제한 DSL**(AST allowlist, 음수 시차 불가, 접두부 불변성 예견 검사)로 생성.
- 페어 스프레드 북과 단일상품 북 분리, 정수 계약 헤지, FX 환산, 롤 무예견 규칙.
- NH DEMO 게이트: OOS 통과 + 운영자 승인 파일(spec hash) + 환경변수 + 플래그 + kill switch + 위험 검사. LLM은 주문 경로에 없다.

**⑤ 실제로 검증을 통과한 전략**: 비용·DSR 기준으로는 **없음** (§6).

## 3. 실험 환경

- 데이터: NH DEMO REST(읽기 전용) — master 6종, 해외 product-detail / market-operations 전 페이지, chart-daily, chart-minute(5분, 206개 계약, 495봉/페이지).
- 5분봉 수집은 약 20분(1,216초), chart-minute 실호출 4,479회, 오류 0. 주문 0건.
- Universe: 472개 master 등록 → 433개 차트 조회 가능 → 427개 API 검증 → **40개 Research-eligible** → 40개 주문가능수량 조회. 체결 검증 0건이며 Tradable은 확정하지 않았다(REST probe는 별도 세션 결과를 가져와 표시).
- 연구 대상: 동일 기초자산 중복을 제거한 37개 대표 상품 + 에너지 차월물 4개.
- 거래 창: 15:00–18:00 KST, 당일 청산.
- Split(KST 거래일): train 2026-07-02~09-14(53일), validation 09-16~10-21(26일), holdout 10-23~11-27(26일), embargo 1일. 라벨은 최대 60분이고 일 단위 분할이라 purging이 필요 없다.
- 비용: 기본(수수료 $2.5/계약·편도, 반 틱 스프레드 + 반 틱 슬리피지, 다음 봉 시가 체결), 스트레스(수수료 $3.75, 1.5틱 슬리피지, 다음 봉 OHLC/4 체결). 실제 호가 이력이 없어 가정값이다.
- 모델: Claude Opus 5.5. LLM 호출 9회, 누적 비용 약 **$1.96 / 예산 $50**. 백테스트·거래 중에는 LLM을 호출하지 않는다.

## 4. LLM 연구 산출물

- 경제적 관계 24개(독립 검토 통과 20, HYPOTHESIS 4, 기각 0). 비용 $0.69.
- Proposed 팩터 20개(비용 $0.60, 팩터당 $0.03). 정합성 검토 1회.
- Schema-only B2 팩터: 일봉 20개, 장중 20개(비용 $0.54).
- Proposed 상태: 통계 기각 13, 비용 기각 3, 수식 무효 3(입력 결측), OOS 기각 1. 검증 통과 1개(F12, CL 근월-차월 스프레드 모멘텀), Holdout 순손익 −$4,205.
- B2 일봉: 20개 중 13개 유효. 7개는 60·120일 창을 써서 105일 표본으로는 계산할 수 없다.

## 5. 장중 Economic Graph 북 (B0-REL / B3 / B4 / Proposed)

Holdout은 기본 비용 기준이며, 순손익은 전략당 자본 $25,000 기준이다.

| 실험군 | 설계 | 팩터 | 검증 통과 | Holdout 통과 | Holdout 포트폴리오 순손익 | DSR(검증 최고) |
|---|---|---|---|---|---|---|
| B0-REL | 통계 관계 + 기존 팩터 | 20 | 0 | 0 | $0 | — |
| B3 | 사람(과제) 정의 관계 + 기존 팩터 | 11 | 2 | 1 | −$501 | 0.0004 |
| B4 | LLM 그래프 + 기존 팩터 | 20 | 0 | 0 | $0 | — |
| Proposed | LLM 그래프 + LLM 팩터 | 20 | 1 | 0 | −$4,205 | ≈0 |
| Baseline | 상품별 자기 모멘텀 | 37 | 2 | 2 | +$864 | ≈0 |

- 페어 스프레드 북: 모든 실험군에서 검증 통과 0. 정수 계약 헤지 제약(예: SI vs MGC는 5계약 이내 헤지 불가)과 비용이 결정적이었다.
- Holdout 통과 3개: TSMOM-CL(+$605, 25건), TSMOM-RB(+$259, 17건), B3-NET-MGC(+$400, 13건). 모두 스트레스 비용에서도 양(+)이지만, 132~444회 시도 대비 DSR ≈ 0이다.
- 질문별 답: B0-REL vs B4(LLM 그래프 vs 통계 관계), B3 vs B4(LLM vs 사람 관계), B4 vs Proposed(LLM 팩터의 추가 가치) — **어느 쪽도 우월하다는 증거가 없다.** 둘 다 0이거나 음(−)이고, 개발 구간 walk-forward도 B4 −$4,292 / Proposed +$1,790 / B3 +$854 / B0-REL −$4,304로 표본이 작다.
- 예측 그래프: 학습 구간 시차 회귀 84개 중 25개가 |t| ≥ 2였고, 검증 구간에서 같은 부호·|t| ≥ 2로 재확인된 관계는 13개. 경제적 인과와는 별개로 다룬다.

## 6. 원 논문 방식 Cross-sectional 북 (B0 / B1 / B2, 일봉·장중)

다음 세션 시가 체결, 기본 비용, Holdout 26일 연환산 기준. 26일 연환산은 변동이 매우 크므로 방향성만 참고한다.

| Arm | static LS | dynamic(LS 기준) LS | dynamic(LO 기준) LS | static LO |
|---|---|---|---|---|
| B0 기존 | −6% / SR −0.3 | −36% / −1.2 | −19% / −0.7 | −24% / −1.0 |
| B1 논문 재현 | −20% / −1.0 | +20% / 0.9 | +51% / 2.7 | −60% / −3.9 |
| B2 Schema-only LLM | −100% / −3.3 | −128% / −4.8 | +34% / 0.8 | −128% / −4.6 |
| B1+B2 | −77% / −2.2 | −130% / −5.5 | +38% / 1.0 | −144% / −5.0 |

- 장중(30분 리밸런스) B0i·B2i는 모든 조합이 손실이다(예: B2i static LS −69%, SR −10.3). 회전율 대비 비용이 수익을 압도한다.
- DSR(단일 팩터 최고): B0 0.38, B1 0.54, B2 0.59(일봉), 장중 B0i 0.07, B2i 0.005. 모두 0.95에 크게 못 미친다.
- IPCA-1..5는 학습 구간에서 적합된다(IPCA-5 train total R² 0.47). Holdout에서 B0 static LS의 IPCA-5 대비 알파는 연 124%(t 2.0)지만 원 수익률은 음(−)이다. 상품 37개·학습 53일로는 추정이 불안정하므로 실현 가능성 검토로만 본다.
- 정수 계약: 연구용 동일가중 포트폴리오는 $10만 자본에서 대부분의 다리가 0계약으로 반올림된다. 실행 가능 포트폴리오와 구분해야 한다(Portfolio Lab 표시).
- B1 결과(사전 등록 v1, 정규화 창 60일)에서는 17개 중 10개가 학습 구간 결측으로 제외되었다. 원인은 우리가 정한 60일 정규화 창이다. **사후 민감도 분석**(20일 창, Holdout을 본 뒤 실행했으므로 증거로 쓰지 않음)에서는 17개 모두 유효하고, B1 dynamic(LO) LS가 +62% / SR 3.7이었다. 사후 결과이므로 forward test로만 확인할 수 있다.

## 7. 시간적 무결성과 Holdout 기록

- OOS 1 — Holdout(10-23~11-27): 원 설계의 장중 북 v1 실행(2026-11-29 02:50 KST경)이 1회 개방했다. 동결 전략 5개.
- 그 후 검증기 버그 2건을 발견했다. ① NaN 비율을 얇은 상품의 무체결 봉까지 포함해 계산했다. ② 중복 판정을 작은 트리 기준·실험군 간 범위로 했다. v2는 이 규칙만 고쳤다. v2의 동결 전략 5개와 Holdout 결과는 v1과 **동일**하다(spec hash 일치). 다만 v2 이후 수치는 독립 테스트로 간주하지 않는다. v1 산출물은 `artifacts/run_v1_before_validator_fix/`에 있다.
- OOS 2 — LLM cutoff 이후: 사용한 데이터(2026-07-01~)는 이 환경에 명시된 모델 지식 cutoff(2026-06) 이후다. 그러나 공식 학습 데이터 cutoff를 이번 실행에서 독립적으로 확인하지 못해 **완전 분리를 주장하지 않는다.**
- 개정 설계(검증기 수정, 논문 트랙, 수정된 실험군)는 `configs/frozen_design.json`(sha `da9f94c8…`, 2026-11-29 03:02 KST)으로 동결했다. **2026-11-30 이후 새 데이터로만 forward test**(`research.forward_test`)를 한다. 현재 forward 거래일은 0일이다.
- 모든 후보와 실패 사례는 레지스트리에 보존되어 있고, Holdout 결과로 팩터나 관계를 재선정하지 않았다.

## 8. NH DEMO 거래 엔진 상태

- 읽기 전용 연결 점검 통과(토큰, 잔고 0, 주문 0, 주문 게이트 닫힘).
- DEMO 주문가능수량 조회(읽기 전용): 41개 근월물 중 40개 성공. 실패한 SUCZ26(HTTP 400, code 7004)은 결제 통화가 확인되지 않아 연구 대상에서도 제외되었다.
- 엔진: SIGNAL_ONLY가 기본이다. 주문은 6개 게이트를 모두 통과해야 하며, 페어 단일 다리 체결 위험 정책과 중복 신호 방지, 신선도·시각·손실 한도 검사를 구현했다. 단위 테스트는 가짜 broker로만 했다.
- **실제 DEMO 주문·체결은 없다.** Holdout 통과 전략 3개도 DSR 기준 미달이고 운영자 승인 파일이 없으므로 DEMO_APPROVED 상태인 전략은 없다. 주말에는 호가 재검증이 필요하다(정규 거래시간에 읽기 전용으로).

## 9. 실패 사례 (주요)

- LLM 페어·상대가치 팩터 9개는 검증 단계에서 모두 탈락했다(통계 또는 비용).
- PROPOSED-F12(근월-차월 스프레드 모멘텀): 검증 +$4,455 → Holdout −$4,205.
- B3-NET-RB: 검증 +$10,677(68건) → Holdout −$901.
- Schema-only 장중 팩터 20개: 30분 회전 비용 때문에 전부 손실.
- 세부 탈락 사유는 Factor Lab과 [factor_registry_report.md](factor_registry_report.md)에 있다.

## 10. 한계

- 105 거래일, Holdout 26일로는 통계적 유의성이 없다. 해외 만기 월물을 조회할 수 없는 NH 구조 때문에 이력을 늘릴 수 없었다(외부 데이터 미사용).
- 실제 호가·체결 이력이 없어 비용은 가정값이다. 15–18 KST는 미국 상품의 유동성이 얇은 시간이다.
- Table B1은 문장 설명뿐이라 재현에 가정이 들어간다. IPCA는 표본이 작아 불안정하다.
- LLM의 사전 학습 지식이 관계 선택에 미치는 영향을 완전히 제거할 수 없다.
- 실험군 간 후보 수가 다르다(B3 11개 vs 나머지 20개). DSR은 실험군별 시도 수로 보정했다.

## 11. 다음 개발 우선순위

1. 동결 설계 forward test(2026-11-30~)와 정규 거래시간 호가 재검증(읽기 전용).
2. 실제 FB 호가 수집으로 스프레드·슬리피지 실측 → 비용 가정 대체.
3. 거래 창 확장(미국 정규장 등)은 새 사전 등록과 새 forward 구간에서만 평가한다.
4. 노출 클러스터 상한(FX 7개, 금리·에너지 12개 등)을 적용한 단면 포트폴리오. 개정 설계로 사전 등록한다.
5. 운영자가 승인한 전략에 한해 1계약 NH DEMO 실행과 계좌 대사.
