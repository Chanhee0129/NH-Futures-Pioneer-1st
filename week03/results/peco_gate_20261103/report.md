# PECO 최종 안전성 Gate Audit 결과

- **RESEARCH_READY PASS / DEMO_API_READY PASS(읽기 사전점검) / AUTO_DEMO_READY BLOCKED**.
- 원천 가격 신선도 미검증 Gamma 후보는 신규 진입 차단. ±2%p 신호와 Qwen Shadow는 유지.
- 기본 한도 2회/50 USD. 기존 주문 대조·응답 유실·청산·복구 메서드는 보존.
- NH 실제 읽기: 2026-11-03 17:19 KST MCLZ26 명세·08:00~07:00 세션·호가·매수/매도 가능수량 확인, 보유/미체결 0. 공식 8개 endpoint 필드 일치.
- 실제 주문·취소·MCL 체결 **0건**. `DEMO_API_READY`는 실제 체결/취소 검증이 아니다.
- 17:25 KST Gamma는 수신 가능하지만 원천 가격 신선도 false. 로컬 모델 서버는 연결 불가였고 기동/추론하지 않았다.
- 합성 LONG/SHORT 각각 collect → 후보1 → 차단1 → 연결실패 ABSTAIN1 → 보고서. NH 인증/주문0. 실제 수익성 결과가 아니다.
- 전체 **763 PASS / 3 FAIL / 1 SKIP**, 추가 subtests154 PASS. 3주차 **564 PASS**. 새 Gate29개. 집중검사169 PASS.
- 실패3개는 week02 토큰 유효기간 정책과 테스트의 충돌로 단독 재현했다. 시작 시 794초 남은 토큰에 5,047초 유효기간을 요구해 첫 과거시세 조회 전에 실패한다. 원인 분리용 메모리 수정만으로 3개 통과. 운영 파일 수정 없음.
- 아직 MCL 실제 체결/취소, populated 주문·잔고 행, 필드 시간대 일반성, 주문평균가격 의미, 최신 NH 모의시간 공지, 정치 데이터 원천 시각은 모두 별도 검증이 필요하다.
- 원격 Push·PR 및 예약 작업 없음. 이전 결과는 보존했다.

## 증빙

- `validation_summary.json`: 독립 Gate 판정과 테스트 집계
- `nh_readonly/`: 실제 읽기 결과와 공식 API 명세 원문
- `nh_field_comparison.json`: 사용 필드 8개 endpoint 대조와 한계
- `gamma_readonly.json`, `local_server_status.json`: 현재 데이터·모델 접근 상태
- `integration_long/`, `integration_short/`: SYNTHETIC 후보·차단·LLM 판단·비교 보고서
- `release_tests.xml/txt`, `targeted_tests.xml/txt`: 실제 실행 결과
- `week02_baseline.*`, `week02_unchanged.json`, `week02_diagnostic.*`: 독립 실패 재현·코드 동일성·메모리 원인 분리 실험

정확한 변경 범위, 명세 출처, 안전한 후속 연결 시험 절차는 [운영 감사 문서](../../docs/PECO_GATE_AUDIT.md)를 따른다. 현재 자동 모의주문 시작 조건은 충족되지 않았다.
