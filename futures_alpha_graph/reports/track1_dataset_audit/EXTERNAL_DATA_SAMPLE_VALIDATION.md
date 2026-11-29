# EXTERNAL_DATA_SAMPLE_VALIDATION — 외부 표본 실제 다운로드 결과

코드: `track1/external_samples.py` · 원본 응답: `artifacts/track1_dataset/raw/external/` (git 제외) · 요약: `artifacts/track1_dataset/quality/external_samples.json`

## FRED (2026-11-29, 키 없음 CSV)

| 계열 | NH 대응 | 결과 | 기간 | 유효 행 |
|---|---|---|---|---|
| DCOILWTICO | CL/MCL/QM | OK | 1986-01-02 ~ 2026-11-24 | 9,552 |
| DCOILBRENTEU | (ICE Brent) | OK | 1987-05-20 ~ 2026-11-24 | 9,137 |
| DHHNGSP | NG/QG | OK | 1997-01-07 ~ 2026-11-24 | 5,737 |
| DEXUSEU | 6E/E7/M6E | OK | 1999-01-04 ~ 2026-11-20 | 6,993 |
| DEXJPUS | 6J/J7 | OK | 1971-01-04 ~ 2026-11-20 | 14,008 |
| DEXKOUS | KR USD, KU/MKU | OK | 1981-04-13 ~ 2026-11-20 | 11,400 |
| DEXUSAL / DEXCAUS | 6A / 6C | OK | 1971 ~ 2026-11-20 | 14,007 / 14,020 |
| DGS10 | ZN (현물 아님) | OK | 1962 ~ 2026-11-25 | 16,210 |
| SP500 | ES/MES | OK | **2016-11-28** ~ 2026-11-25 (10년 창) | 2,513 |
| NASDAQ100 | NQ/MNQ | OK | 1986-01-02 ~ 2026-11-27 | 10,308 |
| GOLDAMGBD228NLBM | GC/MGC | **HTTP 404** (LBMA 계열 삭제) | — | — |
| PCOPPUSDM / PMAIZMTUSDM | HG / ZC | OK이지만 **월간** | 1992 ~ 2026-09 | 417 |

측정 메모: FRED는 이 네트워크에서 IPv6 경로가 응답하지 않고, 알 수 없는 사용자 에이전트 문자열에는 응답을 지연했다. IPv4와 기본 클라이언트로 받았다.

## Massive Futures Basic (사용자 보유 무료 키)

| 요청 | 결과 |
|---|---|
| `/futures/v1/contracts` (CL·GC·ES·ZN·6E, 2025-03-14 기준, type=single) | 상장 계약 목록·만기일 수신 (CL 134, GC 35, ES 22, ZN 4, 6E 26) |
| 세션 집계 ESH5 / ZNH5 / CLF5 / CLG5 / GCG5 / 6EH5 / NGF5 | 각각 73 / 75 / 14 / 33 / 59 / 72 / 19행. 필드: open, high, low, close, **settlement_price**, volume, **dollar_volume**, transactions |
| 요청 시작일 2024-10-01 | 실제 첫 데이터 **2024-12-02** → 무료 등급 이력은 약 2년 |
| 2019-06-03 기준 CL 계약 목록 | 0건 → 2년 창 밖 |
| `XXX` 접미사 티커 (예: CLF5XXX) | 집계 0행; 접미사 없는 티커(CLF5)로 조회해야 함 |

## NH와의 교차 검증 (같은 날짜)

| 상품 | 계약 | 겹친 날 | NH = 그 계약 정산가인 날 | NH가 그 계약에 있던 기간 | 계약 마지막 세션 | 거래량 비율 NH/계약 |
|---|---|---|---|---|---|---|
| ES | ESH5 | 73 | 59 | 2024-12-17 ~ 2025-03-17 | 2025-03-21 | 1.00 |
| ZN | ZNH5 | 75 | 59 | 2024-12-02 ~ 2025-02-26 | 2025-03-20 | 1.03 |
| CL | CLF5 | 14 | 11 | 2024-12-02 ~ 2024-12-16 | 2024-12-19 | 1.62 |
| CL | CLG5 | 33 | 16 | 2024-12-17 ~ 2025-01-13 | 2025-01-21 | 1.61 |
| GC | GCG5 | 59 | 40 | 2024-12-02 ~ 2025-01-29 | 2025-02-26 | 1.09 |
| 6E | 6EH5 | 72 | 61 | 2024-12-16 ~ 2025-03-14 | 2025-03-17 | 1.05 |
| NG | NGF5 | 19 | 16 | 2024-12-02 ~ 2024-12-23 | 2024-12-27 | 1.49 |

해석: 불일치일은 NH가 다른 월물에 있던 날(롤 전후)이다. 일치일에는 NH 종가와 공식 정산가가 정확히 같다(Massive `close`는 마지막 체결가라 다를 수 있음).
CL·NG 거래량이 1.5–1.6배인 이유(상품 합산·스프레드·TAS 포함 여부)는 NH 문서로 확인되지 않아 **미해결**로 남긴다.

## 기타

- EIA `RCLC1d.xls`, `RCLC2d.xls`(WTI 1·2번 월물), `ng/RNGC2d.xls` 다운로드 성공(HTTP 200, 약 420–490 KB). 이번에는 파싱하지 않았다.
- Nasdaq Data Link CHRIS: HTTP 403. Barchart 무료 API 페이지: HTTP 202 빈 응답. Databento·Massive 가격 페이지: 클라이언트 렌더링이라 선물 요금표를 정적 HTML에서 읽지 못함.
