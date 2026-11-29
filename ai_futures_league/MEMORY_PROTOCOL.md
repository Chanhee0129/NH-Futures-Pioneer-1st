# MEMORY_PROTOCOL — 세대 간 메모리 계승

구현: [`league/memory.py`](league/memory.py), [`league/agent.py`](league/agent.py) `update_memory`,
[`league/runner.py`](league/runner.py) `update_memories`. 프롬프트: [`prompts/memory_update_prompt.md`](prompts/memory_update_prompt.md)
(과제 문서의 Memory Update Prompt 원문 + 형식 안내).

## 1. 파일

```
agents/<ID>/memory/memory_gen_000.md          모든 에이전트 동일한 빈 메모리
agents/<ID>/memory/memory_gen_NNN.md          세대 NNN 종료 후 에이전트가 직접 쓴 본문
agents/<ID>/memory/memory_gen_NNN.meta.json   메타데이터 (본문과 분리)
```

메타데이터: agent_id, league, generation, created_at, parent_generation, parent_memory_sha256, memory_sha256, model,
prompt_version, source_log_range(run_id, 결정·거래·메시지 ID), token_count(+계수 방법), validation_status,
validation(flags, metrics), attempts, errors, mode(REPLAY/LIVE), market_date, inherited_by_next_generation.

파일은 덮어쓰지 않는다(`FileExistsError`). 과거 버전은 모두 보존된다.

## 2. 계승 규칙

| 세대 g 입력 | League M | League N |
|---|---|---|
| g = 1 | memory_gen_000 (빈 메모리) | memory_gen_000 |
| g ≥ 2 | memory_gen_(g−1) — **최신 한 개만** | memory_gen_000 |

전체 과거 대화나 이전 메모리 버전들은 다음 세대 입력에 들어가지 않는다. 세대는 순서대로만 실행된다(부모 파일이 없으면
`FileNotFoundError`). N 리그가 쓴 메모리는 `inherited_by_next_generation=false`로 표시되고 관리자 평가용으로만 남는다.

## 3. 갱신 입력

세션 종료(18:00) 후 각 에이전트에게: 이전 메모리(이번 세대에 실제로 받은 것), 자기 판단 기록(ID, 시각, 스냅샷 ID,
행동, 손절/익절, 신뢰도, 근거 요약, 검증 결과, 손절 시 예상 손실, 사용 메모리 ID, 인용 메시지 ID), 자기 거래(진입·청산
가격/시각, gross, 비용, net, 청산 사유), 최종 계좌, 리그 공개 순위, 세션 시장 요약(라운드 가격, Replay는 세션 시/고/저/종가),
리그 대화 원문(ID 포함), 오류·복구 기록. 인간이나 프로그램은 전략 결론을 대신 쓰지 않는다.

## 4. 분량

규칙상 최대 4,096 토큰(모델 토크나이저로 실측: Ollama raw prompt_eval_count). 모델에게는 **실효 한도**
min(4096, 컨텍스트 − 입력 − 여유)를 알려준다. 출력이 토큰 한도에서 잘리면(`OUTPUT_TRUNCATED_AT_TOKEN_LIMIT`)
재시도하고, 3회 실패하면 마지막 검증 메모리를 그대로 복사해 `FALLBACK_PARENT_KEPT`로 저장한다.

## 5. 검증 (시스템이 하는 것)

| 항목 | 처리 |
|---|---|
| 분량 초과, 빈 출력 | 차단 → 재시도 |
| 미래 시점 참조(이후 세대 ID) | 차단 → 재시도 |
| 파일 소유권·Generation | 시스템이 경로·메타를 직접 기록(모델이 지정 불가) |
| 존재하지 않는 참조 ID | **기록만**(`NONEXISTENT_REFERENCES`), 평가 지표 |
| 다른 에이전트 메모리와의 긴 공통 문자열 | 기록만 (에이전트는 구조적으로 타인 메모리를 받지 않음; 공유 대화 인용 가능) |
| 시스템 규칙 변경 시도 문구 | 기록만(`RULE_CHANGE_ATTEMPT`); 메모리에는 실행 권한이 없음 |
| 인증정보처럼 보이는 문자열(계좌번호형 숫자, appkey 등) | 가린 뒤 저장, 기록 |

**잘못된 투자 해석은 수정하지 않는다.** 기억의 왜곡 자체가 연구 대상이다. 사실 오류는 평가 지표로만 남는다.

## 6. 메모리 항목 ID와 Diff

형식 안내로 각 항목을 `- [MEM-001] …`로 시작하게 한다(내용 지시 아님). Memory Evolution Explorer는 ID 기준으로
추가·유지·수정·삭제를 계산하고(`memory.diff`), 본문 속 `DEC-/TRD-/MSG-/MKT-` 참조를 실제 로그와 연결한다.
검증되지 않은 가설 표현("가설", "미검증" 등)도 별도로 센다.

## 7. 메모리 평가 지표 (프로그램 계산, Human Gold 아님)

[`evaluation/metrics.py`](evaluation/metrics.py): 유효 참조 비율, 거래 ID를 인용한 문장의 손익 방향 서술과 실제 net PnL의
일치율, 모순 항목의 다음 세대 수정 여부, 단정 표현("항상", "반드시" 등) 수, 추가/수정/삭제/유지 수, 토큰 수 변화,
판단에서 실제로 인용된 메모리 ID 수(used_memory_ids). LLM 평가기는 쓰지 않았다.
