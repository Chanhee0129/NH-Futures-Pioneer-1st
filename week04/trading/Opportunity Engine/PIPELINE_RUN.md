# 규칙 후보부터 주문까지 통합 실행

## 고정 5거래일 기준으로 어제 하루 분석

오늘 실시간 비교와 별개로, 완료된 과거 거래일의 분봉을 한 번에 재생해 고정 5거래일 기준의 가격 신호를 분석할 수 있다. 아래 예시는 **2026-11-10 평가**, **11/3·4·5·6·9 기준**이다. 60봉 기준은 계산하지 않으며 `--watch`도 사용하지 않는다. 실행 중인 분석 터미널의 반복 관측은 `Ctrl+C`로 종료하고 아래 명령을 차례로 실행한다.

```powershell
python -X utf8 -m week04.validation.collect_five_day_bars --use-app-token --evaluation-date 2026-11-10
python -X utf8 -m week04.validation.analyze_fixed_five_day --evaluation-date 2026-11-10 --allow-partial
```

첫 명령은 이전 5거래일과 평가일, 총 6개 거래일의 두 종목 1분봉을 수집한다. 실제 수집 시각과 평가일을 분리해 기록한다. 두 번째 명령은 해당 평가일·월물의 최신 수집 폴더와 이미 저장된 일봉 원자료를 자동 선택한다. 직접 고르려면 `--data "수집 폴더" --daily-report "원 일봉 보고서 JSON"`을 사용한다.

베타는 평가일 이전의 직전 21개 거래일 종가에서 20개 일별 수익률로 다시 계산한다. 예시에서는 **11/9까지**만 사용하며, 오늘 계산된 베타 값을 그대로 복사하지 않는다. 나중에 수집한 과거 가격으로 재구성한 회고 분석이므로 과거 그 시점의 모델·정보 가용성을 검증한 것으로 취급하지 않는다.

기준 5거래일의 베타·정규화 기준가격·평균·표준편차를 고정하고, 평가일의 완료 봉마다 Z점수를 계산한다. 종가만으로 한 번에 한 포지션·수렴·손절·최대 보유시간·진입 마감·마감 청산·재진입 조건을 적용한다. 가격 공백이나 마지막까지 청산을 관측하지 못한 사건은 검열로 표시하며, 실제 LLM 승인·호가·수량·계좌·체결·손익은 재현하지 않는다.

`--allow-partial`은 중복 페이지 등으로 부분 수집된 자료를 잠정 연구에만 허용한다. 5거래일 중 하루라도 없거나 평가일 자료·유효한 과거 일봉이 부족하면 분석을 중단한다. 원본 수집 자료와 현재 매매 설정은 수정하지 않는다. 분석 자체는 외부 API·LLM·주문을 호출하지 않고 결과 폴더를 출력한 뒤 종료한다.

## 체결된 포지션의 청산 관리 재개

2026-11-12 11:36:23 삼성전자 17계약 매수·미니코스피200 1계약 매도 체결 뒤 계좌 조회 `HTTP 429 / EGW020`으로 중단된 사례에 적용한다. 기존 포지션이 남은 경우 일반 매매 명령 대신 아래 복구 명령을 사용한다. 실행 중인 기존 프로세스에 코드 수정이 자동 반영되지는 않는다.

```powershell
# 저장된 복구 대상만 확인: 파일 읽기, 네트워크 호출 없음
python -X utf8 week04/run.py --resume-position --check-config

# 현재 계좌를 대조한 뒤 기존 포지션의 청산 관리만 재개
python -X utf8 week04/run.py --resume-position --demo-orders --use-app-token
```

원본 `approved_pipeline_demo_*` 폴더는 자동 선택하며 `--resume-source "원본 실행 폴더"`로 지정할 수 있다. 신규 진입·LLM 호출·과거 분봉 수집은 하지 않는다. 원래 고정 목표·손절과 `opened_at`을 복원하므로 위 사례의 최대 보유 기한은 **12:36:23** 그대로이며 재시작 시각부터 60분을 다시 세지 않는다. 현재 조회한 두 진입 주문 ID·체결·포지션이 일치한 뒤 `execution_resume_verified`, `resume_verified: true`를 남긴다. 이미 수동 청산했거나 종목·수량이 다르거나 외부 미체결이 있으면 신규 주문 없이 거부한다. 확정된 두 진입 주문의 전량 체결만 지원하며, 부분 체결·취소 진행·주문 결과 불명 상태는 이 명령의 복구 대상이 아니다. **공유 거래 상태 파일을 삭제해 우회하지 않는다.**

계좌 조회의 429는 재시도 가능한 조회 오류로 처리한다. 브로커 요청 시작 간격은 기본 1초, 모의계좌 조회 주기는 기본 5초이며, 429 후에는 2~30초 지수 대기와 서버의 `Retry-After`를 적용한다. 이는 현재 운용 기본값이며 NH의 공식 초당 요청 한도를 뜻하지 않는다. 조회가 제한된 동안 거래 단계·보유 상태를 유지하고 시세에 따른 청산 사유를 기억한다. 조회가 회복되면 새 잔고·주문 정합성을 확인한 뒤 청산을 진행한다. **주문·취소 요청은 자동 재전송하지 않는다.**

## 12월물 60봉 운용과 병행 분석

현재 로컬 설정은 삼성전자 `A116C000`·미니코스피200 `A056C000`, 계약월 `2026-12`, 만기 `2026-12-10`이다. Z 기준은 이전 완료 1분봉 60개, 최대 보유 60분을 유지한다. `daily_beta_window: 20`은 일별 수익률 베타의 기간이며 Z 기준과 별개다. 시작 시 같은 12월물의 직전 완료 거래일까지 일봉으로 베타를 계산하고 검증된 당일 캐시만 재사용한다. 준비 실패 시 11월물 베타나 장중 회귀로 대체하지 않고 중단한다.

일봉 API의 조회 종료일은 **실행 당일**로 요청하고, 응답에서 **당일·미래 일봉을 제외**한다. 종료일을 전일로 요청한 실제 응답에서 전일 자료가 빠진 사례를 반영한 방식이다. 이것은 미완성 당일 종가를 베타에 사용하는 변경이 아니다. `daily_calibration_report.json`의 `requested_end_date`는 요청 상한, `daily_sample_before_date`는 계산에 포함하지 않는 첫 날짜다. 직전 완료 거래일 자료가 여전히 없으면 `missing_latest_completed_session`으로 중단하며, 오래된 일봉을 임의 허용하지 않는다.

12월물 웹소켓 기록이 처음이라면 먼저 아래 조회를 실행한다. 주문·LLM 호출 없이 실제 완료 분봉을 저장하며, 기존 11월물 기록은 대조에 쓰지 않는다.

```powershell
python -X utf8 "week04/trading/Opportunity Engine/run.py" live --config "week04/trading/Opportunity Engine/config.local.json" --use-app-token --duration 240
```

첫 번째 터미널에서 운용한다. LLM 검토는 켜고 후보 생성의 `목표 수렴 시 총이익 > 예상 왕복비용 × 1.5` 필터를 끈다. 기본 자동 위험 정책(`native_quant`)의 LLM 검토 전 추정 순이익 양수·최소 보상위험비·추정 손실 양수 조건도 끄고 손익 추정치는 기록만 한다. 계약·수량·시세와 명시한 `WEEK04_MAX_POSITION_LOSS_KRW` 한도는 유지한다. 별도 `--llm-risk-config`의 손익·보상위험비 정책은 검토 전에 적용한다. 유효한 LLM 승인이 나면 전략 조건을 다시 검사하지 않고 주문기로 전달한다.

```powershell
python -X utf8 week04/run.py --demo-orders --use-app-token --llm --no-cost-filter
```

`daily_calibration_ready`와 `warmup_report.json`의 `reference_bars >= 3`, `history_loaded: true`를 확인한다. 실제 공통 완료 봉이 부족하면 과거 분봉을 공급하지 못하고 웹소켓에서 60봉이 쌓이기를 기다릴 수 있다.

두 번째 터미널에서는 **이전 5거래일치 1분봉**과 현재까지의 오늘 분봉을 수집한다. 일봉 5개를 받는 명령이 아니다. 같은 앱 캐시 토큰을 사용하며 새 토큰을 발급하지 않는다. 분봉 요청은 최소 2초 간격, 날짜·종목별 최대 3페이지이고 인증·호출 제한 오류는 재시도하지 않는다. 운용 준비가 끝난 후 실행한다.

```powershell
python -X utf8 -m week04.validation.collect_five_day_bars --use-app-token --include-today
```

자료는 `week04/results/five_day_bars_*/`에 저장한다. `partial`이면 자료를 보존하지만 5거래일 분석의 준비 완료로 취급하지 않는다. 분봉 시각·거래량 의미와 하루 전체 제공 범위는 별도 검증 대상이며 운용 초기 자료로 자동 공급하지 않는다.

국내 분봉 API가 같은 페이지를 반복해 `partial`이 된 경우, 이전 5거래일 모두에 공통 유효 분봉이 있고 최소 표본을 충족하면 저장 자료로 **잠정 연구 분석**을 할 수 있다. 아래처럼 명시적으로 `--allow-partial`을 추가한다. 이 선택은 수집 완료 판정을 바꾸지 않고 원본도 수정하지 않는다. 분석 결과에는 부분 수집·미확인 페이지 범위·누락 봉 경고를 남긴다. 계약·해시·거래일·미래 봉·베타 검증은 그대로 적용하며 실패 자료나 날짜가 빠진 표본은 허용하지 않는다.

```powershell
python -X utf8 -m week04.validation.analyze_trading_windows --allow-partial --watch
```

수집 후 같은 두 번째 터미널에서 분석한다. 당일 최신 동일 월물의 실행·수집 폴더를 찾아 60초마다 다시 읽는다. 직접 지정하려면 `--data "수집 폴더" --run "운용 결과 폴더"`를 추가한다.

```powershell
python -X utf8 -m week04.validation.analyze_trading_windows --watch
```

분석은 **현재 60봉 기준**과 **이전 5거래일 전체 표본을 고정한 기준**을 같은 오늘 관측 구간에서 비교한다. 현재 운용 설정은 변경하지 않는다. 운용 실행의 검증된 20일 베타와 동일한 기준가격을 두 비교에 공통 적용하고 현재 봉을 평균·표준편차에서 제외한다. 실시간 관측이 있으면 그 관측을 우선하며 REST와 섞어 누락을 메우지 않는다. 수집 시각 의미가 검증되지 않아 비교 결과는 잠정적이다.

`entry_band_bars`는 Z 진입 구간에 든 봉 수, `price_only_entries`는 한 번에 한 포지션·청산·재준비 조건을 반영한 **종가 기준 가격 사건 수**다. 실제 LLM 승인·호가·정수 헤지·계좌 검사·체결을 통과한 거래 횟수나 오늘 남은 시간의 예측이 아니다. 관측이 늘면 결과를 갱신하며 자료 공백·종료까지 청산을 확인하지 못한 사건은 검열로 표시한다. 실제 운용 후보·모델 요청·보고된 주문 수는 별도로 기록한다. 분석 자체는 API·LLM·주문을 호출하지 않으며 결과는 `week04/results/window_analysis_*/report.json`에 저장한다. 분석만 종료하려면 두 번째 터미널에서 `Ctrl+C`를 누른다.

이 문서의 NH 주문 경로는 국내 모의용이다. 해외 두 레그 API 시험은 [해외 DEMO E2E 운영 안내](../../overseas/DEMO_E2E.md)의 별도 명령을 사용한다. 해외 전략 실행은 [전략 E2E 운영 안내](../../overseas/STRATEGY_E2E.md)를 따른다. 해외 스모크 성공을 Claude 기반 전략 성공으로 해석하지 않는다.

기본 실행 흐름은 **시세 → 규칙 후보 → 모델 판단 → 승인 → 두 종목 주문 → 체결 확인·청산**이다. 통합 LLM 모드는 승인을 최종 진입 판단으로 사용한다. 승인 뒤 Z점수 범위·추정 손익·비용·추가 위험 정책·호가 잔량·시차·나이를 재검사해 주문을 막지 않는다. 응답의 후보·결정 ID와 유효기간, 중복 승인 소비, 동시 한 페어, 중지·시세 단절, 계좌의 기존 포지션·미체결·주문 가능 수량 및 브로커 응답 처리는 유지한다. 거절·대기·오류·만료 응답으로 주문하지 않는다. `--no-llm`은 모델 검토를 생략하고 기존 최신 시세·비용·계좌 조건으로 재검사한다.

시작 시 `approval_execution_mode`의 **`approval_is_final: true`, `market_rechecks_after_approval: false`**를 출력하며 `summary.json`에도 `approval_is_final`을 남긴다. 후보 생성 전 60봉 Z 규칙과 검토 전 위험 검증은 유지한다. 승인이 확정된 뒤 계좌 조회와 각 레그 주문에서는 후보 TTL을 반복 적용하지 않는다. 청산 기준은 그대로이므로, 승인 후 손절선 밖에서 진입하면 체결 직후 손절 청산될 수 있다.

**진입 Z 신호는 완료 분봉의 `2 ≤ |Z| < 3.5`로만 판정한다.** 호가·정수 헤지 기준 Z는 기록만 하며, 이 값이 진입 구간을 벗어났다는 이유로 후보를 다시 차단하지 않는다. 시작 출력·결과 요약에 `entry_signal_basis: completed_bar`, `executable_z_filter_enabled: false`를 남긴다.

재시작은 같은 거래일의 정상 초기 적재 기록과 이후 실제 웹소켓 완료 봉을 먼저 재사용한다. 과거 봉을 재사용하는 동안에는 REST 과거 조회·재대조를 하지 않고, 베타는 현재 실행 설정을 따른다. 사용할 기록이 없으면 기존 REST 초기 공급으로 진행한다. 시작 로그의 `history_ready`, `history_loaded: true`, `source: same_session_verified_cache`가 재사용 성공을 뜻한다. `history_waiting`은 초기 공급이 실패해 실시간 분봉을 모으는 상태이므로 진입 준비 완료로 해석하지 않는다.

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

`--no-cost-filter`는 후보 생성의 `목표 수렴 시 총이익 > 예상 왕복비용 × cost_buffer` 조건을 해제한다. 현재 배수는 1.5이며 규칙 모드의 주문 전 재검사에도 같은 선택을 적용한다. 기본 자동 위험 정책(`native_quant`)에서는 LLM 검토 전 추정 순이익 양수·최소 보상위험비 검사도 해제한다. 통합 LLM 모드는 승인 뒤 비용·전략 조건을 재검사하지 않는다. `--cost-filter`는 사전 비용 조건을 다시 켠다. 별도 `--llm-risk-config`의 검토 전 손익·보상위험비 검사는 이 옵션으로 해제하지 않는다. 두 옵션은 함께 사용할 수 없다. 생략하면 시장 설정의 `cost_filter_enabled`를 따르며 항목이 없으면 `true`다. 명령행 옵션은 해당 실행만 바꾸며 `.env`·시장 설정 파일을 덮어쓰지 않는다. 엔진의 `run` 명령에서도 같은 옵션을 지원한다.

비용 조건을 꺼도 수수료·호가 차이·슬리피지 및 목표·손절 도달을 가정한 손익은 후보에 계산해 기록한다. 기본 자동 위험 정책에서는 추정 순이익·손실의 부호나 보상위험비로 후보를 다시 거르지 않으며, 명시한 최대 손실 한도만 유지한다. 수동 위험 정책과 비용 조건을 켠 경로는 기존 사전 손익 검사를 유지한다. 완료 분봉 Z점수·수량·계약·헤지 오차·총명목 한도·시세 유효성과 실제 목표·손절 청산은 그대로다. 통합 LLM 모드는 승인 뒤 전략 재평가를 하지 않고, 규칙 모드는 호가·계좌·비용 재검사를 유지한다.

시작 시 `cost_filter_mode`를 출력하고, 결과 폴더의 `settings_used.json`·`summary.json`에 `cost_filter_enabled`를 기록한다. 비용을 평가한 후보·검사 기록의 `cost_filter_passed`는 필터 사용 여부와 관계없이 원래 비용 조건을 만족했는지를 뜻한다. 상태 전환은 기존 실행 종료와 청산·복구 상태 확인 후 새 실행에 적용한다. 실행 중인 프로세스에는 재시작 전까지 이번 수정이 적용되지 않는다.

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

이미 NH 값과 모델 기본값이 있다면 `ANTHROPIC_API_KEY`만 채우면 된다. `ANTHROPIC_MAX_OUTPUT_TOKENS`는 응답 출력 상한이며 매번 사용하는 토큰 수가 아니다. 실제 키는 공유하지 않으며 빈 설정 틀은 [.env.example](../../.env.example)을 참고한다.

NH 접근 토큰은 `NH_APP_KEY`·`NH_APP_SECRET`으로 실행 시 자동 발급받는다. 직접 발급받은 토큰을 사용하려면 같은 파일에 `NH_ACCESS_TOKEN`을 지정한다. 이 값이 있으면 자동 발급보다 우선하며, 만료 시 직접 바꾸거나 해당 설정을 비워 자동 발급으로 돌아가야 한다. 파일 변경은 새 실행부터 적용된다.

프로젝트 루트 PowerShell에서 실행한다.

```powershell
python -X utf8 week04/run.py --check-config
python -X utf8 week04/run.py
```

`--check-config`는 키·시장 설정 파일의 **유무만** 확인하며 네트워크 호출은 0회다. 키의 인증 성공, 모델 사용 권한, NH 접속이나 뉴스 수집 성공을 확인하는 명령은 아니다.

삼성 뉴스룸의 실제 RSS·기사 본문만 검사하려면 다음 명령을 사용한다. `.env`를 읽지 않고 NH·Claude·주문을 호출하지 않는다. 기본 한 회 검사이며, 아래 명령은 회차마다 최대 30초 수집하고 각 회차 사이에 60초 대기하며 세 번 검사한다.

```powershell
python -X utf8 -m week04.validation.check_newsroom --cycles 3 --interval 60
```

`week04/results/news_check_*/report.json`에서 회차별 완전성, 본문 검증 수, 시간대 복구 수, 격리 수와 사유를 확인한다. 모든 회차의 완전성이 `COMPLETE`이고 검증된 본문이 있을 때만 성공 종료한다. 정상 RSS에 최근 관련 기사가 없는 경우는 수집 실패와 구분하지만 본문 검증 성공으로 표시하지 않는다. 이 검사 결과만으로 후보 판단·실제 주문 성공을 확인한 것은 아니다.

NH 계좌 연결·조회만 검사하려면 다음 명령을 사용한다. 주문·취소·LLM 호출은 없다.

```powershell
python -X utf8 "week04/trading/Opportunity Engine/run.py" check-account --config "week04/trading/Opportunity Engine/config.local.json" --timeout 10
```

앱의 **모의 국내 → 토큰 다시 받기**로 저장한 토큰을 그대로 검사하려면 아래 명령을 사용한다. 현재 설정과 앱의 국내 모의 키·시크릿 일치 및 만료 시각을 확인하고 `~/NHFutures/config/tokens.json`의 국내 모의 토큰만 읽는다. 토큰 재발급·수동 복사·앱 파일이나 `.env` 변경 없이 검사한다. 통합 실행에서도 이 토큰을 쓰려면 실행할 때 `--use-app-token`을 지정한다.

```powershell
python -X utf8 "week04/trading/Opportunity Engine/run.py" check-account --config "week04/trading/Opportunity Engine/config.local.json" --timeout 10 --use-app-token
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

이 모드는 유효한 실제 모델 승인을 받으면 계좌·주문 실행 단계로 직접 전달한다. 가짜 모델이나 잘못된 모델 응답을 자동 승인으로 대체하지 않는다. 실제 Claude API 응답은 확인했으며, 실제 삼성전자 뉴스·장중 시세를 사용한 NH 모의계좌 종단 매매는 아직 검증하지 않았다.

## LLM 사용 시 자동 준비와 범위

별도의 증거·위험 JSON 파일은 필수가 아니다.

| 항목 | 기본 동작과 범위 |
| --- | --- |
| 기업 자료 | 삼성전자 공식 한국어 뉴스룸 RSS의 최근 72시간 기사와 해당 원문을 수집한다. 시작 시 수집 후 60초마다 갱신하고, 후보 시점 이전 120초 이내에 수집한 스냅샷을 사용한다. |
| 자료 범위 | **DART 공시·전체 언론·전체 기업 사건을 자동 수집하는 것은 아니다.** 자료 없음과 수집 실패를 구분하며, 수집 실패·필수 근거 미확보·오래된 자료는 승인 근거로 대체하지 않는다. |
| 위험 정책 | 현재 시장 설정과 후보의 계약 수·현금 스프레드·목표·손절·호가·비용에서 생성한다. 임의의 추가 손실 한도나 최소 손익비를 만들지 않는다. 수수료는 추정치이며 계좌 실제 부과액 검증 완료로 표시하지 않는다. |
| 계약 수·명목 한도 | 미니코스피200 1계약 고정, 삼성전자 선물은 베타에 맞춘 정수 계약 수로 최대 30계약이다. 후보 생성 시 헤지 오차 5% 이내·양쪽 합산 총명목금액 1억원 이하를 만족해야 한다. 총명목금액은 계좌 잔고나 증거금이 아니다. |
| 진입·청산 기준 | 신규 진입은 15:00 전, 설정된 최대 보유시간과 당일 15:30 중 먼저 오는 시각에 청산한다. 11/10 검증한 삼성 설정의 최대 보유는 1,800초(30분)다. 수렴 목표 Z 절댓값 0.5·손절 3.5는 유지한다. |
| 선택적 추가 한도 | `.env`의 `WEEK04_MAX_POSITION_LOSS_KRW`와 `WEEK04_MIN_REWARD_RISK`로 지정한다. 미입력 시 임의 한도를 추가하지 않는다. 통합 LLM 모드에서는 검토 전에 적용하고 승인 뒤에는 재검사하지 않는다. |
| 일봉 베타 | 이전 실행에 같은 거래일·두 종목·계약·기간의 검증된 고정 베타가 있으면 성공 원본 보고서와 재계산 결과를 대조해 재사용한다. 없으면 NH 일봉 재조회로 갱신하며 실패 시 중단한다. 현재 수량·위험 설정과 원본 설정은 유지하고 실행 폴더에 사용 설정·보고서·재사용 출처를 기록한다. REST 인증·계좌·주문 검증과는 별개다. |
| 월물 | 현재 2026년 11월물은 **11월 12일 만기 당일부터 차단**한다. 다음 월물로 자동 전환하지 않는다. |

외부에서 수집·검증한 자료나 기존 수동 위험 정책을 쓰려면 `--llm-evidence 경로`·`--llm-risk-config 경로`를 지정한다. 외부 파일 경로는 기존 스키마·출처·시각·검증 요건을 그대로 적용한다. 뉴스 자동 수집과 사건에 대한 LLM 분석은 별개다. 현재는 자료만 미리 수집하며, 사건 분석 모델을 후보 생성 전에 실행하지 않는다.

뉴스룸의 본문·발행일 추출 누락을 보완하되 제목·회사·날짜 검증은 유지한다. 필수 증거를 확보하지 못하면 진입하지 않는다.
공식 한국어 뉴스룸의 RSS와 기사 URL·정확한 제목·본문·HTML 발행일·명시 시각·JSON-LD 시각을 대조한다. RSS가 UTC, HTML이 +09:00으로 **같은 벽시각**을 선언해 정확히 9시간 차이가 나고 HTML 내부 시각이 모두 일치할 때만 HTML 시각을 `published_at`으로 사용한다. 검증된 시각도 현재보다 미래이면 사용하지 않는다. 일반 RSS에 9시간을 일괄 차감하지 않는다.

`first_seen_at`은 해당 증거 버전을 실제 확보한 시각이며 발행 시각 복구로 앞당기지 않는다. 발행 시각만 바뀐 경우도 새 증거 버전이다. 기존 버전은 보존하고 `max(published_at, first_seen_at) <= 판단 시각` 조건을 적용한다. 정상 기사는 보존하고 개별 오류 기사는 `QUARANTINED`로 기록한다. 소스 상태는 정상 `COMPLETE`, 기사 일부 오류 `PARTIAL`, 피드 자체 수집 실패 `FAILED`이다. **필수 소스의 PARTIAL/FAILED는 스냅샷 INCOMPLETE이고 신규 승인 불가**다. 정상 빈 피드는 수집 실패와 구별한다.

감사 원장에는 `live_document_verification`, `live_item_verified`, `live_item_quarantined`, `live_source_poll`, `live_evidence_snapshot`을 남긴다. `rss_timezone_collision_verified`, 원 RSS/HTML 시각, 증거 ID·버전·최초 확보 시각, `future_dated_items`, `quarantined_items`, `source_status`, `snapshot_coverage`를 확인한다. `future_dated_items`는 **원 RSS 기준** 개수여서 정상 복구된 기사도 포함한다. `discovery_ids`는 RSS 발견 식별자이며 검증된 `evidence_ids`와 다르다. API 키·요청 헤더·기사 전체 원문을 터미널에 출력하지 않는다. 원문 증빙은 로컬 감사 저장소에 보관하고 검토 없이 Git에 추가하지 않는다.

2026-11-10 수정 및 실측 결과: [RSS 검증 기록](../../reports/RSS_FIX_VALIDATION_20261110.md). 계좌 인증 성공, 웹소켓 수신, Claude 응답, 최종 승인, 체결, 청산은 각각 별도로 확인해야 한다.

## RSS 회귀 검사 환경

Python **3.11 이상**을 사용한다. 기존 날짜 처리 코드의 `Z` 시간대 및 기본 ISO 날짜 해석은 Python 3.10과 다르다. 이번 전체 검사는 별도 Python 3.12 환경에서 수행했으며 엔진 날짜 계산을 변경하지 않았다.

```powershell
py -3.12 -m venv week04/.venv
& "week04/.venv/Scripts/python.exe" -m pip install -r "week04/trading/Opportunity Engine/requirements.txt"
& "week04/.venv/Scripts/python.exe" -m pytest -q week04/tests "week04/trading/Opportunity Engine/tests" --tb=short
```

후보를 기다리는 동안 수집기는 별도 스레드에서 60초마다 갱신한다. 후보 처리에서는 네트워크 재수집 없이 후보 시점 이전의 스냅샷을 선택한다. 120초 신선도·30초 후보 TTL·5초 호가 TTL·2초 레그 간 시차는 그대로다. 수집 실패를 이전 정상 스냅샷으로 숨기지 않는다. 두 단계 모델 응답이 느리면 TTL 또는 최신 호가 검증에서 여전히 차단될 수 있다.

## 웹소켓 연결만 검사

웹소켓 접속키·연결·세션 초기화·구독·실제 시세 수신만 검사하려면 다음 명령을 사용한다. 기본 10초 동안 연결을 한 번만 시도하고, 실패 시 재접속하지 않는다. LLM·기업 자료 수집·베타 준비·계좌 조회·주문은 실행하지 않는다.

```powershell
python -X utf8 "week04/trading/Opportunity Engine/run.py" check-stream --config "week04/trading/Opportunity Engine/config.local.json" --use-app-token
```

결과는 `Opportunity Engine/results/domestic_demo_stream_check_*/report.json`에 저장한다. `websocket_disconnect`에 실제 실패 단계·고정 사유·HTTP 상태·허용된 프로토콜 오류 코드를 보존하며, 종료 알림으로 덮어쓰지 않는다. `connection_verified`와 `subscriptions_verified`는 실제 시세를 받은 경우에만 참이다. `all_channels_received`는 두 종목의 체결·호가 네 채널을 모두 받은 경우에만 참이며, 짧은 검사에서 특정 채널의 거래가 없으면 거짓일 수 있다. 메인 실행도 실제 연결 실패를 `market_connection_lost`로 기록하고, 잘못된 시세 데이터의 `market_stream_invalid`와 구분한다.

## 외부 접속 없는 전체 흐름 확인

프로젝트 루트 PowerShell에서 실행한다. 실제 모델이나 NH 서버에 접속하지 않는다.

```powershell
python -X utf8 "week04/trading/Opportunity Engine/run.py" run --mode rehearsal
```

같은 실행 코드에서 합성 시세로 후보를 만들고, 고정 승인 응답을 받아 가상 계좌·주문 실행 단계로 전달한 뒤 진입 2건·청산 2건을 수행한다. `success: true`, `execution.phase: CLOSED`, `execution.flat_verified: true`, `simulated_orders: 4`를 확인한다. `orders_sent: 0`, `llm_calls: 0`은 실제 외부 호출이 없다는 뜻이다. 가상 손익은 전략 성과가 아니다.

거절·대기 경로도 같은 명령으로 확인한다.

```powershell
python -X utf8 "week04/trading/Opportunity Engine/run.py" run --mode rehearsal --mock-decision REJECT
python -X utf8 "week04/trading/Opportunity Engine/run.py" run --mode rehearsal --mock-decision WAIT
```

이 두 경우 `simulated_orders: 0`이어야 한다.

## 실제 시세와 가상 모델·주문

DNS가 정상인 일반 PowerShell에서 실행한다. NH 시세 인증·조회는 수행하지만 계좌 주문과 외부 모델 호출은 없다.

```powershell
python -X utf8 "week04/trading/Opportunity Engine/run.py" run --mode paper --llm-provider mock --config "week04/trading/Opportunity Engine/config.local.json" --warmup --duration 120
```

가짜 모델은 후보마다 고정 승인 응답을 돌려준다. 실제 LLM 판단이 아니며, 신호가 생성되지 않으면 판단·가상 주문도 없다. 15:00 이후 신규 진입은 기존 규칙에 따라 차단한다. 날짜가 지난 일봉 베타는 실행 전 자동 갱신한다. `paper`의 주문 가능 수량·잔고는 가상 계좌 값이며 NH 계좌 조회 결과가 아니다.

## 기존 통합 명령

기존 `Opportunity Engine/run.py run` 명령도 계속 지원한다. 아래 명령은 `week04/run.py --demo-orders`와 같은 실행 경로를 사용한다. 증거·위험 파일 옵션을 생략하면 위 자동 준비를 적용한다.

```powershell
python -X utf8 "week04/trading/Opportunity Engine/run.py" run --mode demo --llm-provider configured --demo-orders --config "week04/trading/Opportunity Engine/config.local.json" --env-file "week04/.env" --warmup --duration 23400
```

이 명령은 후보가 생기면 설정된 실제 모델을 호출하고, 유효한 승인이 나면 계좌·주문 실행 단계를 거쳐 **NH 국내 모의계좌에 주문한다**. 승인 뒤 전략 조건으로 재차 차단하지 않는다. 가짜 모델은 이 모드에서 허용되지 않는다. 모델 설정이나 응답이 잘못되어도 자동 승인으로 대체하지 않는다. 실제 모델로 주문 없이 먼저 확인하려면 `--mode paper`를 사용하고 `--demo-orders`를 제거한다.

동시에 한 페어만 보유한다. 정상 청산 후 잔고·미체결이 없는 상태가 확인되면 60초 대기와 `|Z| ≤ 1` 재준비 조건을 거쳐 다음 후보를 기다린다. 재진입은 새 후보 → 새 LLM 승인 → 계좌·주문 실행 순서를 매번 거친다. 신규 후보는 15:00 전이며 당일 15:30에 청산한다. 실행 시간 종료·Ctrl+C·시세 단절 시 신규 진입과 늦은 승인을 차단하고 확인된 포지션의 청산을 시도한다. 통합 거래 실행은 시세 단절 후 자동으로 신규 거래를 재개하지 않는다. 결과가 불명확하면 `recovery_required: true`로 남기고 재진입하지 않으며, 공유 거래 기록 `Opportunity Engine/results/domestic_demo_execution_state.jsonl`을 지워 우회하지 않는다. 별도 진단 명령인 `trade-demo --quant-only`는 기존처럼 한 실행에 진입 시도 최대 1회를 유지한다.

수신 지연 허용 범위(기본 2초) 안에서 유효한 호가의 도착 순서만 역전되면 해당 호가를 무시하고 최신 가격·호가 시각과 분봉 타이머를 유지한다. 오래된 호가·허용 범위 밖 미래 시각·잘못된 메시지·큰 역전은 계속 차단한다. 치명적인 스트림 오류나 판단·주문 작업자의 비정상 중단이 발생하면 이유를 출력하고 실행을 종료한다. 거래 경로가 중단된 채 시세 수신만 계속하지 않는다.

## 터미널 진행·오류 표시

통합 실행은 규칙 후보·LLM 요청과 승인/거절·후보 만료·진입 차단·주문 접수·체결 확인·청산·복구 필요 상태를 터미널에 즉시 표시한다. 계좌·주문 오류에는 API 이름·HTTP 상태·허용된 오류 코드와 요청 전송 여부를 표시하며, 인증값·응답 원문은 출력하지 않는다. 주문 접수 응답과 체결 확인은 구분한다. 일반 시세와 성공한 반복 계좌 조회는 화면에 반복하지 않는다. 같은 내용은 실행 폴더 `events.jsonl`과 거래 상태 기록에도 남고, 터미널 출력 실패 때문에 체결 관리를 중단하지 않는다. 실행 중 파일만 고쳐도 이미 실행 중인 프로세스에는 반영되지 않으므로 새 실행부터 적용된다.

## 실행 로그 감시와 LLM 응답 검증

실행 중인 프로그램을 재시작하지 않고 거래 관련 로그만 보려면 별도 PowerShell에서 다음 명령을 사용한다. 가장 최근 NH 모의 통합 실행의 `events.jsonl`을 읽으며 정상 호가·거래량 갱신은 숨긴다. 기존 기록을 먼저 표시한 뒤 새 기록을 기다리며, Ctrl+C는 로그 감시만 종료한다. API·LLM·주문 호출과 파일 변경은 없다. 특정 실행은 `watch --input "실행폴더/events.jsonl"`, 현재 기록만 확인할 때는 `watch --once`를 사용한다.

```powershell
python -X utf8 "week04/trading/Opportunity Engine/run.py" watch
```

LLM 검토 오류는 응답 검증 실패·후보 만료·검토 전 퀀트 차단·기타 처리 장애로 구분해 표시한다. 입력과 같은 초인 응답 시각에서 마이크로초만 생략된 경우 원래 입력 시각을 복원한다. 인용 위치는 지정한 검증 문서에서 인용문이 정확히 한 번 존재할 때만 코드로 재계산한다. 보정 내역은 감사 기록에 남기고 기존 시각·원문·식별자·판단 검증을 다시 수행한다. 다른 시각·없는/모호한 인용·미검증 자료는 이 보정으로 승인하지 않는다. 후보 유효시간은 LLM 응답 적용까지 검사한다.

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

별도 판단 작업자가 호출하므로 모델 대기 중에도 웹소켓 수신이 계속된다. 두 단계 검토와 응답 처리는 **후보 생성부터 30초의 유효시간을 공유**하고, 각 모델 호출에는 남은 시간을 전달한다. 후보 생성·검토 전의 호가 신선도 기준은 유지하지만, 통합 LLM 모드는 승인 뒤 최신 호가의 Z·비용·나이·시차로 재차 차단하지 않는다. 승인 확정 뒤 계좌 조회·각 레그 주문에는 후보 TTL을 반복 적용하지 않는다. 오류·만료 응답은 승인으로 처리하지 않는다. `llm_calls`는 모델 호출 시도 수이고 `decision_flow.provider_calls`는 후보 검토 요청 수다.

## 결과 기록

모델 API 전송·자료 수집 코드는 `week04/trading/llm_decision/`, 공용 위험 검토 지원 코드는 `week04/trading/riskcollector/`에 있다. 기존 루트의 LLM 실행 기록은 `week04/data/`로 옮겼다. `data/`는 실행·감사 기록이며 실행 코드나 인증 설정 위치가 아니다. 엔진의 실행별 결과는 계속 `week04/trading/Opportunity Engine/results/`에 저장한다.

LLM 사용 시 실행별 결과 폴더의 `candidates.jsonl` → `llm_decisions.jsonl` → `reviewed_candidates.jsonl` → `execution.jsonl`(가상) 또는 공유 거래 기록(모의계좌)에서 같은 후보 ID를 추적한다. 규칙 모드는 LLM 기록을 생성하지 않고 후보에서 거래 기록으로 이어진다. `summary.json`에는 LLM 사용 여부, 모드, 승인 필수 여부, `approval_is_final`, 실제·가상 주문 수, 모델 호출 수, 종료·복구 상태가 남는다. `llm_usage`의 토큰 수·`estimated_cost_usd`는 사용량과 추정 비용이며 실제 청구액 확정값이 아니다. LLM 사용 시 `llm_context`에는 자료 수집 범위·상태와 검토 전 위험 정책의 출처가 남는다.

## 테스트 데이터와 개인정보

`week04/tests/`와 `week04/trading/Opportunity Engine/tests/`에 등장하는 계좌번호·연락처(전화번호·이메일) 형태의 값은 **개인정보 마스킹과 정보 유출 방지 동작을 검사하기 위해 만든 가짜 테스트 데이터**다. 실제 계좌번호나 개인 연락처를 사용한 값이 아니다. 주민등록번호·API 키 형태의 테스트 값도 같은 목적으로 만든 가짜 데이터다.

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
