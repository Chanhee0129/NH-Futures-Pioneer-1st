# PECO: 관계 단위 사전 Semantic Screening

2026-11-03 구현. 기본 설정은 disabled이며 실제 NH 인증·주문을 호출하지 않는다.
현재 기본 연구 경로는 이 문서의 관계 사전 심사다. 기존 B4, 거래별 Evidence Shadow,
Bluesky Probe 및 그 결과는 독립적인 이전 실험으로 보존한다.

## 연구 질문과 논문과의 차이

정치적 기대 기반 원유 선물 거래에서 소형 로컬 LLM의 경제적 관계 심사가 의사결정에
도움을 줄 수 있는지 탐색한다. [Kim et al., ACL 2026 Industry Track](https://aclanthology.org/2026.acl-industry.68/)
및 [공개 논문 v2](https://arxiv.org/html/2602.07048v2)의 방법 절을 확인했다.
원 연구는 Kalshi 경제 예측시장 시계열에서 Granger 예측 관계 후보를 찾고, 사건 제목·설명으로
GPT-5-nano가 경제적 의미를 심사·재정렬한 뒤 고정 매매 규칙을 비교한다. 별도 실시간 뉴스 검색은
그 Semantic Filtering 입력의 필수 구성요소가 아니다. Granger는 실제 인과관계의 증명이 아니다.

PECO는 **그 의미 심사 단계만 응용**한다. 통계적 관계 발견·후보군 순위화·원 논문의 성과를
재현하지 않는다. 하나의 사전 선언 Senate→MCL 관계를 Qwen3-8B로 평가한다. 예측시장 간
관계의 결과가 실제 상품 선물로 그대로 확장된다는 근거는 없다. 특히 원 연구의 일 단위 설계와
PECO의 60분 운영은 다르다.

- H+: 정치적 압박이 대이란 강경 정책 기대와 공급 위험 프리미엄을 높일 수 있다.
- H−: 의회 견제가 군사행동을 제약하고 공급 위험을 낮출 수 있다.
- H0: 정치 확률에 추가적인 거래 가능 예측력이 없을 수 있다.

대통령의 동기·군사행동을 확인된 사실로 입력하지 않는다. H0의 `NOT_REJECTED`는 이 시스템에서
통계 검정을 수행하지 않았다는 뜻이다. 모델의 `ALLOW`도 수익성·공격 확률·인과관계의 증명이 아니다.

## 파이프라인과 입력

```text
공식 시장 정의 + MCL 정의 + H+/H−/H0 + S1 보유기간
  → 관계·가설별 3회 사전 추론 → 합의 정책 → 변경 불가 판단 파일
  → 기존 Journal의 S1 후보와 연결 → S2 Shadow 비교
```

S1은 그대로 `run.py`의 ±2%p, 최초 정상 확률/청산 후 기준 재설정, 20틱 손절·익절,
60분 최대 보유, 10분 cooldown을 사용한다. **새 코드는 `run.py`를 변경하지 않았다.**
S1은 Shadow 결과를 읽거나 LLM 응답을 기다리지 않는다. 비교 프로세스에는 NH 클라이언트가
없으며, 서버 중단·비정상 JSON·추론 실패가 주문·청산·복구를 변경할 수 없다.

시장 정의는 공식 Gamma `markets/562793`의 질문·전체 판정 규칙·Yes token을 고정했다.
`peco_screening_market.json`은 정의의 조회 시각과 active/closed 상태를 기록한다.
이 파일은 실시간 시세가 아니며 `source_price_freshness_verified=false`다. 정의·토큰이 바뀌면
기존 후보의 definition hash와 불일치해 자동으로 다른 시장에 연결하지 않는다.
시장의 실시간 종료 여부는 기존 S1 데이터 Gate가 별도로 검사한다.

입력은 일반 경제 가설과 정의만 포함한다. 확률의 현재 값, 미래 수익률, S1 손익, 최신 뉴스,
군사행동 추정 확률은 입력하지 않는다. 뉴스가 없어도 추론은 가능하지만 최신 사실을 검증하는
기능이 없으며 모델 내부 지식의 정확한 cutoff도 확인되지 않았다.

## 모델과 판단 정책

`local_client.py`의 literal loopback·리다이렉트 금지·다운로드/클라우드 금지·전후 digest 확인과
`local_cache.py`의 영구 캐시·원자적 일일 호출 제한을 그대로 재사용한다.

- Ollama `qwen3:8b-q4_K_M`, Q4_K_M, `http://127.0.0.1:11435`
- digest `500a1f067a9f782620b40bee6f7b0c89e17ae61f686b92c24933e4ca4b2b8b41`
- temperature 0, seed 7, think false, context 8192, output 768, timeout 120초, 일일 최대 20회
- H+ positive와 H− negative 조합 각각 3회. 동일 HTTP 입력·프롬프트·seed의 별도 요청이다.
  통계적으로 독립된 무작위 표본이라는 뜻은 아니다.
- 세 슬롯은 **캐시 키만 다르고 모델 입력은 동일**하다. 재시작은 슬롯 캐시를 재사용한다.
  캐시 hit를 새 추론으로 세지 않으며 오류·타임아웃도 일일 호출 예산을 소모한다.
- 각 응답의 방향과 제안 방향, H+/H−/H0, horizon, 불확실성을 별도로 검증한다.
  ALLOW는 제안 방향·COMPATIBLE horizon·해당 가설의 POSSIBLE 평가를 모두 요구한다.
  양쪽 경쟁 경로가 POSSIBLE이면 ABSTAIN이다. 잘못된 JSON/Enum/모델·관계 ID/추가 주문 필드는 거부한다.
- 3회가 모두 유효하고 `(decision, direction, horizon)`이 일치할 때만 그 결론을 채택한다.
  불일치나 기술적 실패는 ABSTAIN이며 유리한 답변을 골라 채택하지 않는다.

결과는 input/schema/prompt/model digest, 시작·완료 시각, 원문 응답, 검증된 응답,
usage·지연·원본 record hash와 함께 저장한다. frozen 파일은 덮어쓰지 않는다.
적용 시작은 파일 작성 시점보다 보수적으로 **60초 뒤**로 고정한다. 입력·정책을 바꾸면 다른
버전과 출력 폴더가 필요하다. 기존 frozen 재실행은 추가 추론 0회다.
일반 경제 관계 심사의 frozen 판단에는 가격 freshness TTL을 적용하지 않는다.
정의·horizon·정책 변경에는 새 버전이 필요하고 실제 확률·후보 TTL은 S1과 비교 단계에서 검사한다.

## Shadow 시점·손익

`applicable_from <= signal_created_at`이며 알려진 S1 주문 시각보다도 먼저여야 한다.
뒤늦은 판단은 `POSTHOC_ONLY`; 다른 보유기간/정의는 `HORIZON_OR_DEFINITION_MISMATCH`다.
H−는 오프라인 관계 비교용이며 H+ S1 주문 방향을 뒤집지 않는다. 같은 frozen H+는 LONG/SHORT
후보에 재사용한다. Mock/미추론 결과를 실제 데이터의 모델 판단으로 표시하지 않는다.

ALLOW의 S2 체결은 **신호 이후 첫 유효 bid/ask** 및 기존 `peco_shadow_report.simulate`의 다음 호가
청산·수수료·위험 한도를 사용한다. 신호 전 가격이나 S1 실제 체결가를 그대로 복사하지 않는다.
실제 데이터의 원천 신선도가 미검증이면 ALLOW여도 실행 가능 S2 손익을 차단한다.
호가·청산 관측이 없으면 NOT ESTIMABLE이다. VETO/ABSTAIN으로 보류한 경우 매매하지 않은 S2 손익은 0이며,
완결된 S1 거래의 손실/이익을 각각 차단 손실/놓친 이익으로 집계한다. 실제 거래가 없으면 성과를 0으로
발명하지 않고 NOT ESTIMABLE로 둔다.

S2는 S1 후보·기준 재설정 경로에 조건부인 가상 전략이다. 별도 기준 재설정으로 새 후보를 만드는
독립 전략은 아니다. S1 순손익은 실제 비용이 검증됐다면 `net_pnl_usd`를 우선하고,
검증되지 않았다면 `estimated_net_pnl_usd`를 사용한다. `s1_pnl_basis`에 차이를 기록한다.
S2는 기존 고정 수수료 가정, 추가 슬리피지 0, 호가 즉시 체결 가정이 남는다.
핵심 관계가 하나이므로 S2는 전부 허용/차단할 수 있다. 좋은 거래만 골랐다는 주장을 할 수 없다.

## 재현 명령 (저장소 루트, PowerShell)

```powershell
# 표준 라이브러리 S1: 공개 확률 수집만, 주문 없음
python week03/run.py --mode collect --end 23:30 --max-entries 2 --daily-loss-usd 50

# 기존 설치 경로를 로컬 변수로 지정. 모델 다운로드는 하지 않는다.
$runtimeRoot = (Resolve-Path '..\..\local_runtime').Path
.\week03\tools\local_llm.ps1 -Action Start -RuntimeRoot $runtimeRoot

# 새 사전 평가: 기존 파일이 있으면 덮어쓰기 거부. 다른 설정이면 새 폴더를 쓴다.
$out = 'week03/results/peco_semantic_next'
python -m week03.src.research.semantic_screening prepare --output "$out/relationship_candidates.json"
# 실제 S1 설정이 60분과 다르면 prepare에 --s1-manifest <실제 수집폴더/manifest.json> 추가
python -m week03.src.research.semantic_screening screen --relationships "$out/relationship_candidates.json" --output $out --enable-local

# 모델을 종료해도 이후 비교 및 S1은 계속 독립 동작한다.
.\week03\tools\local_llm.ps1 -Action Stop -RuntimeRoot $runtimeRoot

# 실제 기록된 11/03 짧은 collect 로그. 후보/체결 0건을 그대로 보고한다.
python -m week03.src.research.semantic_screening compare --source week03/results/single_run_20261103_101717_b3e41d --frozen week03/results/peco_semantic_20261103/screening_summary.json --output week03/results/peco_semantic_20261103/observed_collect

# 실제 진행 중인 수집폴더를 지정해 follow 가능(기본 1시간, 최대 24시간, Ctrl+C 종료).
# python -m week03.src.research.semantic_screening compare --source <수집폴더> --frozen "$out/screening_summary.json" --output week03/results/semantic_session_report --follow --max-seconds 3600

python -m pytest week03/tests/test_semantic_screening.py -q --basetemp=week03/runtime/semantic_new_tests
python -m pytest week03/test week03/tests -q --basetemp=week03/runtime/semantic_week03
python -m pytest -q --basetemp=week03/runtime/semantic_repository
```

`$runtimeRoot` 예시는 이 프로젝트의 기존 `data/llm_risk/worktrees/peco` checkout 기준이다.
다른 PC/checkout에서는 이미 설치된 Ollama runtime 경로로 바꾼다. 해당 디렉터리에 pinned executable과
기존 모델이 없으면 시작하지 않는다. 기존 서버가 있으면 Start는 덮어쓰지 않고 거부한다.
Stop은 이 스크립트가 관리하는 PID·시작 시각·실행 파일이 일치할 때만 동작한다.
새 장기 수집/예약 작업을 자동 설정한 것은 아니다.

## 실제 결과와 한계

[2026-11-03 실행 보고서](../results/peco_semantic_20261103/REPORT.md)에 실제 호출·테스트·비교 결과를 남겼다.
v1의 모델명 출력 오류 6건도 `technical_v1/`에 보존했다. v2에서는 경제적 판단 규칙을 바꾸지 않고
Schema의 model을 const로 고정했다. 수정 이후에 생성한 v2 판단만 이후 후보에 적용 가능하다.
판단의 반복 일치가 경제적 정확성을 입증하지는 않는다. 확인 가능한 다수 관계·독립 이벤트·실제 MCL 체결이
없어 성과 개선 주장은 보류한다. 자동 주문 준비는 Gamma 원천 시점 검증 부재로 여전히 BLOCKED다.
