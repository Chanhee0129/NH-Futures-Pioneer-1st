"""Take a real dashboard screenshot when the live SHADOW engine reports a major signal.

A major signal is a bar whose |Z| is at or beyond the entry threshold, or any candidate.
The watcher only reads the local dashboard (http://127.0.0.1:8765/api/state) and takes
screenshots of it; it sends nothing to the broker. Captures are rate-limited.

    python -X utf8 -m week04.evidence.signal_watch --until 15:32
"""
from __future__ import annotations

import argparse
import json
import time

from week04.evidence import capture

MIN_GAP_SECONDS = 180
MAX_CAPTURES = 15


def major_signal(state):
    """(key, description) when the dashboard state shows an entry-band bar or a candidate, else None."""
    if not isinstance(state, dict) or (state.get("data_as_of") or {}).get("stale"):
        return None
    spread = state.get("spread") or {}
    z, entry = spread.get("z_score"), spread.get("entry_z")
    candidate = (state.get("signals") or {}).get("last_candidate") or {}
    run = (state.get("run") or {}).get("name")
    if candidate.get("candidate_id"):
        return (run, "candidate", candidate["candidate_id"]), f"후보 생성 {candidate['candidate_id']}"
    if isinstance(z, (int, float)) and isinstance(entry, (int, float)) and abs(z) >= entry:
        stamp = spread.get("calculated_at") or spread.get("bar_end") or (state.get("data_as_of") or {}).get("latest_event_at")
        return ((run, "entry_band", str(stamp)[:16]),
                f"Z {z:+.2f} (진입 기준 {entry:g}) · 엔진 판정 {spread.get('engine_status')}/{spread.get('engine_reason')}")
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(description="주요 신호 발생 시 대시보드 자동 캡처(브로커 호출 없음)")
    parser.add_argument("--until", default="15:32")
    parser.add_argument("--interval", type=float, default=10.0)
    args = parser.parse_args(argv)
    seen, last, taken = set(), 0.0, 0
    while capture.now().strftime("%H:%M") < args.until and taken < MAX_CAPTURES:
        found = major_signal(capture.dashboard_state())
        if found and found[0] not in seen and time.monotonic() - last >= MIN_GAP_SECONDS:
            seen.add(found[0])
            row = capture.capture_dashboard("03_signal_snapshot", "shadow_signal_" + found[0][1],
                                            f"SHADOW 주요 신호 — {found[1]}", stamp=True,
                                            notes="automatic capture by signal_watch; no order sent")
            print(json.dumps({"captured": row["file_name"], "status": row["status"], "signal": found[1]},
                             ensure_ascii=False), flush=True)
            last, taken = time.monotonic(), taken + 1
        time.sleep(args.interval)
    print(json.dumps({"finished": True, "captures": taken}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
