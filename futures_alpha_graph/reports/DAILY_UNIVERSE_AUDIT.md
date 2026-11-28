# DAILY_UNIVERSE_AUDIT — NH 데이터 확보 및 Universe 분리 (universe-v2)

- 작성: 2026-11-29. NH REST는 **읽기 전용 조회만** 사용 (주문 0건), 추가 LLM 호출 0회.
- 코드: `data/daily_panel.py`(해외 일봉), `data/daily_universe.py`(국내 연결 일봉), `data/universe_v2.py`, `data/integrity.py`,
  `universe/import_audit.py` · 산출물: `artifacts/universe/universe_v2.json`, `artifacts/universe/audit/*`,
  `artifacts/integrity/integrity_report.json`, `artifacts/integrity/window_gap_classes.parquet`
- universe-v2는 **별도 버전**이다. 동결된 Forward 프로토콜(`runs/forward_protocol_20261130`)과 v1/v2 관계북의 37개 대표 상품은 바꾸지 않았다.

## 1. NH 일봉 이력 확보 가능성 (조회 결과)

| 항목 | 결과 |
|---|---|
| 해외 만기 지난 월물 | 일봉·분봉 모두 제공 안 됨 (HTTP 400, ETR029/EMG_001). 만기 월물 이어붙이기로 과거 연속선 구성 불가 |
| 해외 현재 상장 월물 | 상장일부터 일봉 제공 → 원월물이 오래전 상장된 상품은 수년 이력 확보. 근월 대비 거래량 2% 미만인 원월 구간은 제외(유동성 하한) |
| 해외 결과 | Track A OV 평가 가능 기간 2022-08-23~2026-11-27 (학습 960일) |
| 국내 연결선물 | `cidx_yn=1`, `fut_cidx_exp_mod=1` 연결 일봉 제공: 2021-12-27부터 1,201 세션 |
| 국내 주식선물 | 분봉 이력이 2026-10-19 무렵부터만 존재 → 별도 universe로 분리, 이번 연구에 사용 안 함 |
| 분봉 (해외) | chart-minute 495행/페이지, `nxt_key` 페이징. 2026-07-01 이후 5분봉 사용 (Track B/C) |
| 호출 정책 | 읽기 전용 · 재시도/백오프 · 인증정보 로그 미기록 |

Status ladder (동반 감사, `artifacts/universe/audit/status_ladder.json`):
MASTER 472 → CHART 432 → API 검증 127 → RESEARCH 60 · ORDERABLE(수량조회) 415 · EXECUTION 검증 0.

## 2. 기존 37개 universe의 문제 (holdout 포함 선정)

v1/v2의 37개 장중 대표 상품은 "15–18 KST 정상 창 60일"을 **holdout(2026-10-23~11-27)까지 포함한 전체 표본**에서 세어 선정했다.
즉 선정 규칙이 평가 구간 정보를 사용했다. universe-v2는 holdout 이전 데이터(2026-07-01~10-21, 79일 중 46일 기준)로만 자격을 판정한다.

- 37개 중 OV_INTRADAY에 남은 16개: CL, HG, HO, MGC, RB, SI, SR3, TN, UB, ZB, ZC, ZF, ZL, ZM, ZN, ZW
- 장중 자격에서 빠진 21개: 6A, 6B, 6C, 6E, 6J, 6M, 6N, 6S, DX, FGBL, FGBM, FGBS, FGBX, FOAT, HCUS, MES, MNQ, NG, SNK, ZS, ZT
- v1/v2 결과는 기록된 그대로(동결) 두며, 깨끗한 결과로 재표기하지 않는다.

## 3. 네 개의 독립 universe

| Universe | 상품 수 | 선정 규칙 (holdout 미사용) | 시점별(PIT) 편입 규칙 |
|---|---|---|---|
| OV_DAILY (Track A 해외) | 51 (자격 60 → 노출군당 1개) | 2026-07-01~10-21 중 거래량 ≥100인 날 ≥46일 | 직전 40세션 중 거래량 ≥100 세션 ≥23 (당일 제외, `shift(1)`) |
| OV_INTRADAY (Track B 후보) | 16 (자격 18) | 15–18 KST 창 봉 80% 이상인 날 ≥46일, 창 중위 거래량 ≥20/봉 | 직전 20일 중 ≥12일 창 80% 이상 + 중위 ≥20 |
| TRACK_C (교집합) | 16 | OV_DAILY ∩ OV_INTRADAY | 일봉 PIT ∧ 장중 PIT 동시 충족 |
| KR_DAILY (Track A 국내) | 13 | 2026-07-01 이전 데이터만 사용 | 직전 120세션 중 ≥70 |

- 노출군 중복 제거로 빠진 9개 (괄호 안이 유지): MES(ES), NQ(MNQ), RTY(M2K), YM(MYM), M6A(6A), M6B(6B), M6E(6E), MCD(6C), GC(MGC)
- 장중 자격 18 → 16: SUC(NH가 결제통화를 보고하지 않아 PnL 환산 불가), GC(MGC와 같은 노출군)
- 국내와 해외는 섞지 않는다 (`test_universe_v2_structure`가 교집합이 없음을 검사). 이전 혼합 실행(23개)은
  `artifacts/track_a/mixed_exploratory_v0`에 **superseded**로 남겨 둔다.
- 제외 상품 109개의 사유는 `universe_v2.json::exclusion_reasons`에 상품별 문장으로 기록 (웹사이트 Universe 페이지에 표시).
- 엄격 규칙(최소 120세션, 중위 거래량 100, 커버리지 60%)으로는 8개만 남아 평가 전에 규칙을 완화했고, 엄격 결과는 `STRICT_RULES_RESULT`로 보존.

KR_DAILY: EUR, JPY, KOSDAQ150, KOSPI, NKTB(3년 국채), NLKTB(10년 국채), USD, XA0(에너지화학), XA1(IT), XA3(경기소비재), XAC(BBIG), XAD(2차전지 TOP10), XAE(바이오 TOP10) — 주식 섹터지수 6, 주가지수 2, 금리 2, 통화 3.

## 4. 데이터 무결성 점검

### 4.1 세션 경계 중복 타임스탬프 (HKEX/SGX)

원시 분봉 페이지 4,482개, 봉 키 2,184,668개를 검사해 **같은 시작 시각·다른 영업일**인 행 15개를 찾았다
(FHKE 11: HSIZ26 6, HCUSZ26 5 / FSGX 4: SFCZ26 4; KST 17·18·20시; 15–18 창 안 4개).
타임스탬프만으로 삭제하지 않고 영업일·세션으로 구분해 목록화했다. 해당 상품은 OV_INTRADAY/TRACK_C에 없다.
HCUS가 포함된 v1/v2 관계북 결과에는 이 주의사항을 유지한다.

### 4.2 결측 구분 (거래 없음 / 휴장 / 결측)

15:00–18:00 KST 창(5분봉 36개)을 상품·일자별로 분류:

| 분류 | 의미 | 건수 (OV_INTRADAY, 2026-07~11) |
|---|---|---|
| COMPLETE | 36봉 모두 존재 | 1,129 |
| PARTIAL_UNVERIFIED | 활발한 시장에서 일부 봉 결측 (원인 미확인) | 410 |
| PARTIAL_THIN | 일부 결측 + 존재 봉 중위 거래량 <5 → 거래 없음 가능성 | 98 |
| FULLDAY_UNVERIFIED | 하루 전체 결측, 같은 거래소 다른 상품 봉은 존재 | 91 |

결측 봉은 "거래 없음"으로 처리(롤링 합계에서 0)하고 가격을 만들어 넣지 않는다. Track C는 미확인 일자에 발생한
거래 수(`trades_on_unverified_days`, C0 기준 183건 중 32건)를 따로 보고한다.

### 4.3 원월물(deferred month) 저유동성

12월물로 거래하는 상품은 7~8월에 그 월물이 원월이라 거래가 매우 얇다. 예: 6A 7월 봉당 중위 1계약, 봉의 96%가
10계약 미만(평균 2.96틱/편도 적용), 9월 이후 138~202계약으로 정상화. MES·ZN·6E도 7~8월 같은 패턴.
따라서 **모든 상품·월에 1틱 비용을 균일 적용하지 않고**, 봉 거래량 기반 유동성 계층 비용(C3L/C4L)을 추가했다:

| 봉 거래량 | 편도 틱 |
|---|---|
| ≥ 50 | 1 |
| 10–49 | 2 |
| < 10 (0, 결측 포함) | 3 |

Track B v2 거래 재평가 결과 월별 평균 편도 틱: 7월 1.98, 8월 1.81, 9월 1.21, 10월 1.09, 11월 1.47.

## 5. 한계

- 해외 만기 월물 미제공으로 2022년 이전 및 각 상품의 근월 연속선 과거 구간은 확보 불가.
- 해외 거래대금·미결제약정·현물가격 미제공 → 논문 팩터 23개 재현 불가 (PAPER_FIDELITY_AUDIT 참조).
- 결측 원인(휴장 vs 데이터 누락)은 거래소 휴장 달력 없이 완전히 판정할 수 없어 UNVERIFIED로 남긴다.
- OV_DAILY는 명목 51개지만 PIT 편입 수가 기간마다 크게 다르다 (원월 이력이 얇은 초기 연도):

  | 기간 | OV 편입 평균 (최소–최대) | KR 편입 평균 |
  |---|---|---|
  | 학습 (~2026-06-30) | 3.6 (0–19) | 10.0 (0–13) |
  | 2025-07~2026-06 | 10.7 (2–19) | 13.0 |
  | OV validation 2026-07-01~10-21 | 29.1 (19–51) | 13.0 |
  | retrospective 2026-10-23~11-27 | 51.0 | 13.0 |

  OV 학습 구간은 상품이 4개 미만인 날이 많아 십분위가 상·하위 1개 상품이고, static 극성도 이 얇은 표본에서 정해진다.
  OV 결과를 해석할 때 가장 큰 약점이다.
