# PECO 날짜별 운영 Runbook

모든 명령은 feat/week03-political-expectation-oil 브랜치 루트의 PowerShell에서 실행한다.
현재 실시간 CLOB은 HTTP 451, 분봉 시각 증빙은 NOT_VERIFIED이며 Pre reference도 없다.
따라서 **현재 실제 신규 주문은 불가능하고 11/3은 관측만 진행한다.**
아래 미래 명령은 예약·실행 완료 기록이 아니다.

## 공통 준비

~~~powershell
$py = "D:\python310\python.exe"
$selection = "week03/results/peco_discovery_20261102/selections.json"
$references = "week03/runtime/phase_references.json"
$semantics = "week03/results/month_collection_20261102/bar_semantics.json"
$freeze = "week03/runtime/peco_freeze.json"
& $py -m pip install -r week03/requirements.txt
~~~

현재 semantics는 NOT_VERIFIED 증거다. 실제 새로운 증빙을 얻은 경우에만 경로를 바꾸며 상태를 수동으로 VERIFIED로 바꾸지 않는다. 출력 디렉터리는 새 이름을 사용한다. 재시작 suffix를 붙여도 참조·freeze·private executor 상태 경로는 유지한다.

## 11/2 또는 11/3 08:15 전: 시장 확인 및 사전 고정

~~~powershell
& $py -m week03.src.main political-discover --output week03/runtime/discovery_check
& $py -m week03.src.main political-inspect --selection $selection --include-nh --semantics $semantics --output week03/runtime/preflight_check
& $py -m week03.src.main political-demo --selection $selection --output week03/runtime/demo_readonly_check
& $py -m week03.src.main political-freeze --selection $selection --references $references --output $freeze
~~~

discovery는 공식 메타데이터만 읽는다. 새 결과와 고정 정의가 다르면 자동 교체하지 않는다. inspect 및 demo 기본값은 주문하지 않는다. HTTP 451 등 BLOCKED는 비정상 종료 코드를 반환한다.

freeze는 **깨끗한 커밋**에서만 가능하고 파일이 이미 있으면 덮어쓰지 않는다. 이번 작업에서 생성된 freeze가 있으면 재사용한다. 코드·설정·시장 정의·reference 경로가 달라지면 신규 주문을 차단한다. 실제 reference 내용은 미래의 예정 시간 창에 수집하고 개별 hash로 검증한다. 놓친 Pre 기준확률을 생성하거나 소급하는 명령은 없다.

## 11/3 08:15: Pre-Election 관측

~~~powershell
& $py -m week03.src.main political-shadow --selection $selection --references $references --reference-output $references --semantics $semantics --count 3600 --interval 15 --output week03/runtime/peco_20261103
~~~

Pre reference 누락으로 신규 거래는 하지 않는다. political-shadow는 읽기 전용 수집이며 이 명령 자체는 LLM을 호출하거나 주문하지 않는다. 저장한 자료의 전략·LLM 비교는 별도 replay/eval로 한다. 정상 수신이 지속되면 11/3 23:00 Election reference를 수집한다. HTTP 451이면 첫 실패를 기록하고 종료한다. 이를 실행 중 수집기로 표시하지 않는다.

## 11/4 08:15: Election

먼저 읽기 전용 검사를 한다.

~~~powershell
& $py -m week03.src.main political-inspect --selection $selection --references $references --include-nh --semantics $semantics --output week03/runtime/preflight_20261104
~~~

CLOB·Election reference·NH 세션/계약/시각·모의계좌·freeze가 모두 유효한 경우 아래 모의 실행을 사용한다.

~~~powershell
& $py -m week03.src.main political-demo --selection $selection --references $references --semantics $semantics --freeze-file $freeze --execution-mode BROKER_DEMO --enable-demo-orders --seconds 57600 --interval 5 --output week03/runtime/peco_20261104
~~~

S1 H+의 정상 신호가 없으면 주문하지 않는다. 최대 16시간이며 당일 23:30 단계 종료에도 중단한다. 23:25부터 청산을 요청하고 최종 잔고·미체결을 확인한다. 23:00의 Post reference도 수집 시도한다. 실행 가능 조건을 맞추기 위해 임계값을 낮추지 않는다.

미해결 게이트가 있으면 아래 읽기 전용 경로를 사용한다.

~~~powershell
& $py -m week03.src.main political-shadow --selection $selection --references $references --reference-output $references --semantics $semantics --count 3600 --interval 15 --output week03/runtime/peco_observe_20261104
~~~

## 11/5 08:15: Post-Election

정산·폐쇄·Post reference를 확인하고 같은 게이트를 통과한 경우만 실행한다.

~~~powershell
& $py -m week03.src.main political-inspect --selection $selection --references $references --include-nh --semantics $semantics --output week03/runtime/preflight_20261105
& $py -m week03.src.main political-demo --selection $selection --references $references --semantics $semantics --freeze-file $freeze --execution-mode BROKER_DEMO --enable-demo-orders --seconds 57600 --interval 5 --output week03/runtime/peco_20261105
~~~

읽기 전용 대안:

~~~powershell
& $py -m week03.src.main political-shadow --selection $selection --references $references --reference-output $references --semantics $semantics --count 3600 --interval 15 --output week03/runtime/peco_observe_20261105
~~~

## 11/3·4 22:59: 별도 reference 수집이 필요한 경우

~~~powershell
& $py -m week03.src.main political-collect --selection $selection --reference-output $references --count 30 --interval 5 --output week03/runtime/reference_20261103
~~~

11/4에는 output을 reference_20261104로 바꾼다. 각 예정 23:00 ±30초의 유효 관측만 최초 1회 저장한다. 수집을 나중에 시작해 소급할 수 없다. reference 파일 쓰기는 단일 writer 잠금으로 보호한다.

## LLM Shadow 설정과 수동 근거

기본 S1은 LLM 키 없이 실행된다. API 사용 시 LLM_ENABLED, LLM_BASE_URL, LLM_API_KEY, LLM_MODEL, LLM_TIMEOUT_SECONDS를 프로세스 환경에 설정한다. week02/.env는 자동 로드하지 않는다. **정책·환경은 freeze 전에 정한다.** 기본 모델명이나 지원 옵션을 추측하지 않는다. 사용 모델의 기능을 확인한 뒤에만 structured_output/temperature_supported를 켠다.

demo에 --documents week03/config/peco_evidence.json을 추가하면 시작 시 읽은 문서만 worker가 검토한다. 제공 문서는 당시 발표·수신 시각을 검증한 수동 요약이며 새로운 속보를 자동 갱신하지 않는다. 미래 문서는 제외한다. 새 문서가 나중에 도착한 경우 별도 평가를 실제 완료시각과 함께 기록한다.

단일 후보 평가 예시:

~~~powershell
& $py -m week03.src.main political-llm-eval --selection $selection --candidate week03/runtime/candidate.json --documents week03/config/peco_evidence.json --provider openai-compatible --output week03/runtime/llm_review
~~~

candidate.json은 실제 signal 로그의 단일 후보 객체다. 없는 실제 후보를 합성해 실제 평가로 표시하지 않는다. API 오류·문서 부족은 ABSTAIN이며 S1 주문에는 영향이 없다. 기록을 실거래 가능한 판단으로 사용하려면 동일 후보·정책 hash와 당시 완료시각을 만족해야 한다.

MANUAL_SNAPSHOT 입력은 collector, collected_at, source_url, market_id, token_id, probability, evidence_path가 있는 JSON 객체다. evidence_path는 입력 파일 기준 상대경로 또는 절대경로이며 실제 원본이 필요하다.

~~~powershell
& $py -m week03.src.main political-manual-snapshot --snapshot week03/runtime/manual_input.json --output week03/runtime/manual_observation
~~~

수동 기록은 연구 전용으로 자동 주문·과거 기준확률 복원에 쓰지 않는다.

## 중단·재시작

콘솔 Ctrl+C 또는 아래 STOP 파일로 demo 종료를 요청한다.

~~~powershell
New-Item -ItemType File -Path week03/runtime/peco_demo/STOP -Force
~~~

종료 후 run_manifest의 execution.safe_to_stop, 실제 잔고와 미체결을 확인한다. 미청산이면 수동 대응 상태로 남으며 execution_state나 잠금 파일을 임의 삭제하지 않는다. STOP은 위험 해소 확인 후에만 제거한다. 재시작은 **새 output**과 동일 설정·참조·freeze를 사용하며 private runtime 상태는 보존한다. 기존 포지션이 있으면 신규 진입 없이 복구 경로로 들어간다. 프로세스 강제 종료는 청산 성공이 아니다.

collector는 Ctrl+C로 중단할 수 있고 events.jsonl의 완료된 줄을 보존한다. 중단 중 manifest 생성이 안 됐다면 이벤트 파일로 별도 replay한다. 새 output으로 재시작하고 reference 파일을 유지한다. 동일 자료 중복 수신은 엔진이 처리한다.

## 운영 종료 후 / 11/6 제출

운영 중에는 ignored runtime에 저장하여 Git freeze를 유지한다. **11/3~5 마지막 운영 종료 후** 제출 폴더로 export한다. 중간에 results를 추가하면 Git dirty로 후속 신규 주문이 막힌다.

~~~powershell
& $py -m week03.src.main political-report --run week03/runtime/peco_20261103 --output week03/results/peco_20261103
& $py -m week03.src.main political-report --run week03/runtime/peco_20261104 --output week03/results/peco_20261104
& $py -m week03.src.main political-report --run week03/runtime/peco_20261105 --output week03/results/peco_20261105
~~~

실제 생성한 run 이름을 사용한다. BROKER_DEMO public_trades.json은 실제 원장, shadow_analysis는 반사실적 재생이다. 읽기 전용 보고서는 실제 주문 0건을 유지한다. 실제 S1과 재생 S1의 손익을 섞지 않는다.

저장한 읽기 전용 자료와 기준확률을 재생하는 명령:

~~~powershell
& $py -m week03.src.main political-replay --selection $selection --references $references --data week03/runtime/peco_observe_20261104/events.jsonl --output week03/runtime/recorded_replay_20261104
~~~

합성·전체 테스트 재현:

~~~powershell
& $py -m week03.src.main political-replay --synthetic --mock-llm --output week03/runtime/synthetic_check
& $py week03/scripts/validate_peco.py --output week03/runtime/validation_check
& $py -m week03.src.main political-report --run week03/runtime/synthetic_check
~~~

실제 0거래·실패도 보고한다. 11/6에 실제 자료와 비용을 검산하고 README·실제 스크린샷·테스트·Git 결과를 갱신한다. 현재 미래 절차를 완료했다고 주장하지 않는다.
