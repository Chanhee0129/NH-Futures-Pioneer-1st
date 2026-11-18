# 2026-11-18 영국 CPI 실시간 기록

오늘의 목표는 **16:00 KST 최초 공개 정보와 GBP 선물 가격 반응을 당시 이용 가능 시각대로 보존하는 것**이다. NH에는 시세 조회만 수행하며, 주문 실행 객체는 네트워크 기능이 없는 `FakeBroker`다. DEMO·실계좌 주문을 켜는 CLI 옵션이 없다.

아직 발표 전이다. Actual은 NULL이며 수익성 및 OOS 성과는 **INSUFFICIENT**다. 사전 점검 결과와 실행 중 상태는 [READINESS](READINESS.md), [상태 JSON](results/status.json), [프로세스 상태](results/process_status.json)에서 구분한다. 파일의 관측 시각을 반드시 함께 확인한다. GitHub에 올라간 파일은 커밋 시점의 기록이며 로컬 실행 파일은 계속 갱신된다.

## 공식 사건과 사전 예상치

| 항목 | 고정값 / 출처 |
|---|---|
| 사건 | 영국 2026년 10월 소비자물가, 2026-11-18 07:00 UTC = 16:00 KST |
| 최초 발표 | [ONS 공식 발표 페이지](https://www.ons.gov.uk/releases/consumerpriceinflationukoctober2026) → 연결된 해당 월 통계 발표문 |
| 헤드라인 CPI YoY | Consensus 3.7%, 이전 3.5% |
| 근원 CPI YoY | Consensus 2.8%, 이전 2.8% |
| 예상치 출처 | [Trading Economics](https://tradingeconomics.com/united-kingdom/inflation-cpi), [Continuum의 11월 16일 사전 전망](https://continuumeconomics.com/a/cd8a51e2/uk-cpi-preview-a-further-rise-is-expected-but-still-waiting-for-signs-of-second-round-effects) |
| 혼동 금지 | TEForecast 3.6%는 Consensus가 아님 |
| 사전 고정 시각 | **2026-11-18 10:31:41.532512 KST** |

[consensus_snapshot.json](consensus_snapshot.json)은 실제 HTTP 원문 확인 후 배타적 생성으로 저장했다. 재실행은 기존 파일을 읽고 SHA256을 확인하며 값을 덮어쓰지 않는다. 원문 바이트·HTTP 상태·송수신 시각·해시는 `runtime/sources/`에 보존한다. 원문 전체는 저작권·배포 범위를 고려해 Git에서 제외했다. Git에는 수치와 출처, 원문 해시, 고정 파일 및 그 해시를 포함한다. 파일 시스템 관리자가 파일과 해시를 함께 조작하는 공격까지 막는 전자서명 서비스는 아니다.

ONS는 발표 페이지가 공개 상태로 바뀌고, 해당 월 bulletin의 제목·발표일·헤드라인 CPI·근원 CPI가 모두 일치해야 승인한다. CPIH, 전월비, 다른 기준 월을 Actual로 쓰지 않는다. `published_at`은 공식 예정 시각과 발표문 날짜에 근거하며, ONS 서버의 정확한 최초 공개 밀리초를 관측했다고 주장하지 않는다. `received_at`과 `available_at`은 실제 원문 수신 완료 시각이다. 첫 관측 값을 별도 파일로 고정하고, 이후 수정은 새 진입 차단 상태로 남긴다. 재시작 후에도 이 차단을 유지한다.

Surprise는 `Actual - 사전 Consensus`이며 단위는 %p다. 높은 CPI를 무조건 GBP 매수로 변환하지 않는다. 근원·서비스 물가, 에너지 공급 충격, 경기 부담, 동시 PPI 발표가 반대 설명이 될 수 있다. [BoE의 11월 공식 결정](https://www.bankofengland.co.uk/monetary-policy-summary-and-minutes/2026/november-2026)에서 확인한 Bank Rate 4%도 별도 [시각·해시 기록](results/boe_context.json)으로 모델에 제공한다. 시장 내재 선도금리 경로는 확보하지 못해 NULL이다.

## 실행 구조와 재사용

```text
ONS 원문 수집 → 공식 Actual 검증 → 사전 고정 Consensus와 Surprise 계산
NH DEMO 읽기 전용 REST + FA/FB WebSocket → 타임스탬프·거래량 연속성 검사
                  ↓
기존 week05.features.reaction / strategies.candidates
                  ↓
실제 모델 LONG / SHORT / WAIT / EXIT
                  ↓
CompletedDecision → 기존 TradingEngine → 기존 Risk Engine → FakeBroker
```

NH의 검증된 `DemoClient`, 인증·재인증, WebSocket INIT/FA/FB/pingpong 프로토콜을 재사용한다. 이번 경로는 `NHBroker`를 생성하거나 주문·체결·잔고 API를 호출하지 않는다. 별도 작업 공간과 SQLite 소유권 잠금으로 다른 주차 러너를 건드리지 않는다. 기존 Week03 수집기는 다른 작업 공간·저장 DB를 사용하는 것을 확인했다.

하나의 WebSocket으로 `M6BZ26`, `6BZ26`의 체결과 호가를 함께 구독한다. REST는 시작 시 종목·만기·현재가·호가·분봉을 확인하고, **15:00~17:00에만 종목당 분당 1회** 분봉을 보완한다. 틱마다 재조회하지 않으며 인증·조회 예산은 프로세스당 360회다. 원본 `ko_trd_dt`, `ko_exec_tm`, 거래량 누계, 호가 5단계와 잔량을 기록한다. 날짜가 없는 FB는 수신 시각과 가장 가까운 KST 날짜를 붙이고 그 추정 근거를 명시한다. 기록된 latency는 NH 원천 시각 대비 관측 나이이며, 거래소→NH→로컬 각각의 순수 네트워크 지연을 분리한 값은 아니다.

FA 원천 타임스탬프의 분 시작 기준으로 OHLCV를 집계한다. 분 종료 3초 이후에만 확정하며, 연결이 분 전체를 덮고 누적 거래량이 연속적이어야 한다. 누락·역순·늦은 체결로 확정 봉이 무효화되면 기록을 남기고 전략 입력에서 제외한다. 거래가 관측되지 않은 분은 `NO_TRADE_OBSERVED_NOT_IMPUTED`, 연결 공백은 `COLLECTION_GAP`으로 구분한다. 무체결을 확증하지 못한 상태에서 0 거래량 OHLC 봉을 만들지 않는다.

실제 사전 점검에서 FA 누계 공백을 관측해 독립적인 REST 집계 봉을 추가했다. 6B REST의 분 시작 라벨은 기존 Week05에서 온전한 1분의 WS OHLC와 일치한 근거를 재사용한다. 이 근거가 모든 상황의 정확성을 입증하는 것은 아니다. 6B REST 봉은 실제 수신 후에만 이용하고, 이후 REST가 다른 OHLCV를 반환하면 해당 봉을 영구 차단한다. M6B REST 라벨은 여전히 NOT_VERIFIED이므로 원본·후보 봉만 보존한다. 결측 FA 체결을 REST 자료로 만들어 넣지 않으며 두 원천을 분리 기록한다.

희소한 M6B 때문에 30개 사전 완성 봉을 확보하지 못하면 기존 전략은 `MISSING_BARS`로 차단된다. 6B를 M6B 주문의 자동 대체품으로 사용하지 않는다. 별도로 발표 직전의 신선한 Bid/Ask midpoint와 0·3·5·15·30분 시점의 midpoint 변화를 기록한다. 이것은 설명용 가격 반응이며 완성 체결 봉이나 매매 신호로 대체하지 않는다. 정해진 관측 시점을 놓치면 수익률은 NULL이다.

## 결정과 위험관리

기존 임계값을 유지한다: 충격 1.5 표준편차, 돌파 1틱, 반전 되돌림 50%, 변동성 손절 1.5배, 목표/손절 2배, 보유 후보 중 기존 15분 설정. 세부 식은 [기존 Week05 보고서](../README.md)를 따른다. 실제 수수료 검증과 비용 차감 후 OOS 기대이익이 없으므로 **실시간 가짜 브로커에서도 임의로 진입을 허용하지 않는다**. 초기 수수료 편도 $1, 스프레드 최소 2틱, 슬리피지 편도 1틱은 검증된 계좌 비용이 아닌 보수적 가정이다.

실제 모델은 기존 인증을 사용하는 Codex CLI 텍스트 호출이다. 요청 모델명과 응답 검증 상태를 기록하며 서버가 확인해 주지 않은 모델 버전을 추정하지 않는다. 도구·웹 검색·파일 접근을 끄고 구조화된 동결 입력만 전달한다. 사용 가능한 증거 키를 JSON Schema enum으로 제한한다. 경제적 전달 경로와 반대 근거는 짧은 검증 가능한 코드로 저장한다.

모델의 WAIT는 Quant 후보가 있어도 NO_TRADE를 만들고, 반대 방향 선택은 그 방향의 허용 전략이 없으면 차단한다. EXIT는 기존 엔진의 청산 경로로 연결한다. 실패·시간 초과·증거 오류는 WAIT이며 Quant 주문으로 우회하지 않는다. **실시간에 별도 Quant 주문 프로세스와 모델 의견 기록 프로세스를 병행하지 않는다.** 최초 실제 호출은 증거 참조 형식 오류로 차단됐으며, 스키마를 보강한 뒤 실제 WAIT→NO_TRADE 경로를 검증했다. [실제 호출 기록](results/model_calls/)과 [결정 기록](decision_log.jsonl)에 실패도 보존했다.

모델 호출은 수집 루프와 분리된 I/O 작업이다. SQLite 및 주문 엔진은 메인 스레드에서만 접근한다. 모델이 응답하지 않아도 ONS·가격 수집은 진행한다. 가짜 체결도 제출 이후 새로 도착한 신선한 실행 가능 호가가 있어야 발생한다. 같은 신호 종가에 즉시 체결됐다고 처리하지 않는다.

## 운영 시간과 복구

| 시각(KST) | 운영 기준 |
|---|---|
| 14:30 이전 | 데이터 수집·공식 발표 파서·실제 모델·합성 E2E 검증 완료 |
| 15:00 이전 | 실제 스트리밍 시작 및 파일 증가 확인; 준비가 끝나면 일찍 시작 가능 |
| 15:30 | 소스 해시 검증 후 코드 고정. 코드·의존성·전략 파라미터 변경 금지 |
| 16:00 | ONS 공개 감지. 공개 지연 시 원본 수집 유지, Actual NULL, 진입 차단 |
| 16:03 이후 | 완료 봉 조건을 만족할 때만 기존 전략 후보 생성 |
| 17:30 / 17:55 | 신규 진입 마감 / 기존 안전 청산 시간 |
| 18:00 | 수집 종료 및 보고서 저장 |

`supervise.py`는 자신이 만든 수집기 PID만 관리한다. 10초마다 기록하는 상태가 90초 이상 갱신되지 않거나 자식이 종료되면 기록을 보존한 채 최대 6회 실행을 시도한다. 다른 Python/NH 프로세스를 종료하지 않는다. 같은 세션의 중복 실행은 프로세스 잠금에서 인증 전에 차단한다. 복구한 확정 봉·가짜 주문·가짜 포지션·결정 ID를 재사용하고, 오래된 호가는 복구하지 않는다. 연결 공백은 결측으로 남긴다. 인터넷과 PC 실행 상태가 유지되어야 한다.

## 재현 명령

검증된 작업 공간: `D:\PycharmProjects\nh-week05-uk-cpi-live`. Python 3.10과 기존 의존성·기존 Codex 로그인·NH paper.overseas 설정을 사용한다. 자격증명을 명령행이나 저장소에 넣지 않는다.

```powershell
Set-Location D:\PycharmProjects\nh-week05-uk-cpi-live
python -m pytest week05/tests week05/live_cpi/test_live_cpi.py -q
python -m pytest week02/tests week04/tests "week04/Opportunity Engine/tests" -q
python -m week05.live_cpi.run lock
python -m week05.live_cpi.run preflight --seconds 120
python -m week05.live_cpi.run seal-build
python -m week05.live_cpi.supervise --until 2026-11-18T09:00:00Z
```

위 테스트·preflight·seal-build는 **15:30 이전 준비 단계**다. 이미 실행 중인 supervisor가 있으면 새로 실행하지 않는다. supervisor 없이 한 번 실행하려면 `python -m week05.live_cpi.run live --until 2026-11-18T09:00:00Z`를 사용한다. **16:00에 처음 켜면 발표 전 30분 기록을 복원할 수 없으므로 15:00 이전부터 계속 켜 두어야 한다.** 실행 중 확인 명령:

```powershell
Get-Content week05/live_cpi/results/process_status.json
Get-Content week05/live_cpi/results/status.json
Get-Content week05/live_cpi/event_capture.jsonl -Tail 3
Get-Content week05/live_cpi/decision_log.jsonl -Tail 3
python -m week05.live_cpi.run report
```

## 테스트와 실제 증거

[tests.xml](results/tests.xml)은 **109 PASS(기존 79개 + 신규 30개)** 결과다. [regression.xml](results/regression.xml)은 기존 회귀 418 PASS, 1 SKIP, 148 subtests PASS 기록이다. 신규 테스트는 CPI 상회·하회·일치, 사전 Actual 오염, Consensus 변경·지연 고정, CPIH 혼동, ONS 지연·수정·복구, 누락 분봉, 스프레드, LLM 실패·증거 위조·반대 방향, 중복 주문, 다음 호가 체결, 0포지션 종료, 연결 끊김, 거래량 공백, 봉 복구, 코드 동결을 포함한다. 테스트 Actual과 합성 가격은 `test_live_cpi.py` 안에만 있으며 라이브 입력과 분리한다. 합성 E2E의 진입·청산은 수익성 증거가 아니다.

Git 체크아웃의 줄바꿈 변환으로 사전 스냅샷 해시가 달라지지 않도록 이 폴더는 LF로 고정했다. 기존 소스의 동결 해시는 CRLF를 LF로 정규화해 비교하며, 웹 원문의 SHA256은 수신한 바이트 그대로 계산한다. 스테이징한 파일의 해시와 원문 스냅샷 해시 일치도 실제 검사했다.

| 파일 | 의미 |
|---|---|
| [event_manifest.json](event_manifest.json) | 사건·거래 금지 범위·고정 파라미터 |
| [consensus_snapshot.json](consensus_snapshot.json) | 사전 출처 확인 및 변경 금지 스냅샷 |
| [event_capture.jsonl](event_capture.jsonl) | ONS 관측·수정·연결·가격 반응 기록 |
| [decision_log.jsonl](decision_log.jsonl) | 실제 모델 결과와 엔진 판단, 가짜 세션 종료 |
| [results/nh_preflight.json](results/nh_preflight.json) | 실제 REST 종목·만기·가격·호가 조회 결과 |
| [results/event_report.json](results/event_report.json) | 실행 중 갱신되는 상태 및 사건 결과; 미관측 값 NULL |
| `runtime/market_ticks.jsonl` | 실제 FA/FB 원문과 원천·수신 시각, 중복·역순·지연 |
| `runtime/completed_bars.jsonl` | 직접 집계한 확정 분봉; 수신 공백 보간 없음 |
| `runtime/engine.sqlite`, `runtime/fake_broker.json` | 가짜 주문·포지션·결정 복구; NH 계좌 내역 아님 |
| [results/release_build.json](results/release_build.json) | 검증한 소스의 SHA256; 시작 및 15:30 검사 |

## 과거 복원과 남은 차단 조건

과거 복원은 [history.py](history.py) 별도 프로세스로 실행했다. NH API 호출은 0회이며 기존 로컬 데이터만 분석한다. 2026년 CPI 10건 중 최근 3건의 ONS 원문부터 재확인했다. [우선 복원 결과](results/historical_priority_audit.json)에 실제 월물별 결측 시각을 남겼다. 10월 21일 발표는 6BZ26조차 필요한 60분 중 55분만 확보됐다. CME 페이지의 렌더링된 자료는 헤드라인 Actual 3.5%·Consensus 3.4%, 근원 Actual 2.8%·Consensus 2.7%를 보여 주지만, 원문 직접 요청은 403으로 차단됐다. 접근 제한을 우회하지 않았다. [별도 교차 확인](results/history_web_corroboration.json)은 당시 이용 가능 시각을 증명하는 불변 자료가 아니므로 OOS 입력으로 승인하지 않는다.

```powershell
python -m week05.live_cpi.history --dataset D:/PycharmProjects/nh-week05-macro-event/week05/runtime/dataset.json
```

이 복원 명령은 14:30 이후 작업을 중단한다. 라이브 수집기와 DB·로그·NH 세션을 공유하지 않는다. 수익성 검증을 위해서는 발표 전 예상치의 당시 버전, 최초 발표 버전, 거래 가능 월물과 완전한 이벤트 시세, 실제 수수료, 독립 OOS 표본이 더 필요하다. 한 번의 CPI 수집 성공이나 가짜 브로커 테스트 통과를 매매 승인으로 해석하지 않는다. **ORDER_GO는 계속 NO_GO이며 NH 주문 권한은 자동 활성화되지 않는다.**
