# 원유 연구용 한 달 실제 관측 수집

상태: **PARTIAL — NH 모의 시세·Gamma 실제 관측 저장, CLOB 호가는 BLOCKED**.
수집 기간은 2026-11-02 시작부터 **2026-12-02 00:00 KST 종료**다. 원래 과제 마감
11/06 23:59 KST 이후 자료는 후속 연구다. 실행 기록은
`results/month_collection_20261102/`, 계속 증가하는 데이터는 Git에서 제외된
`D:\PycharmProjects\nhrestapipionner\data\llm_risk\oil_month_20261102\observations.sqlite`에 저장한다.

지속 수집은 **11/02 16:20 KST에 시작**했다. 16:23 확인 시 예약 작업 성공 코드 0,
heartbeat 약 4초, SQLite 무결성 `ok`였다. 초기 90초 검증을 포함한 누적 저장량은
호가 112건, 차트 스냅샷 24건, Gamma 관측 75건이다. 검증 종료와 지속 수집 시작 사이의
공백 2건(월물별 1건)도 기록했다. 데이터는 계속 증가하므로 이 수치는 확인 시점의 스냅샷이다.

## 이번에 실제 확인한 내용

| 항목 | 관측 결과 | 사용 제한 |
|---|---|---|
| Gamma `/markets` | HTTP 200, 13개 시장 정의·YES 토큰 고정 | 인덱스된 시장 정보이며 실시간 CLOB 호가가 아님 |
| CLOB `/book` | HTTP 451, Cloudflare 1026, ICN Ray ID | 자동 재시도·우회 없음, 확률 충격 계산에 사용 불가 |
| `/api/geoblock` | HTTP 451, Cloudflare 1026 | `blocked/country` 정상 JSON을 받지 못함 |
| NH MCL 상품 명세 | 100배럴, USD, 틱 0.01, 틱 가치 USD 1 | 모의 서버 조회 사실이며 체결 검증 아님 |
| MCLZ26 | 실제 종목 코드·호가·만기 2026-11-19 응답 확인 | 11/19 00:00 KST부터 이 월물 수집 중지 |
| MCLF27 | 실제 종목 코드·호가·만기 2026-12-18 응답 확인 | 수집 전용, B3 주문 월물은 변경하지 않음 |
| MCLZ26 분봉 | 48개 스냅샷, 4개 진행봉 변화 및 마감 후 안정화 관측 | 엄격 시각 검증 NOT_VERIFIED, 원문만 저장 |

Cloudflare는 1026을 `legal` 범주로 설명한다. 다만 이 응답만으로 특정 차단 주체,
법령 또는 계정 문제를 확정할 수 없다. Polymarket의 공개 지역 제한 문서는 주문
허용 여부를 설명하며, 이것만으로 공개 호가의 451 원인 전체를 설명할 수 없다.
인증키 교체나 짧은 재시도로 해결되는 장애로 취급하지 않는다. 차단 해제가 정식으로
확인되기 전까지 CLOB 수집은 비활성화한다.

- [Cloudflare 오류 분류](https://developers.cloudflare.com/fundamentals/reference/error-responses/)
- [Polymarket 지역 제한](https://docs.polymarket.com/api-reference/geoblock)
- [Polymarket 시장 조회](https://docs.polymarket.com/api-reference/markets/list-markets)
- [NH 공식 SDK 요청 필드](https://github.com/NHFutures/Rest-Api-SDK/blob/main/docs/API.md)
- [CME MCL 규정](https://www.cmegroup.com/rulebook/NYMEX/3/309.pdf)
- [CME 거래시간·휴일](https://www.cmegroup.com/trading-hours.html)

## MCL 봉 시각 판정

16:00~16:04 KST 반복 조회에서 `occurs1_ref_dt + occurs1_exch_tm`은 **KST 봉 시작
시각이라는 해석과 일치**했다. 예를 들어 16:03 라벨의 봉이 16:03 중에 변했고,
그 뒤 안정화했다. 그러나 48회 중 6회는 현재 분 대신 직전 분이 최신 행으로
반환됐다. 현재 분 시작 후 약 5~20초까지 이런 응답이 관측됐다. 거래 부재와
피드 지연의 기여를 이 데이터만으로 구분하지 않았다.

기존 `verify_bar_clock`의 2초 허용 기준을 변경하지 않았다. 검증 상태는 계속
`NOT_VERIFIED`이며, 수집한 차트를 완성봉 또는 B3/B4 입력으로 승격하지 않는다.
호가의 시계는 이 관측에서 KST 해석 시 수신 지연 -0.035~4.137초 범위였다.
이후 모든 호가도 미래 시각·10초 초과 지연·잘못된 날짜·역전 호가를 별도 표시한다.
이것은 모의 API 응답을 실제로 받은 기록이지 거래소 직결 피드의 정확성 보증이 아니다.

## 수집 방식과 연구 범위

- NH 호가: 월물별 목표 5초. 1분 차트 원문: 목표 20초. API 응답 지연 시 간격이 늘어난다.
- Gamma: 고정 13개 시장을 목표 60초마다 순차 조회. 시장별 송신·수신 시각이 다르다.
- 패널: 기존 상원 시장, 중동·공급·거시 관련 시장, 원유 가격·NBA 대조 시장.
  목적 표집이며 확정 인간 라벨·LLM 판단·사후 수익률로 선별하지 않았다.
  호가 접근 불가로 유동성 적격 여부는 미검증이다. 기존 60개 인간 평가셋은 변경하지 않았다.
- 시장 정의/토큰 변경, 종료/정지는 기록 후 격리한다. 다른 시장으로 자동 교체하지 않는다.
- Gamma의 `bestBid`, `bestAsk`, `outcomePrices`, `updatedAt`는 원문으로만 보존한다.
  `updatedAt`을 호가 발생 시각으로 간주하거나 이를 CLOB midpoint로 대체하지 않는다.
- 두 월물을 병행 수집하며 가격 시계열을 이어 붙이지 않는다. 만기 차이에 따른 가격
  점프를 수익률로 만들지 않는다. B3 전략·B4 LLM 설정·주문 경로는 그대로 유지한다.
- 모의계좌 공지 07:00~24:00 KST와 CME 정규 세션을 교차 적용한다. 현재 DST 종료 후
  평일 수집 가능 기본 구간은 08:00~24:00 KST다. 휴일 특별 일정은 아직 미검증이며
  저장 행에 표시한다. 신선하지 않은 호가를 정상 데이터로 세지 않는다.
- 데이터 종류는 실제 API 관측 `REAL`, 출처는 `NH_DEMO_MARKET_READ` 또는
  `GAMMA_INDEXED_SNAPSHOT`이다. 실제 체결·실증 알파·유효한 공통 관측일은 아직 없다.
- **주문 0, LLM 호출 0**. 수집 경로는 고정 모의 호스트의 인증·시장 조회만 허용한다.
  실계좌/모의 주문·잔고·계좌 조회도 수집 전용 어댑터에서 차단한다.

현재 시작한 달력 한 달과 **유효한 Polymarket–MCL 공통 데이터 한 달**은 다르다.
CLOB 차단이 지속된 기간은 후자의 관측일에 포함할 수 없다. 데이터가 많아도
독립적인 사건 수가 늘어나는 것은 아니며, 현재 결과로 선후행이나 B4 성능을 주장하지 않는다.

## 지속 실행과 장애 복구

SQLite WAL + FULL 동기화 트랜잭션에 원문, 송수신 시각, 품질, 콘텐츠 해시를 저장한다.
같은 관측의 재삽입은 중복 제거하지만 동일 가격의 새 폴링은 별도 관측이다.
OS 파일 잠금은 중복 실행을 거부하고 프로세스 종료 시 해제된다. 재시작 시 설정
해시가 다르면 기존 데이터셋에 쓰지 않는다. 코드 SHA와 소스 해시는 매 실행에 남는다.
고정 패널 원문과 90초 검증 관측은 Git에 보존한다.

NH 실패는 계약·API별로 재시도 간격을 늘리고 다른 계약을 계속 조회한다. Gamma와 NH는
별도 스레드다. 403/451 회로 차단과 격리 상태는 재시작 후에도 유지한다. 15초 초과
호가 수신 공백은 따로 저장하며 과거 조회로 실시간 공백을 메웠다고 표시하지 않는다.
디스크 여유 2GiB 미만, STOP 요청, 종료일에는 수집을 종료한다.

Windows 예약 작업 `EIST-Oil-ReadOnly-20261102`는 로그인 및 5분 간격으로 수집 프로세스를
확인한다. PID만으로 판단하지 않고 실행 파일·시작 시각을 확인한다. 수집 프로세스가
없으면 다시 시작하며 STOP 파일이나 종료일을 넘으면 시작하지 않는다. 설치·실행
검증 결과는 `results/month_collection_20261102/service_status.json`에 남긴다.
PC 종료·절전·로그아웃·네트워크 단절 중에는 수집을 보장할 수 없다. 절전 설정을
임의 변경하지 않았으며, 로그인 상태로 PC가 깨어 있어야 한다. 클라우드 서비스는 아니다.

## 실행·상태·정지

아래 명령은 이 브랜치의 저장소 루트에서 실행한다.

```powershell
powershell -NoProfile -File week03/tools/collection.ps1 -Action Status
powershell -NoProfile -File week03/tools/collection.ps1 -Action Start
powershell -NoProfile -File week03/tools/collection.ps1 -Action Register
powershell -NoProfile -File week03/tools/collection.ps1 -Action Stop
# 예약 작업만 제거 (실행 중 수집은 위 Stop으로 별도 정지)
powershell -NoProfile -File week03/tools/collection.ps1 -Action Unregister
```

Stop은 지속 정지 표식을 남긴다. 재개할 때는 본인이 정지를 해제하려는 데이터 경로의
`STOP` 파일을 확인 후 제거하고 Start한다. Status의 heartbeat가 30초보다 오래됐으면
저장된 RUNNING 상태만으로 정상 실행이라고 판단하지 않는다. `MCLZ26`, `MCLF27`,
`Gamma`의 각 최신 상태도 확인한다. 새 연구 기간/패널/설정에는 새 데이터 디렉터리를 쓴다.

```powershell
# 네트워크 없이 기존 봉 시각 검증 재현 (새 output 디렉터리)
python -m week03.src.data.collection_probe --analyze week03/results/month_collection_20261102/mcl_bar_capture.jsonl --output week03/runtime/clock_recheck
# 명시적인 새 공개 접근 진단 + 4분간 모의 시세 조회, 주문 없음
python -m week03.src.data.collection_probe --output week03/runtime/new_read_probe --seconds 240
python -m pytest week03/tests -q --basetemp=week03/runtime/collection_retest
```

90초 실제 검증: 호가 38건, 분봉 스냅샷 8건, Gamma 관측 26건, 정의 변경/격리 0건.
모두 실제 실행 결과이며 수익률·손익·체결률은 계산하지 않았다. 전체 테스트 실행 결과는
동봉 `tests_report.json`을 참조한다. 최초 검증 실행은 개발 중 소스였으며 해당 manifest의
`dirty`와 코드 해시를 그대로 보존했다. 이후 수집 실행은 별도 run 레코드로 구분한다.
