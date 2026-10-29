# Week02 최종 통합 리뷰 및 공유 검증

> 과거 조사·검증 기록입니다. 현재 거래 규칙은 [README](../README.md), 현재 실행 방식과 최신 검증은 [10월 29일 수정 기록](../EXECUTION_FLOW_UPDATE_20261029.md)을 참고하세요.

검증일: 2026-10-29 KST. 거래 서버 인증·조회·주문·취소·정정 없이 오프라인으로 검증했습니다.

## 기준과 보존

- 기준 브랜치: `fix/1-avg-price-review`, HEAD `7cc6c305444ce1bed445fb4a62c1d5f5b134e9a3`.
- `feat/1-week02-ktb10`의 `e0cea584ef80039923e1a1389e572b73baa3c79e`보다 평균체결가 수정 커밋 1개 앞서 있습니다. 새 공유 브랜치는 이 커밋을 부모로 사용하므로 평균가격 수정이 누락되지 않습니다.
- 공유 브랜치: `fix/1-week02-recovery-review`. 기존 미커밋 Phase 1·2 작업을 포함합니다. 기존 브랜치를 reset/rebase하지 않습니다.
- 작업 시작 시 40개 파일의 내용과 SHA-256을 로컬 Git 내부 감사 폴더에 백업했습니다. 실제 결과와 선행 Mock 결과는 수정하지 않았습니다.

## 발견한 결함과 최소 수정

### 미사용 평균체결가의 양수 신뢰

사용자가 전달한 NH선물 운영진 공식 답변을 반영합니다. 운영진에게 이 작업 중 새 문의를 보낸 것은 아닙니다.

| 필드 | 확인된 의미 / 처리 |
| --- | --- |
| `occurs1_avg_exec_pric` | 미사용, 0 반환 정상. 원문·형식 파싱 결과만 보존 |
| `occurs1_per_exec_qty`, `occurs1_ptt_exec_cnt` | 미사용. 수량·VWAP 복원에 사용하지 않음 |
| `occurs1_exec_pric` | 체결가격 확인용. 다계약 확정 VWAP라는 근거는 없음 |
| `open-interest.occurs1_avg_pric` | 보유 포지션 평균단가. 주문별 체결 VWAP 대체 불가 |

기존 코드는 미사용 평균가 필드가 양수이면 `reported_average`로 승격하고 확정 손익을 계산할 수 있었습니다. 기존 테스트도 그 동작을 정상으로 기대했습니다. 이는 새로 전달된 공급자 계약과 충돌하므로 수정했습니다.

`verified_order_average()`는 현재 API에서 검증된 VWAP 출처가 없음을 반영해 None을 반환합니다. `orders()`는 `avg_price=None`을 유지하고 일반 체결가격만 참고가격으로 사용합니다. `raw_avg_exec_price`, `reported_avg_price`, 형식 상태는 감사용으로 보존하며 `average_field_usage=unused_provider_confirmed`를 명시합니다. 과거 `reported_average`라는 내부 이름도 검증 근거로 인정하지 않습니다.

기존 3개 테스트의 기대값을 수정했습니다: 양수 미사용 평균가의 확정 손익 차단, 다중 청산의 수량 가중 **참고**가격 계산, 과거 출처 이름만으로 확정 평균 인정 금지. 정상 숫자 파싱, 0/누락/null/비정상 타입과 잔고수량 독립 검증은 유지합니다. 새로 추가한 검사에서는 미사용 수량 필드가 비정상적으로 커도 체결수량 계산에 영향을 주지 않는지 확인했습니다.

실행 완료와 가격 검증은 별개입니다. 현재 경로에서 확정 VWAP·확정 손익은 미검증이며 참고손익만 별도 표시합니다. 미래에 공식 체결 이벤트로 검증된 VWAP를 복원하려면 별도 구현·검증이 필요합니다. 이번에 추가하지 않았습니다.

### 실제 실행 경로와 테스트

기존 192개를 먼저 재실행해 191 PASS / 1 SKIP을 확인했습니다. 역사적 재현의 legacy 분기를 새 기본 정책의 증거로 잘못 해석하지 않도록 별도 통합 테스트 8개를 추가했습니다.

`test_release_integration.py`는 `execute_demo`가 실제 `DemoSession`을 생성하고 실제 `DemoBroker.request/_request_once/send_order`를 호출하도록 연결합니다. 인증, 관측 마감의 고정 SELL 신호, HTTP transport, 거래 후 분봉 저장만 Mock입니다. 실제 신호 데이터 수집이나 서버 인증까지 검증했다고 주장하지 않습니다. socket/urllib 진입은 차단합니다.

| 시나리오 | 실제 Mock 결과 |
| --- | --- |
| 정상 | 15:00 SELL 10 → 15:30 BUY 10 → 잔고 0 확인 |
| 주문내역 3회 타임아웃 후 복구 | 조기 청산 없음, 15:30 청산 |
| 15:15 복구 | 주문·잔고 대조 후 15:30 청산 |
| 15:29 복구 | 최신 검증 후 15:30 청산 |
| 15:30까지 장애 지속 | 청산 주문 0회, ATTENTION / DUE_BLOCKED, 수동 대응 저장 |
| 청산 접수 후 응답 유실 | 기존 주문 유일 대조, 청산 전송 1회, 잔고 0 확인 |

현재 소스 해시와 요청량은 [새 통합 재생 결과](investigations/recovery_release/integration_replay.json)에 있습니다. 새 자료의 해시는 Git blob과 일치하도록 UTF-8 LF로 정규화해 Windows CRLF checkout 차이를 제거합니다. 선행 Mock JSON은 당시 소스에 대한 결과이며 현재 소스 해시와 다를 수 있습니다.

## 주문 안전성과 정책 리뷰

- 최신 주문·잔고·청산가능수량·방향·종목·거래일·연결 키 대조, Phase 1 전송 직전 재검증 유지.
- 실제 전송 직전 KST/정책/180초 작업 기한 검사, 15:35 이후 신규 주문 차단 유지.
- 동일 프로세스 주문 lock·감시 lock, 하루 중복 진입 방지, 기존 intent와 누적 체결수량 대조 유지.
- 응답 유실·상태 불명·부분체결 중 읽기 장애에서 중복 주문 금지 유지.
- 재시작은 상태 checksum·저장 정책·실제 모의계좌 주문/잔고를 다시 대조. 테스트는 해당 조회를 Mock으로 수행.
- 정상 완료는 잔고 0·관련 미체결 없음과 체결 대조가 필요. API 응답 성공만으로 완료 표시하지 않음.
- 기본 `scheduled_only`와 명시적 지연 정책의 활성화 조건은 변경하지 않음.
- 정상 통신·보유 중 명시적 사용자 중단의 기존 정리 정책은 유지. 조회 장애 중 중단은 동일 권한을 부여하지 않음.

전송 직전 검증과 복구 정책을 변경해야 하는 신규 Critical/High 결함은 이번 리뷰에서 발견하지 못했습니다. 미사용 평균가 신뢰 결함은 수정하고 재검증했습니다. 아래 서버 원자성 한계는 로컬 재조회로 해결됐다고 표시하지 않습니다.

## 호출량과 검증 범위

통합 Mock에서 14:59~종료까지 측정한 요청 수입니다. 인증과 주문가능수량 조회는 Mock으로 대체했으므로 아래 수에 포함되지 않습니다. 실제 페이지 수·응답 지연·갱신 횟수에 따른 서버 호출량을 보장하지 않습니다.

| 시나리오 | order-history | open-interest | price / price-bid | order |
| --- | ---: | ---: | ---: | ---: |
| 정상 | 66 | 66 | 1 / 2 | 2 |
| 3회 실패 | 69 | 66 | 1 / 2 | 2 |
| 15:15 복구 | 74 | 56 | 1 / 2 | 2 |
| 15:29 복구 | 86 | 29 | 1 / 2 | 2 |
| 15:30 지속 장애 | 83 | 22 | 1 / 1 | 1 |

요청별 1초/2초 백오프와 소진 후 30초→60초 감시를 구분했습니다. 서버 호출 한도 준수 여부는 공식 한도와 실제 페이지 수를 확인해야 하며 **NOT VERIFIED**입니다.

```powershell
python -B -X utf8 -m unittest discover -s week02/tests -v
python -B -X utf8 -m unittest discover -s week02/tests -p test_release_integration.py -v
python -B -X utf8 week02/tests/test_release_integration.py --export week02/archive/investigations/recovery_release/recheck.json
git diff --check
```

실제 전체 재실행: **200개 / PASS 199 / FAIL 0 / SKIP 1**, 8.229초. SKIP은 기존 WebSocket 미구현 검사입니다. 과거 README에 있던 총수와 PASS+SKIP 불일치는 현재 README에서 실측값으로 바로잡았습니다. 선행 보고서는 작성 당시 기록으로 보존하며 이 문서의 재검증 결과를 우선합니다.

테스트에는 위험을 차단한 검사와 잔존 위험을 재현한 검사가 함께 있습니다. 외부 HTS가 마지막 조회 직후 체결되는 TOCTOU 재현의 PASS는 원자적 청산 보장을 의미하지 않습니다.

## 공유 범위와 보안

소스, 회귀 테스트, 로컬 로그 분석기, 선행 Phase 1·2 보고서, 민감정보 없는 Mock/진단 자료를 공유합니다. `.env`, runtime, 모델/환경 캐시, 임시 백업, 개인 경로의 실행 로그를 새로 추가하지 않습니다. 작성자 정보는 인증된 Jihyunjune의 GitHub noreply 식별자를 저장소 로컬 설정으로 사용합니다.

기준 커밋에는 기존 10월 27일 결과 파일들이 이미 포함돼 있습니다. 이번 커밋은 이 파일들을 새로 추가하거나 수정하지 않습니다. 기존 events 파일의 개인 PC 경로도 새 변경에서 옮겨 적지 않습니다. 따라서 “전체 Git 이력에 원본 결과/개인 경로가 없다”고 주장하지 않습니다. 기존 공개 범위를 바꾸는 이력 정리는 이번 작업 범위가 아닙니다.

공유 후보와 기존 추적 파일을 포함한 Gitleaks 검사에서 발견 0건입니다. 최종 staged 내용도 별도로 검사합니다. 검사 도구 통과가 모든 종류의 민감정보 부재를 보증하지는 않습니다. 로컬 Git 내부에 수정 전 백업·해시·전체 테스트 출력·검사 보고서를 보존합니다.

## 남은 운영 위험과 찬희 검토 순서

실제 서버 인증/모의 주문/장애 복구는 **NOT VERIFIED**입니다. 10월 28일 실제 장애 원인은 로그가 없어 미확정입니다. 서버 청산 전용·원자적 수량 제한 지원과 서버 접수시각 보장도 미확인입니다. 프로세스 종료 중 예약 작업, 외부 알림 전달, 운영자 인수를 코드가 보장하지 않습니다.

검토 순서: 현재 README → 이 문서 → `run.py`와 새 통합 테스트 → [Phase 2 운영 정책](PHASE2_RECOVERY_OPERATIONS.md). 이전 상세 근거는 [평균가격](AVERAGE_PRICE_REVIEW.md), [조회 복구](READ_RECOVERY_REVIEW.md), [지속 장애](PERSISTENT_OUTAGE_SAFETY_REVIEW.md), [Phase 1](EXIT_SAFETY_PHASE1_REVIEW.md), [Phase 2](PHASE2_RECOVERY_REVIEW.md)에서 확인합니다.

```powershell
git fetch origin
git diff origin/feat/1-week02-ktb10...origin/fix/1-week02-recovery-review -- week02
```

새 브랜치에는 평균가격 선행 커밋과 이번 통합 커밋이 모두 포함됩니다. 원래 작업 브랜치에 반영할 때 두 커밋의 의존성을 함께 검토하세요. PR 생성과 Merge는 이번 작업에서 수행하지 않습니다.
