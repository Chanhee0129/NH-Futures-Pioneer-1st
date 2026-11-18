# ONS Actual 복원 근거

기존 48개 이벤트의 공식 월별 발표문을 각각 분석해 CPI Headline YoY·Core YoY 48개 값, 소매판매 전체 판매량(자동차 연료 포함, 계절조정) MoM·YoY 48개 값을 복원했다. 기존 CSV의 숫자를 복사하지 않고 보존된 HTML 원문에서 다시 추출했다. `ons_first_release.csv`는 이벤트당 2행, 총 96행이다.

`actual_value`는 해당 월별 발표문에 실제로 적힌 값이다. 최초 발표 숫자는 **46개 이벤트·92개 값**에서 추가로 검증했으며 `first_release_actual_value`에 기록했다. 나머지 2개 이벤트는 2026년 9월분 CPI·소매판매다. 이 두 자료는 현재 최신 파일이어서 아직 보관 버전으로 고정되지 않았다. 값 자체는 확보했지만 최초 버전 검증 플래그는 False, 최초 발표값 필드는 NULL로 유지했다.

공식 [CPI 데이터 버전 목록](https://www.ons.gov.uk/economy/inflationandpriceindices/datasets/consumerpriceinflation/current)과 [소매판매 데이터 버전 목록](https://www.ons.gov.uk/businessindustryandtrade/retailindustry/datasets/retailsalesindexreferencetables/current)에서 24개월씩 총 48개 XLSX를 실제 내려받았다. 다음 조건을 모두 만족한 46개 보관 자료만 최초 숫자 버전으로 인정했다.

1. 목록의 `Date superseded`는 해당 파일의 **유효기간 종료**로 해석했다. 직전 파일이 교체된 시각을 시작으로 연결한 버전 이력에서, 해당 이벤트의 UTC 발표 시각이 정확한 시작점이어야 한다.
2. 파일 내부 표지의 대상 월과 발표 날짜가 이벤트와 일치해야 한다. 소매판매 표지는 오전 7시까지 명시한다. CPI 표지는 날짜만 명시하므로 시각은 버전 목록과 ONS 발표 캘린더에서 확인했다.
3. 파일 내부 수정 시각이 발표 시각 이하여야 한다.
4. 데이터 식별자·단위·열을 확인하고, 원본 발표문의 Actual 및 알려진 이전 값과 숫자가 정확히 일치해야 한다.

소매판매는 KPSA1의 J5EB(전체 판매량 YoY), KPSA3의 J5EC(MoM)를 직접 읽었다. CPI는 D7G7(Headline YoY), DKO8(Core YoY)을 읽었다. 반올림된 지수 수준으로 이전 YoY를 역산하지 않았다. 선택한 셀 좌표, 원문 해시, 버전 유효기간, 다운로드 시각은 `ons_dataset_cells.json`, `ons_cpi_vintage_cells.json` 및 CSV의 `first_release_source_*`·`previous_source_*` 필드에 보존했다. 큰 엑셀 원본은 Git 제외 경로 `_private/ons_vintages/`, `_private/cpi_vintages/`에 있다.

최초 버전을 직접 가져온 자료는 다음과 같다. 원문 파일·SHA-256·HTTP 상태·수신 시각은 `raw/ons/`, `ons_source_requests.json`, `ons_first_release.csv`에 있다.

- [CPI 2024년 12월 원본](https://www.ons.gov.uk/economy/inflationandpriceindices/bulletins/consumerpriceinflation/december2024/previous/v1): Headline 2.5%, Core 3.2%.
- [CPI 2025년 4월 원본](https://www.ons.gov.uk/economy/inflationandpriceindices/bulletins/consumerpriceinflation/april2025/previous/v1): Headline 3.5%, Core 3.8%. 이후 차량세 관련 오류 공지는 가상 정정값을 함께 제시하지만, 과거 판단에 사용해야 할 값은 발표 당시의 3.5%다.
- [소매판매 2025년 10월 원본](https://www.ons.gov.uk/businessindustryandtrade/retailindustry/bulletins/retailsales/october2025/previous/v1): MoM −1.1%, YoY +0.2%.

이전 값은 같은 발표 버전에서 확인한 `previous_value_at_release`와 직전 달 발표문에서 가져온 `previous_dated_bulletin_value`를 분리했다. **96개 metric 행 모두** 이전 값을 확보했다. 발표문 본문에 없던 소매판매 YoY 24개 이전 값은 해당 월의 공식 엑셀에서 직접 확인했다. 최신 2개 이벤트의 이전 값은 `DATED_WORKBOOK_VALUE_FIRST_VERSION_NOT_LOCKED`로 남겼다. 직전 달의 본문값으로 이전 값을 임의 대체하지 않았다. 소매판매 MoM 18건·YoY 21건에서 직전 월 발표문 대비 수정이 확인됐다. 예를 들어 2026년 8월 자체 발표문은 MoM +0.5%지만, 2026년 9월 발표문에 실린 8월 값은 +0.7%다.

[소매판매 2025년 7월 발표문](https://www.ons.gov.uk/businessindustryandtrade/retailindustry/bulletins/retailsales/july2025)의 공지에는 조사기간과 달력 월의 차이를 조정하는 과정의 오류 때문에 발표가 2025년 8월 22일에서 9월 5일로 연기됐다고 명시돼 있다. 기존 고정 48개 목록의 9월 5일이 실제 발표일이며, 통상적인 매월 발표 규칙으로 날짜를 재생성하면 틀린다.

JSON-LD의 `datePublished`와 `dateModified`가 자정으로 표시되는 자료가 있다. 두 값이 같아도 첫 버전이란 증거로 사용하지 않는다. 정확한 이벤트 시각은 별도로 확보된 ONS 발표 캘린더의 UTC 시각이며, 문서 날짜 메타데이터나 다운로드 시각을 발표 시각으로 바꾸지 않았다. 정보 수신 지연은 이 자료만으로 복원할 수 없다.

CPI 개정 원칙은 [2017년 정책](https://www.ons.gov.uk/economy/inflationandpriceindices/articles/revisionspolicyforconsumerpriceinflationstatistics/2017-03-21)과 [2025년 12월 정책](https://www.ons.gov.uk/economy/inflationandpriceindices/articles/revisionsandcorrectionoferrorspoliciesforconsumerpriceinflationstatistics/december2025)을 실제 HTTP 200 응답으로 내려받았다. 통상적인 비수정 정책 자체를 개별 문서의 최초 버전 검증으로 대신하지 않았다.

직접 Python HTTP 수집은 원본·정책 5건, 원본 경로 추가 확인 2건, 소매판매 버전 목록·엑셀 25건, CPI 버전 목록·엑셀 25건으로 총 57건이다. HTTP 200은 55건이다. 원본 링크가 없는 2026년 9월 CPI·소매판매의 `/previous/v1` 2건은 HTTP 404였으며, 추측한 URL을 48개 전체로 확대하지 않았다. 검색·웹 열람 도구를 이용한 출처 발견은 이 직접 수집 건수에 포함하지 않는다.

소매판매 다운로드는 단일 연결·512KiB/s 이하·요청당 1회·최소 4.5초 간격, CPI는 단일 연결·256KiB/s 이하·최소 8초 간격으로 제한했다. 소매판매 수집은 약 256.21MiB, CPI 수집은 약 48.51MiB였으며 HTTP 429는 없었다. 큰 원본은 Git에 올리지 않는다. 재실행 기본값은 보존 파일만 읽으며, 다운로드 로그의 URL·해시가 현재 버전 목록과 달라지면 기존 파일을 새로운 버전이라고 재분류하지 않는다. NH API·인증·주문·유료 API를 호출하지 않았다.

```powershell
python -X utf8 -m week05.historical_recovery.recover_ons
python -X utf8 -m unittest week05.historical_recovery.tests.test_ons_recovery -v
```

원본 엑셀이 없는 새 체크아웃에서는 `recover_ons_vintages --fetch --limit 24` 및 `recover_cpi_vintages`의 도움말에 안내된 수집 명령으로 원본을 다시 확보한 뒤 검증할 수 있다. 보존된 셀 근거 JSON을 이용한 `recover_ons` 재생성과 원본 파일을 다시 읽는 검증은 구분해야 한다. 이번 실행은 실제 내려받은 원본 파일까지 검증했다.
