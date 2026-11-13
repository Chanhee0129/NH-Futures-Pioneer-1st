# 삼성전자 Opportunity Engine 실행 안내

**현재 운용(2026-11-11):** 삼성전자·미니코스피200 모두 12월물로 변경했다. 60봉 Z·최대 보유 60분을 유지하고 LLM은 켜며 기본 자동 위험 정책의 비용·수익성 필터를 끈다. 최초 웹소켓 참조 수집과 5거래일 분봉 병행 분석은 [통합 실행 안내](PIPELINE_RUN.md#12월물-60봉-운용과-병행-분석)를 따른다.

**비용 조건 선택:** `--no-cost-filter`는 후보 생성의 목표 수렴 이익이 예상 왕복비용의 1.5배를 초과해야 하는 조건을 해제한다. 기본 자동 위험 정책(`native_quant`)의 LLM 검토 전 추정 순이익 양수·최소 보상위험비·추정 손실 양수 조건도 끄고 손익 추정치는 기록만 한다. 명시한 `WEEK04_MAX_POSITION_LOSS_KRW` 한도와 실제 목표·손절 청산은 유지한다. 수동 위험 정책과 비용 조건을 켠 경로에서는 기존 사전 손익 검사를 적용한다. 통합 LLM 모드는 승인 뒤 Z·손익·비용·추가 위험 정책·호가 잔량·나이·시차로 재차 차단하지 않는다. 규칙 모드는 주문 전 호가·계좌·비용 재검사를 유지한다. 배포 설정 틀은 켜짐이며 현재 로컬 설정은 꺼짐이다. 적용 상태는 시작 출력과 `summary.json`의 `cost_filter_enabled`·`approval_is_final: true`로 확인한다. 실행 중인 프로세스는 `Ctrl+C`로 정상 종료하고 종료·복구 상태를 확인한 뒤 다시 실행해야 수정이 적용된다.

**승인이 최종 판단:** 유효한 LLM `ENTER`는 계좌·주문 실행 단계로 직접 전달한다. 승인 정합성·중복 소비, 동시 한 페어, 중지·시세 단절, 기존 계좌 포지션·미체결·주문 가능 수량 및 두 레그 체결·복구는 유지한다. 후보 생성 전 60봉 Z 규칙과 LLM 응답의 30초 유효시간은 유지하지만, 승인 확정 뒤 각 레그 주문 때 후보 TTL을 다시 적용하지 않는다. 기존 청산선은 그대로여서 손절선 밖에서 승인 진입하면 곧바로 손절 청산될 수 있다.

**규칙 기반 실행:** `python -X utf8 week04/run.py --demo-orders --use-app-token --no-llm`으로 뉴스 수집·LLM 검토 없이 실행한다. 기존 가격·계좌 검사, 청산, 정상 청산 후 자동 재진입을 유지한다. `--no-llm` 대신 `--llm`을 사용하면 기존 Claude 검토 경로로 돌아간다. 전환은 기존 실행 종료와 청산·복구 상태 확인 후 새 실행에 적용한다.

2026-11-10의 검증 상태와 다음 세션 명령은 [2차 준비 보고서](../../reports/PHASE2_READINESS_20261110.md)를 확인한다. 해당 검증 환경에서는 자동 발급 DEMO 계좌 조회가 성공했고 앱 기본 저장 토큰은 만료 상태였다. 일봉은 11/06까지만 반환돼 11/10 베타 준비가 차단됐다. 이 기록은 현재 사용자 환경의 인증·일봉 상태를 뜻하지 않는다. 실행 시 두 레그 모두 직전 완료 거래일 종가를 요구하며, 수집 성공과 최신성을 구분한다. 해당 검증 당시 최대 보유시간은 1,800초였고, 현재 로컬 운용 설정은 **3,600초(60분)**다. NH 실제 모의주문·체결·청산의 전체 검증은 남아 있다.

삼성전자 주식선물–미니코스피200 선물 한 페어를 먼저 운용한다. SK하이닉스는 이후 확장 대상이다. **시세·계산·Claude 승인·계좌 조회·두 레그 주문·체결 추적·부분 체결 복구·포지션 감시·자동 청산**을 구현했다. 현재 실행은 [통합 실행 안내](PIPELINE_RUN.md)를 따른다. `week04/.env`의 Claude 키를 채운 뒤 `python -X utf8 week04/run.py`를 쓰며, NH 모의 주문에는 `--demo-orders`를 추가한다. 실제 서버 종단 검증은 사용자 PowerShell에서 진행한다. 아래 기존 `live`와 `trade-demo --quant-only` 명령도 유지한다.

## 현재 운용 설정과 베타 준비

앱의 **모의 국내 → 토큰 다시 받기**로 저장한 토큰을 쓰려면 `python -X utf8 week04/run.py --demo-orders --use-app-token`으로 실행한다. 키·시크릿 일치 및 만료 검증 후 같은 인증 객체를 베타·분봉·웹소켓·계좌·주문에 공유한다. 2026-11-10 계좌 조회 9건은 성공했으며, 실제 주문·체결·청산은 별도 검증한다. 토큰 수동 복사나 `.env` 수정은 필요하지 않다.

| 항목 | 적용 내용 |
| --- | --- |
| 주식선물 | 삼성전자 2026-12, `A116C000`, 승수 10 |
| 지수선물 | 미니코스피200 2026-12, `A056C000`, 승수 50,000, 틱 0.02 |
| 계약 수 | 미니코스피200 1계약 고정, 삼성전자 선물은 베타에 맞춘 정수 계약 수. 삼성 최대 30계약·헤지 오차 5% 이내이며 조건을 만족하는 조합이 없으면 진입하지 않음 |
| 명목 한도 | 후보 생성 시 양쪽 합산 총명목금액 1억원 이하. 계좌 잔고·증거금과 다름 |
| 만기 | 두 종목 모두 2026-12-10. 만기 당일 신규 후보 차단 |
| 베타 | `daily_beta_window: 20`으로 같은 12월물의 일별 수익률 20개를 시작 시 계산·검증, 당일 고정 |
| R² | 새 일봉 회귀 결과로 기록. 11월물 검증값을 재사용하지 않음 |
| 일봉 가격 기간 | 실행일의 직전 완료 거래일 종가까지. 당일 종가 제외 |
| 장중 기준 | 현재 봉을 제외한 최근 완료 1분봉 60개 |
| 후보 구간 | 완료 분봉 Z만 `2 ≤ |Z| < 3.5`로 판정. 호가·정수 헤지 기준 Z는 기록만 함. 목표 `|Z|=0.5`, 재준비 `|Z|≤1` |
| 시간 기준 | 신규 후보 09:00~15:00 미만, LLM 응답 적용까지 후보 유효시간 30초. 승인 후 각 레그 주문에 TTL 반복 적용 없음. 진입 후 60분과 당일 15:30 중 먼저 오는 시각에 청산 |
| 수수료 | 주식선물 0.0085%, 미니 0.00145%의 공개 HTS 기본 정률로 추정. 계좌 실제 적용 요율은 미확인 |

과거 **11월물** 검증 자료는 `results/domestic_demo_stock_comparison_20261109_133442_689334_345fdb/stock_comparison_report.json`이며 베타 1.1736664199·R² 0.9671546044였다. 현재 12월물 값은 이 숫자를 복사하지 않고 새 일봉 자료로 계산한다. 준비 실패 시 장중 회귀나 이전 월물 값으로 대체하지 않는다. 장중 수렴 및 비용 차감 수익성은 아직 검증하지 않았다.

현재 `config.local.json`은 삼성전자·미니코스피200 12월물 기준이다. 이번 변경 전 설정은 `../results/config_backup_1111_093803_92ccfa/config.before.json`에 보존했다. 과거 NAVER·11월물 자료를 현재 운용 자료와 섞지 않는다.

## 계산과 역할 분담

1. 두 선물의 웹소켓 체결·호가를 받으며 같은 시각의 완료 1분봉을 만든다.
2. 오늘 이전 일봉으로 구한 베타를 검증하고 당일 고정한다.
3. 고정 기준가격 대비 `스프레드 = 삼성전자 수익률 − 베타 × 미니코스피200 수익률`을 계산한다.
4. 과거 분봉 스프레드의 평균·표준편차로 `Z = (현재 스프레드 − 과거 평균) / 과거 표준편차`를 구한다. 현재 봉을 자신의 기준 통계에 넣지 않는다.
5. 양수 Z 후보는 삼성전자 매도·지수 매수, 음수 Z 후보는 반대다. 진입 Z 신호는 완료 분봉으로만 판정하고 호가·정수 헤지 기준 Z로 다시 차단하지 않는다. 정수 계약 헤지, 호가 신선도·잔량, 명목금액과 설정에서 켠 비용 조건은 유지한다. 시작 출력·결과 요약의 `entry_signal_basis: completed_bar`, `executable_z_filter_enabled: false`로 확인한다.
6. LLM은 새로운 기업 정보가 기존 수렴 가정을 무너뜨릴 근거인지 검토한다. LLM이 가격 차이의 수렴이나 이익을 확정하는 구조가 아니다.
7. 통합 실행은 유효한 LLM 승인 후 전략 조건을 재검사하지 않고 계좌·주문 실행 단계로 전달한다. 기존 `live --llm-shadow`는 관측만, `trade-demo --quant-only`는 모델 없는 별도 모의 거래 경로다.

엔진 담당은 계산·재검증과 모의 집행이며, LLM 담당은 회사별 근거 수집·검증과 모델 분석이다. 두 실행 방식을 동시에 사용하지 않는다.

## 첫 실행

프로젝트 루트에서 실행한다. 인증은 [week04 안내](../../README.md#인증-설정)에 따라 `week04/.env`에 둔다. 기존 파일을 덮어쓰거나 인증키를 공유하지 않는다.

```powershell
python -X utf8 -m pip install -r "week04/trading/Opportunity Engine/requirements.txt"
python "week04/trading/Opportunity Engine/run.py" check-api --config "week04/trading/Opportunity Engine/config.local.json"
```

같은 12월물의 웹소켓 기록이 처음에는 없으므로 **먼저 4분 수집**한다. NAVER·11월물의 기존 관측은 대조에 재사용할 수 없다.

```powershell
python -X utf8 "week04/trading/Opportunity Engine/run.py" live --config "week04/trading/Opportunity Engine/config.local.json" --use-app-token --duration 240
```

수집 결과의 오류와 유효 분봉을 확인한 뒤 과거 자료를 검증해 연결한다.

```powershell
python "week04/trading/Opportunity Engine/run.py" check-history --config "week04/trading/Opportunity Engine/config.local.json"
python "week04/trading/Opportunity Engine/run.py" live --config "week04/trading/Opportunity Engine/config.local.json" --warmup --duration 300
```

`check-history`는 같은 두 코드의 실제 웹소켓 완료 봉 최소 3개와 REST 분봉의 종가·거래량·시각을 대조한다. 초기 공급이 실패하면 `live --warmup`은 이유를 기록하고 웹소켓 자료로 기준 표본을 계속 쌓는다. 시세를 5초마다 REST로 요청하는 방식은 아니다.

삼성 일봉 모드에서 `required_return_samples=0`은 **장중 베타 추정용 분봉 수익률을 추가 요구하지 않는다는 뜻**이다. 일봉 베타 표본 20개와 장중 기준 분봉 60개는 별도로 필요하다. `beta_source=daily_returns`, `beta_return_frequency=daily`, `beta_samples=20`과 `sufficient_samples`를 함께 확인한다.

## 다음 거래일 또는 종목 변경

`beta_calibration`은 작성한 거래일에만 유효하다. 다음 날에는 새 비교 보고서로 준비한다. `compare-stocks`는 조회만 수행하고 현재 설정을 바꾸지 않는다.

```powershell
python "week04/trading/Opportunity Engine/run.py" compare-stocks --config "week04/trading/Opportunity Engine/config.local.json"
```

출력된 **오늘의** `stock_comparison_report.json` 경로를 아래에 넣는다.

```powershell
python "week04/trading/Opportunity Engine/run.py" prepare-stock `
  --config "week04/trading/Opportunity Engine/config.local.json" `
  --report "오늘_비교결과폴더/stock_comparison_report.json" `
  --stock samsung --window 20
```

이 명령은 통신·주문 없이 새 결과 폴더의 `config.prepared.json`을 만든다. 기존 `config.local.json`을 덮어쓰지 않는다. 새 파일을 검토한 뒤 이후 명령의 `--config`로 지정하거나 로컬 설정에 반영한다. `--stock hynix`는 SK하이닉스용 설정을 준비하지만, 수량·한도·유동성·수렴은 다시 검증해야 한다.

확인된 편도 계약당 수수료는 `--stock-fee`와 `--index-fee`로 원 단위 입력하거나 설정의 `fee_per_contract`에 넣는다. 모의계좌라는 이유로 임의의 0원을 입력하지 않는다.

11월 12일은 현재 월물의 만기다. **12일에도 운영하려면 먼저 새 월물을 선정하고 그 월물로 비교 조회·일봉 보정·웹소켓 검증을 다시 해야 한다.** 현재 월물의 베타나 과거 기록을 다른 월물에 자동 적용하지 않는다.

## 기존 LLM 관측 경로와 통합 실행

현재 기본 모델은 Sonnet 5.5이며 통합 실행에는 별도 증거·위험 JSON이 필수가 아니다. 자동 자료는 삼성전자 공식 뉴스룸에 한정되고 공시·전체 언론을 포함하지 않는다. 아래 `live --llm-shadow`는 별도 파일을 받는 기존 관측 명령의 설명이며, 새 통합 실행에는 [PIPELINE_RUN.md](PIPELINE_RUN.md)를 사용한다.

가져온 기준은 `origin/feat/week04-final-design-v1@afe9169`이며, 최신 엔진 파일을 유지한 채 필요한 `llm_bridge`, `week04/trading/llm_decision`, `riskcollector` 파일을 선별했다. 원본 브랜치 전체 병합이나 Git 커밋·푸시는 수행하지 않았다.

- 기본 `live`는 LLM을 호출하지 않는다. `--llm-shadow`를 명시할 때만 연결한다.
- 실제 회사는 후보 `pair_context`와 `legs[0]`의 이름·코드로 식별한다. `naver`는 과거 인터페이스의 주식 레그 이름이다.
- 삼성전자 증거 묶음에는 `asset_id: "SAMSUNG_ELECTRONICS"`를 명시한다. NAVER 자료를 삼성전자 근거로 사용하지 않는다.
- 회사별 문서의 출처·공개 시각·수집 시각·검증 상태를 유지한다. 자료가 없거나 검증되지 않았다면 준비 완료로 표시하지 않는다.
- 모델 설정도 `week04/.env` 또는 명시한 `--env-file`에서 읽는다. `week02/.env`로 자동 대체하지 않는다.
- 현재 후보 유효시간은 30초다. 실제 호출 지연을 측정해야 하며 늦은 응답으로 만료 후보를 되살리지 않는다.

현재 모델 설정은 `WEEK04_LLM_PROVIDER=anthropic`, `ANTHROPIC_MODEL=claude-sonnet-5-5`, `ANTHROPIC_API_KEY`다. 기존 `openai`와 `codex_cli` 연결도 지원한다. 키는 README·결과 파일에 적지 않는다. 모델을 호출하면 후보·시장 맥락과 제공한 기업 문서가 해당 제공자에 전달된다.

다음은 **검증된 삼성전자 증거 파일과 위험 설정을 준비한 뒤** 사용하는 연결 형식이다. 아래 경로는 직접 준비한 파일로 바꾼다.

```powershell
python "week04/trading/Opportunity Engine/run.py" live `
  --config "week04/trading/Opportunity Engine/config.local.json" `
  --env-file "week04/.env" --warmup --duration 300 `
  --llm-shadow `
  --llm-evidence "준비한_삼성전자_증거.json" `
  --llm-risk-config "준비한_계약비용위험설정.json"
```

판단은 `FOLLOW_QUANT / VETO / PENDING`을 엔진의 `ENTER / REJECT / WAIT`로 변환한다. 후보 이벤트만 비동기 작업자에 제출하며 시세 수신은 계속한다. 응답은 실제 처리 시각으로 최신 호가·신호·비용 검사를 다시 받는다. `ENTER`는 주문 승인이 아니다.

## 확인할 결과와 남은 작업

| 결과·상태 | 해석 |
| --- | --- |
| `warming_up`, `insufficient_baseline_samples` | 장중 기준 분봉이 아직 부족함 |
| `invalid_daily_calibration` 또는 실행 전 보정 오류 | 날짜·종목·원 자료·시각 검증 실패. 오늘 자료로 다시 준비 |
| `unverified_instrument_metadata` | 승수·틱 규칙·수수료 등 후보 계산 필수 정보 미확인 |
| `below_entry_threshold` | 기준을 넘는 괴리가 아직 없음 |
| `cost_exceeds_opportunity` | 목표 수렴을 가정한 이익이 비용 기준을 충족하지 못함 |
| `reviewed_candidate` | LLM 검토와 엔진 재검증 결과. 주문·체결 아님 |

`events.jsonl`에서 차단 이유와 계산값, `candidates.jsonl`에서 두 레그 후보, `llm_decisions.jsonl`·`reviewed_candidates.jsonl`에서 판단 경로를 확인한다. 실제 연결·수신·모델 판단 여부는 각 실행의 기록으로 판단한다.

남은 검증은 실제 Claude 서버 응답·지연·비용, 모의계좌 주문·체결·청산의 종단 확인, 개인 적용 수수료, 삼성전자 장중 수렴·비용 및 전략 성능 평가다. 합성 시험이나 후보 기록을 모의계좌 체결·수익률로 표시하지 않는다.

## 모델 승인부터 주문까지 한 번에 실행

공통 입출력을 가진 모델 연결부와 승인 필수 주문 경로를 추가했다. **[통합 실행 안내](PIPELINE_RUN.md)**의 `run --mode rehearsal`로 외부 연결 없이 전체 흐름을 확인하고, `run --mode paper`에서 실제 시세·가상 주문으로 확인한다. 실제 모델을 준비하면 동일한 명령의 `--llm-provider configured --mode demo --demo-orders`로 전환한다. 승인 검사를 통과하지 않은 원시 후보는 주문되지 않는다.

통합 실행은 동시에 한 페어만 보유한다. 정상 청산 후 잔고·미체결이 없는 상태가 확인되면 60초 대기와 `|Z| ≤ 1` 재준비 조건을 거쳐 다음 후보를 기다린다. 재진입도 새 LLM 승인 후 계좌·주문 실행 단계로 직접 전달한다. 신규 후보는 15:00 전, 당일 청산은 15:30까지이며 복구 필요·시세 단절·종료 상태에서는 재진입하지 않는다.

## 체결된 포지션의 청산 관리 재개

이미 체결된 포지션이 남은 채 프로세스가 중단됐다면 일반 매매 명령 대신 아래를 사용한다. 첫 명령은 저장 파일만 읽고, 두 번째는 현재 계좌와 원래 두 진입 주문을 대조한 뒤 기존 청산 관리만 재개한다.

```powershell
python -X utf8 week04/run.py --resume-position --check-config
python -X utf8 week04/run.py --resume-position --demo-orders --use-app-token
```

`--resume-source "원본 approved_pipeline_demo 폴더"`를 생략하면 자동 선택한다. 신규 진입·LLM·과거 분봉 수집은 없고 원래 목표·손절·진입 시각을 유지한다. 11/12 11:36:23 진입의 60분 한도는 재시작 후에도 12:36:23이다. 이미 수동 청산했거나 종목·수량·외부 미체결이 일치하지 않으면 주문 없이 거부한다. 부분 체결·취소 중·주문 결과 불명은 지원하지 않으며 공유 상태 파일을 지우지 않는다. 계좌 조회 429는 상태·청산 사유를 유지한 채 대기 후 재조회하고, 새 잔고를 확인한 뒤 청산한다. 주문·취소는 자동 재전송하지 않는다. 자세한 범위와 요청 대기 기본값은 [복구 안내](PIPELINE_RUN.md#체결된-포지션의-청산-관리-재개)를 따른다.

## LLM 없는 개별 연결 점검

프로젝트 루트의 일반 PowerShell에서 실행한다. 2026-11-09 14:35 Work 환경은 DNS 조회 실패와 asyncio 내부 소켓 생성 실패가 있어 실제 연결을 재확인하지 못했다. 아래 명령은 LLM을 호출하지 않는다.

```powershell
cd D:\Projects\NH-Futures-Pioneer-1st
python -X utf8 'week04/trading/Opportunity Engine/preflight.py' --config 'week04/trading/Opportunity Engine/config.local.json'
python -X utf8 'week04/trading/Opportunity Engine/run.py' check-api --config 'week04/trading/Opportunity Engine/config.local.json' --timeout 10
python -X utf8 'week04/trading/Opportunity Engine/run.py' check-account --config 'week04/trading/Opportunity Engine/config.local.json' --timeout 10
python -X utf8 'week04/trading/Opportunity Engine/run.py' live --config 'week04/trading/Opportunity Engine/config.local.json' --warmup --duration 120
```

`check-account`가 실패하면 `failed_stage`와 `reason`, `last_request.http_status`·`codes`를 확인한다. `stages`에는 완료한 조회가 남고, `response_schema`에는 응답 필드의 자료형만 남는다. 인증값·계좌번호·응답 원문은 저장하지 않는다. 이 명령은 주문과 LLM을 호출하지 않는다.

연결·계좌 조회 성공과 기존 잔고·미체결이 없는 상태를 확인한 뒤 아래 명령을 사용한다. **이 명령은 NH 모의계좌에 실제 주문을 보낼 수 있다.** 정해진 진입 조건을 완화하거나 주문을 강제로 만들지 않는다. 아래 `trade-demo --quant-only` 진단 명령은 한 실행에서 후보 진입 시도 최대 1회를 유지하며, 후보가 없으면 주문하지 않는다. LLM 승인을 거쳐 자동 재진입하려면 `python -X utf8 week04/run.py --demo-orders`를 사용한다.

```powershell
python -X utf8 'week04/trading/Opportunity Engine/run.py' trade-demo --config 'week04/trading/Opportunity Engine/config.local.json' --warmup --duration 23400 --demo-orders --quant-only
```

- 신규 진입은 15:00 전이며, 진입 후 60분과 당일 15:30 중 먼저 오는 시각에 청산한다. 수렴 목표 Z 절댓값 0.5·손절 3.5는 유지한다. 15시 이후에는 `trade-demo` 시작을 차단하며 `live` 관측은 가능하다.
- `week04/run.py`의 기본 실행 시간은 23,400초(6시간 30분)다. `--duration`을 짧게 지정하면 최대 보유 60분 전이라도 실행 종료 시 청산을 시도한다. 실행 시간 만료·Ctrl+C·시세 연결 단절에는 신규 진입을 차단하고 확인된 보유 수량의 청산을 시도한다. 콘솔을 강제 종료하지 말고 종료 보고를 확인한다.
- `summary.json`의 `execution.phase`, `flat_verified`, `recovery_required`를 확인한다. 계좌 조회 429는 거래 상태를 유지하며 재조회하고, 주문 응답 불명·기타 조회 실패·계좌 간섭은 자동 재주문하지 않고 복구 필요로 기록한다.
- `results/domestic_demo_execution_state.jsonl`은 실행 간 공유하는 지속 기록이다. 미종결 기록이 있으면 재진입을 차단한다. 계좌의 잔고·미체결을 확인하지 않고 파일을 삭제하지 않는다.
- 여러 계약의 평균체결가가 API에서 확인되지 않으면 손익을 `null`로 남긴다. 마지막 체결가를 전체 평균으로 대체하지 않는다. 계좌 예수금의 `fee`는 전체 누적 수수료이며 거래별 비용과 다르다.
- 주문 작업자는 계좌를 최소 2초 간격으로 조회하며 웹소켓 수신과 분리된다. 웹소켓·REST는 같은 인증 제공자를 공유한다.

수수료는 [NH 공식 수수료표](https://futures.co.kr/content/Getcontent.do?content=3000005)의 2026-09-07 HTS 기본표에 따른 **추정값**이다. `fee_rate`는 소수 요율(0.000085/0.0000145), 비용은 가격×승수×계약 수×요율이다. `fee_source`에 계좌 미확인 상태를 보존한다. 개인 협의·이벤트·모의 적용액은 별도 확인해야 한다.

다른 거래일에는 당일 일봉 베타를 새로 준비해야 한다. 이전 날짜 설정을 그대로 사용하면 차단한다. `compare-stocks` 결과를 새로 만든 뒤 `prepare-stock`으로 당일 설정을 생성하는 기존 절차를 사용한다.

```powershell
python -X utf8 'week04/trading/Opportunity Engine/run.py' compare-stocks --config 'week04/trading/Opportunity Engine/config.local.json'
$comparisonFile = Get-ChildItem 'week04/trading/Opportunity Engine/results/domestic_demo_stock_comparison_*/stock_comparison_report.json' | Sort-Object LastWriteTime -Descending | Select-Object -First 1 -ExpandProperty FullName
python -X utf8 'week04/trading/Opportunity Engine/run.py' prepare-stock --config 'week04/trading/Opportunity Engine/config.local.json' --report $comparisonFile --stock samsung --window 20
```

위 두 실행이 모두 성공한 경우에만 새 설정을 적용한다. 기존 설정은 같은 결과 폴더에 보관한다.

```powershell
$preparedFile = Get-ChildItem 'week04/trading/Opportunity Engine/results/stock_profile_preparation_*/config.prepared.json' | Sort-Object LastWriteTime -Descending | Select-Object -First 1
Copy-Item -LiteralPath 'week04/trading/Opportunity Engine/config.local.json' -Destination (Join-Path $preparedFile.DirectoryName 'config.previous.json')
Copy-Item -LiteralPath $preparedFile.FullName -Destination 'week04/trading/Opportunity Engine/config.local.json'
```

네트워크 없이 주문 흐름만 확인하려면 다음 명령을 사용한다.

```powershell
python -X utf8 'week04/trading/Opportunity Engine/run.py' execution-demo
```

합성 시세에서 두 레그 진입 2건·청산 2건과 최종 잔고 0을 확인했다. 이 결과는 모의계좌 체결이나 전략 성과가 아니다.

2026-11-09 최종 오프라인 검사: 엔진·계좌·주문·청산·명령행 **336개 통과**(하위 검사 220개 포함), 기존 LLM 호환 검사 **95개 통과**. Windows asyncio 내부 소켓 생성 제약이 있던 실제 비동기 모델 동시성 검사 1개는 제외했으며 통과로 집계하지 않았다. 모든 검사는 외부 모델과 실제 주문을 호출하지 않았다. 엔진 검사 결과는 `results/execution_verification_20261109.xml`에 보관한다.
