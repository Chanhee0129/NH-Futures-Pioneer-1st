"""PECO replay dataset builder (read-only).

week03/results 의 실제 실행 기록과 별도 브랜치의 사전 Frozen Screening 기록을 읽어
대시보드용 정규화 데이터(public/data/replay.json)를 만든다.

- 주문 API·LLM 서버를 호출하지 않는다. 원본 파일을 수정하지 않는다.
- 원본에 없는 값은 null 로 남긴다. 값을 추정·생성하지 않는다.
- 모든 레코드에 provenance(RECORDED / SYNTHETIC_TEST / RETROSPECTIVE / NOT_AVAILABLE)와
  source_file(:line)을 남긴다.
- 로컬 절대경로는 공개 데이터에서 제거한다.

실행:  python week03/dashboard/scripts/build_data.py
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

DASH = Path(__file__).resolve().parents[1]
WEEK03 = DASH.parent
REPO = WEEK03.parent
RESULTS = WEEK03 / "results"
OUT = DASH / "public" / "data"

KST = timezone(timedelta(hours=9))

RUNS = [
    {"dir": "single_run_20261103_125907_ac4e68", "label": "11/03", "day": "2026-11-03"},
    {"dir": "new_run_20261104_091326_c18107", "label": "11/04 A", "day": "2026-11-04"},
    {"dir": "new_run_20261104_101414_11ef9d", "label": "11/04 B", "day": "2026-11-04"},
]
REPLAY_DIR = "llm_replay_20261104_102052_d0d508"

# 사전 Frozen Screening 은 현재 브랜치가 아닌 별도 커밋에만 존재한다.
SCREENING_COMMIT = "236c5ac"
SCREENING_BRANCH = "feat/week03-semantic-screening"
SCREENING_PATH = "week03/results/peco_semantic_20261103"

# 발표자료 기준 Ground Truth (검증 대상)
EXPECTED = {
    "round_trips": 9, "gross_usd": -39.0, "fees_usd": 36.0, "net_usd": -75.0,
    "net_by_day": {"2026-11-03": -25.0, "2026-11-04": -50.0},
    "threshold_pp": 1.0, "take_ticks": 20, "stop_ticks": 20, "hold_min": 60, "symbol": "MCLZ26",
}

WIN_PATH = re.compile(r"^[A-Za-z]:\\")


# ---------------------------------------------------------------- helpers
def parse_ts(value):
    if value is None:
        return None
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def ms(value):
    """epoch ms — 마이크로초는 버린다 (화면 시각이 원본 문자열의 앞자리와 같도록, 반올림하지 않음)."""
    at = parse_ts(value)
    return None if at is None else (at - EPOCH) // timedelta(milliseconds=1)


def utc_iso(value):
    at = parse_ts(value)
    return None if at is None else at.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def kst_iso(value):
    at = parse_ts(value)
    return None if at is None else at.astimezone(KST).isoformat(timespec="milliseconds")


def serial(value):  # run.py 와 동일한 정규 직렬화
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(serial(value).encode("utf-8")).hexdigest()


def redact(obj):
    """로컬 절대경로를 저장소 상대경로(또는 파일명)로 치환한다."""
    if isinstance(obj, dict):
        return {k: redact(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact(v) for v in obj]
    if isinstance(obj, str) and WIN_PATH.match(obj):
        parts = obj.replace("\\", "/").split("/")
        if "week03" in parts:
            return "/".join(parts[parts.index("week03"):])
        return "<local>/" + parts[-1]
    return obj


def has_news(obj):
    """LLM 입력 안에 뉴스·기사 필드가 있는지 재귀적으로 확인한다."""
    if isinstance(obj, dict):
        return any(re.search(r"news|article|headline", str(k), re.I) or has_news(v) for k, v in obj.items())
    if isinstance(obj, list):
        return any(has_news(v) for v in obj)
    return False


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def read_csv(path):
    with open(path, encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def rel(path):
    return Path(path).resolve().relative_to(REPO).as_posix()


def git_show(path):
    try:
        out = subprocess.run(["git", "-C", str(REPO), "show", f"{SCREENING_COMMIT}:{path}"],
                             capture_output=True, check=True)
        return out.stdout.decode("utf-8-sig")
    except (subprocess.CalledProcessError, FileNotFoundError):
        return None


def git_ls(path):
    try:
        out = subprocess.run(["git", "-C", str(REPO), "ls-tree", "-r", "--name-only", SCREENING_COMMIT, "--", path],
                             capture_output=True, check=True)
        return [line for line in out.stdout.decode("utf-8").splitlines() if line]
    except (subprocess.CalledProcessError, FileNotFoundError):
        return []


def git_head():
    try:
        out = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True, check=True)
        return out.stdout.decode().strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return None


_code_index = None


def find_code(sha):
    """manifest 의 code_sha256 과 같은 실행 코드가 저장소 이력에 있는지 찾는다 (없으면 None)."""
    global _code_index
    if not sha:
        return None
    if _code_index is None:
        _code_index = {}
        try:
            revs = subprocess.run(["git", "-C", str(REPO), "log", "--all", "--format=%H", "--", "week03/run.py", "week03/run_new.py"],
                                  capture_output=True, text=True, check=True).stdout.split()
            seen = set()
            for rev in revs:
                for path in ("week03/run.py", "week03/run_new.py"):
                    out = subprocess.run(["git", "-C", str(REPO), "rev-parse", f"{rev}:{path}"], capture_output=True, text=True)
                    blob = out.stdout.strip()
                    if out.returncode or blob in seen:
                        continue
                    seen.add(blob)
                    raw = subprocess.run(["git", "-C", str(REPO), "cat-file", "-p", blob], capture_output=True).stdout
                    for variant in (raw, raw.replace(b"\r\n", b"\n"), raw.replace(b"\n", b"\r\n")):
                        _code_index.setdefault(hashlib.sha256(variant).hexdigest(), {"path": path, "commit": rev[:8]})
        except (subprocess.CalledProcessError, FileNotFoundError):
            pass
    return _code_index.get(sha)


# ---------------------------------------------------------------- build
events = []
trades = []
judgments = []
sessions = []
series = {}
checks = []


def add_event(etype, component, at, *, session_id=None, trade_id=None, judgment_id=None, status=None,
              summary="", provenance="RECORDED", source_file=None, source_line=None, raw_event=None,
              payload=None, key=True):
    events.append({
        "id": None, "type": etype, "component": component, "raw_event": raw_event,
        "ts_utc": utc_iso(at), "ts_kst": kst_iso(at), "ts_ms": ms(at),
        "session_id": session_id, "trade_id": trade_id, "judgment_id": judgment_id,
        "status": status, "summary": summary, "provenance": provenance,
        "source_file": source_file, "source_line": source_line,
        "key": key, "payload": redact(payload) if payload is not None else None,
    })


def check(cid, label, expected, actual, source, note=None):
    checks.append({"id": cid, "label": label, "expected": expected, "actual": actual,
                   "pass": expected == actual, "source": source, "note": note})


def side_label(side):
    return "LONG" if int(side) > 0 else "SHORT"


market_definition = None

for run in RUNS:
    rdir = RESULTS / run["dir"]
    manifest = read_json(rdir / "manifest.json")
    summary = read_json(rdir / "summary.json")
    sid = summary["session"]["id"]
    cfg = manifest["config"]
    ev_file = rel(rdir / "events.jsonl")
    llm_summary = read_json(rdir / "llm_summary.json") if (rdir / "llm_summary.json").exists() else None
    links = read_json(rdir / "trade_links.json") if (rdir / "trade_links.json").exists() else None
    link_by_trade = {r["trade_id"]: r for r in (links or {}).get("records", [])}

    # -- pass 1: trades from trade_completed
    raw_lines = []
    run_trades = []
    with open(rdir / "events.jsonl", encoding="utf-8") as handle:
        for no, line in enumerate(handle, 1):
            if '"nh_response"' in line:
                raw_lines.append((no, None, line))
                continue
            e = json.loads(line)
            raw_lines.append((no, e, None))
            if e["event"] == "trade_completed":
                run_trades.append((no, e["trade"]))

    csv_rows = {r["id"]: r for r in read_csv(rdir / "trades.csv")}
    by_signal = {}
    by_order = {}
    for no, t in run_trades:
        sig = t["signal"]
        link = link_by_trade.get(t["id"])
        entry, exit_ = t["legs"]["entry"], t["legs"]["exit"]
        row = csv_rows.get(t["id"])
        trade = {
            "id": t["id"], "n": None, "session_id": sid, "run_dir": run["dir"], "day": t["entry_day"],
            "side": side_label(t["side"]), "symbol": cfg["symbol"], "quantity": entry["quantity"],
            "entry_price": entry["fill"]["price"], "exit_price": exit_["fill"]["price"],
            "exit_reason": t["exit_reason"],
            "gross_usd": t["gross_pnl_usd"], "fees_usd": t["observed_fee_usd"], "net_usd": t["net_pnl_usd"],
            "fees_verified": t["fees_verified"],
            "signal": {
                "id": sig["id"], "created_at": utc_iso(sig["created_at"]), "created_ms": ms(sig["created_at"]),
                "p": sig["p"], "reference": sig["reference"],
                "delta_pp": round((sig["p"] - sig["reference"]) * 100, 4),
                "threshold_pp": cfg["threshold_pp"], "reference_generation": sig.get("reference_generation"),
                "source_price_freshness_verified": sig.get("source_price_freshness_verified"),
            },
            "entry": {"submitted_at": utc_iso(entry["submitted_at"]), "submitted_ms": ms(entry["submitted_at"]),
                      "broker_id": entry["broker_id"], "fill_time": utc_iso(entry["fill"]["time"]),
                      "fill_ms": ms(entry["fill"]["time"]), "price_source": entry["fill"]["price_source"]},
            "exit": {"submitted_at": utc_iso(exit_["submitted_at"]), "submitted_ms": ms(exit_["submitted_at"]),
                     "broker_id": exit_["broker_id"], "fill_time": utc_iso(exit_["fill"]["time"]),
                     "fill_ms": ms(exit_["fill"]["time"]), "trigger_at": None, "trigger_ms": None},
            "completed_at": utc_iso(t["completed_at"]), "completed_ms": ms(t["completed_at"]),
            "judgment_id": link["candidate_key"] if link else None,
            "link": ({"decision_timing": link["decision_timing"], "entry_route": link["entry_route"],
                      "llm_policy": link["llm_policy"], "llm_approved_entry": link["llm_approved_entry"],
                      "llm_allowed_order": link["llm_allowed_order"],
                      "actual_entry_confirmed": link["actual_entry_confirmed"],
                      "linked_at": utc_iso(link["linked_at"]),
                      "source_file": rel(rdir / "trade_links.json")} if link else None),
            "retro_judgment_id": None, "frozen": None,
            "csv_match": bool(row) and float(row["net_pnl_usd"]) == t["net_pnl_usd"]
            and float(row["gross_pnl_usd"]) == t["gross_pnl_usd"],
            "source_file": ev_file, "source_line": no, "source_record_id": t["id"],
        }
        run_trades_obj = trade
        trades.append(run_trades_obj)
        by_signal[str(sig["id"])] = trade
        by_order[str(entry["broker_id"])] = trade
        by_order[str(exit_["broker_id"])] = trade

    def active_trade(at_ms):
        for tr in by_signal.values():
            if tr["signal"]["created_ms"] <= at_ms <= tr["completed_ms"]:
                return tr
        return None

    # -- pass 2: events
    nh_counts, nh_non200 = {}, 0
    seen_candidates = set()
    last_generation = None
    process_times = []
    prob_points, election_ok = [], 0
    for no, e, line in raw_lines:
        if e is None:
            api = re.search(r'"api": "([^"]+)"', line)
            api = api.group(1) if api else "?"
            nh_counts[api] = nh_counts.get(api, 0) + 1
            status = re.search(r'"http_status": (\d+)', line)
            if not status or status.group(1) != "200":
                nh_non200 += 1
            continue
        kind, at = e["event"], e["at"]
        common = dict(session_id=sid, source_file=ev_file, source_line=no, raw_event=kind)
        if kind == "probability_observation":
            obs = dict(e["observation"])
            definition = obs.pop("market_definition", None)
            if definition and market_definition is None:
                market_definition = {"definition_hash": obs.get("definition_hash"), **definition,
                                     "source_file": ev_file, "source_line": no}
            ok = bool(obs.get("ok"))
            add_event("MARKET_DATA", "POLYMARKET", obs.get("received_at") or at, status="OK" if ok else "ERROR",
                      summary=(f"p={obs.get('p')} bid={obs.get('best_bid')} ask={obs.get('best_ask')}" if ok
                               else str(obs.get("error") or obs.get("status"))),
                      payload=obs, key=False, **common)
        elif kind == "political_signal_state":
            generation = e.get("reference_generation")
            if generation != last_generation and e.get("reference") is not None:
                last_generation = generation
                add_event("REFERENCE_SET", "QUANT", e.get("reference_at") or at, status=f"GEN {generation}",
                          summary=f"reference={e['reference']}", payload=e, key=False, **common)
            cand = e.get("candidate")
            if cand and cand["id"] not in seen_candidates:
                seen_candidates.add(cand["id"])
                tr = by_signal.get(str(cand["id"]))
                delta = round((cand["p"] - cand["reference"]) * 100, 4)
                add_event("QUANT_SIGNAL", "QUANT", cand["created_at"], trade_id=tr and tr["id"],
                          judgment_id=tr and tr["judgment_id"], status=side_label(cand["side"]),
                          summary=f"{cand['reference']:.4g} → {cand['p']:.4g} ({delta:+.2f}pp ≥ ±{cfg['threshold_pp']}pp)",
                          payload=e, **common)
        elif kind == "election_observation":
            election_ok += e.get("status") == "OK"
            add_event("ELECTION_DATA", "ELECTION", at, status=e.get("status"),
                      summary=f"relay as of {e.get('data_as_of')}", payload=e, key=False, **common)
        elif kind == "entry_assessment":
            cand = e.get("candidate")
            tr = by_signal.get(str(cand["id"])) if cand else None
            passed = bool(cand) and not e.get("blockers")
            add_event("ENTRY_ASSESSMENT", "QUANT", at, trade_id=tr and tr["id"], judgment_id=tr and tr["judgment_id"],
                      status="PASS" if passed else "BLOCKED",
                      summary="blockers: none" if passed else " · ".join(e.get("blockers") or []),
                      payload=e, key=passed, **common)
        elif kind == "llm_candidate":
            tr = by_signal.get(str(e["candidate"]["id"]))
            add_event("LLM_REQUEST", "LLM", at, trade_id=tr and tr["id"], judgment_id=e["key"], status=e["status"],
                      summary=f"candidate #{e['candidate']['id']} · input {e['input_sha256'][:12]}",
                      payload=e, **common)
        elif kind == "llm_result":
            tr = next((t for t in by_signal.values() if t["judgment_id"] == e["key"]), None)
            decision = (e.get("decision") or {}).get("semantic_decision")
            add_event("LLM_RESPONSE", "LLM", e.get("completed_at") or at, trade_id=tr and tr["id"],
                      judgment_id=e["key"], status=decision or e["status"],
                      summary=(e.get("decision") or {}).get("reason") or str(e.get("error")),
                      payload=e, **common)
        elif kind in ("order_intent", "order_result"):
            tr = None
            if e.get("trade_id"):
                tr = next((t for t in by_signal.values() if t["id"] == e["trade_id"]), None)
            if tr is None and e.get("signal_id") is not None:
                tr = by_signal.get(str(e["signal_id"]))
            if tr is None and e.get("broker_id") is not None:
                tr = by_order.get(str(e["broker_id"]))
            purpose = e["purpose"].upper()
            if kind == "order_intent":
                add_event("ORDER_SUBMITTED", "NH_DEMO", e.get("submitted_at") or at, trade_id=tr and tr["id"],
                          judgment_id=tr and tr["judgment_id"], status=purpose,
                          summary=f"{purpose} {'BUY' if e['side'] > 0 else 'SELL'} ×{e.get('quantity', 1)} MKT · signal #{e.get('signal_id')}",
                          payload=e, **common)
            else:
                add_event("ORDER_ACK", "NH_DEMO", at, trade_id=tr and tr["id"], judgment_id=tr and tr["judgment_id"],
                          status=e.get("status"), summary=f"{purpose} broker order {e.get('broker_id')}",
                          payload=e, key=False, **common)
        elif kind == "fill_confirmed":
            tr = by_order.get(str(e["order_id"]))
            is_exit = e["purpose"] == "exit"
            add_event("CLOSE" if is_exit else "FILL", "NH_DEMO", e["time"], trade_id=tr and tr["id"],
                      judgment_id=tr and tr["judgment_id"], status="FILLED",
                      summary=f"{e['purpose'].upper()} @ {e['price']:.2f} · order {e['order_id']}",
                      payload=e, **common)
        elif kind == "exit_trigger":
            tr = active_trade(ms(at))
            if tr:
                tr["exit"]["trigger_at"], tr["exit"]["trigger_ms"] = utc_iso(at), ms(at)
            add_event("EXIT_TRIGGER", "QUANT", at, trade_id=tr and tr["id"], judgment_id=tr and tr["judgment_id"],
                      status=e["reason"].upper(), summary=f"exit rule: {e['reason']}", payload=e, **common)
        elif kind == "trade_completed":
            t = e["trade"]
            tr = by_signal[str(t["signal"]["id"])]
            add_event("RECONCILIATION", "NH_DEMO", at, trade_id=tr["id"], judgment_id=tr["judgment_id"],
                      status="CLOSED",
                      summary=f"gross {t['gross_pnl_usd']:+.0f} · fees {t['observed_fee_usd']:.0f} · net {t['net_pnl_usd']:+.0f} USD · fees_verified={t['fees_verified']}",
                      payload=e, **common)
        elif kind == "political_reference_reset_pending":
            tr = next((t for t in by_signal.values() if t["id"] == e.get("trade_id")), None)
            add_event("REFERENCE_RESET", "QUANT", at, trade_id=tr and tr["id"], status="PENDING",
                      summary="new reference required after close", payload=e, key=False, **common)
        elif kind in ("process_start", "process_end", "keyboard_interrupt_flatten_requested",
                      "contract_verified", "quote_unavailable"):
            process_times.append(ms(at))
            label = {"process_start": ("SESSION_START", "recovery_only" if e.get("recovery_only") else "START"),
                     "process_end": ("SESSION_END", "CLEAN" if e.get("clean") else "NOT_CLEAN"),
                     "keyboard_interrupt_flatten_requested": ("OPERATOR_STOP", "CTRL+C"),
                     "contract_verified": ("CONTRACT_VERIFIED", "OK"),
                     "quote_unavailable": ("QUOTE_UNAVAILABLE", "ERROR")}[kind]
            text = {"contract_verified": lambda: "{symbol} {contract_month} tick {tick} ×{multiplier}".format(**e["proof"]),
                    "quote_unavailable": lambda: str(e.get("error"))}.get(kind, lambda: "")()
            add_event(label[0], "SYSTEM", at, status=label[1], summary=text, payload=e,
                      key=kind in ("process_start", "process_end"), **common)
        else:
            add_event(kind.upper(), "SYSTEM", at, summary="", payload=e, key=False, **common)

    add_event("NH_API_AGGREGATE", "NH_DEMO", summary["last_broker_snapshot"]["at"], session_id=sid,
              status=f"×{sum(nh_counts.values())}",
              summary="nh_response aggregated · " + " ".join(f"{k}:{v}" for k, v in sorted(nh_counts.items())),
              source_file=ev_file, raw_event="nh_response", key=False,
              payload={"aggregated": True, "counts_by_api": nh_counts, "non_200": nh_non200,
                       "note": "개별 nh_response 행은 API 이름·HTTP 상태·송수신 시각만 담고 있어 집계로 표시"})

    # -- shadow link records (trade_links.json)
    for record in (links or {}).get("records", []):
        add_event("SHADOW_POLICY", "SHADOW", record["linked_at"], session_id=sid, trade_id=record["trade_id"],
                  judgment_id=record["candidate_key"], status=record["decision_timing"],
                  summary=f"route={record['entry_route']} · llm_allowed_order={record['llm_allowed_order']} · policy={record['llm_policy']}",
                  source_file=rel(rdir / "trade_links.json"), raw_event="trade_links.record",
                  payload={k: v for k, v in record.items() if k != "original_llm"})

    # -- live LLM cases
    for path in sorted((rdir / "llm_cases").glob("*.json")) if (rdir / "llm_cases").exists() else []:
        c = read_json(path)
        d = c.get("decision") or {}
        tr = next((t for t in by_signal.values() if t["judgment_id"] == c["key"]), None)
        raw = c.get("raw_text")
        judgments.append({
            "id": c["key"], "kind": "LIVE_CANDIDATE", "provenance": "RECORDED", "status": c["status"],
            "error": c.get("error"), "session_id": sid, "linked_trade_id": tr and tr["id"],
            "relationship_id": d.get("relationship_id") or c["payload"].get("relationship_id"),
            "proposed_hypothesis": "H_PLUS", "proposed_side": c["payload"].get("proposed_side"),
            "model": c.get("model"), "model_digest": c.get("model_digest"),
            "quantization": (c.get("runtime") or {}).get("quantization"),
            "runtime_version": (c.get("runtime") or {}).get("runtime_version"),
            "options": (c.get("runtime") or {}).get("options"), "think": (c.get("runtime") or {}).get("think"),
            "prompt_version": c.get("prompt_version") or cfg.get("llm_prompt_version"),
            "prompt_sha256": c.get("prompt_sha256"), "schema_sha256": c.get("schema_sha256"),
            "input_hash": c.get("input_sha256"),
            "input_hash_verified": digest(c["payload"]) == c.get("input_sha256"),
            "captured_at": utc_iso(c.get("captured_at")), "started_at": utc_iso(c.get("started_at")),
            "completed_at": utc_iso(c.get("completed_at")), "applicable_from": utc_iso(c.get("completed_at")),
            "started_ms": ms(c.get("started_at")), "completed_ms": ms(c.get("completed_at")),
            "latency_ms": (round(c["timings_ns"]["total_duration"] / 1e6) if c.get("timings_ns") else None),
            "usage": c.get("usage"), "timings_ns": c.get("timings_ns"),
            "horizon_minutes": d.get("horizon_minutes") or c["payload"].get("horizon_minutes"),
            "economic_plausibility": d.get("economic_plausibility"),
            "transmission_direction": d.get("transmission_direction"),
            "horizon_assessment": d.get("horizon_assessment"), "hypotheses": d.get("hypotheses"),
            "main_uncertainties": d.get("main_uncertainties"), "semantic_decision": d.get("semantic_decision"),
            "reason": d.get("reason"), "raw_response": raw,
            "raw_matches_decision": (json.loads(raw) == d) if raw else None,
            "reasoning_trace": None, "input": redact(c["payload"]),
            "news_in_input": has_news(c["payload"]), "synthetic_test": c["payload"].get("synthetic_test"),
            "inference_requested": c.get("inference_requested"), "policy": c.get("policy"),
            "scope": c.get("scope"), "replicates": None, "consistency": None,
            "source_file": rel(path), "source_record_id": c["key"],
        })

    # -- series
    prob = [[ms(r["received_at"]), float(r["p"])] for r in read_csv(rdir / "probabilities.csv")
            if r.get("p") not in (None, "")]
    quotes = []
    for r in read_csv(rdir / "quotes.csv"):
        try:
            quotes.append([ms(r["received_at"]), float(r["bid"]), float(r["ask"]), ms(r.get("observed_at") or None)])
        except (TypeError, ValueError):
            continue
    series[sid] = {"prob": prob, "quotes": quotes,
                   "prob_source": rel(rdir / "probabilities.csv"), "quotes_source": rel(rdir / "quotes.csv")}

    sessions.append({
        "id": sid, "run_dir": run["dir"], "label": run["label"], "day": run["day"],
        "runner_version": manifest["version"], "mode": manifest["mode"],
        "start": utc_iso(summary["session"]["start"]), "start_ms": ms(summary["session"]["start"]),
        "end": utc_iso(summary["last_broker_snapshot"]["at"]), "end_ms": ms(summary["last_broker_snapshot"]["at"]),
        "scheduled_end": utc_iso(summary["session"]["end"]), "status": summary["session"]["status"],
        "config": {k: cfg.get(k) for k in (
            "threshold_pp", "rearm_pp", "pm_interval", "signal_ttl_min", "cooldown_min", "stop_ticks", "take_ticks",
            "hold_min", "max_spread_ticks", "risk_interval", "market_id", "symbol", "quantity", "signal_policy",
            "hypothesis", "execution_gate_policy", "llm_policy", "election_interval", "election_max_age",
            "llm_prompt_version", "llm_max_calls", "quote_max_age_seconds", "quote_outage_seconds")},
        "llm": ({"policy": cfg.get("llm_policy"), "prompt_version": cfg.get("llm_prompt_version"),
                 "prompt_sha256": cfg.get("llm_prompt_sha256"), "schema_sha256": cfg.get("llm_schema_sha256"),
                 "model_digest": cfg.get("llm_model_digest"), "options": manifest.get("llm_options"),
                 "prompt": manifest.get("llm_prompt"), "comparison_note": manifest.get("comparison_note"),
                 "summary": llm_summary} if cfg.get("llm_policy") else None),
        "code_sha256": manifest.get("code_sha256"), "code_source": find_code(manifest.get("code_sha256")),
        "source": manifest.get("source"),
        "threshold_status": manifest.get("threshold_status"), "rules": manifest.get("rules"),
        "limitations": summary.get("limitations"), "completed_trades": summary["completed_trades"],
        "gross_usd": summary["gross_pnl_usd_known_sum"],
        "last_position": summary["last_broker_snapshot"]["position"],
        "pending_ids": summary["last_broker_snapshot"]["pending_ids"],
        "nh_api_calls": sum(nh_counts.values()), "election_observations_ok": election_ok,
        "source_files": {"manifest": rel(rdir / "manifest.json"), "summary": rel(rdir / "summary.json"),
                         "events": ev_file, "trades": rel(rdir / "trades.csv")},
    })

# ---------------------------------------------------------------- retrospective replay
replay_report = RESULTS / REPLAY_DIR / "report.json"
if replay_report.exists():
    r = read_json(replay_report)
    resp = r.get("response") or {}
    d = resp.get("decision") or {}
    source_key = Path(str(r.get("source_case", "")).replace("\\", "/")).stem
    target = next((t for t in trades if t["judgment_id"] == source_key), None)
    jid = "RETRO-" + source_key[:12]
    if target:
        target["retro_judgment_id"] = jid
    judgments.append({
        "id": jid, "kind": "RETROSPECTIVE_REPLAY", "provenance": "RETROSPECTIVE", "status": r.get("status"),
        "error": resp.get("error"), "session_id": target and target["session_id"],
        "linked_trade_id": target and target["id"], "relationship_id": d.get("relationship_id"),
        "proposed_hypothesis": "H_PLUS", "proposed_side": None,
        "model": r.get("model"), "model_digest": r.get("model_digest"),
        "quantization": (resp.get("runtime") or {}).get("quantization"),
        "runtime_version": (resp.get("runtime") or {}).get("runtime_version"),
        "options": r.get("options"), "think": r.get("think"),
        "prompt_version": (resp.get("runtime") or {}).get("prompt_version"),
        "prompt_sha256": r.get("prompt_sha256"), "schema_sha256": r.get("schema_sha256"),
        "input_hash": r.get("input_sha256"), "input_hash_verified": None,
        "captured_at": utc_iso(r.get("prepared_at")), "started_at": utc_iso(resp.get("started_at")),
        "completed_at": utc_iso(resp.get("completed_at")), "applicable_from": None,
        "started_ms": ms(resp.get("started_at")), "completed_ms": ms(resp.get("completed_at")),
        "latency_ms": (round(resp["timings_ns"]["total_duration"] / 1e6) if resp.get("timings_ns") else None),
        "usage": resp.get("usage"), "timings_ns": resp.get("timings_ns"),
        "horizon_minutes": d.get("horizon_minutes"), "economic_plausibility": d.get("economic_plausibility"),
        "transmission_direction": d.get("transmission_direction"),
        "horizon_assessment": d.get("horizon_assessment"), "hypotheses": d.get("hypotheses"),
        "main_uncertainties": d.get("main_uncertainties"), "semantic_decision": d.get("semantic_decision"),
        "reason": d.get("reason"), "raw_response": resp.get("raw_text"),
        "raw_matches_decision": (json.loads(resp["raw_text"]) == d) if resp.get("raw_text") else None,
        "reasoning_trace": None,
        "input": redact(read_json(RESULTS / REPLAY_DIR / "input.json")),
        "news_in_input": has_news(read_json(RESULTS / REPLAY_DIR / "input.json")), "synthetic_test": False, "inference_requested": r.get("inference_requested"),
        "policy": "retrospective", "scope": r.get("note"), "replicates": None, "consistency": None,
        "retro": {"original_status": r.get("original_status"), "changed_fields": r.get("changed_fields"),
                  "original_trading_decision": r.get("original_trading_decision"),
                  "orders_generated": r.get("orders_generated"),
                  "future_election_or_trade_outcome_added": r.get("future_election_or_trade_outcome_added")},
        "source_file": rel(replay_report), "source_record_id": source_key,
    })
    add_event("LLM_REPLAY", "LLM", resp.get("completed_at") or r.get("prepared_at"),
              session_id=target and target["session_id"], trade_id=target and target["id"], judgment_id=jid,
              status=d.get("semantic_decision") or r.get("status"), provenance="RETROSPECTIVE",
              summary="post-hoc re-evaluation · orders_generated=0 · " + ", ".join(r.get("changed_fields") or []),
              source_file=rel(replay_report), raw_event="RETROSPECTIVE_REPLAY",
              payload={k: v for k, v in r.items() if k not in ("prompt", "schema")})

# ---------------------------------------------------------------- frozen pre-trade screening (other commit)
frozen = {"available": False, "commit": SCREENING_COMMIT, "branch": SCREENING_BRANCH, "path": SCREENING_PATH}
summary_text = git_show(f"{SCREENING_PATH}/screening_summary.json")
if summary_text:
    ss = json.loads(summary_text)
    run_manifest = json.loads(git_show(f"{SCREENING_PATH}/run_manifest.json"))
    model_validation = json.loads(git_show(f"{SCREENING_PATH}/model_validation.json"))
    observed = json.loads(git_show(f"{SCREENING_PATH}/observed_collect/validation_summary.json"))
    observed_manifest = json.loads(git_show(f"{SCREENING_PATH}/observed_collect/run_manifest.json"))
    prompt_text = git_show("week03/config/peco_screening_prompt.txt")
    v1_text = git_show(f"{SCREENING_PATH}/technical_v1/screening_summary.json")
    v1 = json.loads(v1_text) if v1_text else None
    src = f"{SCREENING_PATH}/screening_summary.json@{SCREENING_COMMIT}"
    applicable_ms = ms(ss["applicable_from"])
    frozen.update({
        "available": True, "applicable_from": utc_iso(ss["applicable_from"]), "applicable_ms": applicable_ms,
        "activation_delay_seconds": ss.get("activation_delay_seconds"),
        "prompt_version": run_manifest.get("prompt_version"), "mode": run_manifest.get("mode"),
        "order_authority": run_manifest.get("order_authority"), "news_retrieval": run_manifest.get("news_retrieval"),
        "valid_model_outputs": ss.get("valid_model_outputs"), "new_inference_attempts": ss.get("new_inference_attempts"),
        "cache_hits": ss.get("cache_hits"), "decisions": ss.get("decisions"),
        "technical_v1_invalid_requests": model_validation.get("technical_v1_invalid_requests"),
        "frozen_reuse_new_calls": model_validation.get("frozen_reuse_new_calls"),
        "performance": ss.get("performance"), "consistency_scope": ss.get("consistency_scope"),
        "prompt": prompt_text, "prompt_source": f"week03/config/peco_screening_prompt.txt@{SCREENING_COMMIT}",
        "prompt_hash_verified": bool(prompt_text) and digest(prompt_text) == ss["frozen_relationships"][0]["prompt_hash"],
        "observed_collect": {"candidate_count": observed.get("candidate_count"),
                             "s1_completed_trades": observed.get("s1_completed_trades"),
                             "performance_status": observed.get("performance_status"),
                             "data_kind": observed.get("data_kind"), "limitations": observed.get("limitations"),
                             "s1_threshold_pp": observed_manifest["s1"]["config"]["threshold_pp"],
                             "s1_mode": observed_manifest["s1"]["mode"]},
        "source": src,
    })
    for fr in ss["frozen_relationships"]:
        jid = "FROZEN-" + fr["proposed_hypothesis"]
        reps = fr["replicate_records"]
        first = reps[0]["response"]
        judgments.append({
            "id": jid, "kind": "FROZEN_SCREENING", "provenance": "RECORDED", "status": "OK", "error": None,
            "session_id": None, "linked_trade_id": None, "relationship_id": fr["relationship_id"],
            "proposed_hypothesis": fr["proposed_hypothesis"], "proposed_side": None,
            "model": fr["model"], "model_digest": fr["model_digest"], "quantization": reps[0].get("quantization"),
            "runtime_version": reps[0].get("runtime_version"), "options": {"temperature": 0, "seed": 7},
            "think": False, "prompt_version": fr["prompt_version"], "prompt_sha256": fr["prompt_hash"],
            "schema_sha256": fr["schema_hash"], "input_hash": fr["input_hash"], "input_hash_verified": None,
            "captured_at": utc_iso(fr["source_provenance"].get("authored_at")),
            "started_at": utc_iso(fr["started_at"]), "completed_at": utc_iso(fr["completed_at"]),
            "applicable_from": utc_iso(fr["applicable_from"]),
            "started_ms": ms(fr["started_at"]), "completed_ms": ms(fr["completed_at"]),
            "latency_ms": round(sum(r["latency_ms"] for r in reps) / len(reps)),
            "usage": {"input_tokens": sum(r["usage"]["input_tokens"] for r in reps),
                      "output_tokens": sum(r["usage"]["output_tokens"] for r in reps)},
            "timings_ns": None, "horizon_minutes": fr["horizon_minutes"],
            "economic_plausibility": first.get("economic_plausibility"),
            "transmission_direction": first.get("transmission_direction"),
            "horizon_assessment": first.get("horizon_assessment"), "hypotheses": first.get("hypotheses"),
            "main_uncertainties": first.get("main_uncertainties"), "semantic_decision": fr["semantic_decision"],
            "reason": first.get("reason"), "raw_response": reps[0].get("raw_response"),
            "raw_matches_decision": json.loads(reps[0]["raw_response"]) == first,
            "reasoning_trace": None, "input": fr["input"], "news_in_input": has_news(fr["input"]), "synthetic_test": False,
            "inference_requested": True, "policy": fr.get("policy"), "scope": fr.get("scope"),
            "replicates": [{"index": r["replicate_index"], "status": r["status"],
                            "started_at": utc_iso(r["started_at"]), "completed_at": utc_iso(r["completed_at"]),
                            "latency_ms": r["latency_ms"],
                            "semantic_decision": r["response"]["semantic_decision"],
                            "transmission_direction": r["response"]["transmission_direction"],
                            "horizon_assessment": r["response"]["horizon_assessment"],
                            "record_hash": r.get("record_hash")} for r in reps],
            "consistency": {"status": fr["consistency_status"],
                            "pairwise_agreement": fr["decision_pairwise_agreement"]},
            "freeze_id": fr["freeze_id"], "freeze_hash": fr["freeze_hash"],
            "source_provenance": fr["source_provenance"],
            "source_file": src, "source_record_id": fr["freeze_id"],
        })
        for r in reps:
            add_event("SCREENING_COMPLETED", "LLM_FROZEN", r["completed_at"], judgment_id=jid,
                      status=r["response"]["semantic_decision"],
                      summary=f"{fr['proposed_hypothesis']} replicate {r['replicate_index'] + 1}/3 · {r['latency_ms']:.0f} ms · {r['response']['reason']}",
                      source_file=f"{SCREENING_PATH}/semantic_judgments.jsonl@{SCREENING_COMMIT}",
                      raw_event="replicate_record", payload={k: v for k, v in r.items() if k != "input"})
        add_event("DECISION_FROZEN", "LLM_FROZEN", fr["applicable_from"], judgment_id=jid,
                  status=fr["semantic_decision"],
                  summary=f"{fr['freeze_id']} · {fr['proposed_hypothesis']} · {fr['consistency_status']} 3/3 · applicable_from",
                  source_file=src, raw_event="frozen_relationship",
                  payload={k: v for k, v in fr.items() if k not in ("replicate_records", "input")})
    if v1:
        for fr in v1["frozen_relationships"]:
            for r in fr["replicate_records"]:
                add_event("SCREENING_INVALID", "LLM_FROZEN", r.get("completed_at") or r.get("started_at"),
                          status=r.get("status"),
                          summary=f"technical_v1 {fr['proposed_hypothesis']} replicate {r['replicate_index'] + 1}/3 · {r.get('error_code')}",
                          source_file=f"{SCREENING_PATH}/technical_v1/screening_summary.json@{SCREENING_COMMIT}",
                          raw_event="replicate_record", key=False,
                          payload={k: v for k, v in r.items() if k != "input"})
    # 거래별 시간적 적격성: 기록된 매핑은 없다. applicable_from 과 신호 시각만 비교한다.
    for t in trades:
        eligible = applicable_ms <= t["signal"]["created_ms"]
        t["frozen"] = {
            "temporal": "ELIGIBLE_IN_TIME" if eligible else "POSTHOC_ONLY",
            "mapping": "NOT_RECORDED",
            "provenance": "RETROSPECTIVE",
            "basis": "applicable_from <= signal.created_at" if eligible else "signal.created_at < applicable_from",
        }

# ---------------------------------------------------------------- finalize
trades.sort(key=lambda t: t["signal"]["created_ms"])
for index, t in enumerate(trades, 1):
    t["n"] = index
    t["label"] = f"T{index}"
events.sort(key=lambda e: (e["ts_ms"] or 0, e["source_line"] or 0))
for index, e in enumerate(events, 1):
    e["id"] = f"E{index:05d}"

live = [j for j in judgments if j["kind"] == "LIVE_CANDIDATE"]
live_ok = [j for j in live if j["status"] == "OK"]
decision_counts = {}
for j in live_ok:
    decision_counts[j["semantic_decision"]] = decision_counts.get(j["semantic_decision"], 0) + 1

# 대표 이벤트: 실시간 판단이 OK 이고, 기록된 decision_timing 이 BEFORE_ORDER 인 첫 거래
representative = next((t for t in trades if t["link"] and t["link"]["decision_timing"] == "BEFORE_ORDER"
                       and any(j["id"] == t["judgment_id"] and j["status"] == "OK" for j in live)), trades[0])

# ---------------------------------------------------------------- validation
gross = sum(t["gross_usd"] for t in trades)
fees = sum(t["fees_usd"] for t in trades)
net = sum(t["net_usd"] for t in trades)
ledger = "week03/results/*/events.jsonl (trade_completed) + trades.csv"
check("round_trips", "Round trips", EXPECTED["round_trips"], len(trades), ledger)
check("gross", "Gross P&L (USD)", EXPECTED["gross_usd"], gross, ledger)
check("fees", "Fees (USD)", EXPECTED["fees_usd"], fees, ledger)
check("net", "Net P&L (USD)", EXPECTED["net_usd"], net, ledger)
for day, expected in EXPECTED["net_by_day"].items():
    check(f"net_{day}", f"Net P&L {day} (USD)", expected, sum(t["net_usd"] for t in trades if t["day"] == day), ledger)
check("csv_match", "trades.csv == trade_completed (9/9)", len(trades), sum(t["csv_match"] for t in trades), ledger)
check("fees_verified", "fees_verified true (9/9)", len(trades), sum(bool(t["fees_verified"]) for t in trades), ledger)
check("net_identity", "net == gross − fees (9/9)", len(trades),
      sum(t["net_usd"] == t["gross_usd"] - t["fees_usd"] for t in trades), ledger)
for key in ("threshold_pp", "take_ticks", "stop_ticks", "hold_min", "symbol"):
    values = sorted({json.dumps(s["config"][key]) for s in sessions})
    check(f"cfg_{key}", f"Run config {key} (3/3 manifests)", json.dumps(EXPECTED[key]),
          values[0] if len(values) == 1 else " | ".join(values), "week03/results/*/manifest.json")
check("signal_rule", "|Δp| ≥ threshold at signal (9/9)", len(trades),
      sum(abs(t["signal"]["delta_pp"]) >= t["signal"]["threshold_pp"] - 1e-9 for t in trades), ledger)
check("flat_end", "Final position flat, no pending (3/3 sessions)", len(sessions),
      sum(s["last_position"]["net"] == 0 and not s["pending_ids"] for s in sessions), "week03/results/*/summary.json")
attempts = sum((s["llm"] or {}).get("summary", {}).get("inference_attempts", 0) for s in sessions if s["llm"])
check("llm_candidates", "Live LLM candidate records", 5, len(live), "week03/results/*/llm_cases/*.json")
check("llm_attempts", "Live inference attempts (llm_summary == cases)", attempts,
      sum(bool(j["inference_requested"]) for j in live), "llm_summary.json")
check("llm_valid", "Valid live judgments (status OK)", 4, len(live_ok), "llm_cases")
check("llm_input_hash", "input_sha256 recomputed (5/5)", len(live), sum(bool(j["input_hash_verified"]) for j in live), "llm_cases")
check("llm_raw", "raw_text == stored decision (4/4)", len(live_ok), sum(bool(j["raw_matches_decision"]) for j in live_ok), "llm_cases")
check("llm_prompt_hash", "Live prompt text == recorded prompt hash (3 manifests with LLM: 2)",
      sum(bool(s["llm"]) for s in sessions),
      sum(bool(s["llm"]) and digest(s["llm"]["prompt"]) == s["llm"]["prompt_sha256"] for s in sessions), "manifest.json")
check("llm_think", "Reasoning trace stored (think=false ⇒ 0)", 0,
      sum(bool(j["think"]) or bool(j["reasoning_trace"]) for j in judgments), "llm_cases.runtime.think")
check("llm_news", "News items in LLM input", 0, sum(bool(j["news_in_input"]) for j in judgments), "llm_cases.payload")
check("llm_synthetic", "synthetic_test flags in live inputs", 0, sum(bool(j["synthetic_test"]) for j in live), "llm_cases.payload")
nov4 = [t for t in trades if t["day"] == "2026-11-04"]
check("links", "Trade ↔ judgment links recorded (11/04, 5/5)", len(nov4), sum(bool(t["link"]) for t in nov4), "trade_links.json")
check("route", "entry_route == S1_RULE (5/5 linked)", len(nov4),
      sum(bool(t["link"]) and t["link"]["entry_route"] == "S1_RULE" for t in nov4), "trade_links.json")
check("no_llm_control", "llm_allowed_order true count", 0,
      sum(bool(t["link"]) and (t["link"]["llm_allowed_order"] or t["link"]["llm_approved_entry"]) for t in trades), "trade_links.json")
timing_ok = 0
for t in nov4:
    j = next((x for x in live if x["id"] == t["judgment_id"]), None)
    if not j or not t["link"]:
        continue
    if j["status"] != "OK":
        computed = "NOT_AVAILABLE"
    else:
        computed = "BEFORE_ORDER" if j["completed_ms"] <= t["entry"]["submitted_ms"] else "AFTER_ORDER"
    t["link"]["decision_timing_recomputed"] = computed
    timing_ok += computed == t["link"]["decision_timing"]
check("timing", "decision_timing recomputed == recorded (5/5)", len(nov4), timing_ok, "llm_cases + trade_links.json")
cand_ok = 0
for t in nov4:
    j = next((x for x in live if x["id"] == t["judgment_id"]), None)
    c = (j or {}).get("input") or {}
    pol = c.get("political") or {}
    if j and abs(pol.get("current", -1) - t["signal"]["p"]) < 1e-12 and abs(pol.get("reference", -1) - t["signal"]["reference"]) < 1e-12 \
            and ms(pol.get("observed_at")) == t["signal"]["created_ms"] and c.get("proposed_side") == t["side"]:
        cand_ok += 1
check("llm_candidate", "LLM input candidate == S1 signal (p, reference, time, side) 5/5", len(nov4), cand_ok, "llm_cases payload + trade_completed")
res_ok = 0
for e in events:
    if e["type"] == "LLM_RESPONSE":
        j = next((x for x in live if x["id"] == e["judgment_id"]), None)
        res_ok += bool(j) and e["ts_ms"] == j["completed_ms"] and e["status"] == j["semantic_decision"]
check("llm_result_time", "llm_result event time/decision == llm_cases (4/4)", len(live_ok), res_ok, "events.jsonl + llm_cases")
check("nov3_llm", "11/03 per-trade LLM records", 0,
      sum(bool(t["judgment_id"]) for t in trades if t["day"] == "2026-11-03"), "single_run manifest (no llm_policy)")
if frozen["available"]:
    check("frozen_valid", "Frozen screening valid outputs (v2)", 6, frozen["valid_model_outputs"], frozen["source"])
    check("frozen_prompt_hash", "Frozen prompt text == recorded prompt hash", True, frozen["prompt_hash_verified"], frozen["prompt_source"])
    check("frozen_mapping", "Frozen screening ↔ S1 candidates mapped (observed_collect)", 0,
          frozen["observed_collect"]["candidate_count"], frozen["source"],
          note="collect sample only; performance " + str(frozen["observed_collect"]["performance_status"]))
else:
    checks.append({"id": "frozen_available", "label": "Frozen screening source commit reachable", "expected": True,
                   "actual": False, "pass": False, "source": f"{SCREENING_PATH}@{SCREENING_COMMIT}", "note": None})

synthetic_dirs = sorted({p.split("/")[4] for p in git_ls(f"{SCREENING_PATH}/synthetic_mock") if len(p.split("/")) > 5})
registry = [
    {"dataset": "Live DEMO runs ×3 (orders, fills, P&L)", "provenance": "RECORDED",
     "detail": f"{len(trades)} round trips · {sum(s['nh_api_calls'] for s in sessions):,} NH API responses",
     "source": "week03/results/{single_run_20261103…, new_run_20261104…}"},
    {"dataset": "Live LLM candidate reviews (11/04)", "provenance": "RECORDED",
     "detail": f"{len(live)} candidates · {len(live_ok)} judgments · {len(live) - len(live_ok)} skipped",
     "source": "week03/results/new_run_20261104_*/llm_cases/*.json"},
    {"dataset": "Trade ↔ LLM shadow links", "provenance": "RECORDED",
     "detail": f"{sum(bool(t['link']) for t in trades)} link records", "source": "week03/results/new_run_20261104_*/trade_links.json"},
    {"dataset": "Post-hoc LLM replay (T7)", "provenance": "RETROSPECTIVE",
     "detail": "1 re-evaluation · orders_generated=0", "source": f"week03/results/{REPLAY_DIR}/report.json"},
    {"dataset": "Pre-trade frozen screening v2 (11/03)", "provenance": "RECORDED" if frozen["available"] else "NOT_AVAILABLE",
     "detail": ("6 valid replicates → 2 frozen decisions · no live-trade mapping recorded" if frozen["available"]
                else "source commit not reachable"),
     "source": f"{SCREENING_PATH}@{SCREENING_COMMIT} ({SCREENING_BRANCH})"},
    {"dataset": "Frozen screening technical_v1", "provenance": "RECORDED" if frozen["available"] else "NOT_AVAILABLE",
     "detail": "6 requests · identity validation failed · kept as invalid", "source": f"{SCREENING_PATH}/technical_v1@{SCREENING_COMMIT}"},
    {"dataset": "Mock S1/S2 scenarios", "provenance": "SYNTHETIC_TEST",
     "detail": (" · ".join(synthetic_dirs) or "n/a") + " — excluded from replay",
     "source": f"{SCREENING_PATH}/synthetic_mock@{SCREENING_COMMIT}"},
    *[{"dataset": f"Runner code for run {s['label']}", "provenance": "RECORDED" if s["code_source"] else "NOT_AVAILABLE",
       "detail": (f"{s['code_source']['path']}@{s['code_source']['commit']} matches code_sha256" if s["code_source"]
                  else f"code_sha256 {str(s['code_sha256'])[:12]}… not found in git history"),
       "source": s["source_files"]["manifest"]} for s in sessions],
    {"dataset": "LLM reasoning / thinking trace", "provenance": "NOT_AVAILABLE",
     "detail": "runtime.think=false — only structured output stored", "source": "llm_cases/*.json"},
    {"dataset": "News in LLM input", "provenance": "NOT_AVAILABLE",
     "detail": "no news retrieval; inputs = probability, election relay, contract", "source": "manifest.llm_prompt"},
    {"dataset": "S2 counterfactual fills / P&L", "provenance": "NOT_AVAILABLE",
     "detail": "NOT ESTIMABLE — shadow records are opinions, not simulated fills", "source": "manifest.comparison_note"},
]

configs = {
    "operating": {"provenance": "RECORDED", "source": "week03/results/*/manifest.json (3/3)",
                  **{k: sessions[0]["config"][k] for k in ("threshold_pp", "rearm_pp", "take_ticks", "stop_ticks", "hold_min",
                                                           "signal_ttl_min", "cooldown_min", "max_spread_ticks", "pm_interval",
                                                           "symbol", "quantity", "market_id")}},
    "design_history": [
        {"label": "S1 parser default (collect sample used by frozen screening)", "threshold_pp":
            frozen.get("observed_collect", {}).get("s1_threshold_pp"), "used_for_orders": False,
         "source": f"{SCREENING_PATH}/observed_collect/run_manifest.json@{SCREENING_COMMIT}"},
    ] if frozen["available"] else [],
}

data = {
    "meta": {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "generator": "week03/dashboard/scripts/build_data.py",
        "source_commit": git_head(), "screening_commit": SCREENING_COMMIT if frozen["available"] else None,
        "repository": "Chanhee0129/NH-Futures-Pioneer-1st",
        "period": {"from": "2026-11-03", "to": "2026-11-04"},
        "timezone_note": "원본 시각은 UTC. 화면 표기는 KST(UTC+9).",
        "representative_trade_id": representative["id"],
        "representative_rule": "first trade with live judgment status OK and recorded decision_timing BEFORE_ORDER",
        "totals": {"round_trips": len(trades), "gross_usd": gross, "fees_usd": fees, "net_usd": net,
                   "net_by_day": {d: sum(t["net_usd"] for t in trades if t["day"] == d) for d in EXPECTED["net_by_day"]},
                   "trades_by_day": {d: sum(t["day"] == d for t in trades) for d in EXPECTED["net_by_day"]}},
        "llm": {"model": live_ok[0]["model"] if live_ok else None,
                "model_digest": live_ok[0]["model_digest"] if live_ok else None,
                "quantization": live_ok[0]["quantization"] if live_ok else None,
                "runtime_version": live_ok[0]["runtime_version"] if live_ok else None,
                "options": live_ok[0]["options"] if live_ok else None,
                "prompt_version": live_ok[0]["prompt_version"] if live_ok else None,
                "policy": "shadow", "live_candidates": len(live), "live_judgments": len(live_ok),
                "live_decisions": decision_counts, "live_skipped": len(live) - len(live_ok),
                "frozen_decisions": frozen.get("decisions"), "frozen_valid_replicates": frozen.get("valid_model_outputs"),
                "retrospective": sum(j["kind"] == "RETROSPECTIVE_REPLAY" for j in judgments),
                "reasoning_trace_recorded": False},
        "order_control": {"route": "S1_RULE", "llm_allowed_order_count": 0, "linked_trades": sum(bool(t["link"]) for t in trades),
                          "gate_rule": "run.py gate_blockers(): llm_policy != 'gate' → [] (no blocker)"},
        "validation_pass": all(c["pass"] for c in checks), "validation_passed": sum(c["pass"] for c in checks),
        "validation_total": len(checks),
    },
    "market_definition": market_definition,
    "configs": configs,
    "frozen": frozen,
    "sessions": sessions,
    "trades": trades,
    "judgments": judgments,
    "events": events,
    "series": series,
    "registry": registry,
    "validation": checks,
}

OUT.mkdir(parents=True, exist_ok=True)
(OUT / "replay.json").write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
(OUT / "validation.json").write_text(json.dumps({"generated_at": data["meta"]["generated_at"],
                                                  "source_commit": data["meta"]["source_commit"],
                                                  "checks": checks}, ensure_ascii=False, indent=2), encoding="utf-8")

leaks = re.findall(r"[A-Za-z]:\\\\[A-Za-z]", (OUT / "replay.json").read_text(encoding="utf-8"))
print(f"trades={len(trades)} judgments={len(judgments)} events={len(events)} "
      f"key_events={sum(e['key'] for e in events)} size={(OUT / 'replay.json').stat().st_size / 1e6:.2f}MB")
for c in checks:
    print(("PASS " if c["pass"] else "FAIL ") + f"{c['label']}: expected={c['expected']} actual={c['actual']}")
print("local path leaks:", len(leaks))
if leaks or not all(c["pass"] for c in checks):
    sys.exit(1)
