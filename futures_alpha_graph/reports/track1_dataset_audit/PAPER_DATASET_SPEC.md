# PAPER_DATASET_SPEC — 원 논문 데이터셋 명세 (arXiv v1 직접 확인)

- 논문: *Large Language Models and Futures Price Factors in China* (arXiv 2509.23609v1, 2025-09-28; JFM doi 10.1002/fut.70061)
- 확인 범위: arXiv HTML 본문 Section 3–7, Online Appendix A(Table A1), B(Table B1), C. 2026-11-29 다운로드
  (`track1/paper_spec.py`, 원문 캐시는 저장소에 넣지 않음).
- 정식 게재본(Wiley)은 doi 링크가 HTTP 403(봇 차단)이라 **열람하지 못함 → arXiv와의 차이는 확인 불가**.
- 산출물: [PAPER_UNIVERSE_REFERENCE.csv](PAPER_UNIVERSE_REFERENCE.csv), [PAPER_FACTOR_DEPENDENCIES.csv](PAPER_FACTOR_DEPENDENCIES.csv)

## 1. 데이터 구조

| 항목 | 원문 확인 내용 | 상태 |
|---|---|---|
| 시계열 수 | "104 leading and secondary continuous contracts" | 확인 |
| 기초자산 수 | Table A1에 **52개 품목**, 품목마다 주력(ZL)·차주력(ZM) 코드 1쌍 → 52 × 2 = 104 | **Table A1 행으로 확인** (가정 아님) |
| 자산군 (우리 분류) | 농산물 17, 에너지·화학 11, 철강·원료 6, 비철금속 6, 주가지수 4(CSI300/500/1000, SSE50), 산업소재 2, 축산 2, 에너지 2, 귀금속 2 | 품목명 기준 분류 |
| 거래소 | CFFEX 4, CZCE 13, DCE 18, SHFE 17 | Table A1 코드 접미사 |
| 데이터 출처 | Wind financial database | 확인 |
| 컬럼 | futures name, date, basis, spot, futures premium and discount, open, high, low, close, volume, amount, return | 확인 |
| 빈도 | 일봉 | 확인 |
| 상품별 최초 관측일 | Table A1은 **상장일**만 제공(1997–2022). 데이터 시작일은 미기재 | 상장일만 확인 |
| 상품별 마지막 관측일 | 미기재 | 확인 불가 |
| 일별 실제 편입 상품 수 | 미기재. 본문: 일부 선물은 전체 기간을 커버하지 않음 | 확인 불가 (상장일 기준 상한만 계산) |
| 거래일 수·전체 관측치 수 | 미기재 | 확인 불가 |
| 가격·거래량 단위 | 미기재 (Wind 기본 단위 추정, 원문 근거 없음) | 확인 불가 |
| 수익률 계산 | "return" 컬럼만 언급, 정의 미기재 | 확인 불가 |
| 연속선물 구성 | Wind 주력(ZL)/차주력(ZM) 연속 코드 사용. 선정 규칙(거래량/미결제약정)·롤 조정 미기재 | Wind 코드만 확인 |
| 결측·거래정지·휴장 처리 | 미기재 | 확인 불가 |
| 월물 교체 방식 | 미기재 (Wind 연속 코드에 위임) | 확인 불가 |
| Basis / Premium 정의 | 프롬프트 뒤에 용어 정의를 붙였다고만 기술, 수식 미기재 | 확인 불가 |

Table A1 오기: Glass와 Methanol의 차주력 코드가 서로 바뀌어 있음(FG↔MA).

### 상장일 기준 편입 상한 (실측 아님)

Table A1 상장일로 계산한 "그날 상장되어 있던 품목 수" 상한: 2010-01-04 17개(34 시계열) → 2015년 중앙 36개 → 2018년 39개 →
2023년 이후 52개(104). 2010–2024 영업일 중앙값 **36개 품목(72 시계열)**, 10% 분위 20개.
Wind에서 실제 데이터가 그보다 늦게 시작했을 수 있으므로 **상한**이다 ([DAILY_CROSS_SECTION_COUNTS.csv](DAILY_CROSS_SECTION_COUNTS.csv)의 `PAPER_LISTING_UPPER_BOUND`).

## 2. 기간 구조

| 구간 | 원문 | 비고 |
|---|---|---|
| 초기(신호·부호 결정) 데이터 | 2010-01-04 ~ 2017-12-29 | Table 2/3 notes는 "2010 to 2021"이라고 적어 본문과 불일치 |
| IS 백테스트 | 2018-01-02 ~ 2023-04-07 | "In-sample" = GPT 학습 cutoff(2023-04) 이전이라는 뜻 |
| OOS 백테스트 | 2023-05-04 ~ 2024-10-31 | cutoff 이후 약 18개월 |
| OOS static 부호 결정 | 2023-05-04 ~ 2023-12-31 | OOS 평가 기간과 겹침 (look-ahead 소지) |
| IC 계산 | 2010–2023 전체 | Table 1 notes |
| LLM | GPT-4 (cutoff 2023-04으로 기술), 비교 실험 GPT-4o·Copilot·Claude 3/3.5 | |

## 3. 팩터 의존성 (Table B1 40개)

- Table B1은 **문장 설명만** 제공, Python 코드·수식 비공개. B1 행 순서 ≠ 본문 Factor 번호(예: FSI = B1 4행 = 본문 Factor 7, FMAT = 25행 = Factor 34).
- 열별 필요 컬럼, 명시된 Lookback(최대 60일), 정규화(방법 미기재), 결측 위험(거래량·거래대금·현물·basis로 나눗셈)을 CSV로 정리.

| 복원 분류 (`recovery_class`) | 개수 | 의미 |
|---|---|---|
| ALREADY_COMPUTABLE | 8 | 가격·거래량만 필요, 기존 구현으로 계산 가능 (정확 1 + 가정 7) |
| NEEDS_MEASURED_AMOUNT | 2 | MMLI, LPAI — 실측 거래대금이 있어야 원 의미 복원 (현재는 대리변수) |
| RESTORABLE_WITH_SPOT_BASIS | 17 | 수식은 기술됨; 현물·basis·premium만 추가하면 복원 (7개는 현재 해당 부분을 뺀 변형) |
| SPOT_NEEDED_AND_FORMULA_UNSPECIFIED | 5 | 현물이 필요하고 결합 수식도 미기재 → 현물을 구해도 정확 복원 불가 |
| FORMULA_UNSPECIFIED | 8 | 가격·거래량만 쓰지만 구성 수식 미기재 |

기존 분류(정확 2, 가정 8, 변형 7, 재현 불가 23)를 재검토한 결과: **현물·basis·premium을 확보하면 최대 17개**(RESTORABLE),
실측 거래대금으로 2개가 원 의미로 복원된다. 13개는 데이터가 아니라 **수식 미공개** 때문에 복원이 불가능하다.
(브리프의 "1개 정확 재현, 9개 가정"은 기존 프로젝트 파일의 "정확 2(CMDI, LPAI), 가정 8"과 다르다. LPAI는 거래대금 대리변수를 쓰므로
엄밀히는 정확 재현 1개로 보는 것이 맞고, 이 보고서는 LPAI를 NEEDS_MEASURED_AMOUNT로 분류했다.)
