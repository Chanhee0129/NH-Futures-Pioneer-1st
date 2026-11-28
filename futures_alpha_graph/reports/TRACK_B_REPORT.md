# TRACK_B_REPORT — Intraday Graph-guided Factor Trading

- 작성: 2026-11-29 · 코드 `research/track_b.py` (검증·재비용·저회전 변형), Phase 2 v2 엔진 `backtest/engine.py`, `research/pipeline.py`
- 입력: Phase 2 v2 산출물(`runs/v2_retrospective_20261129`, `artifacts/backtest/experiment_summary.json`, `artifacts/backtest/trades/*`)
- 산출물: `artifacts/track_b/summary.json` · 재현: `python -m futures_alpha_graph.research.track_b`
- 추가 LLM 호출 0회, NH 호출 0회 (캐시된 5분봉만 사용). v2 동결 스냅샷과 Forward 프로토콜은 변경하지 않았다 (`freeze.verify` 통과).
- 기간: train 2026-07-02~09-14 (53일), validation 09-16~10-21 (26일), oos 10-23~11-27 (26일, **RETROSPECTIVE**). 거래 창 15:00–18:00 KST.
- Universe 주의: v2는 holdout을 포함해 선정된 37개 대표 상품(관계북)을 사용한다. universe-v2(OV_INTRADAY 16)로 다시
  돌리지 않은 이유는 v2를 동결 결과로 보존하기 위해서이며, 이 한계를 그대로 기록한다 (DAILY_UNIVERSE_AUDIT 2절).

## 1. Phase 2 v2 결과 검증 (수정된 검증기·정수 계약·adverse stress·그룹별 탐색 예산 반영)

| 그룹 | 팩터 | 탐색 횟수 | 상태 | validation 통과 | oos 통과 |
|---|---|---|---|---|---|
| B0-REL (관계 기반 전통) | 20 | 240 | STATISTICAL_REJECTED 12, COST_REJECTED 8 | 0 | 0 |
| B3 (사람이 정의한 관계 + 전통) | 11 | 132 | COST 4, STAT 5, OOS_PASSED 1, OOS_REJECTED 1 | 2 | 1 |
| B4 (LLM 경제 그래프 관계 + 전통 팩터) | 20 | 204 | STAT 12, COST 5, FORMULA_INVALID 3 | 0 | 0 |
| PROPOSED (LLM 경제 그래프 + LLM 생성 팩터) | 20 | 204 | COST 4, STAT 13, FORMULA_INVALID 3 | 0 | 0 |
| BASELINE (단일 상품 전통) | 20 | 240 | STAT 14, COST 5, OOS_REJECTED 1 | 1 | 0 |

- oos를 통과한 1개(B3)는 개방된 holdout에서의 통과라 독립 증거가 아니다. B3 포트폴리오: validation net $11,228 → oos net −$501.
- **PROPOSED(LLM graph-guided)는 validation을 통과한 팩터가 0개**다.

## 2. 거래비용 분석

### 2.1 단일 상품 vs 페어, Gross vs Net (v2 선택 설정의 저장 거래 5,513건)

| Book | 거래 수 | 거래당 평균 Gross | 거래당 평균 비용 (C3) | 거래당 평균 Net |
|---|---|---|---|---|
| PAIR | 2,853 | −$0.6 | $129.5 | −$130.1 |
| SINGLE | 2,660 | $28.5 | $22.2 | $6.3 |

- 페어 전략은 **비용 전 이익이 사실상 0**이다. 비용을 줄여도 수익이 생기지 않는다 → 실패 원인은 예측력 부족이다.
- 단일 상품은 거래당 손익분기 비용($28.5)이 실제 비용($22.2)과 비슷해, 작은 비용 변화로 부호가 바뀐다.
- 페어 비용이 큰 이유: 정수 계약 헤지 비율 맞추기(최대 5계약)로 양 레그 계약 수가 늘고, 레그마다 수수료+호가가 붙는다.

### 2.2 그룹별 Gross / 비용 / Net (USD, C3 = $2.5/계약/편도 + 편도 1틱, C3L = 유동성 계층 틱)

| 그룹 | Book | 구간 | Gross | 비용 C3 | 비용 C3L | Net C3 | Net C3L |
|---|---|---|---|---|---|---|---|
| B0-REL | PAIR | train | −4,591 | 73,544 | 80,841 | −78,134 | −85,432 |
| B0-REL | PAIR | validation | 4,263 | 119,776 | 120,394 | −115,513 | −116,131 |
| B3 | PAIR | train | −8,009 | 15,038 | 20,426 | −23,047 | −28,434 |
| B3 | PAIR | validation | 3,398 | 7,194 | 7,817 | −3,796 | −4,419 |
| B3 | SINGLE | train | 26,406 | 9,241 | 14,937 | 17,165 | 11,469 |
| B3 | SINGLE | validation | 17,663 | 5,672 | 6,478 | 11,991 | 11,185 |
| B3 | SINGLE | oos (retro) | 407 | 908 | 1,261 | −501 | −854 |
| B4 | PAIR | train | −13,091 | 53,486 | 75,110 | −66,577 | −88,201 |
| B4 | PAIR | validation | 3,386 | 40,807 | 45,987 | −37,421 | −42,601 |
| PROPOSED | PAIR | train | 10,513 | 28,672 | 38,882 | −18,158 | −28,369 |
| PROPOSED | PAIR | validation | 2,324 | 30,926 | 33,795 | −28,602 | −31,471 |
| PROPOSED | SINGLE | train | 3,335 | 8,103 | 12,149 | −4,767 | −8,814 |
| PROPOSED | SINGLE | validation | 14,814 | 8,306 | 9,540 | 6,508 | 5,274 |
| BASELINE | SINGLE | train | 2,416 | 12,478 | 17,438 | −10,062 | −15,021 |
| BASELINE | SINGLE | validation | 9,657 | 13,749 | 13,835 | −4,092 | −4,178 |
| BASELINE | SINGLE | oos (retro) | 1,230 | 625 | 625 | 605 | 605 |

(v2는 validation 통과 팩터만 oos 거래를 저장한다.)

### 2.3 원월물 유동성 (C3L)

봉 거래량 기반 계층 비용으로 다시 계산하면 월별 평균 편도 틱은 7월 1.98, 8월 1.81, 9월 1.21, 10월 1.09, 11월 1.47.
12월물이 원월이던 7~8월의 비용이 1틱 가정의 약 2배다. C3L은 C3보다 모든 그룹에서 순손익을 더 낮춘다.

## 3. 저회전율 변형 B-LT v1 (사전 등록, 새 전략 버전)

규칙(`configs/overnight_tracks.json`): 팩터 수식·방향·시평(v2 선택 설정)은 그대로 두고, 진입 임계값 +0.5σ,
예정 청산 시점에 같은 방향 신호(|z| ≥ 임계값)가 유지되면 청산 없이 한 시평 연장, 창 종료 시 청산. v2 결과는 변경하지 않는다.

| 그룹 · Book | 팩터 | train n / Net C3 (v2) | validation n / Net C3 (v2) | oos n / Net C3 / Net C3L |
|---|---|---|---|---|
| BASELINE · SINGLE | 20 | 219 / −5,206 (−9,778) | 220 / −929 (−4,113) | 180 / −5,854 / −5,854 |
| B0-REL · PAIR | 20 | 83 / −12,926 (−60,856) | 141 / −24,597 (−109,484) | 105 / −14,435 / −15,651 |
| B3 · PAIR | 4 | 47 / −9,029 (−21,869) | 24 / +2,665 (−3,852) | 20 / −1,163 / −1,237 |
| B3 · SINGLE | 7 | 220 / +19,184 (+14,861) | 130 / −5,466 (+13,888) | 91 / −10,608 / −10,930 |
| B4 · PAIR | 15 | 125 / −24,931 (−64,143) | 109 / −12,681 (−38,002) | 76 / −2,512 / −3,305 |
| B4 · SINGLE | 2 | 28 / −796 (−1,435) | 41 / −783 (−1,887) | 20 / −866 / −866 |
| PROPOSED · SINGLE | 9 | 222 / −2,292 (−4,732) | 266 / −743 (+5,959) | 199 / −10,923 / −11,327 |
| PROPOSED · PAIR | 8 | 151 / −23,097 (−17,885) | 150 / −15,049 (−27,610) | 127 / −8,911 / −10,229 |

(v2 oos 열은 validation 통과 팩터만 있어 비교에서 제외)

- 회전율 감소는 **손실을 줄였지만 수익으로 바꾸지 못했다**. 페어 그룹의 비용은 크게 줄었으나 gross가 여전히 0 근처다.
- 회전율 감소가 오히려 해가 된 경우도 있다: B3 SINGLE validation +13,888(v2) → −5,466(B-LT), PROPOSED SINGLE +5,959 → −743.
  임계값 상향으로 걸러진 거래가 이익 거래였다는 뜻이며, 비용 절감과 예측력은 별개다.
- 모든 그룹이 oos(retro) 음수.

## 4. 결론

- Track B의 실패는 **(1) 페어 전략의 예측력 부재(gross ≈ 0)** 가 1차 원인이고, **(2) 단일 상품은 비용 대비 엣지가 너무 얇다**.
- 회전율·비용 절감(B-LT)만으로는 수익성이 확보되지 않는다. 이 사실을 결과로 기록한다.
- LLM graph-guided(PROPOSED)는 같은 그래프에 전통 팩터를 쓴 B4나 단일 상품 기준선보다 낫다는 증거가 없다.
- NH DEMO 투입: **NO-GO**.
