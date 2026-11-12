# H3 — Polymarket 이벤트를 주문 의사결정에 쓰는 별도 실행기

브랜치 `feat/week03-competition-polymarket-h3`. 기존 `week03.competition demo` 러너, `config/default.json`, `strategy/hypotheses.py`,
주문 상태기계는 수정하지 않았다. 새 실행기는 그것들을 그대로 가져다 쓰고 H3를 더한다. **H3의 예측력은 검증되지 않았다(UNVERIFIED).**

## 구조

```
Gamma 기록기 (research/gamma_collector.py, 1분)        D:\PycharmProjects\nh-polymarket-gamma\gamma_*.jsonl
      │ 읽기 전용
      ▼
event/gamma.py   실제 관측 두 점 사이의 5/10/20/60분 확률 변화 (우리 쪽 수신 시각 기준, 미래값 없음)
event/transmission.py   Claude: 시장×종목별 관련성, YES 상승 시 방향, 근거, 반대 근거, 불확실성, 유효시간 (비동기 캐시)
event/h3.py      조건 A~G 판정 → LONG / SHORT / WAIT(사유)
event/runner.py  H1(기존 규칙) + H3, 단일 주문 소유자, 기존 주문 상태기계·청산·대사 재사용
```

## H3 조건

| | 조건 | 기본값 (`config/h3.json`) |
| --- | --- | --- |
| A | 실제 관측 두 점의 확률 변화가 임계값 이상, 창 안 관측 60% 이상, 최근 5분 안의 변화, 5분 반전 없음 | 5분 2%p, 10분 3%p, 20분 4%p, 60분 5%p |
| B | 최신 관측 150초 이내, Gamma 호가 폭 4%p 이하, 유동성 2만 USD 이상, 확률 3~97% | |
| C | Claude가 해당 종목에 대해 DIRECT라고 판단 | |
| D | 전달 경로가 명확(transmission_clear)하고 방향이 LONG/SHORT, 불확실성이 HIGH 아님, 인용 근거가 입력에 존재 | UNKNOWN은 절대 주문에 쓰지 않음 |
| E | 같은 창에서 선물 가격이 예상 방향으로 이미 움직임(완료 봉만) | 0 초과 |
| F | 기대 보상 ≥ 왕복 비용(수수료·스프레드·슬리피지)의 2배 | 기존 비용 게이트 그대로 |
| G | 손실 한도 150 USD, 연속 손실, 쿨다운, 일 6회, 1계약, 명목·증거금·주문가능수량, KILL | 기존 상태기계·브로커 검사 그대로 |

- 매매 방향 = Claude의 "YES 상승 시 방향" × 확률 변화의 부호. 선거 확률↔원유의 고정 매핑은 쓰지 않는다.
- 같은 종목에 대해 여러 시장이 반대 방향이면 `EVENT_CONFLICT_BETWEEN_MARKETS`로 WAIT. 같은 시장·방향은 30분 안에 다시 내지 않는다.
- H1과 H3가 같은 봉에서 반대 방향이면 `conflicts.jsonl`에 기록하고 **둘 다 거래하지 않는다**(합산 없음).
- Claude가 실패·지연되면 그 시장은 `CD_LLM_FAILED`/`CD_LLM_VIEW_PENDING`으로 WAIT. 보유 포지션의 손절·목표·17:55 청산·대사는 LLM과 무관하게 돈다.

## 단일 주문 소유자

- `--demo-orders`로 시작할 때: 명령줄에 `--demo-orders`가 있는 다른 `week03.competition` 프로세스가 있으면 `ORDER_OWNERSHIP_CONFLICT`로 시작 거부.
  모든 작업 트리의 `week03/competition/runtime/*/state.json`에 열린 거래나 `RECOVERY_REQUIRED`가 있으면 거부.
  이어서 기존 러너와 같은 계좌 잠금(`nh-overseas-demo-state/<계정>/account.lock`)을 잡고, REST 계좌가 포지션 0·미체결 0이어야 시작한다.
- 실행 중에는 30초마다 다시 확인하고, 다른 주문 소유자가 보이면 그 순간부터 신규 진입을 `ORDER_OWNERSHIP_OVERLAP`으로 막는다.

## 명령 (저장소 루트, `$py`는 week04 가상환경 파이썬)

```powershell
$env:NH_ENV = 'DEMO'
# 대회 당일: 기존 준비 단계 + H1/H3 실행기
.\week03\competition\scripts\competition_day.ps1 -Orders -H3
# 수동 실행 (preflight 후)
& $py -X utf8 -m week03.competition.event.runner --demo-orders --hypotheses H1,H3 --history <분봉 폴더> --llm-env week04/.env
# 주문 없이 관찰 / 모의 체결
& $py -X utf8 -m week03.competition.event.runner --hypotheses H1,H3 --history <분봉 폴더> --llm-env week04/.env
& $py -X utf8 -m week03.competition.event.runner --paper --hypotheses H1,H3 --history <분봉 폴더> --llm-env week04/.env
# 실제 Gamma 기록 재생 (주문 없음)
& $py -X utf8 -m week03.competition.event.replay --history <분봉 폴더> --discovery <discovery.json> --llm-env week04/.env
# 주문 경로 시험 (주입 이벤트, 전략 신호 아님, 1계약 진입 → 최대 90초 → 청산 → 대사)
& $py -X utf8 -m week03.competition.event.runner --demo-orders --h3-path-test MGC:LONG --history <분봉 폴더>
# 중단 / 복구
New-Item -ItemType File week03/competition/runtime/STOP
& $py -X utf8 -m week03.competition recover --demo-orders
```

실행 폴더 `runtime/h3demo-*/`: `signals.jsonl`(H1·H3 신호), `h3_decisions.jsonl`(시장별 매 분 판정과 WAIT 사유), `conflicts.jsonl`,
`transmission.jsonl`(Claude 요청·응답·지연), `orders.jsonl`, `fills.jsonl`, `positions.jsonl`, `risk.jsonl`, `summary.json`.
`summary.json`에는 가설별 거래·순손익(`by_hypothesis`), 확률 관측 시각→주문 시각(`observation_to_order`), H3 WAIT 사유 집계가 있다.

## 2026-11-12 검증 결과

결과 원본: `results/h3_e2e_20261112/`, `results/h3_replay_20261112/`.

주문 소유권 이관: 기존 H1 러너(`demo-20261112T064159-ccc7`)는 수정·재시작 없이 18:00:05에 스스로 끝났다(COMPLETED, 5거래, +197 USD, 포지션 0·미체결 0,
평가액 100,149.25). 그 뒤에야 새 실행기가 주문 권한을 가졌다. 시간 창은 이날 시험용 `config/e2e_20261112_evening.json`(18:08 시작, 19:10 진입 중단,
19:15 청산, 19:20 종료)이고 손실 한도·1계약·비용 게이트·상태기계는 기본값 그대로다.

| 단계 | 실행 | 결과 |
| --- | --- | --- |
| 1. 실제 Gamma 기록 재생 (주문 없음) | 17:05–18:03 KST 기록, MGC·MCL 각 56봉, 13개 시장 | 896회 판정 모두 WAIT (`A_NO_PROBABILITY_MOVE` 832, `A_NO_PAST_OBSERVATION` 64). 어느 시장도 10분 1%p를 넘지 않음. Claude 13회 호출, 16개 견해 중 13개 사용 가능, 실패 0 |
| 2. 가짜 브로커 | `tests/test_event_h3.py` 31개 | LONG, SHORT, WAIT 사유별, 중복 신호, H1/H3 반대, LLM 실패·지연, 오래된 관측, 거부, 부분 체결, STOP 파일, 소유권 겹침, 두 번째 소유자 시작 거부, REAL 거부 모두 통과. 경쟁 패키지 전체 143개 통과 |
| 3a. DEMO 주문 경로 (주입 이벤트, **전략 신호 아님**) | `h3demo-20261112T090815-9c77` MGC LONG | 3935.8 → 3937.2, 수수료 4, 순 +10 USD, 주문 2·확인 2, 대사 후 평탄 (평가액 100,159.25) |
| 3b. DEMO 주문 경로 (주입 이벤트, **전략 신호 아님**) | `h3demo-20261112T091020-369c` MCL SHORT | 85.36 → 85.39, 수수료 4, 순 −7 USD, 주문 2·확인 2, 대사 후 평탄 (평가액 100,152.25) |
| 3c. DEMO H1+H3 실시간 | `h3demo-20261112T091233-2c82`, 18:12–19:20 KST | COMPLETED. Gamma 135회 읽음, H3 판정 1,064회 모두 WAIT: `A_NO_PROBABILITY_MOVE` 1,061, `CD_LLM_VIEW_PENDING` 1, `E_FUTURES_NOT_CONFIRMING` 1, `A_MOVE_NOT_FRESH` 1. H3 주문 0. H1 SHORT 신호 4 → MCL 거래 2 (STOP −15, TRAILING_STOP −5, 순 −20 USD), 1개는 보유 중이라 차단, 1개는 청산 시각이라 차단. H1/H3 충돌 0, 소유권 겹침 0. Claude 60회(예산 상한), 실패 0, 약 0.62 USD. 19:20 REST 포지션 0·미체결 0, 평가액 100,132.25 |
| 3d. 단일 소유자 | 3c 실행 중 | 두 번째 H3 실행기는 `ORDER_OWNERSHIP_CONFLICT:<pid>`로, 기존 러너 경로는 계좌 잠금으로 시작 거부. 둘 다 주문 0 |

유일하게 A~D를 통과한 사례: 18:13–18:14 "US-Iran Hormuz Agreement by December 31?" YES 확률이 2%p 하락. Claude는 이 시장의 YES 상승을 MCL SHORT로
봤으므로 기대 방향은 MCL LONG이었지만, 같은 창의 MCL 완료 봉이 오르지 않아 E에서 멈췄고 다음 분에는 변화가 5분보다 오래되어 A에서 멈췄다.

운영 주의: Claude 호출 예산 `llm.max_calls` 60은 18:56 KST(시작 44분 뒤)에 바닥났다. 견해는 Claude가 정한 유효시간이 지나면 다시 요청하기 때문이다.
그 뒤로는 새 견해가 없어서 유효시간이 지난 시장은 CD에서 WAIT한다. 15:00–18:00 하루를 덮으려면 약 240회(약 2.5 USD)가 필요하다.

평가액 연쇄: 100,149.25 → +10 → 100,159.25 → −7 → 100,152.25 → −20 → 100,132.25 (모든 단계 REST 평가액과 일치).

**판정.** 주문 경로·소유권·청산·대사는 실제 DEMO에서 동작했다. H3가 실제 Polymarket 신호로 DEMO 주문을 낸 적은 아직 없다. 이날 관측한 13개 시장은
1시간에 1~2%p밖에 움직이지 않아 조건 A를 거의 넘지 못했다. H3의 예측력은 **UNVERIFIED**이며, 확률이 크게 움직이는 날의 기록이 쌓여야 검증할 수 있다.
