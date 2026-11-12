"""운영자 파일 명령 채널을 합성 시세·가상 브로커로만 확인한다. 외부 접속은 없다."""
from datetime import timedelta
import json
from pathlib import Path
import sys
import threading
import time
from unittest.mock import patch

import pytest

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

from opportunity.decision_providers import MockDecisionProvider
from opportunity.engine import OpportunityEngine
from opportunity.execution_rehearsal import RehearsalBroker
from opportunity.io import RunRecorder
from opportunity.operator_control import ACK_FILE, COMMAND_FILE, OperatorControl
from opportunity.pipeline_commands import PipelineSession
from opportunity.synthetic import demo_config, demo_snapshots
from opportunity.terminal_events import terminal_event


@pytest.fixture(autouse=True)
def no_network():
    with patch("socket.create_connection", side_effect=AssertionError("network forbidden")), \
            patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("network forbidden")):
        yield


class Harness:
    """_rehearsal()과 같은 구성의 통합 세션을 한 단계씩 진행한다."""

    def __init__(self, directory, decision="ENTER"):
        self.config, self.rows = demo_config(), demo_snapshots()
        self.now = [self.rows[0].observed_at]
        clock = lambda: self.now[0]
        self.directory = directory / "run"
        self.recorder = RunRecorder(self.directory, directory, "approved_pipeline_rehearsal",
                                    self.config.to_dict())
        self.provider = MockDecisionProvider(decision, clock=clock)
        self.engine, self.broker = OpportunityEngine(self.config), RehearsalBroker()
        self.session = PipelineSession(self.config, self.engine, self.broker, self.provider,
                                       self.recorder, base=directory, mode="rehearsal", clock=clock)
        self.operator = self.session.operator
        self.operator.interval = self.operator.query_interval = 0.0
        self.session.execution.poll_interval = 0.02
        self.session.start()
        self.position = 0
        self.closed = False

    def feed_until_candidate(self):
        while self.position < len(self.rows):
            row = self.rows[self.position]
            self.position += 1
            self.now[0] = row.observed_at
            self.session.capture({"type": "snapshot", "snapshot": row.to_dict()})
            result = self.engine.update(row)
            self.session.capture({"type": "engine", "result": result})
            self.session.poll()
            if result.get("status") == "candidate":
                return result["candidate"]
        raise AssertionError("합성 시세에서 후보가 더 생성되지 않았습니다.")

    def pump(self, predicate, timeout=8.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.session.poll()
            if predicate():
                return
            time.sleep(0.005)
        raise AssertionError("처리 제한시간 초과: " + json.dumps(self.session.execution.summary(), default=str))

    def phase(self):
        return self.session.execution.summary().get("phase")

    def open_position(self):
        candidate = self.feed_until_candidate()
        self.pump(lambda: self.phase() == "OPEN")
        return candidate

    def command(self, command, identifier, **extra):
        self.write(json.dumps({"command": command, "id": identifier,
                               "requested_at": "2026-11-12T10:00:00+09:00", "source": "test", **extra}) + "\n")

    def write(self, text):
        with (self.directory / COMMAND_FILE).open("ab") as handle:
            handle.write(text if isinstance(text, bytes) else text.encode("utf-8"))

    def events(self, status=None):
        rows = [json.loads(line) for line in
                (self.directory / "events.jsonl").read_text(encoding="utf-8").splitlines()]
        return rows if status is None else [row for row in rows if row.get("status") == status]

    def acks(self, identifier=None):
        return [row for row in self.events("operator_command")
                if identifier is None or row.get("id") == identifier]

    def wait_ack(self, identifier):
        self.pump(lambda: bool(self.acks(identifier)))
        return self.acks(identifier)[0]

    def close(self):
        if not self.closed:
            self.closed = True
            self.session.close()
            self.summary = self.recorder.finish(execution=self.session.summary())


@pytest.fixture
def run(tmp_path):
    harness = Harness(tmp_path)
    yield harness
    harness.close()


def test_halt_blocks_new_entry_without_model_review_and_resume_restores(run):
    assert run.events("operator_control_ready")[0]["pipeline_mode"] == "rehearsal"
    run.command("halt_entries", "halt-1")
    assert run.wait_ack("halt-1")["result"] == "halted"
    candidate = run.feed_until_candidate()
    run.pump(lambda: any(row.get("reason") == "operator_halt"
                         for row in run.events("execution_candidate_blocked")))
    blocked = [row for row in run.events("execution_candidate_blocked") if row["reason"] == "operator_halt"]
    assert blocked[0]["candidate_id"] == candidate["candidate_id"]
    assert not run.events("decision_requested")
    assert run.broker.orders_sent == 0 and run.phase() == "IDLE"
    assert run.session.execution.summary()["entries_halted"] is True
    # 후보 자체는 candidates.jsonl에 남는다.
    assert candidate["candidate_id"] in (run.directory / "candidates.jsonl").read_text(encoding="utf-8")

    run.command("resume_entries", "resume-1")
    ack = run.wait_ack("resume-1")
    assert ack["result"] == "resumed" and ack["entries_halted"] is False
    run.open_position()  # 재개 뒤의 다음 후보는 승인·주문까지 진행한다.
    assert run.broker.orders_sent == 2


def test_halt_during_review_blocks_the_late_approval(run):
    release, review = threading.Event(), run.provider.review

    def slow_review(request):
        release.wait(5)
        return review(request)

    run.provider.review = slow_review
    candidate = run.feed_until_candidate()
    run.pump(lambda: bool(run.events("decision_requested")))
    run.command("halt_entries", "halt-mid-review")  # 모델 검토가 진행되는 동안 중지한다.
    assert run.wait_ack("halt-mid-review")["result"] == "halted"
    release.set()
    run.pump(lambda: any(row.get("reason") == "operator_halt"
                         for row in run.events("execution_candidate_blocked")))
    blocked = [row for row in run.events("execution_candidate_blocked") if row["reason"] == "operator_halt"]
    assert blocked[0]["candidate_id"] == candidate["candidate_id"]
    assert run.events("decision_execution_blocked")
    assert run.broker.orders_sent == 0 and run.phase() == "IDLE"


def test_halt_keeps_managing_and_exiting_the_open_position(run):
    run.open_position()
    run.command("halt_entries", "halt-open")
    assert run.wait_ack("halt-open")["result"] == "halted"
    assert run.phase() == "OPEN"
    # 진입 중지 상태에서도 최대 보유시간 청산은 기존 step() 경로로 진행한다.
    run.now[0] += timedelta(seconds=run.config.max_holding_seconds + 1)
    run.pump(lambda: run.phase() == "CLOSED")
    state = run.session.execution.summary()
    assert state["reason"] == "max_holding_time" and state["flat_verified"] is True
    assert run.broker.positions() == [] and run.broker.orders_sent == 4
    assert state["entries_halted"] is True and state["recovery_required"] is False


def test_flatten_closes_open_virtual_position_through_forced_exit_path(run):
    run.open_position()
    assert len(run.broker.positions()) == 2
    run.command("flatten", "flat-1")
    ack = run.wait_ack("flat-1")
    assert ack["result"] == "exit_requested" and ack["phase_before"] == "OPEN"
    assert ack["entries_halted"] is True and ack["source"] == "test"
    run.pump(lambda: run.phase() == "CLOSED")
    state = run.session.execution.summary()
    assert state["reason"] == "operator_flatten" and state["flat_verified"] is True
    assert run.broker.positions() == [] and run.broker.orders_sent == 4
    assert state["worker_finished"] is False and state["entries_halted"] is True
    ledger = [json.loads(line) for line in
              (run.directory / "execution.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [row["phase"] for row in ledger if row["event"] == "state_changed"] == [
        "ENTERING", "OPEN", "EXITING", "CLOSED"]

    run.command("flatten", "flat-2")  # 포지션이 없으면 주문 없이 응답만 남긴다.
    assert run.wait_ack("flat-2")["result"] == "no_position"
    assert run.broker.orders_sent == 4
    run.command("resume_entries", "resume-after-flat")
    assert run.wait_ack("resume-after-flat")["result"] == "resumed"
    assert terminal_event(ack)["command"] == "flatten"


def test_flatten_without_position_is_acknowledged_noop_and_halts(run):
    run.command("flatten", "flat-idle")
    ack = run.wait_ack("flat-idle")
    assert ack["result"] == "no_position" and ack["phase"] == "IDLE"
    assert run.broker.orders_sent == 0 and run.operator.halted is True


def test_requery_and_reconcile_read_the_virtual_broker_with_whitelisted_fields(run):
    run.open_position()
    run.command("requery_orders", "query-1")
    query = run.wait_ack("query-1")
    assert query["result"] == "ok" and query["simulated_broker"] is True
    assert query["orders_total"] == 2 and query["open_order_count"] == 0
    assert {tuple(sorted(row)) for row in query["tracked_orders"]} == {
        ("cancelled", "filled", "id", "quantity", "remaining", "side", "status", "symbol")}
    run.command("reconcile", "recon-1")
    report = run.wait_ack("recon-1")
    assert report["result"] == "ok" and report["positions_match"] is True and report["flat"] is False
    assert report["expected_net"] == report["actual_net"]
    assert all(set(row) == {"symbol", "side", "quantity", "closable", "avg_price"}
               for row in report["positions"])
    assert run.phase() == "OPEN" and run.broker.orders_sent == 2  # 조회만 한다.

    run.operator.query_interval = 60.0
    run.command("reconcile", "recon-2")
    assert run.wait_ack("recon-2")["reason"] == "rate_limited"


def test_reconcile_failure_is_recorded_and_exit_still_completes(run):
    run.open_position()
    original, calls = run.broker.orders, []

    def failing():
        if not calls:
            calls.append(1)
            raise RuntimeError("PRIVATE_BROKER_DETAIL 123-45-678901")
        return original()

    run.broker.orders = failing
    run.command("reconcile", "recon-fail")
    ack = run.wait_ack("recon-fail")
    assert ack["result"] == "failed" and ack["error_type"] == "RuntimeError"
    assert ack["reason"] == "command_handler_error"
    assert "PRIVATE_BROKER_DETAIL" not in (run.directory / "events.jsonl").read_text(encoding="utf-8")
    run.session.stop("test_finished")
    run.pump(lambda: run.session.execution.summary()["worker_finished"])
    assert run.phase() == "CLOSED" and run.broker.positions() == []


def test_duplicate_command_id_is_processed_once(run):
    run.command("halt_entries", "same-id")
    run.command("halt_entries", "same-id")
    run.command("resume_entries", "same-id")
    run.pump(lambda: len(run.acks("same-id")) == 3)
    assert [row["result"] for row in run.acks("same-id")] == ["halted", "ignored", "ignored"]
    assert {row.get("reason") for row in run.acks("same-id")[1:]} == {"duplicate_command_id"}
    assert run.operator.executed == 1 and run.operator.halted is True


def test_malformed_unknown_and_partial_lines_are_recorded_and_ignored(run):
    run.write("not json at all\n")
    run.write("[1, 2, 3]\n")
    run.write(b"\xff\xfe\x00broken\n")
    run.write('{"command": "halt_entries"}\n')
    run.write('{"command": "halt_entries", "id": "bad id with spaces"}\n')
    run.write('{"command": "sell_everything", "id": "unknown-1"}\n')
    run.write("x" * 10000 + "\n")
    run.write('{"command": "halt_entries", "id": "part')  # 아직 다 쓰이지 않은 줄
    run.pump(lambda: len(run.acks()) == 7)
    for _ in range(5):
        run.session.poll()
    acks = run.acks()
    assert [row["result"] for row in acks] == ["ignored"] * 7
    assert [row["reason"] for row in acks] == ["malformed_command"] * 3 + [
        "invalid_command_id", "invalid_command_id", "unknown_command", "malformed_command"]
    text = (run.directory / "events.jsonl").read_text(encoding="utf-8")
    assert "not json at all" not in text and "sell_everything" not in text
    assert run.operator.halted is False and run.operator.executed == 0
    assert run.session.execution.summary()["worker_finished"] is False

    run.write('ial"}\n')  # 줄이 완성되면 그때 한 번 처리한다.
    assert run.wait_ack("partial")["result"] == "halted"
    assert run.operator.executed == 1


def test_summary_reports_operator_state(run):
    run.command("halt_entries", "halt-summary")
    run.wait_ack("halt-summary")
    run.close()
    assert run.summary["operator_control"] == {"entries_halted": True, "commands_executed": 1,
                                               "commands_ignored": 0}
    saved = json.loads((run.directory / "summary.json").read_text(encoding="utf-8"))
    assert saved["operator_control"]["entries_halted"] is True


def test_command_after_worker_stopped_is_answered_not_executed(run):
    run.session.stop("test_finished")
    run.pump(lambda: run.session.execution.summary()["worker_finished"])
    run.command("flatten", "late-flat")
    ack = run.wait_ack("late-flat")
    assert ack["result"] == "failed" and ack["reason"] == "execution_worker_not_running"
    run.command("resume_entries", "late-resume")
    assert run.wait_ack("late-resume")["reason"] == "execution_stopping"


class FakeExecution:
    """작업자 없이 OperatorControl의 파일 처리만 확인한다."""

    def __init__(self, **state):
        self.state = {"recovery_required": False, "stop_requested": False, "worker_finished": False, **state}
        self.halt_calls, self.tasks, self.fail = [], [], False

    def set_entry_halt(self, active):
        if self.fail:
            raise RuntimeError("boom")
        self.halt_calls.append(active)

    def submit_operator_task(self, task):
        self.tasks.append(task)
        return True

    def summary(self):
        return dict(self.state)


def control(directory, execution, events):
    result = OperatorControl(directory, execution, events.append, mode="paper", interval=0.0)
    return result


def send(directory, command, identifier):
    with (directory / COMMAND_FILE).open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"command": command, "id": identifier}) + "\n")


def test_processed_commands_and_halt_survive_restart_on_same_folder(tmp_path):
    first_events, execution = [], FakeExecution()
    first = control(tmp_path, execution, first_events)
    send(tmp_path, "halt_entries", "keep-1")
    assert first.poll() == 1 and execution.halt_calls == [True]
    # 재시작: 응답 기록에서 처리한 id·읽은 위치·중지 상태를 복원한다.
    second_events, restarted = [], FakeExecution()
    second = control(tmp_path, restarted, second_events)
    assert second.halted is True and restarted.halt_calls == [True]
    assert second.poll() == 0  # 이미 처리한 줄은 다시 읽지 않는다.
    send(tmp_path, "halt_entries", "keep-1")
    send(tmp_path, "requery_orders", "keep-2")
    assert second.poll() == 2
    acks = [row for row in second_events if row["status"] == "operator_command"]
    assert [(row["id"], row["result"]) for row in acks] == [("keep-1", "ignored")]
    assert len(restarted.tasks) == 1
    # 응답 파일이 없어도 events.jsonl의 응답으로 복원한다.
    (tmp_path / ACK_FILE).unlink()
    (tmp_path / "events.jsonl").write_text(
        "".join(json.dumps(row, separators=(",", ":")) + "\n" for row in first_events), encoding="utf-8")
    third = control(tmp_path, FakeExecution(), [])
    assert "keep-1" in third._processed and third.halted is True


def test_resume_is_rejected_while_recovery_is_required(tmp_path):
    events, execution = [], FakeExecution(recovery_required=True)
    operator = control(tmp_path, execution, events)
    send(tmp_path, "halt_entries", "h")
    send(tmp_path, "resume_entries", "r")
    operator.poll()
    acks = [row for row in events if row["status"] == "operator_command"]
    assert [(row["result"], row.get("reason")) for row in acks] == [
        ("halted", None), ("rejected", "recovery_required")]
    assert operator.halted is True and execution.halt_calls == [True]


def test_resume_waits_for_pending_flatten_and_handler_errors_never_propagate(tmp_path):
    events, execution = [], FakeExecution()
    operator = control(tmp_path, execution, events)
    send(tmp_path, "flatten", "f")
    send(tmp_path, "resume_entries", "r1")
    operator.poll()
    assert events[-1]["reason"] == "flatten_in_progress" and operator.halted is True
    ack = execution.tasks[0](None, None)  # 작업자가 끝난 뒤 남은 요청
    assert ack["result"] == "failed" and ack["reason"] == "execution_worker_stopped"
    send(tmp_path, "resume_entries", "r2")
    operator.poll()
    assert events[-1]["result"] == "resumed"

    execution.fail = True
    send(tmp_path, "halt_entries", "h-fail")
    operator.poll()  # 예외가 매매 루프로 전달되지 않는다.
    assert events[-1]["result"] == "failed" and events[-1]["reason"] == "command_handler_error"
    operator._emit = lambda event: (_ for _ in ()).throw(RuntimeError("sink down"))
    send(tmp_path, "halt_entries", "h-fail-2")
    operator.poll()


def test_polling_is_rate_limited_and_reads_only_new_bytes(tmp_path):
    ticks = [0.0]
    operator = OperatorControl(tmp_path, FakeExecution(), [].append, interval=1.0,
                               monotonic=lambda: ticks[0])
    send(tmp_path, "halt_entries", "a")
    assert operator.poll() == 1
    send(tmp_path, "resume_entries", "b")
    ticks[0] = 0.5
    assert operator.poll() == 0 and operator.halted is True  # 1초 안에는 파일을 다시 보지 않는다.
    ticks[0] = 1.0
    assert operator.poll() == 1 and operator.halted is False


def test_operator_task_exception_does_not_stop_the_execution_worker(run):
    run.open_position()
    seen = threading.Event()

    def broken(executor, now):
        seen.set()
        raise RuntimeError("task failed")

    assert run.session.execution.submit_operator_task(broken) is True
    run.pump(lambda: seen.is_set() and bool(run.events("operator_task_failed")))
    assert run.session.execution.summary()["worker_finished"] is False
    run.command("flatten", "after-broken")
    assert run.wait_ack("after-broken")["result"] == "exit_requested"
    run.pump(lambda: run.phase() == "CLOSED")
    assert run.broker.positions() == []
