# 규칙 후보부터 주문까지 통합 실행

이 문서의 NH 주문 경로는 국내 모의용이다. 해외 두 레그 API 시험은 [해외 DEMO E2E 운영 안내](overseas/DEMO_E2E.md)의 별도 명령을 사용한다. 해외 전략 실행은 [전략 E2E 운영 안내](overseas/STRATEGY_E2E.md)를 따른다. 해외 스모크 성공을 Claude 기반 전략 성공으로 해석하지 않는다.

기본 실행 흐름은 **시세 → 규칙 후보 → 모델 판단 → 승인 → 최신 시세·비용·계좌 재검사 → 두 종목 주문 → 체결 확인·청산**이다. LLM을 사용하는 모드에서는 신규 진입에 해당 후보의 유효한 승인이 필요하며 거절·대기·오류·만료 응답으로 주문하지 않는다. 명시적으로 `--no-llm`을 선택하면 모델 검토를 생략하고 규칙 후보를 최신 시세·비용·계좌 조건으로 재검사한다.

## LLM 켜기와 끄기

```powershell
# 규칙 기반으로 NH 국내 모의계좌에 주문
python -X utf8 week04/run.py --demo-orders --use-app-token --no-llm

# LLM 검토를 사용하는 모의 주문(기본 동작)
python -X utf8 week04/run.py --demo-orders --use-app-token --llm

# 규칙 모드의 시장 설정 파일 유무만 확인: 외부 호출 없음
python -X utf8 week04/run.py --no-llm --check-config
```

`--no-llm`은 Claude 키 검사·모델 호출·뉴스 수집·LLM 작업자를 시작하지 않는다. `.env`의 Claude 설정을 지울 필요는 없다. NH 인증, 당일 베타 준비, 과거 분봉 공급, 실시간 시세, 주문 전 최신 호가·계좌·수량 검사는 유지한다. 규칙 후보를 가짜 LLM 승인으로 변환하지 않으며, 결과에 `llm_enabled: false`, `approval_required: false`, `model_provider: null`, `llm_calls: 0`을 기록한다.

두 모드 모두 동시에 한 페어만 보유하고, 수렴·손절·최대 보유 60분·15:30 청산 및 정상 청산 확인 후 자동 재진입 규칙을 유지한다. 모드 변경은 기존 프로세스를 종료하고 청산·복구 상태를 확인한 뒤 새 실행으로 적용한다. 실행별 기록은 두 모드 모두 `Opportunity Engine/results/approved_pipeline_demo_*`에 남고 기존 `watch` 명령으로 확인할 수 있다.

규칙 모드의 위험 기준은 시장 설정의 기존 퀀트 규칙이다. LLM 검토용 `--llm-evidence`·`--llm-risk-config`와 함께 사용할 수 없으며, LLM 경로에 지정하는 선택적 추가 한도 `WEEK04_MAX_POSITION_LOSS_KRW`·`WEEK04_MIN_REWARD_RISK`도 적용하지 않는다. 기본 수량·헤지 오차·총명목 한도·손절 검사는 유지하고 비용 조건은 아래 옵션으로 선택한다. 엔진 직접 실행에서는 `run --llm-provider none`이 같은 선택이다.

## 비용 대비 이익 조건 켜기와 끄기

```powershell
# LLM과 비용 조건을 모두 끈 모의 매매
python -X utf8 week04/run.py --demo-orders --use-app-token --no-llm --no-cost-filter

# 비용 조건을 다시 켠 규칙 기반 모의 매매
python -X utf8 week04/run.py --demo-orders --use-app-token --no-llm --cost-filter
```

이 옵션은 `목표 수렴 시 총이익 > 예상 왕복비용 × cost_buffer` 조건만 제어한다. 현재 배수는 1.5이며 후보 생성·주문 직전 재검사 모두 같은 선택을 적용한다. 두 옵션은 함께 사용할 수 없다. 생략하면 시장 설정의 `cost_filter_enabled`를 따르며 항목이 없으면 `true`다. 명령행 옵션은 해당 실행만 바꾸며 `.env`·시장 설정 파일을 덮어쓰지 않는다. 엔진의 `run` 명령에서도 같은 옵션을 지원한다.

비용 조건을 꺼도 수수료·호가 차이·슬리피지 및 목표 수렴 시 총이익·순이익을 계산한다. 목표 도달 확률을 반영한 기대수익은 아니며, 순이익이 음수인 후보도 허용할 수 있다. Z점수·수량·헤지 오차·총명목 한도·시세 유효성·계좌 검사·진입 마감·청산·재진입 규칙은 유지한다. LLM을 켜면 별도의 순이익·보상위험비 검사와 모델 판단으로 차단될 수 있다.

시작 시 `cost_filter_mode`를 출력하고, 결과 폴더의 `settings_used.json`·`summary.json`에 `cost_filter_enabled`를 기록한다. 비용을 평가한 후보·검사 기록의 `cost_filter_passed`는 필터 사용 여부와 관계없이 원래 비용 조건을 만족했는지를 뜻한다. 상태 전환은 기존 실행 종료와 청산·복구 상태 확인 후 새 실행에 적용한다.

## Claude로 시작

**NH 국내 모의 인증과 Claude API 키·모델 설정을 같은 `week04/.env`에 작성**한다. 기존 NH 인증과 `Opportunity Engine/config.local.json`이 준비된 환경에서는 NH 값을 유지하고 빠진 Claude 설정만 추가한다. 아래 값은 예시이므로 기존 `.env` 전체를 덮어쓰지 않는다.

```dotenv
NH_ENV=DEMO
NH_APP_KEY=발급받은_국내_모의_APP_KEY
NH_APP_SECRET=발급받은_국내_모의_APP_SECRET

WEEK04_LLM_PROVIDER=anthropic
ANTHROPIC_API_KEY=발급받은_CLAUDE_API_KEY
ANTHROPIC_MODEL=claude-sonnet-5-5
ANTHROPIC_EFFORT=low
ANTHROPIC_MAX_OUTPUT_TOKENS=4096
```

이미 NH 값과 모델 기본값이 있다면 `ANTHROPIC_API_KEY`만 채우면 된다. `ANTHROPIC_MAX_OUTPUT_TOKENS`는 응답 출력 상한이며 매번 사용하는 토큰 수가 아니다. 실제 키는 공유하지 않으며 빈 설정 틀은 [.env.example](.env.example)을 참고한다.

NH 접근 토큰은 `NH_APP_KEY`·`NH_APP_SECRET`으로 실행 시 자동 발급받는다. 직접 발급받은 토큰을 사용하려면 같은 파일에 `NH_ACCESS_TOKEN`을 지정한다. 이 값이 있으면 자동 발급보다 우선하며, 만료 시 직접 바꾸거나 해당 설정을 비워 자동 발급으로 돌아가야 한다. 파일 변경은 새 실행부터 적용된다.

프로젝트 루트 PowerShell에서 실행한다.

```powershell
python -X utf8 week04/run.py --check-config
python -X utf8 week04/run.py
```

`--check-config`는 키·시장 설정 파일의 **유무만** 확인하며 네트워크 호출은 0회다. 키의 인증 성공, 모델 사용 권한, NH 접속이나 뉴스 수집 성공을 확인하는 명령은 아니다.

NH 계좌 연결·조회만 검사하려면 다음 명령을 사용한다. 주문·취소·LLM 호출은 없다.

```powershell
python -X utf8 "week04/Opportunity Engine/run.py" check-account --config "week04/Opportunity Engine/config.local.json" --timeout 10
```

앱의 **모의 국내 → 토큰 다시 받기**로 저장한 토큰을 그대로 검사하려면 아래 명령을 사용한다. 현재 설정과 앱의 국내 모의 키·시크릿 일치 및 만료 시각을 확인하고 `~/NHFutures/config/tokens.json`의 국내 모의 토큰만 읽는다. 토큰 재발급·수동 복사·앱 파일이나 `.env` 변경 없이 검사한다. 통합 실행에서도 이 토큰을 쓰려면 실행할 때 `--use-app-token`을 지정한다.

```powershell
python -X utf8 "week04/Opportunity Engine/run.py" check-account --config "week04/Opportunity Engine/config.local.json" --timeout 10 --use-app-token
```

결과의 `authentication.source: app_cache`는 앱 토큰 사용을 뜻한다. `token_obtained`는 토큰 획득 여부이며 `authentication_succeeded`는 API의 정상 응답을 확인한 경우에만 참이다. `401`·`403` 거부 뒤에는 거짓으로 표시한다. 기본 자동 발급 경로도 토큰 유형·명시된 모의 범위·만료정보를 검증하고 `expires_at`·`expires_in` 중 더 이른 만료시각을 사용한다. 토큰 획득이나 만료정보만으로 서버에서 유효하다고 확인된 것은 아니다.
주문내역이 정상적으로 0건이면 검사에 실패하지 않으며 `order_history_count: 0`으로 표시한다. 잔고 조회 성공 뒤 주문내역 조회가 `401 / EGW023`으로 실패하면, 실패한 요청의 토큰을 그대로 사용해 잔고 첫 페이지만 한 번 대조하고 `auth_control`에 기록한다. 대조 조회가 성공해도 원래 실패 결과는 유지한다. 인증 헤더 준비 여부와 연속 요청의 토큰 동일 여부만 기록하며 인증값·오류 문구 원문은 저장하지 않는다. 헤더 기록은 클라이언트 요청 객체 관측이며 서버 수신 증거는 아니다. 메인 실행과 주문·취소에는 대조 재조회나 자동 재시도를 추가하지 않는다.

`week04/run.py`의 기본 실행은 23,400초(6시간 30분) 동안 **실제 시세·실제 Claude 판단·가상 주문**을 사용하는 `paper` 모드다. 모델 호출에는 API 비용이 발생할 수 있다. 후보가 없거나 사전 검사에서 차단되면 모델 호출·진입도 없다. 실행 시간을 바꾸려면 `--duration 120`처럼 지정한다. 짧게 지정하면 설정된 최대 보유시간 전이라도 실행 종료 시 포지션 청산을 시도한다. NH 계좌의 주문 가능 수량·잔고 대신 가상 계좌 값을 사용한다.

실제 NH 국내 **모의계좌** 주문까지 연결하려면 다음 명령을 사용한다.

```powershell
python -X utf8 week04/run.py --demo-orders
```

2026-11-10 앱에 저장된 국내 모의 토큰으로 잔고·주문내역·두 상품 양방향 주문가능수량·예수금의 조회 9건이 모두 성공했다. 주문내역 0건도 정상 응답이었다. 주문·체결·청산 검증은 별도다. 이 인증 경로로 통합 실행하려면 다음 명령을 사용한다.

```powershell
python -X utf8 week04/run.py --demo-orders --use-app-token
```

`--use-app-token`은 앱의 국내 모의 토큰을 읽어 일봉 베타 준비·과거 분봉·웹소켓·계좌·주문에 같은 인증 객체로 공유한다. 앱과 현재 설정의 키·시크릿 일치 및 만료를 검사하며, 오류 시 자체 토큰 발급으로 대체하지 않는다. 앱에서 토큰을 갱신하면 다음 토큰 조회부터 검증 후 반영한다. 파일이나 `.env`를 수정하거나 토큰 원문을 결과에 저장하지 않는다. 선택하지 않으면 기존 자동 발급 경로를 유지한다. 실제 시세·Claude와 가상 주문을 쓰려면 `python -X utf8 week04/run.py --use-app-token`으로 실행한다.

이 모드는 유효한 실제 모델 승인과 최신 시세·위험·계좌 재검사를 모두 통과해야 주문한다. 가짜 모델이나 잘못된 모델 응답을 자동 승인으로 대체하지 않는다. 실제 Claude API 응답은 확인했으며, 실제 삼성전자 뉴스·장중 시세를 사용한 NH 모의계좌 종단 매매는 아직 검증하지 않았다.

## LLM 사용 시 자동 준비와 범위

별도의 증거·위험 JSON 파일은 필수가 아니다.

| 항목 | 기본 동작과 범위 |
| --- | --- |
| 기업 자료 | 삼성전자 공식 한국어 뉴스룸 RSS의 최근 72시간 기사와 해당 원문을 수집한다. 시작 시 수집 후 60초마다 갱신하고, 후보 시점 이전 120초 이내에 수집한 스냅샷을 사용한다. |
| 자료 범위 | **DART 공시·전체 언론·전체 기업 사건을 자동 수집하는 것은 아니다.** 자료 없음과 수집 실패를 구분하며, 수집 실패·필수 근거 미확보·오래된 자료는 승인 근거로 대체하지 않는다. |
| 위험 정책 | 현재 시장 설정과 후보의 계약 수·현금 스프레드·목표·손절·호가·비용에서 생성한다. 임의의 추가 손실 한도나 최소 손익비를 만들지 않는다. 수수료는 추정치이며 계좌 실제 부과액 검증 완료로 표시하지 않는다. |
| 계약 수·명목 한도 | 미니코스피200 1계약 고정, 삼성전자 선물은 베타에 맞춘 정수 계약 수로 최대 30계약이다. 헤지 오차 5% 이내·양쪽 합산 총명목금액 1억원 이하를 모두 만족해야 진입한다. 총명목금액은 계좌 잔고나 증거금이 아니다. |
| 진입·청산 기준 | 신규 진입은 15:00 전, 설정된 최대 보유시간과 당일 15:30 중 먼저 오는 시각에 청산한다. 11/10 검증한 삼성 설정의 최대 보유는 1,800초(30분)다. 수렴 목표 Z 절댓값 0.5·손절 3.5는 유지한다. |
| 선택적 추가 한도 | `.env`의 `WEEK04_MAX_POSITION_LOSS_KRW`와 `WEEK04_MIN_REWARD_RISK`로 지정한다. 미입력 시 기존 퀀트 조건을 유지한다. 지정한 한도는 승인 직전과 각 진입 주문 직전에 최신 호가로 재검사한다. |
| 일봉 베타 | 이전 실행에 같은 거래일·두 종목·계약·기간의 검증된 고정 베타가 있으면 성공 원본 보고서와 재계산 결과를 대조해 재사용한다. 없으면 NH 일봉 재조회로 갱신하며 실패 시 중단한다. 현재 수량·위험 설정과 원본 설정은 유지하고 실행 폴더에 사용 설정·보고서·재사용 출처를 기록한다. REST 인증·계좌·주문 검증과는 별개다. |
| 월물 | 현재 2026년 11월물은 **11월 12일 만기 당일부터 차단**한다. 다음 월물로 자동 전환하지 않는다. |

외부에서 수집·검증한 자료나 기존 수동 위험 정책을 쓰려면 `--llm-evidence 경로`·`--llm-risk-config 경로`를 지정한다. 외부 파일 경로는 기존 스키마·출처·시각·검증 요건을 그대로 적용한다. 뉴스 자동 수집과 사건에 대한 LLM 분석은 별개다. 현재는 자료만 미리 수집하며, 사건 분석 모델을 후보 생성 전에 실행하지 않는다.

뉴스룸의 본문·발행일 추출 누락을 보완하되 제목·회사·날짜 검증은 유지한다. 필수 증거를 확보하지 못하면 진입하지 않는다.
공식 한국어 뉴스룸의 RSS와 기사 URL·정확한 제목·본문·HTML 발행일·명시 시각·JSON-LD 시각을 대조한다. RSS가 UTC, HTML이 +09:00으로 **같은 벽시각**을 선언해 정확히 9시간 차이가 나고 HTML 내부 시각이 모두 일치할 때만 HTML 시각을 `published_at`으로 사용한다. 검증된 시각도 현재보다 미래이면 사용하지 않는다. 일반 RSS에 9시간을 일괄 차감하지 않는다.

`first_seen_at`은 해당 증거 버전을 실제 확보한 시각이며 발행 시각 복구로 앞당기지 않는다. 발행 시각만 바뀐 경우도 새 증거 버전이다. 기존 버전은 보존하고 `max(published_at, first_seen_at) <= 판단 시각` 조건을 적용한다. 정상 기사는 보존하고 개별 오류 기사는 `QUARANTINED`로 기록한다. 소스 상태는 정상 `COMPLETE`, 기사 일부 오류 `PARTIAL`, 피드 자체 수집 실패 `FAILED`이다. **필수 소스의 PARTIAL/FAILED는 스냅샷 INCOMPLETE이고 신규 승인 불가**다. 정상 빈 피드는 수집 실패와 구별한다.

감사 원장에는 `live_document_verification`, `live_item_verified`, `live_item_quarantined`, `live_source_poll`, `live_evidence_snapshot`을 남긴다. `rss_timezone_collision_verified`, 원 RSS/HTML 시각, 증거 ID·버전·최초 확보 시각, `future_dated_items`, `quarantined_items`, `source_status`, `snapshot_coverage`를 확인한다. `future_dated_items`는 **원 RSS 기준** 개수여서 정상 복구된 기사도 포함한다. `discovery_ids`는 RSS 발견 식별자이며 검증된 `evidence_ids`와 다르다. API 키·요청 헤더·기사 전체 원문을 터미널에 출력하지 않는다. 원문 증빙은 로컬 감사 저장소에 보관하고 검토 없이 Git에 추가하지 않는다.

2026-11-10 수정 및 실측 결과: [RSS 검증 기록](RSS_FIX_VALIDATION_20261110.md). 계좌 인증 성공, 웹소켓 수신, Claude 응답, 최종 승인, 체결, 청산은 각각 별도로 확인해야 한다.

## RSS 회귀 검사 환경

Python **3.11 이상**을 사용한다. 기존 날짜 처리 코드의 `Z` 시간대 및 기본 ISO 날짜 해석은 Python 3.10과 다르다. 이번 전체 검사는 별도 Python 3.12 환경에서 수행했으며 엔진 날짜 계산을 변경하지 않았다.

```powershell
py -3.12 -m venv week04/.venv
& "week04/.venv/Scripts/python.exe" -m pip install -r "week04/Opportunity Engine/requirements.txt"
& "week04/.venv/Scripts/python.exe" -m pytest -q week04/tests "week04/Opportunity Engine/tests" --tb=short
```

후보를 기다리는 동안 수집기는 별도 스레드에서 60초마다 갱신한다. 후보 처리에서는 네트워크 재수집 없이 후보 시점 이전의 스냅샷을 선택한다. 120초 신선도·30초 후보 TTL·5초 호가 TTL·2초 레그 간 시차는 그대로다. 수집 실패를 이전 정상 스냅샷으로 숨기지 않는다. 두 단계 모델 응답이 느리면 TTL 또는 최신 호가 검증에서 여전히 차단될 수 있다.

## 웹소켓 연결만 검사

웹소켓 접속키·연결·세션 초기화·구독·실제 시세 수신만 검사하려면 다음 명령을 사용한다. 기본 10초 동안 연결을 한 번만 시도하고, 실패 시 재접속하지 않는다. LLM·기업 자료 수집·베타 준비·계좌 조회·주문은 실행하지 않는다.

```powershell
python -X utf8 "week04/Opportunity Engine/run.py" check-stream --config "week04/Opportunity Engine/config.local.json" --use-app-token
```

결과는 `Opportunity Engine/results/domestic_demo_stream_check_*/report.json`에 저장한다. `websocket_disconnect`에 실제 실패 단계·고정 사유·HTTP 상태·허용된 프로토콜 오류 코드를 보존하며, 종료 알림으로 덮어쓰지 않는다. `connection_verified`와 `subscriptions_verified`는 실제 시세를 받은 경우에만 참이다. `all_channels_received`는 두 종목의 체결·호가 네 채널을 모두 받은 경우에만 참이며, 짧은 검사에서 특정 채널의 거래가 없으면 거짓일 수 있다. 메인 실행도 실제 연결 실패를 `market_connection_lost`로 기록하고, 잘못된 시세 데이터의 `market_stream_invalid`와 구분한다.

## 외부 접속 없는 전체 흐름 확인

프로젝트 루트 PowerShell에서 실행한다. 실제 모델이나 NH 서버에 접속하지 않는다.

```powershell
python -X utf8 "week04/Opportunity Engine/run.py" run --mode rehearsal
```

같은 실행 코드에서 합성 시세로 후보를 만들고, 고정 승인 응답을 받아 최신 조건과 가상 계좌를 확인한 뒤 진입 2건·청산 2건을 수행한다. `success: true`, `execution.phase: CLOSED`, `execution.flat_verified: true`, `simulated_orders: 4`를 확인한다. `orders_sent: 0`, `llm_calls: 0`은 실제 외부 호출이 없다는 뜻이다. 가상 손익은 전략 성과가 아니다.

거절·대기 경로도 같은 명령으로 확인한다.

```powershell
python -X utf8 "week04/Opportunity Engine/run.py" run --mode rehearsal --mock-decision REJECT
python -X utf8 "week04/Opportunity Engine/run.py" run --mode rehearsal --mock-decision WAIT
```

이 두 경우 `simulated_orders: 0`이어야 한다.

## 실제 시세와 가상 모델·주문

DNS가 정상인 일반 PowerShell에서 실행한다. NH 시세 인증·조회는 수행하지만 계좌 주문과 외부 모델 호출은 없다.

```powershell
python -X utf8 "week04/Opportunity Engine/run.py" run --mode paper --llm-provider mock --config "week04/Opportunity Engine/config.local.json" --warmup --duration 120
```

가짜 모델은 후보마다 고정 승인 응답을 돌려준다. 실제 LLM 판단이 아니며, 신호가 생성되지 않으면 판단·가상 주문도 없다. 15:00 이후 신규 진입은 기존 규칙에 따라 차단한다. 날짜가 지난 일봉 베타는 실행 전 자동 갱신한다. `paper`의 주문 가능 수량·잔고는 가상 계좌 값이며 NH 계좌 조회 결과가 아니다.

## 기존 통합 명령

기존 `Opportunity Engine/run.py run` 명령도 계속 지원한다. 아래 명령은 `week04/run.py --demo-orders`와 같은 실행 경로를 사용한다. 증거·위험 파일 옵션을 생략하면 위 자동 준비를 적용한다.

```powershell
python -X utf8 "week04/Opportunity Engine/run.py" run --mode demo --llm-provider configured --demo-orders --config "week04/Opportunity Engine/config.local.json" --env-file "week04/.env" --warmup --duration 23400
```

이 명령은 후보가 생기면 설정된 실제 모델을 호출하고, 승인 및 재검사 통과 시 **NH 국내 모의계좌에 주문한다**. 가짜 모델은 이 모드에서 허용되지 않는다. 모델 설정이나 응답이 잘못되어도 자동 승인으로 대체하지 않는다. 실제 모델로 주문 없이 먼저 확인하려면 `--mode paper`를 사용하고 `--demo-orders`를 제거한다.

동시에 한 페어만 보유한다. 정상 청산 후 잔고·미체결이 없는 상태가 확인되면 60초 대기와 `|Z| ≤ 1` 재준비 조건을 거쳐 다음 후보를 기다린다. 재진입은 새 후보 → 새 LLM 승인 → 최신 시세·계좌 재검사 → 주문 순서를 매번 거친다. 신규 진입은 15:00 전이며 당일 15:30에 청산한다. 실행 시간 종료·Ctrl+C·시세 단절 시 신규 진입과 늦은 승인을 차단하고 확인된 포지션의 청산을 시도한다. 통합 거래 실행은 시세 단절 후 자동으로 신규 거래를 재개하지 않는다. 결과가 불명확하면 `recovery_required: true`로 남기고 재진입하지 않으며, 공유 거래 기록 `Opportunity Engine/results/domestic_demo_execution_state.jsonl`을 지워 우회하지 않는다. 별도 진단 명령인 `trade-demo --quant-only`는 기존처럼 한 실행에 진입 시도 최대 1회를 유지한다.

수신 지연 허용 범위(기본 2초) 안에서 유효한 호가의 도착 순서만 역전되면 해당 호가를 무시하고 최신 가격·호가 시각과 분봉 타이머를 유지한다. 오래된 호가·허용 범위 밖 미래 시각·잘못된 메시지·큰 역전은 계속 차단한다. 치명적인 스트림 오류나 판단·주문 작업자의 비정상 중단이 발생하면 이유를 출력하고 실행을 종료한다. 거래 경로가 중단된 채 시세 수신만 계속하지 않는다.

## 터미널 진행·오류 표시

통합 실행은 규칙 후보·LLM 요청과 승인/거절·후보 만료·진입 차단·주문 접수·체결 확인·청산·복구 필요 상태를 터미널에 즉시 표시한다. 계좌·주문 오류에는 API 이름·HTTP 상태·허용된 오류 코드와 요청 전송 여부를 표시하며, 인증값·응답 원문은 출력하지 않는다. 주문 접수 응답과 체결 확인은 구분한다. 일반 시세와 성공한 반복 계좌 조회는 화면에 반복하지 않는다. 같은 내용은 실행 폴더 `events.jsonl`과 거래 상태 기록에도 남고, 터미널 출력 실패 때문에 체결 관리를 중단하지 않는다. 실행 중 파일만 고쳐도 이미 실행 중인 프로세스에는 반영되지 않으므로 새 실행부터 적용된다.

## 실행 로그 감시와 LLM 응답 검증

실행 중인 프로그램을 재시작하지 않고 거래 관련 로그만 보려면 별도 PowerShell에서 다음 명령을 사용한다. 가장 최근 NH 모의 통합 실행의 `events.jsonl`을 읽으며 정상 호가·거래량 갱신은 숨긴다. 기존 기록을 먼저 표시한 뒤 새 기록을 기다리며, Ctrl+C는 로그 감시만 종료한다. API·LLM·주문 호출과 파일 변경은 없다. 특정 실행은 `watch --input "실행폴더/events.jsonl"`, 현재 기록만 확인할 때는 `watch --once`를 사용한다.

```powershell
python -X utf8 "week04/Opportunity Engine/run.py" watch
```

LLM 검토 오류는 응답 검증 실패·후보 만료·퀀트 재검사 차단·기타 처리 장애로 구분해 표시한다. 입력과 같은 초인 응답 시각에서 마이크로초만 생략된 경우 원래 입력 시각을 복원한다. 인용 위치는 지정한 검증 문서에서 인용문이 정확히 한 번 존재할 때만 코드로 재계산한다. 보정 내역은 감사 기록에 남기고 기존 시각·원문·식별자·판단 검증을 다시 수행한다. 다른 시각·없는/모호한 인용·미검증 자료는 이 보정으로 승인하지 않는다. 후보 유효시간과 매매·위험 규칙은 유지한다.

## 모델 교체 규격

`opportunity/decision_providers.py`의 제공자 연결부가 아래 인터페이스를 따른다.

```python
provider.review(request: dict) -> dict
provider.synthetic: bool
provider.model_version: str
provider.llm_calls: int  # 선택. 미측정 제공자는 요약에서 null
provider.close()
```

| 입력 필드 | 의미 |
| --- | --- |
| `schema_version` | 정수 `1` |
| `candidate_id`, `candidate_fingerprint` | 후보 ID와 원본 내용의 SHA-256 식별값 |
| `candidate` | 방향·계약 수·베타·Z점수·위험 계획·생성 시세를 포함한 원 후보 |
| `history` | 후보 시점까지의 시세 기록 |
| `requested_at`, `expires_at` | 요청 시각·후보 만료 시각 |

| 출력 필드 | 의미 |
| --- | --- |
| `schema_version` | 정수 `1` |
| `candidate_id`, `candidate_fingerprint` | 요청과 같아야 함 |
| `decision_id` | 중복 처리 방지용 판단 ID |
| `decision` | `ENTER` 승인 / `REJECT` 거절 / `WAIT` 대기 |
| `reason` | 판단 이유 |
| `valid_until` | 승인 유효기간. 원 후보의 만료 시각을 연장할 수 없음 |
| `model_version` | 설정된 제공자와 일치하는 모델 식별자 |
| `evidence` | `source`, `published_at`, `collected_at`를 가진 근거 목록. 승인에는 근거 필수 |

응답은 주문 수량·방향·손절 조건을 변경하지 않는다. 후보 ID·내용·모델·유효기간·근거 시각이 맞지 않으면 차단한다. 가상 응답 여부는 모델 출력이 아닌 제공자 설정에서 결정한다. 제공자 내부 구현을 교체해도 이 규격과 실행 경로는 유지할 수 있지만, 모델별 지연·응답 형식·판단 품질은 별도로 검증해야 한다.

친구의 검토 코드는 `ConfiguredDecisionProvider`에서 재사용한다. 후보가 생긴 뒤 사건 분석(Stage A)과 거래 후보 검토(Stage B)를 순서대로 실행하고, 승인·거절 정책을 공통 응답 형식으로 변환한다. 두 단계를 모두 실행하면 모델 호출은 2회, 사건 분석 캐시를 사용하면 1회, 사전 차단이면 0회다. 청산 판단에는 모델을 호출하지 않는다.

별도 판단 작업자가 호출하므로 모델 대기 중에도 웹소켓 수신이 계속된다. 두 단계 검토와 응답 처리는 **후보 생성부터 30초의 유효시간을 공유**하고, 각 모델 호출에는 남은 시간을 전달한다. 호가의 5초 신선도 기준은 별도로 적용하고, 승인·주문 시점의 최신 호가를 다시 확인한다. 지연·오류·만료 시 진입하지 않는다. `llm_calls`는 모델 호출 시도 수이고 `decision_flow.provider_calls`는 후보 검토 요청 수다.

## 결과 기록

모델 API 전송·자료 수집 코드는 `week04/llm_decision/`, 공용 위험 검토 지원 코드는 `week04/riskcollector/`에 있다. 기존 루트의 LLM 실행 기록은 `week04/data/`로 옮겼다. `data/`는 실행·감사 기록이며 실행 코드나 인증 설정 위치가 아니다. 엔진의 실행별 결과는 계속 `week04/Opportunity Engine/results/`에 저장한다.

LLM 사용 시 실행별 결과 폴더의 `candidates.jsonl` → `llm_decisions.jsonl` → `reviewed_candidates.jsonl` → `execution.jsonl`(가상) 또는 공유 거래 기록(모의계좌)에서 같은 후보 ID를 추적한다. 규칙 모드는 LLM 기록을 생성하지 않고 후보에서 거래 기록으로 이어진다. `summary.json`에는 LLM 사용 여부, 모드, 승인 필수 여부, 실제·가상 주문 수, 모델 호출 수, 종료·복구 상태가 남는다. `llm_usage`의 토큰 수·`estimated_cost_usd`는 사용량과 추정 비용이며 실제 청구액 확정값이 아니다. LLM 사용 시 `llm_context`에는 자료 수집 범위·상태와 위험 정책의 출처가 남는다.

## 테스트 데이터와 개인정보

`week04/tests/`와 `week04/Opportunity Engine/tests/`에 등장하는 계좌번호·연락처(전화번호·이메일) 형태의 값은 **개인정보 마스킹과 정보 유출 방지 동작을 검사하기 위해 만든 가짜 테스트 데이터**다. 실제 계좌번호나 개인 연락처를 사용한 값이 아니다. 주민등록번호·API 키 형태의 테스트 값도 같은 목적으로 만든 가짜 데이터다.

실제 NH·Claude API 키와 토큰은 `week04/.env`에 입력하며, 해당 파일은 Git 추적에서 제외한다. 실제 인증정보는 테스트 코드나 공유 문서에 작성하지 않는다.

## 확인한 범위

오프라인 통합 리허설에서 후보 승인·가상 진입·가상 청산을 확인했다. 기존 합성 실행 기록은 `Opportunity Engine/results/approved_pipeline_final_20261109/summary.json`에 있다.

2026-11-09에는 **합성 NAVER 자료를 입력해 Sonnet 5.5 실제 API 응답 2회**를 확인했다.

| 항목 | 결과 |
| --- | --- |
| 응답 시간 | 사건 분석 6.65초 + 후보 검토 7.05초 = 13.70초 |
| 토큰 | 입력 8,923개·출력 1,122개 |
| 토큰 기준 추정 비용 | 0.029066달러. 확정 청구액은 아님 |
| 모델 판단 | `FOLLOW_QUANT` |
| 적용·주문 | 오래된 호가 검사에서 차단되어 승인 적용 0건·주문 0건 |

실제 모델 API 연결·응답은 확인했지만, 합성 NAVER 입력의 판단을 삼성전자 실시간 판단 성능으로 해석하지 않는다. **실제 삼성전자 뉴스와 장중 시세를 사용한 주문·체결·청산의 전체 검증은 남아 있다.**
