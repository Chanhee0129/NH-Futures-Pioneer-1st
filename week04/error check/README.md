# NH REST API 오류 재검토 작업

2026-11-06. 기존 `../error_audit`는 그대로 보존했고, 이번 검토와 코드는 이 폴더에서 진행했다.

**2026-11-07 추가:** 스크린샷 20장에 있는 7개 팀·14건을 질문과 답변으로 연결했다. 팀 간 및 우리 후보와의 중복, 정상 동작 설명, 답변 미포함을 [discord_duplicate_review.md](discord_error_reports/discord_duplicate_review.md)에 정리했다. 기존 문서에도 국내 미사용 체결 필드와 해외 종료 키에 관한 운영진 답변을 반영했다.

**먼저 [REVIEW.md](REVIEW.md)를 읽으면 된다.** 기존 35개 후보를 전부 다시 분류했고, 우선 검토할 8개 묶음과 신규 토큰 만료정보 불일치 후보를 정리했다. ‘8개’는 확정된 독립 서버 오류 개수가 아니라 우선 검토·제보 대상으로 정리한 묶음 수다.

## 폴더 구성

2026-11-07 파일을 용도별로 정리했다. 루트에는 이 안내문과 종합 판단인 `REVIEW.md`를 둔다.

| 폴더 | 내용 |
|---|---|
| `discord_error_reports/` | 디스코드 제보 14건·답변·팀별 중복 검토, JSON·CSV 목록 |
| `reports/` | 상세 검토, 제보 초안, 특수상황 실험 계획, 명세 확인 기록 |
| `scripts/` | 조회 검증기, 기존 로그 재계산, 무통신 검사 코드 |
| `evidence/` | 재계산 결과 JSON과 실행별 요청·응답 기록 |

| 파일 | 용도 |
|---|---|
| [discord_duplicate_review.md](discord_error_reports/discord_duplicate_review.md) | 팀별 14건·답변 연결·우리 후보 중복 판단 |
| [discord_report_register.csv](discord_error_reports/discord_report_register.csv) | 엑셀에서 열 수 있는 제보 목록 |
| [discord_report_register.json](discord_error_reports/discord_report_register.json) | 원문 캡처 번호·질문·답변·판정의 구조화 기록 |
| [REVIEW.md](REVIEW.md) | 최종 판단·우선순위·기존 35개 전체 판정 |
| [submission_drafts.md](reports/submission_drafts.md) | 제출용 8개 초안과 다종목 빈 응답 보조 초안. 외부 미전송 |
| [review_existing_behaviour.md](reports/review_existing_behaviour.md) | 원본 요청·응답 대조, 과장된 해석 수정, 신규 인증 후보의 계산 |
| [review_existing_specs.md](reports/review_existing_specs.md) | 명세·SDK의 문서 불일치와 정상 설계 구분 |
| [new_candidates_offline.md](reports/new_candidates_offline.md) | 추가 정합성 탐색 결과 및 오탐 제외 |
| [edge_case_plan.md](reports/edge_case_plan.md) | 유지증거금·만기·복수 주문 실험 절차와 오류 판정 기준 |
| [source_checks.md](reports/source_checks.md) | 현재 공식 웹 문서 확인 내역과 접근 한계 |
| [existing_behaviour_evidence.json](evidence/existing_behaviour_evidence.json) | 주요 근거 추출·인증 11건 재계산·입력 파일 해시 |
| [offline_invariants.json](evidence/offline_invariants.json) | 행수·OHLC·날짜·호가 검사 결과와 입력 파일 해시 |

## 이번에 실제 수행한 일

- 기존 명세·친구의 시험 코드·원본 모의 기록을 대조했다.
- 저장된 현재가 응답 12건, 차트 4쌍, 인증 11건을 독립 검산했다. 인증 만료정보 불일치는 한국시간 해석에서 9건이다.
- 완전한 로그 7개에서 행수 82건, OHLC·날짜 각 1,487건, 양수 양쪽 호가 370건을 검사했다. 이 범위의 위반은 없었다. 반복 봉을 포함하므로 독립 봉 1,487개가 아니다.
- 새 모의 인증 요청 2회를 시도했으나 둘 다 `[Errno 11001] getaddrinfo failed`로 종료됐다. HTTP 응답은 없었고 이후 조회 및 주문은 실행되지 않았다.

실행 기록: [요약](evidence/run_20261106_164309_713184/summary.json), [마스킹 요청 로그](evidence/run_20261106_164309_713184/requests.jsonl). 이 통신 실패는 실행 환경의 제약으로 분류했으며 NH 서버 오류 제보에 포함하지 않는다.

## 재실행

프로젝트 루트 PowerShell에서 실행한다. Python 3.10 이상, 표준 라이브러리만 사용한다.

통신 없이 계획만 확인:

```powershell
python -X utf8 "week04/error check/scripts/audit_readonly.py"
```

모의 API 인증·조회 재검증:

```powershell
python -X utf8 "week04/error check/scripts/audit_readonly.py" --online
```

특정 시장만 조회:

```powershell
python -X utf8 "week04/error check/scripts/audit_readonly.py" --online --only overseas
```

국내는 `week02/.env`의 `NH_ENV=DEMO`, `NH_APP_KEY`, `NH_APP_SECRET`을 사용한다. 해외는 `week03/.env`의 `NH_ENV=DEMO`, `NH_OVERSEAS_DEMO_APP_KEY`, `NH_OVERSEAS_DEMO_APP_SECRET`을 사용한다. 설정을 바꾸거나 토큰을 파일에 저장하지 않는다.

호스트는 모의 서버로 고정했고, 인증·조회 경로만 허용한다. 실계좌·주문·정정·취소·토큰폐기 기능은 없다. 호출 간격은 0.8초 이상, 실행당 최대 70회이며 자동 재시도하지 않는다. 인증 응답의 `scopes=S`를 확인해야 조회를 진행한다. 결과는 이 폴더의 `evidence/run_<한국시간>/`에 저장된다. 실패한 요청의 빈 응답을 F24 같은 서버 문제로 자동 판정하지 않는다.

기본 종목은 국내 A676C000, 해외 MESZ26/MNQZ26이다. 만료 후에는 `--domestic-symbol`, `--overseas-symbol`, `--second-overseas-symbol`로 유효한 월물로 바꾼다. 현재 검증기의 해외 거래소 코드는 FCME로 고정되어 있으므로 다른 거래소 종목을 바로 넣지 않는다.

날짜 지정·미지정 각각 `req_qty=1/5/50`을 비교하고, 동일 페이지 반복 또는 빈 페이지이면 연속조회를 멈춘다. 재실행 기록은 관측 자료이며 오류 확정 판정은 명세·거래일·종목 상태와 대조해야 한다.

저장된 기존 응답 재계산:

```powershell
python -X utf8 "week04/error check/scripts/verify_existing_evidence.py"
python -X utf8 "week04/error check/scripts/audit_invariants.py"
```

안전 단위검사:

```powershell
python -X utf8 "week04/error check/scripts/test_audit_readonly.py"
```

검사는 실서버에 연결하지 않는다. 기본 실행의 무통신, 실계좌·주문 경로 차단, 리다이렉트 차단, 인증 응답의 모의 범위 확인, 토큰·개인정보 제거를 검증한다.

## 다음 실험 순서

1. 연결 가능한 실행 환경에서 위 조회 검증기를 실행해 차트 날짜 조건의 우선순위, 유효 종목별 다종목 대조를 보강한다.
2. 별도 모의 실험에서 정정 원주문번호와 해외 취소 이력의 재현 횟수를 늘린다. 이 검증기는 주문을 실행하지 않으므로 `reports/edge_case_plan.md`에 따라 별도 주문 실험을 진행해야 한다.
3. 운영진에 유지증거금 시험용 잔고 조정 계정과 모의 강제청산·만기 처리 정책을 확인한다. 기존 거래 계좌에서 의도적으로 손실을 키우는 방식은 재현성이 낮다.
