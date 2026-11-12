"""Restart supervisor for the integrated pipeline (SHADOW or DEMO).

The engine is fail-stop by design: one invalid or late websocket message halts the
run, flattens a confirmed position and exits. This supervisor keeps that design and
only decides whether a NEW process may start:

- never restarts after ``recovery_required`` (unknown order/position state);
- never restarts after the entry cutoff or once the daily loss limit is reached;
- backs off when the feed keeps failing, and stops after ``--max-restarts``.

SHADOW runs the engine's ``paper`` mode (real ticks, virtual fills, no NH orders).
DEMO runs ``demo`` mode and needs ``--demo-orders`` explicitly; this module never
adds that flag on its own.
"""
from __future__ import annotations

import argparse
from datetime import datetime, time as clock_time, timedelta, timezone
import json
from pathlib import Path
import subprocess
import sys
import time

WEEK04 = Path(__file__).resolve().parent
ENGINE = WEEK04 / "Opportunity Engine"
KST = timezone(timedelta(hours=9))
RESTARTABLE = {"market_stream_invalid", "market_connection_lost", "market_connection_failed",
               "decision_worker_stopped"}


def _now():
    return datetime.now(KST)


def _at(now, hhmm):
    return datetime.combine(now.date(), clock_time.fromisoformat(hhmm), KST)


def realized_today(ledger, day):
    """Sum of net PnL of pairs the DEMO executor closed today (None-safe)."""
    total, pairs = 0.0, 0
    if not ledger.exists():
        return total, pairs
    seen = set()
    for line in ledger.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            row = json.loads(line.lstrip("0"))
        except ValueError:
            continue
        if not str(row.get("at", "")).startswith(day) or row.get("phase") != "CLOSED":
            continue
        key = row.get("candidate_id")
        if key in seen or not row.get("flat_verified"):
            continue
        seen.add(key)
        pairs += 1
        if isinstance(row.get("net_pnl_krw"), (int, float)):
            total += row["net_pnl_krw"]
    return total, pairs


def decide(summary, *, now, cutoff, restarts, max_restarts, daily_pnl, daily_loss_limit):
    """Pure restart policy. Returns (restart: bool, reason)."""
    if summary is None:
        return False, "summary_missing"
    if summary.get("recovery_required") or (summary.get("execution") or {}).get("recovery_required"):
        return False, "recovery_required"
    if daily_loss_limit is not None and daily_pnl <= -abs(daily_loss_limit):
        return False, "daily_loss_limit_reached"
    failure = summary.get("pipeline_failure_reason")
    if failure is None and not summary.get("error"):
        return False, "finished"
    if now >= cutoff:
        return False, "after_entry_cutoff"
    if restarts >= max_restarts:
        return False, "max_restarts_reached"
    if failure in RESTARTABLE or (failure is None and "웹소켓" in str(summary.get("error", ""))):
        return True, failure or "websocket_error"
    return False, f"not_restartable:{failure}"


def usable_reference(path, minimum_bars=3):
    """A previous run's live observations can verify the REST history warm-up."""
    try:
        path = Path(path)
        if not path.is_file() or path.stat().st_size == 0:
            return False
        bars = set()
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                marker = line.find('"bar_end":"')
                if marker >= 0:
                    bars.add(line[marker + 11:marker + 36])
                if len(bars) >= minimum_bars:
                    return True
    except OSError:
        pass
    return False


def merge_live_bars(observations, merged):
    """Append the first sighting of each completed bar to one compact file.

    A full-day observations file repeats every bar on each quote refresh and outgrows
    the engine's reference reader; the merged file keeps one line per bar across all
    runs of this supervisor, so a restarted engine can resume from them.
    """
    seen = set()
    try:
        if Path(merged).exists():
            with Path(merged).open(encoding="utf-8") as stream:
                for line in stream:
                    marker = line.find('"bar_end":"')
                    if marker >= 0:
                        seen.add(line[marker + 11:marker + 36])
        added = 0
        with Path(observations).open(encoding="utf-8") as source, Path(merged).open("a", encoding="utf-8") as out:
            for line in source:
                marker = line.find('"bar_end":"')
                if marker < 0 or not line.endswith(chr(10)):
                    continue          # a truncated last line is never copied
                stamp = line[marker + 11:marker + 36]
                if stamp not in seen:
                    seen.add(stamp)
                    out.write(line)
                    added += 1
        return added
    except OSError:
        return 0


def operator_halt_active(run_dir, summary=None):
    """True when the operator had halted new entries in that run and had not resumed them.

    The engine's own summary wins; without one (killed process) the last halt/resume/flatten
    request in the command file decides, so an unanswered halt request still counts.
    """
    state = ((summary or {}).get("execution") or {}).get("entries_halted")
    if isinstance(state, bool):
        return state
    halted = False
    try:
        with (Path(run_dir) / "control_commands.jsonl").open(encoding="utf-8") as stream:
            for line in stream:
                try:
                    name = json.loads(line).get("command")
                except (ValueError, AttributeError):
                    continue
                if name in ("halt_entries", "flatten"):
                    halted = True
                elif name == "resume_entries":
                    halted = False
    except OSError:
        return False
    return halted


def reissue_halt(run_dir, process, *, timeout=180.0, poll=1.0, sleep=time.sleep, monotonic=time.monotonic):
    """Write halt_entries into the new run as soon as its command channel is open."""
    from week04.dashboard.control import ControlError, submit_command
    deadline = monotonic() + timeout
    while monotonic() < deadline and process.poll() is None:
        try:
            submit_command(run_dir, "halt_entries", source="supervisor")
            return True
        except ControlError:
            sleep(poll)
    return False


def enforce_daily_loss(process, run_dir, ledger, limit, *, interval=5.0, sleep=time.sleep, today=None):
    """While the run is alive, halt new entries once today's realised net loss reaches the limit.

    Only sends `halt_entries` through the operator channel: open positions keep their own
    stop / time exits. Returns the halt record, or None if the run ended without a breach.
    """
    from week04.dashboard.control import ControlError, submit_command
    while process.poll() is None:
        day = today or _now().date().isoformat()
        pnl, pairs = realized_today(ledger, day)
        if pnl <= -abs(limit):
            try:
                submit_command(run_dir, "halt_entries", source="supervisor")
                delivered = True
            except ControlError:
                delivered = False
            if delivered:
                return {"daily_realized_net_krw": pnl, "closed_pairs": pairs, "limit_krw": abs(limit)}
        sleep(interval)
    return None


def command(args, output, duration, reference=None):
    values = [sys.executable, "-X", "utf8", str(ENGINE / "run.py"), "run",
              "--mode", "demo" if args.mode == "DEMO" else "paper",
              "--llm-provider", args.llm_provider, "--config", str(Path(args.config).resolve()),
              "--env-file", str(Path(args.env_file).resolve()), "--warmup",
              "--duration", str(int(duration)), "--output", str(output)]
    if reference:
        values.extend(["--history-reference", str(reference)])
    if args.mode == "DEMO":
        values.append("--demo-orders")
    return values


def main(argv=None):
    parser = argparse.ArgumentParser(description="통합 실행 재시작 감독(SHADOW/DEMO)")
    parser.add_argument("--mode", choices=("SHADOW", "DEMO"), required=True)
    parser.add_argument("--config", required=True, help="당일 EngineConfig JSON")
    parser.add_argument("--env-file", default=str(WEEK04 / ".env"))
    parser.add_argument("--llm-provider", choices=("mock", "configured"), default="mock")
    parser.add_argument("--demo-orders", action="store_true", help="DEMO 모드에서 NH 모의계좌 주문 허용(필수)")
    parser.add_argument("--until", default="15:32", help="감독 종료 시각 HH:MM (KST)")
    parser.add_argument("--entry-cutoff", default="15:00", help="이 시각 이후에는 재시작하지 않음")
    parser.add_argument("--max-restarts", type=int, default=40)
    parser.add_argument("--daily-loss-limit", type=float, help="당일 실현 순손실 한도(원). 도달 시 재시작 금지")
    parser.add_argument("--history-reference", nargs="*",
                        help="이어받을 당일 이전 실행의 observations.jsonl (여러 개 가능)")
    parser.add_argument("--halt-entries", action="store_true",
                        help="HALTED: 첫 실행부터 신규 진입을 막고 보유 포지션 관리·청산만 수행")
    parser.add_argument("--prefix", required=True, help="결과 폴더 접두사 (Opportunity Engine/results 아래)")
    args = parser.parse_args(argv)
    if args.mode == "DEMO" and not args.demo_orders:
        parser.error("DEMO 모드는 --demo-orders를 명시해야 합니다.")
    if args.mode == "DEMO" and args.llm_provider == "mock":
        parser.error("DEMO 모드는 가짜 승인(mock)으로 주문할 수 없습니다.")
    if args.mode == "SHADOW" and args.demo_orders:
        parser.error("SHADOW 모드는 주문하지 않습니다.")
    results = ENGINE / "results"
    journal = results / f"{args.prefix}_supervisor.jsonl"
    ledger = results / "domestic_demo_execution_state.jsonl"

    def log(**event):
        event = {"at": _now().isoformat(), "mode": args.mode, **event}
        with journal.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(event, ensure_ascii=False) + "\n")
        print(json.dumps(event, ensure_ascii=False), flush=True)

    restarts, recent_failures, carry_halt = 0, [], bool(args.halt_entries)
    merged = results / f"{args.prefix}_live_bars.jsonl"
    for earlier in args.history_reference or []:
        merge_live_bars(earlier, merged)
    reference = merged if usable_reference(merged) else None
    while True:
        now = _now()
        end = _at(now, args.until)
        if (end - now).total_seconds() < 90:
            log(event="supervisor_finished", reason="session_window_over", restarts=restarts)
            return 0
        output = results / f"{args.prefix}_r{restarts + 1:02d}"
        if output.exists():
            restarts += 1
            continue
        log(event="run_started", output=output.name, attempt=restarts + 1,
            orders_enabled=args.mode == "DEMO", history_reference=bool(reference),
            operator_halt_carried=carry_halt)
        with (results / f"{output.name}.log").open("w", encoding="utf-8") as out:
            process = subprocess.Popen(command(args, output, (end - now).total_seconds(), reference),
                                       stdout=out, stderr=subprocess.STDOUT, cwd=str(WEEK04.parent))
            if carry_halt:
                # An operator's halt must survive a restart: re-issue it as soon as the new
                # process listens. Until it is acknowledged the engine may still admit entries,
                # so a failure to deliver it is logged loudly.
                log(event="operator_halt_reissued", output=output.name,
                    delivered=reissue_halt(output, process))
            if args.mode == "DEMO" and args.daily_loss_limit is not None:
                # The daily loss limit must bind inside a run too, not only between restarts.
                halted = enforce_daily_loss(process, output, ledger, args.daily_loss_limit)
                if halted:
                    log(event="daily_loss_limit_halt", output=output.name, **halted)
            code = process.wait()
        try:
            summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            summary = None
        carry_halt = bool(args.halt_entries) or operator_halt_active(output, summary)
        merge_live_bars(output / "observations.jsonl", merged)
        if usable_reference(merged):
            reference = merged
        now = _now()
        pnl, pairs = realized_today(ledger, now.date().isoformat()) if args.mode == "DEMO" else (0.0, 0)
        restart, reason = decide(summary, now=now, cutoff=_at(now, args.entry_cutoff), restarts=restarts,
                                 max_restarts=args.max_restarts, daily_pnl=pnl,
                                 daily_loss_limit=args.daily_loss_limit)
        counts = (summary or {}).get("counts", {})
        log(event="run_finished", output=output.name, exit_code=code, restart=restart, reason=reason,
            candidates=counts.get("candidates"), observations=counts.get("observations"),
            orders_sent=(summary or {}).get("orders_sent"), daily_realized_net_krw=pnl, closed_pairs=pairs)
        if not restart:
            log(event="supervisor_finished", reason=reason, restarts=restarts)
            return 0 if reason == "finished" else 3 if reason == "recovery_required" else 1
        restarts += 1
        recent_failures = [t for t in recent_failures if (now - t).total_seconds() < 180] + [now]
        time.sleep(60 if len(recent_failures) >= 3 else 5)


if __name__ == "__main__":
    raise SystemExit(main())
