# EXTERNAL_DATA_FEASIBILITY — 외부 보완 데이터 탐색과 실제 검증

- 결제·구독 0건, NH 인증정보 외부 전달 없음. 실제 표본은 무료 공개 데이터와 사용자가 이미 보유한 무료 키(Massive Basic)로만 받았다.
- 공급원 비교: [DATA_PROVIDER_COMPARISON.csv](DATA_PROVIDER_COMPARISON.csv) (= EXTERNAL_DATA_PROVIDER_MATRIX.csv)
- 표본 검증: [EXTERNAL_DATA_SAMPLE_VALIDATION.md](EXTERNAL_DATA_SAMPLE_VALIDATION.md) · 라이선스: [DATA_LICENSE_AUDIT.md](DATA_LICENSE_AUDIT.md) ·
  비용: [DATA_ACQUISITION_COST_ESTIMATE.md](DATA_ACQUISITION_COST_ESTIMATE.md)

## 1. 공급원별 요약

| 공급원 | 실제 표본 | 장점 | 한계 |
|---|---|---|---|
| **FRED** (Fed/EIA/H.10 미러) | 13개 계열 OK (WTI·Brent·Henry Hub 현물, EUR·JPY·KRW·AUD·CAD 환율, 10년물, S&P 500, NASDAQ-100, 동·옥수수 월간) | 무료·장기(1971–1999~), 공공 저작물 다수 | 금 LBMA 가격 삭제(HTTP 404). S&P 500은 최근 10년만. 금속·농산물 일간 현물 없음 |
| **EIA** | WTI 1·2번 월물 정산가 XLS 다운로드 성공 (HTTP 200) | 에너지 4개 상품의 **1–4번 월물 정산가**(기간구조) 무료 | 에너지만. XLS 파싱은 이번에 미수행(xlrd 미설치) |
| ECB / US Treasury | 응답 확인 | 유로 기준환율, 국채 수익률 곡선 | 선물 현물로 직접 대응 안 됨 |
| **Massive Futures Basic** (사용자 보유 $0 키) | ESH5·ZNH5·CLF5·CLG5·GCG5·6EH5·NGF5 세션 데이터 수신 | **만기 계약, 정산가, 실측 거래대금(dollar_volume)**, 전 월물 → 주력·차주력 구성 가능 | **2024-12-02 이후만**(2년 창). 개인용 라이선스, 재배포 불가. 분당 5회 제한. OI 없음 |
| Databento | 계정 없음 (만들지 않음) | CME 전 월물 장기 이력, 일봉·통계 스키마 | 정확한 비용은 계정의 `metadata.get_cost`로만 확인 가능. 신규 가입 $125 크레딧(데이터셋 페이지 확인) |
| Nasdaq Data Link (CHRIS) | HTTP 403 | (과거 무료 연속선물) | 키 없음·서비스 종료 |
| KRX Data / Open API | 시도 안 함 | 국내 만기 계약·거래대금·지수 현물·OI | 사용자 등록·키 필요, 비상업·재배포 제한 |
| 거래소 공식(CME DataMine, ICE, Eurex, JPX, HKEX, SGX), Bloomberg·LSEG·Wind·Barchart | 접근 없음 | 완전한 데이터 (Wind = 논문 출처) | 유료·견적 필요, 접근 권한 미확인 |

## 2. NH 상품과의 매핑

- **현물 매핑 가능(무료)**: 11개 노출군 — AUD, CAD, CHF, EUR, GBP, JPY, USDKRW (H.10), WTI, NATGAS (EIA), NASDAQ100, SP500(10년).
  단위·방향은 데이터로 추정해 검증(예: CME KRW/USD는 H.10 KRW/USD의 역수, 6J는 ×100 배율) — 선물/현물 중앙 비율 0.99–1.01 ([SPOT_FUTURES_MAPPING.csv](SPOT_FUTURES_MAPPING.csv)).
- **현물 무료 확보 불가**: 금·은(LBMA 유료), 구리(일간 LME 유료, 무료는 월간), 곡물(USDA 지역·주간 현금가, 단일 일간 현물 없음),
  금리선물(단일 인도 현물 없음 — 최저가인도채권 필요), 해외 주가지수 대부분(지수 사업자 라이선스), 국내 지수(KRX 등록 필요).
- ETF 가격은 현물 대용으로 쓰지 않았다.

## 3. 데이터 소스 조합 비교

| 구성 | 시계열·기간 | 변수 | 비용 | 평가 |
|---|---|---|---|---|
| **D1 NH-only** | 주력 연결 119(해외)+313(국내). 완전 OHLCV 2021-10~, 종가 2011~ | OHLCV, 국내 OI. 거래대금·현물·basis·차주력 없음 | $0 | 횡단면·기간은 최소 목표 근처, 변수는 미달 |
| **D2 NH + 무료 외부** | D1과 동일 | + 현물·basis·premium 11개 노출군(편입 행의 일부), EIA 에너지 기간구조(4개 상품) | $0 | 현물 변수가 소수 노출군에만 생겨 횡단면 팩터에 불충분 |
| **D3 NH + 전문 역사 데이터** | 전 월물 장기 이력(공급원 의존) | + 차주력·롤 정보·실측 거래대금·OI·정산가 | 미확정 (Databento 견적 필요) | 기간구조·거래대금은 해결, 금속·곡물·금리 현물은 여전히 별도 라이선스 |

## 4. 결론

무료 외부 데이터만으로는 원 논문의 핵심 선물 변수(현물·basis·premium·거래대금)를 횡단면 전체에 채울 수 없다.
가장 큰 부족분인 **차주력·롤 정보·실측 거래대금**은 Massive 무료 등급(2년, 개인용)으로 짧게 검증만 가능하고, 장기 연구에는 유료 데이터가 필요하다.
