# week04/error_audit — NH선물 REST API 오류 감사

NH선물 REST API Pioneer 1기 team-10 의 오류 제보용 감사 결과입니다. 공식 명세(개발자센터 49개 API)·공식 Java SDK·실제 모의서버 응답을 대조해 **확인된 독립 오류 24건**(제출 추천 24건)을 정리했습니다.

## 팀원용 시작점

| 문서 | 용도 |
| --- | --- |
| [reports/NOTION_ERROR_REPORT.md](reports/NOTION_ERROR_REPORT.md) | **노션에 붙여넣기용** 전체 오류 정리 (요약표 → 항목별 현상·명세·재현·영향·제안) |
| [reports/submission_drafts.md](reports/submission_drafts.md) | 제보 양식에 맞춘 24건 초안 |
| [summary.md](summary.md) | 감사 요약, 상위 5개, 섹션별(자료 확보·정적 감사·다종목·거래정합성·증거금·안전장치) 결과 |
| [reports/approval_request.md](reports/approval_request.md) | 모의서버 테스트 실행 기록(읽기 전용 3회차, 모의주문 10건) |

## 산출물

| 파일 | 내용 |
| --- | --- |
| [findings.jsonl](findings.jsonl) | 후보 35건의 구조화 기록 (ID, 요약, URL, 명세 원문, 요청, 기대/실제, HTTP/코드, 최초 시각, 재현 횟수, 증거 경로, 영향, 중복, 제안, 검증 수준) |
| [duplicate_index.json](duplicate_index.json) | 기존 제보 15건과의 대응표 |
| [test_matrix.csv](test_matrix.csv) | 오프라인 검사(S-xx), 읽기 전용 실측(T-xx, R-xx), 모의주문(P-xx) 결과 |
| [spec_inventory.md](spec_inventory.md) | 수집 자료·버전·SHA256·추출 항목 |
| [spec_contracts.json](spec_contracts.json) | 개발자센터 명세 49개 구조화 추출 |
| [evidence/](evidence/) | 민감정보 마스킹 증거: 명세 JSON, 백엔드 IO 포맷, 응답 코퍼스, 재생 통계, 실측 로그(`live_readonly_*`, `paper_orders_*`), 시나리오 결과, 문서 해시 |

## 도구 (tools/)

| 스크립트 | 역할 | 서버 호출 |
| --- | --- | --- |
| `build_contracts.py` | 개발자센터 명세 JSON → `spec_contracts.json` | 없음 |
| `static_checks.py` | 명세 내부 모순 자동 검사(필수/설명 상반, 부모·자식 필수, 배열 메타) | 없음 |
| `sdk_vs_web.py`, `classstrings.py` | SDK API.md·jar 바이트코드 ↔ 웹 명세 비교 | 없음 |
| `errcodes.py` | 오류코드 페이지 ↔ SDK 오류문서 ↔ 정의서 전사 비교 | 없음 |
| `build_corpus.py`, `corpus_vs_spec.py`, `replay_checks.py` | 저장 응답(팀 로그·제3자 캡처) ↔ 명세 대조 | 없음 |
| `offline_trade_scenarios.py`, `offline_margin_scenarios.py` | 거래정합성 시나리오 A~K, 증거금 정의 감사 | 없음 |
| `live_readonly_tests.py`, `live_readonly_round2.py` | 모의서버 **읽기 전용** 실측 (승인 하 실행) | 조회만 |
| `paper_orders.py`, `paper_orders_ovs.py` | 모의주문 P-01~P-03 기록용. **재실행 시 새 주문이 나가므로 승인 없이 실행 금지** | 주문 |
| `write_findings.py`, `write_notion_report.py`, `collect_evidence.py`, `build_inventory.py` | 산출물 생성 | 없음 |

재현 순서(오프라인): `build_contracts.py` → `static_checks.py` → `sdk_vs_web.py` → `build_corpus.py` → `corpus_vs_spec.py` → `errcodes.py` → `replay_checks.py` → `offline_*_scenarios.py` → `write_findings.py` → `write_notion_report.py`. 입력 원본(개발자센터 JSON, SDK clone, 마스터 파일)은 세션 스크래치에 있었고 해시는 `evidence/doc_inventory.json` 에 있습니다. 개발자센터 명세는 `https://apidev.futures.co.kr/dev-center-api/api/guide/detail?apiId=<id>&ver=1&apiType=H|W` 로 다시 받을 수 있습니다.

## 안전 원칙

- 기본 OFFLINE. 모의서버 호출은 사용자 승인 후에만, 호출 간격 0.7초 이상, 주문은 접수 확인 후 다음 단계, 타임아웃 시 재전송 금지, 잔고 0·미체결 0 확인 전 종료 금지.
- 실계좌 호출 0회. 인증 정보는 `~/NHFutures/config/config.yaml` 에서만 읽고 어디에도 기록하지 않습니다.
- 계좌번호·사용자ID·IP·토큰·키는 저장 전 마스킹(`***MASKED***`)했고 저장소 전체 누출 검사를 통과했습니다.
