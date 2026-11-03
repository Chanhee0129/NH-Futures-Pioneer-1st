# 2026-11-03 Standalone LLM Shadow 연결 검증

판정: **연결 구현 PASS / 실제 NH MCL 체결 연결 미검증 / 저장소 전체 회귀 PARTIAL**.

찬희의 `d7b98273c1215bcb5188a8dc2dd8201f53764046`에서
`codex/week03-standalone-llm-shadow`로 작업했다. 기존 2주차 파일은 변경하지 않았다.
현재 모의주문을 실행하거나 이후 날짜의 예약 작업을 등록하지 않았다.

## 구현

- `week03/run.py`의 매매 경로는 LLM 판단을 읽거나 기다리지 않는다.
- 별도 `llm_shadow.py`가 세션별 가설 평가와 원본 이벤트 로그를 읽고 연결표를 만든다.
- 세션 ID + 신호 ID → 거래 ID → 진입/청산 주문번호 → 체결 → 총/순손익을 연결한다.
- 주문 요청 결과 UNKNOWN과 나중에 확인된 FILLED를 별도 필드로 보존한다. 재전송하지 않는다.
- 평가 시각·관찰자 도착 시각·근거 cutoff·유효기간·시장 정의 해시·모델·프롬프트 해시를 기록한다.
- 미래/누락 근거, 잘못된 JSON/Schema, 가짜 근거 ID, timeout/API 오류, 만료·늦은 판단은 Shadow ABSTAIN이다.
- 신호별 최초 판단은 영속화하며 뒤늦은 평가나 실행 중 프롬프트 변경으로 소급 수정하지 않는다.
- 현재 프로그램의 ±2%p, 청산 후 기준 재설정, 20틱 손절/익절, 60분 보유 등은 유지했다.
- 실제 수집 검사에서 발견한 수집 전용 종료 상태 오류를 수정했다. 주문 모드의 청산 판정은 변경하지 않았다.

## 오늘 사전 평가

`pretrade_context.json`은 2026-11-03 10:09:36 KST 공식 Gamma 메타데이터로 작성했다.
시장 562793의 민주당 상원 장악 Yes 결과 자산 ID와 공식 판정 규칙을 확인했다.
`codex_pretrade_review.json`은 이 대화의 Codex가 거래 전에 작성한 **실제 의미 평가**이며 API 응답으로 위장하지 않는다.
정확한 모델 스냅샷과 API 토큰 사용량은 확인되지 않았다.

판정: **INSUFFICIENT / ABSTAIN**.
입력에는 검증된 뉴스·정책 문서가 없다. 상원 시장 정의만으로 정치적 압박→이란 정책→원유 공급 위험을
입증할 수 없으며 H−/H0도 배제할 수 없다. 자료 부족에 따른 의미 판단이고 실제 S1 주문에 영향이 없다.
유효기간은 2026-11-03 23:30 KST까지다. 내일 이 파일을 새 평가처럼 사용하지 않는다.

## 실제 읽기 전용 검사

| 실행 폴더 | 결과 |
|---|---|
| `../single_run_20261103_101036_107d36` | Gamma 76.5% 두 번 수신. 최초 종료 시 기존 수집기의 감시 주기 경계 문제 발견. 종료 수정 후 복구 실행으로 COMPLETED 확인. 최초 실패/복구 이벤트 모두 보존 |
| `../single_run_20261103_101717_b3e41d` | 10:17:17~10:18:00 KST, Gamma 76.5% 수신, 수집·Shadow 모두 정상 COMPLETED |

마지막 실행의 `shadow_status.json`은 `COMPLETED`, `review_status=VALID`, `order_authority=false`다.
두 실행 모두 수집 전용이다. **실제 주문 0건, 실제 MCL 체결 0건, 거래 후보 0건**이다.
Gamma 표시 확률의 원가격 시각·신선도는 미검증이며 REAL_VERIFIED로 보고하지 않는다.
장기 수집기는 시작하지 않았고 검증에 사용한 두 프로세스는 종료됐다.

## 합성 end-to-end 검사

최종 자료: `synthetic_final/`. 모든 실행은 **SYNTHETIC / REPLAY / Fake Broker**다.
실제 standalone Executor를 사용해 1계약 진입, 체결 확인, 청산, 잔고 0 확인, 수수료 대조,
판단·거래·주문·체결 연결표 생성까지 실행했다. 실제 NH 주문은 없다.

| 시나리오 | S1 합성 순손익 | S2 동일 S1 체결 가정 | 필터 기여 |
|---|---:|---:|---|
| ALLOW | -22 USD | -22 USD | 필터 미적용 |
| VETO + 진입 응답 유실/재시작 | -22 USD | 0 USD | 손실 22 USD를 걸렀을 경우 |
| ABSTAIN | -22 USD | 0 USD | 손실 22 USD를 걸렀을 경우 |
| VETO + 이익 거래 | +18 USD | 0 USD | 이익 18 USD를 놓쳤을 경우 |

동일 손실 시나리오에서 ALLOW/VETO/ABSTAIN에 관계없이 브로커 주문 trace가 동일했다.
응답 유실 시에는 요청 상태 UNKNOWN을 보존하고 조회로 FILLED를 확인했다. 진입 재전송은 없었다.
신호 중복 관측과 리포트 재생성에서도 후보 1개·왕복 주문 2개·체결 2개·거래 1개를 유지했다.

S2 값은 **S1의 실제/합성 체결과 S1 기준 재설정 경로에 조건을 둔 기여 분석**이다.
독립 S2 실행 성과나 NH 체결이 아니므로 `s2_executable_net_pnl_usd`는 계산하지 않았다.
이 숫자는 전략 수익성·LLM 유효성을 입증하지 않는다.

## 테스트 결과

최종 전체 실행: `release_validation/test_report.json`, `junit.xml`, `pytest.log`.
2026-11-03 10:20:56 KST 기록, Python 3.10.11.

```text
python week03/scripts/validate_peco.py --output week03/results/llm_shadow_20261103/release_validation
678 passed, 3 failed, 1 skipped, 154 subtests passed
```

JUnit의 실제 testcase 기준 구분:

- 이번 새 Shadow 테스트: **28 PASS**.
- 찬희 standalone 기존 테스트: **44 PASS**.
- 나머지 3주차 테스트: **407 PASS**.
- 3주차 전체: **479 PASS / 0 FAIL**.
- 2주차: **199 PASS / 3 FAIL / 1 SKIP**.

실패한 2주차 테스트는 `week02/tests/test_token_lifetime.py`의 다음 세 항목이며 분리 실행에서도 재현됐다.

```text
test_expired_refresh_response_stops_before_cutoff_market_read
test_live_short_token_survives_early_start_and_refreshes_at_cutoff
test_preflight_still_blocks_buy_when_token_expires_before_close
```

이전부터 있던 짧은 인증 토큰의 시작 시점 처리와 새 테스트 기대값이 불일치한다.
해당 소스와 테스트는 기준 커밋 d7b9827과 Git blob이 정확히 같음을 확인했다.

```text
week02/run.py: b831711a649508999261e28b629fa841a5c971aa
week02/tests/test_token_lifetime.py: 3e09709420d7a5fb8cbddfb682b2ebd63d7b2a9e
```

2주차 보존 요구에 따라 수정하지 않았다. 전체 검사 실패를 통과로 바꾸거나 기존 수를 복사하지 않았다.
초기 검사 폴더들도 남겼으며 **최종 결과는 release_validation**이다.
초기 샌드박스의 loopback 연결 제한으로 실패한 HTTP 검사는 허용된 로컬 Mock 서버에서 재검증했다.

## 실행

저장소 루트에서 다음 명령은 실제 NH 모의주문 모드를 활성화한다. 이번 검증에서는 실행하지 않았다.
NH 해외 모의 키를 기존 비표시 입력창 또는 전용 환경변수로 제공해야 한다.

```powershell
python week03/run.py --mode demo --end 18:00 --max-entries 2 --daily-loss-usd 50 --llm-shadow file --shadow-review week03/results/llm_shadow_20261103/codex_pretrade_review.json
```

설정만 보려면 `--preview`를 추가한다. 종료가 이미 지났다면 미래 종료 시각을 지정한다.
실제 계약·거래시간·잔고·미체결·시세 사전검사는 기존 standalone 정책을 따른다.
LLM은 그 정책을 우회하거나 주문을 승인할 수 없다.

## 남은 항목

- 실제 MCL 모의 체결 이후 `llm_trade_links.csv`의 주문번호·체결가·손익 대조.
- OpenAI-compatible **실제 외부 모델** 호출: 키·모델 설정 없음. 로컬 Mock HTTP는 통과.
- 검증된 뉴스·정책 근거 보강과 다음 날짜의 새로운 사전 평가.
- Gamma 원가격 발생 시각 미검증 및 CLOB 접근 제한은 해결했다고 주장하지 않는다.
- 독립 S2 경로·지연 체결을 포함한 실행 가능 반사실적 손익은 계산하지 않았다.
