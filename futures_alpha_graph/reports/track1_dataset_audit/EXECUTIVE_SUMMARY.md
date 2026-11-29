# Track 1 — Paper-Fidelity Futures Dataset Feasibility Audit · Executive Summary

> **2026-11-30 업데이트 (원 논문 40개 팩터 충실도 감사)** — 40개 중 39개 구현(명시 A 3, 근사 B 23, 근사(대) C 13, 재현 불가 1: DMP), FCSR 분류 오류 수정, 정의는 성과 계산 전 동결(`paper40-1.0`). 정적 Multi-Factor LS: E1(같은 종가, 진단용) Sharpe 12.0 · **E2(NH 다음날 시가) 비용 전 3.4, 손익분기 편도 8.7bp, KRX 1틱 비용 후 −1.1** · E3(공공데이터 종가) ≈ 0 · E4 음수. → [PAPER40_FIDELITY_AUDIT.md](PAPER40_FIDELITY_AUDIT.md)

> **2026-11-29 업데이트 (국내 LLM 팩터 발굴 파일럿)** — 프로토콜 `kr-protocol-1.0`과 데이터 해시를 결과 계산 전에 동결. 같은 국내 데이터·같은 기준으로 기존 43개 + 복원 7개를 재검증한 결과 **비용 후 유의한 양(+) 팩터 0개**(비용 전 Sharpe 중앙 ≈ 0, KRX 비용 편도 중앙 0.13%). GPT(gpt-4o-2024-11-20) 파일럿 5개: 기술적으로 정상(미래정보 5/5 통과), 검증 통과 3개, **비용 $0.0224**. 40개 본 실험 예상 $0.56(기본)+$0.56(확장), 승인 대기. → [KR_LLM_PILOT_REPORT.md](KR_LLM_PILOT_REPORT.md)

> **2026-11-29 업데이트 (Phase 2 · 국내 재설계)** — 아래 Phase 1 내용은 그대로 둔다.
> - **해외(NH)**: DATA NO-GO 유지. NH 연결선물 정산가 일치 99.1%, 41개 상품의 롤 날짜 검증, 43개 팩터 재평가에서 비용 후 유의한 양(+) 팩터 0개. Databento 견적: 주력·차주력 연속 2011–2026 약 $14, 전 월물 약 $282, Standard $199/월에 전부 포함 — 구매 보류. → [PHASE2_OVERSEAS_REPORT.md](PHASE2_OVERSEAS_REPORT.md), [DATABENTO_COST_QUOTE.md](DATABENTO_COST_QUOTE.md)
> - **국내(KRX, 공공데이터포털)**: **ADAPTED GO (KRX)**. 2020-01~2026-11(6.9년) 전 월물, 실제 유효 시계열 478, 일별 214, 현물·실측 거래대금·미결제약정 100%, 차주력 일 26. Gate A는 15년·차주력 폭·독립 평가 기간에서 미충족. 일별 유효 시계열의 약 90%가 개별주식선물(원 논문은 원자재 중심). 신규 LLM 40개 생성은 준비만 완료(예상 $3.56, 상한 $5.34) — 사용자 승인 필요. → [KR_DATASET_REPORT.md](KR_DATASET_REPORT.md), [KR_DATAGOKR_API_VERIFICATION.md](KR_DATAGOKR_API_VERIFICATION.md)

2026-11-29 · 신규 LLM 호출 0회($0, 누적 $1.9617/$50) · NH 주문 0건(REAL·DEMO) · 결제 0건 · 기존 연구 결과 변경 없음

## 결론: **DATA NO-GO** — 데이터 양은 충분해졌지만 구조(변수)가 원 논문과 다르다

![기간](charts/01_data_period_vs_paper.png)
![횡단면](charts/02_yearly_underlyings.png)

## 핵심 발견

1. **NH 해외 연결선물(`cidx_yn=1`)이 존재한다.** 기존 프로젝트는 이 옵션을 쓰지 않아 "장기 이력 없음"으로 판단했다.
   146개 해외 상품 중 119개가 연결 일봉을 반환하고, CME 계열은 1997–2003년부터 이어진다.
2. 연결 종가는 **그날 주력 계약의 공식 정산가(비조정)**다 — Massive 계약별 데이터와 정확히 일치. 롤은 만기 수일 전(ZN은 약 3주 전).
3. 단, **2021-10 이전 OHLC는 퇴화**(open = high/low, 종가가 범위 밖)했고, **2011 이전 종가는 롤 조정으로 왜곡**(현물 대비 비율이 매끄럽게 1에서 벗어남)되어 있다.
   → 완전 OHLCV는 2021-10~2026-11(5.1년), 종가·거래량은 2011~2026(15.9년)만 사용.
4. **만기 계약은 여전히 조회 불가**(해외 HTTP 400 ETR029, 국내 0행) → 차주력·롤 수익률·기간구조 과거 이력 없음.
5. NH 일봉에 **실제 거래대금 없음**, 해외 미결제약정 없음, 현물·basis는 국내 스냅샷뿐.
6. 일별 독립 기초자산(노출군당 1개, 시점별 편입): 해외 완전 72, 국내 포함 79, 종가 구간 52. 원 논문 상장일 상한(중앙 36)보다 많다.
   **기존 Track A 해외 학습 구간 3.6개 문제는 해소**. 단 원자재만 보면 21개(원 논문은 52개 중 48개가 원자재).
7. 무료 외부(FRED/EIA/H.10)로 현물·basis·premium을 **11개 노출군**(편입 행 20%)에만 붙일 수 있다. Massive 무료 등급은 만기 계약·정산가·실측 거래대금을 주지만 2024-12 이후만(개인용).
8. 기존 팩터 식 43개는 새 패널에서 모두 계산되고(유효값 87–99%) 미래 정보 검사를 통과했다. 원 논문 40개 중 13개는 수식 미공개로 데이터와 무관하게 복원 불가.

## 비교 (요약)

| | 원 논문 | NH-only | NH+무료 | NH+전문 |
|---|---|---|---|---|
| 기초자산 / 시계열 | 52 / 104 | 98 노출군 / 주력만 | 동일 | 주력+차주력 |
| 기간 | 약 15년 | 종가 15.9년, OHLCV 5.1년 | 동일 | 공급원 의존 |
| 일별 독립 기초자산 중앙 | UNKNOWN (상한 36) | 72–79 / 52 | 동일 | — |
| 거래대금 / 현물·basis | 있음 | 없음 / 없음 | 없음 / 20% | 있음 / 부분 |
| 복원 가능 팩터 | 40 | 계산 8 + 변형 7 + 대리 2 | 계산 8 + 부분 17 + 대리 2 | 계산 10 + 부분 17 |
| 비용 | Wind | $0 | $0 | UNKNOWN |

## 다음 단계

CME 계열 전 월물 일봉·통계의 정확한 견적(사용자 승인 후 계정) + NH 2번째 월물 일봉 매일 수집 → 기간구조 확보 후 같은 기준으로 Gate 재판정.

## 보고서

[PAPER_DATASET_SPEC](PAPER_DATASET_SPEC.md) · [NH_DATA_FEASIBILITY](NH_DATA_FEASIBILITY.md) · [NH_CONTINUOUS_FUTURES_FEASIBILITY](NH_CONTINUOUS_FUTURES_FEASIBILITY.md) ·
[EXTERNAL_DATA_FEASIBILITY](EXTERNAL_DATA_FEASIBILITY.md) · [EXTERNAL_DATA_SAMPLE_VALIDATION](EXTERNAL_DATA_SAMPLE_VALIDATION.md) · [DATA_LICENSE_AUDIT](DATA_LICENSE_AUDIT.md) ·
[DATA_QUALITY_REPORT](DATA_QUALITY_REPORT.md) · [DATA_ACQUISITION_COST_ESTIMATE](DATA_ACQUISITION_COST_ESTIMATE.md) · [PAPER_FIDELITY_COMPARISON](PAPER_FIDELITY_COMPARISON.md) ·
[LLM_GENERATION_READINESS](LLM_GENERATION_READINESS.md) · [FINAL_RECOMMENDATION](FINAL_RECOMMENDATION.md) · [DATASET_MANIFEST.json](DATASET_MANIFEST.json)

CSV: PAPER_FACTOR_DEPENDENCIES, PAPER_UNIVERSE_REFERENCE, NH_API_FIELD_AUDIT, NH_HISTORY_COVERAGE, NH_EXPIRED_CONTRACT_AUDIT, DATA_PROVIDER_COMPARISON,
EXTERNAL_DATA_PROVIDER_MATRIX, PAPER_SCHEMA_MAPPING, VARIABLE_COVERAGE_MATRIX, SPOT_FUTURES_MAPPING, FACTOR_RECOVERY_MATRIX, DAILY_CROSS_SECTION_COUNTS,
LOOKBACK_COVERAGE, SOURCE_RECONCILIATION, RESEARCH_EXECUTION_MAPPING. 차트 8종: `charts/`.

## 재현

```powershell
$py = "futures_alpha_graph\.venv\Scripts\python"
& $py -m futures_alpha_graph.track1.paper_spec
& $py -m futures_alpha_graph.track1.nh_probe          # NH 읽기 전용
& $py -m futures_alpha_graph.track1.nh_collect        # NH 읽기 전용, 약 8분
& $py -m futures_alpha_graph.track1.external_samples  # FRED + (보유 시) Massive 키
& $py -m futures_alpha_graph.track1.dataset
& $py -m futures_alpha_graph.track1.quality
& $py -m futures_alpha_graph.track1.report
& $py -m pytest futures_alpha_graph\tests\test_track1.py -q
```
