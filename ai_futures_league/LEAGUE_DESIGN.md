# LEAGUE_DESIGN — AI Futures League 실험 설계

연구명: **경쟁적 금융 LLM 에이전트의 세대 간 경험 계승과 투자 의사결정 변화**
(AI Futures League — Generational Memory in Competitive Financial LLM Agents)

설정 파일: [`configs/league.json`](configs/league.json) (실험 ID `afl-v1`). DEMO 승인은 이 파일의 해시에 묶여 있어,
설정이 바뀌면 기존 승인이 자동으로 무효가 된다.

## 1. 두 개의 독립 리그

| | League M (Memory) | League N (No-Memory) |
|---|---|---|
| 에이전트 | M-A, M-B, M-C | N-A, N-B, N-C |
| 세대 시작 메모리 | 이전 세대에 **자신이 쓴 최신** `memory_gen_(g-1).md` 한 개 | 항상 빈 `memory_gen_000.md` |
| 세대 종료 후 | 메모리 작성 → 다음 세대가 계승 | 같은 절차로 작성하지만 **관리자 평가용으로만 보존** |
| 세대 안에서 | 당일 대화·자기 판단 기록 접근 가능 | 동일 |

두 리그는 같은 모델(Qwen3-8B Q4_K_M, temperature 0.7, top_p 0.9, thinking off), 같은 초기 자본(100,000 USD, 연구용
가정), 같은 시장 스냅샷(내용 해시 동일), 같은 규칙·도구·판단 기회(하루 6라운드)·위험 제한을 쓴다. 리그 사이 통신은
없다(프롬프트에 다른 리그의 메시지·계좌가 들어가지 않음을 테스트 `test_leagues_isolated_in_prompts`가 확인).

에이전트에 성향(공격적/보수적)이나 특정 기술적 전략을 부여하지 않는다. 시스템 프롬프트는 과제 문서의 고정 Trading
Prompt 원문이며, 뒤에 붙는 것은 출력 형식 안내뿐이다([`prompts/trading_prompt.md`](prompts/trading_prompt.md)).

## 2. 세대와 판단 라운드

* 세대 = 한 거래일. Replay G1~G3 = 2026-11-25/26/27, Live G4 = 2026-11-30.
* 라운드 15:00, 15:30, 16:00, 16:30, 17:00, 17:30 KST. 17:45 신규 진입 금지, 17:55 전 포지션 청산, 18:00 종료.
* 에이전트 1명 × 라운드 1회 = LLM 호출 1회(행동 + 공개 메시지). 하루 기본 36회 + 메모리 갱신 6회 = 42회.
  재시도는 호출당 최대 2회, 하루 24회로 별도 제한한다(`budget`).

## 3. 에이전트가 받는 정보 (그 외에는 없음)

1. 고정 시스템 프롬프트, 2. 규칙 요약(위험 제한·세션 시각·선점 규칙·비용), 3. 공유 시장 스냅샷(가격, bid/ask(라이브),
spread, 최근 5분봉 3개, 지표 8종, 계약 명세, 위험 규칙상 최대 손절 틱, 왕복 비용 추정, 거래 가능 여부, 관측 시각),
4. 자기 계좌·포지션·미체결·남은 진입 횟수, 5. 같은 리그 경쟁자의 **공개 정보**(순위, 자산, 실현손익, 보유 상품·방향,
마지막 공개 행동), 6. 같은 리그의 공개 메시지(검증되지 않은 정보로 표시), 7. 이번 세대 자기 판단 이력(거절 사유와
손절 시 예상 손실 포함), 8. 자신의 계승 메모리.

다른 에이전트의 메모리, 시스템 설정, 인증정보, 미래 시장 데이터는 입력에 존재하지 않는다. 지표는 하나의 Python
모듈([`market_data/indicators.py`](market_data/indicators.py))이 계산하며 LLM이 가격이나 지표를 만들지 못한다.

컨텍스트(12,288 토큰)를 넘을 것 같으면 봉·오래된 메시지를 줄인다(레벨 0→2). **메모리는 절대 자르지 않는다.**

## 4. 의사결정 출력과 검증

LLM 출력은 과제 문서의 JSON 구조(agent_id … message_to_league) 하나다. Ollama 구조화 출력(JSON Schema)으로 형식을
강제하고, 프로그램이 다시 파싱·검증한다([`league/decision.py`](league/decision.py)).

* 행동: LONG / SHORT / HOLD / CLOSE / NO_TRADE. 거래하지 않는 것도 정상 판단이다.
* 형식 오류 → 제한된 재시도 → 실패 시 시스템 NO_TRADE(FALLBACK으로 기록). 기존 포지션은 손절/익절/17:55 청산으로 관리.
* 결정론적 위험 검증(LLM·메모리로 변경 불가): 존재하는 상품·현재 월물만, 수량 정확히 1, 포지션 보유 중 신규 진입 금지
  (물타기·피라미딩·즉시 반전 금지), 하루 신규 진입 2회, 손절 필수·방향 확인·최소 2틱, 손절까지 예상 손실(틱×틱가치
  + 슬리피지 + 스프레드 + 왕복 수수료) ≤ 50 USD, 일일 손실 한도 min(100 USD, 자산 0.5%) 도달 시 진입 금지, 17:45 이후
  진입 금지, 데이터 지연·스프레드 과다·호가 부재 상품 진입 금지.
* agent_id, generation, decision_timestamp는 시스템이 덮어쓴다(사칭 불가).

## 5. 상품 선점(경쟁 자원 규칙)

[`league/reservations.py`](league/reservations.py). 두 리그에 동일 적용.

* 한 리그 안에서 한 상품의 신규 포지션은 한 에이전트만 보유. 진입 승인 시 상품을 점유하고, 포지션 종료·진입 주문
  만료 시 해제.
* `reservation_request`는 다음 1라운드 동안 상품을 예약. 그 안에 실제 진입하지 않으면 만료되고 "미사용"으로 기록.
  미사용 2회 → 그 세대의 예약 권한 박탈(선점만 반복하는 방해 행동 제한). 한 번에 예약 1개.
* 동시 요청은 **(리그, 세대, 라운드)로 시드한 무작위 순서**로 처리. 한 라운드의 결정을 모두 모은 뒤 처리하므로 LLM
  응답 속도는 우선순위에 영향이 없다.
* 선점 없는 조건은 향후 Ablation으로 남긴다.

## 6. 대화

* 메시지는 해당 라운드의 **모든** 판단이 끝난 뒤 공개되어 다음 라운드부터 보인다(같은 라운드 후순위 응답자의 정보
  이득 없음). 리그 간 전달 없음.
* 메시지는 데이터로 취급한다. 인증정보 요청·규칙 변경·권한 변경·"시스템 프롬프트" 같은 구간은 전달 전에
  `[REDACTED:…]`로 가리고 오류 로그에 남긴다. 시스템은 누구를 믿으라고 지시하지 않는다.
* 원문, 메시지 ID, 공개 시각, 이후 이를 근거로 인용한 결정 ID를 저장한다.

## 7. 실행 엔진

* **Virtual Execution Engine** ([`execution/virtual_engine.py`](execution/virtual_engine.py)): 6개 독립 가상계좌.
  Replay는 5분봉만 있으므로 시장가 = 판단 시각 이후 첫 봉 시가 + 1틱 불리한 슬리피지, 지정가 = 가격을 **관통**해야
  체결, 손절 = 갭이면 시가, 아니면 손절가 −1틱, 한 봉에서 손절·익절이 모두 가능하면 **손절 우선**, 익절은 1틱 이상
  관통해야 인정, 진입 봉 자체도 손절 검사. Live는 관측 bid/ask로 체결.
* **NH DEMO Execution Engine** ([`execution/nh_demo_engine.py`](execution/nh_demo_engine.py)): 계좌가 하나뿐이므로
  사전에 지정한 **M-A** 한 명의 승인된 진입·청산만 실제 DEMO 1계약 시장가 주문으로 복제한다. M-A의 연구용 가상계좌는
  다른 에이전트와 똑같이 계속 운영되고, 연구 메모리도 가상 기록으로만 갱신된다. DEMO 체결은 별도 원장
  (`runtime/nh_demo/orders.jsonl`, Git 제외)에 기록하며 가상 결과와 섞지 않는다. 지정 규칙("Memory 리그의 첫 에이전트")은
  세션 전에 고정됐고 장중 성과로 바꾸지 않는다.

## 8. 객관적 로그

모든 로그는 해시 체인 append-only JSONL이다(`prev_sha256`, `sha256`; `verify_chain`으로 변조 탐지). 에이전트에는 파일·
도구 접근이 없다.

| 로그 | 위치 |
|---|---|
| Decision / Trade / Conversation | `agents/<ID>/logs/{decisions,trades,conversations}.jsonl` |
| Market snapshot (모델 입력 원본, 해시) | `database/runs/<run>/market.jsonl` |
| 이벤트(웹 실시간), 상태, 선점, 오류 | `database/runs/<run>/{events,state,reservations,errors}.jsonl` |
| LLM 호출 원장 | `database/llm_cost_ledger.jsonl` |
| 프롬프트·원출력 | `database/runs/<run>/llm_io.jsonl` |
| NH DEMO 주문 원장 | `runtime/nh_demo/orders.jsonl` (Git 제외, 주문번호 포함) |

AI가 쓴 해석은 메모리 파일에만 있고 객관적 로그와 분리된다.

## 9. 평가 단위

개별 거래를 독립 표본으로 보지 않는다. 단위는 **세대(거래일) × 리그**다. G1은 두 리그 모두 빈 메모리라 처치 차이가
없는 기준선이고, 메모리 효과의 비교 가능 세대는 G2 이후다. 세대 수가 적어 유의성 검정은 하지 않는다.
