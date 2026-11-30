# DATA_SOURCE_AUDIT

자동 생성 (`reports/final_docs.py`) + 감사 노트: [EXTERNAL_DATA_AUDIT_NOTES.md](EXTERNAL_DATA_AUDIT_NOTES.md).

## 1. 출처별 판정

| 출처 | 판정 | 사용 방법 | 기간 | 라이선스·제약 |
|---|---|---|---|---|
| KRX 선물 일봉 (data.go.kr FSC, Track 1 패널 재사용) | AVAILABLE | 4종 MAIN 계약 OHLC·정산가·미결제, 같은 종목 내 수익률 | 2020-01-03 ~ 2026-11-26 (1693거래일) | 공공누리 4유형: 원자료 재배포 금지, 집계만 커밋. D+1 13:00 공개 |
| KRX 야간 세션 행 | PARTIAL | data.go.kr 야간 행은 2020-12-18까지만 존재 → gap에 포함해 처리 | 2020 | 2025-06-09 이후 야간 가격 별도 없음 |
| 분봉·호가 | NOT_AVAILABLE (과거) | NH chart-minute는 최근 약 10일만 → 09:05 진입 백테스트 NOT_RUN | — | — |
| FRED SP500·NASDAQ100·DGS2·DGS10·VIXCLS | AVAILABLE | 미국 세션 변화, 공개시각 보수적 가정(국채 18:00 ET) | 2019-06-03 ~ 2026-11-27 | S&P/NASDAQ 지수값 개인용, 재배포 금지 |
| FRED DTWEXBGS·DEX* | EXCLUDED | H.10은 주간 공표 → 다음날 아침 미공개 | — | 시점 위반 방지 |
| NH 해외 DX 연속 종가 | AVAILABLE | 달러 지표(롤·오류 |z|>6 마스킹 1건) | 2019~ | NH 원자료 재배포 금지 |
| ALFRED 최초 발표값 | AVAILABLE | CPI·PPI·PCE·NFP·청구·GDP 발표일과 최초값 | 2019-12-05 ~ 2026-11-25 (834건) | 미국 정부 공공 자료 |
| Fed FOMC 성명·의사록 페이지 | AVAILABLE | 발표일·시각(성명 페이지 'For release at') | 2020~2026 (의사록 2021~) | 공공 |
| BLS 일정 페이지 | NOT_AVAILABLE | 스크립트 접근 403 (우회하지 않음) → ALFRED 빈티지로 대체 | — | — |
| 컨센서스(예상치) | NOT_AVAILABLE | 무료 출처 없음 → 서프라이즈 미계산 | — | 유료 피드 필요 |
| CAMEF 데이터셋 | PARTIAL / NOT USED | 3.98GB Google Drive, 라이선스 없음, 모든 이벤트를 08:30으로 정렬 | ~2024-06 | 다운로드하지 않음 |
| What Moves Markets DB | AVAILABLE / REFERENCE | 08:30 ET 관행 교차확인, 분류 체계 | 2002-03 ~ 2020-08 | 라이선스 미표기, 재배포 안 함 |
| FinDKG | AVAILABLE / NOT USED | 주간 엔터티 그래프, 시각 정보 없음 | 2018~2022 | 비상업 연구용 |
| GDELT Global Frontpage Graph (1순위) | PARTIAL | 22:00 UTC(07:00 KST) 스냅샷의 금융 프런트페이지 링크 텍스트 | 2020~2025 초 정상, 2025-03 3개 페이지, 2025-09 링크 4만, 2025 말 이후 45바이트 빈 파일 | GDELT 공개(인용), 헤드라인은 출판사 저작권 |
| GDELT DOC API | NOT USED | 표본 질의는 성공했으나 반복 질의 429 (1회/5초 제한) | — | — |
| GDELT 2.0 GKG (대체) | AVAILABLE | GFG가 비거나 약한 날 12:00–23:00 UTC 15분 파일의 금융 도메인 PAGE_TITLE | 2025~2026 표본일 | 동일 |

## 2. 뉴스 확보

- 사전등록 표본일 264일 (pilot30 ∪ sample240, 달력 위치 규칙). GFG 행이 있는 날 205일, GKG 수집일 70일, LLM 분석 가능(매크로 헤드라인 ≥5) 259일.
- 선택된 헤드라인 행 9361개 (하루 최대 36, 중복 그룹화 후). GFG 원시 링크 스캔 1,817,511,957행.
- 출처별 이벤트 레코드: {'GDELT_GFG_FRONTPAGE': 204, 'GDELT_GKG_FALLBACK': 57}

| year | planned | llm_ok |
|---|---|---|
| 2020 | 39 | 38 |
| 2021 | 38 | 38 |
| 2022 | 39 | 39 |
| 2023 | 37 | 37 |
| 2024 | 38 | 37 |
| 2025 | 38 | 35 |
| 2026 | 35 | 35 |


- 기사 전문은 사용하지 않았다(text_type = headline_only). 현재 시점에 수정된 본문을 과거 원문으로 쓰지 않는다.
- 합성 뉴스는 사용하지 않았다. 대규모 다운로드 전 파일 크기(GFG 약 250MB/시간)와 처리 속도를 먼저 측정했고, 원본은 저장하지 않고 스트리밍 필터 결과만 저장했다.

## 3. 시점 처리

- 한국 거래일 t의 정보 집합: 08:30 KST 이전에 공개된 값만. 미국 휴장·주말은 직전 결정 이후 누적 변화로 처리. DST는 America/New_York 시간대로 처리.
- 공식 발표: ALFRED 빈티지 날짜 = 발표일, 시각은 기관 관행(08:30 ET; PCE 2025년부터 10:00 ET; FOMC 성명 페이지 시각). 발표 후 첫 08:30 KST 거래일에 매핑.
- 헤드라인: GFG/GKG 파일 Last-Modified = available_at. 컷오프 이후 파일은 사용하지 않음.

