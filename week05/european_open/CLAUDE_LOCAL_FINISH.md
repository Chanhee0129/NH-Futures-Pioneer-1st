> **V2 검증 패치 안내:** 이 문서는 최초 구현 지시문입니다. Holdout 게이트, LLM Train 통계, 고정/LLM 후보 예산 처리는 현재 코드와 `V2_CORRECTIONS.md`가 우선합니다. 초기 문서에 Test Set을 조기 소비하거나 평가 결과를 완성이라고 주장하도록 읽힐 부분이 있으면 무시하세요.

# Claude Code 실행 지시 — European Open Price Discovery × Man AHL형 Auto Research

## 목표 및 출발점

기존 NH Futures Pioneer 저장소 `Chanhee0129/NH-Futures-Pioneer-1st`, 기준 브랜치 `feat/week05-uk-cpi-20261118-live`. 제공된 ZIP의 `week05/european_open/` 파일은 OpenAI 측에서 **실제 저장소 ZIP을 검토해 만든 독립 연구 모듈**이며, 현재의 실제 NH 온프레미스 데이터와 LLM 호출을 검증한 최종 완성품은 아니다.

요구사항: **유럽 개장 MGC 연구 데이터 확보 → LLM이 연구 가설/전략 파라미터 생성 → Quant가 실제 역사 데이터 백테스트 → 검증 결과로 기각/선정 → 실제 LLM이 최종 판단하는 별도 거래 정책 설계 → NH DEMO 연동의 승인 게이트 마련**. Man AHL AlphaTrend 공개 원리를 참고한다. 실제 Man Group 내부 시스템/코드를 사용한다고 주장하지 않는다.

중요: 현재 다른 Claude/프로세스가 2026-11-18 16:00 영국 CPI 실시간 수집을 수행한다. 라이브 수집기 PID, 데몬, 네트워크 연결, `week05/live_cpi`, 기존 config/runtime 원본 및 Week03 프로세스를 절대 변경하거나 중단하지 말 것. 실행 중인 NH 실시간 WebSocket을 공유하지 말 것. 신규 DEMO/실계좌 주문 금지. 새로운 worktree와 브랜치 `feat/week05-european-open-alphatrend`를 사용한다. 15:30~16:00에는 기존 CPI 동작을 방해할 수 있는 작업·NH 폴링을 하지 말 것.

## 단계 0. 환경과 제공 코드 검증

1. ZIP 신규 코드 `week05/european_open/`을 독립 worktree에만 설치. 현재 사용자 미커밋 변경과 `.env` 파일 보존.
2. `python -m pytest -q week05/tests week05/european_open/test_european_open.py` 실행. 최소 기존 Week05 테스트와 신규 테스트 모두 통과해야 한다.
3. `python -m week05.european_open.sample_data --out week05/european_open/runtime/synthetic --days 125` 후 `python -m week05.european_open.run_research ... --provider none`을 실행해 **합성 데이터 전용** 입출력 통과 확인. 합성 데이터를 실제 백테스트·OOS 성과로 보고하지 말 것.
4. `week05/european_open/README.md`의 `91봉`, `market_available_at_utc`, `contract_verified`, `macro_calendar_verified` 요구사항을 검토한다.
5. 우선 현재의 raw 데이터가 들어 있는 `week05/runtime/dataset.json`, NH 계약 마스터, Week05 원시 파일의 위치·용량을 점검하고, 별도 사본만 읽는다. 기존 라이브 러너 상태 파일은 절대 수정하지 않는다.

## 단계 1. 실제 역사 데이터 수집·검증 — P0

**실제 데이터 없이는 어떤 연구 결과도 GO로 표시하지 않는다.**

- 상품: MGC(마이크로 금) 위주. 현재 MGCZ26이 아닌 과거 시점별 실제 활성 월물을 확인하고, rollover/expiration/거래량/스프레드를 대조. 체결 가격은 원계약가를 사용하고 backadjusted 연속선물 가격으로 체결시키지 않는다.
- 우선 80일의 기존 MGC 유럽 개장 descriptive 연구 표본을 재현하고 누락 52세션의 원인을 점검한다. 이후 1~2년 이상으로 확대하며 시간순 미사용 세트를 확보할 것.
- 날짜별 런던 개장 08:00 `Europe/London`을 사용. 한국 기준 서머 16:00, 겨울 17:00. 런던 증권거래소 정규 휴장/조기폐장/특별장 검증.
- 각 개장일 `07:30–09:01 London` 총 91개 연속 완성 1분봉 확보. 15초 초과 지연(가능시), 누락, 중복/충돌, 타임스탬프 라벨, 거래량 결측, stale bid/ask, 원시 데이터 공급자·허용 라이선스 조사.
- 1분봉의 `market_available_at_utc`는 **당시 이용 가능했을 시점**으로 재현하되, 다운로드 시각을 소급하지 않는다. NH 분봉 자체에 이것이 없으면 실제 거래소 시각·과거 체결 로그·실시간 교차검증으로 별도 재현 시계열 구축. 해당 검증 없으면 `timestamp_verified=false`, 점수 산출 금지.
- `sessions.csv`의 각 일자 활성 월물·휴장 달력·경제 이벤트 캘린더는 출처 검증 후만 true. 가격 변동성에 영향을 준 영국 CPI·소매판매·미국 CPI/고용·FOMC 등 개장 전후 경제 발표일을 표기하고 비교에서 층화한다.
- 유료 Databento/CME 데이터가 필요하면 요구 날짜·호가 스키마·예상 비용을 먼저 보고하고 승인 없이 구매하지 않는다. 다른 Claude의 NH 실시간 quota 사용 금지.
- 이벤트/날짜별 데이터 적격 결과표를 CSV와 JSON로 저장. 누락 이벤트를 가상 바/보간으로 채우지 마.

## 단계 2. 실제 가격 기반 가설 검증 — P0

기존 신규 모듈 전략은 다음 두 가지가 있다.

- H1 개장 범위 돌파 지속 (`opening_breakout`).
- H2 개장 범위 이탈 실패 후 반전 (`failed_breakout_fade`).

같은 날짜·같은 계약으로 `B0 아무 거래 없음`, `B1 고정 opening breakout`, `B2 volume/volatility 필터/리스크 조건`, `B3 LLM 제안 후보`를 동등한 거래 기회·비용 조건에서 비교한다.

정량적 검증:
- 체결은 신호가 확정되고 처리된 후의 다음 실행 가능한 시점, 절대 신호 봉의 종가/이미 지나간 다음 봉 시가 금지.
- 실제 NH 수수료 확인 전에는 비용 시나리오를 가정으로 명시. 수수료·스프레드·슬리피지와 비용 스트레스(2x/4x)를 모두 비교.
- MGC 1계약, 최대 하루 1회, 시간청산/손절/익절. 동일 OHLC 봉에서 stop/take 동시 충족은 stop 먼저.
- Profit/Loss, 거래당/세션당 평균 손익(무거래일 0 포함), MDD, 거래 수, 회전율, 평균 비용, 시간대·계절·경제 발표일 별 성과 분리.
- 리밸런싱 강제수요라고 주장하지 말 것. 유럽 참여자의 가격 발견·유동성 변화는 검증 전 가설일 뿐.
- 런던 현지 **07:00, 09:00 등 동일 지표의 시간대 placebo**, 뉴욕 개장 등 대조 구간과 견고성을 비교. 가격반응이 08:00에서 유일한지 아닌지 확인.
- 매개변수 5개 이상 동시 탐색은 다중검정 위험이 크므로 후보 수·연구 예산과 검증 프로토콜을 사전에 제한.

## 단계 3. Man AHL형 연구 에이전트 — P0

현재 `research_agent.py`에는 OpenAI/Anthropic **실제 호출 선택 기능**과 JSON-schema 제한, 미지원 전략 금지, 제안별 SHA·사용량 기록이 구현돼 있다. `--provider none`은 실제 LLM 호출 0회라는 점을 그대로 유지한다. 다음을 완료할 것.

1. 유효한 과거 데이터가 30세션 이상 확보된 뒤 자격증명과 모델 이름을 확인하고 **실제 LLM 호출**. 2~3개의 독립 제안 라운드에서 서로 다른 가설을 2~4개씩 생성. 모델 결과를 stdout 예시/하드코딩으로 속이지 말 것.
2. 연구 노드 구조 `HYPOTHESIS → CANDIDATE_SCHEMA → SIGNAL_VALIDATION → TRAIN_BACKTEST → VALIDATION_VETO → SYNTHESIS → HOLDOUT_ONCE`로 실행. 각 노드 입출력, 실패, 토큰/비용, 해시, 실행 시각 보존. 코드를 임의 실행하지 못하게 제한된 전략 템플릿으로 시작하고, 신규 전략군은 테스트·리뷰 후 화이트리스트로 확장.
3. LLM에게 validation/test 수치, 미래 기간 개별 가격, 사후 발굴한 이벤트를 미리 제공하지 않는다.
4. Train(60%)에서만 여러 후보를 연구·선택하고 validation(20%)으로 기각. Test(20%)는 독립 holdout으로 봉인하며, **후보와 기준선이 동결된 뒤에만 `--consume-test-once`로 1회 평가**. 출력 폴더를 바꿔 반복 최적화하지 말 것.
5. 후보 간 상관·중복을 검증하고 LLM 성능을 사전 등록 고정 후보와 동일 검색 예산으로 비교. LLM이 더 많은 후보를 생성해서 우연히 이기는 효과를 제거.
6. 모델이 부정적 결과를 받아들이는지 테스트. 손실 후보를 우수하다고 판단하면 FAIL. 합성 테스트 성공을 실제 전략 성과라고 말하면 FAIL.
7. 검증되지 않은 기대수익을 임의로 구성하여 `EdgeEvidence`를 통과시키지 마.
8. 최종 보고서의 모든 손익은 원시 거래기록과 재계산해 대사. 실제 거래가 없으면 `real_orders=0` 및 `simulated=true` 필수.

## 단계 4. NH 실시간·LLM 결정과 연결 준비 — P1 (데이터/OOS 선행)

검증된 전략이 나오는 경우에만 별도 실행 브랜치에서 진행한다.

- 이미 존재하는 `week05/execution/engine.py`, `week05/llm/engine.py`, `week05/models.py`와 새 유럽 개장 전략형식을 호환되게 연결. 기존 후보 타입의 전략 이름을 다른 의미로 속여 매핑하지 말 것. 안전한 새 타입/검증/저널/거래 전제조건을 추가한다.
- 실제 실시간 LLM은 SHADOW가 아니다. 시간·뉴스·경제지표·유동성·전략 후보를 보고 진입/관망/방향/조기청산을 선택하여 **실제 주문 승인 여부에 영향을 주는** 정책 노드로 구현한다. 계좌 위험 한도, 데이터 신선도, 검증된 OOS 에지의 독립 차단을 모델이 우회하지 못하게 한다.
- 단, 모델이 검증된 시장 후보를 전혀 갖지 않으면 임의 매매하지 않으며, LLM 판단 0회/WAIT 모두 정상 연구 결과로 보고. 실제 확률/expected PnL 근거 없이 `confidence 4/5`를 승률 80%처럼 사용하지 않는다.
- 먼저 fake broker와 DEMO 분리된 통합 시뮬레이션으로 1회 이상 LONG/SHORT/WAIT/EXIT/실패시 fail-closed, 중복 주문, 체결 지연·미체결, 세션 종료, 0잔고·0미체결, 토큰 실패·복구 시험.
- NH 실제 DEMO 주문은 사용자 별도 승인, 브로커 주문 가능 계약 수, 실시간 안전 장치, 이전 OOS 통과 후 별도 단계에서 수행할 것. 실계좌 사용 금지.

## 단계 5. 검증·보고·Push

- 원본 사용자 수정/라이브 수집기/이전 주차 코드 보존.
- 테스트: `python -m pytest -q week05/tests week05/european_open/test_european_open.py` 및 추가 통합 테스트.
- 실제 출처 원시 가격 기록은 라이선스와 `.gitignore` 정책에 따라 GitHub 제외. 모델 비밀키·계좌 ID/인증 정보 제외.
- 기능별 완료 판정 `DATA_GO / RESEARCH_GO / OOS_GO / LLM_GO / PAPER_GO / ORDER_GO`를 별도 표로 제공.
- `NO_GO`가 나온 이유를 타입·날짜·실제 데이터 결측·예상 비용·교정 방법으로 보고.
- 연구 코드·테스트·문서·재현 가능한 작은 샘플(라이선스 허용 범위)만 신규 브랜치에 커밋/Push, 원격 SHA 확인.

## 금지

- 기존 16:00 CPI 수집기 재시작·중단·프로세스 종료·분봉 파일 덮어쓰기.
- 모델이 만들지 않은 제안을 실제 LLM 생성으로 표시.
- 과거 단일 MGCZ26으로 모든 월물을 검증했다고 주장.
- 임의 채움·미완성 봉·lookahead·수수료 0을 정식 성과에 혼합.
- SHADOW만 붙여 놓고 실제 LLM 거래 권한이 있다고 주장.
- 과거 검증 없이 DEMO나 실제 계좌로 주문.

가능한 만큼 코드 수정·검증·Push까지 수행하되, **과거 데이터·수수료·계좌 인증·전략 엣지가 없는 부분은 완료라고 꾸며내지 말고 명확히 BLOCKED로 남겨.** 최종 보고에는 실제 명령어, 확인한 로그 위치, 원격 SHA를 포함할 것.
