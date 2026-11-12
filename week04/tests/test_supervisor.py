"""Restart policy of the pipeline supervisor. Pure functions, no processes, no network."""
from datetime import datetime, timedelta, timezone
import json

import pytest

from week04 import supervisor

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 11, 12, 10, 0, tzinfo=KST)
CUTOFF = datetime(2026, 11, 12, 15, 0, tzinfo=KST)


def decide(summary, **extra):
    values = dict(now=NOW, cutoff=CUTOFF, restarts=0, max_restarts=5, daily_pnl=0.0, daily_loss_limit=None)
    values.update(extra)
    return supervisor.decide(summary, **values)


def test_stream_halt_is_restarted():
    assert decide({"pipeline_failure_reason": "market_stream_invalid", "error": "x"}) == (True, "market_stream_invalid")
    assert decide({"pipeline_failure_reason": "market_connection_lost"})[0] is True


def test_recovery_required_is_never_restarted():
    assert decide({"pipeline_failure_reason": "market_stream_invalid", "recovery_required": True}) == (False, "recovery_required")
    assert decide({"pipeline_failure_reason": "execution_recovery_required",
                   "execution": {"recovery_required": True}}) == (False, "recovery_required")


def test_unknown_failures_and_missing_summary_stop():
    assert decide(None) == (False, "summary_missing")
    assert decide({"pipeline_failure_reason": "execution_worker_stopped"})[0] is False


def test_normal_finish_stops():
    assert decide({"pipeline_failure_reason": None, "error": None}) == (False, "finished")


def test_no_restart_after_cutoff_or_too_many_restarts():
    halted = {"pipeline_failure_reason": "market_stream_invalid"}
    assert decide(halted, now=CUTOFF) == (False, "after_entry_cutoff")
    assert decide(halted, restarts=5) == (False, "max_restarts_reached")


def test_daily_loss_limit_blocks_restart():
    halted = {"pipeline_failure_reason": "market_stream_invalid"}
    assert decide(halted, daily_pnl=-300_001, daily_loss_limit=300_000) == (False, "daily_loss_limit_reached")
    assert decide(halted, daily_pnl=-299_000, daily_loss_limit=300_000)[0] is True


def test_realized_today_counts_each_closed_pair_once(tmp_path):
    ledger = tmp_path / "ledger.jsonl"
    rows = [
        {"at": "2026-11-12T10:00:00+09:00", "phase": "CLOSED", "candidate_id": "a", "flat_verified": True, "net_pnl_krw": -1000.0},
        {"at": "2026-11-12T10:00:05+09:00", "phase": "CLOSED", "candidate_id": "a", "flat_verified": True, "net_pnl_krw": -1000.0},
        {"at": "2026-11-12T11:00:00+09:00", "phase": "CLOSED", "candidate_id": "b", "flat_verified": True, "net_pnl_krw": None},
        {"at": "2026-11-12T11:30:00+09:00", "phase": "OPEN", "candidate_id": "c", "flat_verified": False, "net_pnl_krw": 9.0},
        {"at": "2026-11-11T11:30:00+09:00", "phase": "CLOSED", "candidate_id": "old", "flat_verified": True, "net_pnl_krw": -50.0},
    ]
    ledger.write_text("\n".join(json.dumps(r) for r in rows) + "\nnot json\n", encoding="utf-8")
    assert supervisor.realized_today(ledger, "2026-11-12") == (-1000.0, 2)
    assert supervisor.realized_today(tmp_path / "missing.jsonl", "2026-11-12") == (0.0, 0)


def test_demo_mode_requires_explicit_order_flag_and_real_model():
    with pytest.raises(SystemExit):
        supervisor.main(["--mode", "DEMO", "--config", "x.json", "--prefix", "t", "--llm-provider", "configured"])
    with pytest.raises(SystemExit):
        supervisor.main(["--mode", "DEMO", "--config", "x.json", "--prefix", "t", "--demo-orders"])
    with pytest.raises(SystemExit):
        supervisor.main(["--mode", "SHADOW", "--config", "x.json", "--prefix", "t", "--demo-orders"])


def test_command_never_adds_order_flag_in_shadow(tmp_path):
    args = supervisor.argparse.Namespace(mode="SHADOW", llm_provider="mock", config="c.json", env_file=".env")
    values = supervisor.command(args, tmp_path / "out", 100)
    assert "--demo-orders" not in values and values[values.index("--mode") + 1] == "paper"
    args.mode, args.llm_provider = "DEMO", "configured"
    values = supervisor.command(args, tmp_path / "out", 100, reference=tmp_path / "obs.jsonl")
    assert "--demo-orders" in values and "--history-reference" in values


def test_merge_live_bars_keeps_one_line_per_bar_and_skips_truncated_tail(tmp_path):
    def line(minute, close):
        return json.dumps({"naver": {"bar_end": f"2026-11-12T09:{minute:02d}:00+09:00", "close": close}},
                          separators=(",", ":")) + chr(10)

    first, second, merged = tmp_path / "a.jsonl", tmp_path / "b.jsonl", tmp_path / "merged.jsonl"
    first.write_text(line(1, 10) + line(1, 11) + line(2, 20), encoding="utf-8")
    second.write_text(line(2, 21) + line(3, 30) + line(4, 40)[:-6], encoding="utf-8")
    assert supervisor.merge_live_bars(first, merged) == 2
    assert supervisor.merge_live_bars(second, merged) == 1
    assert supervisor.merge_live_bars(second, merged) == 0
    closes = [json.loads(row)["naver"]["close"] for row in merged.read_text(encoding="utf-8").splitlines()]
    assert closes == [10, 20, 30]                               # first sighting wins, truncated tail skipped
    assert supervisor.merge_live_bars(tmp_path / "missing.jsonl", merged) == 0
    assert supervisor.usable_reference(merged) is True


def test_operator_halt_is_read_from_summary_or_command_file(tmp_path):
    assert supervisor.operator_halt_active(tmp_path, {"execution": {"entries_halted": True}}) is True
    assert supervisor.operator_halt_active(tmp_path, {"execution": {"entries_halted": False}}) is False
    assert supervisor.operator_halt_active(tmp_path, None) is False            # no command file
    commands = tmp_path / "control_commands.jsonl"
    commands.write_text('{"command":"halt_entries","id":"a"}' + chr(10), encoding="utf-8")
    assert supervisor.operator_halt_active(tmp_path, None) is True
    commands.write_text('{"command":"halt_entries"}' + chr(10) + 'garbage' + chr(10)
                        + '{"command":"resume_entries"}' + chr(10), encoding="utf-8")
    assert supervisor.operator_halt_active(tmp_path, None) is False
    commands.write_text('{"command":"resume_entries"}' + chr(10) + '{"command":"flatten"}' + chr(10),
                        encoding="utf-8")
    assert supervisor.operator_halt_active(tmp_path, None) is True
    # the engine's own state wins over an unanswered request
    assert supervisor.operator_halt_active(tmp_path, {"execution": {"entries_halted": False}}) is False


def test_halt_is_reissued_once_the_new_run_listens(tmp_path):
    class Process:
        def poll(self):
            return None

    run = tmp_path / "run"
    run.mkdir()
    events = run / "events.jsonl"
    ticks = []

    def sleep(_seconds):
        ticks.append(1)
        if len(ticks) == 2:      # the engine opens its command channel a moment later
            events.write_text('{"status":"operator_control_ready"}' + chr(10), encoding="utf-8")

    assert supervisor.reissue_halt(run, Process(), sleep=sleep) is True
    rows = [json.loads(line) for line in (run / "control_commands.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [row["command"] for row in rows] == ["halt_entries"] and len(ticks) == 2
    assert supervisor.operator_halt_active(run, None) is True


def test_halt_reissue_gives_up_when_the_process_exits(tmp_path):
    class Dead:
        def poll(self):
            return 1

    assert supervisor.reissue_halt(tmp_path, Dead(), sleep=lambda _s: None) is False
    assert not (tmp_path / "control_commands.jsonl").exists()


def test_daily_loss_limit_halts_entries_inside_a_running_process(tmp_path):
    class Process:
        polls = 0

        def poll(self):
            Process.polls += 1
            return None if Process.polls < 50 else 0

    run = tmp_path / "run"
    run.mkdir()
    (run / "events.jsonl").write_text('{"status":"operator_control_ready"}' + chr(10), encoding="utf-8")
    ledger = tmp_path / "ledger.jsonl"
    closed = {"at": "2026-11-12T10:00:00+09:00", "phase": "CLOSED", "flat_verified": True}
    ledger.write_text(json.dumps({**closed, "candidate_id": "a", "net_pnl_krw": -250_000.0}) + chr(10), encoding="utf-8")
    ticks = []

    def sleep(_seconds):
        ticks.append(1)
        if len(ticks) == 3:       # a second losing pair closes while the run is alive
            with ledger.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps({**closed, "candidate_id": "b", "net_pnl_krw": -400_000.0}) + chr(10))

    record = supervisor.enforce_daily_loss(Process(), run, ledger, 600_000, sleep=sleep, today="2026-11-12")
    assert record == {"daily_realized_net_krw": -650_000.0, "closed_pairs": 2, "limit_krw": 600_000}
    assert len(ticks) == 3 and supervisor.operator_halt_active(run, None) is True
    commands = (run / "control_commands.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(commands) == 1 and json.loads(commands[0])["command"] == "halt_entries"


def test_daily_loss_watch_ends_quietly_when_the_limit_is_never_reached(tmp_path):
    class Process:
        polls = 0

        def poll(self):
            Process.polls += 1
            return None if Process.polls < 4 else 0

    assert supervisor.enforce_daily_loss(Process(), tmp_path, tmp_path / "none.jsonl", 600_000,
                                         sleep=lambda _s: None, today="2026-11-12") is None
    assert not (tmp_path / "control_commands.jsonl").exists()


def test_usable_reference_needs_three_bars(tmp_path):
    path = tmp_path / "observations.jsonl"
    line = '{"naver":{"bar_end":"2026-11-12T09:0%d:00+09:00"}}\n'
    path.write_text(line % 1 + line % 1 + line % 2, encoding="utf-8")
    assert supervisor.usable_reference(path) is False
    path.write_text(line % 1 + line % 2 + line % 3, encoding="utf-8")
    assert supervisor.usable_reference(path) is True
    assert supervisor.usable_reference(tmp_path / "none.jsonl") is False
