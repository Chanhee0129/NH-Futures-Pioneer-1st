# 수익률 대회 실행 안내 — QuantHarness 단일 호출 스프레드 전략 (2026-11-13 KST 15:00~18:00)

기존 해외 두 레그 파이프라인(`OpportunityEngine → DecisionCoordinator → PairExecution`)을 그대로 쓰고,
Claude 검토만 **가격 기반 QuantHarness 단일 호출**(`quantharness.py`)로 바꾼 구성이다.
가격·수량·증거금·목표·손절은 전부 기존 Quant 엔진과 실행기가 계산·통제하며, 모델은
계산된 지표표를 읽고 `FOLLOW_QUANT / WAIT / VETO`만 돌려준다.

## 구성 요약

| 항목 | 값 | 근거 |
| --- | --- | --- |
| 페어 | **M2K/MYM** (M2KZ26 / MYMZ26, 만기 2026-12-18) | 2026-11-12 DEMO 탐색·일별 베타 스크린에서 유일하게 정수 헤지·1억원 한도·안정 베타를 통과 |
| 신호 | 완료 1분봉 60개 OLS 베타, 과거 60봉 baseline Z, entry 2.0 / target 0.5 / stop 3.5 | 기존 4주차 전략 그대로 |
| 창 | 진입 15:00~17:25, 최대 보유 1,800초, 강제 청산 17:55 | 대회 시간 안에 반드시 평탄화 |
| 후보 TTL | 90초 (`--candidate-ttl 90`) | Claude 지연(실측 14초) + 계좌 조회 + 순차 두 레그가 30초 안에 끝나지 않음 (11/12 스모크 실측) |
| LLM | `claude-sonnet-5-5`, 후보당 1회, 약 3~4k 입력/0.6~0.8k 출력 토큰, 0.012~0.016 USD, 9~14초 | `quantharness_rehearsal.py --llm-env`·백테스트 5회 실측 |
| LLM 출력 | `decision ALLOW/VETO/DEFER`, `market_regime`, `reason`, `evidence`, `counter_evidence`, `evidence_timestamp`, `confidence`, `review_valid_until` | 브리프 5절; ALLOW→ENTER, DEFER→WAIT, VETO→REJECT, risk HIGH→WAIT |
| 손실 한도 | 실행 내 실현 순손익 −150 USD에서 신규 진입 중단 (`--daily-loss-limit`) | 브리프 8절 |
| 비활성 게이트 | intraday OOS 자격, 거시 이벤트 증거 (`--competition-mode`) | 11/10 보고서의 `DATA_INSUFFICIENT`는 하루 안에 충족 불가. 비활성 사실은 plan/summary에 기록 |
| 유지 게이트 | 봉 시각 검증(24h), 호가 TTL 5초/skew 2초, 실행 Z 재검사, 비용·명목·헤지 오차, 증거금, 손실 150 USD 상한, O1 연결, KILL 파일 | 기존 그대로 |

## 전날/당일 준비 (읽기 전용)

```powershell
$py = 'week04/.venv/Scripts/python.exe'
$env:NH_ENV = 'DEMO'
# 1) 실제 계약·호가·주문가능수량·일봉 (24시간 유효)
& $py -X utf8 -m week04.overseas.catalog --out week04/data/overseas_validation/discovery_<label> --roots M2K,MYM --months 202612,202701,202702,202703 --min-days 7
& $py -X utf8 -m week04.overseas.pair_selection week04/data/overseas_validation/discovery_<label>
# 2) 봉 시각 검증 (24시간 유효, 두 상품 모두 verified 여야 함)
& $py -X utf8 -m week04.overseas.stream --out week04/data/overseas_validation/clock_<label> --duration 300 --roots M2K,MYM --discovery week04/data/overseas_validation/discovery_<label>/discovery.json
& $py -X utf8 -m week04.overseas.market_data calibrate --capture week04/data/overseas_validation/clock_<label>/capture.jsonl --out week04/data/overseas_validation/clock_<label>/clock.json --roots M2K,MYM --discovery week04/data/overseas_validation/discovery_<label>/discovery.json
```

`closed_bar_revisions`가 생기면 그 캡처는 실패다. 다른 5분 구간을 다시 캡처한다(임계값을 완화하지 않는다).

## 대회 당일 실행

한 명령으로 탐색→캡처→검증→전략 실행을 이어서 한다. 기본은 **Paper**(실제 호가, 가상 체결)다.

```powershell
$env:NH_ENV = 'DEMO'
# Paper (주문 없음)
& $py -X utf8 -m week04.overseas.competition --llm-env week04/.env --duration 7200
# NH DEMO 실주문 허용(사용자가 승인한 범위에서만): 자연 후보 + Claude ALLOW + 엔진/실행기 재검사 전부 통과한 후보만 주문
& $py -X utf8 -m week04.overseas.competition --llm-env week04/.env --duration 7200 --demo-strategy-orders
```

같은 날 이미 만든 탐색/시각 파일을 재사용하려면 `--reuse-discovery <discovery.json> --reuse-clock <clock.json>`를 준다.
14:45 KST에 시작하면 베타 학습(완료 봉 61개 이상)이 15:00 전에 끝난다. `--duration`은 60~7200초다.

수동으로 단계를 나눌 때의 전략 명령:

```powershell
& $py -X utf8 -m week04.overseas.strategy_run --discovery <discovery.json> --bar-clock <clock.json> --llm-env week04/.env `
  --pair M2K/MYM --llm-mode quantharness --competition-mode --entry-start 15:00 --entry-cutoff 17:25 --flatten-time 17:55 `
  --max-holding 1800 --candidate-ttl 90 --duration 7200 [--demo-strategy-orders]
```

## 15:00 이전 점검 목록 (11/13)

1. `demo_run --discovery <today> --pair M2K/MYM`(주문 없음)으로 계좌 포지션 0·미체결 0·증거금·주문가능수량 확인.
2. 당일 `catalog` 탐색과 300초 캡처가 24시간 안에 있고 두 상품 모두 `verified: true`.
3. `week04/.env`의 Claude 키 유무: `quantharness_rehearsal.py --out <new> --llm-env week04/.env`로 1회 호출 확인.
4. `nh-overseas-demo-state/<id>/`에 `RECONCILED`가 아닌 execution 원장이 없음(있으면 `strategy_recover --demo-close-only` 또는 `demo_run --execute --recover`).
5. 14:45 `competition.py` 시작(Paper). 실주문은 승인된 계약 수·손실 한도를 확인한 뒤에만 `--demo-strategy-orders`.

## 중단·복구

- 신규 진입 차단: `D:\PycharmProjects\nh-overseas-demo-state\KILL` 파일 생성(보유 포지션은 전략 규칙대로 청산된다).
- 미종결 원장 복구(신규 진입 없음, 취소·청산만):

```powershell
& $py -X utf8 -m week04.overseas.strategy_recover --discovery <discovery.json> --demo-close-only
```

- 공유 상태 폴더는 모든 worktree가 **메인 저장소 옆** `nh-overseas-demo-state/`를 함께 쓴다(11/12부터 git common dir 기준으로 고정).

## 원장

실행 폴더 `week04/data/overseas_validation/strategy-<id>/`에 `events`, `observations`, `candidates`, `candidate_audit`,
`llm_decisions`, `reviewed_candidates`, `execution`, `blocked_reasons`, `readiness`, `summary.json`이 남는다.
Claude 요청·응답·토큰·지연은 `llm_audit/`에, 지표표 hash는 응답의 evidence `quantharness://price-features/<hash>`에 기록된다.
주문번호·체결번호·계좌 값은 Git에 올리지 않는다.
