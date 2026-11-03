# 실제 관측 및 수동 감사 메모

## 실행 범위

- 기준 커밋: `1843fd3d40c36dccfe1d40a9463b6320fc8570e6`.
- 신규 브랜치: `feat/week03-bluesky-latency-probe`.
- Windows 10.0.26200, Python 3.10.11, websockets 16.1.1.
- A 연결 검사: 2026-11-03 17:44:19~17:44:21 KST.
- B 전체 진단 / C DID 지정 구독: **17:46:35~17:56:35 KST** (08:46:35~08:56:35 UTC).
- 각 실행의 요청 구간은600초, handshake를 제외한 연결 시간은 약599.42초다. 연결 실패·재연결은0회.
- 최종 코드 추가 확인: 17:58:12~17:58:42 KST, 별도30초 `final_smoke/`.
- 이 실험 프로세스들은 정상 종료했다. 상시 수집·예약 작업을 설정하지 않았다.
- 기존 거래/수집 프로세스 중지·재시작, NH 인증/주문, LLM 호출, 원격 push/PR 모두 수행하지 않았다.

## 연결·시각

DNS 조회, TLS1.3 handshake, xrpc.v1.json WebSocket 협상, 실제 commit JSON 파싱에 성공했다.
공식 v2 Lexicon을 확인하여 `collections`, `dids`, `kinds`, seq cursor를 사용했다.
v1 wantedCollections와 마이크로초 cursor를 잘못 적용하지 않았다.

전체 진단18,383 frames 중 새 게시물17,317건, delete1,048건, update15건, JSON/schema 처리 실패3건이다.
실패3건의 원본은 개인정보 최소 수집 원칙에 따라 저장하지 않았으므로 세부 원인을 확정하지 않는다.
정확히 같은 transport event의 중복0건. 서로 다른 작성자의 동일 사건 재보도 중복률은 산출하지 못했다.
본 실측에서 실제 연결 장애가 없었으므로 재연결 복구는 Mock 테스트로만 검증했다.

작성→수신 차이에서 음수1,062건, 작성시각 누락/불명확311건이다. 비음수 유효15,944건의 중앙값1.247초,
p95 10.078초, p99 128.409초. 5초 이내88.43%, 30초 이내97.78%, 60초 이내98.70%다.
이 비율의 분모는 전체17,317건이 아니라 유효15,944건이다.
평균605.114초와 최대463,062.986초는 매우 오래된 createdAt의 영향을 받는다.
서버에서 방금 관측한 create라도 작성시각이 과거로 지정되었거나 복원/반입된 레코드일 수 있다.
이를 모두 네트워크 전송 지연으로 해석하지 않는다.

Jetstream 표시 시각→수신 차이는 음수832건이다. 비음수16,485건 중앙값0.018755초는 **정밀 one-way network latency가 아니다**.
Windows w32tm 조회는 동기화됨(stratum5, time.windows.com)을 표시했으나 root dispersion이8.0843048초다.
이 값 자체가 실제 오차라고 단정할 수 없고, 서버와 로컬 시계의 독립 검증도 수행하지 않았다. 시계를 조정하거나 시차를 임의 보정하지 않았다.
따라서 LATENCY는 측정 완료와 별개로 **PARTIAL**이다.

주10분 수집은 v2 표시 `time`을 저장했다. 공식 스키마 상세 확인 후 추가한 선택적 `witnessedAt` 보존은 최종30초 실행에서804/804건 확인했다.
주10분 기록에 witnessedAt을 소급 생성하지 않았다. final_smoke는 전체804건/지정 출처0건이며 주실험 성과에 합산하지 않는다.

## 계정 조사

6개 기관은 공식 도메인의 resolveHandle 결과와 DID document의 alsoKnownAs 역방향, AppView 프로필 DID/handle 일치로 검증했다.
이는 도메인에 대한 통제와 신원 연결의 확인이며, 계정의 모든 주장이 사실이라는 인증은 아니다.

| 계정 | 최근 최대30건 표본 중24시간 이내 자체 게시물 | 10분 실제 수신 |
|---|---:|---:|
| reuters.com |30|1|
| apnews.com |30|0|
| en.afp.com |30|1|
| bloomberg.com |29|0|
| aljazeera.com |30|0|
| politico.com |30|0|

24시간 표본 수는 전체 게시량의 하한이며 정확한 시간당 게시율이 아니다.
BBC 후보 bbc.com, state.gov, eia.gov는 해당 handle 조회에 실패했다. 공식 계정이 전혀 없다는 결론은 내리지 않았다.
whitehouse.gov 조회 DID와 현재 프로필 handle whitehouse-47.bsky.social이 불일치하여 제외했다.
Jeremy Bowen 후보는 본인 신원 연결을 확인하지 못했고 게시물0건이었다. Lyse Doucet 후보 handle도 조회되지 않았다.
UNVERIFIED_ACCOUNT는 봇/사칭 확정 판정이 아니라 이 검사에서 검증하지 못했다는 의미다.

별도 조사에서 [Just Security의 Richard Nephew 저자 소개](https://www.justsecurity.org/author/nephewrichard/)가
Bluesky DID를 직접 연결하는 것을 확인했다. 공개 프로필은 richardmnephew.bsky.social이고 DID 역방향도 일치했다.
이란 정책·제재 전문가 후보로 남기되, 이미 시작한6개 언론사 실험에 포함하거나 그 속도를 측정했다고 보고하지 않는다.
`additional_source_research.json`에 분리했다.

## 관련성 수동 검토

전체 키워드 매칭272건. 주제별 선거87, 이란/군사59, 원유/운송12, Trump 등 정치154건으로 중복 주제가 있어 합계가272를 초과한다.
**검증 출처의 PECO 관련 게시물은0건**. 정치 키워드가 있는272건을 유효 뉴스272건이라고 표현하지 않는다.

선착순 관련 표본20건의 본문·embed/링크를 수동 검토했다. 이들은 최초 약49초에 모인 편의표본이며 전체272건을 대표하지 않는다.
의견12, 투표 독려2, 잘못된 키워드 매칭1, 재인용 보도1, 군사 주장1, 홍보1, 출처 없는 인용1, 기사 링크1건이다.
`shipping`으로 잡힌 도마뱀 확산 설명은 원유 공급과 무관한 오탐이다.
군사 주장1건은 비검증 계정/aggregator의 주장으로서 원문과 독립 사실 확인을 확보하지 못했으므로 사건 발생 사실로 사용하지 않는다.
검증된 새로운 사건 수0건. 전체 고유 실제 사건 수와 의미상 중복 보도율은 **NOT_ESTIMABLE**이다.
선거→이란 정책→원유 공급이라는 전체 전달 경로를 지지하는 새로운 검증 근거도0건이다.

## 원문 공개시각 확인

관련 표본에서 뉴욕타임스의 선거 소송 기사 링크1건을 확인했지만 로컬 HTTP 조회가403으로 거절됐다.
나머지는 원문 링크가 없거나 허용된 publisher 원문이 아니었다. **관련 표본의 원문 공개시각 확인0/20**.
URL의 날짜를 precise published_at으로 대체하지 않았다.

지정 출처 수신2건은 별도 author feed의 DID·정확한 createdAt으로 대조했다.

- [AFP 게시물](https://bsky.app/profile/en.afp.com/post/3mzfhbnoifn2u): 유럽 청년의 생활비·주거 문제. PECO 직접 관련 없음. 원문 shortlink u.afp.com은 HTTP403.
- [Reuters 게시물](https://bsky.app/profile/reuters.com/post/3mzfhgwepei2x): 남아시아 대기오염. PECO 직접 관련 없음. reut.rs 원문 조회 HTTP401.

이2건은 원문 조회 경로의 대조 사례이며 관련 뉴스 성과에 더하지 않았다. `publisher_controls.json` 참조.
로그인·paywall·접근 제한을 우회하지 않았다. 원문 발표→로컬 수신 C 지연은 전부 **NOT_ESTIMABLE**, 성공 사례0건이다.
원문을 실제 받지 못했으므로 first_observed_at도 null이다. HTTP 요청 시도 시각 checked_at과 혼동하지 않았다.

## 실행 명령 및 검증

실제 실행한 주요 명령(작업 트리 루트):

```powershell
D:\python310\python.exe -u -m week03.src.retrieval.probe run --registry week03/results/bluesky_probe_20261103/source_registry.csv --seconds 600 --out week03/results/bluesky_probe_20261103 --private week03/runtime/bluesky_probe_20261103
D:\python310\python.exe -m week03.src.retrieval.article_audit --private week03/runtime/bluesky_probe_20261103 --out week03/results/bluesky_probe_20261103 --limit 20
D:\python310\python.exe -m pytest week03/tests/test_bluesky_probe.py -q --basetemp=week03/runtime/bluesky_probe_release --junitxml=week03/results/bluesky_probe_20261103/probe_tests.xml
D:\python310\python.exe -m pytest week02/tests week03/tests week03/test -q --basetemp=week03/runtime/bluesky_repo_release --junitxml=week03/results/bluesky_probe_20261103/repo_tests.xml --tb=short
D:\python310\python.exe -m week03.src.retrieval.report --out week03/results/bluesky_probe_20261103
```

최초 연결/registry는 같은 모듈의 `connection_test()`와 `build_registry()`를 Python snippet으로 실행했다.
재현용 `probe connect`, `probe registry` CLI는 같은 함수를 호출한다.

신규 오프라인 테스트 **40 PASS /0 FAIL /0 SKIP**. 전체 저장소 **803 PASS /3 FAIL /1 SKIP**, 별도154 subtests PASS, 44.32초.
3실패는 모두 기존 week02/tests/test_token_lifetime.py이며 Bluesky 모듈을 사용하지 않는다.
이전 Gate Audit에도 동일 이름으로 기록된 시작 시 토큰 수명 요구(5,047초)와 테스트 토큰(794초)의 불일치다.
이번 작업은 week02 파일을 수정하지 않았다. [기존 원인 분리 기록](../peco_gate_20261103/REPORT.md)과 이번 repo_tests.xml을 함께 참고한다.
처음 제한 권한에서 임시 디렉터리 생성이 지연된 테스트 프로세스만 중단하고, 권한이 허용된 프로젝트 내부 새 basetemp로 재실행했다.
기존 거래/수집 프로세스는 건드리지 않았다.

보호 대상5개 파일의 Git diff와 SHA는 validation_summary.json에 기록했다. 거래 코드 및 기존 LLM 코드는 기준 커밋과 동일하다.
실수신 10분 메타데이터, 이후30초 smoke, 합성 Mock 테스트를 분리해 보관한다.

## 결론과 후속

**PARTIAL**: 공개 전송 채널은 작동한다. 현재 표본으로 저지연 정치적 원문 공급원의 품질은 입증되지 않았다.
원문 검증이 가능한 출처를 우선 확보하고, 사전 지정한 미국 활동 시간대에 같은600초 실험을 반복할 가치는 있다.
단10분의0건으로 Bluesky 전체 커버리지가 낮다고 일반화하지 않는다.
시간 동기화의 독립 오차 측정, source별 표본 확대, 영어 키워드 정밀도 개선, 기존 원문 RSS/공식 발표와 동시 관측을 먼저 수행해야 한다.
그 후에만 별도 Evidence Store를 통해 Qwen Shadow에 연결 여부를 결정한다. 이번 작업은 거래 신호나 LLM 입력에 연결하지 않았다.
