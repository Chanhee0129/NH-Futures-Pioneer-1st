# Standalone PECO + LLM Shadow

찬희의 `feat/week03-standalone-run` / `d7b98273c1215bcb5188a8dc2dd8201f53764046`를 기준으로 연결했다.
새 작업 브랜치는 `codex/week03-standalone-llm-shadow`다. 기존 신호의 ±2%p, 청산 후 기준 재설정,
20틱 손절/익절, 60분 보유, 주문 응답 유실 복구 규칙을 유지한다. 2주차 코드·결과는 수정하지 않는다.

## 실험 범위

LLM은 **거래 전 H+ 관계 전체**를 한 번 평가한다. 관계 평가와 그 근거·시점·모델·프롬프트 해시를 고정하고,
그 평가를 해당 실행의 각 S1 후보에 연결한다. 관계가 하나이므로 모두 ALLOW 또는 모두 VETO/ABSTAIN이 될 수 있다.
동일 질문을 반복해 원하는 답을 고르지 않는다. 평가 파일을 바꾸려면 새 실행과 새 실험으로 구분한다.

원 논문은 통계적으로 선정한 여러 예측시장 관계를 LLM으로 재순위화했다.
현재 실험은 통계적 선별을 통과하지 않은 **상원 기대 → MCL** 가설의 전향적 의미 평가다.
원 논문 재현·검증된 인과관계·수익성 입증으로 보고하지 않는다.
출처: https://aclanthology.org/2026.acl-industry.68/

## 주문과의 분리

`run.py` → 기존 신호/위험/주문/체결 상태 머신 → `events.jsonl`

`llm_shadow.py` → 위 로그를 읽기만 함 → 판단/손익 연결 CSV

- 매매 프로그램은 Shadow 판단 파일, 응답, 완료 상태를 **읽지 않는다**.
- 관찰자는 NH 클라이언트를 생성하거나 주문하지 않는다. 자식 프로세스 환경에서 NH 인증 변수를 제거한다.
- 시작 실패, timeout, 잘못된 JSON, provider 오류, 부적절한 근거, 관찰자 종료가 S1 진입·청산을 차단하지 않는다.
- LLM 판단이 신호 발생 전에 평가되고 이 관찰자에 도착했는지 검사한다. 늦은 결과는 ABSTAIN으로 고정한다.
- 같은 실행 재시작은 기존 `hypothesis_review.json`을 재사용한다. 신호별 판정은 체크섬이 있는 `shadow_candidates.json`에 고정한다.
- 관찰자끼리만 별도 OS writer lock을 사용한다. 브로커 writer lock 및 상태 파일을 쓰지 않는다.
- `shadow_status.json`의 RUNNING/FAILED/COMPLETED 및 갱신 시각, `shadow_process.log`로 장애를 확인한다.
- `process_end`를 읽으면 종료하며, 부모가 비정상 종료돼도 실행 종료 시각 + 3분까지만 관찰한다.

## 오늘 사전 평가

`results/llm_shadow_20261103/codex_pretrade_review.json`은 이 대화의 Codex가 작성한 실제 사전 의미 평가다.
API 호출을 한 것으로 표시하지 않으며 정확한 모델 스냅샷·토큰 사용량은 확인되지 않았다.
공식 Gamma에서 확인한 시장 질문·판정 규칙·Yes 결과 자산 ID가 문맥에 포함된다.
현재 입력에 검증된 뉴스·정책 문서는 없으므로 **INSUFFICIENT / ABSTAIN**이다.
시장 규칙은 민주당 상원 장악 사건의 정의일 뿐, 정치적 압박→이란 정책→원유 위험의 근거가 아니다.
ABSTAIN은 S2의 연구 판단이고 S1 모의거래 조건을 바꾸지 않는다.
유효기간은 **2026-11-03 23:30 KST까지**다. 이후에는 새 자료·새 평가가 필요하다.

## 오늘 실행 명령

저장소 루트에서 실행한다. 이 작업의 Windows checkout은 다음 경로다.

```powershell
Set-Location 'D:\PycharmProjects\nhrestapipionner\data\llm_risk\worktrees\peco'
```

우선 설정만 확인한다. 다음 명령은 접속·키 입력·주문을 하지 않는다.

```powershell
python week03/run.py --mode demo --end 18:00 --max-entries 2 --daily-loss-usd 50 --llm-shadow file --shadow-review week03/results/llm_shadow_20261103/codex_pretrade_review.json --preview
```

읽기 전용 수집 + 사전 평가 연결:

```powershell
python week03/run.py --mode collect --end 18:00 --llm-shadow file --shadow-review week03/results/llm_shadow_20261103/codex_pretrade_review.json
```

NH 연결 점검 및 모의 실행 명령:

```powershell
python week03/run.py --mode check
python week03/run.py --mode demo --end 18:00 --max-entries 2 --daily-loss-usd 50 --llm-shadow file --shadow-review week03/results/llm_shadow_20261103/codex_pretrade_review.json
```

두 번째 명령은 **실제 NH 모의주문을 활성화한다**. 해외 모의 전용 환경변수
`NH_OVERSEAS_DEMO_APP_KEY`, `NH_OVERSEAS_DEMO_APP_SECRET` 또는 기존 비표시 입력창을 사용한다.
키 값을 명령행에 직접 쓰지 않는다. 병합된 standalone은 `week03/.env`를 자동으로 읽으며, 전용 프로세스 환경변수가 있으면 우선 사용한다. 자격증명이 없을 때만 비표시 입력창을 사용한다.
실행 종료는 18:00, 신규 진입 종료는 17:45, 청산 시작은 17:58이다. 해당 시각 이후에는 미래 종료 시각을 지정해야 한다.
이번 연결 작업에서 위 모의주문 명령을 실행한 것은 아니다.

Gamma는 **GAMMA_DISPLAY_ONLY**이며 원가격 발생 시각을 검증한 CLOB 자료가 아니다.
LLM 연결이 이 자료를 REAL_VERIFIED로 승격시키거나 과거 PECO의 적격 데이터 요건을 충족시키지는 않는다.
실제 모의거래는 기존 계약/세션/잔고/호가 검사를 그대로 통과해야 하며 신호를 억지로 만들지 않는다.

매매 프로그램은 Ctrl+C에서 기존 청산·대조 절차를 수행한다. 미청산이면 다음으로 복구한다.

```powershell
python week03/run.py --mode demo --recover-only --llm-shadow file --shadow-review week03/results/llm_shadow_20261103/codex_pretrade_review.json
```

## 다음 날짜의 평가 준비

11월 4일과 5일에는 각각 새로운 출력 경로를 사용한다. prepare는 공식 Gamma 메타데이터만 읽고 NH에 접속하지 않는다.

```powershell
python week03/llm_shadow.py prepare --output week03/runtime/context_20261104.json --valid-until 2026-11-04T23:30:00+09:00
```

근거 문서가 있으면 `--documents <JSON파일>`을 추가한다. 배열 각 항목에는
`id`, `source`, `text`, `published_at`, `received_at`, 선택적 `kind`가 필요하다.
`kind=news`는 7일을 넘으면 거절하고, `kind=reference`는 배경 문헌으로 구분한다.
발표·수신 시각이 평가 cutoff보다 미래이거나 순서가 뒤집힌 문서, 중복 ID, 명령 주입 텍스트는 거절한다.
없으면 빈 문서 목록을 그대로 남긴다. 당일 뉴스가 있다고 가장하지 않는다.

Codex가 해당 문맥과 `llm_shadow.py`의 SYSTEM/SCHEMA를 보고 응답 JSON을 작성한 다음 기록한다.
응답 예시는 오늘 `codex_response.json`의 구조를 참고한다. `record`는 모델을 호출하지 않고 저장만 하며 소급 시각 입력을 받지 않는다.

```powershell
python week03/llm_shadow.py record --context week03/runtime/context_20261104.json --response week03/runtime/response_20261104.json --model "Codex current conversation; exact snapshot unavailable" --output week03/runtime/review_20261104.json
python week03/run.py --mode demo --date 2026-11-04 --start 10:00 --end 18:00 --max-entries 2 --daily-loss-usd 50 --llm-shadow file --shadow-review week03/runtime/review_20261104.json
```

11월 5일은 위 날짜·파일명을 `20261105` / `2026-11-05`로 바꾼다. 선거 결과 확정을 가정하지 않는다.
예약 작업을 생성한 것이 아니며, 해당 날짜에 평가를 완료하고 프로그램·PC를 켜야 한다.

## 선택적 OpenAI-compatible API

`LLM_BASE_URL`, `LLM_API_KEY`(공식 OpenAI 주소에서만 `OPENAI_API_KEY` 대체 가능), `LLM_MODEL`을 환경변수로 설정한다.
로컬 서버는 loopback HTTP, 외부 서버는 HTTPS만 허용한다. redirect와 프록시는 사용하지 않는다.
모델명은 접근 권한을 확인해 직접 지정하며, 지원 여부가 미확인인 temperature/response_format/reasoning 옵션은 보내지 않는다.
기본 chat/completions 요청 후 로컬에서 엄격한 필드·enum·근거 ID 검증을 한다. timeout 기본 20초, 자동 재시도 없음.
응답 모델·사용량은 제공될 때 기록하며 비용률을 모르면 비용을 추정하지 않는다.
공식 API 자료: https://developers.openai.com/api/docs/guides/structured-outputs?api-mode=chat

```powershell
python week03/run.py --mode collect --end 18:00 --llm-shadow api --shadow-context week03/runtime/context_20261104.json --shadow-timeout 20
```

API 평가는 별도 프로세스에서 시작하므로 평가 완료 전 생긴 신호는 ABSTAIN이며 나중에 덮어쓰지 않는다.
완료된 사전 평가를 확실히 사용하려면 미리 준비한 file 제공자를 사용한다.
Mock은 테스트 전용이며 실제 Gamma 실행에서 진짜 LLM 판단으로 인정하지 않는다.

## 결과와 해석

기존 `results/single_run_.../` 아래에 다음 파일이 생긴다.

| 파일 | 내용 |
|---|---|
| hypothesis_review.json | 고정 가설 평가, 문맥/문서, 시각, 모델, prompt hash, 무결성 해시 |
| shadow_candidates.json | 최초 후보별 불변 판정 및 실행 ID:신호 ID 연결 |
| llm_shadow.csv | 기준·현재 확률, 변화, 방향, 단계, LLM 판단, 지연/불충분 사유 |
| shadow_orders.csv / shadow_fills.csv | 거래 ID·신호 ID·주문번호·확인된 체결, 계좌/잔고 데이터 제외 |
| llm_trade_links.csv | 후보→판단→주문→체결→청산 사유→총/순손익 연결 |
| shadow_summary.json | 연결 누락, 후보/거래 수, 막았을 손실·놓쳤을 이익, 한계 |
| shadow_status.json / shadow_process.log | 관찰 프로세스 상태·갱신 시각·오류 |

`actual_net_pnl_usd`는 브로커 잔고 변화와 수수료 대조가 성공한 값이고,
실제 비용을 확인하지 못하면 `estimated_net_pnl_usd`에만 편도 비용 가정 결과를 둔다.
SYNTHETIC 실행의 모든 체결·검증 손익도 **합성 브로커 테스트**이며 실제 NH 체결이 아니다.

`s2_matched_net_pnl_usd`는 S1과 같은 후보·같은 체결을 가정한 필터 기여 분석이다.
실제 S2 주문을 낸 적이 없고 S1의 청산 후 기준 재설정 경로를 그대로 조건으로 쓰므로,
독립된 S2 전략의 실행 가능 성과라고 주장하지 않는다. `s2_executable_net_pnl_usd`는 비워 둔다.
늦은 판단, disabled/오류/만료로 인한 기술적 ABSTAIN은 LLM이 막은 손실 성과에서 제외한다.
`NO_S1_ORDER` 후보에는 거래 수익을 만들어 넣지 않는다.

관찰자 종료 후 원본 로그에서 재생성할 수 있다. 실행 중에는 단일 writer 잠금 때문에 동시 report는 실패한다.

```powershell
python week03/llm_shadow.py report --directory week03/results/single_run_실제결과폴더
```

## 테스트

```powershell
python -m unittest discover -s week03/test -p "test_single*.py" -v
python -m pytest -q week03/tests week03/test
python week03/scripts/validate_peco.py --output week03/results/새로운검증폴더
```

신호별 ALLOW/VETO/ABSTAIN에서 동일한 실제 Executor 주문 trace를 확인하고,
응답 유실→재시작→주문 대조→왕복 체결→수수료 검산→Shadow 연결까지 Fake Broker로 재생한다.
로컬 HTTP Mock으로 API 요청·JSON 오류·timeout을 검사하며 외부 API 키는 필요 없다.
운영 환경이 loopback 접속을 막으면 해당 환경 권한을 허용해야 HTTP 통합 테스트가 실행된다.
현재 실행 결과와 기존 실패의 구분은 `results/llm_shadow_20261103/REPORT.md`에 기록한다.
