# GBP48 과거 데이터 확보 — 공급자 조사와 확보 경로 (2026-11-18)

**결과: 이번 세션에서 확보한 실제 과거 시세는 0건이다. 백테스트 가능 사건은 여전히 0 / 48이다.**
48건을 덮을 수 있는 공급자는 모두 사용자 계정이 필요하다. 계정 생성·약관 동의·결제는 사용자가 직접 해야 하는 단계라 수행하지 않았다. 계정 없이 받을 수 있는 무료 샘플 중 48개 발표창과 겹치는 것은 없었다. 다운로드한 파일은 0개다. Holdout(sealed_test)은 열지 않았다.

## 1. 필요한 데이터 (정확한 명세)

| 항목 | 값 |
|---|---|
| 상품 | CME British Pound 6B, E-micro M6B 의 **만기별 outright** (연속·조정 시계열 불가) |
| 월물 | 2024-11 ~ 2026-10 발표 당시 front/next 분기물: 6BZ24, H25, M25, U25, Z25, H26, M26, U26, Z26 (M6B 동일) |
| 사건 창 | 사건별 [t−30분, t+65분) UTC, 95개 1분봉 × 48건 (발표 07:00 영국시각 = 06:00/07:00 UTC) |
| 월물 선택 근거 | 사건일 직전 7일 일봉 거래량. 직전 완결 세션 거래량 최대인 outright를 당시 활성 월물로 선택 (선견 없음) |
| 결측 판정 | 체결(trades)과 최우선호가(BBO). 봉이 없는 분에 체결이 0이면 `NO_TRADE_CONFIRMED`, 체결이 있으면 `UNEXPLAINED_MISSING` |
| 수신시각 | 공급자 `ts_recv`. 봉 이용 가능 시각의 근거로 쓰며, 다운로드 시각으로 소급하지 않음 |
| 요청 목록 | [databento_request_plan.json](databento_request_plan.json): 144건 (사건당 ohlcv-1d, ohlcv-1m, tbbo) |

9월~10월 4건(2026-09-16, 09-18, 10-21, 10-23)은 Z26이 만기 규칙상 front다. NH 봉에서 빠진 5~7분은 같은 창의 6BZ26/M6BZ26 체결·호가만 있으면 판정된다. 위 요청 목록에 이미 포함돼 있다.

## 2. 공급자 비교

| 순위 | 공급자 | 커버리지 | 48건 충족 | 무료 접근 | 비용 | 라이선스 | 상태 |
|---:|---|---|---|---|---|---|---|
| 1 | **Databento GLBX.MDP3** | CME 전체 선물 2010-06~, 만기 outright, ohlcv-1m/1d, trades, tbbo, mbp-1, `ts_recv` | 예 (가격+체결+BBO+수신시각) | 가입 시 무료 크레딧 $125 | 바이트 기준 종량제. 사이트 문구 "from $0.50/GB", 제3자 기준 약 $0.5~2/GB. 이 요청 규모는 대략 25MB(추정)라 크레딧 범위 안 | 공식 약관 페이지(`/terms`) 404로 **미확인**. 가입 시 사용자 검토 필요 | 계정 없음: `BLOCKED_NO_CREDENTIAL` |
| 2 | Massive (구 Polygon) Futures | CME/CBOT/NYMEX/COMEX 전체 티커, 2017-04~ | Basic($0): 1분봉만, **최근 2년** → 2024-11-20 사건은 오늘 기준 2년 경계(곧 이탈). 체결·BBO는 Developer $79/월(5년) | Basic $0 (가입 필요, 5콜/분) | $0 / $29 / $79 / $199 월 | 개인·비상업 용도 한정. CME 비전문가 요건에 "active futures trading account" 포함. 재배포 금지 | 계정 없음 |
| 3 | FirstRate Data B6 | 1분봉, 개별 월물 B6Z08~B6Z26, 2008~ | 1분봉만 (체결·호가 없음). 결측 판정 불가 | 샘플만 (이미 보유한 샘플은 2026-11-01~16, 겹침 0) | 초기 데이터 가격 페이지 미노출. 갱신 구독 $99.95/년 | 상품 라이선스 미확인 | 구매 필요 |
| 4 | Portara (CQG) | 6B 1분봉 1987~, 체결 tick, Level1(호가) | 예 | 무료 tier "currently unavailable" | 견적 필요 | 미확인 | 구매 필요 |
| 5 | CME DataMine | 공식 원천 | 예 | 없음 | 견적 필요 | CME 약관 | 계정·견적 필요 |
| — | marketparquet.com | 연속 ratio-adjusted 시계열만, 6B 미확인 | **아니오** (만기 월물 아님) | 샘플 2026-04-06~10 | $79 일회 | 개인·사내 연구, 원본 재배포 금지 | 부적합 |
| — | Barchart | 1분봉 약 10년 | 1분봉만 | 체험판 (가입 필요) | 구독 | 미확인 | 계정 필요 |
| — | NH 자체 | 만료 월물 `ETR029` 0행 (1차 감사) | 아니오 | — | — | — | 불가 |

**권장 경로: Databento 1순위.** 한 공급자에서 가격(1분봉), 결측 판정(trades/tbbo), 월물 선택(일봉 거래량), 수신시각(`ts_recv`)을 모두 얻는다. 요청 규모가 작아 무료 크레딧 안에서 끝날 가능성이 크다. 정확한 금액은 아래 `cost` 단계가 인증 후 `metadata.get_cost`로 확인하며, 그 단계에서는 다운로드하지 않는다.

**대안:** Massive Basic($0). 1분봉 커버리지만 빠르게 확인할 수 있다. 2년 한도라 가장 오래된 사건이 곧 빠지고, 체결 근거가 없어 결측 판정은 못 한다. 라이선스가 개인·비상업 한정이라 이 프로젝트 용도에 맞는지 사용자 확인이 필요하다.

## 3. 사용자가 하면 되는 일 → 이후 자동 진행

1. databento.com에서 직접 가입한다(계정·약관·결제수단은 사용자 판단). 이용 약관의 CME 데이터 사용 범위를 확인한다.
2. API 키를 화면이나 대화에 붙이지 말고, 이 PC의 환경변수 `DATABENTO_API_KEY`로만 설정한다.
3. `pip install databento` 후, 저장소 루트에서 다음을 실행한다.

```powershell
python -B -X utf8 -m week05.results.gbp48_recovery.fetch_databento cost
```
```powershell
python -B -X utf8 -m week05.results.gbp48_recovery.fetch_databento fetch --max-cost-usd 5
```
```powershell
python -B -X utf8 -m week05.results.gbp48_recovery.fetch_databento attach
```

`cost`는 금액만 기록하고 내려받지 않는다. `fetch`는 합계가 상한을 넘으면 중단한다. 원시 파일은 `_private/databento/`(gitignore)에만 저장한다. `attach`는 사건별 선택 월물·현재 봉 수·무거래 확인 분·미해명 결측을 [databento_window_coverage.json](databento_window_coverage.json)에 쓴다. 분할별(train/validation/sealed_test) 완전 창 수만 세며, sealed_test 성과는 계산하지 않는다. train ≥12, validation ≥12가 충족된 뒤에만 Holdout 평가를 제안한다.

## 4. 이번 조사에서 확인하지 못한 것

- Databento 공식 가격표(JS 렌더)와 라이선스 페이지(404): 금액·약관 수치는 인증 후 `cost` 결과와 가입 화면으로 확정해야 한다.
- Databento CME 만기 월물의 raw symbol 연도 자릿수(`6BZ4`/`6BZ24`): 부모 심볼(`6B.FUT`, `stype_in=parent`)로 요청하므로 문제가 되지 않게 설계했다.
- Massive가 6B/M6B 티커를 실제 제공하는지: 문서에는 "All Futures Tickers"와 CME FX 예시(06EU6)만 있고 6B 명시는 없다.

출처: [Databento 가격](https://databento.com/pricing), [Databento GLBX.MDP3](https://databento.com/docs/venues-and-datasets/glbx-mdp3), [Databento 크레딧 FAQ](https://databento.com/docs/faqs/usage-pricing-and-data-credits), [Databento get_cost](https://databento.com/docs/api-reference-historical/metadata/metadata-get-cost), [Massive Futures](https://massive.com/futures), [Massive 1분봉 문서](https://massive.com/docs/rest/futures/aggregates), [Massive 시장데이터 약관](https://massive.com/legal/market-data-terms-of-service), [FirstRate B6](https://firstratedata.com/i/futures/B6), [Portara 6B](https://portaracqg.com/futures/tto/bpa), [marketparquet](https://marketparquet.com/data/futures), [Barchart](https://www.barchart.com/futures/quotes/B6M28/price-history/download), [NexusFi Databento 리뷰](https://nexusfi.com/a/data/databento-futures-market-data).

## 5. Massive Futures Basic ($0) 우선 경로 — 2026-11-18 추가

**접근 테스트: `BLOCKED_NO_KEY`.** Process·User·Machine 환경변수 어디에도 `MASSIVE_API_KEY`/`POLYGON_API_KEY`가 없다. 실제 API 호출은 0회이고 복원 사건은 0 / 48이다([massive_probe.json](massive_probe.json)). 유료 플랜 가입·구매는 하지 않았다.

수집기 [massive_collect.py](massive_collect.py)는 키만 있으면 바로 실행된다.

| 단계 | 내용 |
|---|---|
| `probe` | 2024-11-20 CPI와 2026-09-16 CPI 두 건으로 만료 계약 1분봉 조회를 실제로 검증한다 |
| `collect` | 사건마다 Contracts API(`/futures/v1/contracts?product_code=6B&date=…&active=true`)로 당시 유효 outright 계약을 조회한다. NH 코드는 쓰지 않는다. 가까운 2개 후보의 `1session` 거래량 중 발표 전 마지막 완결 세션의 최대값으로 월물을 선택하고, 선택 월물의 1분봉을 가져온다 |
| `attach` | 95분 창 집계, 결측 분류, 분할별 적격 건수, NH 6BZ26/M6BZ26 겹치는 분 OHLCV 대조 |
| `backtest` | 동결된 Week05 엔진(`experiment.paired_experiment`)으로 train/validation만 비용 0/기본/2×/4× 계산한다. sealed_test는 엔진이 건너뛴다 |

- 호출 제한: 61초 롤링 창당 5회이며 재시작 후에도 유지된다. 429는 Retry-After 또는 지수 백오프로 재시도하고, `next_url` 페이지를 따라간다. 모든 응답 페이지를 `_private/massive/`에 캐시하므로 중단 후 재실행하면 이어서 진행한다. 키는 Bearer 헤더로만 보내고, 캐시 URL에는 남지 않는다.
- 결측: Massive는 체결 없는 분의 봉을 내보내지 않는다. 사건 세션의 1분봉 거래량 합이 `1session` 거래량과 정확히 같을 때만 `NO_TRADE_CONSISTENT`로 분류하고, 아니면 `UNEXPLAINED`다. 봉은 생성하지 않는다. 기존 엔진은 95봉 전부(거래량 > 0)를 요구하므로 결측이 있는 사건은 백테스트에서 제외된다.
- 백테스트 가정(보고서에 별도 표시): Basic에는 호가가 없어 스프레드는 tick 비용 가정이고 Bid-Ask bounce는 측정하지 못한다. 다음 1분 시가 진입, OHLC 충돌 시 stop 우선, 봉은 종가 시점에 알려진다고 본다(공급자 수신시각 없음). ONS 일정은 7일 전 공지로 가정한다. 수수료는 NH 실수수료가 아닌 가정이다.
- 호출 수 추정: 6B 기준 사건당 contracts 1회 + 후보 2개 `1session` 2회 + 1분봉 1회 = 약 4회, 총 약 192회, 5회/분으로 약 40분. 캐시 덕분에 재실행 비용은 0이다.
- **시간 제약:** Basic 이력은 "2 Years"다. 오늘(2026-11-18) 기준 2024-11-20 CPI, 2024-11-22 소매판매 사건이 며칠 안에 범위를 벗어난다. 가장 오래된 두 건은 빨리 실행할수록 확보 가능성이 높다.
- 라이선스: Massive 개인·비상업 약관이다. 원시 응답은 `_private/`에만 두고 커밋하지 않는다. 결과 집계만 커밋한다.

키를 이 PC 환경변수로만 설정한 뒤 실행한다.

```powershell
python -B -X utf8 -m week05.results.gbp48_recovery.massive_collect probe
```
```powershell
python -B -X utf8 -m week05.results.gbp48_recovery.massive_collect collect
```
```powershell
python -B -X utf8 -m week05.results.gbp48_recovery.massive_collect attach
```
```powershell
python -B -X utf8 -m week05.results.gbp48_recovery.massive_collect backtest
```

## 6. Massive Basic 실제 수집 결과 (6B, 2026-11-18 15:35 KST)

- **비용 $0**, API 107회(5회/61초). 원시 응답은 `_private/massive/`에만 있고 커밋 파일에는 공급자 가격·거래량을 넣지 않았다(라이선스).
- **확보 기간:** 2024-11-20 06:30 ~ 2026-10-23 07:04 UTC 사건 창. **48/48 사건**에서 실제 만기 월물 1분봉 4,385개를 확보했다.
- **월물:** Contracts API의 당일 유효 outright 중 발표 전 마지막 완결 세션 거래량 1위다. 6BZ4×2, H5/M5/U5/Z5/H6/M6/U6 각 6, Z6×4이며 모두 분기물이다. 1위와 2위 거래량 배율은 최소 11배다. 월간 상장물(6BV6 등)은 후보에 포함했으나 거래량 순위에서 탈락했다.
- **적격 (기존 엔진 기준 95봉 전부, 거래량 > 0):** 48건 중 **5건**이다. train 3 / validation 1 / sealed_test 1.
- **결측 분류:** 나머지 43건 중 42건은 빈 분이 모두 `NO_TRADE_CONSISTENT`다. 사건 세션 1분봉 거래량 합이 `1session` 거래량과 정확히 일치한다. 빈 분 175개 중 147개가 발표 전 30분(아시아→런던 전환 시간대)이다. 1건(2025-06-20 소매판매, t−9)은 합이 맞지 않아 `UNEXPLAINED`다. 봉은 생성하지 않았다.
- **NH 교차검증 (6BZ26 4건, 겹치는 분 88~90개):** OHLC 일치 86~87분, 차이는 최대 1 tick(분 경계 체결 귀속 차이로 추정)이다. 2026-09-16 빈 5분은 NH와 Massive가 동일해 무거래를 두 공급원이 독립적으로 뒷받침한다. 2026-09-18 t−11은 Massive에만 있어 NH 피드 누락으로 보인다. 거래량은 공급원 간 차이가 크며(2026-09-16 NH가 수배), 집계 정의 차이로 보인다. 거래량 기반 특징은 공급원 의존적이다.
- **백테스트 (train 3 + validation 1, sealed_test 미평가):** [massive_backtest_6B.json](massive_backtest_6B.json). 기본 비용(왕복 $27 가정)에서 모든 전략이 순손실이다. 4건은 사전 기준(train·validation 각 12건)에 크게 못 미쳐 **EXPLORATORY_NO_GO**다. 수익성 근거가 아니다.
- **남은 결정:** 기존 엔진은 무거래 분을 허용하지 않는다. 증명된 무거래 분을 거래량 0·직전 종가 유지로 표현하는 별도 계약(예: `GBP48_EXECUTION_95_NTP_V1`)을 쓰면 47건(train 27 / validation 10 / test 10)이 후보가 된다. 다만 이는 봉을 새로 만드는 일이라 사용자 결정 전에는 적용하지 않았다.
