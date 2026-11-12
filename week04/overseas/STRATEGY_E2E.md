# M2K/MYM 전략 E2E 운영

`strategy_run`은 기존 `OpportunityEngine → DecisionCoordinator → OverseasDecisionProvider → PairExecution`을 연결한다. 기본은 Paper다. 스모크의 고정 방향 주문을 전략 후보로 바꾸거나 합성 후보를 NH에 전송하지 않는다. 실제 검증 결과는 [11월 10일 보고서](../reports/OVERSEAS_STRATEGY_E2E_20261110.md)에 기록한다.

## 구현 경계

| 모듈 | 역할 |
| --- | --- |
| `market_data.py`, `stream.py` | FA의 명시적 한국 시각/시카고 시각과 REST 완료 분봉을 대조한다. FA/FB/O1은 독립 async task로 수신한다. |
| `qualification.py` | 마스터로 M2K/MYM 설정을 구성하고 기존 Quant 알고리즘을 시간순으로 재현한다. 종가 연구는 주문 자격이 아니다. |
| `quote_replay.py` | 실제 수집 당시의 완료 봉·양쪽 호가·first_seen·비용 자료를 사용하는 실행가격 Replay. 실체결을 주장하지 않는다. |
| `strategy_events.py` | 공식 일정과 발표문을 구분하고 사건별 필수 증거 상태를 결정한다. |
| `provider.py` | 기존 H1/H2/H3, 정확 인용 검증, 결정 정책을 Russell/Dow 맥락으로 재사용한다. |
| `strategy_execution.py` | 승인 후보를 기존 해외 실행기로 넘기며 별도 작업 스레드에서 주문·감시·청산한다. |
| `strategy_recover.py` | 미종결 STRATEGY 원장 재시작 복구. 취소·청산만 허용한다. |
| `strategy_rehearsal.py` | 네트워크 없는 합성 후보→Mock 두 단계→ENTER→기존 주문 상태기계 리허설. |

기존 `Opportunity Engine/` 소스, 테스트, 국내 주문·청산 및 `week04/run.py`는 변경하지 않았다. 기존 overseas 스모크의 기본 동작도 유지한다. `SmokeRisk.final_entry_check`만 확장점으로 추가하여 전략의 마지막 Quant/증거/비용 재검사가 계좌 조회 뒤에 실행되도록 했다.

## 시간과 시장 데이터

NH REST `occurs1_ref_dt + occurs1_exch_tm`은 필드명만으로 timezone을 확정할 수 없다. `stream`의 실제 캡처로 다음 조건을 만족해야 `VERIFIED_START_KST`를 부여한다.

- 상품마다 6개 이상 REST 조회, 3개 이상 분 경계, 변화하던 현재 봉 2개 이상이 종료 후 반복 조회에서 안정화.
- FA `ko_trd_dt/ko_exec_tm`과 Chicago `ref_dt/exch_tm`이 동일 순간을 나타냄. FA 가격이 해당 REST 분봉 고저 범위 안에 있음.
- 미래 label 및 완료 봉 개정 없음. 캡처에서 근거 시각과 수집 시각 보존.

이는 관측한 NH DEMO 1분봉에 한정된 실측 근거이며, API 문서에 명시된 timezone이라고 표현하지 않는다. 검증 자료는 수집 이후 24시간 이내에만 live 경로에 사용할 수 있다. REST가 거래 없는 최근 분을 생략해 마지막 label이 늦더라도 시각 해석 실패로 단정하지 않는다. 별도의 봉 신선도 검사로 오래된 가격을 차단한다.

완료 판정은 `bar_end + 2초 <= received_at`. 두 레그가 동일 완료 분봉이어야 한다. 결측·거래량 0 봉을 채우지 않으며 중복은 동일 내용만 허용한다. 달라진 완료 봉, 미래 봉, 음수/비정수 거래량, 잘못된 tick·OHLC는 거부한다. FA/FB raw와 정규화 결과는 로컬 Git 제외 원장에 보존한다.

CME 세션 날짜는 `America/Chicago` 17시 경계로 계산한다. DST는 IANA tzdata를 사용하며 16~17시 정비 및 15:15~15:30 휴장을 제외한다. 이번 운영 범위는 KST **08:15~23:20**, 신규 진입 **22:20 이전**이다. NH 상품 응답 `08:00 ~ 07:00`과 별도로 제한한 유인 운영 시간이다. 미국 DST 또는 NH 상품 시간이 바뀌어 응답이 다르면 진입을 차단한다. 휴일·특별 세션 상시 운용은 미검증이다.

## Quant와 OOS

- 원래 엔진의 완료 1분봉 수익률 OLS beta(60개)를 사용한다. 이전 스모크의 일별 beta 0.903749를 신호 beta로 사용하지 않는다.
- 신호 Z는 모델 beta, 실행 Z는 정수 수량이 만든 effective beta와 매수/매도 호가를 사용한다. baseline은 현재 봉을 제외한 과거 60개이며 모델/기준 가격을 고정해 계산한다.
- 방향은 양의 괴리에서 M2K 매도/MYM 매수, 음의 괴리에서 반대다. 수량은 기존 정수 배분기로 결정하고 과거 2:1을 고정하지 않는다.
- entry `2 <= abs(Z) < 3.5`, target `0.5`, stop `3.5`, rearm `1`, cooldown `60초`, max hold `3600초`, TTL `30초`, quote `5초`, quote skew `2초`, hedge error `5%`, gross `1억원`을 유지한다. 기존 비용 버퍼 `1.5`, 체결별 slippage `1틱`을 유지한다.
- USD 명목 한도는 계좌 기준환율로 환산한다. 직전 거래 시각의 환율이 달라져 설정과 1원 이상 불일치하면 재설정하도록 차단한다. 실제 FX 거래 호가라는 뜻은 아니다.
- 공개 NH 온라인 E-micro 요율은 계약·편도당 2 USD로 확인되었다. 비용은 수량별 왕복 요율+호가 spread+설정 slippage로 재계산한다. 이는 공개 요율 추정이며 현재 계좌의 미래 적용 수수료 확정이 아니다. 실제 체결 후 계좌 수수료·결제손익 대사를 별도로 요구한다.
- 전략 최종 gate는 예상 stop 손실 150 USD 이하도 요구한다. 급변·미체결 시 실손실의 절대 상한을 보장한다는 뜻은 아니다.

사전에 정한 최소 검증 표본은 **5세션/1,000개 OOS 관측/30개 완료된 비중첩 실행가격 에피소드**다. 과거 호가·최초 가용 시각·비용이 없으면 `DATA_INSUFFICIENT`. 30개 이후에도 비용 차감 평균의 `평균 - 2×표준오차`가 양수여야 한다. 이는 배포 허용을 위한 보수적 표본 기준이며 수익 보장이나 검증된 예측 확률이 아니다. 종가 연구의 목표 선행률은 실체결 성공률이 아니다. 미완료·결측·호가 공백 에피소드는 검열하며 독립 완료 거래로 세지 않는다.

현재 NH 과거 분봉만으로는 과거의 실제 bid/ask와 first_seen을 복원할 수 없다. `quote_replay`를 위한 실제 시점별 자료 축적이 필요하다. 과거 sizing에는 각 기록 시점에 확인한 계좌 기준환율을 사용하며 당시 환율이 없으면 `HISTORICAL_FX_UNVERIFIED`로 차단한다. 오늘 환율을 여러 날의 과거 거래에 소급 적용하지 않는다. 보고서 상태나 hash를 수동 변경해 주문을 허용하지 않는다. native config hash와 보고서 내용·시각을 재검증한다.

## 이벤트와 Claude

필수 범위는 FRED 공식 일정의 CPI/PPI/고용/GDP/PCE/신규실업/소매판매와 Fed 일정·보도자료·연설이다. 모든 미국 뉴스나 구성종목을 완전 수집하는 서비스는 아니다.

FRED 일정은 발표 예정 시각만 입증한다. FRED 값의 공개 시각이나 BLS 발표문을 대신하지 않는다. BLS 403은 그대로 `SOURCE_UNAVAILABLE`로 기록한다. 검증된 일정상 미래 발표라면 `SCHEDULED`, 해당 가족에 오늘 발표가 없으면 `NO_RELEVANT_RELEASE`, 이미 발표 예정 시각을 지났는데 검증한 원문이 없으면 `RELEASED_MISSING`이다. 후자는 snapshot `INCOMPLETE`로 진입을 막는다. 일정 조회 자체가 실패하면 정상적인 사건 부재로 취급하지 않는다.

뉴스와 일정은 실제 first_seen을 보존하고 의미 있는 내용 변경만 버전업한다. snapshot은 수집 완료 후 원자적으로 게시하며 freshness **120초**를 유지한다. 일정상의 예정 시각을 넘은 cached `SCHEDULED` snapshot은 사용하지 않는다. GDP/PCE 등 due 원문용 전용 수집기가 없는 사건도 자동 승인하지 않고 `RELEASED_MISSING`으로 남긴다.

Stage A는 방향·후보·가격을 숨긴 H1/H2/H3 검토, Stage B는 실제 후보와 MarketCard 검토다. `claude-sonnet-5-5`를 기존 승인된 로컬 환경 파일로 설정한다. 키 값은 인자·출력·Git에 쓰지 않는다. 일반적 불확실성은 VETO가 아니며 강한 관련 반대 근거는 VETO, 실제 필수 증거 미확보는 PENDING, API/스키마 장애는 별도 시스템 실패다. OOS·정량·증거 gate를 통과한 자연 후보만 실제 모델에 제출한다.

## 실행

저장소 루트, Python 3.12, 아래 `$py`는 설치한 가상환경 Python 경로다. 출력 디렉터리는 매번 새 이름을 사용한다. `requirements.txt`는 기존 엔진 의존성과 `tzdata`를 포함한다.

```powershell
$py = 'week04/.venv/Scripts/python.exe'
& $py -m pip install -r week04/overseas/requirements.txt
$env:NH_ENV = 'DEMO'

# 읽기 전용: 최신 상품, 계좌, 환율, 분봉 및 일봉
& $py -X utf8 -m week04.overseas.catalog --out week04/data/overseas_validation/discovery_new

# REST + FA/FB/O1 실제 관측 후 시각 검증; 주문 없음
& $py -X utf8 -m week04.overseas.stream --out week04/data/overseas_validation/clock_new --duration 200
& $py -X utf8 -m week04.overseas.market_data calibrate --capture week04/data/overseas_validation/clock_new/capture.jsonl --out week04/data/overseas_validation/clock_new/clock.json

# 현재 시점에 입수한 과거 종가 연구. 실행 자격으로 사용 불가
& $py -X utf8 -m week04.overseas.market_data history --out week04/data/overseas_validation/history_new
& $py -X utf8 -m week04.overseas.qualification --history week04/data/overseas_validation/history_new --discovery week04/data/overseas_validation/discovery_new/discovery.json --clock week04/data/overseas_validation/clock_new/clock.json --out week04/data/overseas_validation/oos_price.json

# 실제 자료로 관측. OOS 부족 상태에서도 Z와 탈락 사유를 기록한다
& $py -X utf8 -m week04.overseas.strategy_run --discovery week04/data/overseas_validation/discovery_new/discovery.json --bar-clock week04/data/overseas_validation/clock_new/clock.json --qualification week04/data/overseas_validation/oos_price.json --llm-env path/to/approved-local.env --duration 300

# 여러 세션 동안 수집한 실제 observations 원장으로 OOS; 봉/호가를 생성하지 않는다
& $py -X utf8 -m week04.overseas.quote_replay --observations path/to/session1/observations.jsonl path/to/session2/observations.jsonl --discovery week04/data/overseas_validation/discovery_new/discovery.json --out week04/data/overseas_validation/oos_quotes.json

# 명시적인 전략 DEMO 옵션. 모든 gate가 PASS인 자연 후보만 주문 가능
& $py -X utf8 -m week04.overseas.strategy_run --discovery week04/data/overseas_validation/discovery_new/discovery.json --bar-clock week04/data/overseas_validation/clock_new/clock.json --qualification week04/data/overseas_validation/oos_quotes.json --llm-env path/to/approved-local.env --duration 7200 --demo-strategy-orders

# STRATEGY 미종결 원장 복구: 신규 진입 불가, 취소/잔량 청산만 허용
& $py -X utf8 -m week04.overseas.strategy_recover --discovery week04/data/overseas_validation/discovery_new/discovery.json --demo-close-only

# 오프라인 Mock 리허설 및 전체 회귀
& $py -X utf8 -m week04.overseas.strategy_rehearsal --out week04/data/overseas_validation/rehearsal_new
& $py -X utf8 -m pytest -q week04/tests 'week04/trading/Opportunity Engine/tests' --tb=short
```

`ANTHROPIC_API_KEY`, `WEEK04_LLM_PROVIDER=anthropic`, `ANTHROPIC_MODEL=claude-sonnet-5-5` 설정을 승인된 `.env`에서 읽는다. NH 인증은 기존 `~/NHFutures/config/config.yaml`의 `paper.overseas`만 사용하며 서버와 주문 URL은 DEMO로 고정한다. REAL 환경 및 endpoint 교체는 차단된다. `--demo-strategy-orders` 없는 실행은 NH 주문 포트를 생성하지 않는다.

## 주문·종료·원장

LLM은 bounded queue(1)와 single worker, 주문은 별도 실행 스레드에서 처리한다. `accept_decision()`은 원래 owner loop에서 실제 응답 수신 시각으로 호출한다. 계좌·주문 가능 수량 조회 후 최종 호가로 TTL·증거 변경·Quant·비용·명목·헤지·손실을 재검사한다. 원래 candidate ID와 방향·수량·모델·위험 계획을 바꿀 수 없다.

O1은 체결 주장의 보조 근거이며 REST와 대조한다. 중복은 제거하고 다른 계좌 활동, 누락·불일치·재접속은 신규 진입 중지/복구 사유다. 체결 수량은 REST로 확인하며 1레그만 체결되면 기존 취소 확인→잔량 청산 정책을 사용한다. 재전송 금지, 최대 요청 12회, bounded 청산 round를 유지한다.

포지션은 native frozen cash-spread target/stop, max hold, 운영 마감으로 청산한다. LLM·뉴스 실패가 청산을 막지 않는다. 진입은 최초 가격 10틱 제한, 청산은 갱신된 실제 호가의 1틱 지정가와 정확한 보유·청산 가능 수량으로 제한한다. 1시간 보유 뒤 최초 진입가격 제한 때문에 청산을 막는 것을 피하기 위한 전략 전용 차이다. 원래 스모크의 가격 제한은 그대로다.

실행 시간 종료 시 신규 판단부터 중단하고 실행 스레드가 청산/대사 또는 durable `RECOVERY_REQUIRED`를 남길 때까지 WS를 유지한다. 운영 종료에 따른 조기 종료는 Quant 목표/손절 성공으로 인증하지 않는다. 오랜 장애·휴장·미체결에서 자동 청산을 보장하지 않는다. 미종결 상태를 삭제하면 안 된다.

로컬 실행별 `strategy-.../`에 `events`, `observations`, `alignment`, `candidates`, `candidate_audit`, `llm_decisions`, `reviewed_candidates`, `execution`, `blocked_reasons`, `stream`, `summary`를 기록한다. 후보가 없으면 해당 원장은 생성되지 않을 수 있다. LLM 감사에는 호출 지연/토큰과 Stage A/B 시간을 기록하고, 실행 원장은 request/ack/fill/close/reconciliation을 같은 candidate ID로 연결한다. 실제 계좌 상태는 기존 공유 디렉터리의 계좌별 lock과 execution journal을 사용한다. Paper 원장은 run 디렉터리 안에 분리한다.

전략 성공은 실제 Claude 승인, OOS, 실제 두 레그 체결, Quant 청산 사유, O1/REST 체결 일치, 계좌/손익 대사를 모두 확인해야 한다. 복구 청산이나 과거 API 스모크 성공만으로 인증하지 않는다.
