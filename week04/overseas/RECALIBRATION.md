# M2K/MYM 재보정 재현

이 도구는 과거 가격 기반 연구이며 주문 승인 파일을 생성하지 않는다. 결과와 한계는 [재보정 보고서](../reports/M2K_MYM_RECALIBRATION_20261110.md), 실제 전략 실행은 [기존 전략 운영 안내](STRATEGY_E2E.md)를 따른다. 현재 결정은 `KEEP_EXISTING_UNQUALIFIED`다.

저장소 루트, PowerShell, Python 3.12:

```powershell
python -m venv week04/.venv
& week04/.venv/Scripts/python.exe -m pip install -r week04/overseas/requirements-research.txt

# 매번 새로운 출력 경로를 사용한다. 기존 원장/거래 상태 파일을 삭제하지 않는다.
& week04/.venv/Scripts/python.exe -X utf8 -m week04.overseas.catalog `
  --out week04/data/recalibration/discovery_new

# 실제 REST와 FA를 대조하는 기존 시각 검증. clock.json의 freshness도 검사한다.
& week04/.venv/Scripts/python.exe -X utf8 -m week04.overseas.clock_probe `
  --output week04/data/recalibration/clock_new --duration 200

# 기존 14일/100페이지 기본값은 유지. 연구용 범위만 명시적으로 확장한다.
& week04/.venv/Scripts/python.exe -X utf8 -m week04.overseas.market_data history `
  --days 120 --max-pages 400 --out week04/data/recalibration/history_new

& week04/.venv/Scripts/python.exe -X utf8 -m week04.overseas.recalibration `
  --history week04/data/recalibration/history_new `
  --discovery week04/data/recalibration/discovery_new/discovery.json `
  --clock week04/data/recalibration/clock_new/clock.json `
  --out week04/data/recalibration/research_new

# 합성 자료 + Mock 모델 + Paper 브로커. 외부 Claude/NH 주문 호출 없음.
& week04/.venv/Scripts/python.exe -X utf8 -m week04.overseas.strategy_rehearsal `
  --out week04/data/recalibration/rehearsal_new

# 현재 시세/계좌/필수 증거를 관측. qualification은 기존 quote_replay의 실제 파일이다.
# 연구 report.json을 qualification으로 대체하면 안 된다.
& week04/.venv/Scripts/python.exe -X utf8 -m week04.overseas.strategy_run `
  --discovery week04/data/recalibration/discovery_new/discovery.json `
  --bar-clock week04/data/recalibration/clock_new/clock.json `
  --qualification '<기존 quote_replay 결과 JSON 경로>' `
  --llm-env '<사용 승인된 로컬 .env 경로>' `
  --llm-model claude-sonnet-5-5 --duration 300 `
  --out week04/data/recalibration/paper_new

# 실제 관측의 호가/수집 시각을 보존한 별도 실행 가능성 검증.
& week04/.venv/Scripts/python.exe -X utf8 -m week04.overseas.quote_replay `
  --observations '<paper_new/strategy-.../observations.jsonl>' `
  --discovery week04/data/recalibration/discovery_new/discovery.json `
  --out week04/data/recalibration/quote_replay_new.json

& week04/.venv/Scripts/python.exe -X utf8 -m week04.overseas.recalibration_artifacts `
  --report week04/data/recalibration/research_new/report.json `
  --live-summary '<paper_new/strategy-.../summary.json>' `
  --out week04/reports/recalibration_new

& week04/.venv/Scripts/python.exe -X utf8 -m pytest -q `
  week04/tests 'week04/trading/Opportunity Engine/tests' --tb=short
```

NH 인증은 기존 `~/NHFutures/config/config.yaml`의 `paper.overseas`만 읽는다. Claude는 승인된 파일의 `ANTHROPIC_API_KEY`, `WEEK04_LLM_PROVIDER=anthropic`을 사용한다. `--llm-model claude-sonnet-5-5`는 메모리에서 모델만 지정하고 파일·키를 변경하지 않는다. 옵션을 생략하면 기존 설정을 사용한다. 유효 후보가 없으면 모델 호출도 없다. 키 값, 인증 헤더, 계좌번호를 보고서에 넣지 않는다.

연구용 비용은 계약당 편도 2 USD와 명시적 호가·슬리피지 가정이다. 과거 계좌별 수수료·FX·실제 호가·최초 수집 시각의 검증을 대신하지 않는다. `summary.json`과 PNG는 공개 가능한 집계이며 주문 permit이 아니다. 원시 자료·실행 로그는 Git 제외 경로 `week04/data/recalibration/`에 보관한다.

기존 `--demo-strategy-orders` 경로는 그대로 있으나 이번 결과로 실행할 자격이 생기지 않는다. 현재 운용시간은 KST 08:15 이상 22:20 미만 신규 진입, 23:20까지 청산, 최대 보유 3,600초다. CME 세션 시각과 별도 운영 제한이며 미국 정규 주식시장 개장 이후 기회를 많이 제외할 수 있다. 시간 확대는 이번 최적화에 포함하지 않았다. 자정 이후 무인 운영·거래시간 연장으로 차단을 피하지 않는다.

`readiness.jsonl`은 과거 실행 가능성 OOS, 거래소 세션, 진입시간, 청산시간 여유, 증거, 계좌, 호가를 따로 표시한다. 최종 허용은 기존처럼 모든 조건을 충족해야 한다. startup 계좌 조회는 진단에서 120초까지만 쓰며 이후는 미확인으로 기록한다. 실제 주문 직전의 기존 계좌·비용·O1·수량 검증은 별도로 유지된다.
