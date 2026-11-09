# Claude Sonnet 연결 — 2026-11-10

기존 정본 v1 브리지에 **Anthropic Messages API provider**를 추가했다.
Stage A/B, evidence 검증, QUANT-FIRST 정책, 후보 30초/호가 5초 제한과 주문 비활성 상태는 동일하다.
이번 변경은 Claude Code CLI 연결이 아니다. 기존 Codex/OpenAI 설정도 계속 지원한다.

## 설정과 실행

저장소 루트 PowerShell에서, API 키는 프로세스 환경 또는 Git에서 제외된 기존 `week02/.env`에 설정한다.
키를 채팅·소스·명령 기록에 붙여넣을 필요가 없다. PowerShell에서 가려진 입력을 받으려면:

```powershell
$sonnetCredential = Read-Host 'Anthropic API key' -AsSecureString
$sonnetCredentialText = [System.Net.NetworkCredential]::new('', $sonnetCredential)
$env:ANTHROPIC_API_KEY = $sonnetCredentialText.Password
Remove-Variable sonnetCredential, sonnetCredentialText

$env:WEEK04_LLM_PROVIDER = 'anthropic'
# 공식 문서에 있는 버전 ID 예시. 해당 계정의 사용 가능 여부는 별도 확인한다.
$env:ANTHROPIC_MODEL = 'claude-sonnet-4-6'
& week04/.venv/Scripts/python.exe -m week04.llm_decision.final_rehearsal --provider configured
```

`ANTHROPIC_MODEL`에 계정에서 사용할 명시적인 Sonnet 모델 ID를 지정한다. 모델을 임의 대체하지 않는다.
API 키/모델 ID가 없으면 설정 오류 또는 SYSTEM_UNAVAILABLE이며, MOCK 응답으로 대체하지 않는다.
단순 `final_rehearsal` 실행은 기존처럼 MOCK이다. 실제 모델 호출에는 `--provider configured`가 필요하다.

SHADOW에는 같은 환경 변수를 설정하고 기존 명령을 사용한다:

```powershell
& week04/.venv/Scripts/python.exe 'week04/Opportunity Engine/run.py' live `
  --config 'week04/Opportunity Engine/config.local.json' --env-file week02/.env --duration 5400 `
  --llm-shadow --llm-risk-config 'week04/Opportunity Engine/config.local.risk.json' `
  --llm-evidence 'data/week04_decision/current_evidence.json'
```

LLM 설정은 기존 `week02/.env`와 프로세스 환경을 사용한다.
`run.py --env-file`은 NH 인증 설정용이며 LLM 설정 파일을 선택하지 않는다.
`week04/.env`에 Sonnet 항목만 적어도 자동 적용되지 않으므로 위 프로세스 환경 또는 `week02/.env`를 사용한다.
Anthropic API 키가 없는 Claude Code 로그인만으로 이 API provider가 인증되지는 않는다.

## 구현 경계

| 파일 | 변경 |
|---|---|
| `anthropic_provider.py` | 고정 HTTPS Messages endpoint, 리다이렉트 차단, 후보 잔여 timeout, 응답 크기 제한 |
| `providers.py` | `anthropic` 선택, 환경 설정, 구조화 JSON, 원본 Pydantic 재검증, 응답 모델·사용량 기록 |
| `../Opportunity Engine/llm_bridge/logging.py` | 실패 응답에도 서버가 반환한 usage를 호출 원장에 연결 |
| `../tests/test_anthropic_provider.py` | HTTP 계약·오류·스키마·키 마스킹·원본 엔진까지 연결 테스트 |
| `../.env.example` | Sonnet 설정 예시와 실제 설정 출처 명시 |

Anthropic의 `output_config.format`으로 구조화 출력을 요청한다. API가 지원하지 않는 숫자·문자 길이 제약은
전송용 스키마의 설명으로 옮기며, **응답에는 원래 Pydantic 제약을 다시 적용**한다.
실제 source ID enum과 별도 인용·시점·후보 검증도 유지한다.

HTTP 오류, `refusal`, `max_tokens`, 잘못된 JSON, 예상 밖 tool block은 오류로 처리한다.
도구·검색·파일 접근을 요청하지 않으며 자동 재시도나 다른 모델로의 fallback도 없다.
모델별 지연을 가정하지 않고 실제 응답시간·usage·서버 반환 model을 기존 원장에 기록한다.
API의 초기 schema 처리 비용도 있을 수 있어, 후보 30초 안에 두 단계가 끝나는지 실제로 측정해야 한다.

공식 참고:
[Structured outputs](https://platform.claude.com/docs/en/build-with-claude/structured-outputs),
[API versions](https://platform.claude.com/docs/en/api/versioning),
[Model IDs](https://platform.claude.com/docs/en/about-claude/models/model-ids-and-versions).
전송 API 버전은 `2026-10-21`이며 모델 ID는 환경 설정으로 지정한다.

## 검증 상태

신규 provider 테스트 **21개 통과**, 이를 포함한 week04 테스트 **153개 통과** (20.67초),
원본 Opportunity Engine 테스트 **66개 통과** (0.347초).
HTTP 전송을 stub으로 대체해 실제 엔진 후보 → 두 단계 provider →
FOLLOW_QUANT → ENTER → `reviewed_candidate`까지 확인했다. 이것은 실제 Sonnet 응답 테스트가 아니다.

```powershell
& week04/.venv/Scripts/python.exe -m pytest week04/tests/test_anthropic_provider.py -q
& week04/.venv/Scripts/python.exe -m pytest week04/tests -q
& week04/.venv/Scripts/python.exe -m unittest discover -s 'week04/Opportunity Engine/tests' -q
```

로컬에 Anthropic API 키가 없어 **실제 Sonnet API 연결·모델 사용 가능 여부·두 단계 응답 지연은 NOT VERIFIED**다.
실제 configured 재생 명령도 실행했으며 키 미설정으로 SYSTEM_UNAVAILABLE, reviewed_candidate 0건으로 차단됐다.
로컬 기록: `data/week04_decision/final_rehearsal/20261109T231918090825/` (실제 실행 11월 10일 KST,
후보의 시각은 기존 11월 9일 합성 시계). 모델의 성공 응답이나 토큰 소비를 기록한 실행이 아니다.
실제 NH 주문·체결·청산 경로는 추가하지 않았고 주문 전송은 0건이다.
