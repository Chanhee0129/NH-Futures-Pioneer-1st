"""실행 폴더를 읽어 대시보드 상태 dict 하나를 만든다. 읽기 전용이며 값을 지어내지 않는다.

- 알 수 없는 값은 None으로 둔다.
- 덜 쓰인 마지막 줄·없는 파일·깨진 줄은 건너뛴다.
- 큰 파일은 끝부분만 파싱하고, 개수는 줄 머리만 보는 증분 색인(StateCache)으로 센다.
- *.lock 파일은 열지 않는다. 어떤 파일에도 쓰지 않는다.
"""
from __future__ import annotations

from collections import Counter, deque
from datetime import date, datetime, time, timedelta, timezone
import json
import math
import os
from pathlib import Path
import re

KST = timezone(timedelta(hours=9))
SESSION_OPEN, SESSION_CLOSE = time(9, 0), time(15, 45)
WEEK04 = Path(__file__).resolve().parents[1]
RESULTS = WEEK04 / "Opportunity Engine" / "results"
SHARED_LEDGER = RESULTS / "domestic_demo_execution_state.jsonl"
SELECTED_STRATEGY = WEEK04 / "results" / "selected_strategy.json"
COMMAND_FILE, ACK_FILE = "control_commands.jsonl", "control_acks.jsonl"
STALE_SECONDS = 10.0
MODE_LABELS = {"rehearsal": "BACKTEST", "paper": "SHADOW", "demo": "DEMO"}
MODE_NOTES = {"rehearsal": "합성 시세·가상 체결 리허설 (NH 접속 없음)",
              "paper": "실제 시세·가상 주문 (NH 계좌 주문 없음)",
              "demo": "NH 국내 모의계좌 주문"}
_TAIL = 524288
_BUDGET = 64 * 1024 * 1024
_HEAD = re.compile(rb'\{"(?:type":"stream",")?(status|event)":"([A-Za-z_]{1,64})"')
_QUIET = frozenset({"quote_refreshed", "exec:account_reconciled", "volume_recovered"})
_BAR_STATUSES = frozenset({"warming_up", "observing", "blocked", "candidate", "waiting"})
_REJECTIONS = frozenset({"blocked", "execution_candidate_blocked", "decision_response_blocked",
                         "decision_blocked", "decision_ignored", "rejected", "waiting", "expired",
                         "exec:entry_blocked", "decision_execution_blocked"})
_ERRORS = frozenset({"broker_request_failed", "execution_worker_failed", "execution_shutdown_incomplete",
                     "pipeline_halted", "market_connection_failed", "invalid_stream_record",
                     "decision_provider_error", "operator_control_unavailable", "operator_task_failed"})
_SECRET_KEY = re.compile(r"token|secret|app_?key|api_?key|authorization|password|passwd|acnt|account|계좌",
                         re.IGNORECASE)
_ACCOUNT = re.compile(r"\b\d{3,4}-\d{2,4}-\d{4,8}\b")
_BEARER = re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]{8,}")
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9._-]{8,}")


def mask(value, key=None):
    """계좌번호 형태·토큰·키는 화면과 API에 내보내지 않는다."""
    if key is not None and _SECRET_KEY.search(str(key)) and not isinstance(value, (dict, list, bool, type(None))):
        text = str(value)
        return "***" + text[-2:] if len(text) >= 6 else "***"
    if isinstance(value, dict):
        return {name: mask(item, name) for name, item in value.items()}
    if isinstance(value, list):
        return [mask(item) for item in value]
    if isinstance(value, str):
        value = _ACCOUNT.sub(lambda m: "***-**-**" + m.group(0)[-2:], value)
        value = _BEARER.sub(r"\1 ***", value)
        return _JWT.sub("***", value)
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _when(value):
    if isinstance(value, datetime):
        return value.astimezone(KST) if value.tzinfo else None
    if not isinstance(value, str):
        return None
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return result.astimezone(KST) if result.tzinfo else None


def _age(now, at):
    at = _when(at)
    return None if at is None else round((now - at).total_seconds(), 3)


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) else None


def _event_time(row):
    return row.get("observed_at") or row.get("at") or row.get("received_at") if isinstance(row, dict) else None


def _file_info(path, now):
    try:
        stat = Path(path).stat()
    except OSError:
        return {"exists": False, "size": None, "modified_at": None, "age_seconds": None}
    modified = datetime.fromtimestamp(stat.st_mtime, KST)
    return {"exists": True, "size": stat.st_size, "modified_at": modified.isoformat(timespec="seconds"),
            "age_seconds": round((now - modified).total_seconds(), 1)}


def _loads(raw):
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def tail_rows(path, max_bytes=_TAIL):
    """파일 끝 max_bytes 안의 완결된 JSON 객체 줄. (rows, 앞부분을 건너뛰었는지)"""
    try:
        with open(path, "rb") as handle:
            size = handle.seek(0, 2)
            start = max(0, size - max_bytes)
            handle.seek(start)
            data = handle.read(size - start)
    except OSError:
        return [], False
    lines = data.split(b"\n")[:-1]  # 줄바꿈으로 끝나지 않은 마지막 조각은 아직 쓰는 중이다.
    if start > 0:
        lines = lines[1:]
    return [row for row in map(_loads, lines) if row is not None], start > 0


def read_json(path, max_bytes=8 * 1024 * 1024):
    try:
        if Path(path).stat().st_size > max_bytes:
            return None
        with open(path, "rb") as handle:
            return _loads(handle.read().decode("utf-8-sig", "replace"))
    except OSError:
        return None


class _Index:
    """파일을 이어 읽으며 줄 종류별 개수·마지막 줄·최근 주요 줄을 유지한다. JSON 파싱은 하지 않는다."""

    def __init__(self, bars=False):
        self.bars_only = bars
        self.offset = self.lines = self.bars = self.sequence = 0
        self.counts, self.last = Counter(), {}
        self.recent = deque(maxlen=400)
        self.previous_bar = None
        self.complete = False

    def advance(self, path, budget=_BUDGET):
        try:
            size = os.stat(path).st_size
            if size < self.offset:
                self.__init__(self.bars_only)  # 파일이 교체되었다.
            if size > self.offset:
                with open(path, "rb") as handle:
                    handle.seek(self.offset)
                    data = handle.read(min(size - self.offset, budget))
                end = data.rfind(b"\n")
                if end >= 0:
                    for raw in data[:end].split(b"\n"):
                        self._line(raw)
                    self.offset += end + 1
                elif len(data) >= budget:
                    self.offset += len(data)
            self.complete = size - self.offset < 65536
        except OSError:
            self.complete = False
        return self

    def _line(self, raw):
        self.lines += 1
        self.sequence += 1
        if self.bars_only:
            start = raw.find(b'"bar_end":"')
            stamp = raw[start + 11:start + 36] if start >= 0 else None
            if stamp and stamp != self.previous_bar:
                self.previous_bar = stamp
                self.bars += 1
            return
        found = _HEAD.match(raw[:96])
        name = "other" if not found else ("exec:" if found.group(1) == b"event" else "") + found.group(2).decode()
        self.counts[name] += 1
        self.last[name] = (self.sequence, raw)
        # 호가 갱신 단계의 blocked(지표·게이트 없음)는 반복되므로 최근 목록에는 넣지 않는다.
        if name not in _QUIET and not (name == "blocked" and b'"metrics":' not in raw
                                       and b'"first_failed_gate":null' in raw):
            self.recent.append((self.sequence, name, raw))


class StateCache:
    """콘솔·서버가 호출 사이에 넘겨 주면 새로 쓰인 부분만 읽는다."""

    def __init__(self):
        self.indexes = {}

    def index(self, path, bars=False):
        key = (str(path), bars)
        if key not in self.indexes:
            self.indexes[key] = _Index(bars)
        return self.indexes[key].advance(path)


def latest_run_dir(results=None):
    """events.jsonl이 가장 최근에 바뀐 실행 폴더. 없으면 None."""
    best = None
    try:
        for entry in os.scandir(results or RESULTS):
            if entry.is_dir():
                try:
                    stamp = os.stat(os.path.join(entry.path, "events.jsonl")).st_mtime
                except OSError:
                    continue
                if best is None or stamp > best[0]:
                    best = (stamp, entry.path)
    except OSError:
        return None
    return Path(best[1]) if best else None


def _session(now, config):
    names = ("entry_start", "entry_cutoff", "flatten_time")
    marks = {}
    for name in names:
        try:
            marks[name] = time.fromisoformat(config[name])
        except (KeyError, TypeError, ValueError):
            marks[name] = None
    clock = now.time().replace(tzinfo=None)
    if now.weekday() >= 5:
        state, label = "CLOSED_WEEKEND", "주말 휴장"
    elif clock < SESSION_OPEN:
        state, label = "PRE_OPEN", "장 시작 전"
    elif clock >= SESSION_CLOSE:
        state, label = "CLOSED", "정규장 종료"
    elif marks["flatten_time"] and clock >= marks["flatten_time"]:
        state, label = "FLATTEN_ONLY", "당일 청산 구간 (신규 진입 불가)"
    elif marks["entry_cutoff"] and clock >= marks["entry_cutoff"]:
        state, label = "ENTRY_CLOSED", "신규 진입 마감 (보유분 청산만)"
    elif marks["entry_start"] and clock < marks["entry_start"]:
        state, label = "OPEN_BEFORE_ENTRY", "정규장 (진입 시작 전)"
    elif marks["entry_start"] and marks["entry_cutoff"]:
        state, label = "ENTRY_OPEN", "정규장 · 신규 진입 가능 시간"
    else:
        state, label = "OPEN", "정규장 (진입 시간 설정 미확인)"
    boundaries = [("session_open", SESSION_OPEN), ("entry_cutoff", marks["entry_cutoff"]),
                  ("flatten_time", marks["flatten_time"]), ("session_close", SESSION_CLOSE)]
    upcoming = None
    if now.weekday() < 5:
        for name, mark in boundaries:
            if mark is not None and clock < mark:
                at = datetime.combine(now.date(), mark, KST)
                upcoming = {"name": name, "at": at.isoformat(), "in_seconds": round((at - now).total_seconds())}
                break
    return {"state": state, "label": label, "now_kst": now.isoformat(timespec="seconds"),
            "regular_session": "09:00-15:45", **{name: config.get(name) if isinstance(config, dict) else None
                                                 for name in names},
            "next_boundary": upcoming, "holiday_calendar_checked": False}


def _instrument(row):
    if not isinstance(row, dict):
        return None
    return {key: row.get(key) for key in ("symbol", "name", "contract_month", "expiry_date", "multiplier",
                                          "max_contracts", "tick_size", "fee_rate", "fee_per_contract")}


def _leg(row, now):
    if not isinstance(row, dict):
        return None
    return {"symbol": row.get("symbol"), "last": _number(row.get("close")), "bid": _number(row.get("bid")),
            "ask": _number(row.get("ask")), "bid_qty": row.get("bid_qty"), "ask_qty": row.get("ask_qty"),
            "bar_end": row.get("bar_end"), "quote_time": row.get("quote_time"),
            "quote_age_seconds": _age(now, row.get("quote_time"))}


def _fee(instrument, price):
    if not instrument or price is None:
        return None
    rate, flat, multiplier = (_number(instrument.get(key)) for key in ("fee_rate", "fee_per_contract", "multiplier"))
    if rate is not None:
        return None if multiplier is None else price * multiplier * rate
    return flat


def _brief(name, row):
    """이벤트 한 줄의 표시용 요약. 정해진 항목만 옮긴다."""
    metrics = row.get("metrics") if isinstance(row.get("metrics"), dict) else {}
    check = row.get("trade_check") if isinstance(row.get("trade_check"), dict) else {}
    result = {"at": _event_time(row), "status": name, "reason": row.get("reason"),
              "gate": row.get("first_failed_gate"),
              "candidate_id": row.get("candidate_id") or (row.get("candidate") or {}).get("candidate_id")
              if isinstance(row.get("candidate"), (dict, type(None))) else row.get("candidate_id"),
              "z_score": _number(metrics.get("z_score", check.get("z_score")))}
    for key in ("phase", "api", "http_status", "connection_phase", "failure_reason", "error_type",
                "command", "result", "id", "stop_reason"):
        if isinstance(row.get(key), (str, int)) and not isinstance(row.get(key), bool):
            result[key] = row[key]
    return result


def _ledger(rows):
    """실행기 원장 줄에서 현재 상태·보유 수량·실현 손익을 구한다."""
    if not rows:
        return None
    last = rows[-1]
    net, cost, entry_complete = {}, {}, True
    for order in last.get("orders") or []:
        if not isinstance(order, dict) or not isinstance(order.get("filled"), int):
            continue
        sign = 1 if order.get("side") == "BUY" else -1
        symbol = order.get("symbol")
        net[symbol] = net.get(symbol, 0) + sign * order["filled"]
        if order.get("scope") == "entry" and order["filled"]:
            price = _number(order.get("verified_price"))
            if price is None:
                entry_complete = False
            else:
                total = cost.setdefault(symbol, [0, 0.0])
                total[0] += order["filled"]
                total[1] += order["filled"] * price
    day = (_when(last.get("at")) or datetime.min.replace(tzinfo=KST)).date()
    closed, fills, opened_at, reconciled = [], {}, None, None
    for row in rows:
        candidate = row.get("candidate_id")
        if candidate and isinstance(row.get("fills_observed"), int):
            fills[candidate] = max(fills.get(candidate, 0), row["fills_observed"])
        if row.get("event") == "account_reconciled":
            reconciled = {"at": row.get("at"), "positions_match": row.get("positions_match")}
        if row.get("event") != "state_changed":
            continue
        if row.get("phase") == "OPEN" and candidate == last.get("candidate_id"):
            opened_at = row.get("at")
        if row.get("phase") == "CLOSED" and (_when(row.get("at")) or datetime.min.replace(tzinfo=KST)).date() == day:
            closed.append(row)
    verified = [row for row in closed if _number(row.get("net_pnl_krw")) is not None]
    return {"last": last, "net": net, "entry_cost": cost if entry_complete else None, "opened_at": opened_at,
            "last_reconciled": reconciled, "session_date": day.isoformat() if day.year > 1 else None,
            "closed_trades": len(closed), "unverified_closed_trades": len(closed) - len(verified),
            "realized_gross": sum(row["gross_pnl_krw"] for row in verified) if verified else (0.0 if not closed else None),
            "realized_fees": sum(row["fees_krw"] for row in verified) if verified else (0.0 if not closed else None),
            "realized_net": sum(row["net_pnl_krw"] for row in verified) if verified else (0.0 if not closed else None),
            "fills": sum(fills.values())}


def _strategy(path):
    info = read_json(path)
    if info is None:
        return {"selected": False, "label": "미선정", "path": str(path)}
    result = {"selected": True, "label": info.get("strategy_name") or info.get("strategy_id") or "선정됨",
              "path": str(path)}
    for key in ("strategy_id", "strategy_name", "live_mode", "factor_gate", "parameters"):
        result[key] = info.get(key)
    return result


def _commands(directory, acks, now):
    rows, _ = tail_rows(directory / COMMAND_FILE, 65536)
    answered = {}
    for ack in acks:
        if isinstance(ack.get("id"), str) and ack.get("reason") != "duplicate_command_id":
            answered.setdefault(ack["id"], ack)
    result = []
    for row in rows[-10:]:
        ack = answered.get(row.get("id")) if isinstance(row.get("id"), str) else None
        item = {"id": row.get("id"), "command": row.get("command"), "requested_at": row.get("requested_at"),
                "source": row.get("source"), "age_seconds": _age(now, row.get("requested_at")),
                "status": "pending" if ack is None else "answered", "result": None, "reason": None,
                "answered_at": None, "detail": None}
        if ack is not None:
            item.update(result=ack.get("result"), reason=ack.get("reason"), answered_at=ack.get("observed_at"),
                        detail={key: ack[key] for key in ("phase", "phase_before", "positions_match", "flat",
                                                          "open_order_count", "orders_total", "expected_net",
                                                          "actual_net", "positions", "open_orders",
                                                          "tracked_orders", "error_type") if key in ack})
        result.append(item)
    return result


def build_state(run_dir, *, ledger_path=None, selected_strategy_path=None, now=None, cache=None) -> dict:
    """실행 폴더 하나의 현재 상태. run_dir이 없어도 예외 없이 빈 상태를 돌려준다."""
    now = (now or datetime.now(KST)).astimezone(KST)
    cache = cache or StateCache()
    directory = Path(run_dir) if run_dir is not None else None
    if directory is None or not directory.is_dir():
        empty = dict.fromkeys(("mode", "connection", "instruments", "quotes", "spread", "engine", "signals", "llm",
                               "executor", "positions", "pnl", "risk", "last_error", "next_check", "counts",
                               "controls"))
        return mask({**empty, "generated_at": now.isoformat(timespec="seconds"), "run": {
            "directory": str(directory) if directory else None, "name": directory.name if directory else None,
            "status": "missing", "label": "실행 폴더 없음", "last_write_age_seconds": None},
            "strategy": _strategy(selected_strategy_path or SELECTED_STRATEGY), "session": _session(now, {}),
            "data_as_of": {"stale": True, "stale_reason": "run_folder_missing", "latest_event_at": None,
                           "latest_event_age_seconds": None, "files": {}}})

    files = {name: _file_info(directory / name, now) for name in (
        "events.jsonl", "observations.jsonl", "candidates.jsonl", "llm_decisions.jsonl", "ws_messages.jsonl",
        "execution.jsonl", "settings_used.json", "summary.json", COMMAND_FILE, ACK_FILE)}
    config = read_json(directory / "settings_used.json") or {}
    summary = read_json(directory / "summary.json")
    index = cache.index(directory / "events.jsonl")
    bars = cache.index(directory / "observations.jsonl", bars=True)
    tail, _ = tail_rows(directory / "events.jsonl")

    def last(*names):
        """이름별 마지막 이벤트 가운데 가장 나중 것."""
        best = max((index.last[name] for name in names if name in index.last), default=None)
        return _loads(best[1]) if best else None

    recent = [(name, row) for _, name, raw in index.recent if (row := _loads(raw)) is not None]
    newest = tail[-1] if tail else (recent[-1][1] if recent else None)

    # 실행 모드
    engine_mode, source = None, None
    ready = last("operator_control_ready")
    if summary and summary.get("pipeline_mode") in MODE_LABELS:
        engine_mode, source = summary["pipeline_mode"], "summary.json"
    elif ready and ready.get("pipeline_mode") in MODE_LABELS:
        engine_mode, source = ready["pipeline_mode"], "operator_control_ready"
    observation = (tail_rows(directory / "observations.jsonl", 65536)[0] or [None])[-1]
    if engine_mode is None:
        worker = last("execution_worker_stopped", "execution_candidate_blocked", "execution_candidate_queued")
        if files["execution.jsonl"]["exists"]:
            kind = observation.get("data_kind") if observation else None
            engine_mode = "rehearsal" if kind == "synthetic" else "paper" if kind == "live_market" else None
            source = "inferred_from_run_files"
        elif worker and worker.get("execution_mode") == "domestic_demo":
            engine_mode, source = "demo", "inferred_from_run_files"
        else:
            named = re.match(r"approved_pipeline_(rehearsal|paper|demo)_", directory.name)
            if named:
                engine_mode, source = named.group(1), "inferred_from_folder_name"
    simulated = engine_mode in ("rehearsal", "paper")
    mode = {"label": MODE_LABELS.get(engine_mode), "engine_mode": engine_mode, "source": source,
            "note": MODE_NOTES.get(engine_mode, "실행 모드 미확인"),
            "real_broker_orders": True if engine_mode == "demo" else False if simulated else None}

    # 실행·연결 상태
    write_ages = [files[name]["age_seconds"] for name in ("events.jsonl", "observations.jsonl", "ws_messages.jsonl")
                  if files[name]["age_seconds"] is not None]
    freshest = min(write_ages) if write_ages else None
    finished = summary is not None
    if finished:
        status, label = "finished", "종료된 실행"
    elif not files["events.jsonl"]["exists"]:
        status, label = "not_started", "기록 없음"
    elif freshest is not None and freshest <= STALE_SECONDS:
        status, label = "active", "기록 갱신 중"
    else:
        status, label = "stale", "기록 갱신 멈춤"
    run = {"directory": str(directory), "name": directory.name, "status": status, "label": label,
           "last_write_age_seconds": freshest, "error": summary.get("error") if summary else None,
           "success": summary.get("success") if summary else None,
           "pipeline_failure_reason": summary.get("pipeline_failure_reason") if summary else None}

    ws_row = (tail_rows(directory / "ws_messages.jsonl", 16384)[0] or [None])[-1]
    ws_age = _age(now, ws_row.get("received_at")) if ws_row else None
    failure, halted_event = last("market_connection_failed"), last("pipeline_halted")
    stopped = last("stream_stopped")
    if engine_mode == "rehearsal":
        ws_state, ws_label = "NOT_APPLICABLE", "합성 시세 (웹소켓 미사용)"
    elif finished or stopped:
        ws_state, ws_label = "STOPPED", "수신 종료"
    elif failure:
        ws_state, ws_label = "DISCONNECTED", "연결 실패·단절"
    elif ws_age is None:
        ws_state, ws_label = None, "수신 기록 없음"
    elif ws_age <= 5:
        ws_state, ws_label = "CONNECTED", "수신 중"
    elif ws_age <= 30:
        ws_state, ws_label = "DELAYED", "수신 지연"
    else:
        ws_state, ws_label = "SILENT", "수신 없음 (장외이거나 단절)"
    broker_event = last("broker_request_failed", "broker_response", "broker_token_obtained", "broker_token_source")
    if simulated:
        rest = {"state": "NOT_USED", "label": "가상 브로커 (NH 계좌 API 미사용)", "last_event": None}
    elif broker_event is None:
        rest = {"state": None, "label": "계좌 API 기록 없음", "last_event": None}
    else:
        failed = (broker_event.get("status") == "broker_request_failed" or
                  (_number(broker_event.get("http_status")) or 0) >= 400 or
                  broker_event.get("request_succeeded") is False)
        rest = {"state": "ERROR" if failed else "OK", "label": "최근 요청 오류" if failed else "최근 요청 정상",
                "last_event": _brief(broker_event.get("status"), broker_event)}
    connection = {"websocket": {"state": ws_state, "label": ws_label, "last_message_at": ws_row.get("received_at")
                                if ws_row else None, "last_message_age_seconds": ws_age,
                                "last_failure": _brief("market_connection_failed", failure) if failure else None,
                                "pipeline_halted": _brief("pipeline_halted", halted_event) if halted_event else None},
                  "rest_api": rest}

    # 종목·시세·스프레드
    stock, index_leg = _instrument(config.get("naver") or config.get("stock")), _instrument(config.get("index"))
    quotes = None
    if observation:
        quotes = {"observed_at": observation.get("observed_at"),
                  "observed_age_seconds": _age(now, observation.get("observed_at")),
                  "data_kind": observation.get("data_kind"), "source": observation.get("source"),
                  "stock": _leg(observation.get("naver") or observation.get("stock"), now),
                  "index": _leg(observation.get("index"), now)}
    metric_row = next((row for row in reversed(tail) if isinstance(row.get("metrics"), dict)), None)
    if metric_row is None:
        metric_row = next((row for name, row in reversed(recent) if isinstance(row.get("metrics"), dict)), None)
    spread = None
    if metric_row:
        metrics = metric_row["metrics"]
        baseline = metrics.get("baseline") if isinstance(metrics.get("baseline"), dict) else {}
        spread = {"at": _event_time(metric_row), "age_seconds": _age(now, _event_time(metric_row)),
                  "spread": _number(metrics.get("spread")), "z_score": _number(metrics.get("z_score")),
                  "beta": _number(metrics.get("beta")), "r_squared": _number(metrics.get("r_squared")),
                  "beta_source": metrics.get("beta_source"), "baseline_mean": _number(baseline.get("mean")),
                  "baseline_std": _number(baseline.get("std")), "baseline_samples": baseline.get("samples"),
                  "entry_z": _number(config.get("entry_z")), "exit_z": _number(config.get("exit_z")),
                  "stop_z": _number(config.get("stop_z")), "engine_status": metric_row.get("status"),
                  "engine_reason": metric_row.get("reason")}
    bar_event = last(*_BAR_STATUSES)
    engine = _brief(bar_event.get("status"), bar_event) if bar_event else None

    # 신호·LLM
    candidate_row = (tail_rows(directory / "candidates.jsonl", 262144)[0] or [None])[-1]
    candidate = None
    if candidate_row:
        signal = candidate_row.get("signal") if isinstance(candidate_row.get("signal"), dict) else {}
        estimate = candidate_row.get("trade_estimate") if isinstance(candidate_row.get("trade_estimate"), dict) else {}
        candidate = {"candidate_id": candidate_row.get("candidate_id"), "created_at": candidate_row.get("created_at"),
                     "expires_at": candidate_row.get("expires_at"), "direction": candidate_row.get("direction"),
                     "z_score": _number(signal.get("z_score")), "age_seconds": _age(now, candidate_row.get("created_at")),
                     "legs": [{key: leg.get(key) for key in ("symbol", "side", "quantity")}
                              for leg in candidate_row.get("legs") or [] if isinstance(leg, dict)],
                     "gross_notional": _number(estimate.get("gross_notional")),
                     "round_trip_cost": _number(estimate.get("round_trip_cost")),
                     "net_profit_if_target_reached": _number(estimate.get("net_profit_if_target_reached"))}
    rejections = [_brief(name, row) for name, row in recent if name in _REJECTIONS
                  and row.get("reason") not in ("llm_approval_required", "llm_pending")
                  and not (name == "blocked" and row.get("first_failed_gate") is None
                           and not isinstance(row.get("metrics"), dict))][-8:]
    decision_row = (tail_rows(directory / "llm_decisions.jsonl", 262144)[0] or [None])[-1]
    decision_event = last("decision_requested", "decision_response_blocked", "reviewed_candidate", "rejected",
                          "decision_blocked", "decision_ignored", "decision_execution_submitted",
                          "decision_execution_blocked", "decision_provider_error")
    llm = {"last_decision": None, "last_event": _brief(decision_event.get("status"), decision_event)
           if decision_event else None, "model_provider": summary.get("model_provider") if summary else None}
    if decision_row:
        reason = decision_row.get("reason")
        llm["last_decision"] = {"decision": decision_row.get("decision"), "candidate_id": decision_row.get("candidate_id"),
                                "decision_id": decision_row.get("decision_id"),
                                "reason": reason[:400] if isinstance(reason, str) else None,
                                "model_version": decision_row.get("model_version"),
                                "synthetic": decision_row.get("synthetic"), "received_at": decision_row.get("received_at"),
                                "age_seconds": _age(now, decision_row.get("received_at")),
                                "evidence_count": len(decision_row["evidence"])
                                if isinstance(decision_row.get("evidence"), list) else None}

    # 실행기·보유·손익
    if ledger_path is not None:
        ledger_file = Path(ledger_path)
    elif engine_mode == "demo":
        ledger_file = SHARED_LEDGER
    else:
        ledger_file = directory / "execution.jsonl"
    ledger_rows, ledger_cut = tail_rows(ledger_file, 4 * 1024 * 1024)
    started = _when(files["settings_used.json"]["modified_at"])
    if engine_mode == "demo" and started is not None:
        # 공유 원장에서는 이 실행이 시작한 뒤의 줄만 이 실행의 상태로 본다.
        own = [row for row in ledger_rows if (_when(row.get("at")) or started) >= started - timedelta(seconds=5)]
    else:
        own = ledger_rows
    book = _ledger(ledger_rows if engine_mode == "demo" else own)
    current = _ledger(own)
    ack_rows = [row for name, row in recent if name == "operator_command"]
    halt_source = last("operator_command", "operator_control_ready")
    executor = positions = None
    pnl = {"unrealized_gross_krw": None, "estimated_exit_fees_krw": None, "unrealized_net_krw": None,
           "realized_gross_krw": None, "fees_krw": None, "realized_net_krw": None, "closed_trades": None,
           "unverified_closed_trades": None, "daily_net_krw": None, "session_date": None,
           "fees_estimated": True, "simulated": simulated if engine_mode else None,
           "scope": "shared_demo_ledger_same_date" if engine_mode == "demo" else "run_ledger"}
    held = {}
    if current:
        row = current["last"]
        executor = {key: row.get(key) for key in ("phase", "state", "reason", "position_active", "recovery_required",
                                                  "candidate_id", "order_attempts", "orders_sent", "cancel_attempts",
                                                  "flat_verified", "fills_observed", "execution_mode")}
        executor.update(last_event=row.get("event"), at=row.get("at"), age_seconds=_age(now, row.get("at")),
                        opened_at=current["opened_at"], last_account_reconciled=current["last_reconciled"],
                        orders=[{key: order.get(key) for key in ("id", "symbol", "side", "quantity", "scope", "filled",
                                                                 "remaining", "cancelled", "verified_price")}
                                for order in row.get("orders") or [] if isinstance(order, dict)])
        held = current["net"] if row.get("position_active") else {}
        legs = {}
        if quotes:
            legs = {leg["symbol"]: leg for leg in (quotes["stock"], quotes["index"]) if leg}
        instruments = {item["symbol"]: item for item in (stock, index_leg) if item}
        unrealized, exit_fees, known = 0.0, 0.0, bool(held) and current["entry_cost"] is not None
        rows = []
        for symbol in [item["symbol"] for item in (stock, index_leg) if item] or sorted(held):
            quantity = held.get(symbol, 0)
            cost = (current["entry_cost"] or {}).get(symbol)
            average = cost[1] / cost[0] if cost and cost[0] else None
            leg, instrument = legs.get(symbol), instruments.get(symbol)
            mark = (leg["bid"] if quantity > 0 else leg["ask"]) if leg and quantity else None
            multiplier = _number(instrument.get("multiplier")) if instrument else None
            value = None
            if quantity and None not in (average, mark, multiplier):
                value = quantity * (mark - average) * multiplier
                fee = _fee(instrument, mark)
                unrealized += value
                if fee is None:
                    known = False
                else:
                    exit_fees += abs(quantity) * fee
            elif quantity:
                known = False
            rows.append({"symbol": symbol, "net_quantity": quantity,
                         "side": "LONG" if quantity > 0 else "SHORT" if quantity < 0 else "FLAT",
                         "average_entry_price": average, "mark_price": mark, "unrealized_gross_krw": value,
                         "max_contracts": instrument.get("max_contracts") if instrument else None})
        positions = {"source": "executor_ledger_fills", "legs": rows, "flat": not any(held.values()),
                     "last_account_reconciled": current["last_reconciled"],
                     "quote_age_seconds": quotes["observed_age_seconds"] if quotes else None}
        if known:
            pnl.update(unrealized_gross_krw=unrealized, estimated_exit_fees_krw=exit_fees,
                       unrealized_net_krw=unrealized - exit_fees)
        elif not any(held.values()):
            pnl.update(unrealized_gross_krw=0.0, estimated_exit_fees_krw=0.0, unrealized_net_krw=0.0)
    if book:
        pnl.update(realized_gross_krw=book["realized_gross"], fees_krw=book["realized_fees"],
                   realized_net_krw=book["realized_net"], closed_trades=book["closed_trades"],
                   unverified_closed_trades=book["unverified_closed_trades"], session_date=book["session_date"])
        if book["realized_net"] is not None and pnl["unrealized_net_krw"] is not None:
            pnl["daily_net_krw"] = book["realized_net"] + pnl["unrealized_net_krw"]

    # 위험 한도
    limit = _number(config.get("max_gross_notional"))
    gross = None
    if positions and quotes:
        gross = 0.0
        for item in positions["legs"]:
            leg = quotes["stock"] if stock and item["symbol"] == stock["symbol"] else quotes["index"]
            instrument = stock if stock and item["symbol"] == stock["symbol"] else index_leg
            price = leg.get("ask") if leg else None
            if item["net_quantity"] and (price is None or not instrument or _number(instrument.get("multiplier")) is None):
                gross = None
                break
            if item["net_quantity"]:
                gross += abs(item["net_quantity"]) * price * instrument["multiplier"]
    loss_limit, loss_source = None, None
    try:
        loss_limit = float(os.environ["WEEK04_MAX_POSITION_LOSS_KRW"])
        loss_limit, loss_source = (loss_limit, "dashboard_process_env") if math.isfinite(loss_limit) and loss_limit > 0 else (None, None)
    except (KeyError, ValueError):
        pass
    opened = _when(executor["opened_at"]) if executor and executor.get("position_active") else None
    holding = _number(config.get("max_holding_seconds"))
    risk = {"max_gross_notional": limit, "gross_notional_in_use": gross,
            "gross_notional_remaining": limit - gross if None not in (limit, gross) else None,
            "legs": [{"symbol": item["symbol"], "max_contracts": item.get("max_contracts"),
                      "held": abs(held.get(item["symbol"], 0)) if positions else None,
                      "remaining": item["max_contracts"] - abs(held.get(item["symbol"], 0))
                      if positions and isinstance(item.get("max_contracts"), int) else None}
                     for item in (stock, index_leg) if item],
            "max_position_loss_krw": loss_limit, "max_position_loss_source": loss_source,
            "max_position_loss_note": None if loss_limit is not None else
            "대시보드는 week04/.env를 읽지 않습니다. 엔진에 설정된 값은 여기서 확인할 수 없습니다.",
            "position_loss_remaining_krw": loss_limit + min(pnl["unrealized_net_krw"], 0.0)
            if loss_limit is not None and pnl["unrealized_net_krw"] is not None else None,
            "max_holding_seconds": holding,
            "holding_elapsed_seconds": _age(now, opened) if opened else None,
            "holding_limit_at": (opened + timedelta(seconds=holding)).isoformat() if opened and holding else None,
            "flatten_time": config.get("flatten_time")}

    # 최근 오류
    error_rows = [(name, row) for name, row in recent if name in _ERRORS or
                  (name == "broker_response" and ((_number(row.get("http_status")) or 0) >= 400
                                                  or row.get("request_succeeded") is False)) or
                  row.get("phase") == "RECOVERY_REQUIRED"]
    last_error = _brief(*error_rows[-1]) if error_rows else None
    if last_error is None and summary and summary.get("error"):
        last_error = {"at": files["summary.json"]["modified_at"], "status": "run_error", "reason": summary["error"]}

    # 다음 확인 시각
    upcoming = []
    bar_seconds = _number(config.get("bar_seconds"))
    if status == "active" and observation and bar_seconds:
        bar_end = _when((observation.get("naver") or observation.get("stock") or {}).get("bar_end"))
        if bar_end:
            at = bar_end + timedelta(seconds=bar_seconds + (_number(config.get("max_stream_delay_seconds")) or 0))
            while at <= now:
                at += timedelta(seconds=bar_seconds)
            upcoming.append(("next_bar_evaluation", at))
    if status == "active":
        if candidate and (_when(candidate["expires_at"]) or now) > now:
            upcoming.append(("candidate_expiry", _when(candidate["expires_at"])))
        if risk["holding_limit_at"]:
            upcoming.append(("holding_limit", _when(risk["holding_limit_at"])))
        for name in ("entry_cutoff", "flatten_time"):
            try:
                at = datetime.combine(now.date(), time.fromisoformat(config[name]), KST)
            except (KeyError, TypeError, ValueError):
                continue
            if at > now:
                upcoming.append((name, at))
    upcoming = sorted((item for item in upcoming if item[1] is not None and item[1] > now), key=lambda item: item[1])
    next_check = {"at": upcoming[0][1].isoformat() if upcoming else None, "kind": upcoming[0][0] if upcoming else None,
                  "in_seconds": round((upcoming[0][1] - now).total_seconds(), 1) if upcoming else None,
                  "schedule": [{"kind": name, "at": at.isoformat()} for name, at in upcoming],
                  "broker_poll_interval_seconds": (summary.get("execution") or {}).get("account_poll_interval_seconds")
                  if summary else None}

    counts = {"bars": bars.bars if files["observations.jsonl"]["exists"] else None,
              "observations": bars.lines if files["observations.jsonl"]["exists"] else None,
              "candidates": index.counts.get("candidate", 0) if files["events.jsonl"]["exists"] else None,
              "llm_reviews_requested": index.counts.get("decision_requested", 0) if files["events.jsonl"]["exists"] else None,
              "llm_decisions": (summary.get("counts") or {}).get("llm_decisions") if summary else None,
              "llm_calls": summary.get("llm_calls") if summary else None,
              "orders_sent": executor.get("orders_sent") if executor else None,
              "fills_observed": current["fills"] if current else None,
              "closed_trades": pnl["closed_trades"], "events": index.lines if files["events.jsonl"]["exists"] else None,
              "index_complete": index.complete and bars.complete}
    if counts["llm_decisions"] is None and files["llm_decisions.jsonl"]["exists"]:
        counts["llm_decisions"] = len(tail_rows(directory / "llm_decisions.jsonl", 4 * 1024 * 1024)[0])

    channel = ready is not None and not finished
    controls = {"channel_available": channel,
                "channel_note": None if channel else "종료된 실행입니다." if finished else
                "이 실행은 운영자 명령 채널 준비 기록이 없습니다 (이전 버전 프로세스이거나 기동 중).",
                "entries_halted": halt_source.get("entries_halted") if halt_source else None,
                "commands": _commands(directory, ack_rows, now), "command_file": COMMAND_FILE}

    latest_at = _event_time(newest) if newest else None
    stale = status in ("stale", "not_started")
    files["ledger"] = {**_file_info(ledger_file, now), "path": str(ledger_file), "window_truncated": ledger_cut}
    data_as_of = {"latest_event_at": latest_at, "latest_event_age_seconds": _age(now, latest_at),
                  "freshest_write_age_seconds": freshest, "stale": stale,
                  "stale_reason": None if not stale else "no_recent_writes" if status == "stale" else "no_events_file",
                  "stale_threshold_seconds": STALE_SECONDS, "files": files}
    return mask({"generated_at": now.isoformat(timespec="seconds"), "run": run, "mode": mode, "connection": connection,
                 "session": _session(now, config),
                 "instruments": {"stock": stock, "index": index_leg,
                                 "contract_month": stock.get("contract_month") if stock else None},
                 "quotes": quotes, "spread": spread, "engine": engine,
                 "strategy": _strategy(selected_strategy_path or SELECTED_STRATEGY),
                 "signals": {"last_candidate": candidate, "recent_rejections": rejections},
                 "llm": llm, "executor": executor, "positions": positions, "pnl": pnl, "risk": risk,
                 "last_error": last_error, "next_check": next_check, "counts": counts, "controls": controls,
                 "data_as_of": data_as_of})
