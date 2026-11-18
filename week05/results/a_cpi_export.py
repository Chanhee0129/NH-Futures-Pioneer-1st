"""Read-only export of agent A's 2026-11-18 UK CPI run into this branch's decision trace.

Byte-copies A's files into memory (never opens them for writing, never touches A's
process/WebSocket/tokens), masks account/token-like keys, and writes
``results/cpi_20261118_decision_trace.json``. A's work is attributed to A.

The trace keeps four things separate:
  * real model calls made by A's engine (FakeBroker-only mode),
  * this branch's real model calls (0) and FakeBroker test results,
  * NH overseas DEMO orders (0 from A, 0 from this branch),
  * the LLM_DECISION -> Risk Gate -> NH REST path verification status.
"""
from __future__ import annotations

import glob
import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

WEEK = Path(__file__).resolve().parents[1]
A_ROOT = Path(os.environ.get("WEEK05_A_LIVE_CPI", r"D:\PycharmProjects\nh-week05-uk-cpi-live\week05\live_cpi"))
MASK = re.compile(r'("(?:ac_no|acnt[^"]*|account[^"]*|token|access_token|appkey|app_key|appsecret|secret[^"]*|ord_no)"\s*:\s*")[^"]*', re.I)


def snap(rel):
    p = A_ROOT / rel
    if not p.exists():
        return None, None
    raw = p.read_bytes()
    return MASK.sub(r"\1<masked>", raw.decode("utf-8", errors="replace")), hashlib.sha256(raw).hexdigest()


def jsonl(text):
    return [json.loads(x) for x in (text or "").splitlines() if x.strip()]


def main():
    report_txt, report_sha = snap("results/event_report.json")
    report = json.loads(report_txt) if report_txt else {}
    log_txt, log_sha = snap("decision_log.jsonl")
    decisions = jsonl(log_txt)
    cap_txt, cap_sha = snap("event_capture.jsonl")
    capture = jsonl(cap_txt)
    calls = {}
    for f in sorted(glob.glob(str(A_ROOT / "results" / "model_calls" / "*.json"))):
        txt = MASK.sub(r"\1<masked>", Path(f).read_bytes().decode("utf-8", errors="replace"))
        d = json.loads(txt)
        ev = (d.get("input") or {}).get("event") or {}
        calls[d.get("call_id")] = {
            "started_at": d.get("started_at"), "received_at": d.get("received_at"),
            "provider": d.get("provider"), "model_requested": d.get("model_requested"),
            "real_model_call": d.get("real_model_call"), "status": d.get("status"),
            "input_sha256": d.get("input_sha256"),
            "input_event": {k: ev.get(k) for k in ("actual", "actual_available_at", "consensus", "previous",
                                                    "core_actual", "core_consensus", "surprise_pp", "core_surprise_pp")},
            "input_candidates": (d.get("input") or {}).get("candidates"),
            "output": d.get("analysis")}
    trace = []
    for d in decisions:
        if "call_id" not in d:
            trace.append({"at": d.get("at"), "kind": d.get("kind"), "nh_orders": d.get("nh_orders")})
            continue
        c = calls.get(d["call_id"], {})
        trace.append({"at": d.get("at"), "mode": d.get("mode"), "call_id": d["call_id"],
                      "quant_candidates": d.get("quant_candidates"),
                      "llm_status": d.get("llm_status"), "llm_action": d.get("model_action"),
                      "llm_model": {k: c.get(k) for k in ("provider", "model_requested", "real_model_call")},
                      "llm_input_event": c.get("input_event"), "llm_input_sha256": c.get("input_sha256"),
                      "llm_output": c.get("output"),
                      "risk_and_execution_result": d.get("risk_and_execution_result"),
                      "fake_position": d.get("fake_position"), "nh_orders": d.get("nh_orders")})
    released = [e for e in capture if e.get("kind") == "ONS_POLL" and e.get("state") not in (None, "PRE_RELEASE_ACTUAL_NULL")]
    out = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "attribution": "Data, model calls and decisions below were produced by agent A's live_cpi engine (read-only export)",
        "a_files_sha256": {"event_report.json": report_sha, "decision_log.jsonl": log_sha, "event_capture.jsonl": cap_sha},
        "event": "UK CPI October 2026, 2026-11-18 07:00 UTC / 16:00 KST",
        "cpi": {"official_actual": report.get("official_actual"), "ons_status": report.get("ons_status"),
                "first_release_poll": released[0] if released else None,
                "pre_release_consensus": next((c["input_event"] for c in calls.values() if c.get("input_event")), None)},
        "a_engine": {k: report.get(k) for k in ("mode", "ORDER_GO", "DATA_GO", "STRATEGY_EVIDENCE", "blockers",
                                                "fake_order_count", "fake_position", "nh_demo_orders", "nh_live_orders",
                                                "real_model_calls_valid")},
        "decision_trace": trace,
        "separation": {
            "real_llm_calls_by_A_engine": sum(1 for c in calls.values() if c.get("real_model_call")),
            "real_llm_calls_by_this_branch": 0,
            "fakebroker_integration_tests_this_branch": "158 passed (20 LLM_DECISION tests)",
            "fakebroker_fills_are_nh_fills": False,
            "nh_overseas_demo_orders_by_A": report.get("nh_demo_orders"),
            "nh_overseas_demo_orders_by_this_branch": 0,
            "NH_MOCK_ORDERS": (report.get("nh_demo_orders") or 0) + 0,
        },
        "path_verification": {
            "llm_decision_to_risk_gate": "CODE_VERIFIED_FAKEBROKER_TESTS",
            "risk_gate_to_nh_rest_order": "CODE_PATH_PRESENT_STATICALLY_VERIFIED_NOT_EXERCISED",
            "nh_server_order_submitted": False,
            "blocked_by": "llm_demo_admission + EXPLORATORY_NO_GO (see llm_demo_gate_20261118.json)"},
    }
    path = WEEK / "results" / "cpi_20261118_decision_trace.json"
    path.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"cpi": out["cpi"], "decisions": len([t for t in trace if "call_id" in t]),
                      "separation": out["separation"]}, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
