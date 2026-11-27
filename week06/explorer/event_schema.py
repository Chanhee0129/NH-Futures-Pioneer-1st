"""정규화 이벤트 모델, 판단 단계 매핑, 캡처 분류 매핑.

엔진이 실제로 기록하는 상태 이름(engine.py, run.py의 status 값)만 사용한다. 여기에 없는
상태도 자동으로 수집되며 stage=OTHER로 분류된다.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import re

UTC = timezone.utc
KST = timezone(timedelta(hours=9), "KST")

# 출처 구분. 화면·통계·캡처 폴더에서 서로 섞지 않는다.
SOURCE_MODES = ("LIVE_DEMO", "OBSERVATION_ONLY", "HISTORICAL_REPLAY", "TEST_FIXTURE")
# 개별 값의 근거.
EVIDENCE = {
    "RAW_LOG": "엔진 원본 로그(runtime.jsonl/events.jsonl)",
    "OBSERVATION": "관측 계측(observation.jsonl, 엔진 메모리 스냅샷)",
    "LEDGER": "체결 원장(trades.csv)",
    "REPORT_DERIVED": "사후 보고서(docs/*.md)에 기록된 값",
    "DERIVED": "원본 값으로 결정론적 계산",
    "TEST_FIXTURE": "테스트 픽스처(실제 거래 아님)",
}

STAGES = [
    ("MARKET_DATA", "시장 데이터"),
    ("XGBOOST_SIGNAL", "XGBoost 신호"),
    ("ATR_RISK_PLAN", "ATR 위험계획"),
    ("ENTRY_VALIDATION", "진입 검증"),
    ("ORDER_REQUEST", "주문 요청"),
    ("ORDER_ACKNOWLEDGED", "주문 접수"),
    ("ENTRY_FILL", "진입 체결"),
    ("POSITION_MONITORING", "포지션 감시"),
    ("EXIT_TRIGGER", "청산 발동"),
    ("EXIT_ORDER", "청산 주문"),
    ("EXIT_FILL", "청산 체결"),
    ("TRADE_RECONCILIATION", "거래 대사"),
]
STAGE_KEYS = [key for key, _ in STAGES]

# 엔진 상태 → (판단 단계, 분류, 심각도)
# 분류: info / pass / blocked / risk / error / fill
STATUS_INFO = {
    "FIVE_MINUTE_BARS_READY": ("MARKET_DATA", "info", "info"),
    "MARKET_STREAM_READY": ("MARKET_DATA", "pass", "info"),
    "MARKET_STREAM_NOT_READY": ("MARKET_DATA", "error", "warn"),
    "BOOTSTRAP_DATA_WAIT": ("MARKET_DATA", "blocked", "warn"),
    "SIGNAL_DATA_WAIT": ("MARKET_DATA", "blocked", "warn"),
    "DATA_NOT_READY": ("MARKET_DATA", "blocked", "warn"),
    "SIGNAL": ("XGBOOST_SIGNAL", "info", "info"),
    "MODEL_READY": ("XGBOOST_SIGNAL", "pass", "info"),
    "OBSERVATION_ONLY": ("XGBOOST_SIGNAL", "info", "info"),
    "SIGNAL_EXPIRED": ("XGBOOST_SIGNAL", "blocked", "warn"),
    "SIGNAL_SKIPPED_BUSY": ("ENTRY_VALIDATION", "blocked", "info"),
    "DUPLICATE_SIGNAL": ("ENTRY_VALIDATION", "blocked", "info"),
    "INVALID_SIGNAL": ("ENTRY_VALIDATION", "blocked", "warn"),
    "FUTURE_SIGNAL": ("ENTRY_VALIDATION", "blocked", "warn"),
    "RISK_PLAN_UNAVAILABLE": ("ATR_RISK_PLAN", "blocked", "warn"),
    "STALE_SIGNAL": ("ENTRY_VALIDATION", "blocked", "warn"),
    "STALE_QUOTE": ("ENTRY_VALIDATION", "blocked", "warn"),
    "QUOTE_UNAVAILABLE": ("ENTRY_VALIDATION", "blocked", "warn"),
    "RISK_ENTRY_BOOK_UNAVAILABLE": ("ENTRY_VALIDATION", "blocked", "warn"),
    "OUTSIDE_ENTRY_WINDOW": ("ENTRY_VALIDATION", "blocked", "info"),
    "OWNERSHIP_NOT_VERIFIED": ("ENTRY_VALIDATION", "blocked", "error"),
    "ORDERS_DISABLED": ("ENTRY_VALIDATION", "blocked", "info"),
    "HALTED": ("ENTRY_VALIDATION", "blocked", "error"),
    "ENTRY_REQUEST_DURABLE": ("ORDER_REQUEST", "pass", "info"),
    "ENTRY_ACKNOWLEDGED_NOT_FILLED": ("ORDER_ACKNOWLEDGED", "pass", "info"),
    "ENTRY_REJECTED": ("ORDER_ACKNOWLEDGED", "blocked", "error"),
    "WAITING_ORDER_VISIBILITY": ("ORDER_ACKNOWLEDGED", "info", "info"),
    "WAITING_ACCOUNT_ORDER_SYNC": ("ORDER_ACKNOWLEDGED", "info", "info"),
    "WAITING_FOR_FILL": ("ORDER_ACKNOWLEDGED", "info", "info"),
    "ENTRY_FILL_RECONCILED": ("ENTRY_FILL", "fill", "info"),
    "ENTRY_FILLED": ("ENTRY_FILL", "fill", "info"),
    "ENTRY_NOT_FILLED": ("ENTRY_FILL", "blocked", "warn"),
    "HOLDING": ("POSITION_MONITORING", "info", "info"),
    "RISK_EXIT_MONITOR_READY": ("POSITION_MONITORING", "pass", "info"),
    "RISK_EXIT_BOOK_UNAVAILABLE": ("POSITION_MONITORING", "risk", "warn"),
    "RISK_EXIT_LEVELS_UNAVAILABLE": ("POSITION_MONITORING", "error", "error"),
    "RISK_EXIT_TRIGGERED": ("EXIT_TRIGGER", "risk", "risk"),
    "EXIT_REQUEST_DURABLE": ("EXIT_ORDER", "pass", "info"),
    "EXIT_ACKNOWLEDGED_NOT_FILLED": ("EXIT_ORDER", "pass", "info"),
    "EXIT_REJECTED": ("EXIT_ORDER", "error", "error"),
    "EXIT_NOT_FILLED": ("EXIT_ORDER", "error", "warn"),
    "EXIT_RETRY_LIMIT_ATTENTION": ("EXIT_ORDER", "error", "error"),
    "CANCEL_REQUEST_DURABLE": ("EXIT_ORDER", "info", "warn"),
    "CANCEL_REQUESTED": ("EXIT_ORDER", "info", "warn"),
    "CANCEL_REJECTED": ("EXIT_ORDER", "error", "error"),
    "CANCEL_PENDING_CONFIRMATION": ("EXIT_ORDER", "info", "warn"),
    "CANCEL_REQUIRES_ATTENTION": ("EXIT_ORDER", "error", "error"),
    "EXIT_FILL_RECONCILED": ("EXIT_FILL", "fill", "info"),
    "EXIT_FILLED": ("EXIT_FILL", "fill", "info"),
    "MANUAL_CLOSED": ("EXIT_FILL", "error", "warn"),
    "MANUAL_CLOSE_EXIT_PENDING": ("EXIT_FILL", "error", "warn"),
    "ACCOUNT_RECONCILED": ("TRADE_RECONCILIATION", "pass", "info"),
    "ACCOUNT_READ_ONLY": ("TRADE_RECONCILIATION", "pass", "info"),
    "SESSION_FLAT_CONFIRMED": ("TRADE_RECONCILIATION", "pass", "info"),
    "SHUTDOWN_FLAT_CONFIRMED": ("TRADE_RECONCILIATION", "pass", "info"),
    "SHUTDOWN_RECONCILING": ("TRADE_RECONCILIATION", "info", "info"),
    "SHUTDOWN_READ_FAILED": ("TRADE_RECONCILIATION", "error", "error"),
    "UNRESOLVED_ACCOUNT_STATE": ("TRADE_RECONCILIATION", "error", "error"),
    "SNAPSHOT_UNAVAILABLE": ("TRADE_RECONCILIATION", "error", "warn"),
    "ORDER_STATE_UNKNOWN": ("ORDER_ACKNOWLEDGED", "error", "error"),
    "EXIT_STATE_UNKNOWN": ("EXIT_ORDER", "error", "error"),
    "CANCEL_STATE_UNKNOWN": ("EXIT_ORDER", "error", "error"),
    "FILL_POSITION_MISMATCH": ("TRADE_RECONCILIATION", "error", "error"),
    "POSITION_MISMATCH": ("TRADE_RECONCILIATION", "error", "error"),
    "FOREIGN_ACTIVE_ORDER": ("TRADE_RECONCILIATION", "error", "error"),
    "ACCOUNT_STATE_INVALID": ("TRADE_RECONCILIATION", "error", "error"),
    "ACCOUNT_TAG_MISMATCH": ("TRADE_RECONCILIATION", "error", "error"),
    "MANUAL_CLOSE_EXIT_RACE": ("TRADE_RECONCILIATION", "error", "error"),
    "HALTED_REQUIRES_ATTENTION": ("TRADE_RECONCILIATION", "error", "error"),
    "EXECUTION_HALTED": ("TRADE_RECONCILIATION", "error", "error"),
    "EXECUTION_ERROR": ("TRADE_RECONCILIATION", "error", "error"),
    "SCHEDULED": ("MARKET_DATA", "info", "info"),
    "RISK_POLICY": ("ATR_RISK_PLAN", "info", "info"),
    "RECOVERY_ONLY": ("TRADE_RECONCILIATION", "info", "warn"),
    "PROBE_COMPLETE": ("MARKET_DATA", "info", "info"),
    "STARTUP_FAILED": ("MARKET_DATA", "error", "error"),
    "STARTUP_INTERRUPTED": ("MARKET_DATA", "error", "warn"),
    "OBSERVATION_COMPLETE": ("TRADE_RECONCILIATION", "info", "info"),
    "NH_API": ("MARKET_DATA", "info", "info"),
    "NH_STREAM": ("MARKET_DATA", "info", "info"),
    # 원장·보고서 기반 합성 이벤트
    "LEDGER_DECISION": ("XGBOOST_SIGNAL", "info", "info"),
    "LEDGER_ENTRY_FILL": ("ENTRY_FILL", "fill", "info"),
    "LEDGER_EXIT_FILL": ("EXIT_FILL", "fill", "info"),
    "REPORT_SESSION_FLAT_CONFIRMED": ("TRADE_RECONCILIATION", "pass", "info"),
}

# 세션 경계를 닫는 상태
TERMINAL_STATUSES = {"SESSION_FLAT_CONFIRMED", "SHUTDOWN_FLAT_CONFIRMED", "UNRESOLVED_ACCOUNT_STATE",
                     "PROBE_COMPLETE", "STARTUP_FAILED", "STARTUP_INTERRUPTED", "OBSERVATION_COMPLETE"}
ORDER_UNKNOWN = {"ORDER_STATE_UNKNOWN", "EXIT_STATE_UNKNOWN", "CANCEL_STATE_UNKNOWN", "FILL_POSITION_MISMATCH",
                 "POSITION_MISMATCH", "FOREIGN_ACTIVE_ORDER", "ACCOUNT_STATE_INVALID", "ACCOUNT_TAG_MISMATCH",
                 "MANUAL_CLOSE_EXIT_RACE"}
ENTRY_BLOCKS = {"STALE_QUOTE", "QUOTE_UNAVAILABLE", "RISK_ENTRY_BOOK_UNAVAILABLE", "RISK_PLAN_UNAVAILABLE",
                "STALE_SIGNAL", "OUTSIDE_ENTRY_WINDOW", "OWNERSHIP_NOT_VERIFIED", "ORDERS_DISABLED",
                "ENTRY_REJECTED", "SIGNAL_EXPIRED", "DUPLICATE_SIGNAL", "HALTED", "INVALID_SIGNAL",
                "FUTURE_SIGNAL", "SIGNAL_DATA_WAIT", "SIGNAL_SKIPPED_BUSY", "ENTRY_NOT_FILLED"}
# 반복 기록이라 타임라인 기본 보기에서 접는 상태
NOISY = {"NH_API", "HOLDING", "ACCOUNT_RECONCILED", "WAITING_FOR_FILL", "NH_STREAM", "HEARTBEAT"}

# 캡처 분류 이름 → 실제 엔진 상태 매핑(문서·event_mapping.json의 원본)
CAPTURE_MAPPING = [
    {"capture": "PRECHECK_COMPLETE", "statuses": ["PROBE_COMPLETE"], "page": "live", "label": "precheck",
     "priority": 1, "note": "run.py probe() 종료 이벤트. model_ready/stream_ready 값을 그대로 표시"},
    {"capture": "SESSION_STARTED", "statuses": ["SCHEDULED"], "page": "live", "label": "session_start",
     "priority": 2, "note": "추가 분류. 실행 구간·모드·모델 해시 기록"},
    {"capture": "SIGNAL_GENERATED", "statuses": ["SIGNAL"], "page": "decisions", "label": "signal",
     "priority": 3, "note": "보유 중에는 run.py가 예측하지 않고 SIGNAL_SKIPPED_BUSY만 남긴다"},
    {"capture": "ENTRY_ORDER_REQUESTED", "statuses": ["ENTRY_REQUEST_DURABLE"], "page": "decisions",
     "label": "entry_request", "priority": 1, "note": "주문 전송 전 영속 기록(risk_plan 포함)"},
    {"capture": "ENTRY_ACKNOWLEDGED", "statuses": ["ENTRY_ACKNOWLEDGED_NOT_FILLED"], "page": "decisions",
     "label": "entry_ack", "priority": 2, "note": "접수(체결 아님)"},
    {"capture": "RISK_PLAN_READY", "statuses": ["ENTRY_FILL_RECONCILED"], "page": "live", "label": "atr_risk_plan",
     "priority": 1, "note": "실제 체결가 기준 stop_price/target_price 확정 시점"},
    {"capture": "ENTRY_FILLED", "statuses": ["ENTRY_FILLED", "LEDGER_ENTRY_FILL"], "page": "live",
     "label": "entry_fill", "priority": 1, "note": "LEDGER_ENTRY_FILL은 원장 기반(원본 로그 없음)"},
    {"capture": "POSITION_MONITORING", "statuses": ["@HOLDING_INTERVAL"], "page": "live",
     "label": "position_monitoring", "priority": 3,
     "note": "보유 중 10분 간격 상태 캡처(실시간 세션 전용). 이벤트 ID는 보유 거래의 ENTRY_FILLED"},
    {"capture": "STOP_LOSS_TRIGGERED", "statuses": ["RISK_EXIT_TRIGGERED:STOP_LOSS"], "page": "live",
     "label": "stop_loss_trigger", "priority": 1, "note": "watch_risk() 최초 발동"},
    {"capture": "TAKE_PROFIT_TRIGGERED", "statuses": ["RISK_EXIT_TRIGGERED:TAKE_PROFIT"], "page": "live",
     "label": "take_profit_trigger", "priority": 1, "note": "watch_risk() 최초 발동"},
    {"capture": "TIME_EXIT_REQUESTED", "statuses": ["EXIT_REQUEST_DURABLE:TIME_EXIT",
                                                    "EXIT_REQUEST_DURABLE:PROCESS_SHUTDOWN_EXIT"],
     "page": "live", "label": "time_exit", "priority": 1, "note": "ATR 발동 없이 시간·종료 사유로 청산 요청"},
    {"capture": "EXIT_FILLED", "statuses": ["EXIT_FILLED", "LEDGER_EXIT_FILL"], "page": "audit",
     "label": "exit_fill", "priority": 1, "note": "LEDGER_EXIT_FILL은 원장 기반(원본 로그 없음)"},
    {"capture": "ENTRY_BLOCKED", "statuses": sorted(ENTRY_BLOCKS - {"SIGNAL_DATA_WAIT"}), "page": "decisions",
     "label": "entry_blocked", "priority": 2, "note": "같은 5분 판단·같은 사유는 1회만 캡처"},
    {"capture": "RISK_MONITOR_UNAVAILABLE", "statuses": ["RISK_EXIT_BOOK_UNAVAILABLE", "RISK_EXIT_LEVELS_UNAVAILABLE"],
     "page": "live", "label": "risk_monitor_unavailable", "priority": 2, "note": "호가 감시 중단"},
    {"capture": "RISK_MONITOR_RECOVERED", "statuses": ["RISK_EXIT_MONITOR_READY"], "page": "live",
     "label": "risk_monitor_recovered", "priority": 2, "note": "호가 감시 복구"},
    {"capture": "ORDER_STATE_UNKNOWN", "statuses": sorted(ORDER_UNKNOWN), "page": "decisions",
     "label": "order_state_unknown", "priority": 1, "note": "안전 정지 계열"},
    {"capture": "SESSION_FLAT_CONFIRMED", "statuses": ["SESSION_FLAT_CONFIRMED", "SHUTDOWN_FLAT_CONFIRMED",
                                                       "REPORT_SESSION_FLAT_CONFIRMED"],
     "page": "audit", "label": "session_reconciliation", "priority": 1, "note": "포지션 0·미체결 0 확인"},
    {"capture": "SESSION_UNRESOLVED", "statuses": ["UNRESOLVED_ACCOUNT_STATE"], "page": "audit",
     "label": "session_unresolved", "priority": 1, "note": "확인 실패. 정상 청산으로 표시하지 않음"},
    {"capture": "FINAL_RISK_ANALYSIS", "statuses": ["@SESSION_END"], "page": "risk", "label": "final_risk_analysis",
     "priority": 2, "note": "세션 종료 확인 후 1회"},
]


def capture_class(event: dict) -> str | None:
    status = event.get("event_type")
    reason = (event.get("event_payload") or {}).get("reason")
    for item in CAPTURE_MAPPING:
        for key in item["statuses"]:
            name, _, need = key.partition(":")
            if name == status and (not need or need == reason):
                return item["capture"]
    return None


def capture_spec(name: str) -> dict:
    return next(item for item in CAPTURE_MAPPING if item["capture"] == name)


def stage_of(status: str) -> tuple[str, str, str]:
    return STATUS_INFO.get(status, ("OTHER", "info", "info"))


def parse_time(value) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if result.tzinfo is None:
        return None
    return result.astimezone(UTC)


def iso_utc(value: datetime | None) -> str | None:
    return value.astimezone(UTC).isoformat() if value else None


def iso_kst(value: datetime | None) -> str | None:
    return value.astimezone(KST).isoformat(timespec="milliseconds") if value else None


def event_id(*parts) -> str:
    return hashlib.sha1("|".join(str(part) for part in parts).encode("utf-8")).hexdigest()[:16]


_MASK_KEY = re.compile(r"(account|acnt|ac_no|acct|token|secret|app_?key|password|authorization)", re.I)


def mask_value(key: str, value):
    """계좌·인증 관련 값은 숨기고 주문번호는 끝 4자리만 남긴다."""
    if isinstance(value, dict):
        return {k: mask_value(k, v) for k, v in value.items()}
    if isinstance(value, list):
        return [mask_value(key, item) for item in value]
    if value is None:
        return None
    if _MASK_KEY.search(key or ""):
        return "***"
    if key in ("order_id", "org_ord_no", "ord_no") and isinstance(value, (str, int)):
        text = str(value)
        return "••" + text[-4:] if len(text) > 4 else text
    return value


def sanitize(payload: dict) -> dict:
    return {key: mask_value(key, value) for key, value in (payload or {}).items()}


def normalize(raw: dict, *, source_file: str, source_offset: int, source_line: int, source_mode: str,
              evidence: str = "RAW_LOG") -> dict | None:
    """원본 한 줄을 정규화 이벤트로 바꾼다. 시각이 없으면 None."""
    status = raw.get("status")
    if not isinstance(status, str) or not status:
        return None
    when = parse_time(raw.get("time_utc")) or parse_time(raw.get("time_kst"))
    if when is None:
        return None
    precision = "microsecond" if raw.get("time_utc") else "second"
    payload = {k: v for k, v in raw.items() if k not in ("status", "time_utc", "time_kst")}
    stage, category, severity = stage_of(status)
    return {
        "event_id": event_id(source_file, source_offset, status, when.isoformat()),
        "session_id": None, "decision_id": payload.get("decision_id"), "trade_id": None,
        "event_type": status, "event_time_utc": iso_utc(when), "event_time_kst": iso_kst(when),
        "time_precision": precision, "recorded_at": raw.get("time_kst") or raw.get("time_utc"),
        "symbol": payload.get("symbol", "MGCZ26"), "side": payload.get("side"),
        "source_file": source_file, "source_offset": source_offset, "source_line": source_line,
        "source_mode": source_mode, "event_payload": payload, "evidence_status": evidence,
        "stage": stage, "category": category, "severity": severity, "sources": [
            {"file": source_file, "line": source_line, "offset": source_offset}],
        "link_basis": None,
    }


def to_json(value) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, default=str)
