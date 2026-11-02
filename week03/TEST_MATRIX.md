# 요구사항별 실제 자동검증 위치

실제 실행 횟수와 통과/실패/skip은 results/tests_report.json 참조. 아래는 테스트 매핑이며 계좌 검증이 아니다.

|번호|요구사항|테스트|
|---:|---|---|
|1|정상 상승|test_normal_long|
|2|정상 하락|test_normal_short|
|3|충격 기준 미만|test_small_shock|
|4|확률 stale|test_stale_probability|
|5|MNQ 방향 불일치|test_mnq_mismatch|
|6|미완료봉|test_incomplete_bar|
|7|미래정보 차단|test_future_bar_excluded, test_future_receive_not_in_features, test_future_changes_do_not_change_past_decisions|
|8|재개장 차단|test_reopen_and_event|
|9|DST|test_dst_conversion|
|10|미검증 종목 코드|test_nh_code_unverified|
|11|중복 주문|test_duplicate_request_not_resent|
|12|부분체결/VWAP/취소 확인|test_partial_fill_cancel_and_vwap|
|13|접수와 체결 구분|test_ack_is_not_fill, test_unknown_submission_not_retried|
|14|조회 장애 재동기화|test_restart_requires_reconciliation|
|15|청산 실패|test_exit_failure_never_flat|
|16|일일 손실/진입 제한|test_atr_and_daily_limits|
|17|rate limit 재시도|test_rate_limit_bounded_retry, test_http_451_not_retried|
|18|보유 중 재시작|test_restart_requires_reconciliation|
|19|갭/슬리피지|test_large_gap_can_exceed_planned_stop, test_slippage_not_double_counted|
|20|실제/합성 구분|test_mixed_provenance_rejected, test_artifact_provenance_and_cost_matrix|
|21|주문/체결 시각 불일치|test_fill_clock_mismatch, test_quote_after_provider_future_blocked|
|22|시장/outcome 변경/종료|test_identity_change, test_bad_probability_book, test_invalid_selection|

추가: 5분 as-of 과거 선택, 완성봉 중복/공백, 신호 부호와 거래방향 분리, 비용 이중계상 방지,
시장 잠금 해시, 단일 writer, 다음 호가 체결, 미래 라벨 부족, 훈련/평가 날짜 경계,
NH read 및 실제 계좌 주문 차단을 검증한다.

11/2 추가 모의 어댑터 테스트: `tests/test_nh_demo.py`.
실계좌/host 차단, 1계약·종목·유형 제한, 명시적 플래그, 비밀정보 로그 제외,
응답 유실·조회 장애·전송 후 재시작·계정 변경, 기존 잔고/미체결 차단,
00000 성공 코드와 비정상 거부 판정 복구, 평균가 0, 수수료 이중계상 방지를 검증한다.
자동 테스트는 모두 합성 응답이며 실제 계좌 검증과 분리한다.
최신 전체 실행 결과는 `results/demo_roundtrip_20261102/tests_report.json` 참조.

후속 shadow 검증: `tests/test_shadow.py`의 17개 테스트를 포함해 전체 132개 통과.
진행봉 변동/완료봉 안정화, 시계 증빙의 이용 가능 시점·해시, 잘못된 종목,
미완성 봉과 2초 확정 대기, 수집 실패 시 중복 제거 상태, CLOB 차단과 무강등,
다음 호가 체결, 계정 손실/동기화 차단, 실제·합성 혼합 금지, 주문 활성화 플래그 거부를 확인한다.
현재 전체 실행 결과는 `results/election_shadow_20261102/tests_report.json` 참조.

후속 B3 모의주문 연결: `tests/test_b3_demo.py`, `tests/test_polymarket_diagnostics.py`.
41개 추가 후 **173 PASS / 0 FAIL / 0 SKIP**.
실제 API와 같은 필드의 Mock 응답으로 B3→다음 호가→intent→체결 대조→위험 청산까지 확인한다.
전송 직전 조회 지연, 응답 유실/중복/모호한 주문, 취소 ACK와 실제 취소 구분, 청산 실패,
재시작·계정/설정 변경, 손실/횟수 한도, 손절 갭, 미래 관측, 합성/실제 경계가 포함된다.
최신 결과는 `results/b3_integration_20261102/tests_report.json`, 재생 명령은 `B3_INTEGRATION.md` 참조.

최종 과제는 원자재 MCL이며 최신 결과는 `results/commodity_oil_20261102/tests_report.json`이다.
기존 173개는 `config/equity_legacy.yaml`을 명시한 회귀 테스트로 유지했다.
`test_commodity.py`의 22개를 더해 **195 PASS / 0 FAIL / 0 SKIP**.
MCL 0.01 가격틱·100배 승수·비용·Decimal 손절 경계, 범위 확장 필터, 금/주가지수 비의존,
잘못된 상품·옛 포지션/시각 증빙·미검증 원유 시각 차단, 주가지수 네트워크 주문 비활성화를 검증한다.
원유의 Mock B3 연결 재생은 `python -m week03.tests.replay_oil_integration --output NEW_DIRECTORY`다.
