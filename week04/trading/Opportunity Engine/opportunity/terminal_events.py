"""거래 진행·실패를 고정 문구와 검증한 공개 필드만으로 표시한다."""
from datetime import datetime
import json
import sys

from .diagnostics import ERROR_CODE_PATTERN
from .nh_websocket import CONNECTION_PHASES, DISCONNECT_REASONS, EXCEPTION_TYPES, safe_disconnect_details


_MESSAGES = {
    "candidate": "규칙 후보 발생",
    "decision_requested": "LLM 검토 요청",
    "decision_approved": "LLM 진입 승인 · 주문기로 전달",
    "reviewed_candidate": "LLM 승인 · 주문 전 조건 확인 중",
    "rejected": "LLM 거절 · 이번 후보 진입 안 됨",
    "waiting": "LLM 대기 판단 · 이번 후보 진입 안 됨",
    "decision_blocked": "승인 후 재검사 차단 · 이번 후보 진입 안 됨",
    "decision_response_blocked": "LLM 응답 적용 실패 · 이번 후보 진입 안 됨",
    "decision_ignored": "LLM 응답 미적용 · 이번 후보 진입 안 됨",
    "expired": "후보 유효시간 만료",
    "execution_candidate_queued": "승인 후보 주문 전 검사 대기",
    "execution_candidate_blocked": "주문 연결 조건 미충족 · 이번 후보 진입 안 됨",
    "entry_blocked": "진입 전 검사 차단 · 이번 후보 진입 안 됨",
    "order_intent": "주문 전송 준비",
    "order_acknowledged": "주문 접수 응답 수신 · 체결 여부 확인 중",
    "order_rejected": "주문 거부 · 거래 상태 확인 중",
    "order_not_sent": "주문 전송 전 차단",
    "cancel_intent": "미체결 취소 요청 준비",
    "cancel_acknowledged": "취소 접수 응답 수신 · 잔고 확인 중",
    "execution_worker_failed": "거래 작업자 오류 · 주문·잔고 확인 필요",
    "execution_shutdown_incomplete": "거래 작업자 종료 미확인 · 주문·잔고 확인 필요",
    "execution_cycle_completed": "정상 종료 확인 · 다음 후보 대기",
    "account_poll_delayed": "계좌 조회 일시 제한 · 포지션 관리 유지·간격을 늘려 재조회",
    "account_poll_resumed": "계좌 조회 회복 · 포지션 관리 계속",
    "position_resume_started": "기존 포지션 관리 재개 · 신규 진입 없음",
    "execution_resumed": "저장된 포지션 복원 · 현재 계좌 확인 중",
    "execution_resume_verified": "기존 포지션 계좌 일치 확인 · 자동 청산 감시 중",
    "exit_signal_pending": "청산 조건 발생 · 계좌 조회 회복 후 청산 진행",
    "pipeline_halted": "통합 실행 중단",
    "history_unavailable": "과거 분봉 준비 실패 · 실시간 분봉 적재 대기",
    "broker_request_failed": "브로커 요청 응답을 확인하지 못함",
    "broker_response": "브로커 요청 오류 · 거래 상태 확인 중",
    "market_connection_failed": "웹소켓 연결·초기화 실패 · 신규 진입 중단",
    "stream_reset": "시세 처리 상태 초기화",
    "invalid_stream_record": "시세 메시지 검증 실패 · 신규 진입 중단",
}
_PHASES = {
    "IDLE": "신규 주문 대기",
    "ENTERING": "페어 진입 진행",
    "OPEN": "두 레그 진입 체결 확인",
    "CANCELLING": "미체결 취소·잔고 확인 진행",
    "EXITING": "청산 진행",
    "CLOSED": "잔고·미체결 없음 확인 · 거래 종료",
    "RECOVERY_REQUIRED": "주문·잔고 확인 필요 · 자동 재진입 중단",
}
_REASONS = frozenset("""
account_precheck_failed account_reconciliation_failed account_response_failed
account_rate_limited account_poll_recovered account_poll_resumed resume_pending_verification
authentication_failed request_preparation_failed response_unconfirmed
existing_account_position existing_account_open_order insufficient_orderable_quantity
candidate_expired candidate_expired_or_future llm_approval_expired_or_future
candidate_session_changed candidate_replaced_or_modified outside_entry_window
latest_snapshot_unavailable stale_execution_snapshot stale_execution_quote execution_quote_skew
stale_quote quote_skew cost_exceeds_opportunity additional_risk_recheck_failed
decision_provider_failed decision_worker_busy decision_coordinator_stopped
llm_review_validation_failed llm_review_expired llm_quant_recheck_failed llm_review_unavailable
llm_approved_direct_entry llm_enter_approved llm_approval_final
execution_submission_failed invalid_or_inactive_candidate unknown_candidate duplicate_decision_id
invalid_decision_schema missing_evidence llm_reject llm_wait
coordinator_not_accepting entry_guard_blocked entry_risk_check_failed entry_risk_check_blocked
execution_stopping execution_already_active entry_requested both_legs_filled account_reconciled
entry_incomplete exit_incomplete second_leg_margin_changed entry_pre_send_check_failed
entry_rejected_or_not_sent exit_rejected_or_not_sent order_outcome_unknown
cancel_outcome_unknown cancel_not_confirmed position_order_mismatch
unavailable_closable_quantity unsettled_order_before_exit unsettled_order_before_flat
exit_recovery_round_limit invalid_or_duplicate_order_ack
market_stream_invalid execution_recovery_required execution_worker_stopped decision_worker_stopped
execution_state_requires_review execution_close_requires_review shutdown_timeout
flat_verified_waiting_for_next_signal llm_candidate_revalidated quant_candidate_revalidated
candidate_submitted quant_threshold_crossed spread_converged spread_stop maximum_holding_time
holding_timeout session_close run_finished duration_finished
history_authentication_failed history_preparation_failed history_not_verified_or_insufficient
websocket_reference_unavailable history_seed_failed
feed_disconnected invalid_stream_data stream_clock_reversed stream_session_changed
delayed_stream_message future_stream_message crossed_or_locked_quote quote_time_reversed
trade_sequence_reversed trade_after_bar_finalized invalid_message_object invalid_message_header
invalid_message_body stream_symbol_mismatch invalid_tick_div invalid_exchange_time
outside_domestic_demo_session invalid_last_price invalid_execution_quantity invalid_cumulative_quantity
invalid_best_bid invalid_best_ask invalid_bid_depth invalid_ask_depth
dns_error timeout tls_error network_error http_error redirect_refused invalid_json
invalid_response_structure response_too_large transport_error invalid_status
""".split())
_REASONS = _REASONS | DISCONNECT_REASONS | {"market_connection_lost"}
_APIS = frozenset({"access_token", "open-interest", "order-history", "orderable-quantity",
                   "deposit", "price", "order", "cancel"})
_TRANSPORT = frozenset({"dns_error", "timeout", "tls_error", "network_error", "http_error",
                        "redirect_refused", "invalid_json", "invalid_response_structure",
                        "response_too_large", "transport_error", "invalid_status"})


def terminal_event(event):
    """파일 이벤트를 안전한 화면용 요약으로 바꾼다. 평상시 시세·조회 성공은 생략한다."""
    if not isinstance(event, dict):
        return None
    name = event.get("status") or event.get("event")
    if not isinstance(name, str):
        return None
    phase = event.get("phase")
    reason = event.get("reason")
    safe_reason = reason if isinstance(reason, str) else None
    if name == "state_changed":
        if not isinstance(phase, str) or phase not in _PHASES:
            return None
        message = _PHASES[phase]
    elif name in _MESSAGES:
        message = _MESSAGES[name]
    else:
        return None
    if name == "execution_candidate_blocked" and event.get("reason") == "llm_approval_required":
        # 규칙 후보가 LLM 검토로 넘어가는 정상 대기 단계는 실패로 표시하지 않는다.
        return None
    http_status = event.get("http_status")
    if name == "broker_response" and not (
            type(http_status) is int and http_status >= 400 or event.get("request_succeeded") is False):
        return None
    if name == "entry_blocked" and event.get("reason") == "account_precheck_failed":
        message = "계좌 사전 조회 실패 · 이번 후보 진입 안 됨"
    if name == "broker_request_failed" and event.get("request_attempted") is False:
        message = "브로커 요청 준비 실패 · 해당 요청 전송 안 됨"
    if name == "decision_response_blocked":
        message = {
            "decision_provider_failed": "LLM 검토 처리 실패 · 이번 후보 진입 안 됨",
            "llm_review_validation_failed": "LLM 응답 검증 실패 · 이번 후보 진입 안 됨",
            "llm_review_expired": "LLM 검토 중 후보 만료 · 이번 후보 진입 안 됨",
            "llm_quant_recheck_failed": "LLM 검토 전 매매 조건 재검사 차단",
            "llm_review_unavailable": "LLM 검토 처리 불가 · 이번 후보 진입 안 됨",
        }.get(safe_reason, message)
    if name == "execution_candidate_queued" and safe_reason == "quant_candidate_revalidated":
        message = "규칙 후보 주문 전 검사 대기"
    elif name == "execution_candidate_queued" and safe_reason == "llm_approval_final":
        message = "LLM 승인 후보 · 주문 실행 대기"
    if name == "reviewed_candidate" and safe_reason == "llm_enter_approved":
        message = "LLM 승인 후보 전달 · 추가 전략 검사 없음"
    level = "ERROR" if (name in {"broker_response", "broker_request_failed", "execution_worker_failed",
                                  "execution_shutdown_incomplete", "pipeline_halted", "market_connection_failed",
                                  "invalid_stream_record"}
                         or phase == "RECOVERY_REQUIRED"
                         or (name == "decision_response_blocked" and safe_reason in {
                             "decision_provider_failed", "llm_review_validation_failed", "llm_review_unavailable"})
                         or event.get("reason") == "account_precheck_failed") else "INFO"
    result = {"status": name, "level": level, "message": message}
    if isinstance(phase, str) and phase in _PHASES:
        result["phase"] = phase
    connection_phase = event.get("connection_phase")
    if isinstance(connection_phase, str) and connection_phase in CONNECTION_PHASES:
        result["connection_phase"] = connection_phase
    exception_type = event.get("exception_type")
    if isinstance(exception_type, str) and exception_type in EXCEPTION_TYPES:
        result["exception_type"] = exception_type
    if name == "market_connection_failed":
        diagnostic = safe_disconnect_details(event)
        for key in ("response_diagnostics", "close_message_kind"):
            if key in diagnostic:
                result[key] = diagnostic[key]
    if reason is not None:
        result["reason"] = reason if isinstance(reason, str) and reason in _REASONS else "details_in_log"
    api = event.get("api")
    if isinstance(api, str) and api in _APIS:
        result["api"] = api
    if type(http_status) is int and 100 <= http_status <= 599:
        result["http_status"] = http_status
    for key in ("close_code", "received_close_code", "sent_close_code"):
        if type(event.get(key)) is int and 1000 <= event[key] <= 4999:
            result[key] = event[key]
    codes = event.get("codes")
    if isinstance(codes, dict):
        filtered = {key: value for key, value in codes.items()
                    if key in {"errorCode", "code", "msg_cd", "rt_cd", "error_code", "err_cd"}
                    and isinstance(value, str) and ERROR_CODE_PATTERN.fullmatch(value)}
        if filtered:
            result["codes"] = filtered
    transport = event.get("transport_reason")
    if isinstance(transport, str) and transport in _TRANSPORT:
        result["transport_reason"] = transport
    for key in ("orders_sent", "cancels_sent"):
        if type(event.get(key)) is int and 0 <= event[key] <= 1_000_000:
            result[key] = event[key]
    delay = event.get("retry_after_seconds")
    if type(delay) in (int, float) and 0 <= delay <= 86400:
        result["retry_after_seconds"] = delay
    if type(event.get("request_attempted")) is bool:
        result["request_attempted"] = event["request_attempted"]
    raw_time = event.get("observed_at") or event.get("at")
    if isinstance(raw_time, str):
        try:
            at = datetime.fromisoformat(raw_time)
            if at.tzinfo is not None and at.utcoffset() is not None:
                result["at"] = at.isoformat()
        except ValueError:
            pass
    return result


def print_terminal_event(event):
    summary = terminal_event(event)
    if summary is not None:
        print(json.dumps(summary, ensure_ascii=False), file=sys.stderr, flush=True)
