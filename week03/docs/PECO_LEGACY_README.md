> 보관 문서: 기존 모듈·설정 기반 PECO 버전의 설명과 당시 검증 기록입니다. 현재 실행 규칙은 [현재 README](../README.md)와 [RUN_GUIDE](../RUN_GUIDE.md)를 따릅니다.

# PECO — 정치적 기대 기반 원유 선물 이벤트 거래

**단일 파일 실행:** [run.py](../run.py) · [실행 명령과 전체 매매 규칙](../RUN_GUIDE.md).
2026-11-03 추가한 독립 실행 경로이며 아래의 기존 `src/`·설정 기반 구현과 별개다.
기본 수집 모드, `--mode demo`에서 해외 모의 1계약 주문을 실행한다.
2%포인트·30/45틱은 검증되지 않은 실험 설정이며 실제 MCL 체결 검증은 별도로 필요하다.

NH선물 REST API Pioneer 1기 · 3주차
기준일 **2026-11-02 KST** · 제출 기한 **2026-11-06 23:59 KST**

**종합 PARTIAL: Research Implementation PASS / Data Verification PARTIAL / 실제 Execution Verification BLOCKED. 실제 PECO MCL 주문·체결 0건.** 11월 3~5일 실제 결과는 아직 존재하지 않는다.

## 1. 프로젝트 개요

Polymarket의 정치적 기대 변화가 원유 선물의 거래 가능한 정보인지 탐색한다. **상원 확률만으로 진입 방향을 정한다.** 원유 이동평균·돌파·추세·RSI·MACD·ATR 방향 확인은 PECO 진입 경로에서 사용하지 않는다. 가격은 호가·체결·비용·손익·위험 관리에만 사용한다.

제출 범위는 S0 무거래, S1 정치 확률, S2 LLM Shadow다. [EIST-OIL Legacy](LEGACY_EIST_README.md)와 기존 결과를 보존했다. 이전 P0~P4·Granger·적정가격 구현은 [별도 연구 확장](PECO_RESEARCH_EXTENSIONS.md)으로 남기고 기본 실행에서 제외했다. week02 코드·결과는 수정하지 않았다.

## 2. 연구 동기 및 정치경제적 가설

민주당 상원 장악 기대 상승 → 행정부의 정치적 압박 → 대이란 강경 대응 기대 → 공급 차질 우려 → 원유 상승이라는 경로를 가정한다. **각 연결고리는 검증되지 않았다.** 상원 확률을 이란 공격 확률로 해석하지 않는다.

선거 후 대이란 대응 가능성이 논의됐다는 AP(2026-10-28)·Reuters(2026-09-02) 보도는 확인했다. 이는 확정된 군사 결정이나 정당별 상원 확률의 효과를 입증하지 않는다. [AP](https://apnews.com/article/trump-iran-strikes-midterm-elections-c7df622f1e87de6035173be8fb8c4add), [Reuters](https://www.reuters.com/world/trump-aides-fearing-midterm-rout-push-keep-iran-war-quiet-now-2026-09-02/)

**“공화당이 패배하면 이란을 공격하겠다고 트럼프가 직접 말했다”는 정확한 원문은 확인하지 못했다.** 이를 사실로 사용하지 않는다. 뉴스는 접근 가능한 제목·본문 발췌 범위에서 검토했으며 전체 기사 확보를 주장하지 않는다.

## 3. 선행연구 및 관련 보고서

- **Dallas Fed, Kilian·Plante·Richter, 2024-05-28:** 공급 차질이 실현되기 전에도 그 가능성의 변화가 유가와 경제에 영향을 줄 수 있다. 의회 기대→군사행동의 증거는 아니다. [연구](https://www.dallasfed.org/research/papers/2024/wp2403)
- **Federal Reserve, 2026-10-09:** 분쟁기 선물가격에는 편의수익·위험 프리미엄 등이 반영된다. 유가 상승과 선물 매수의 양의 기대수익은 같은 명제가 아니다. [FEDS Note](https://www.federalreserve.gov/econres/notes/feds-notes/convenience-yields-risk-premiums-and-the-interpretation-of-oil-futures-prices-during-geo-conflict-20261009.html)
- **Kim et al., ACL 2026, 이용재 교수 공동연구:** Kalshi Economics 예측시장 사이의 통계적 선행·후행 후보를 LLM의 메커니즘 평가로 걸러 거래 결과를 비교했다. PECO는 정치 예측시장→상품 선물이라는 별도 가설이다. 원 논문 성과 재현·Granger 인과 증명을 주장하지 않는다. 이번 제출에서 정식 Granger 분석은 제외했다. [LLM as a Risk Manager](https://aclanthology.org/2026.acl-industry.68/), [공개 원문](https://arxiv.org/html/2602.07048v1)
- **Stop-loss Adjusted Labels, FRL 2023:** 종료 시점의 방향과 손절 반영 결과가 다를 수 있음을 참고했다. PECO는 방향 해석과 청산 손익을 분리하며 ML 학습은 하지 않는다. [논문](https://doi.org/10.1016/j.frl.2023.104285), [코드](https://github.com/Yoontae6719/Stop-loss-adjusted-labels)

공개 원문·코드와 공식 연구 설명을 검토했다. 타 연구의 성과를 PECO 성과로 전용하지 않는다.

## 4. NYMEX MCL 상품 명세

| 항목 | 값 |
|---|---|
| 거래소·상품 | NYMEX / CME Globex Micro WTI Crude Oil Futures |
| 표준·NH 코드 / 월물 | MCL / MCLZ26 / 2026년 12월 |
| 승수 | 100 barrels |
| 틱 크기·가치 | 0.01 USD/barrel · 1 USD |
| 통화·결제 / 수량 | USD · 현금결제 / 최대 1계약 |

[CME 안내](https://www.cmegroup.com/markets/energy/crude-oil/micro-wti-crude-oil.contractSpecs.html), 저장소의 NH 해외선물 API 명세와 현재 마스터를 대조했다. NH 조회 만기·최종결제일은 **2026-11-19**다. 정확한 최종 거래시각을 추정하지 않고 **11/19 00:00 KST부터 진입 금지**한다. 주문 전 다시 조회한다.

환경은 Windows PowerShell, Python 3.10.11, NH 해외선물 **모의** REST API다. MESZ26의 과거 체결을 MCL 증거로 사용하지 않는다.

## 5. Polymarket 상원·하원 예측시장

| 역할 | 시장 | 확인한 ID | 사용 |
|---|---|---|---|
| 주력 | [Senate](https://polymarket.com/event/which-party-will-win-the-senate-in-2026) | event 32224 / market 562793 | 민주당 상원 장악 확률, S1 방향 |
| 보조 | [House](https://polymarket.com/event/which-party-will-win-the-house-in-2026) | market 562802 | 관측·추가 분석만 |

전체 token ID·질문·판정 규칙·selection hash는 [시장 정의](../results/peco_discovery_20261102/selections.json)에 있다. Democratic 사건의 Yes outcome을 직접 매핑했다. 정의·토큰 변경 시 자동 대체하지 않으며 양원 확률을 곱하지 않는다.

Gamma는 메타데이터용이다. 자동 거래 확률은 공식 CLOB의 검증된 bid/ask midpoint만 허용한다. **11/2 18:42 KST에도 양쪽 /book은 HTTP 451이었다.** 법적·지역적 원인은 단정하지 않는다. VPN·프록시 우회 없이 451에서 반복 요청을 중단한다. Gamma 표시가격을 CLOB 호가로 대체하지 않는다.

event/market/token ID, 역할, 질문·판정 규칙, 상태, bid/ask/midpoint, 제공 시 거래량·유동성, provider/receive 시각, 품질, selection hash를 저장한다. 반복 업데이트로 신선도를 갱신하지 않는다. stale 30초, 확률 spread 0.04 초과, 잘못된 토큰·종료·정산·미래·역전 시각은 차단한다.

REAL_VERIFIED는 검증된 **개별 관측**, HISTORICAL_RESEARCH는 출처·당시 이용 가능 시각을 검증한 과거 자료, SYNTHETIC은 가상 자료다. 혼합하지 않는다. MANUAL_SNAPSHOT은 수집자·시각·공식 URL·시장·토큰·원본 증빙 hash를 기록하는 HISTORICAL_RESEARCH 경로이며 자동 주문·기준확률 소급에는 사용할 수 없다.

## 6. H+ / H− / H0

| 가설 | 해석 | 처리 |
|---|---|---|
| H+ | 정치적 압박·강경 대응·공급 위험 증가 가능성 | 실제 모의 실행의 사전 선언 방향 |
| H− | 의회 제약·외교 타협·공급 위험 감소 가능성 | 오프라인 방향 반전 |
| H0 | 추가 예측력 없음 | 방향 0, 신규 진입 없음 |

BROKER_DEMO는 S1 + H+만 허용한다. 성과를 보고 방향을 바꾼 뒤 사전 성과로 보고하지 않는다.

## 7. 정치 확률 기반 매매 규칙

    delta_p = p_senate_dem(t) - p_ref
    delta_p >= +0.05 → LONG 후보
    delta_p <= -0.05 → SHORT 후보
    그 외           → 신규 진입 없음

0.05는 최적화되지 않은 사전 선언 값이다. 단계별 기준시각 **±30초**, 수집 시작 후 실제 수신한 유효 관측으로만 reference를 고정한다. 원본·capture 시각·수집 시작시각·단계 hash를 검증한다. 뒤늦은 데이터를 소급하지 않는다.

동일 임계 구간은 같은 signal ID다. 소비한 신호는 재진입하지 않는다. |delta_p| < 0.03 복귀 후 새 crossing을 허용하고 청산 후 **30분 cooldown**을 둔다. 반대 신호는 청산 우선이다. 하원은 진입 방향에 사용하지 않는다. S0는 0손익, S2는 S1 후보의 관찰 경로다.

[신호 엔진](../src/strategy/phase_signals.py), [다중 시계열](../src/strategy/political_features.py), [기본 설정](../config/peco.yaml).

## 8. 11월 3~5일 이벤트 운영 설계

내부 UTC, 아래 표 KST. 11/1 미국 DST 종료는 ZoneInfo로 처리한다. CME 점검·주말·재개 blackout, NH 허용시간을 별도 검사한다. 08:00~08:15 신규 진입을 막는다.

| 단계 | 운영일 | 기준시각 ±30초 | 진입 창 | 청산 시작 / 목표 |
|---|---|---|---|---|
| Pre | 11/3 | 11/2 18:00 | 08:15~19:25 미만 | 23:25 / 23:30 |
| Election | 11/4 | 11/3 23:00 | 08:15~19:25 미만 | 23:25 / 23:30 |
| Post | 11/5 | 11/4 23:00 | 08:15~19:25 미만 | 23:25 / 23:30 |

19:25 cutoff는 4시간 보유·청산 여유를 위한 값이다. 23:30 미청산은 수동 대응 위험 상태이며 프로세스 종료를 청산 성공으로 표시하지 않는다.

**Pre 기준확률은 11/2 18:00에 확보되지 않았다. 현재 정책에서 11/3은 NO_VALID_SIGNAL, 관측만 가능하다.** 기준시각·임계값을 바꿔 거래를 만들지 않는다. 후속 기준도 실제 수신에 성공해야 유효하다. 투표소 종료 예정시각과 실제 개표 발표시각을 구별하며, 수신한 개표 자료 없이 결과 시각을 생성하지 않는다. 시장 정산·폐쇄 후 신규 진입은 중단한다.

## 9. NH선물 REST API 구현

[정치 실행 어댑터](../src/execution/political_demo.py)가 기존 DemoExecutor를 재사용한다. intent 영속화, 응답 유실 복구, 주문·체결·잔고 대조, 단일 writer, 재시작 복구를 유지하고 주문 직전 후보·호가·위험을 재검사한다.

REPLAY가 기본이다. SIMULATE/읽기 전용과 BROKER_DEMO를 구별한다. 실제 주문에는 명시적 실행 플래그, 깨끗한 커밋·사전 freeze, 고정 시장 정의, 실제 확률·reference, 계좌·계약·세션·시각 검증이 모두 필요하다. 실계좌 호스트는 차단하며 Polymarket에는 주문하지 않는다.

기존 NH 분봉 시각 게이트도 보존했다. 분봉이 방향을 정하지는 않지만 현재 **bar_clock_not_verified**는 실행 차단 사유다. 증빙 없이 VERIFIED로 변경하지 않는다.

## 10. LLM Semantic Risk Manager

[SemanticValidator](../src/llm/semantic_validator.py)는 H+/H−, 공식 정의, 기준·현재 확률, 후보 방향, 당시 발표·수신된 문서만 검토한다. 문서 없음·미래 자료·오래된 뉴스는 ABSTAIN 또는 제외한다.

Provider는 Disabled / Mock / OpenAI-compatible HTTP다. 기본 disabled이며 외부 API 또는 로컬 vLLM은 아래 프로세스 환경변수로 연결한다. week02/.env를 자동 로드하지 않고 키를 Git에 넣지 않는다.

    LLM_ENABLED=false
    LLM_BASE_URL=
    LLM_API_KEY=
    LLM_MODEL=
    LLM_TIMEOUT_SECONDS=20

검증되지 않은 Structured Output·temperature 옵션은 보내지 않는다. 기본 /chat/completions 응답을 로컬 Schema로 검증한다. **이번 검증은 Mock·HTTP Mock이며 외부 실제 모델 호출은 하지 않았다.**

필수 JSON 필드는 hypothesis_id, evaluated_at, evidence_cutoff_at, market_ids, direction_considered, mechanism_steps, 근거 IDs, counter_hypothesis, assumptions, unverified_claims, semantic_assessment, decision이다. 결정은 ALLOW/VETO/ABSTAIN. 잘못된 JSON·근거·방향·시각·timeout·API 오류는 ABSTAIN이다.

명령 패턴 검사·민감정보 제거·엄격한 Schema를 적용한다. 완벽한 prompt injection 탐지를 주장하지 않는다. **LLM에 주문 함수 권한이 없는 구조가 최종 경계**다. 단일 별도 worker를 사용하고 S1은 응답을 기다리지 않는다. 어떤 판단도 S1 방향·수량·청산을 바꾸지 못한다. prompt/model/hash·근거·완료시각·usage를 기록하며 가격표 미설정 비용은 UNKNOWN이다. 캐시와 제한된 retry를 지원한다.

## 11. 주문·청산·위험 관리

| 항목 | 기본값 |
|---|---|
| 포지션 / 미체결 진입 | 1계약 / 1 intent |
| 일일 진입 / 손실 중단 | 최대 2회 / −50 USD |
| 손절 / 계획 손실 | 15틱 + 가정 비용 4 USD = 19 USD, 상한 25 USD |
| 최대 보유 | 14,400초 / 4시간 |
| 청산 | 손절·시간·반대 신호·일일 종료·장애·emergency |
| 응답 유실 | UNKNOWN 유지, 자동 재전송 금지 |
| 부분체결 | 기존 원장 지원 보존; 1계약 분수 체결은 가정하지 않음 |

갭·슬리피지·실제 수수료로 손실이 계획을 초과할 수 있다. 실제 비용은 모의계좌 현금변동 대조가 가능할 때만 확정한다. 잔고 자료는 private runtime 복구 상태에만 두고 공개 CSV에서 제거한다.

관측 JSONL은 주문 전에 flush/fsync한다. signal ID→주문번호→체결→청산 손익을 연결한다. 재시작 시 계좌·설정·종목을 검사하고 기존 포지션은 우선 복구·청산한다. 미청산을 FLAT으로 표시하지 않는다.

## 12. 실제 실행 결과

최신 읽기 전용 검사: **11/2 18:42:37~42 KST**.

| 검사 | 결과 |
|---|---|
| 상원·하원 질문/토큰 | Gamma 확인 |
| CLOB 실제 확률 | 양쪽 HTTP 451, 0개 |
| MCLZ26 bid / ask | 99.59 / 99.61 USD |
| provider 시각 | 09:42:41 UTC / 18:42:41 KST |
| receive 시각 | 09:42:42.103417 UTC / 18:42:42.103417 KST |
| NH 모의 읽기·마스터·만기 | VERIFIED |
| 분봉 시각 | 미검증 |
| 실제 S1 후보·진입·청산 / MCL 주문·체결 | 모두 0건 |

[API 검사](../results/peco_20261102/api_readonly/api_validation.json), [실제 호가](../results/peco_20261102/api_readonly/nh_quotes.json), [만기](../results/peco_20261102/api_readonly/nh_expiry.json). 가격은 당시 관측이며 현재값으로 재사용하지 않는다. 최초 sandbox 통신 실패와 공식 재검사를 구별해 보존했다.

**PECO 장기 수집·예약은 시작하지 않았다.** 이번 실행은 종료된 검사·테스트·재생이다. 별도 EIST 작업 폴더의 기존 수집 작업은 변경하지 않았다.

## 13. S1 vs S2 비교

합성 3단계 fixture와 독립적으로 생성한 원유 호가, 2초 Mock 응답 지연을 사용했다. 미래 날짜의 fixture는 실제 선거 결과가 아니다.

| 전략 | 후보 | 가상 진입 | 가상 net USD |
|---|---:|---:|---:|
| S0 | 0 | 0 | 0 |
| S1 | 9 | 6 | −42 |
| S2 Mock ALLOW Shadow | 동일 9 | 6 | −41 |

ALLOW 9건은 결정론적 테스트 응답이다. LLM 우수성을 뜻하지 않는다. 일일 2회 한도로 3후보가 추가 체결되지 않았다. VETO·ABSTAIN·오류에서도 S1 체결이 바뀌지 않는 별도 테스트가 있다.

[비교 지표](../results/peco_20261102/submission_validation/synthetic_replay/strategy_comparison.csv), [Shadow 결과](../results/peco_20261102/submission_validation/synthetic_replay/shadow_comparison.json).

![합성 확률과 MCL](../results/peco_20261102/submission_validation/synthetic_replay/figures/political_vs_mcl.png)

![합성 전략 비교](../results/peco_20261102/submission_validation/synthetic_replay/figures/strategy_comparison.png)

운영 후 political-report는 실제 S1과 동일 signal ID의 LLM 판단을 연결한다. **막았을 손실·놓쳤을 이익**은 사후 attribution이다. 실행 가능한 S2는 판단 완료 후 호가를 사용하고, 필요한 호가 누락·실제 tape 간격 30초 초과·미청산이면 NOT ESTIMABLE이다. S2를 NH 체결로 표시하지 않으며 실제 S1과 재생 S1도 합산하지 않는다.

## 14. 거래비용 및 손익

(청산가−진입가)×방향×100에서 왕복 수수료를 뺀다. 매수 ask / 매도 bid에 편도 1틱 슬리피지를 적용하고 편도 수수료 1 USD를 가정했다.

합성 S1 gross −30 USD는 슬리피지 반영 후다. 수수료 12 USD를 빼 net −42 USD다. 표시된 슬리피지 12 USD를 다시 빼지 않는다. 스프레드는 호가에 포함된다. 실제 거래 0건의 관측 손익은 0이며 실제 비용·기대수익률은 미검증이다.

## 15. 실패 사례와 한계

CLOB 451, 놓친 Pre reference, NH 분봉 시각 미검증, 실제 MCL 체결 없음, 외부 LLM 미검증을 남긴다. Gamma·합성 값으로 대체하지 않는다. 단일 선거·소수 거래로 통계적 유의성이나 수익성을 입증하지 않는다. 공통 뉴스·동시성으로 인과·선행성을 주장하지 않는다. 사후 설정 변경은 새 실험이며, 시장 종료·신호 없음·자료 부족의 무거래는 정상 결과다.

## 16. 실행·재현 방법

정확한 날짜별 PowerShell 명령, reference 수집·freeze·LLM 설정·중단·재시작은 **[운영 Runbook](PECO_RUNBOOK.md)**에 있다. 모든 명령은 PECO 브랜치 루트에서 실행한다.

~~~powershell
D:/python310/python.exe -m week03.src.main political-replay --synthetic --mock-llm --output week03/runtime/replay_check
D:/python310/python.exe week03/scripts/validate_peco.py --output week03/runtime/validation_check
~~~

전체 결과: **594 PASS / 0 FAIL / 1 SKIP**, 별도 subtest 105 PASS. SKIP은 기존 week02 WebSocket 미구현 테스트다. 실제 명령·의존성·JUnit·stdout은 [최종 테스트 기록](../results/peco_20261102/submission_validation/test_report.json)에 있다. 결과 디렉터리는 덮어쓰지 않으므로 재실행 시 새 이름을 사용한다.

운영 자료는 ignored runtime에 저장해 freeze를 유지하고, 11/3~5 마지막 운영 종료 후 results로 export한다. 11/6 실제 자료 검산·테스트·보고서·실제 스크린샷·결과 커밋/푸시는 이후 수행할 절차이며 현재 완료로 표시하지 않는다.

## 17. 결론

정치 확률이 신호를 생성하고 NH가 실행하며 LLM이 독립적으로 의미를 검토하는 구조를 구현했다. 오프라인 연결은 검증했으나 실제 정치 확률 접근·MCL 체결은 미완료다. 수익성·선행성·LLM 개선 효과를 주장하지 않는다. 실제 자료를 얻지 못하면 제한사항과 무거래 결과를 그대로 제출한다.
