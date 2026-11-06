# PECO 최소 Local LLM Risk Manager — 11월 4일 실행 가이드

작성 기준: **2026-11-03 KST**. 미래 개표·주문·체결을 완료한 문서가 아니다.
기본 운영 코드 `run.py`는 수정하지 않았다. 독립 프로세스가 기존 `manifest.json`, `events.jsonl`,
`quotes.csv`를 읽는다. Shadow 출력은 별도 폴더에 쓰며 NH 인증정보나 주문 클라이언트를 사용하지 않는다.

## 무엇을 추가했는가

[Kim et al. (ACL 2026)](https://aclanthology.org/2026.acl-industry.68/)은 예측시장 간 통계적 후보를
사건 설명의 경제적 메커니즘으로 선별하고 고정 거래 규칙으로 평가한다. PECO는 Granger 후보 발견을
재현하지 않고, 기존 ±2%p 정치 확률 후보에 연결할 경제 관계 심사만 응용한다. 원 논문과 달리
Polymarket→MCL 상품 선물의 단일 정치 가설이며 해당 예측력은 검증되지 않았다.

- `SENATE_DEM_UP_TO_MCL_LONG`: 민주당 확률 **상승→LONG**, H+.
- `SENATE_DEM_DOWN_TO_MCL_SHORT`: 민주당 확률 **하락→SHORT**, 같은 H+.
- 각 요청에서 H−(의회 견제·외교)와 H0(추가 예측력 없음)도 함께 검토한다. SHORT를 H−와 혼동하지 않는다.
- `transmission_direction`은 **요청한 상승/하락 충격에 대한 원유 반응**이다. 양쪽 요청에서 POSITIVE가
  항상 H+를 뜻하는 것은 아니다. 제안된 방향과 실제 모델 평가 방향을 모두 기록한다.
- 실제 시장 질문·판정 규칙, MCL 정의, 사전 가설, S1 보유기간만 입력한다. 뉴스 검색·손익·미래 가격은 입력하지 않는다.
- 현재 보유기간은 `run.py` parser의 **60분**을 읽는다. 다른 값으로 실행한다면 `--s1-manifest`로 실제 수집 manifest를 제공한다.
- 새 설정 `peco_risk_manager.yaml`: 기본 disabled, SHADOW_ONLY, 고정 digest, loopback Ollama, temperature 0,
  seed 7, 8192 context, 768 output budget, 120초 제한, 일일 시도 20회. 자동 다운로드·클라우드 대체·재시도 없음.
- 기존 `LocalClient`, `LocalAnnotationStore`, JSON Schema, Journal 추출기, 반사실적 체결 계산기를 재사용한다.
  새 모델 클라이언트·뉴스/거래 에이전트는 만들지 않았다. 이전 B4와 H+·H− 3회 심사는 기존 설정으로 재현 가능하다.

## 판단 고정과 비교

각 방향을 **한 번** 추론한다. 같은 출력 폴더의 재실행은 이미 고정된 판단을 읽고 추가 모델 호출을 하지 않는다.
프롬프트·모델·정의·horizon이 다르면 같은 폴더 사용을 거부한다. 기술적 오류도 ABSTAIN으로 고정하며 자동 재시도하지 않는다.
명시적인 새 연구 버전을 만들 때만 새 폴더를 사용하고 기존 성과에 소급하지 않는다. 기존 cache는 유효기간/일일 한도를
가진 추론 캐시이고, 운영 판단의 장기 재사용 기준은 **immutable screening_summary.json**이다. 새 폴더를 계속 만드는 것을
동일 실험의 캐시 재사용으로 간주하지 않는다.

검증된 JSON만 수용한다. 모순되는 경로, 불명확한 방향·horizon, 추가 주문 필드, 잘못된 ID·Enum·모델은 ALLOW가 될 수 없다.
ALLOW는 의미적 개연성이며 수익성이나 공격 확률이 아니다. 근거 문서 없는 일반 지식 평가가 최신 정책 사실을 증명하지 않는다.

파일 공개 후 보수적인 60초 여유를 둔 `applicable_from`을 사용한다. 후보와 알려진 주문 시각이 이보다 빠르면
`POSTHOC_ONLY`이며 비교 손익에 포함하지 않는다. 다른 방향의 판단을 재사용하지 않는다. 같은 Journal을 반복 읽어도
durable signal ID당 비교 행은 하나다. Shadow 중단·오류·Ollama 종료가 S1 청산·복구를 막지 않는다.

S2는 S1 후보 경로에 조건부인 반사실적 비교다. ALLOW이면 신호 이후 유효한 호가와 기존 위험·비용 설정으로 가상 체결한다.
호가/청산 기록이 없으면 NOT_ESTIMABLE이다. VETO/ABSTAIN은 진입하지 않았다고 가정한다. 실제 완결 S1 거래가 있을 때만
그 손실을 차단했을 손실, 그 이익을 놓쳤을 수익으로 계산한다. 실제 S1 수수료가 검증됐다면 실측 순손익을 우선하고,
그 외에는 추정 비용임을 표시한다. S2는 고정 수수료·추가 슬리피지 0 등의 가정이 남는다. 모든 후보를 보류한 결과를
좋은 거래만 골랐다는 증거로 쓰지 않는다.

## 이번 실제 결과

Ollama **0.40.13**, `qwen3:8b-q4_K_M`, digest:
`500a1f067a9f782620b40bee6f7b0c89e17ae61f686b92c24933e4ca4b2b8b41`.

LONG·SHORT 각 1회, JSON 2/2 유효, **ABSTAIN 2**. 60분 horizon은 양쪽 모두 INCOMPATIBLE로 평가됐다.
LONG 6.953초 / SHORT 2.812초. 모델의 경제적 판단이 옳다는 검증은 아니다.
고정 적용 시작 **2026-11-03 23:08:27.732684 KST**. 서버 종료 뒤 재사용 0회 호출을 확인했다.
모델은 현재 정지돼 있으며 아래 명령을 예약 실행해 놓지는 않았다.

3주차 **697 PASS**, 전체 **896 PASS / 3 FAIL / 1 SKIP**.
실패 3건은 236c5ac 기준 사본의 week02 토큰 수명 테스트에서도 동일하게 재현됐다.
초기 프롬프트는 기존 context budget 검사에서 거부돼 실제 모델 호출 전에 축약했다. 경제적 ALLOW 조건은 완화하지 않았다.

## 11월 4일 — 정확한 실행 순서 (PowerShell, 저장소 루트)

이 checkout의 기존 로컬 설치 경로를 해석한다. 다른 checkout에서는 이미 설치한 runtime 경로를 지정한다.
새 모델을 다운로드하지 않으며, 서버가 이미 실행 중이면 Start가 중복 실행을 거부한다.

```powershell
$runtimeRoot = (Resolve-Path '..\..\local_runtime').Path
.\week03\tools\local_llm.ps1 -Action Start -RuntimeRoot $runtimeRoot
.\week03\tools\local_llm.ps1 -Action Status -RuntimeRoot $runtimeRoot
```

**이번 고정 판단을 그대로 사용하는 경우**(동일한 60분·시장 정의·모델·프롬프트):

```powershell
$frozenRoot = 'week03/results/peco_llm_screening_20261103'
python -m week03.src.research.semantic_screening screen --relationships "$frozenRoot/relationship_candidates.json" --config week03/config/peco_risk_manager.yaml --enable-local --output $frozenRoot
.\week03\tools\local_llm.ps1 -Action Stop -RuntimeRoot $runtimeRoot
```

결과는 FROZEN_REUSED, new_inference_calls=0이어야 한다. 이 재사용 단계 자체에는 Ollama 서버도 필요 없다.
11월 3일 평가를 11월 4일 새 추론으로 표시하지 않는다.

**새 설정을 사전 평가해야 할 때만** 새 버전 폴더에 아래 명령을 실행한다. 기존 결과가 있으면 prepare는 덮어쓰지 않는다.

```powershell
$newScreen = 'week03/results/peco_llm_screening_20261104_v1'
python -m week03.src.research.semantic_screening prepare --trade-directions --output "$newScreen/relationship_candidates.json"
python -m week03.src.research.semantic_screening screen --relationships "$newScreen/relationship_candidates.json" --config week03/config/peco_risk_manager.yaml --enable-local --output $newScreen
```

이 경로에는 서버가 실행 중이어야 한다. 60분과 다른 실행 설정은 prepare에 `--s1-manifest`로 실제 manifest를 추가한다.
심사 결과의 applicable_from을 확인한 뒤 **그 이후의 후보만** 사전 평가에 포함한다.

**S1 사전 확인과 수집 — 11월 4일에 실행:**

```powershell
# NH 읽기 전용 계약/세션/호가/계좌 점검. 실제 주문 없음
python week03/run.py --mode check
# 오늘 코드 작업에서는 아래 preview만 확인했다. 실제 미래 거래는 실행하지 않았다.
python week03/run.py --mode demo --date 2026-11-04 --start 08:15 --end 23:30 --max-entries 2 --daily-loss-usd 50 --preview
# 공개 확률 수집/후보 생성. 기존 수집기가 있으면 중복 시작하지 않는다.
python week03/run.py --mode collect --date 2026-11-04 --start 08:15 --end 23:30 --max-entries 2 --daily-loss-usd 50
```

collect 기본은 NH 인증을 요구하지 않는다. NH 호가도 연구용으로 기록하려면 `--with-nh`를 명시한다(읽기 전용 인증 필요).
수집 종료 후 또는 별도 터미널에서 **S1이 출력한 실제 결과 폴더**를 지정한다:

```powershell
$source = Read-Host 'S1 로그에 표시된 이번 실행 결과 폴더'
$shadowOut = 'week03/results/peco_shadow_20261104'
$frozen = 'week03/results/peco_llm_screening_20261103/screening_summary.json'
python -m week03.src.research.semantic_screening compare --source $source --frozen $frozen --output $shadowOut --follow --max-seconds 57600
```

follow는 최대 16시간 후 종료하며 Ctrl+C로 해당 Shadow만 종료할 수 있다. S1은 별도 프로세스다.
다른 세션을 같은 Shadow 출력 폴더에 섞지 않는다. `--follow`를 빼면 한 번 비교하며 거래 후 재실행해 최종 보고를 갱신한다:

```powershell
python -m week03.src.research.semantic_screening compare --source $source --frozen $frozen --output $shadowOut
Get-Content "$shadowOut/validation_summary.json"
Import-Csv "$shadowOut/shadow_comparison.csv" | Format-Table direction,decision,mapping_status,s1_pnl_basis,s1_net_pnl_usd,s2_status,s2_net_pnl_usd
```

기본 신선도 미검증 상태에서는 실제 자동 모의주문을 시작하지 않는다. 위 안내는 collect와 demo preview다.
**AUTO_DEMO_READY=BLOCKED**: Gamma 원천 가격 시점 미확인, 공개 CLOB WebSocket 451, MCL 실제 체결 미검증.
신선도 플래그를 수동으로 바꾸거나 위험 한도를 0으로 만들지 않는다. 실제 주문은 별도 적격 데이터·세션·계약·복구 확인 후 사용자 승인 범위에서만 진행한다.

## 테스트

```powershell
python -m pytest week03/tests/test_llm_risk_manager.py week03/tests/test_semantic_screening.py -q --basetemp=week03/runtime/risk_focused_next
python -m pytest week03/tests week03/test -q --basetemp=week03/runtime/risk_week03_next
python -m pytest -q --basetemp=week03/runtime/risk_repository_next
```

테스트는 모델 서버 없이 가능하다. 로컬 Qwen 실측은 Mock 테스트와 따로 기록한다.
Windows 로컬 원본 `run.py` 수정 전후 SHA-256:
`69b7022984f57f43286a0086926f3bdd4ce493f917dce8fae0eb3b8f167a0ce5`.
Git의 CRLF/LF 변환을 제외한 내용 해시는
`ac413ae7342f832f82ada03820550d1a430fae38fd54911b7a208cbf0541f973`이다.
